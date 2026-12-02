import json, os, time, asyncio, secrets, shutil, re, io
from fastapi import FastAPI, Request, Response, HTTPException, UploadFile, File, Form, Depends
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Optional, List
from . import db, security, providers, engine, tools, sandbox, files as F, embed as E

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOADS = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "uploads")
app = FastAPI(title="Sage", docs_url=None, redoc_url=None, openapi_url=None)
COOKIE = "sage_session"
SECURE_COOKIE = os.environ.get("SAGE_SECURE_COOKIE", "0") == "1"
PUBLIC = bool(os.environ.get("SAGE_PUBLIC"))
if PUBLIC: COOKIE, SECURE_COOKIE = "__Host-sage_session", True   # hosted behind a shared-domain proxy

@app.middleware("http")
async def sec_headers(request: Request, call_next):
    # CSRF: state-changing API calls need the per-session token header
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path not in ("/api/auth/login", "/api/auth/register"):
        s = security.get_session(_tok(request))
        if s and request.headers.get("x-csrf-token") != s["csrf"]:
            return JSONResponse({"detail": "CSRF token missing or invalid"}, status_code=403)
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and not PUBLIC and request.headers.get("host") and origin.split("://", 1)[-1] != request.headers["host"]:
            return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    r = await call_next(request)
    r.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-src 'self' blob:; connect-src 'self'; media-src 'self' blob:; font-src 'self'; worker-src 'self'; manifest-src 'self'",
        "Permissions-Policy": "microphone=(self), camera=()"})
    if request.url.path.startswith("/api/"): r.headers["Cache-Control"] = "no-store"
    return r

def _tok(request):
    a = request.headers.get("authorization", "")
    return a[7:] if a.lower().startswith("bearer ") else request.cookies.get(COOKIE)

def user(request: Request):
    s = security.get_session(_tok(request))
    if not s: raise HTTPException(401, "Not authenticated")
    return {"id": s["user_id"], "csrf": s["csrf"]}

def rl(request, key, limit, window):
    ip = request.client.host if request.client else "?"
    if not security.limiter.hit(f"{key}:{ip}", limit, window): raise HTTPException(429, "Too many requests, slow down")

# ------------------------------------------------ auth
class Cred(BaseModel):
    username: str = Field(max_length=64); password: str = Field(max_length=256)
def _login_response(uid, username, response):
    tok, csrf = security.new_session(uid)
    response.set_cookie(COOKIE, tok, httponly=True, samesite="strict", secure=SECURE_COOKIE, max_age=security.SESSION_TTL, path="/")
    return {"username": username, "csrf": csrf, **({"token": tok} if PUBLIC else {})}
@app.post("/api/auth/register")
def register(c: Cred, request: Request, response: Response):
    rl(request, "reg", 10, 3600)
    err = security.validate_credentials(c.username, c.password)
    if err: raise HTTPException(400, err)
    if db.one("SELECT 1 FROM users WHERE username=? COLLATE NOCASE", (c.username,)): raise HTTPException(409, "Username taken")
    uid = db.ex("INSERT INTO users(username,pw_hash,created) VALUES(?,?,?)", (c.username, security.hash_pw(c.password), time.time()))
    return _login_response(uid, c.username, response)
@app.post("/api/auth/login")
def login(c: Cred, request: Request, response: Response):
    rl(request, "login", 10, 300)
    u = db.one("SELECT * FROM users WHERE username=? COLLATE NOCASE", (c.username,))
    ok = security.verify_pw(c.password, u["pw_hash"]) if u else security.verify_pw(c.password, "scrypt$16384$8$1$00$00")
    if not u or not ok: raise HTTPException(401, "Invalid username or password")
    return _login_response(u["id"], u["username"], response)
@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    t = _tok(request)
    if t: security.drop_session(t)
    response.delete_cookie(COOKIE, path="/"); return {"ok": True}
@app.get("/api/auth/me")
def me(u=Depends(user)):
    r = db.one("SELECT username FROM users WHERE id=?", (u["id"],)); return {"username": r["username"], "csrf": u["csrf"]}
class PwChange(BaseModel):
    old: str; new: str
@app.post("/api/auth/password")
def change_pw(b: PwChange, request: Request, u=Depends(user)):
    rl(request, "pw", 5, 300)
    r = db.one("SELECT * FROM users WHERE id=?", (u["id"],))
    if not security.verify_pw(b.old, r["pw_hash"]): raise HTTPException(401, "Current password incorrect")
    err = security.validate_credentials(r["username"], b.new)
    if err: raise HTTPException(400, err)
    db.ex("UPDATE users SET pw_hash=? WHERE id=?", (security.hash_pw(b.new), u["id"]))
    db.ex("DELETE FROM sessions WHERE user_id=? AND csrf!=?", (u["id"], u["csrf"])); return {"ok": True}
class DelAcct(BaseModel):
    password: str
@app.post("/api/account/delete")
def delete_account(b: DelAcct, response: Response, u=Depends(user)):
    r = db.one("SELECT * FROM users WHERE id=?", (u["id"],))
    if not security.verify_pw(b.password, r["pw_hash"]): raise HTTPException(401, "Password incorrect")
    _wipe_files(u["id"])
    for t in ("msg_fts", "chunk_fts"): db.ex(f"DELETE FROM {t} WHERE user_id=?", (u["id"],))
    db.ex("DELETE FROM users WHERE id=?", (u["id"],)); response.delete_cookie(COOKIE, path="/"); return {"ok": True}
