"""Sandboxed execution: bubblewrap (read-only system, empty tmpfs, no network, new pid/ipc/uts namespaces) + rlimits + timeout.
If bubblewrap is unavailable, execution is REFUSED (never falls back to the bare host)."""
import asyncio, os, shutil, tempfile, resource, sys

def _limits():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (20 << 20, 20 << 20))
    resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))

LANGS = {
  "python":     {"ext": "py",   "need": ["python3"], "run": ["python3", "main.py"]},
  "javascript": {"ext": "js",   "need": ["node"],    "run": ["node", "main.js"]},
  "typescript": {"ext": "ts",   "need": ["node", "tsc"], "run": ["sh", "-c", "tsc --target es2020 --module commonjs main.ts && node main.js"]},
  "cpp":        {"ext": "cpp",  "need": ["g++"],     "run": ["sh", "-c", "g++ -O1 -std=c++17 main.cpp -o /work/a.out && /work/a.out"]},
  "java":       {"ext": "java", "need": ["javac", "java"], "run": ["sh", "-c", "javac Main.java && java Main"], "file": "Main.java"},
  "kotlin":     {"ext": "kt",   "need": ["kotlinc", "java"], "run": ["sh", "-c", "kotlinc main.kt -include-runtime -d m.jar && java -jar m.jar"]},
  "sql":        {"ext": "sql",  "need": ["python3"], "run": ["python3", "-c", "import sqlite3,sys;c=sqlite3.connect(':memory:');s=open('main.sql').read()\nfor st in s.split(';'):\n  if st.strip():\n    cur=c.execute(st)\n    if cur.description:\n      print(' | '.join(d[0] for d in cur.description))\n      [print(' | '.join(map(str,r))) for r in cur.fetchall()]"]},
  "bash":       {"ext": "sh",   "need": ["sh"],      "run": ["sh", "main.sh"]},
}
def availability():
    ok_bwrap = bool(shutil.which("bwrap"))
    return {"sandbox": "bubblewrap" if ok_bwrap else None,
            "languages": {k: (ok_bwrap and all(shutil.which(n) for n in v["need"])) for k, v in LANGS.items()},
            "note": "html/css are rendered in an isolated iframe in the browser (no server execution)."}

async def run(lang, code, stdin="", timeout=10, files=None):
    spec = LANGS.get(lang)
    if not spec: return {"ok": False, "error": f"Unsupported language '{lang}'", "stdout": "", "stderr": "", "code": None}
    if not shutil.which("bwrap"): return {"ok": False, "error": "Sandbox (bubblewrap) not available; refusing to run on host.", "stdout": "", "stderr": "", "code": None}
    missing = [n for n in spec["need"] if not shutil.which(n)]
    if missing: return {"ok": False, "error": f"{lang} runtime not installed on this server (missing: {', '.join(missing)})", "stdout": "", "stderr": "", "code": None}
    if len(code) > 200_000: return {"ok": False, "error": "Code too large", "stdout": "", "stderr": "", "code": None}
    d = tempfile.mkdtemp(prefix="sage_run_")
    try:
        fn = spec.get("file", f"main.{spec['ext']}")
        open(os.path.join(d, fn), "w").write(code)
        for name, content in (files or {}).items():
            safe = os.path.basename(name)
            if safe: open(os.path.join(d, safe), "w").write(content)
        cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/lib", "/lib", "--ro-bind-try", "/lib64", "/lib64",
               "--ro-bind-try", "/bin", "/bin", "--ro-bind-try", "/etc/alternatives", "/etc/alternatives", "--ro-bind-try", "/opt", "/opt", "--proc", "/proc", "--dev", "/dev",
               "--tmpfs", "/tmp", "--bind", d, "/work", "--chdir", "/work", "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin", "--clearenv",
               "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin", "--setenv", "HOME", "/tmp", *spec["run"]]
        p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, preexec_fn=_limits)
        try:
            out, err = await asyncio.wait_for(p.communicate(stdin.encode()), timeout=timeout)
        except asyncio.TimeoutError:
            try: p.kill()
            except Exception: pass
            return {"ok": False, "error": f"Timed out after {timeout}s", "stdout": "", "stderr": "", "code": None}
        return {"ok": p.returncode == 0, "code": p.returncode, "stdout": out.decode(errors="replace")[:50_000], "stderr": err.decode(errors="replace")[:50_000], "error": None if p.returncode == 0 else f"Exit code {p.returncode}",
                "sandbox": "bubblewrap: no network, read-only system, ephemeral fs, 10s CPU, 1GB RAM"}
    finally:
        shutil.rmtree(d, ignore_errors=True)
