# Sage — TODO / status
Legend: [x] done and tested · [~] done, limited (see LIMITATIONS) · [ ] not done

- [x] P1 Identity/UI: dark violet glass UI, conversation-first, responsive, PWA (installable in Chrome)
- [x] P2 Engine: Ollama, OpenAI-compatible (OpenAI/Groq/OpenRouter/Gemini/LM Studio/custom), Anthropic; streaming; retry; switching; actual model shown
- [x] P3 Conversation: markdown, code, tables, KaTeX math, search (FTS5), edit, regenerate, branching, export (md/json), delete, context trimming
- [x] P4 Memory: user-approved, kinds + confidence (fact/assumption), supersede history, semantic search, inspect/edit/delete/wipe
- [~] P5 Research: real search (Bing HTML / DDG / SearXNG / Brave), real page fetch, citations validated, recency labels, deep mode (planned queries + gap round)
- [~] P6 Files: PDF, DOCX, TXT, CSV, XLSX, images (OCR), code, Markdown; chunking + hybrid retrieval; pandas analysis
- [~] P7 Coding: editor with highlighting, sandboxed run (python/js/cpp/sql/bash; java/kotlin/ts only if runtimes installed), workspace files, repo analysis
- [x] P8 Agent: plan, parallel steps, tool loop, approvals, retry, ledger-based honest report
- [x] P9 Tools: 16 tools + custom tools, schemas, permissions, logs
- [~] P10 Multimodal: image upload (OCR always; vision only when selected model supports it), voice via browser Web Speech API
- [x] P11 Personas + custom instructions
- [x] P12 Knowledge: notes, uploads, collections, projects, cross-KB search
- [x] P13 UX: shortcuts, empty states, loaders, errors, mobile
- [x] P14 Security: scrypt, encrypted keys, CSRF, CSP, rate limits, SSRF guard, sandbox, data deletion
- [~] P15 Advanced: multi-agent steps, project memory/instructions, schedules (in-process), custom tools, graph, usage, workflows
- [x] P16 Tests: tests/test_all.py (93 checks), tests/ui_check.py (headless Chromium)
- [x] P17 Docs
- [ ] Neural embeddings (needs a local embedding model), OCR for scanned PDFs, Java/Kotlin/TS runtimes, HTTPS/public deployment (needs your authorization)