def _wipe_files(uid):
    for d in (os.path.join(UPLOADS, str(uid)), tools.workspace(uid)): shutil.rmtree(d, ignore_errors=True)

# ------------------------------------------------ settings / providers / models
@app.get("/api/settings")
def get_settings(u=Depends(user)): return {**engine.get_settings(u["id"]), "personas": list(engine.PERSONAS)}
@app.put("/api/settings")
async def put_settings(request: Request, u=Depends(user)):
    b = await request.json(); s = engine.get_settings(u["id"])
    allowed = {"persona": str, "custom_instructions": str, "temperature": (int, float), "context_chars": int, "default_model": str, "use_memory": bool, "use_knowledge": bool, "voice": dict}
    for k, t in allowed.items():
        if k in b:
            if not isinstance(b[k], t): raise HTTPException(400, f"Invalid {k}")
            s[k] = b[k]
    if s["persona"] not in engine.PERSONAS and s["persona"] != "custom": raise HTTPException(400, "Unknown persona")
    s["temperature"] = max(0, min(2, float(s["temperature"]))); s["context_chars"] = max(2000, min(400000, int(s["context_chars"])))
    s["custom_instructions"] = s["custom_instructions"][:4000]
    db.ex("UPDATE users SET settings=? WHERE id=?", (json.dumps(s), u["id"])); return s

@app.get("/api/providers")
async def list_providers(u=Depends(user)):
    cfg = db.q("SELECT name,kind,base_url,enabled,(enc_key!='') AS has_key FROM providers WHERE user_id=?", (u["id"],))
    out = []; have = {c["name"] for c in cfg}
    ps = providers.user_providers(u["id"])
    res = await asyncio.gather(*[providers.list_models(p) for p in ps])
    for p, (models, err) in zip(ps, res):
        c = next((c for c in cfg if c["name"] == p["name"]), None)
        out.append({"name": p["name"], "kind": p["kind"], "base_url": p["base_url"], "has_key": bool(p["key"]), "from_env": c is None and p["name"] != "ollama", "models": models, "error": err, "available": err is None})
    return {"providers": out, "public": providers.PUBLIC, "presets": {} if providers.PUBLIC else {k: {"base_url": v["base_url"], "needs_key": v["needs_key"], "label": v["label"], "kind": v["kind"]} for k, v in providers.PRESETS.items()}}
class ProvIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9_-]{2,32}$"); kind: str; base_url: str = Field(max_length=300); api_key: Optional[str] = Field(default=None, max_length=500)
@app.post("/api/providers")
def save_provider(b: ProvIn, u=Depends(user)):
    if providers.PUBLIC: raise HTTPException(403, "This hosted site uses its free model only. Self-host Sage to connect your own providers.")
    if b.kind not in ("ollama", "openai", "anthropic"): raise HTTPException(400, "kind must be ollama, openai or anthropic")
    if not re.match(r"^https?://", b.base_url): raise HTTPException(400, "base_url must start with http(s)://")
    ex = db.one("SELECT * FROM providers WHERE user_id=? AND name=?", (u["id"], b.name))
    key = security.encrypt(b.api_key) if b.api_key else (ex["enc_key"] if ex else "")
    if ex: db.ex("UPDATE providers SET kind=?,base_url=?,enc_key=?,enabled=1 WHERE id=?", (b.kind, b.base_url, key, ex["id"]))
    else: db.ex("INSERT INTO providers(user_id,kind,name,base_url,enc_key) VALUES(?,?,?,?,?)", (u["id"], b.kind, b.name, b.base_url, key))
    return {"ok": True}
@app.delete("/api/providers/{name}")
def del_provider(name: str, u=Depends(user)): db.ex("DELETE FROM providers WHERE user_id=? AND name=?", (u["id"], name)); return {"ok": True}

# ------------------------------------------------ projects
class ProjIn(BaseModel):
    name: str = Field(min_length=1, max_length=80); description: str = Field(default="", max_length=500); instructions: str = Field(default="", max_length=4000)
@app.get("/api/projects")
def projects(u=Depends(user)): return db.q("SELECT * FROM projects WHERE user_id=? ORDER BY created DESC", (u["id"],))
@app.post("/api/projects")
def new_project(b: ProjIn, u=Depends(user)): return {"id": db.ex("INSERT INTO projects(user_id,name,description,instructions,created) VALUES(?,?,?,?,?)", (u["id"], b.name, b.description, b.instructions, time.time()))}
@app.put("/api/projects/{pid}")
def upd_project(pid: int, b: ProjIn, u=Depends(user)):
    db.ex("UPDATE projects SET name=?,description=?,instructions=? WHERE id=? AND user_id=?", (b.name, b.description, b.instructions, pid, u["id"])); return {"ok": True}
@app.delete("/api/projects/{pid}")
def del_project(pid: int, u=Depends(user)):
    db.ex("DELETE FROM projects WHERE id=? AND user_id=?", (pid, u["id"])); return {"ok": True}

# ------------------------------------------------ conversations
def own_conv(cid, uid):
    c = db.one("SELECT * FROM conversations WHERE id=? AND user_id=?", (cid, uid))
    if not c: raise HTTPException(404, "Conversation not found")
    return c
