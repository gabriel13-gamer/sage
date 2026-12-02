"""Modular tool registry. Each tool: name, description, input schema, permission ('auto'|'ask'), async handler(ctx,args)->dict.
Every execution is logged to tool_logs with args, ok flag, output and duration."""
import ast, operator, math, json, os, time, io, datetime, re, shutil, asyncio
from . import db, research, sandbox, files as F, embed as E

class ToolError(Exception): pass
TOOLS = {}
def tool(name, desc, schema, perm="auto"):
    def deco(fn): TOOLS[name] = {"name": name, "description": desc, "input": schema, "permission": perm, "fn": fn}; return fn
    return deco

def workspace(uid):
    p = os.path.abspath(os.path.join(os.path.dirname(db.DB_PATH), "workspaces", str(uid)))
    os.makedirs(p, exist_ok=True); return p
def safe_path(uid, rel):
    root = workspace(uid); p = os.path.abspath(os.path.join(root, rel.lstrip("/")))
    if p != root and not p.startswith(root + os.sep): raise ToolError("Path escapes workspace")
    return p

def catalog(uid=None):
    out = [{k: v[k] for k in ("name", "description", "input", "permission")} for v in TOOLS.values()]
    if uid:
        for c in db.q("SELECT name,description FROM custom_tools WHERE user_id=?", (uid,)):
            out.append({"name": "custom:" + c["name"], "description": c["description"], "input": {"input": "string (JSON passed on stdin)"}, "permission": "ask"})
    return out

async def execute(ctx, name, args, approved=False):
    """ctx: dict(uid, conv_id). Returns {ok, output|error, needs_approval?}"""
    t0 = time.time(); spec = TOOLS.get(name)
    is_custom = name.startswith("custom:")
    if not spec and not is_custom: return {"ok": False, "error": f"Unknown tool '{name}'"}
    perm = "ask" if is_custom else spec["permission"]
    if perm == "ask" and not approved: return {"ok": False, "needs_approval": True, "error": "Permission required"}
    try:
        if not isinstance(args, dict): raise ToolError("Arguments must be an object")
        out = await run_custom(ctx, name[7:], args) if is_custom else await spec["fn"](ctx, args)
        res = {"ok": True, "output": out}
    except ToolError as e: res = {"ok": False, "error": str(e)}
    except Exception as e: res = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
    ms = int((time.time() - t0) * 1000)
    db.ex("INSERT INTO tool_logs(user_id,conv_id,tool,args,ok,output,ms,created) VALUES(?,?,?,?,?,?,?,?)",
          (ctx["uid"], ctx.get("conv_id"), name, json.dumps(args)[:2000], int(res["ok"]), json.dumps(res.get("output", res.get("error")), default=str)[:4000], ms, time.time()))
    return res

