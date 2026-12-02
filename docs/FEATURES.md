# Feature list
**Models**: Ollama (local), LM Studio/llama.cpp, OpenAI, Anthropic, Gemini, Groq, OpenRouter, any OpenAI-compatible endpoint · model list fetched live · switch per message · streaming · auto-retry on 429/5xx/timeouts · Retry button · stop button · context budget + disclosed trimming.
**Chat**: Markdown, tables, syntax-highlighted code with copy / open-in-editor, KaTeX math, FTS5 search, edit → branch, regenerate, branch navigation, export md/json, delete, rename, projects.
**Memory**: approve-to-save, proposals from the model, inspect/search/edit/supersede/delete/wipe, assumption vs fact labels, per-project scope.
**Research**: multi-engine search, page reading, citations with URLs and retrieval time, recency labels, citation validation, failed-source disclosure, Deep mode.
**Files**: PDF, DOCX, TXT, CSV, XLSX, PNG/JPG/WebP/GIF (OCR), code, Markdown · chunk index (vectors + FTS5) · whole-doc inclusion for small files, retrieval for big ones · pandas tool (describe, groupby, filter, corr…) · multi-file Q&A and comparison.
**Coding**: editor with live highlighting (10 languages), sandboxed run, stdin, workspace files, repo analysis, unit-test runner (`run_workspace_file pytest`), HTML/CSS preview in an isolated iframe, "ask Sage about this code".
**Agent**: plan, parallel role workers, tool selection, approvals, retries, error feedback, verified-action ledger, run history.
**Tools (16 + custom)**: calculator, datetime, web_search, read_webpage, file_list/read/write/edit/delete, run_code, run_workspace_file, analyze_data, generate_document (docx/md/html), repo_analyze, search_knowledge, image_understand, `custom:*`.
**Voice**: browser speech recognition (dictation + voice-conversation loop), speech synthesis with configurable voice/speed/pitch.
**Personas**: Professional, Friendly, Creative, Technical, Concise, Teacher, Researcher, Custom + custom instructions.
**Knowledge**: notes, uploads, collections, projects, cross-KB search, automatic retrieval into answers.
**Advanced**: usage stats, knowledge graph (SVG), schedules (explicit approval, runs in-process), workflows (chained prompts), custom sandboxed tools.
**Privacy**: export all data, delete conversations/memories/documents/logs/workspace, delete account.