@app.get("/api/conversations")
def convs(project_id: Optional[int] = None, u=Depends(user)):
    if project_id: return db.q("SELECT id,title,mode,project_id,updated FROM conversations WHERE user_id=? AND project_id=? ORDER BY updated DESC", (u["id"], project_id))
    return db.q("SELECT id,title,mode,project_id,updated FROM conversations WHERE user_id=? ORDER BY updated DESC LIMIT 300", (u["id"],))
class ConvIn(BaseModel):
    title: str = "New chat"; mode: str = "chat"; project_id: Optional[int] = None
@app.post("/api/conversations")
def new_conv(b: ConvIn, u=Depends(user)):
    if b.project_id and not db.one("SELECT 1 FROM projects WHERE id=? AND user_id=?", (b.project_id, u["id"])): raise HTTPException(404, "Project not found")
    return {"id": db.ex("INSERT INTO conversations(user_id,project_id,title,mode,created,updated) VALUES(?,?,?,?,?,?)", (u["id"], b.project_id, b.title[:80], b.mode, time.time(), time.time()))}
@app.get("/api/conversations/{cid}")
def get_conv(cid: int, u=Depends(user)):
    c = own_conv(cid, u["id"]); allm = db.q("SELECT id,parent_id,role,content,model,meta,created FROM messages WHERE conv_id=? ORDER BY id", (cid,))
    for m in allm: m["meta"] = json.loads(m["meta"] or "{}")
    kids = {}
    for m in allm: kids.setdefault(m["parent_id"], []).append(m["id"])
    path = engine.branch(cid, c["leaf_id"]) if c["leaf_id"] else []
    ids = [m["id"] for m in path]; byid = {m["id"]: m for m in allm}
    out = []
    for i in ids:
        m = dict(byid[i]); sib = kids.get(byid[i]["parent_id"], []); m["siblings"] = sib; m["sibling_index"] = sib.index(i); out.append(m)
    return {**c, "messages": out}
@app.post("/api/conversations/{cid}/leaf/{mid}")
def switch_branch(cid: int, mid: int, u=Depends(user)):
    c = own_conv(cid, u["id"])
    if not db.one("SELECT 1 FROM messages WHERE id=? AND conv_id=?", (mid, cid)): raise HTTPException(404, "Message not found")
    # follow to the newest descendant on that branch
    cur = mid
    while True:
        k = db.one("SELECT id FROM messages WHERE parent_id=? AND conv_id=? ORDER BY id DESC LIMIT 1", (cur, cid))
        if not k: break
        cur = k["id"]
    db.ex("UPDATE conversations SET leaf_id=? WHERE id=?", (cur, cid)); return {"ok": True}
class Rename(BaseModel):
    title: Optional[str] = Field(default=None, max_length=80); project_id: Optional[int] = None; mode: Optional[str] = None
@app.patch("/api/conversations/{cid}")
def patch_conv(cid: int, b: Rename, u=Depends(user)):
    own_conv(cid, u["id"])
    if b.title is not None: db.ex("UPDATE conversations SET title=? WHERE id=?", (b.title, cid))
    if b.project_id is not None:
        if b.project_id and not db.one("SELECT 1 FROM projects WHERE id=? AND user_id=?", (b.project_id, u["id"])): raise HTTPException(404, "Project not found")
        db.ex("UPDATE conversations SET project_id=? WHERE id=?", (b.project_id or None, cid))
    if b.mode in ("chat", "code", "research", "agent"): db.ex("UPDATE conversations SET mode=? WHERE id=?", (b.mode, cid))
    return {"ok": True}
@app.delete("/api/conversations/{cid}")
def del_conv(cid: int, u=Depends(user)):
    own_conv(cid, u["id"]); db.ex("DELETE FROM msg_fts WHERE conv_id=?", (cid,)); db.ex("DELETE FROM conversations WHERE id=?", (cid,)); return {"ok": True}
@app.get("/api/search")
def search(q: str, u=Depends(user)):
    q = q.strip()[:200]
    if not q: return []
    terms = re.findall(r"\w+", q)[:8]
    if not terms: return []
    try: rows = db.q("SELECT conv_id,msg_id,snippet(msg_fts,0,'<mark>','</mark>','…',12) AS snip FROM msg_fts WHERE msg_fts MATCH ? AND user_id=? ORDER BY rank LIMIT 30", (" ".join(t + "*" for t in terms), u["id"]))
    except Exception: rows = []
    for r in rows: r["title"] = (db.one("SELECT title FROM conversations WHERE id=?", (r["conv_id"],)) or {}).get("title")
    return rows
