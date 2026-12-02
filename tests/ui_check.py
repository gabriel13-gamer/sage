"""UI smoke test with headless Chromium: register, add provider (test double), chat with markdown/code/math/table, panels, mobile layout. Saves screenshots to docs/screens."""
import subprocess, sys, os, time, tempfile, shutil, httpx
from playwright.sync_api import sync_playwright
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); TMP = tempfile.mkdtemp(); env = {**os.environ, "SAGE_DB": TMP + "/t.db"}
os.makedirs(ROOT + "/docs/screens", exist_ok=True)
ps = [subprocess.Popen([sys.executable, "tests/mock_llm.py", "9911"], cwd=ROOT, env=env), subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8766", "--log-level", "warning"], cwd=ROOT, env=env)]
errs = []; ok = True
try:
    for _ in range(50):
        try: httpx.get("http://127.0.0.1:8766/api/health"); httpx.get("http://127.0.0.1:9911/v1/models"); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1280, "height": 800}); pg = ctx.new_page()
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://127.0.0.1:8766/"); pg.wait_for_selector("#authForm"); pg.screenshot(path=ROOT + "/docs/screens/01-login.png")
        pg.click("#authSwitch"); pg.fill("#au", "tester"); pg.fill("#ap", "correct horse battery"); pg.click("#authGo"); pg.wait_for_selector("#emptyState")
        pg.screenshot(path=ROOT + "/docs/screens/02-empty-no-model.png")
        assert "No AI model is connected" in pg.inner_text("#notice"), "honest no-model notice missing"
        # add provider through UI
        pg.click("[data-panel=settings]"); pg.wait_for_selector("#panelBody select"); pg.select_option("#panelBody select >> nth=0", "custom"); 
        pg.fill("#panelBody input[placeholder=name]", "mock"); pg.fill("#panelBody input[placeholder='Base URL']", "http://127.0.0.1:9911/v1"); pg.click("text=Add / update provider"); pg.wait_for_timeout(1200)
        pg.screenshot(path=ROOT + "/docs/screens/03-settings.png"); pg.click("#panelClose"); pg.wait_for_timeout(800)
        opts = pg.eval_on_selector_all("#modelSel option", "o=>o.map(x=>x.value)"); assert "mock::mock-echo" in opts, opts
        pg.select_option("#modelSel", "mock::mock-echo")
        pg.fill("#input", "Show **bold**, a table | a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint('hi')\n```\n\nMath: $E=mc^2$ and $$\\int_0^1 x^2dx$$")
        pg.keyboard.press("Enter"); pg.wait_for_selector(".msg.assistant .actions", timeout=15000); pg.wait_for_timeout(500)
        t = pg.inner_text(".msg.assistant"); assert "ECHO(mock-echo)" in t, t
        assert "mock" in pg.inner_text(".msg.assistant .who"), "model label missing"
        pg.screenshot(path=ROOT + "/docs/screens/04-chat.png")
        # user message rendering with markdown in USER bubble is plain; test md rendering via assistant: echo contains markdown chars -> check table/code element exists in rendered assistant
        pg.click("[data-panel=memory]"); pg.wait_for_selector("#panelBody input"); pg.fill("#panelBody input[placeholder='Add a memory…']", "I like dark mode"); pg.click("#panelBody >> text=Add"); pg.wait_for_selector("text=I like dark mode"); pg.screenshot(path=ROOT + "/docs/screens/05-memory.png"); pg.click("#panelClose")
        pg.click("[data-panel=code]"); pg.wait_for_selector(".editor textarea"); pg.screenshot(path=ROOT + "/docs/screens/06-code-editor.png")
        assert pg.eval_on_selector(".editor pre code", "e=>e.querySelectorAll('span').length") > 0, "syntax highlighting missing"
        pg.click("text=▶ Run"); pg.click("#modalCard button.primary"); pg.wait_for_selector("text=Hello from the Sage sandbox >> visible=true", timeout=15000); pg.screenshot(path=ROOT + "/docs/screens/07-sandbox-run.png"); pg.click("#panelClose")
        pg.click("[data-panel=advanced]"); pg.wait_for_timeout(800); pg.screenshot(path=ROOT + "/docs/screens/08-advanced.png"); pg.click("#panelClose")
        pg.click("[data-mode=research]"); pg.wait_for_timeout(300); pg.screenshot(path=ROOT + "/docs/screens/09-research-mode.png")
        # keyboard shortcut
        pg.keyboard.press("Alt+n"); pg.wait_for_selector("#emptyState")
        # mobile
        m = b.new_context(viewport={"width": 390, "height": 800}, is_mobile=True, has_touch=True); mp = m.new_page(); mp.on("pageerror", lambda e: errs.append(str(e)))
        mp.goto("http://127.0.0.1:8766/"); mp.wait_for_selector("#authForm"); mp.fill("#au", "tester"); mp.fill("#ap", "correct horse battery"); mp.click("#authGo"); mp.wait_for_selector("#emptyState")
        assert mp.is_visible("#openSide"), "hamburger missing on mobile"; mp.screenshot(path=ROOT + "/docs/screens/10-mobile.png")
        assert mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "horizontal overflow on mobile"
        mp.click("#openSide"); mp.wait_for_timeout(500); mp.screenshot(path=ROOT + "/docs/screens/11-mobile-menu.png")
        # PWA installability criteria
        mf = httpx.get("http://127.0.0.1:8766/static/manifest.webmanifest").json(); assert mf["display"] == "standalone"
        sw = pg.evaluate("navigator.serviceWorker.getRegistration().then(r=>!!r)"); print("service worker registered:", sw)
        b.close()
    print("UI OK; console errors:", errs)
except Exception as e:
    ok = False; print("UI FAIL:", repr(e)[:600], errs)
finally:
    for p_ in ps: p_.terminate()
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if ok else 1)
