"""Local, dependency-free semantic-ish embeddings: hashed word + char-trigram features (numpy).
This is lexical-semantic (handles morphology/typos), NOT a neural embedding model. Labelled honestly in the UI."""
import numpy as np, re, hashlib
DIM = 768
_tok = re.compile(r"\w+", re.U)
def _h(s): return int.from_bytes(hashlib.md5(s.encode()).digest()[:4], "little")
def embed(text):
    v = np.zeros(DIM, dtype=np.float32)
    words = [w.lower() for w in _tok.findall(text or "")][:4000]
    for w in words:
        v[_h("w:" + w) % DIM] += 1.0
        p = f"#{w}#"
        for i in range(len(p) - 2): v[_h("t:" + p[i:i+3]) % DIM] += 0.3
    for a, b in zip(words, words[1:]): v[_h(f"b:{a} {b}") % DIM] += 0.5
    v = np.sign(v) * np.log1p(np.abs(v))
    n = np.linalg.norm(v)
    return (v / n if n else v).astype(np.float32)
def to_blob(v): return v.tobytes()
def from_blob(b): return np.frombuffer(b, dtype=np.float32)
def rank(query, items, key_blob="emb", top=8, min_score=0.12):
    """items: list of dicts with blob under key_blob. Returns (score,item) sorted."""
    if not items: return []
    qv = embed(query)
    M = np.stack([from_blob(i[key_blob]) for i in items])
    s = M @ qv
    idx = np.argsort(-s)[:top]
    return [(float(s[i]), items[i]) for i in idx if s[i] >= min_score]
def chunk_text(t, size=1200, overlap=150):
    t = re.sub(r"[ \t]+", " ", t or "").strip()
    out, i = [], 0
    while i < len(t):
        j = min(len(t), i + size)
        if j < len(t):
            k = t.rfind("\n", i + size // 2, j)
            if k == -1: k = t.rfind(". ", i + size // 2, j)
            if k != -1: j = k + 1
        out.append(t[i:j].strip()); 
        if j >= len(t): break
        i = max(j - overlap, i + 1)
    return [c for c in out if c]