# ---- calculator (safe AST evaluator)
_ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}
_fns = {k: getattr(math, k) for k in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "exp", "floor", "ceil", "factorial", "radians", "degrees")}
_fns.update({"abs": abs, "round": round, "min": min, "max": max})
_consts = {"pi": math.pi, "e": math.e}
def safe_eval(expr):
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _ops:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 1000: raise ToolError("Exponent too large")
            return _ops[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _ops: return _ops[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Name) and n.id in _consts: return _consts[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _fns and not n.keywords: return _fns[n.func.id](*[ev(a) for a in n.args])
        raise ToolError("Unsupported expression")
    if len(expr) > 300: raise ToolError("Expression too long")
    return ev(ast.parse(expr.replace("^", "**"), mode="eval").body)

@tool("calculator", "Evaluate a math expression exactly (+ - * / ** % sqrt sin cos log exp pi e ...).", {"expression": "string"})
async def _calc(ctx, a): return {"expression": a.get("expression"), "result": safe_eval(str(a.get("expression", "")))}

@tool("datetime", "Current date/time in UTC and an optional IANA timezone.", {"timezone": "string, optional e.g. Europe/Lisbon"})
async def _dt(ctx, a):
    from zoneinfo import ZoneInfo
    n = datetime.datetime.now(datetime.timezone.utc); out = {"utc": n.isoformat(timespec="seconds")}
    tz = a.get("timezone")
    if tz:
        try: out[tz] = n.astimezone(ZoneInfo(tz)).isoformat(timespec="seconds")
        except Exception: raise ToolError(f"Unknown timezone {tz}")
    return out

@tool("web_search", "Search the web. Returns titles, URLs, snippets (not page contents).", {"query": "string", "max_results": "int, default 6"})
async def _ws(ctx, a):
    q = str(a.get("query", "")).strip()
    if not q: raise ToolError("query required")
    return await research.search(q, min(int(a.get("max_results", 6)), 10))

@tool("read_webpage", "Fetch and extract the readable text of a public web page.", {"url": "string"})
async def _rw(ctx, a):
    try: return await research.fetch_page(str(a.get("url", "")), 10000)
    except ValueError as e: raise ToolError(str(e))

@tool("file_list", "List files in the user's agent workspace.", {"path": "string, default '.'"})
async def _fl(ctx, a):
    p = safe_path(ctx["uid"], a.get("path", ".")); root = workspace(ctx["uid"]); out = []
    if not os.path.isdir(p): raise ToolError("Not a directory")
    for dp, dn, fn in os.walk(p):
        dn[:] = [d for d in dn if d not in (".git", "node_modules", "__pycache__")]
        for f in fn: out.append({"path": os.path.relpath(os.path.join(dp, f), root), "size": os.path.getsize(os.path.join(dp, f))})
        if len(out) > 500: break
    return out
@tool("file_read", "Read a text file from the agent workspace.", {"path": "string"})
async def _fr(ctx, a):
    p = safe_path(ctx["uid"], a.get("path", ""))
    if not os.path.isfile(p): raise ToolError("File not found")
    return {"path": a["path"], "content": open(p, errors="replace").read()[:60000]}
@tool("file_write", "Create or overwrite a file in the agent workspace.", {"path": "string", "content": "string"}, perm="ask")
async def _fw(ctx, a):
    p = safe_path(ctx["uid"], a.get("path", ""))
    c = str(a.get("content", ""))
    if len(c) > 2_000_000: raise ToolError("Content too large")
    os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(c)
    return {"path": a["path"], "bytes": len(c.encode())}
@tool("file_edit", "Replace an exact text snippet in a workspace file.", {"path": "string", "old": "string", "new": "string"}, perm="ask")
async def _fe(ctx, a):
    p = safe_path(ctx["uid"], a.get("path", ""))
    if not os.path.isfile(p): raise ToolError("File not found")
    s = open(p).read(); old = a.get("old", "")
    if not old or s.count(old) != 1: raise ToolError(f"'old' must match exactly once (found {s.count(old) if old else 0})")
    open(p, "w").write(s.replace(old, a.get("new", ""))); return {"path": a["path"], "edited": True}
@tool("file_delete", "Delete a workspace file.", {"path": "string"}, perm="ask")
async def _fd(ctx, a):
    p = safe_path(ctx["uid"], a.get("path", ""))
    if not os.path.isfile(p): raise ToolError("File not found")
    os.remove(p); return {"deleted": a["path"]}

@tool("run_code", "Run code in an isolated sandbox (no network). Languages: python, javascript, cpp, sql, bash, (java/kotlin/typescript only if runtimes installed). Workspace files are copied in read-only snapshot.", {"language": "string", "code": "string", "stdin": "string, optional"}, perm="ask")
async def _rc(ctx, a):
    snap = {}
    root = workspace(ctx["uid"])
    for f in os.listdir(root)[:50]:
        fp = os.path.join(root, f)
        if os.path.isfile(fp) and os.path.getsize(fp) < 500_000:
            try: snap[f] = open(fp).read()
            except Exception: pass
    return await sandbox.run(str(a.get("language", "")).lower(), str(a.get("code", "")), str(a.get("stdin", "")), files=snap)

@tool("run_workspace_file", "Run a workspace file (e.g. tests) inside the sandbox. Copies the whole workspace (<=200 files) into the sandbox.", {"command": "one of: 'pytest' | 'python <file>' | 'node <file>'"}, perm="ask")
async def _rwf(ctx, a):
    import tempfile
    cmd = str(a.get("command", "")).strip(); root = workspace(ctx["uid"])
    m = re.match(r"^(python|python3|node)\s+([\w./-]+)$", cmd)
    if cmd == "pytest": lang, code = "python", "import sys,runpy\nsys.path.insert(0,'/work')\nimport unittest\nsuite=unittest.defaultTestLoader.discover('/work')\nr=unittest.TextTestRunner(verbosity=2).run(suite)\nsys.exit(0 if r.wasSuccessful() else 1)"
    elif m:
        lang = "javascript" if m[1] == "node" else "python"; code = open(safe_path(ctx["uid"], m[2])).read()
    else: raise ToolError("Only 'pytest' (unittest discovery), 'python <file>' or 'node <file>' are allowed")
    snap = {}
    for dp, dn, fn in os.walk(root):
        for f in fn[:200]:
            if dp == root:
                try: snap[f] = open(os.path.join(dp, f)).read()
                except Exception: pass
    return await sandbox.run(lang, code, files=snap, timeout=20)

def _load_doc(ctx, doc_id):
    d = db.one("SELECT * FROM documents WHERE id=? AND user_id=?", (doc_id, ctx["uid"]))
    if not d: raise ToolError("Document not found")
    return d
@tool("analyze_data", "Analyze an uploaded CSV/XLSX document with pandas. operation: describe|columns|head|value_counts|groupby|corr|filter. For groupby: by,column,agg(sum|mean|count|min|max). filter: column,op(==,>,<,>=,<=,!=,contains),value.", {"doc_id": "int", "operation": "string", "sheet": "optional", "column": "optional", "by": "optional", "agg": "optional", "op": "optional", "value": "optional"})
async def _ad(ctx, a):
    import pandas as pd
    d = _load_doc(ctx, int(a.get("doc_id", 0)))
    if d["kind"] != "spreadsheet": raise ToolError("Document is not a spreadsheet")
    raw = open(d["stored_path"], "rb").read(); ext = os.path.splitext(d["name"].lower())[1]
    df = pd.read_csv(io.BytesIO(raw)) if ext == ".csv" else pd.read_excel(io.BytesIO(raw), sheet_name=a.get("sheet") or 0)
    op = a.get("operation"); col = a.get("column")
    if col and col not in df.columns: raise ToolError(f"Unknown column {col}. Columns: {list(df.columns)}")
    if op == "describe": return json.loads(df.describe(include="all").T.to_json())
    if op == "columns": return {"columns": [str(c) for c in df.columns], "rows": len(df), "dtypes": {str(k): str(v) for k, v in df.dtypes.items()}}
    if op == "head": return json.loads(df.head(int(a.get("n", 10))).to_json(orient="records"))
    if op == "value_counts": return json.loads(df[col].value_counts().head(30).to_json())
    if op == "corr": return json.loads(df.select_dtypes("number").corr().round(4).to_json())
    if op == "groupby":
        by, agg = a.get("by"), a.get("agg", "sum")
        if by not in df.columns or agg not in ("sum", "mean", "count", "min", "max", "median"): raise ToolError("Invalid by/agg")
        return json.loads(df.groupby(by)[col].agg(agg).reset_index().head(100).to_json(orient="records"))
    if op == "filter":
        o, v = a.get("op"), a.get("value"); s = df[col]
        if o == "contains": m = s.astype(str).str.contains(str(v), case=False, na=False)
        else:
            try: v = float(v) if pd.api.types.is_numeric_dtype(s) else v
            except Exception: pass
            m = {"==": s == v, "!=": s != v, ">": s > v, "<": s < v, ">=": s >= v, "<=": s <= v}.get(o)
            if m is None: raise ToolError("Invalid op")
        return {"matches": int(m.sum()), "rows": json.loads(df[m].head(50).to_json(orient="records"))}
    raise ToolError("Unknown operation")

@tool("generate_document", "Generate a downloadable document (docx or md or html) from markdown-ish text. Saved to the workspace.", {"filename": "string", "format": "docx|md|html", "title": "string", "content": "markdown text"}, perm="ask")
async def _gd(ctx, a):
    fmt = a.get("format", "md"); fn = re.sub(r"[^\w.-]", "_", str(a.get("filename", "document")))[:60]
    fn = fn.rsplit(".", 1)[0] + "." + fmt
    if fmt not in ("docx", "md", "html"): raise ToolError("format must be docx, md or html")
    p = safe_path(ctx["uid"], fn); content = str(a.get("content", "")); title = str(a.get("title", ""))
    if fmt == "md": open(p, "w").write((f"# {title}\n\n" if title else "") + content)
    elif fmt == "html":
        from markdown_it import MarkdownIt
        import html as H
        open(p, "w").write(f"<!doctype html><meta charset=utf-8><title>{H.escape(title)}</title><body style='font-family:sans-serif;max-width:760px;margin:2rem auto'><h1>{H.escape(title)}</h1>{MarkdownIt('commonmark', {'html': False}).enable('table').render(content)}")
    else:
        import docx
        d = docx.Document()
        if title: d.add_heading(title, 0)
        for line in content.split("\n"):
            if line.startswith("### "): d.add_heading(line[4:], 3)
            elif line.startswith("## "): d.add_heading(line[3:], 2)
            elif line.startswith("# "): d.add_heading(line[2:], 1)
            elif re.match(r"^\s*[-*] ", line): d.add_paragraph(re.sub(r"^\s*[-*] ", "", line), style="List Bullet")
            elif line.strip(): d.add_paragraph(line)
        d.save(p)
    return {"path": fn, "bytes": os.path.getsize(p), "download": f"/api/workspace/download?path={fn}"}

@tool("repo_analyze", "Analyze a project directory in the workspace: tree, languages, entry points, dependency files, size.", {"path": "string, default '.'"})
async def _repo(ctx, a):
    root = safe_path(ctx["uid"], a.get("path", ".")); langs = {}; tree = []; deps = []; total = 0
    ext_map = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".java": "Java", ".kt": "Kotlin", ".html": "HTML", ".css": "CSS", ".cpp": "C++", ".sql": "SQL", ".md": "Markdown", ".json": "JSON"}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in (".git", "node_modules", "__pycache__", ".venv")]
        for f in fn:
            fp = os.path.join(dp, f); rel = os.path.relpath(fp, root); sz = os.path.getsize(fp); total += sz
            if len(tree) < 200: tree.append(rel)
            l = ext_map.get(os.path.splitext(f)[1])
            if l:
                try: n = open(fp, errors="ignore").read().count("\n")
                except Exception: n = 0
                langs[l] = langs.get(l, 0) + n
            if f in ("package.json", "requirements.txt", "pyproject.toml", "pom.xml", "build.gradle", "Cargo.toml", "go.mod", "Makefile", "README.md"): deps.append(rel)
    return {"files": len(tree), "total_bytes": total, "lines_by_language": langs, "config_files": deps, "tree": tree}

