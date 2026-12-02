import json, re, time, asyncio, os, base64, uuid
from . import db, providers, research, tools, embed as E
from .providers import ProviderError

PERSONAS = {
  "professional": "Respond in a polished, professional tone. Be precise, structured, and avoid slang.",
  "friendly": "Respond warmly and conversationally, like a helpful friend, while staying accurate.",
  "creative": "Respond with imagination and vivid language where appropriate, offering original ideas, while never inventing facts.",
  "technical": "Respond as a senior engineer: precise terminology, show reasoning, trade-offs, and concrete code or commands.",
  "concise": "Be as brief as possible. Short answers, no filler, bullet points when useful.",
  "teacher": "Teach step by step. Explain concepts simply with examples, check understanding, and build from fundamentals.",
  "researcher": "Respond like a careful researcher: separate evidence from inference, state uncertainty, and cite sources when available.",
}
BASE = ("You are Sage, an AI assistant application. You run on the model named in the application header; never claim to be a different model or provider. "
        "Only state that you did something (searched, read a file, ran code) if the application provided that result in this conversation. "
        "If you do not know, say so. Distinguish facts from assumptions. Use Markdown; use LaTeX with $...$ or $$...$$ for math.")
MODE_PROMPT = {
  "chat": "",
  "code": "You are in Coding mode. Produce complete, runnable code in fenced blocks with the language tag. Explain failures precisely using any test output provided. Prefer small, tested changes. Supported languages: JavaScript, TypeScript, Python, Java, Kotlin, HTML, CSS, C++, SQL.",
  "research": "You are in Research mode. Answer ONLY from the numbered sources provided. Cite with [n] after each claim. If sources conflict, add a 'Conflicting claims' section stating who says what. Note publication dates and flag outdated information. If the sources do not answer something, say so.",
}
VISION_RE = re.compile(r"vision|llava|gpt-4o|gpt-4\.1|gpt-5|claude|gemini|-vl|vl:|gemma3|minicpm|pixtral|llama-?3\.2-vision|llama-4|moondream", re.I)

def get_settings(uid):
    u = db.one("SELECT settings FROM users WHERE id=?", (uid,))
    s = {"persona": "friendly", "custom_instructions": "", "temperature": 0.7, "context_chars": 24000, "default_model": "", "use_memory": True, "use_knowledge": True, "voice": {"rate": 1.0, "pitch": 1.0, "voice": ""}}
    try: s.update(json.loads(u["settings"] or "{}"))
    except Exception: pass
    return s

def branch(conv_id, leaf_id):
    msgs, cur = [], leaf_id
    while cur:
        m = db.one("SELECT * FROM messages WHERE id=? AND conv_id=?", (cur, conv_id))
        if not m: break
        msgs.append(m); cur = m["parent_id"]
    return list(reversed(msgs))

def add_message(conv_id, parent_id, role, content, model=None, meta=None, uid=None):
    mid = db.ex("INSERT INTO messages(conv_id,parent_id,role,content,model,meta,created) VALUES(?,?,?,?,?,?,?)", (conv_id, parent_id, role, content, model, json.dumps(meta or {}), time.time()))
    db.ex("UPDATE conversations SET leaf_id=?, updated=? WHERE id=?", (mid, time.time(), conv_id))
    if uid: db.ex("INSERT INTO msg_fts(content,conv_id,msg_id,user_id) VALUES(?,?,?,?)", (content, conv_id, mid, uid))
    return mid

def memory_context(uid, query, project_id, top=6):
    rows = db.q("SELECT id,kind,content,confidence,project_id,emb,updated FROM memories WHERE user_id=? AND status='active' AND (project_id IS NULL OR project_id=?)", (uid, project_id or -1))
    hits = E.rank(query, rows, top=top, min_score=0.15)
    # always include explicit preferences (few) so style prefs apply
    prefs = [r for r in rows if r["kind"] == "preference"][:3]
    seen, out = set(), []
    for _, r in [(1, p) for p in prefs] + hits:
        if r["id"] not in seen: seen.add(r["id"]); out.append(r)
    return out

