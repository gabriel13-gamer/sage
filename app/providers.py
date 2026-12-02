"""Provider layer. Every call goes to a real endpoint; nothing is simulated.
Kinds: ollama (local), openai (OpenAI-compatible: OpenAI, Groq, OpenRouter, Gemini-compat, LM Studio, llama.cpp...), anthropic."""
import httpx, json, os
from . import db, security

PRESETS = {
  "ollama":     {"kind": "ollama",    "base_url": "http://localhost:11434", "needs_key": False, "label": "Ollama (local)"},
  "lmstudio":   {"kind": "openai",    "base_url": "http://localhost:1234/v1", "needs_key": False, "label": "LM Studio (local)"},
  "openai":     {"kind": "openai",    "base_url": "https://api.openai.com/v1", "needs_key": True, "label": "OpenAI"},
  "anthropic":  {"kind": "anthropic", "base_url": "https://api.anthropic.com", "needs_key": True, "label": "Anthropic"},
  "gemini":     {"kind": "openai",    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "needs_key": True, "label": "Google Gemini (free tier available)"},
  "groq":       {"kind": "openai",    "base_url": "https://api.groq.com/openai/v1", "needs_key": True, "label": "Groq (free tier available)"},
  "openrouter": {"kind": "openai",    "base_url": "https://openrouter.ai/api/v1", "needs_key": True, "label": "OpenRouter (free models available)"},
  "custom":     {"kind": "openai",    "base_url": "", "needs_key": False, "label": "Custom OpenAI-compatible"},
}
ENV_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
TIMEOUT = httpx.Timeout(120.0, connect=6.0)

class ProviderError(Exception):
    def __init__(self, msg, retryable=False): super().__init__(msg); self.retryable = retryable

PUBLIC = bool(os.environ.get("SAGE_PUBLIC"))
FREE = {"name": "free", "kind": "openai", "base_url": "https://text.pollinations.ai/openai", "key": ""}

def user_providers(uid):
    if PUBLIC: return [dict(FREE)]   # hosted mode: only the free no-key provider, never paid or user-supplied endpoints
    rows = db.q("SELECT * FROM providers WHERE user_id=? AND enabled=1", (uid,))
    have = {r["name"] for r in rows}
    out = []
    for r in rows:
        out.append({"name": r["name"], "kind": r["kind"], "base_url": r["base_url"], "key": security.decrypt(r["enc_key"])})
    for n, env in ENV_KEYS.items():  # server-side env keys, never sent to the browser
        if n not in have and os.environ.get(env):
            p = PRESETS[n]; out.append({"name": n, "kind": p["kind"], "base_url": p["base_url"], "key": os.environ[env]})
    if "ollama" not in have:
        out.append({"name": "ollama", "kind": "ollama", "base_url": os.environ.get("OLLAMA_HOST", "http://localhost:11434"), "key": ""})
    return out

def _hdr(p):
    h = {"Content-Type": "application/json"}
    if p["kind"] == "anthropic": h.update({"x-api-key": p["key"], "anthropic-version": "2023-06-01"})
    elif p["key"]: h["Authorization"] = "Bearer " + p["key"]
    return h