@tool("search_knowledge", "Semantic + keyword search across the user's uploaded documents and notes.", {"query": "string", "top": "int, default 5"})
async def _sk(ctx, a): return knowledge_search(ctx["uid"], str(a.get("query", "")), int(a.get("top", 5)))

@tool("image_understand", "Describe/analyze an uploaded image. Uses OCR text always; visual description requires a vision-capable model selected in the chat.", {"doc_id": "int", "question": "string, optional"})
async def _iu(ctx, a):
    d = _load_doc(ctx, int(a.get("doc_id", 0)))
    if d["kind"] != "image": raise ToolError("Not an image")
    meta = json.loads(d["meta"]); out = {"name": d["name"], "meta": meta, "ocr_text": d["text"]}
    if ctx.get("vision_fn"):
        import base64
        out["vision_description"] = await ctx["vision_fn"](base64.b64encode(open(d["stored_path"], "rb").read()).decode(), d["mime"], a.get("question") or "Describe this image in detail.")
    else: out["note"] = "No vision model available in this context; only OCR/metadata returned."
    return out

async def run_custom(ctx, name, args):
    c = db.one("SELECT * FROM custom_tools WHERE user_id=? AND name=?", (ctx["uid"], name))
    if not c: raise ToolError("Custom tool not found")
    code = "import sys,json\nargs=json.load(sys.stdin)\n" + c["code"]
    return await sandbox.run("python", code, json.dumps(args))