def build_context(uid, conv, hist, model_id, mode, extra_sources=None, user_text=""):
    s = get_settings(uid)
    sys_parts = [BASE, f"Current model: {model_id}. Today's date (UTC): {time.strftime('%Y-%m-%d')}.", PERSONAS.get(s["persona"], "")]
    if s["custom_instructions"]: sys_parts.append("User's custom instructions (follow unless they conflict with accuracy/safety):\n" + s["custom_instructions"])
    proj = db.one("SELECT * FROM projects WHERE id=?", (conv["project_id"],)) if conv.get("project_id") else None
    if proj and proj["instructions"]: sys_parts.append(f"Project '{proj['name']}' instructions:\n{proj['instructions']}")
    if MODE_PROMPT.get(mode): sys_parts.append(MODE_PROMPT[mode])
    used_mem, used_know = [], []
    if s["use_memory"] and user_text:
        mem = memory_context(uid, user_text, conv.get("project_id"))
        if mem:
            used_mem = [m["id"] for m in mem]
            sys_parts.append("Approved long-term memories about the user (kind/confidence in brackets; 'assumption' items are unverified):\n" + "\n".join(f"- [{m['kind']}/{m['confidence']}] {m['content']}" for m in mem))
    attached = []
    for m in hist:
        attached += json.loads(m["meta"] or "{}").get("docs", [])
    attached = list(dict.fromkeys(attached))
    know = []
    if attached:
        docs = db.q(f"SELECT id,name,kind,text FROM documents WHERE user_id=? AND id IN ({','.join('?'*len(attached))})", (uid, *attached))
        small = [d for d in docs if len(d["text"]) <= 6000 / max(1, len(docs)) * 2 or len(d["text"]) <= 5000]
        for d in small: know.append(f"### Document: {d['name']} (id {d['id']}, {d['kind']})\n{d['text']}")
        big = [d["id"] for d in docs if d not in small]
        if big:
            for h in tools.knowledge_search(uid, user_text or "summary", 8, doc_ids=set(big)):
                know.append(f"### Excerpt from {h['doc']} (chunk {h['chunk']})\n{h['text']}")
            sys_parts.append("Large documents were not fully loaded; only retrieved excerpts are shown. Say so if excerpts are insufficient. Documents available: " + ", ".join(d["name"] for d in docs if d["id"] in big))
        used_know = [d["id"] for d in docs]
    elif s["use_knowledge"] and user_text and mode != "research":
        for h in tools.knowledge_search(uid, user_text, 4, project_id=conv.get("project_id") or None):
            if h["score"] > 0.3: know.append(f"### Knowledge base excerpt: {h['doc']}\n{h['text']}"); used_know.append(h["doc_id"])
    if know: sys_parts.append("Relevant user documents/knowledge (cite file names when used):\n\n" + "\n\n".join(know)[:20000])
    if extra_sources: sys_parts.append(extra_sources)
    system = "\n\n".join(p for p in sys_parts if p)
    # history window
    budget = s["context_chars"] - len(system); kept = []; used = 0
    for m in reversed(hist):
        c = len(m["content"]) + 20
        if used + c > budget and kept: break
        kept.append(m); used += c
    kept.reverse(); dropped = len(hist) - len(kept)
    if dropped: system += f"\n\n(Note: the {dropped} oldest messages of this conversation were omitted to fit the context window.)"
    msgs = [{"role": "system", "content": system}]
    vision = bool(VISION_RE.search(model_id))
    for m in kept:
        if m["role"] not in ("user", "assistant"): continue
        item = {"role": m["role"], "content": m["content"]}
        md = json.loads(m["meta"] or "{}")
        if m["role"] == "user" and md.get("docs") and vision:
            imgs = []
            for did in md["docs"]:
                d = db.one("SELECT * FROM documents WHERE id=? AND user_id=? AND kind='image'", (did, uid))
                if d and d["stored_path"] and os.path.exists(d["stored_path"]) and d["size"] < 6_000_000:
                    imgs.append({"mime": d["mime"], "b64": base64.b64encode(open(d["stored_path"], "rb").read()).decode()})
            if imgs: item["images"] = imgs
        msgs.append(item)
    return msgs, {"memories": used_mem, "docs": used_know, "dropped": dropped, "vision_sent": any(m.get("images") for m in msgs)}

