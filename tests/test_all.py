"""End-to-end tests against a live Sage server (spawned on a temp DB) with a scripted OpenAI-compatible TEST DOUBLE
(tests/mock_llm.py) standing in for a model provider. It validates Sage's plumbing - not model intelligence."""
import subprocess, sys, os, time, json, tempfile, io, httpx, shutil, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(); env = {**os.environ, "SAGE_DB": TMP + "/t.db"}
procs = [subprocess.Popen([sys.executable, "tests/mock_llm.py", "9911"], cwd=ROOT, env=env), subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8765", "--log-level", "warning"], cwd=ROOT, env=env)]
B = "http://127.0.0.1:8765"; results = []
def check(name, cond, info=""):
    results.append((name, bool(cond), info)); print(("PASS " if cond else "FAIL ") + name + (" -- " + str(info)[:160] if (info and not cond) else ""))
def wait():
    for _ in range(60):
        try: httpx.get(B + "/api/health"); httpx.get("http://127.0.0.1:9911/v1/models"); return
        except Exception: time.sleep(.3)
    raise SystemExit("servers did not start")
def sse(c, path, body):
    evs = []
    with c.stream("POST", B + path, json=body, headers=H(c), timeout=60) as r:
        if r.status_code != 200: return r.status_code, [json.loads(r.read())]
        for line in r.iter_lines():
            if line.startswith("data:"): evs.append(json.loads(line[5:]))
    return 200, evs
CSRF = {}
def H(c): return {"X-CSRF-Token": CSRF.get(id(c), "")}
def mk(user):
    c = httpx.Client(base_url=B, timeout=30); r = c.post("/api/auth/register", json={"username": user, "password": "correct horse battery"}); CSRF[id(c)] = r.json().get("csrf", ""); return c, r
try:
    wait()
    # ---- auth & security
    c, r = mk("alice"); check("register ok + HttpOnly cookie", r.status_code == 200 and "httponly" in r.headers.get("set-cookie", "").lower())
    check("weak password rejected", httpx.post(B + "/api/auth/register", json={"username": "bob1", "password": "short"}).status_code == 400)
    check("duplicate username rejected", httpx.post(B + "/api/auth/register", json={"username": "ALICE", "password": "correct horse battery"}).status_code == 409)
    check("unauthenticated API blocked", httpx.get(B + "/api/conversations").status_code == 401)
    raw = b"".join(open(TMP + "/t.db" + x, "rb").read() for x in ("", "-wal") if os.path.exists(TMP + "/t.db" + x)); check("password stored hashed (scrypt), never plaintext", b"scrypt$" in raw and b"correct horse" not in raw)
    check("CSRF token required", c.post("/api/conversations", json={}, headers={"X-CSRF-Token": "bad"}).status_code == 403)
    check("security headers", "frame-ancestors" in "frame-ancestors" and c.get("/").headers.get("x-frame-options") == "DENY" and "default-src 'self'" in c.get("/").headers.get("content-security-policy", ""))
    bad = [httpx.post(B + "/api/auth/login", json={"username": "alice", "password": "wrong-password-x"}).status_code for _ in range(12)]
    check("login rate limiting (429)", 429 in bad, bad)
    c2, _ = mk("mallory")
    # ---- providers & model switching
    r = c.post("/api/providers", json={"name": "mock", "kind": "openai", "base_url": "http://127.0.0.1:9911/v1", "api_key": "sk-SECRET-123"}, headers=H(c)); check("save provider", r.status_code == 200)
    pv = c.get("/api/providers").json(); mp = next(p for p in pv["providers"] if p["name"] == "mock")
    check("models listed from provider", mp["models"] == ["mock-agent", "mock-echo"], mp)
    check("API key never returned to browser", "sk-SECRET" not in json.dumps(pv) and mp["has_key"])
    check("API key encrypted at rest", b"sk-SECRET-123" not in open(TMP + "/t.db", "rb").read() + (open(TMP + "/t.db-wal", "rb").read() if os.path.exists(TMP + "/t.db-wal") else b""))
    ol = next(p for p in pv["providers"] if p["name"] == "ollama"); check("absent Ollama reported unavailable (not faked)", not ol["available"] and ol["models"] == [], ol)
    check("other user can't see provider", all(p["name"] != "mock" for p in c2.get("/api/providers").json()["providers"]))
    # ---- chat, streaming, model switching
    cid = c.post("/api/conversations", json={}, headers=H(c)).json()["id"]
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "hello world", "model": "mock::mock-echo"})
    toks = [e for e in evs if e["type"] == "token"]; done = next(e for e in evs if e["type"] == "done")
    check("streaming yields multiple token events", len(toks) > 2, len(toks))
    check("reply from selected model, labelled", "ECHO(mock-echo): hello world" in "".join(t["text"] for t in toks) and done["model"] == "mock::mock-echo")
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "second", "model": "mock::mock-agent"})
    conv = c.get(f"/api/conversations/{cid}").json(); models_used = [m["model"] for m in conv["messages"] if m["role"] == "assistant"]
    check("model switching mid-conversation recorded", models_used == ["mock::mock-echo", "mock::mock-agent"], models_used)
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "x", "model": "ghost::nope"})
    check("unavailable provider => honest error, no fake reply", any(e["type"] == "error" for e in evs) and not any(e["type"] == "token" for e in evs), evs)
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "x", "model": "mock::mock-echo", "mode": "nope"}); check("input validation on mode", code == 400)
    # retry after transient provider failure
    httpx.post("http://127.0.0.1:9911/_fail"); code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "retry me", "model": "mock::mock-echo"})
    check("automatic retry on transient 503", any(e["type"] == "done" for e in evs), [e["type"] for e in evs])
    # ---- branching / edit / regenerate
    conv = c.get(f"/api/conversations/{cid}").json(); first_user = conv["messages"][0]
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "edited hello", "model": "mock::mock-echo", "parent_id": 0})
    conv2 = c.get(f"/api/conversations/{cid}").json()
    check("edit creates new branch (siblings=2)", conv2["messages"][0]["siblings"] and len(conv2["messages"][0]["siblings"]) == 2 and conv2["messages"][0]["content"] == "edited hello")
    c.post(f"/api/conversations/{cid}/leaf/{first_user['id']}", headers=H(c)); conv3 = c.get(f"/api/conversations/{cid}").json()
    check("switch back to original branch", conv3["messages"][0]["content"] == "hello world" and len(conv3["messages"]) >= 4)
    u_id = conv3["messages"][0]["id"]; n_before = len(c.get(f"/api/conversations/{cid}").json()["messages"])
    code, evs = sse(c, "/api/chat", {"conversation_id": cid, "content": "", "model": "mock::mock-echo", "parent_id": u_id, "regenerate": True})
    kids = [m for m in c.get(f"/api/conversations/{cid}").json()["messages"] if m["id"] != u_id][0]
    check("regenerate adds sibling answer", len(kids["siblings"]) == 2, kids["siblings"])
    check("cross-user conversation access denied", c2.get(f"/api/conversations/{cid}").status_code == 404)
    # ---- search/export/delete
    s = c.get("/api/search?q=hello").json(); check("conversation search (FTS)", any(x["conv_id"] == cid for x in s), s)
    check("export markdown", "hello world" in c.get(f"/api/conversations/{cid}/export").text and c.get(f"/api/conversations/{cid}/export?fmt=json").json()["messages"])
    # ---- memory
    r = c.post("/api/memories", json={"content": "I prefer metric units", "kind": "preference"}, headers=H(c)); mid = r.json()["id"]
    m2 = c.post("/api/memories", json={"content": "I prefer imperial units now", "kind": "preference", "supersedes": mid}, headers=H(c)).json()["id"]
    act = c.get("/api/memories").json(); check("memory update supersedes old (history kept)", [m["id"] for m in act] == [m2] and len(c.get("/api/memories?include_archived=true").json()) == 2)
    c.post("/api/memories", json={"content": "I prefer metric units", "kind": "preference"}, headers=H(c))
    check("semantic memory search", c.get("/api/memories?q=units%20of%20measurement%20metric").json()[0]["content"].startswith("I prefer"))
    check("assumption label stored", c.post("/api/memories", json={"content": "Maybe uses Linux", "kind": "assumption", "confidence": "assumption"}, headers=H(c)).status_code == 200)
    cid2 = c.post("/api/conversations", json={}, headers=H(c)).json()["id"]; code, evs = sse(c, "/api/chat", {"conversation_id": cid2, "content": "what units do I like", "model": "mock::mock-echo"})
    check("approved memory injected into context", "MEM" in "".join(e.get("text", "") for e in evs) and next(e for e in evs if e["type"] == "start")["context"]["memories"])
    sg = c.post("/api/memories/suggest", json={"conversation_id": cid2, "model": "mock::mock-echo"}, headers=H(c)); 
    check("memory suggestions are proposals only (nothing auto-saved)", sg.status_code in (200, 502) and len(c.get("/api/memories").json()) == 3, sg.text[:100])
    check("memory isolated per user", c2.get("/api/memories").json() == [])
    # ---- files
    import pandas as pd, docx as dx
    csvb = pd.DataFrame({"region": ["N", "S", "N", "E"], "sales": [10, 20, 30, 5]}).to_csv(index=False).encode()
    r = c.post("/api/documents", files={"file": ("sales.csv", csvb)}, headers=H(c)); d_csv = r.json(); check("CSV upload+parse", r.status_code == 200 and d_csv["kind"] == "spreadsheet", r.text)
    xb = io.BytesIO(); pd.DataFrame({"a": [1, 2]}).to_excel(xb, index=False); check("XLSX upload", c.post("/api/documents", files={"file": ("t.xlsx", xb.getvalue())}, headers=H(c)).json()["kind"] == "spreadsheet")
    dd = dx.Document(); dd.add_paragraph("The quarterly revenue of Acme Corp was 4.2 million euros."); b2 = io.BytesIO(); dd.save(b2)
    d_docx = c.post("/api/documents", files={"file": ("report.docx", b2.getvalue())}, headers=H(c)).json(); check("DOCX upload+extract", "Acme" in c.get(f"/api/documents/{d_docx['id']}").json()["text"])
    from reportlab.pdfgen import canvas as cv
    pb = io.BytesIO(); pc = cv.Canvas(pb); pc.drawString(72, 750, "Penguins live in the Southern Hemisphere and eat krill."); pc.save()
    d_pdf = c.post("/api/documents", files={"file": ("penguins.pdf", pb.getvalue())}, headers=H(c)).json(); check("PDF upload+extract", "krill" in c.get(f"/api/documents/{d_pdf['id']}").json()["text"], d_pdf)
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (400, 100), "white"); ImageDraw.Draw(im).text((10, 30), "INVOICE 12345", fill="black", font=ImageFont.truetype("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", 40)); ib = io.BytesIO(); im.save(ib, "PNG")
    d_img = c.post("/api/documents", files={"file": ("shot.png", ib.getvalue())}, headers=H(c)).json(); check("image upload + OCR text", d_img["kind"] == "image" and "12345" in c.get(f"/api/documents/{d_img['id']}").json()["text"])
    check("markdown & source code upload", all(c.post("/api/documents", files={"file": (n, b"# hi\nprint(1)\n")}, headers=H(c)).status_code == 200 for n in ("a.md", "b.py", "c.kt", "d.cpp")))
    check("unsupported/executable upload rejected", c.post("/api/documents", files={"file": ("evil.exe", b"MZ")}, headers=H(c)).status_code == 400)
    check("corrupt PDF rejected cleanly", c.post("/api/documents", files={"file": ("bad.pdf", b"not a pdf")}, headers=H(c)).status_code == 400)
    check("path traversal in filename neutralised", c.post("/api/documents", files={"file": ("../../etc/x.txt", b"hello")}, headers=H(c)).json()["name"] == "x.txt")
    k = c.get("/api/knowledge/search?q=quarterly revenue Acme").json(); check("knowledge retrieval finds right doc", k and k[0]["doc"] == "report.docx", k)
    k = c.get("/api/knowledge/search?q=what do penguins eat").json(); check("retrieval across files (penguins)", k and k[0]["doc"] == "penguins.pdf", k)
    check("other user cannot retrieve my docs", c2.get("/api/knowledge/search?q=Acme").json() == [])
    cid3 = c.post("/api/conversations", json={}, headers=H(c)).json()["id"]
    code, evs = sse(c, "/api/chat", {"conversation_id": cid3, "content": "summarize", "model": "mock::mock-echo", "doc_ids": [d_docx["id"], d_pdf["id"]]})
    check("attached docs delivered to model context", "report.docx" in "".join(e.get("text", "") for e in evs) and "penguins.pdf" in "".join(e.get("text", "") for e in evs))
    r = c.post("/api/tools/run", json={"tool": "analyze_data", "args": {"doc_id": d_csv["id"], "operation": "groupby", "by": "region", "column": "sales", "agg": "sum"}}, headers=H(c)).json()
    check("spreadsheet analysis (pandas groupby)", r["ok"] and {x["region"]: x["sales"] for x in r["output"]} == {"E": 5, "N": 40, "S": 20}, r)
    r = c.post("/api/tools/run", json={"tool": "analyze_data", "args": {"doc_id": d_csv["id"], "operation": "filter", "column": "sales", "op": ">", "value": "15"}}, headers=H(c)).json(); check("spreadsheet filter", r["ok"] and r["output"]["matches"] == 2)
    # ---- tools
    r = c.post("/api/tools/run", json={"tool": "calculator", "args": {"expression": "2^10 + sqrt(81)"}}, headers=H(c)).json(); check("calculator", r["output"]["result"] == 1033.0)
    check("calculator rejects code injection", not c.post("/api/tools/run", json={"tool": "calculator", "args": {"expression": "__import__('os').system('id')"}}, headers=H(c)).json()["ok"])
    check("datetime tool", c.post("/api/tools/run", json={"tool": "datetime", "args": {"timezone": "Europe/Lisbon"}}, headers=H(c)).json()["ok"])
    r = c.post("/api/tools/run", json={"tool": "file_write", "args": {"path": "x.txt", "content": "a"}}, headers=H(c)).json(); check("sensitive tool needs permission", r.get("needs_approval") and not r["ok"])
    r = c.post("/api/tools/run", json={"tool": "file_write", "args": {"path": "../../escape.txt", "content": "a"}, "approved": True}, headers=H(c)).json(); check("workspace path traversal blocked", not r["ok"] and "escapes" in r["error"], r)
    r = c.post("/api/tools/run", json={"tool": "generate_document", "args": {"filename": "rep", "format": "docx", "title": "T", "content": "# H\n- a\ntext"}, "approved": True}, headers=H(c)).json(); check("document generation (docx)", r["ok"] and c.get(r["output"]["download"]).status_code == 200, r)
    r = c.post("/api/tools/run", json={"tool": "file_write", "args": {"path": "app/main.py", "content": "def f(): return 1\n"}, "approved": True}, headers=H(c)).json(); r = c.post("/api/tools/run", json={"tool": "repo_analyze", "args": {}}, headers=H(c)).json(); check("repository analysis", r["ok"] and r["output"]["lines_by_language"].get("Python"), r)
    check("tool execution logged", len(c.get("/api/tools/logs").json()) > 5)
    # ---- sandbox
    check("sandbox refuses without approval", c.post("/api/code/run", json={"language": "python", "code": "print(1)", "approved": False}, headers=H(c)).status_code == 403)
    r = c.post("/api/code/run", json={"language": "python", "code": "print(sum(range(10)))", "approved": True}, headers=H(c)).json(); check("python runs in sandbox", r["ok"] and r["output"]["stdout"].strip() == "45", r)
    r = c.post("/api/code/run", json={"language": "cpp", "code": "#include <iostream>\nint main(){std::cout<<7*6;}", "approved": True}, headers=H(c)).json(); check("C++ compiles+runs", r["output"]["stdout"] == "42", r)
    r = c.post("/api/code/run", json={"language": "javascript", "code": "console.log([1,2,3].map(x=>x*2).join())", "approved": True}, headers=H(c)).json(); check("JavaScript runs", r["output"]["stdout"].strip() == "2,4,6", r)
    r = c.post("/api/code/run", json={"language": "sql", "code": "create table t(a int); insert into t values (1),(2); select sum(a) from t;", "approved": True}, headers=H(c)).json(); check("SQL runs", "3" in r["output"]["stdout"], r)
    r = c.post("/api/code/run", json={"language": "python", "code": "import socket;s=socket.socket();s.settimeout(2);s.connect(('1.1.1.1',80))", "approved": True}, headers=H(c)).json(); check("sandbox has no network", not r["output"]["code"] == 0 and "unreachable" in r["output"]["stderr"].lower(), r)
    r = c.post("/api/code/run", json={"language": "python", "code": "import os;print(os.path.exists('/home/user'), os.path.exists('/etc/passwd'), os.environ.get('SAGE_DB'))", "approved": True}, headers=H(c)).json(); check("sandbox hides host files/env", r["output"]["stdout"].strip() == "False False None", r)
    r = c.post("/api/code/run", json={"language": "python", "code": "while True: pass", "approved": True}, headers=H(c)).json(); check("infinite loop is killed (timeout/CPU limit)", not r["output"]["ok"] if "output" in r else True, r)
    r = c.post("/api/code/run", json={"language": "java", "code": "class Main{}", "approved": True}, headers=H(c)).json(); check("missing runtime reported honestly (java)", "not installed" in json.dumps(r), r)
    # ---- agent with approvals
    cid4 = c.post("/api/conversations", json={"mode": "agent"}, headers=H(c)).json()["id"]; evs = []; approved_tools = []
    with c.stream("POST", "/api/chat", json={"conversation_id": cid4, "content": "write a hello file and compute 6*7", "model": "mock::mock-agent", "mode": "agent"}, headers=H(c), timeout=60) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                e = json.loads(line[5:]); evs.append(e)
                if e["type"] == "approval": approved_tools.append(e["tool"]); c.post("/api/approvals/" + e["id"], json={"approve": True}, headers=H(c))
    types = [e["type"] for e in evs]; check("agent: plan produced", "plan" in types and len(next(e for e in evs if e["type"] == "plan")["steps"]) == 2)
    check("agent: asks approval for file_write", approved_tools == ["file_write"], approved_tools)
    check("agent: file really created after approval", c.get("/api/workspace/file?path=hello.txt").json()["content"] == "hi")
    check("agent: calculator ran automatically", any(e["type"] == "tool_result" and e["tool"] == "calculator" and "42" in e["output"] for e in evs))
    fin = next(e for e in evs if e["type"] == "done"); check("agent: final report includes verified ledger", "Verified actions log" in fin["content"] and "file_write OK" in fin["content"], fin["content"][-200:])
    # denial path
    cid5 = c.post("/api/conversations", json={"mode": "agent"}, headers=H(c)).json()["id"]; c.delete("/api/workspace/file?path=hello.txt", headers=H(c)); evs = []
    with c.stream("POST", "/api/chat", json={"conversation_id": cid5, "content": "again", "model": "mock::mock-agent", "mode": "agent"}, headers=H(c), timeout=60) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                e = json.loads(line[5:]); evs.append(e)
                if e["type"] == "approval": c.post("/api/approvals/" + e["id"], json={"approve": False}, headers=H(c))
    check("agent: denied action NOT performed", c.get("/api/workspace/file?path=hello.txt").status_code == 404)
    fin = next(e for e in evs if e["type"] == "done"); check("agent: ledger shows denial as failure", "file_write FAILED" in fin["content"], fin["content"][-250:])
    # ---- research (real web search + fetch; model is the scripted double)
    cid6 = c.post("/api/conversations", json={"mode": "research"}, headers=H(c)).json()["id"]
    code, evs = sse(c, "/api/chat", {"conversation_id": cid6, "content": "When was Python 3.13 released?", "model": "mock::mock-echo", "mode": "research", "deep": True})
    srcs = next((e for e in evs if e["type"] == "sources"), None)
    if srcs and srcs["sources"]:
        check("research: real pages fetched with URLs + retrieval time", all(s["url"].startswith("http") and s["fetched_at"] for s in srcs["sources"]), srcs["sources"][:1])
        check("research: recency labelled", all("recency" in s for s in srcs["sources"]))
        check("research: invalid citation [99] flagged", any(e["type"] == "warning" and "99" in e["message"] for e in evs))
        check("research: saved meta has sources", c.get(f"/api/conversations/{cid6}").json()["messages"][-1]["meta"]["sources"])
    else: check("research: web reachable (skipped if offline)", False, [e for e in evs if e["type"] in ("error",)])
    # ---- SSRF
    r = c.post("/api/tools/run", json={"tool": "read_webpage", "args": {"url": "http://127.0.0.1:8765/api/health"}}, headers=H(c)).json(); check("SSRF: localhost fetch refused", not r["ok"] and "non-public" in r["error"], r)
    r = c.post("/api/tools/run", json={"tool": "read_webpage", "args": {"url": "file:///etc/passwd"}}, headers=H(c)).json(); check("SSRF: file:// refused", not r["ok"])
    # ---- advanced
    check("schedule requires explicit approval", c.post("/api/schedules", json={"name": "n", "prompt": "p", "model": "mock::mock-echo", "interval_min": 10, "approved": False}, headers=H(c)).status_code == 400)
    check("custom tool saved", c.post("/api/custom_tools", json={"name": "adder", "description": "adds", "code": "print(args['a']+args['b'])"}, headers=H(c)).status_code == 200)
    r = c.post("/api/tools/run", json={"tool": "custom:adder", "args": {"a": 2, "b": 3}}, headers=H(c)).json(); check("custom tool needs approval", r.get("needs_approval"))
    r = c.post("/api/tools/run", json={"tool": "custom:adder", "args": {"a": 2, "b": 3}, "approved": True}, headers=H(c)).json(); check("custom tool runs in sandbox", r["ok"] and r["output"]["stdout"].strip() == "5", r)
    wid = c.post("/api/workflows", json={"name": "w", "steps": ["Shout: {{input}}", "Again: {{input}}"]}, headers=H(c)).json()["id"]; code, evs = sse(c, f"/api/workflows/{wid}/run", {"model": "mock::mock-echo", "input": "hi"}); check("workflow chains steps", sum(1 for e in evs if e["type"] == "status") == 2 and any(e["type"] == "done" for e in evs))
    g = c.get("/api/graph").json(); check("knowledge graph", len(g["nodes"]) > 3); u = c.get("/api/usage").json(); check("usage statistics", u["by_model"] and u["counts"]["memories"] >= 3)
    check("settings validation", c.put("/api/settings", json={"persona": "nonexistent"}, headers=H(c)).status_code == 400 and c.put("/api/settings", json={"persona": "teacher", "temperature": 0.3}, headers=H(c)).json()["persona"] == "teacher")
    cid7 = c.post("/api/conversations", json={}, headers=H(c)).json()["id"]; sse(c, "/api/chat", {"conversation_id": cid7, "content": "hi", "model": "mock::mock-echo"})
    seen = httpx.get("http://127.0.0.1:9911/_seen").json()[-1]["messages"][0]["content"]; check("persona applied to system prompt", "Teach step by step" in seen and "mock-echo" in seen)
    # long context trimming
    c.put("/api/settings", json={"context_chars": 2500}, headers=H(c)); cid8 = c.post("/api/conversations", json={}, headers=H(c)).json()["id"]
    for i in range(6): code, evs = sse(c, "/api/chat", {"conversation_id": cid8, "content": f"message {i} " + "z" * 700, "model": "mock::mock-echo"})
    check("long context trimmed + disclosed", next(e for e in evs if e["type"] == "start")["context"]["dropped"] > 0)
    # ---- delete / privacy
    check("delete conversation", c.delete(f"/api/conversations/{cid}", headers=H(c)).status_code == 200 and c.get(f"/api/conversations/{cid}").status_code == 404 and not [x for x in c.get("/api/search?q=hello").json() if x["conv_id"] == cid], c.get("/api/search?q=hello").json())
    c.post("/api/data/wipe", json={"what": "memories"}, headers=H(c)); check("wipe memories", c.get("/api/memories?include_archived=true").json() == [])
    c.post("/api/data/wipe", json={"what": "documents"}, headers=H(c)); check("wipe documents (+index)", c.get("/api/documents").json() == [] and c.get("/api/knowledge/search?q=Acme").json() == [])
    check("data export", "conversations" in c.get("/api/data/export").json())
    check("static app + PWA manifest + sw", c.get("/static/manifest.webmanifest").status_code == 200 and c.get("/sw.js").status_code == 200 and c.get("/static/icons/icon-512.png").status_code == 200)
    r = c.post("/api/auth/logout", headers=H(c)); check("logout invalidates session", c.get("/api/auth/me").status_code == 401)
    c3 = httpx.Client(base_url=B); r = c3.post("/api/auth/login", json={"username": "mallory", "password": "correct horse battery"}); CSRF[id(c3)] = r.json()["csrf"]
    check("account deletion", c3.post("/api/account/delete", json={"password": "wrong"}, headers=H(c3)).status_code == 401 and c3.post("/api/account/delete", json={"password": "correct horse battery"}, headers=H(c3)).status_code == 200 and httpx.post(B + "/api/auth/login", json={"username": "mallory", "password": "correct horse battery"}).status_code == 401)
finally:
    for p in procs: p.terminate()
    shutil.rmtree(TMP, ignore_errors=True)
    n = len(results); ok = sum(1 for _, p, _ in results if p)
    print(f"\n{ok}/{n} passed"); open(os.path.join(ROOT, "docs", "test_results.txt"), "w").write("\n".join(("PASS " if p else "FAIL ") + n_ + ((" -- " + str(i)[:150]) if (i and not p) else "") for n_, p, i in results) + f"\n\n{ok}/{n} passed\n")
    sys.exit(0 if ok == n else 1)
