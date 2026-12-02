"""Web research: real search (DuckDuckGo HTML endpoint, no key) + real page fetches. Every source records whether it was actually fetched."""
import httpx, re, asyncio, time
from urllib.parse import urlparse, parse_qs, unquote
from bs4 import BeautifulSoup
from . import security
UA = {"User-Agent": "Mozilla/5.0 (compatible; SageBot/1.0; +local research assistant)"}

import os, base64
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}

def _unbing(href):
    try:
        u = parse_qs(urlparse(href).query).get("u", [""])[0]
        if u.startswith("a1"):
            b = u[2:]; b += "=" * (-len(b) % 4)
            return base64.urlsafe_b64decode(b).decode()
    except Exception: pass
    return href

async def _bing(q, n):
    async with httpx.AsyncClient(timeout=15, headers=BROWSER_UA, follow_redirects=True) as c:
        r = await c.get("https://www.bing.com/search", params={"q": q, "setlang": "en"}); r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml"); out = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        if not a: continue
        href = a.get("href", "")
        if "bing.com/ck/a" in href: href = _unbing(href)
        sn = li.select_one(".b_caption p, p")
        out.append({"title": a.get_text(" ", strip=True), "url": href, "snippet": sn.get_text(" ", strip=True) if sn else "", "engine": "bing"})
        if len(out) >= n: break
    return out

async def _ddg(q, n):
    async with httpx.AsyncClient(timeout=15, headers=BROWSER_UA, follow_redirects=True) as c:
        r = await c.post("https://html.duckduckgo.com/html/", data={"q": q}); r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml"); out = []
    for res in soup.select(".result"):
        a = res.select_one(".result__a")
        if not a: continue
        href = a.get("href", "")
        if "uddg=" in href: href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        if href.startswith("//"): href = "https:" + href
        sn = res.select_one(".result__snippet")
        out.append({"title": a.get_text(" ", strip=True), "url": href, "snippet": sn.get_text(" ", strip=True) if sn else "", "engine": "duckduckgo"})
        if len(out) >= n: break
    return out

async def _searx(q, n):
    base = os.environ["SEARXNG_URL"].rstrip("/")
    async with httpx.AsyncClient(timeout=15, headers=BROWSER_UA) as c:
        r = await c.get(base + "/search", params={"q": q, "format": "json"}); r.raise_for_status()
    return [{"title": x["title"], "url": x["url"], "snippet": x.get("content", ""), "engine": "searxng"} for x in r.json().get("results", [])[:n]]

async def _brave(q, n):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get("https://api.search.brave.com/res/v1/web/search", params={"q": q, "count": n}, headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"], "Accept": "application/json"}); r.raise_for_status()
    return [{"title": x["title"], "url": x["url"], "snippet": x.get("description", ""), "engine": "brave", "age": x.get("age")} for x in r.json().get("web", {}).get("results", [])[:n]]

async def search(query, n=8):
    engines = []
    if os.environ.get("SEARXNG_URL"): engines.append(_searx)
    if os.environ.get("BRAVE_API_KEY"): engines.append(_brave)
    engines += [_bing, _ddg]
    errs = []
    for e in engines:
        try:
            out = await e(query, n)
            if out: return out
            errs.append(f"{e.__name__}: no results")
        except Exception as ex: errs.append(f"{e.__name__}: {type(ex).__name__}")
    raise RuntimeError("All search engines failed (" + "; ".join(errs) + ")")

DATE_RE = re.compile(r"(20\d{2}|19\d{2})[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12]\d|3[01])")
async def fetch_page(url, max_chars=12000):
    security.check_public_url(url)
    async with httpx.AsyncClient(timeout=20, headers=UA, follow_redirects=True, max_redirects=4) as c:
        r = await c.get(url)
        security.check_public_url(str(r.url))
        r.raise_for_status()
        ct = r.headers.get("content-type", "")
        if "html" not in ct and "text" not in ct: raise ValueError(f"Unsupported content type {ct}")
        raw = r.text[:2_000_000]
    soup = BeautifulSoup(raw, "lxml")
    published = None
    for sel in ['meta[property="article:published_time"]', 'meta[name="date"]', 'meta[name="pubdate"]', 'meta[itemprop="datePublished"]', 'time[datetime]']:
        t = soup.select_one(sel)
        if t:
            v = t.get("content") or t.get("datetime")
            m = DATE_RE.search(v or "")
            if m: published = f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"; break
    title = (soup.title.string or "").strip() if soup.title else url
    for t in soup(["script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg"]): t.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", main.get_text("\n", strip=True)))
    return {"url": str(r.url), "title": title[:200], "text": text[:max_chars], "published": published, "fetched_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "chars": len(text)}

def recency(published, today=None):
    if not published: return "date unknown"
    y = int(published[:4]); ty = int((today or time.strftime("%Y-%m-%d"))[:4])
    age = ty - y
    return f"published {published} (" + ("recent" if age <= 1 else f"{age} years old - may be outdated") + ")"

async def gather(queries, per_query=5, fetch_top=6, progress=None):
    """Search several queries, fetch pages concurrently. Returns sources list with status per source (fetched/failed)."""
    seen, cands, errors = set(), [], []
    for q in queries:
        try: res = await search(q, per_query + 2)
        except Exception as e: errors.append(f"search '{q}': {e}"); continue
        for r in res:
            if r["url"] not in seen: seen.add(r["url"]); cands.append(r)
        if progress: await progress(f"searched: {q} ({len(res)} results)")
    cands = cands[:fetch_top + 4]
    sem = asyncio.Semaphore(4)
    async def one(r):
        async with sem:
            try: p = await fetch_page(r["url"]); p["snippet"] = r["snippet"]; p["status"] = "fetched"; return p
            except Exception as e: return {"url": r["url"], "title": r["title"], "snippet": r["snippet"], "text": "", "status": "failed", "error": str(e)[:120]}
    pages = await asyncio.gather(*[one(r) for r in cands])
    ok = [p for p in pages if p["status"] == "fetched"][:fetch_top]
    failed = [p for p in pages if p["status"] == "failed"]
    for i, p in enumerate(ok, 1): p["n"] = i; p["recency"] = recency(p.get("published"))
    return {"sources": ok, "failed": failed, "errors": errors}