async def stream_with_retry(p, model, msgs, temperature, emit_retry=None, tries=2):
    last = None
    for attempt in range(tries):
        got = False
        try:
            async for t in providers.stream_chat(p, model, msgs, temperature=temperature):
                got = True; yield t
            return
        except ProviderError as e:
            last = e
            if got or not e.retryable or attempt == tries - 1: raise
            if emit_retry: await emit_retry(str(e))
            await asyncio.sleep(1.5)
    if last: raise last

def parse_json_loose(s):
    s = s.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m: s = m.group(1)
    else:
        i, j = s.find("{"), s.rfind("}")
        if i != -1 and j > i: s = s[i:j + 1]
    return json.loads(s)

async def plan_queries(p, model, question, gaps=None):
    prompt = ("Generate 3 to 5 diverse web search queries (short, natural) to research the question below. "
              + ("Previous findings left these gaps: " + gaps + ". Target the gaps. " if gaps else "")
              + 'Return ONLY JSON: {"queries":["..."]}.\n\nQuestion: ' + question)
    try:
        out = await providers.complete(p, model, [{"role": "user", "content": prompt}], temperature=0.2)
        qs = [q for q in parse_json_loose(out)["queries"] if isinstance(q, str)][:5]
        return qs or [question]
    except Exception: return [question]

def sources_block(srcs):
    lines = ["Sources (only these were actually fetched; cite as [n]):"]
    for s in srcs:
        lines.append(f"[{s['n']}] {s['title']} — {s['url']} — {s['recency']} — retrieved {s['fetched_at']}\n{s['text'][:3500]}")
    return "\n\n".join(lines)

def verify_citations(text, n_sources):
    bad = sorted({int(x) for x in re.findall(r"\[(\d{1,3})\]", text) if int(x) > n_sources or int(x) < 1})
    return bad

