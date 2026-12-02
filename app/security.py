import hashlib, hmac, os, secrets, time, re
from collections import defaultdict, deque
from cryptography.fernet import Fernet, InvalidToken
from . import db

DATA = os.path.dirname(db.DB_PATH)
def _key():
    p = os.path.join(os.path.abspath(DATA), "secret.key")
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as f: f.write(Fernet.generate_key().decode())
    return open(p).read().strip().encode()
_fernet = None
def fernet():
    global _fernet
    if _fernet is None: _fernet = Fernet(_key())
    return _fernet
def encrypt(s): return fernet().encrypt(s.encode()).decode() if s else ""
def decrypt(s):
    try: return fernet().decrypt(s.encode()).decode() if s else ""
    except InvalidToken: return ""

def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"
def verify_pw(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        c = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(c.hex(), h)
    except Exception: return False

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
def validate_credentials(u, p):
    if not isinstance(u, str) or not USERNAME_RE.match(u): return "Username must be 3-32 chars: letters, digits, _ . -"
    if not isinstance(p, str) or len(p) < 10 or len(p) > 200: return "Password must be 10-200 characters"
    if p.lower() == u.lower(): return "Password must differ from username"
    return None

SESSION_TTL = 7 * 86400
def new_session(user_id):
    tok = secrets.token_urlsafe(32); csrf = secrets.token_urlsafe(24)
    db.ex("INSERT INTO sessions VALUES(?,?,?,?,?)", (hashlib.sha256(tok.encode()).hexdigest(), user_id, csrf, time.time(), time.time() + SESSION_TTL))
    return tok, csrf
def get_session(tok):
    if not tok: return None
    h = hashlib.sha256(tok.encode()).hexdigest()
    s = db.one("SELECT * FROM sessions WHERE token_hash=?", (h,))
    if not s: return None
    if s["expires"] < time.time():
        db.ex("DELETE FROM sessions WHERE token_hash=?", (h,)); return None
    return s
def drop_session(tok):
    db.ex("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(tok.encode()).hexdigest(),))

class RateLimiter:
    def __init__(self): self.h = defaultdict(deque)
    def hit(self, key, limit, window):
        now = time.time(); d = self.h[key]
        while d and d[0] < now - window: d.popleft()
        if len(d) >= limit: return False
        d.append(now); return True
    def reset(self): self.h.clear()
limiter = RateLimiter()

def safe_filename(name):
    name = os.path.basename(name or "file").replace("\x00", "")
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120].strip(". ")
    return name or "file"

import ipaddress, socket
from urllib.parse import urlparse
def check_public_url(url):
    """SSRF guard for webpage-reading tools."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname: raise ValueError("Only http(s) URLs allowed")
    for info in socket.getaddrinfo(u.hostname, None):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Refusing to fetch non-public address")
    return url