def knowledge_search(uid, query, top=5, project_id=None, doc_ids=None, collection_id=None):
    rows = db.q("SELECT c.id,c.doc_id,c.idx,c.text,c.emb,d.name,d.project_id,d.collection_id FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.user_id=?", (uid,))
    if doc_ids is not None: rows = [r for r in rows if r["doc_id"] in doc_ids]
    if collection_id: rows = [r for r in rows if r["collection_id"] == collection_id]
    if project_id: rows = [r for r in rows if r["project_id"] == project_id]
    sem = E.rank(query, rows, top=top * 2, min_score=0.08)
    scores = {r["id"]: s for s, r in sem}
    # keyword boost through FTS5
    terms = re.findall(r"\w{3,}", query)[:12]
    if terms:
        try:
            fts = db.q("SELECT chunk_id FROM chunk_fts WHERE chunk_fts MATCH ? AND user_id=? ORDER BY rank LIMIT 20", (" OR ".join(terms), uid))
            for i, f in enumerate(fts): scores[f["chunk_id"]] = scores.get(f["chunk_id"], 0) + 0.25 / (1 + i * 0.2)
        except Exception: pass
    byid = {r["id"]: r for r in rows}
    out = []
    for cid, s in sorted(scores.items(), key=lambda x: -x[1])[:top]:
        r = byid.get(cid)
        if r: out.append({"doc_id": r["doc_id"], "doc": r["name"], "chunk": r["idx"], "score": round(s, 3), "text": r["text"]})
    return out