async def chat_events(uid, conv, parent_id, model_id, mode, deep=False):
    """Async generator of SSE-able dict events. Assumes user message already stored (parent_id)."""
    t0 = time.time(); completion = ""; ok = 0
    try:
        p, model = providers.resolve(uid, model_id)
    except ProviderError as e:
        yield {"type": "error", "message": str(e), "retryable": False}; return
    hist = branch(conv["id"], parent_id)
    last_user = next((m for m in reversed(hist) if m["role"] == "user"), None)
    user_text = last_user["content"] if last_user else ""
    extra, meta = None, {"mode": mode, "provider": p["name"], "model": model}
    sources = []
    if mode == "research":
        yield {"type": "status", "text": "Planning searches…"}
        queries = await plan_queries(p, model, user_text) if deep else [user_text[:300]]
        yield {"type": "status", "text": "Searching: " + " | ".join(queries)}
        events = []
        async def prog(t): events.append({"type": "status", "text": t})
        res = await research.gather(queries, per_query=6 if deep else 6, fetch_top=8 if deep else 5, progress=prog)
        for e in events: yield e
        if deep and res["sources"]:
            yield {"type": "status", "text": f"Read {len(res['sources'])} pages; looking for gaps…"}
            try:
                gap_out = await providers.complete(p, model, [{"role": "user", "content": 'Question: ' + user_text + '\n\nSource excerpts:\n' + "\n".join(f"- {s['title']}: {s['text'][:500]}" for s in res["sources"]) + '\n\nWhat important aspects remain unanswered? Reply with ONE short sentence, or "none".'}], temperature=0.2)
                if gap_out.strip().lower().strip(".") != "none":
                    q2 = await plan_queries(p, model, user_text, gaps=gap_out[:300])
                    yield {"type": "status", "text": "Follow-up searches: " + " | ".join(q2[:3])}
                    res2 = await research.gather(q2[:3], per_query=4, fetch_top=4)
                    have = {s["url"] for s in res["sources"]}
                    for s in res2["sources"]:
                        if s["url"] not in have: res["sources"].append(s)
                    for i, s in enumerate(res["sources"], 1): s["n"] = i
                    res["failed"] += res2["failed"]
            except ProviderError: pass
        sources = res["sources"]
        meta["sources"] = [{k: s.get(k) for k in ("n", "title", "url", "published", "recency", "fetched_at", "chars", "snippet")} for s in sources]
        meta["failed_sources"] = [{"url": s["url"], "error": s.get("error")} for s in res["failed"]]
        meta["search_errors"] = res["errors"]
        yield {"type": "sources", "sources": meta["sources"], "failed": meta["failed_sources"], "errors": res["errors"]}
        if not sources:
            yield {"type": "error", "message": "No web pages could be fetched, so there is nothing to cite. " + "; ".join(res["errors"])[:300], "retryable": True}; return
        extra = sources_block(sources)
    msgs, ctx_info = build_context(uid, conv, hist, model_id, mode, extra, user_text)
    meta.update(ctx_info)
    yield {"type": "start", "model": model, "provider": p["name"], "context": ctx_info}
    async def retry_note(m): pass
    try:
        async for t in stream_with_retry(p, model, msgs, get_settings(uid)["temperature"]):
            completion += t; yield {"type": "token", "text": t}
        ok = 1
    except ProviderError as e:
        db.ex("INSERT INTO usage(user_id,model,mode,prompt_chars,completion_chars,ok,ms,created) VALUES(?,?,?,?,?,?,?,?)", (uid, model_id, mode, sum(len(m['content']) for m in msgs), len(completion), 0, int((time.time()-t0)*1000), time.time()))
        if completion:  # keep partial, honestly flagged
            meta["partial"] = True; meta["error"] = str(e)
            mid = add_message(conv["id"], parent_id, "assistant", completion, model_id, meta, uid)
            yield {"type": "error", "message": str(e), "retryable": e.retryable, "partial_message_id": mid}
        else: yield {"type": "error", "message": str(e), "retryable": e.retryable}
        return
    if sources:
        bad = verify_citations(completion, len(sources))
        if bad: meta["invalid_citations"] = bad; yield {"type": "warning", "message": f"Model cited non-existent source numbers {bad}; ignore those."}
        if not re.search(r"\[\d+\]", completion): meta["no_citations"] = True; yield {"type": "warning", "message": "The model did not cite any sources in this answer."}
    mid = add_message(conv["id"], parent_id, "assistant", completion, model_id, meta, uid)
    db.ex("INSERT INTO usage(user_id,model,mode,prompt_chars,completion_chars,ok,ms,created) VALUES(?,?,?,?,?,?,?,?)", (uid, model_id, mode, sum(len(m['content']) for m in msgs), len(completion), 1, int((time.time()-t0)*1000), time.time()))
    if conv["title"] in (None, "", "New chat") and user_text:
        db.ex("UPDATE conversations SET title=? WHERE id=?", (user_text.strip().split("\n")[0][:60], conv["id"]))
    yield {"type": "done", "message_id": mid, "model": model_id, "meta": meta}

# ---------------------------------------------------------------- agent
APPROVALS = {}  # id -> {"event": asyncio.Event, "approved": bool, "uid": int}

AGENT_SYS = """You are the planning and execution core of an autonomous agent. You act ONLY through the tools listed. Reply with ONE JSON object and nothing else.
Tools:
{tools}
Rules: files are created in the user's workspace only via file_write (user approves). Never claim an action happened unless a tool result confirms it.
To call a tool: {{"thought":"why","tool":"name","args":{{...}}}}
To finish the current step: {{"step_done":true,"summary":"what was verifiably accomplished, referencing tool results"}}"""

