import sqlite3, os, threading, json, time
DB_PATH = os.environ.get("SAGE_DB", os.path.join(os.path.dirname(__file__), "..", "data", "vesper.db"))
_local = threading.local()

SCHEMA = """
PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, created REAL, settings TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, csrf TEXT, created REAL, expires REAL);
CREATE TABLE IF NOT EXISTS providers(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT, name TEXT, base_url TEXT, enc_key TEXT, enabled INTEGER DEFAULT 1, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT, description TEXT DEFAULT '', instructions TEXT DEFAULT '', created REAL);
CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL, title TEXT, mode TEXT DEFAULT 'chat', leaf_id INTEGER, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, conv_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, parent_id INTEGER, role TEXT, content TEXT, model TEXT, meta TEXT DEFAULT '{}', created REAL);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conv_id);
CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(content, conv_id UNINDEXED, msg_id UNINDEXED, user_id UNINDEXED);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE, kind TEXT, content TEXT, status TEXT DEFAULT 'active', confidence TEXT DEFAULT 'stated', emb BLOB, supersedes INTEGER, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS collections(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, project_id INTEGER, name TEXT, created REAL);
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL, project_id INTEGER, name TEXT, kind TEXT, mime TEXT, size INTEGER, text TEXT, meta TEXT DEFAULT '{}', stored_path TEXT, created REAL);
CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, user_id INTEGER, idx INTEGER, text TEXT, emb BLOB);
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(text, chunk_id UNINDEXED, user_id UNINDEXED);
CREATE TABLE IF NOT EXISTS tool_logs(id INTEGER PRIMARY KEY, user_id INTEGER, conv_id INTEGER, tool TEXT, args TEXT, ok INTEGER, output TEXT, ms INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, user_id INTEGER, model TEXT, mode TEXT, prompt_chars INTEGER, completion_chars INTEGER, ok INTEGER, ms INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS agent_runs(id INTEGER PRIMARY KEY, user_id INTEGER, conv_id INTEGER, goal TEXT, status TEXT, plan TEXT, state TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT, prompt TEXT, model TEXT, interval_min INTEGER, approved INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1, last_run REAL, last_result TEXT, created REAL);
CREATE TABLE IF NOT EXISTS custom_tools(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT, description TEXT, code TEXT, UNIQUE(user_id,name));
CREATE TABLE IF NOT EXISTS workflows(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT, steps TEXT, created REAL);
"""

def conn():
    c = getattr(_local, "c", None)
    if c is None or getattr(_local, "path", None) != DB_PATH:
        os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        _local.c, _local.path = c, DB_PATH
    return c

def q(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]
def one(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None
def ex(sql, args=()):
    return conn().execute(sql, args).lastrowid
def now(): return time.time()
