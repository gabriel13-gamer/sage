# Architecture
Browser (vanilla JS PWA, no build step) ⇄ FastAPI (`app/main.py`) ⇄ SQLite (WAL, FTS5) + files on disk.

| Module | Role |
|---|---|
| `app/main.py` | HTTP API, auth, CSRF/CSP middleware, rate limiting, SSE streaming, scheduler loop |
| `app/engine.py` | Context builder (persona, project instructions, approved memories, document/knowledge retrieval, history window), chat stream with retry, research pipeline, autonomous agent |
| `app/providers.py` | Provider adapters: Ollama `/api/chat`, OpenAI-compatible `/chat/completions`, Anthropic `/v1/messages`; real model listing; no fallbacks |
| `app/tools.py` | Tool registry (schema, permission `auto|ask`, handler) + execution log |
| `app/sandbox.py` | bubblewrap sandbox: `--unshare-all` (no network, new pid/ipc/uts/user ns), read-only system dirs, empty tmpfs, rlimits (CPU 10 s, 1 GB RAM, 20 MB files, 128 procs), wall timeout; refuses to run if bwrap missing |
| `app/research.py` | Search (SearXNG/Brave/Bing/DDG), page fetch with SSRF guard, text extraction, publish-date detection, recency labels |
| `app/files.py`, `app/embed.py` | Document parsing; chunking; local hashed word+trigram+bigram vectors (numpy) combined with FTS5 keyword rank |
| `app/security.py` | scrypt hashing, sessions (SHA-256 of token stored), Fernet key encryption, rate limiter, filename sanitising, SSRF check |
| `static/` | UI, service worker (app shell cache only; `/api` never cached), manifest, vendored marked/DOMPurify/highlight.js/KaTeX |

## Key flows
- **Chat**: `POST /api/chat` stores the user message (parent = branch point) → builds context → streams `token` events (SSE) → stores the assistant message with the real `provider::model`, context stats (memories used, trimmed count) in `meta`. Edit = new user message under the same parent (new branch); regenerate = new assistant sibling; conversation `leaf_id` selects the active branch.
- **Research**: plan queries (deep) → search → fetch pages concurrently → (deep) ask the model for gaps → follow-up search → numbered sources block with date/recency/retrieval time → model must cite `[n]` → server validates citations (flags non-existent numbers, flags absence of citations). Pages that failed are listed as *not used*.
- **Agent**: model produces JSON plan → steps scheduled by `depends_on` (independent steps run in parallel as separate role-prompted workers) → each worker loops JSON tool calls → `ask` tools emit an `approval` event and block until the user answers (10 min timeout = deny) → failures are fed back for correction (3 consecutive errors fail the step) → final report is generated from a **server-built ledger of tool calls** and the ledger is appended verbatim, so the report cannot claim actions that did not happen.
- **Memory**: only created by explicit user action or by approving model proposals. Updating creates a new row and marks the old one `superseded`. Kinds: fact, preference, decision, project, assumption; confidence: stated, inferred, assumption. Retrieved by vector similarity (+ always-on preferences) and injected labelled.

## Security model
Session cookie `HttpOnly; SameSite=Strict` (+`Secure` with `SAGE_SECURE_COOKIE=1`), per-session CSRF header, Origin check, CSP `script-src 'self'`, DOMPurify on all rendered Markdown, per-user row scoping on every query, 25 MB upload limit with extension allow-list and random on-disk names, workspace path-escape checks, SSRF guard (no private/loopback/link-local, re-checked after redirects), rate limits (login 10/5 min, register, chat, tools, uploads), account + data deletion.