async def list_models(p):
    """Returns (models, error). Only models the provider really reports."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as c:
            if p["kind"] == "ollama":
                r = await c.get(p["base_url"].rstrip("/") + "/api/tags"); r.raise_for_status()
                return [m["name"] for m in r.json().get("models", [])], None
            if p["kind"] == "anthropic":
                if not p["key"]: return [], "No API key configured"
                r = await c.get(p["base_url"].rstrip("/") + "/v1/models", headers=_hdr(p)); r.raise_for_status()
                return [m["id"] for m in r.json().get("data", [])], None
            if not p["base_url"]: return [], "No base URL"
            r = await c.get(p["base_url"].rstrip("/") + "/models", headers=_hdr(p)); r.raise_for_status()
            d = r.json().get("data", r.json().get("models", []))
            return sorted({(m.get("id") or m.get("name", "")).replace("models/", "") for m in d if isinstance(m, dict)}), None
    except httpx.ConnectError: return [], "Not reachable"
    except httpx.HTTPStatusError as e: return [], f"HTTP {e.response.status_code}"
    except Exception as e: return [], f"{type(e).__name__}: {e}"[:200]

def _split_system(msgs):
    sys_ = "\n\n".join(m["content"] for m in msgs if m["role"] == "system" and isinstance(m["content"], str))
    return sys_, [m for m in msgs if m["role"] != "system"]

def _openai_content(m):
    if not m.get("images"): return m["content"]
    parts = [{"type": "text", "text": m["content"] or "(see image)"}]
    for im in m["images"]: parts.append({"type": "image_url", "image_url": {"url": f"data:{im['mime']};base64,{im['b64']}"}})
    return parts

async def stream_chat(p, model, msgs, temperature=0.7, max_tokens=None):
    """Async generator of text deltas. Raises ProviderError."""
    base = p["base_url"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            if p["kind"] == "ollama":
                body = {"model": model, "stream": True, "options": {"temperature": temperature},
                        "messages": [{"role": m["role"], "content": m["content"], **({"images": [i["b64"] for i in m["images"]]} if m.get("images") else {})} for m in msgs]}
                async with c.stream("POST", base + "/api/chat", json=body) as r:
                    if r.status_code >= 400: raise ProviderError(f"Ollama HTTP {r.status_code}: {(await r.aread()).decode()[:300]}", r.status_code >= 500)
                    async for line in r.aiter_lines():
                        if not line.strip(): continue
                        j = json.loads(line)
                        if j.get("error"): raise ProviderError(j["error"])
                        t = j.get("message", {}).get("content")
                        if t: yield t
            elif p["kind"] == "anthropic":
                s, rest = _split_system(msgs)
                am = []
                for m in rest:
                    if m.get("images"):
                        cont = [{"type": "image", "source": {"type": "base64", "media_type": i["mime"], "data": i["b64"]}} for i in m["images"]] + [{"type": "text", "text": m["content"] or "(see image)"}]
                    else: cont = m["content"]
                    am.append({"role": m["role"], "content": cont})
                body = {"model": model, "max_tokens": max_tokens or 4096, "stream": True, "temperature": min(temperature, 1.0), "messages": am}
                if s: body["system"] = s
                async with c.stream("POST", base + "/v1/messages", json=body, headers=_hdr(p)) as r:
                    if r.status_code >= 400: raise ProviderError(f"Anthropic HTTP {r.status_code}: {(await r.aread()).decode()[:300]}", r.status_code in (429, 500, 502, 503, 529))
                    async for line in r.aiter_lines():
                        if line.startswith("data:"):
                            try: j = json.loads(line[5:])
                            except Exception: continue
                            if j.get("type") == "content_block_delta" and j["delta"].get("type") == "text_delta": yield j["delta"]["text"]
                            elif j.get("type") == "error": raise ProviderError(j["error"].get("message", "error"))
            else:
                body = {"model": model, "stream": True, "temperature": temperature,
                        "messages": [{"role": m["role"], "content": _openai_content(m)} for m in msgs]}
                if max_tokens: body["max_tokens"] = max_tokens
                async with c.stream("POST", base + "/chat/completions", json=body, headers=_hdr(p)) as r:
                    if r.status_code >= 400: raise ProviderError(f"{p['name']} HTTP {r.status_code}: {(await r.aread()).decode()[:300]}", r.status_code in (429, 500, 502, 503))
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"): continue
                        d = line[5:].strip()
                        if d == "[DONE]": break
                        try: j = json.loads(d)
                        except Exception: continue
                        ch = (j.get("choices") or [{}])[0]
                        t = (ch.get("delta") or {}).get("content")
                        if t: yield t
    except ProviderError: raise
    except httpx.ConnectError: raise ProviderError(f"Cannot reach {p['name']} at {base}. Is it running?", True)
    except httpx.TimeoutException: raise ProviderError(f"{p['name']} timed out", True)
    except Exception as e: raise ProviderError(f"{type(e).__name__}: {e}")

async def complete(p, model, msgs, **kw):
    out = []
    async for t in stream_chat(p, model, msgs, **kw): out.append(t)
    return "".join(out)

def resolve(uid, model_id):
    """model_id = 'provider::model'. Returns (provider, model) or raises."""
    if not model_id or "::" not in model_id: raise ProviderError("No model selected. Configure a provider in Settings.")
    pn, m = model_id.split("::", 1)
    for p in user_providers(uid):
        if p["name"] == pn: return p, m
    raise ProviderError(f"Provider '{pn}' is not configured")
