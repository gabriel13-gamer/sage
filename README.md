# Sage — a private, self-hosted AI assistant (web app, installable in Chrome)

Sage is a real application, not a mock: it connects to **actual** model providers (local Ollama or cloud APIs) and has persistent memory, live web research with verified citations, file intelligence, a sandboxed coding mode, and an approval-gated autonomous agent. **Sage ships without a model.** It never pretends one exists: the header shows exactly which provider/model answered, and with none connected it tells you so.

## Install & run (2 minutes)
Requirements: Python 3.10+ (tested 3.14), `bwrap` (bubblewrap) for code sandboxing, optional `tesseract` for image OCR.
```bash
cd sage
./start.sh            # creates .venv, installs deps, serves http://127.0.0.1:8000
```
Open **http://localhost:8000** in Chrome → create an account → **Install** (the ⤓ button in the header, or Chrome's install icon in the address bar) to get it as a desktop app. (Chrome allows PWA install on `localhost` or HTTPS.)

## Connect a model (Settings → Model providers)
| Option | Cost | How |
|---|---|---|
| **Ollama (local)** | free | `curl -fsSL https://ollama.com/install.sh \| sh` then `ollama pull llama3.2` (vision: `ollama pull llava`). Auto-detected at `http://localhost:11434`. |
| **LM Studio / llama.cpp server** | free | Start its OpenAI-compatible server, add preset *LM Studio* / *Custom*. |
| **Google Gemini** | free tier | Get a key at aistudio.google.com → preset *Google Gemini*. |
| **Groq / OpenRouter** | free tiers/models | Key from their consoles → matching preset. |
| **OpenAI / Anthropic** | paid (your key) | Paste key. |
Keys are encrypted at rest (Fernet) and never sent back to the browser. You can alternatively export `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` before `./start.sh`.
Search backends: Bing/DuckDuckGo HTML are used by default (no key). For reliability set `SEARXNG_URL=https://your-instance` or `BRAVE_API_KEY=...`.
Other env: `SAGE_DB` (db path), `SAGE_SECURE_COOKIE=1` (when served over HTTPS), `HOST`, `PORT`.

## Using Sage
- **Chat / Research / Code / Agent** tabs. Research → tick **Deep** for planned multi-query research with a gap-filling second round.
- 📎 attach or drag-drop files (PDF, DOCX, TXT, CSV, XLSX, PNG/JPG, code, Markdown). 🎙 dictate, 🗣 voice conversation.
- Under answers: Copy · Regenerate · 🔊 · **Remember…** (the model *proposes*; you tick what to save).
- ✎ edit a message to branch the conversation; use ‹ › to navigate versions.
- Shortcuts: Alt+N new chat · / search · Ctrl/Cmd+K model · Alt+1–4 modes · Esc close.

## Tests
```bash
.venv/bin/pip install pytest playwright reportlab && .venv/bin/python -m playwright install chromium
.venv/bin/python tests/test_all.py   # 93 end-to-end checks -> docs/test_results.txt
.venv/bin/python tests/ui_check.py   # headless-Chromium UI test -> docs/screens/
```
`tests/mock_llm.py` is a scripted OpenAI-compatible **test double** used only by tests; the app never starts it.

See `docs/ARCHITECTURE.md`, `docs/database.sql`, `docs/FEATURES.md`, `docs/LIMITATIONS.md`, `docs/test_results.txt`.

## Hosted mode

Live site: https://sage-ai.pplx.app (free hosted model, no setup). Set `SAGE_PUBLIC=1` to run in hosted mode: only the free keyless model provider is available, user-supplied provider endpoints and schedules are disabled, and sessions use bearer tokens. `./build_public.sh` builds the static frontend into `dist/`.