@app.get("/api/conversations/{cid}/export")
def export_conv(cid: int, fmt: str = "md", u=Depends(user)):
    c = own_conv(cid, u["id"]); path = engine.branch(cid, c["leaf_id"]) if c["leaf_id"] else []
    if fmt == "json":
        return Response(json.dumps({"title": c["title"], "messages": [{"role": m["role"], "content": m["content"], "model": m["model"], "meta": json.loads(m["meta"])} for m in path]}, indent=2), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="chat-{cid}.json"'})
    md = f"# {c['title']}\n\n" + "\n\n".join(f"**{'You' if m['role']=='user' else 'Sage' + (' (' + m['model'] + ')' if m['model'] else '')}:**\n\n{m['content']}" for m in path)
    return Response(md, media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="chat-{cid}.md"'})

# ------------------------------------------------ chat streaming
class ChatIn(BaseModel):
    conversation_id: int; content: str = Field(max_length=100000); model: str; mode: str = "chat"
    parent_id: Optional[int] = None; doc_ids: List[int] = []; deep: bool = False; regenerate: bool = False; parallel: bool = True
def sse(gen):
    async def it():
        try:
            async for ev in gen: yield "data: " + json.dumps(ev, default=str) + "\n\n"
        except asyncio.CancelledError: raise
        except Exception as e: yield "data: " + json.dumps({"type": "error", "message": f"Internal error: {type(e).__name__}: {str(e)[:200]}"}) + "\n\n"
    return StreamingResponse(it(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
@app.post("/api/chat")
async def chat(b: ChatIn, request: Request, u=Depends(user)):
    rl(request, "chat", 60, 60)
    conv = own_conv(b.conversation_id, u["id"])
    if b.mode not in ("chat", "code", "research", "agent"): raise HTTPException(400, "Bad mode")
    for d in b.doc_ids:
        if not db.one("SELECT 1 FROM documents WHERE id=? AND user_id=?", (d, u["id"])): raise HTTPException(404, f"Document {d} not found")
    if b.regenerate:
        if not b.parent_id: raise HTTPException(400, "parent_id (the user message) required")
        parent = b.parent_id
        if not db.one("SELECT 1 FROM messages WHERE id=? AND conv_id=? AND role='user'", (parent, conv["id"])): raise HTTPException(404, "User message not found")
    else:
        pid = b.parent_id if b.parent_id is not None else conv["leaf_id"]   # edits pass the edited message's parent (0 = root) => new branch
        pid = pid or None
        if pid and not db.one("SELECT 1 FROM messages WHERE id=? AND conv_id=?", (pid, conv["id"])): raise HTTPException(404, "Parent not found")
        parent = engine.add_message(conv["id"], pid, "user", b.content, None, {"docs": b.doc_ids, "mode": b.mode}, u["id"])
    conv = own_conv(b.conversation_id, u["id"])
    async def gen():
        yield {"type": "user_message", "id": parent}
        if b.mode == "agent":
            async for e in engine.run_agent(u["id"], conv, parent, b.model, b.content, b.parallel): yield e
        else:
            async for e in engine.chat_events(u["id"], conv, parent, b.model, b.mode, b.deep): yield e
    return sse(gen())
@app.post("/api/approvals/{aid}")
async def approve(aid: str, request: Request, u=Depends(user)):
    b = await request.json(); a = engine.APPROVALS.get(aid)
    if not a or a["uid"] != u["id"]: raise HTTPException(404, "No such pending approval")
    a["approved"] = bool(b.get("approve")); a["event"].set(); return {"ok": True}

# ------------------------------------------------ memory
class MemIn(BaseModel):
    content: str = Field(min_length=1, max_length=1000); kind: str = "fact"; confidence: str = "stated"; project_id: Optional[int] = None; supersedes: Optional[int] = None
KINDS = {"fact", "preference", "decision", "project", "assumption"}
@app.get("/api/memories")
def mems(q: Optional[str] = None, include_archived: bool = False, u=Depends(user)):
    rows = db.q("SELECT id,kind,content,confidence,status,project_id,supersedes,created,updated,emb FROM memories WHERE user_id=? " + ("" if include_archived else "AND status='active' ") + "ORDER BY updated DESC", (u["id"],))
    if q:
        ranked = E.rank(q, rows, top=50, min_score=0.1); rows = [r for _, r in ranked]
    for r in rows: r.pop("emb", None)
    return rows
@app.post("/api/memories")
def add_mem(b: MemIn, u=Depends(user)):
    if b.kind not in KINDS: raise HTTPException(400, "Bad kind")
    if b.confidence not in ("stated", "inferred", "assumption"): raise HTTPException(400, "Bad confidence")
    mid = db.ex("INSERT INTO memories(user_id,project_id,kind,content,confidence,emb,supersedes,created,updated) VALUES(?,?,?,?,?,?,?,?,?)", (u["id"], b.project_id, b.kind, b.content, b.confidence, E.to_blob(E.embed(b.content)), b.supersedes, time.time(), time.time()))
    if b.supersedes: db.ex("UPDATE memories SET status='superseded',updated=? WHERE id=? AND user_id=?", (time.time(), b.supersedes, u["id"]))
    return {"id": mid}
@app.put("/api/memories/{mid}")
def upd_mem(mid: int, b: MemIn, u=Depends(user)):
    if b.kind not in KINDS: raise HTTPException(400, "Bad kind")
    db.ex("UPDATE memories SET content=?,kind=?,confidence=?,emb=?,updated=? WHERE id=? AND user_id=?", (b.content, b.kind, b.confidence, E.to_blob(E.embed(b.content)), time.time(), mid, u["id"])); return {"ok": True}
@app.delete("/api/memories/{mid}")
def del_mem(mid: int, u=Depends(user)): db.ex("DELETE FROM memories WHERE id=? AND user_id=?", (mid, u["id"])); return {"ok": True}
@app.delete("/api/memories")
def wipe_mem(u=Depends(user)): db.ex("DELETE FROM memories WHERE user_id=?", (u["id"],)); return {"ok": True}
class SuggestIn(BaseModel):
    conversation_id: int; model: str
@app.post("/api/memories/suggest")
async def suggest_mem(b: SuggestIn, u=Depends(user)):
    """Asks the selected model to PROPOSE memories. Nothing is saved until the user approves each one."""
    c = own_conv(b.conversation_id, u["id"]); path = engine.branch(c["id"], c["leaf_id"])[-8:]
    try: p, m = providers.resolve(u["id"], b.model)
    except providers.ProviderError as e: raise HTTPException(400, str(e))
    existing = [r["content"] for r in db.q("SELECT content FROM memories WHERE user_id=? AND status='active'", (u["id"],))][:40]
    txt = "\n".join(f"{x['role']}: {x['content'][:600]}" for x in path)
    prompt = ('From this conversation, propose durable memories worth saving about the USER (preferences, project info, decisions). Do not include anything the user did not say. '
              'Mark kind as one of fact|preference|decision|project|assumption and confidence stated|inferred. If a proposal updates an existing memory, put that memory text in "updates". Return ONLY JSON: {"proposals":[{"content":"","kind":"","confidence":"","updates":null}]}.\n\nExisting memories:\n' + "\n".join("- " + e for e in existing) + "\n\nConversation:\n" + txt)
    try:
        out = await providers.complete(p, m, [{"role": "user", "content": prompt}], temperature=0.1)
        props = engine.parse_json_loose(out)["proposals"]
    except providers.ProviderError as e: raise HTTPException(502, str(e))
    except Exception: raise HTTPException(502, "The model did not return valid proposals")
    allm = db.q("SELECT id,content FROM memories WHERE user_id=? AND status='active'", (u["id"],))
    clean = []
    for p_ in props[:8]:
        if not isinstance(p_, dict) or not isinstance(p_.get("content"), str): continue
        sup = next((x["id"] for x in allm if p_.get("updates") and x["content"].strip() == str(p_["updates"]).strip()), None)
        clean.append({"content": p_["content"][:500], "kind": p_.get("kind") if p_.get("kind") in KINDS else "fact", "confidence": p_.get("confidence") if p_.get("confidence") in ("stated", "inferred", "assumption") else "inferred", "supersedes": sup})
    return {"proposals": clean, "model": b.model}

# ------------------------------------------------ documents / knowledge
def _index(uid, doc_id, text):
    for i, ch in enumerate(E.chunk_text(text)):
        cid = db.ex("INSERT INTO chunks(doc_id,user_id,idx,text,emb) VALUES(?,?,?,?,?)", (doc_id, uid, i, ch, E.to_blob(E.embed(ch))))
        db.ex("INSERT INTO chunk_fts(text,chunk_id,user_id) VALUES(?,?,?)", (ch, cid, uid))
@app.post("/api/documents")
async def upload(request: Request, file: UploadFile = File(...), collection_id: Optional[int] = Form(None), project_id: Optional[int] = Form(None), u=Depends(user)):
    rl(request, "upload", 40, 600)
    data = await file.read(F.MAX_BYTES + 1)
    name = security.safe_filename(file.filename)
    try: parsed = F.parse(name, data)
    except ValueError as e: raise HTTPException(400, str(e))
    if collection_id and not db.one("SELECT 1 FROM collections WHERE id=? AND user_id=?", (collection_id, u["id"])): raise HTTPException(404, "Collection not found")
    d = os.path.join(UPLOADS, str(u["id"])); os.makedirs(d, exist_ok=True)
    stored = os.path.join(d, secrets.token_hex(12) + os.path.splitext(name)[1].lower())
    with open(stored, "wb") as f: f.write(data)
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}.get(os.path.splitext(name.lower())[1], "application/octet-stream")
    did = db.ex("INSERT INTO documents(user_id,collection_id,project_id,name,kind,mime,size,text,meta,stored_path,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (u["id"], collection_id, project_id, name, parsed["kind"], mime, len(data), parsed["text"], json.dumps(parsed["meta"]), stored, time.time()))
    _index(u["id"], did, parsed["text"])
    return {"id": did, "name": name, "kind": parsed["kind"], "meta": parsed["meta"], "chars": len(parsed["text"]), "chunks": len(E.chunk_text(parsed["text"]))}
class NoteIn(BaseModel):
    title: str = Field(min_length=1, max_length=120); text: str = Field(min_length=1, max_length=200000); collection_id: Optional[int] = None; project_id: Optional[int] = None
@app.post("/api/notes")
def add_note(b: NoteIn, u=Depends(user)):
    did = db.ex("INSERT INTO documents(user_id,collection_id,project_id,name,kind,mime,size,text,meta,stored_path,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (u["id"], b.collection_id, b.project_id, b.title, "note", "text/plain", len(b.text), b.text, "{}", None, time.time()))
    _index(u["id"], did, b.text); return {"id": did}
@app.get("/api/documents")
def docs(collection_id: Optional[int] = None, u=Depends(user)):
    sql = "SELECT id,name,kind,size,collection_id,project_id,meta,created FROM documents WHERE user_id=?"; a = [u["id"]]
    if collection_id: sql += " AND collection_id=?"; a.append(collection_id)
    rows = db.q(sql + " ORDER BY created DESC", a)
    for r in rows: r["meta"] = json.loads(r["meta"] or "{}")
    return rows
@app.get("/api/documents/{did}")
def doc(did: int, u=Depends(user)):
    d = db.one("SELECT id,name,kind,size,text,meta,collection_id FROM documents WHERE id=? AND user_id=?", (did, u["id"]))
    if not d: raise HTTPException(404, "Not found")
    d["meta"] = json.loads(d["meta"] or "{}"); return d
@app.get("/api/documents/{did}/raw")
def doc_raw(did: int, u=Depends(user)):
    d = db.one("SELECT * FROM documents WHERE id=? AND user_id=?", (did, u["id"]))
    if not d or not d["stored_path"]: raise HTTPException(404, "Not found")
    return FileResponse(d["stored_path"], media_type=d["mime"] if d["kind"] == "image" else "application/octet-stream", filename=d["name"] if d["kind"] != "image" else None)
@app.delete("/api/documents/{did}")
def del_doc(did: int, u=Depends(user)):
    d = db.one("SELECT * FROM documents WHERE id=? AND user_id=?", (did, u["id"]))
    if not d: raise HTTPException(404, "Not found")
    for c in db.q("SELECT id FROM chunks WHERE doc_id=?", (did,)): db.ex("DELETE FROM chunk_fts WHERE chunk_id=?", (c["id"],))
    db.ex("DELETE FROM documents WHERE id=?", (did,))
    if d["stored_path"] and os.path.exists(d["stored_path"]): os.remove(d["stored_path"])
    return {"ok": True}
@app.get("/api/knowledge/search")
def kb_search(q: str, collection_id: Optional[int] = None, project_id: Optional[int] = None, u=Depends(user)):
    return tools.knowledge_search(u["id"], q[:500], 8, project_id=project_id, collection_id=collection_id)
class ColIn(BaseModel):
    name: str = Field(min_length=1, max_length=80); project_id: Optional[int] = None
@app.get("/api/collections")
def cols(u=Depends(user)): return db.q("SELECT c.*,(SELECT COUNT(*) FROM documents d WHERE d.collection_id=c.id) AS docs FROM collections c WHERE user_id=?", (u["id"],))
@app.post("/api/collections")
def new_col(b: ColIn, u=Depends(user)): return {"id": db.ex("INSERT INTO collections(user_id,project_id,name,created) VALUES(?,?,?,?)", (u["id"], b.project_id, b.name, time.time()))}
@app.delete("/api/collections/{cid}")
def del_col(cid: int, u=Depends(user)): db.ex("DELETE FROM collections WHERE id=? AND user_id=?", (cid, u["id"])); return {"ok": True}

# ------------------------------------------------ tools / sandbox / workspace
@app.get("/api/tools")
def tool_catalog(u=Depends(user)): return {"tools": tools.catalog(u["id"]), "sandbox": sandbox.availability()}
@app.get("/api/tools/logs")
def tool_logs(u=Depends(user)): return db.q("SELECT id,tool,args,ok,output,ms,created FROM tool_logs WHERE user_id=? ORDER BY id DESC LIMIT 100", (u["id"],))
class ToolRun(BaseModel):
    tool: str; args: dict = {}; approved: bool = False
@app.post("/api/tools/run")
async def run_tool(b: ToolRun, request: Request, u=Depends(user)):
    rl(request, "tool", 60, 60)
    return await tools.execute({"uid": u["id"]}, b.tool, b.args, approved=b.approved)
class RunIn(BaseModel):
    language: str; code: str = Field(max_length=200000); stdin: str = Field(default="", max_length=20000); approved: bool = False
@app.post("/api/code/run")
async def code_run(b: RunIn, request: Request, u=Depends(user)):
    rl(request, "run", 30, 60)
    if not b.approved: raise HTTPException(403, "Execution requires explicit approval")
    return await tools.execute({"uid": u["id"]}, "run_code", {"language": b.language, "code": b.code, "stdin": b.stdin}, approved=True)
@app.get("/api/workspace")
async def ws_list(u=Depends(user)): return (await tools.execute({"uid": u["id"]}, "file_list", {"path": "."}))["output"]
@app.get("/api/workspace/file")
async def ws_read(path: str, u=Depends(user)):
    r = await tools.execute({"uid": u["id"]}, "file_read", {"path": path})
    if not r["ok"]: raise HTTPException(404, r["error"])
    return r["output"]
class WsWrite(BaseModel):
    path: str = Field(max_length=200); content: str = Field(max_length=2000000)
@app.put("/api/workspace/file")
async def ws_write(b: WsWrite, u=Depends(user)):   # user-initiated edit through the editor UI = explicit approval
    r = await tools.execute({"uid": u["id"]}, "file_write", b.model_dump(), approved=True)
    if not r["ok"]: raise HTTPException(400, r["error"])
    return r["output"]
@app.delete("/api/workspace/file")
async def ws_del(path: str, u=Depends(user)):
    r = await tools.execute({"uid": u["id"]}, "file_delete", {"path": path}, approved=True)
    if not r["ok"]: raise HTTPException(400, r["error"])
    return r["output"]
@app.get("/api/workspace/download")
def ws_dl(path: str, u=Depends(user)):
    try: p = tools.safe_path(u["id"], path)
    except tools.ToolError: raise HTTPException(400, "Bad path")
    if not os.path.isfile(p): raise HTTPException(404, "Not found")
    return FileResponse(p, filename=os.path.basename(p))
@app.post("/api/workspace/analyze")
async def ws_analyze(u=Depends(user)): return await tools.execute({"uid": u["id"]}, "repo_analyze", {"path": "."})
class CTool(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,30}$"); description: str = Field(max_length=300); code: str = Field(max_length=20000)
@app.get("/api/custom_tools")
def ctools(u=Depends(user)): return db.q("SELECT * FROM custom_tools WHERE user_id=?", (u["id"],))
@app.post("/api/custom_tools")
def new_ctool(b: CTool, u=Depends(user)):
    db.ex("INSERT OR REPLACE INTO custom_tools(user_id,name,description,code) VALUES(?,?,?,?)", (u["id"], b.name, b.description, b.code)); return {"ok": True}
@app.delete("/api/custom_tools/{name}")
def del_ctool(name: str, u=Depends(user)): db.ex("DELETE FROM custom_tools WHERE user_id=? AND name=?", (u["id"], name)); return {"ok": True}

# ------------------------------------------------ advanced: schedules, workflows, graph, usage, data
class SchedIn(BaseModel):
    name: str = Field(max_length=80); prompt: str = Field(max_length=4000); model: str; interval_min: int = Field(ge=5, le=10080); approved: bool
@app.get("/api/schedules")
def scheds(u=Depends(user)): return db.q("SELECT * FROM schedules WHERE user_id=?", (u["id"],))
@app.post("/api/schedules")
def new_sched(b: SchedIn, u=Depends(user)):
    if providers.PUBLIC: raise HTTPException(403, "Recurring tasks are disabled on the hosted site")
    if not b.approved: raise HTTPException(400, "You must explicitly approve recurring execution")
    return {"id": db.ex("INSERT INTO schedules(user_id,name,prompt,model,interval_min,approved,created) VALUES(?,?,?,?,?,1,?)", (u["id"], b.name, b.prompt, b.model, b.interval_min, time.time()))}
@app.delete("/api/schedules/{sid}")
def del_sched(sid: int, u=Depends(user)): db.ex("DELETE FROM schedules WHERE id=? AND user_id=?", (sid, u["id"])); return {"ok": True}
async def scheduler_loop():
    while True:
        await asyncio.sleep(30)
        try:
            for s in db.q("SELECT * FROM schedules WHERE enabled=1 AND approved=1"):
                if (s["last_run"] or 0) + s["interval_min"] * 60 > time.time(): continue
                db.ex("UPDATE schedules SET last_run=? WHERE id=?", (time.time(), s["id"]))
                try:
                    p, m = providers.resolve(s["user_id"], s["model"]); out = await providers.complete(p, m, [{"role": "system", "content": engine.BASE}, {"role": "user", "content": s["prompt"]}])
                    res = f"[{s['model']}] " + out
                except Exception as e: res = "FAILED: " + str(e)[:300]
                db.ex("UPDATE schedules SET last_result=? WHERE id=?", (res[:5000], s["id"]))
        except Exception: pass
@app.on_event("startup")
async def _start(): asyncio.create_task(scheduler_loop())
class WfIn(BaseModel):
    name: str = Field(max_length=80); steps: List[str] = Field(min_length=1, max_length=10)
@app.get("/api/workflows")
def wfs(u=Depends(user)):
    r = db.q("SELECT * FROM workflows WHERE user_id=?", (u["id"],))
    for x in r: x["steps"] = json.loads(x["steps"])
    return r
@app.post("/api/workflows")
def new_wf(b: WfIn, u=Depends(user)): return {"id": db.ex("INSERT INTO workflows(user_id,name,steps,created) VALUES(?,?,?,?)", (u["id"], b.name, json.dumps([s[:2000] for s in b.steps]), time.time()))}
@app.delete("/api/workflows/{wid}")
def del_wf(wid: int, u=Depends(user)): db.ex("DELETE FROM workflows WHERE id=? AND user_id=?", (wid, u["id"])); return {"ok": True}
class WfRun(BaseModel):
    model: str; input: str = Field(default="", max_length=20000)
@app.post("/api/workflows/{wid}/run")
async def run_wf(wid: int, b: WfRun, u=Depends(user)):
    w = db.one("SELECT * FROM workflows WHERE id=? AND user_id=?", (wid, u["id"]))
    if not w: raise HTTPException(404, "Not found")
    try: p, m = providers.resolve(u["id"], b.model)
    except providers.ProviderError as e: raise HTTPException(400, str(e))
    async def gen():
        prev = b.input
        for i, step in enumerate(json.loads(w["steps"]), 1):
            yield {"type": "status", "text": f"Step {i}"}
            prompt = step.replace("{{input}}", prev) if "{{input}}" in step else f"{step}\n\nInput:\n{prev}"
            out = ""
            try:
                async for t in providers.stream_chat(p, m, [{"role": "system", "content": engine.BASE}, {"role": "user", "content": prompt}]): out += t; yield {"type": "token", "text": t}
            except providers.ProviderError as e: yield {"type": "error", "message": f"Step {i} failed: {e}"}; return
            prev = out; yield {"type": "token", "text": "\n\n---\n\n"}
        yield {"type": "done", "model": b.model}
    return sse(gen())
@app.get("/api/graph")
def graph(u=Depends(user)):
    nodes, edges = [], []; uid = u["id"]
    for p in db.q("SELECT id,name FROM projects WHERE user_id=?", (uid,)): nodes.append({"id": f"p{p['id']}", "label": p["name"], "type": "project"})
    for c in db.q("SELECT id,title,project_id FROM conversations WHERE user_id=? ORDER BY updated DESC LIMIT 40", (uid,)):
        nodes.append({"id": f"c{c['id']}", "label": c["title"], "type": "conversation"})
        if c["project_id"]: edges.append({"from": f"c{c['id']}", "to": f"p{c['project_id']}", "rel": "in"})
    for d in db.q("SELECT id,name,project_id,collection_id FROM documents WHERE user_id=? LIMIT 60", (uid,)):
        nodes.append({"id": f"d{d['id']}", "label": d["name"], "type": "document"})
        if d["project_id"]: edges.append({"from": f"d{d['id']}", "to": f"p{d['project_id']}", "rel": "in"})
        if d["collection_id"]: edges.append({"from": f"d{d['id']}", "to": f"k{d['collection_id']}", "rel": "in"})
    for k in db.q("SELECT id,name FROM collections WHERE user_id=?", (uid,)): nodes.append({"id": f"k{k['id']}", "label": k["name"], "type": "collection"})
    mems = db.q("SELECT id,content,project_id,kind,emb,supersedes FROM memories WHERE user_id=? AND status='active' LIMIT 60", (uid,))
    for m in mems:
        nodes.append({"id": f"m{m['id']}", "label": m["content"][:40], "type": "memory:" + m["kind"]})
        if m["project_id"]: edges.append({"from": f"m{m['id']}", "to": f"p{m['project_id']}", "rel": "about"})
    import numpy as np
    for i, a in enumerate(mems):                      # edges between semantically similar memories
        for b in mems[i+1:]:
            if float(E.from_blob(a["emb"]) @ E.from_blob(b["emb"])) > 0.45: edges.append({"from": f"m{a['id']}", "to": f"m{b['id']}", "rel": "similar"})
    return {"nodes": nodes, "edges": edges}
@app.get("/api/usage")
def usage(u=Depends(user)):
    return {"by_model": db.q("SELECT model,COUNT(*) AS requests,SUM(ok) AS ok,SUM(prompt_chars) AS prompt_chars,SUM(completion_chars) AS completion_chars,CAST(AVG(ms) AS INT) AS avg_ms FROM usage WHERE user_id=? GROUP BY model", (u["id"],)),
            "by_mode": db.q("SELECT mode,COUNT(*) AS requests FROM usage WHERE user_id=? GROUP BY mode", (u["id"],)),
            "tool_calls": db.q("SELECT tool,COUNT(*) AS calls,SUM(ok) AS ok FROM tool_logs WHERE user_id=? GROUP BY tool", (u["id"],)),
            "counts": {"conversations": db.one("SELECT COUNT(*) n FROM conversations WHERE user_id=?", (u["id"],))["n"], "memories": db.one("SELECT COUNT(*) n FROM memories WHERE user_id=?", (u["id"],))["n"], "documents": db.one("SELECT COUNT(*) n FROM documents WHERE user_id=?", (u["id"],))["n"]},
            "note": "Token counts are not reported by all providers; character counts are shown instead."}
@app.get("/api/data/export")
def data_export(u=Depends(user)):
    uid = u["id"]
    out = {t: db.q(f"SELECT * FROM {t} WHERE user_id=?", (uid,)) for t in ("projects", "conversations", "documents", "collections", "schedules", "custom_tools", "workflows")}
    out["memories"] = db.q("SELECT id,kind,content,confidence,status,created,updated FROM memories WHERE user_id=?", (uid,))
    for d in out["documents"]: d.pop("stored_path", None)
    out["messages"] = db.q("SELECT m.* FROM messages m JOIN conversations c ON c.id=m.conv_id WHERE c.user_id=?", (uid,))
    return Response(json.dumps(out, default=str, indent=1), media_type="application/json", headers={"Content-Disposition": 'attachment; filename="sage-export.json"'})
class Wipe(BaseModel):
    what: str
@app.post("/api/data/wipe")
def data_wipe(b: Wipe, u=Depends(user)):
    uid = u["id"]
    if b.what == "conversations": db.ex("DELETE FROM msg_fts WHERE user_id=?", (uid,)); db.ex("DELETE FROM conversations WHERE user_id=?", (uid,))
    elif b.what == "memories": db.ex("DELETE FROM memories WHERE user_id=?", (uid,))
    elif b.what == "documents":
        db.ex("DELETE FROM chunk_fts WHERE user_id=?", (uid,)); db.ex("DELETE FROM documents WHERE user_id=?", (uid,)); shutil.rmtree(os.path.join(UPLOADS, str(uid)), ignore_errors=True)
    elif b.what == "logs": db.ex("DELETE FROM tool_logs WHERE user_id=?", (uid,)); db.ex("DELETE FROM usage WHERE user_id=?", (uid,))
    elif b.what == "workspace": shutil.rmtree(tools.workspace(uid), ignore_errors=True)
    else: raise HTTPException(400, "what must be conversations|memories|documents|logs|workspace")
    return {"ok": True}

# ------------------------------------------------ static / PWA
@app.get("/api/health")
def health(): return {"ok": True, "app": "Sage"}
@app.get("/")
def index(): return FileResponse(os.path.join(ROOT, "static", "index.html"), headers={"Cache-Control": "no-cache"})
@app.get("/sw.js")
def sw(): return FileResponse(os.path.join(ROOT, "static", "sw.js"), media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})
app.mount("/static", StaticFiles(directory=os.path.join(ROOT, "static")), name="static")