async def run_agent(uid, conv, parent_id, model_id, goal, parallel=True):
    try: p, model = providers.resolve(uid, model_id)
    except ProviderError as e:
        yield {"type": "error", "message": str(e)}; return
    run_id = db.ex("INSERT INTO agent_runs(user_id,conv_id,goal,status,plan,state,created,updated) VALUES(?,?,?,?,?,?,?,?)", (uid, conv["id"], goal, "planning", "[]", "{}", time.time(), time.time()))
    yield {"type": "start", "model": model, "provider": p["name"], "run_id": run_id}
    cat = tools.catalog(uid)
    tool_desc = "\n".join(f"- {t['name']}({json.dumps(t['input'])}) [{'needs user approval' if t['permission']=='ask' else 'auto'}]: {t['description']}" for t in cat)
    yield {"type": "status", "text": "Planning…"}
    plan_prompt = (f"Goal: {goal}\n\nTools available:\n{tool_desc}\n\nBreak the goal into 2-7 concrete steps. Steps that do not depend on others may run in parallel by giving them different roles. "
                   'Return ONLY JSON: {"steps":[{"id":1,"title":"...","role":"researcher|coder|writer|analyst","tools":["tool names likely needed"],"depends_on":[]}]}')
    try:
        raw = await providers.complete(p, model, [{"role": "system", "content": "You are a careful planner."}, {"role": "user", "content": plan_prompt}], temperature=0.2)
        steps = parse_json_loose(raw)["steps"][:7]
        for i, s in enumerate(steps): s["id"] = s.get("id", i + 1); s["status"] = "pending"; s["depends_on"] = [d for d in s.get("depends_on", []) if isinstance(d, int)]
    except Exception as e:
        yield {"type": "error", "message": f"Could not obtain a valid plan from {model}: {str(e)[:200]}. Try a more capable model."}
        db.ex("UPDATE agent_runs SET status='failed' WHERE id=?", (run_id,)); return
    yield {"type": "plan", "steps": steps}
    db.ex("UPDATE agent_runs SET status='running', plan=? WHERE id=?", (json.dumps(steps), run_id))
    q = asyncio.Queue(); results = {}; actions = []
    ctx = {"uid": uid, "conv_id": conv["id"]}
    async def vision_fn(b64, mime, question):
        return await providers.complete(p, model, [{"role": "user", "content": question, "images": [{"mime": mime, "b64": b64}]}])
    ctx["vision_fn"] = vision_fn if VISION_RE.search(model) else None

    async def worker(step):
        sid = step["id"]; step["status"] = "running"
        await q.put({"type": "step", "id": sid, "status": "running"})
        deps = "\n".join(f"Result of step {d}: {results.get(d,'(failed)')}" for d in step["depends_on"])
        mem = [{"role": "system", "content": AGENT_SYS.format(tools=tool_desc) + f"\nYour role: {step.get('role','generalist')}. Overall goal: {goal}\nCurrent step {sid}: {step['title']}\n{deps}"},
               {"role": "user", "content": "Begin this step."}]
        errors_in_row = 0
        for it in range(8):
            try: raw = await providers.complete(p, model, mem, temperature=0.2)
            except ProviderError as e:
                await q.put({"type": "step", "id": sid, "status": "failed", "note": str(e)}); step["status"] = "failed"; return
            try: act = parse_json_loose(raw)
            except Exception:
                errors_in_row += 1
                if errors_in_row > 2: step["status"] = "failed"; await q.put({"type": "step", "id": sid, "status": "failed", "note": "Model did not return valid JSON"}); return
                mem += [{"role": "assistant", "content": raw[:2000]}, {"role": "user", "content": "Invalid. Reply with exactly one JSON object as specified."}]; continue
            mem.append({"role": "assistant", "content": json.dumps(act)})
            if act.get("step_done"):
                results[sid] = str(act.get("summary", ""))[:2000]; step["status"] = "done"
                await q.put({"type": "step", "id": sid, "status": "done", "note": results[sid]}); return
            name, args = act.get("tool"), act.get("args", {})
            if not name: mem.append({"role": "user", "content": "No tool or step_done given."}); continue
            await q.put({"type": "tool_call", "step": sid, "tool": name, "args": args, "thought": act.get("thought", "")})
            res = await tools.execute(ctx, name, args, approved=False)
            if res.get("needs_approval"):
                aid = uuid.uuid4().hex; ev = asyncio.Event(); APPROVALS[aid] = {"event": ev, "approved": False, "uid": uid}
                await q.put({"type": "approval", "id": aid, "tool": name, "args": args, "step": sid})
                try: await asyncio.wait_for(ev.wait(), 600)
                except asyncio.TimeoutError: pass
                ok = APPROVALS.pop(aid)["approved"]
                if ok: res = await tools.execute(ctx, name, args, approved=True)
                else: res = {"ok": False, "error": "User DENIED this action. Do not retry it; choose another approach or finish."}
            actions.append({"step": sid, "tool": name, "args": args, "ok": res["ok"], "error": res.get("error")})
            await q.put({"type": "tool_result", "step": sid, "tool": name, "ok": res["ok"], "output": json.dumps(res.get("output", res.get("error")), default=str)[:1500]})
            errors_in_row = 0 if res["ok"] else errors_in_row + 1
            if errors_in_row >= 3: step["status"] = "failed"; await q.put({"type": "step", "id": sid, "status": "failed", "note": "Too many consecutive tool errors"}); return
            mem.append({"role": "user", "content": "Tool result:\n" + json.dumps(res, default=str)[:6000] + ("\nThe tool failed: diagnose and try a corrected call or a different approach." if not res["ok"] else "")})
        step["status"] = "failed"; await q.put({"type": "step", "id": sid, "status": "failed", "note": "Step iteration limit reached"})

    async def orchestrate():
        done = set(); pending = {s["id"]: s for s in steps}
        while pending:
            ready = [s for s in pending.values() if all(d in done or d not in pending and d not in {x['id'] for x in steps} for d in s["depends_on"])]
            if not ready: ready = list(pending.values())[:1]
            if not parallel: ready = ready[:1]
            await asyncio.gather(*[worker(s) for s in ready])
            for s in ready: pending.pop(s["id"]); done.add(s["id"])
        await q.put(None)
    task = asyncio.create_task(orchestrate())
    try:
        while True:
            ev = await q.get()
            if ev is None: break
            yield ev
    finally:
        if not task.done(): task.cancel()
    failed = [s for s in steps if s["status"] != "done"]
    yield {"type": "status", "text": "Verifying against the goal…"}
    ledger = "\n".join(f"- step {a['step']}: {a['tool']} {'OK' if a['ok'] else 'FAILED: ' + str(a['error'])}" for a in actions) or "(no tools were run)"
    summary_prompt = (f"Goal: {goal}\n\nStep outcomes:\n" + "\n".join(f"{s['id']}. {s['title']} -> {s['status']}: {results.get(s['id'],'')}" for s in steps) + f"\n\nVerified tool ledger:\n{ledger}\n\n"
                      "Write the final report for the user: what was accomplished, what failed or is incomplete, and where outputs are. Only claim what the ledger supports.")
    final = ""
    try:
        async for t in stream_with_retry(p, model, [{"role": "system", "content": BASE}, {"role": "user", "content": summary_prompt}], 0.3):
            final += t; yield {"type": "token", "text": t}
    except ProviderError as e: final += f"\n\n(Report generation failed: {e})"; yield {"type": "error", "message": str(e)}
    final += "\n\n---\n**Verified actions log**\n" + ledger + ("\n\n**Incomplete steps:** " + ", ".join(s['title'] for s in failed) if failed else "")
    meta = {"mode": "agent", "run_id": run_id, "plan": steps, "actions": actions, "model": model, "provider": p["name"]}
    mid = add_message(conv["id"], parent_id, "assistant", final, model_id, meta, uid)
    db.ex("UPDATE agent_runs SET status=?, state=?, updated=? WHERE id=?", ("completed" if not failed else "partial", json.dumps({"results": results, "actions": actions}), time.time(), run_id))
    yield {"type": "done", "message_id": mid, "model": model_id, "meta": meta, "content": final}
