// Backend base: empty when served by the Sage server itself; a proxy path when the UI is hosted separately from the API.
const API = (window.__API_BASE__ && !String(window.__API_BASE__).startsWith("__PORT_")) ? String(window.__API_BASE__).replace(/\/$/, "") : "";
"use strict";
// Hosted mode: the session token travels in an Authorization header (cookies are unreliable behind the shared-domain proxy).
if (API) {
  const _f = window.fetch.bind(window); let mem = "";
  const ls = { get: () => { try { return localStorage.getItem("sage_tok") || mem; } catch { return mem; } }, set: v => { mem = v; try { localStorage.setItem("sage_tok", v); } catch { } }, del: () => { mem = ""; try { localStorage.removeItem("sage_tok"); } catch { } } };
  window.fetch = async (u, o = {}) => {
    const t = ls.get(); const h = new Headers(o.headers || {}); if (t) h.set("Authorization", "Bearer " + t);
    const r = await _f(u, { ...o, headers: h });
    if (/\/auth\/(login|register)$/.test(String(u)) && r.ok) { try { const j = await r.clone().json(); if (j.token) ls.set(j.token); } catch { } }
    if (/\/auth\/logout$/.test(String(u))) ls.del();
    return r;
  };
}
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const S = { csrf: "", user: "", conv: null, convs: [], providers: [], settings: {}, mode: "chat", docs: [], busy: false, ctrl: null, voice: false, lastSend: null, projects: [], projFilter: "" };
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function el(tag, attrs = {}, ...kids) { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) { if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "html") e.innerHTML = v; else e.setAttribute(k, v); } kids.flat().forEach(c => e.append(c?.nodeType ? c : document.createTextNode(c ?? ""))); return e; }
function toast(m, bad) { const t = $("#toast"); t.textContent = m; t.className = "toast show" + (bad ? " bad" : ""); clearTimeout(toast.t); toast.t = setTimeout(() => t.className = "toast", 3500); }
async function api(path, opts = {}) {
  const o = { method: opts.method || "GET", headers: { "X-CSRF-Token": S.csrf }, credentials: "same-origin" };
  if (opts.body instanceof FormData) o.body = opts.body; else if (opts.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  if (opts.signal) o.signal = opts.signal;
  const r = await fetch(API + "/api" + path, o);
  if (r.status === 401 && !path.startsWith("/auth")) { showAuth(); throw new Error("Session expired"); }
  if (opts.raw) return r;
  let j = null; try { j = await r.json(); } catch { }
  if (!r.ok) throw new Error((j && (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail))) || ("HTTP " + r.status));
  return j;
}
const confirmBox = (title, body, yes = "Allow", danger = false) => new Promise(res => {
  const m = $("#modal"), c = $("#modalCard"); c.innerHTML = "";
  c.append(el("h3", {}, title), el("div", { class: "muted", style: "white-space:pre-wrap;max-height:40vh;overflow:auto" }, body),
    el("div", { class: "row" }, el("button", { class: "btn " + (danger ? "danger" : "primary"), onclick: () => { m.classList.add("hidden"); res(true); } }, yes), el("button", { class: "btn", onclick: () => { m.classList.add("hidden"); res(false); } }, "Cancel")));
  m.classList.remove("hidden");
});
const promptBox = (title, label, val = "") => new Promise(res => {
  const m = $("#modal"), c = $("#modalCard"); c.innerHTML = ""; const i = el("input", { value: val, "aria-label": label, placeholder: label });
  const ok = () => { m.classList.add("hidden"); res(i.value); };
  i.addEventListener("keydown", e => e.key === "Enter" && ok());
  c.append(el("h3", {}, title), i, el("div", { class: "row" }, el("button", { class: "btn primary", onclick: ok }, "OK"), el("button", { class: "btn", onclick: () => { m.classList.add("hidden"); res(null); } }, "Cancel")));
  m.classList.remove("hidden"); i.focus();
});

// ---------- markdown
marked.setOptions({ gfm: true, breaks: false });
function mathPass(src) { // protect math from markdown, render with KaTeX
  const store = [];
  const keep = (tex, disp) => { try { store.push(katex.renderToString(tex, { displayMode: disp, throwOnError: false })); } catch { store.push(esc(tex)); } return `@@M${store.length - 1}@@`; };
  let t = src.replace(/```[\s\S]*?```/g, m => m.replace(/\$/g, "&#36;")).replace(/`[^`\n]*`/g, m => m.replace(/\$/g, "&#36;"));
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, (_, a) => keep(a, true)).replace(/\\\[([\s\S]+?)\\\]/g, (_, a) => keep(a, true)).replace(/\\\(([\s\S]+?)\\\)/g, (_, a) => keep(a, false)).replace(/(?<![\\$\d])\$([^\s$][^$\n]*?[^\s$\\]|[^\s$\\])\$(?!\d)/g, (_, a) => keep(a, false));
  return { t, store };
}
function renderMd(src) {
  const { t, store } = mathPass(src || "");
  let html = DOMPurify.sanitize(marked.parse(t), { ADD_ATTR: ["target"] });
  html = html.replace(/@@M(\d+)@@/g, (_, i) => store[i]).replace(/&amp;#36;/g, "$");
  const d = el("div", { class: "md", html: DOMPurify.sanitize(html, { ADD_TAGS: ["math", "semantics", "annotation", "mrow", "mi", "mo", "mn", "msup", "msub", "mfrac", "msqrt", "mtext", "mspace", "mover", "munder", "mtable", "mtr", "mtd", "munderover", "mstyle", "mpadded", "menclose", "svg", "path", "line"], ADD_ATTR: ["style", "encoding", "xmlns", "d", "viewBox", "stretchy", "width", "height", "aria-hidden", "preserveAspectRatio"] }) });
  $$("a", d).forEach(a => { a.target = "_blank"; a.rel = "noopener noreferrer nofollow"; });
  $$("pre", d).forEach(pre => {
    const code = pre.querySelector("code"); if (!code) return;
    const lang = (code.className.match(/language-(\w+)/) || [])[1] || "text";
    try { code.innerHTML = lang !== "text" && hljs.getLanguage(lang) ? hljs.highlight(code.textContent, { language: lang }).value : hljs.highlightAuto(code.textContent).value; } catch { }
    const wrap = el("div", { class: "cb" }); const txt = code.textContent;
    const head = el("div", { class: "ch" }, el("span", {}, lang), el("span", { class: "grow" }),
      el("button", { class: "btn sm", onclick: () => navigator.clipboard.writeText(txt).then(() => toast("Copied")) }, "Copy"),
      el("button", { class: "btn sm", onclick: () => openCode(txt, lang) }, "Open in editor"));
    pre.replaceWith(wrap); wrap.append(head, pre);
  });
  return d;
}

// ---------- auth
let regMode = false;
function showAuth() { $("#app").classList.add("hidden"); $("#auth").classList.remove("hidden"); }
$("#authSwitch").onclick = () => { regMode = !regMode; $("#authGo").textContent = regMode ? "Create account" : "Sign in"; $("#authSwitch").textContent = regMode ? "I already have an account" : "Create an account"; $("#ap").autocomplete = regMode ? "new-password" : "current-password"; };
$("#authForm").onsubmit = async e => {
  e.preventDefault(); $("#authErr").textContent = "";
  try { const r = await api(regMode ? "/auth/register" : "/auth/login", { method: "POST", body: { username: $("#au").value, password: $("#ap").value } }); S.csrf = r.csrf; S.user = r.username; $("#ap").value = ""; await boot(); }
  catch (er) { $("#authErr").textContent = er.message; }
};
$("#logout").onclick = async () => { await api("/auth/logout", { method: "POST" }); location.reload(); };

// ---------- boot
async function boot() {
  $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden"); $("#who").textContent = "@" + S.user;
  S.settings = await api("/settings"); await Promise.all([loadProviders(), loadConvs(), loadProjects()]);
  setMode(S.mode); newChatView();
}
async function init() {
  if ("serviceWorker" in navigator) !API && navigator.serviceWorker.register("/sw.js").catch(() => { });
  try { const r = await api("/auth/me"); S.csrf = r.csrf; S.user = r.username; await boot(); } catch { showAuth(); }
}
let deferredInstall; window.addEventListener("beforeinstallprompt", e => { e.preventDefault(); deferredInstall = e; $("#installBtn").hidden = false; });
$("#installBtn").onclick = async () => { if (deferredInstall) { deferredInstall.prompt(); deferredInstall = null; $("#installBtn").hidden = true; } };

// ---------- providers / models
async function loadProviders() {
  const r = await api("/providers"); S.providers = r.providers; S.presets = r.presets; S.public = r.public;
  const sel = $("#modelSel"); const cur = S.model || S.settings.default_model || sel.value; sel.innerHTML = "";
  let n = 0;
  for (const p of S.providers) {
    if (!p.models.length) continue;
    const g = el("optgroup", { label: p.name + (p.kind === "ollama" ? " (local)" : "") });
    p.models.forEach(m => { g.append(el("option", { value: p.name + "::" + m }, m)); n++; }); sel.append(g);
  }
  if (!n) sel.append(el("option", { value: "" }, "No model available"));
  if ([...sel.options].some(o => o.value === cur)) sel.value = cur; S.model = sel.value; updateModelNow(); renderEmptyNotice();
}
function updateModelNow() { $("#modelNow").textContent = S.model ? "Using " + S.model.replace("::", " · ") : "No model connected"; }
$("#modelSel").onchange = e => { S.model = e.target.value; updateModelNow(); };

// ---------- conversations
async function loadProjects() { S.projects = await api("/projects"); const f = $("#projFilter"); f.innerHTML = ""; f.append(el("option", { value: "" }, "All chats")); S.projects.forEach(p => f.append(el("option", { value: p.id }, "📁 " + p.name))); f.append(el("option", { value: "__new" }, "＋ New project…")); f.value = S.projFilter; }
$("#projFilter").onchange = async e => { if (e.target.value === "__new") { const n = await promptBox("New project", "Project name"); if (n) { await api("/projects", { method: "POST", body: { name: n } }); await loadProjects(); } e.target.value = S.projFilter; return; } S.projFilter = e.target.value; loadConvs(); };
async function loadConvs(q) {
  const list = $("#convList"); list.innerHTML = "";
  if (q) {
    const r = await api("/search?q=" + encodeURIComponent(q));
    if (!r.length) list.append(el("div", { class: "muted tiny", style: "padding:10px" }, "No matches."));
    r.forEach(x => list.append(el("div", { class: "conv", onclick: () => openConv(x.conv_id) }, el("div", { style: "min-width:0" }, el("div", { class: "t" }, x.title || "Chat"), el("div", { class: "tiny muted snip", html: DOMPurify.sanitize(x.snip, { ALLOWED_TAGS: ["mark"] }) })))));
    return;
  }
  S.convs = await api("/conversations" + (S.projFilter ? "?project_id=" + S.projFilter : ""));
  if (!S.convs.length) list.append(el("div", { class: "muted tiny", style: "padding:10px" }, "No conversations yet. Say hello."));
  const now = Date.now() / 1000; let last = "";
  S.convs.forEach(c => {
    const age = (now - c.updated) / 86400, g = age < 1 ? "Today" : age < 7 ? "This week" : "Older";
    if (g !== last) { list.append(el("div", { class: "group" }, g)); last = g; }
    const row = el("div", { class: "conv" + (S.conv?.id === c.id ? " on" : ""), onclick: () => openConv(c.id), tabindex: 0 },
      el("span", {}, { chat: "💬", code: "⌨", research: "🔎", agent: "🤖" }[c.mode] || "💬"), el("span", { class: "t" }, c.title),
      el("button", { class: "x", title: "Rename", onclick: async e => { e.stopPropagation(); const t = await promptBox("Rename", "Title", c.title); if (t) { await api("/conversations/" + c.id, { method: "PATCH", body: { title: t } }); loadConvs(); } } }, "✎"),
      el("button", { class: "x", title: "Delete", onclick: async e => { e.stopPropagation(); if (await confirmBox("Delete conversation?", "This permanently deletes “" + c.title + "” and all its branches.", "Delete", true)) { await api("/conversations/" + c.id, { method: "DELETE" }); if (S.conv?.id === c.id) newChatView(); loadConvs(); } } }, "🗑"));
    row.addEventListener("keydown", e => e.key === "Enter" && openConv(c.id)); list.append(row);
  });
}
let st; $("#searchBox").oninput = e => { clearTimeout(st); st = setTimeout(() => loadConvs(e.target.value.trim() || undefined), 250); };
function closeSide() { $("#side").classList.remove("open"); $("#scrim").classList.add("hidden"); }
$("#openSide").onclick = () => { $("#side").classList.add("open"); $("#scrim").classList.remove("hidden"); }; $("#closeSide").onclick = closeSide; $("#scrim").onclick = closeSide;
function newChatView() { S.conv = null; S.docs = []; renderAttach(); const c = $("#chat"); c.innerHTML = ""; c.append(emptyState()); renderEmptyNotice(); loadConvs(); closeSide(); $("#input").focus(); }
$("#newChat").onclick = newChatView;
function emptyState() {
  const ex = { chat: ["Explain how transformers work, with a table comparing attention variants", "Help me plan a week of meals under 60 EUR", "Solve $\\int_0^1 x^2 e^x\\,dx$ step by step"], research: ["What are the latest developments in solid-state batteries?", "Compare the main open-source vector databases"], code: ["Write a Python function to merge overlapping intervals, with tests", "Explain this error: TypeError: 'NoneType' object is not subscriptable"], agent: ["Build a one-page website for a fictional robotics startup and save it to my workspace", "Analyze my uploaded CSV and write a report"] }[S.mode];
  return el("div", { class: "empty", id: "emptyState" }, el("div", { class: "logo big" }, el("span", { class: "spark" })), el("h1", {}, "How can I help?"), el("p", { class: "muted" }, { chat: "Ask anything. I remember what you approve, and I show which model answered.", research: "I search the live web, read pages, compare sources and cite only what I actually fetched. Enable Deep for multi-round research.", code: "Generate, debug and run code in a sandbox, with an editor and workspace files.", agent: "Give me a goal. I plan, use tools, ask before sensitive actions, and report only what was verified." }[S.mode]),
    el("div", { id: "notice" }), el("div", { class: "suggest" }, ex.map(t => el("button", { class: "btn", onclick: () => { $("#input").value = t; $("#input").focus(); autosize(); } }, t))));
}
function renderEmptyNotice() {
  const n = $("#notice"); if (!n) return; n.innerHTML = "";
  if (!S.model) n.append(el("div", { class: "notice" }, el("b", {}, "No AI model is connected yet. "), "Sage never fakes a model. Install Ollama and pull a model for local use, or add an API key (OpenAI, Anthropic, Gemini, Groq, OpenRouter…) in ", el("button", { class: "link", onclick: () => openPanel("settings") }, "Settings"), "."));
}
async function openConv(id) {
  const c = await api("/conversations/" + id); S.conv = c; S.docs = []; renderAttach(); setMode(c.mode, true);
  const box = $("#chat"); box.innerHTML = ""; c.messages.forEach(m => box.append(renderMsg(m))); scrollEnd(); loadConvs(); closeSide();
}
function scrollEnd() { const c = $("#chat"); c.scrollTop = c.scrollHeight; }

// ---------- messages
function renderMsg(m) {
  const meta = m.meta || {}, isU = m.role === "user";
  const d = el("div", { class: "msg " + m.role, "data-id": m.id });
  const who = el("div", { class: "who" }, el("b", {}, isU ? "You" : "Sage"), !isU && m.model ? el("span", { title: "Model that actually produced this answer" }, "· " + m.model.replace("::", " · ")) : "", meta.mode && !isU && meta.mode !== "chat" ? el("span", { class: "tag" }, meta.mode) : "", meta.partial ? el("span", { class: "tag bad" }, "partial") : "");
  const body = el("div", { class: "body" }); if (isU) body.textContent = m.content; else body.append(renderMd(m.content));
  d.append(who, body);
  if (isU && meta.docs?.length) d.append(el("div", { class: "tiny muted" }, "📎 " + meta.docs.length + " file(s) attached"));
  if (meta.sources?.length) d.append(sourcesEl(meta.sources, meta.failed_sources));
  if (meta.invalid_citations?.length) d.append(el("div", { class: "warn" }, "⚠ Model cited non-existent source numbers: " + meta.invalid_citations.join(", ")));
  if (meta.no_citations) d.append(el("div", { class: "warn" }, "⚠ The model did not cite any sources in this answer."));
  d.append(actionsEl(m, body)); return d;
}
function sourcesEl(srcs, failed) {
  const w = el("div", { class: "srcs" });
  srcs.forEach(s => w.append(el("div", { class: "src" }, el("b", {}, "[" + s.n + "]"), el("div", {}, el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, s.title || s.url), el("div", { class: "tiny " + (/old|unknown/.test(s.recency || "") ? "old" : "muted") }, (s.recency || "") + " · retrieved " + (s.fetched_at || ""))))));
  if (failed?.length) w.append(el("div", { class: "tiny muted" }, failed.length + " page(s) could not be read and were NOT used: " + failed.map(f => new URL(f.url).hostname).join(", ")));
  return w;
}
function actionsEl(m, body) {
  const a = el("div", { class: "actions" }), isU = m.role === "user";
  if (m.siblings?.length > 1) a.append(el("span", { class: "nav-br" }, el("button", { title: "Previous version", onclick: () => switchBr(m, -1) }, "‹"), (m.sibling_index + 1) + "/" + m.siblings.length, el("button", { title: "Next version", onclick: () => switchBr(m, 1) }, "›")));
  a.append(el("button", { onclick: () => navigator.clipboard.writeText(m.content).then(() => toast("Copied")) }, "Copy"));
  if (isU) a.append(el("button", { onclick: () => editMsg(m, body) }, "Edit"));
  else { a.append(el("button", { onclick: () => regen(m) }, "Regenerate"), el("button", { onclick: () => speak(m.content) }, "🔊"), el("button", { onclick: () => suggestMemory() }, "Remember…")); }
  return a;
}
async function switchBr(m, dir) { const id = m.siblings[(m.sibling_index + dir + m.siblings.length) % m.siblings.length]; await api(`/conversations/${S.conv.id}/leaf/${id}`, { method: "POST" }); openConv(S.conv.id); }
function editMsg(m, body) {
  const ta = el("textarea", { style: "width:100%;min-height:80px" }); ta.value = m.content;
  const row = el("div", { class: "row" }, el("button", { class: "btn primary sm", onclick: () => { send(ta.value, { parent_id: m.parent_id ?? 0, doc_ids: m.meta?.docs || [] }); } }, "Save as new branch & send"), el("button", { class: "btn sm", onclick: () => openConv(S.conv.id) }, "Cancel"));
  body.replaceChildren(ta, row); ta.focus();
}
async function regen(m) { if (S.busy) return; send(null, { regenerate: true, parent_id: m.parent_id }); }

// ---------- sending / streaming
function autosize() { const t = $("#input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 220) + "px"; }
$("#input").addEventListener("input", autosize);
$("#input").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#send").click(); } });
$("#send").onclick = () => { const v = $("#input").value.trim(); if (v && !S.busy) { $("#input").value = ""; autosize(); send(v, { doc_ids: S.docs.map(d => d.id) }); } };
$("#stop").onclick = () => S.ctrl?.abort();
function setBusy(b) { S.busy = b; $("#send").classList.toggle("hidden", b); $("#stop").classList.toggle("hidden", !b); }
async function ensureConv(firstText) { if (!S.conv) { const r = await api("/conversations", { method: "POST", body: { title: "New chat", mode: S.mode, project_id: S.projFilter ? +S.projFilter : null } }); S.conv = { id: r.id, messages: [], mode: S.mode }; } }
async function send(text, o = {}) {
  if (!S.model) { toast("No model connected. Open Settings to add one.", true); renderEmptyNotice(); return; }
  await ensureConv(); $("#emptyState")?.remove();
  const chat = $("#chat"); if (!o.regenerate) { if (o.parent_id !== undefined) { /* edit: drop later messages from view */ if (o.parent_id === 0) chat.innerHTML = ""; } }
  setBusy(true); S.ctrl = new AbortController(); S.lastSend = { text, o };
  if (o.parent_id !== undefined || o.regenerate) {
    const keepUntil = o.parent_id; const nodes = [...chat.children]; let cut = nodes.findIndex(n => +n.dataset.id === keepUntil);
    if (cut >= 0) nodes.slice(o.regenerate ? cut + 1 : cut + 1).forEach(n => n.remove());
  }
  let userNode = null; if (!o.regenerate) { userNode = renderMsg({ id: 0, role: "user", content: text, meta: { docs: o.doc_ids } }); chat.append(userNode); }
  const aNode = el("div", { class: "msg assistant" }); const body = el("div", { class: "body" }); const live = el("div", { class: "live" });
  const who = el("div", { class: "who" }, el("b", {}, "Sage"), el("span", {}, "· " + S.model.replace("::", " · "))); aNode.append(who, live, body); body.append(el("div", { class: "typing" }, el("i"), el("i"), el("i"))); chat.append(aNode); scrollEnd();
  let acc = "", started = false, final = null, errored = false, planEl = null, steps = {};
  const showStatus = t => { let s = live.querySelector(".status:last-child"); live.append(el("div", { class: "status" }, "◌ " + t)); };
  try {
    const r = await fetch(API + "/api/chat", { method: "POST", signal: S.ctrl.signal, credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRF-Token": S.csrf }, body: JSON.stringify({ conversation_id: S.conv.id, content: text || "", model: S.model, mode: S.mode, parent_id: o.parent_id ?? null, doc_ids: o.doc_ids || [], deep: $("#deep").checked, regenerate: !!o.regenerate }) });
    if (!r.ok) { let j = {}; try { j = await r.json(); } catch { } throw new Error(j.detail || "HTTP " + r.status); }
    const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
    while (true) {
      const { value, done } = await rd.read(); if (done) break; buf += dec.decode(value, { stream: true });
      let i; while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2); if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5));
        switch (ev.type) {
          case "user_message": if (userNode) userNode.dataset.id = ev.id; break;
          case "status": showStatus(ev.text); break;
          case "sources": live.append(sourcesEl(ev.sources, ev.failed)); break;
          case "start": who.lastChild.textContent = "· " + ev.provider + " · " + ev.model; if (ev.context?.vision_sent) who.append(el("span", { class: "tag" }, "image sent")); if (ev.context?.memories?.length) who.append(el("span", { class: "tag", title: "Approved memories used" }, "🧠 " + ev.context.memories.length)); if (ev.context?.dropped) who.append(el("span", { class: "tag", title: "Oldest messages were trimmed to fit context" }, "context trimmed")); break;
          case "token": if (!started) { body.innerHTML = ""; started = true; } acc += ev.text; body.replaceChildren(renderMd(acc)); scrollEnd(); break;
          case "plan": planEl = el("div", { class: "plan" }, el("b", {}, "Plan")); ev.steps.forEach(s => { const r = el("div", { class: "st pending" }, el("span", { class: "dot" }, "○"), el("span", {}, s.title + (s.role ? " · " + s.role : ""))); steps[s.id] = r; planEl.append(r); }); live.append(planEl); body.innerHTML = ""; break;
          case "step": { const r = steps[ev.id]; if (r) { r.className = "st " + ev.status; r.firstChild.textContent = { running: "◐", done: "✓", failed: "✕" }[ev.status]; if (ev.note) r.lastChild.textContent += " — " + ev.note.slice(0, 160); } break; }
          case "tool_call": live.append(el("div", { class: "tcall" }, "→ [step " + ev.step + "] " + ev.tool + " " + JSON.stringify(ev.args).slice(0, 400))); break;
          case "tool_result": live.append(el("div", { class: "tcall", style: ev.ok ? "" : "border-color:var(--bad)" }, (ev.ok ? "✓ " : "✕ ") + ev.tool + ": " + ev.output.slice(0, 600))); scrollEnd(); break;
          case "approval": live.append(approvalEl(ev)); scrollEnd(); break;
          case "warning": live.append(el("div", { class: "warn" }, "⚠ " + ev.message)); break;
          case "error": errored = true; body.querySelector(".typing")?.remove(); live.append(el("div", { class: "errbox" }, el("span", {}, "✕ " + ev.message), el("button", { class: "btn sm", onclick: () => { aNode.remove(); const uid = userNode ? +userNode.dataset.id : 0; if (uid) send(text, { ...o, regenerate: true, parent_id: uid }); else { userNode?.remove(); send(text, o); } } }, "Retry"))); break;
          case "done": final = ev; break;
        }
      }
    }
  } catch (e) { if (e.name === "AbortError") { live.append(el("div", { class: "warn" }, "Stopped. Partial output is shown but not saved.")); } else { errored = true; live.append(el("div", { class: "errbox" }, "✕ " + e.message)); } }
  body.querySelector(".typing")?.remove(); setBusy(false);
  if (final) { await openConv(S.conv.id); if (S.voice) speak(final.content || acc, true); }
  else { loadConvs(); }
}
function approvalEl(ev) {
  const box = el("div", { class: "approve" }, el("b", {}, "Permission needed: " + ev.tool), el("div", { class: "tcall" }, JSON.stringify(ev.args, null, 1).slice(0, 1500)));
  const done = ok => { box.replaceChildren(el("div", { class: "tiny" }, (ok ? "✓ Approved: " : "✕ Denied: ") + ev.tool)); api("/approvals/" + ev.id, { method: "POST", body: { approve: ok } }).catch(e => toast(e.message, true)); };
  box.append(el("div", { class: "row" }, el("button", { class: "btn primary sm", onclick: () => done(true) }, "Approve once"), el("button", { class: "btn sm", onclick: () => done(false) }, "Deny"))); return box;
}

// ---------- modes
function setMode(m, silent) { S.mode = m; $$("#modes button").forEach(b => b.classList.toggle("on", b.dataset.mode === m)); $("#deepWrap").classList.toggle("hidden", m !== "research"); if (!S.conv || !S.conv.messages?.length) { const e = $("#emptyState"); if (e) e.replaceWith(emptyState()), renderEmptyNotice(); } if (S.conv && !silent) api("/conversations/" + S.conv.id, { method: "PATCH", body: { mode: m } }).catch(() => { }); }
$$("#modes button").forEach(b => b.onclick = () => { setMode(b.dataset.mode); if (b.dataset.mode === "code") toast("Coding mode: use ⌨ Code editor in the sidebar to edit and run files in the sandbox."); });
$("#exportBtn").onclick = async () => { if (!S.conv) return toast("Nothing to export yet", true); const fmt = await promptBox("Export", "Format: md or json", "md"); if (fmt) { const r = await api(`/conversations/${S.conv.id}/export?fmt=${fmt === "json" ? "json" : "md"}`, { raw: true }); const b = await r.blob(); const a = el("a", { href: URL.createObjectURL(b), download: `sage-chat-${S.conv.id}.${fmt === "json" ? "json" : "md"}` }); a.click(); } };

// ---------- attachments
$("#file").onchange = async e => { for (const f of e.target.files) await upload(f); e.target.value = ""; };
async function upload(f, extra = {}) {
  const fd = new FormData(); fd.append("file", f); for (const [k, v] of Object.entries(extra)) fd.append(k, v);
  try { toast("Processing " + f.name + "…"); const r = await api("/documents", { method: "POST", body: fd }); S.docs.push({ id: r.id, name: r.name }); renderAttach(); toast(`${r.name}: ${r.chars} chars extracted, ${r.chunks} chunks indexed` + (r.meta.warning ? " — " + r.meta.warning : "")); return r; }
  catch (e) { toast(f.name + ": " + e.message, true); }
}
function renderAttach() { const a = $("#attach"); a.innerHTML = ""; S.docs.forEach(d => a.append(el("span", { class: "chip" }, "📄 " + d.name, el("button", { "aria-label": "Remove", onclick: () => { S.docs = S.docs.filter(x => x !== d); renderAttach(); } }, "✕")))); }
document.addEventListener("dragover", e => e.preventDefault()); document.addEventListener("drop", async e => { e.preventDefault(); if (e.dataTransfer?.files?.length && !$("#app").classList.contains("hidden")) for (const f of e.dataTransfer.files) await upload(f); });
document.addEventListener("paste", async e => { for (const it of e.clipboardData?.files || []) if (it.type.startsWith("image/")) await upload(it); });

// ---------- voice (browser APIs; honest labelling)
const SR = window.SpeechRecognition || window.webkitSpeechRecognition; let rec = null;
$("#mic").onclick = () => {
  if (!SR) return toast("Speech recognition is not supported in this browser (use Chrome).", true);
  if (rec) { rec.stop(); return; }
  rec = new SR(); rec.interimResults = true; rec.lang = navigator.language || "en-US"; const base = $("#input").value;
  rec.onresult = e => { $("#input").value = (base + " " + [...e.results].map(r => r[0].transcript).join("")).trim(); autosize(); };
  rec.onerror = e => toast("Mic: " + e.error, true);
  rec.onend = () => { $("#mic").classList.remove("on"); rec = null; if (S.voice && $("#input").value.trim()) $("#send").click(); };
  rec.start(); $("#mic").classList.add("on");
};
$("#voiceMode").onclick = () => { S.voice = !S.voice; $("#voiceMode").classList.toggle("on", S.voice); toast(S.voice ? "Voice conversation on: dictate with 🎙, replies are read aloud (Chrome's speech services may process audio in the cloud)." : "Voice conversation off"); if (!S.voice) speechSynthesis.cancel(); };
function speak(text, auto) {
  if (!("speechSynthesis" in window)) return toast("Text-to-speech not supported here", true);
  speechSynthesis.cancel(); const clean = text.replace(/```[\s\S]*?```/g, " code block. ").replace(/[*_#`>|]/g, "").replace(/\[\d+\]/g, "").slice(0, 4000);
  const u = new SpeechSynthesisUtterance(clean), v = S.settings.voice || {}; u.rate = v.rate || 1; u.pitch = v.pitch || 1; const vo = speechSynthesis.getVoices().find(x => x.name === v.voice); if (vo) u.voice = vo; speechSynthesis.speak(u);
}

// ---------- memory suggestions
async function suggestMemory() {
  if (!S.conv) return; toast("Asking the model for memory proposals…");
  try {
    const r = await api("/memories/suggest", { method: "POST", body: { conversation_id: S.conv.id, model: S.model } });
    if (!r.proposals.length) return toast("Nothing worth remembering was found.");
    const m = $("#modal"), c = $("#modalCard"); c.innerHTML = ""; c.append(el("h3", {}, "Save to long-term memory?"), el("p", { class: "muted tiny" }, "Proposed by " + r.model + ". Nothing is saved unless you tick it."));
    const boxes = r.proposals.map(p => { const cb = el("input", { type: "checkbox", checked: "checked" }); c.append(el("label", { class: "item", style: "display:flex;gap:8px" }, cb, el("span", {}, el("span", { class: "tag " + (p.confidence === "assumption" ? "assumption" : "") }, p.kind + " · " + p.confidence), p.content, p.supersedes ? el("div", { class: "tiny muted" }, "Replaces an older memory") : ""))); return [cb, p]; });
    c.append(el("div", { class: "row" }, el("button", { class: "btn primary", onclick: async () => { for (const [cb, p] of boxes) if (cb.checked) await api("/memories", { method: "POST", body: p }); m.classList.add("hidden"); toast("Saved"); } }, "Save selected"), el("button", { class: "btn", onclick: () => m.classList.add("hidden") }, "Cancel"))); m.classList.remove("hidden");
  } catch (e) { toast(e.message, true); }
}

// ---------- panels
function openPanel(name) { const p = $("#panel"), b = $("#panelBody"); b.innerHTML = ""; p.classList.remove("hidden"); closeSide(); ({ settings: pSettings, memory: pMemory, knowledge: pKnowledge, code: pCode, tools: pTools, advanced: pAdvanced })[name](b, $("#panelTitle")); }
function closePanel() { $("#panel").classList.add("hidden"); loadProviders(); }
$("#panelClose").onclick = closePanel; $$(".nav button").forEach(b => b.onclick = () => openPanel(b.dataset.panel));
const field = (label, input) => el("label", { class: "field" }, label, input);
const kv = (a, b) => el("span", { class: "tag" }, a + (b !== undefined ? ": " + b : ""));

async function pSettings(b, title) {
  title.textContent = "Settings"; const s = await api("/settings"); S.settings = s; await loadProviders();
  b.append(el("h3", {}, "Model providers"), el("p", { class: "muted tiny" }, "Keys are encrypted on the server and never sent back to the browser. A provider only shows models it actually reports."));
  S.providers.forEach(p => b.append(el("div", { class: "item" }, el("b", {}, p.name), " ", kv(p.kind), p.available ? el("span", { class: "tag ok" }, p.models.length + " models") : el("span", { class: "tag bad" }, p.error || "unavailable"), p.has_key ? kv("key set") : "", p.from_env ? kv("server env key") : "", el("div", { class: "meta" }, p.base_url), !p.from_env && p.name !== "ollama" ? el("button", { class: "btn sm", onclick: async () => { await api("/providers/" + p.name, { method: "DELETE" }); openPanel("settings"); } }, "Remove") : "")));
  if (S.public) { b.append(el("p", { class: "muted tiny" }, "This site runs on a free hosted model. To use your own providers (Ollama, OpenAI, Anthropic and others), self-host Sage from GitHub.")); } else {
  const pre = el("select", {}, ...Object.entries(S.presets).map(([k, v]) => el("option", { value: k }, v.label))), url = el("input", { placeholder: "Base URL" }), key = el("input", { type: "password", placeholder: "API key (stored encrypted)", autocomplete: "off" }), nm = el("input", { placeholder: "name" });
  const fill = () => { const p = S.presets[pre.value]; url.value = p.base_url; nm.value = pre.value; key.placeholder = p.needs_key ? "API key (required)" : "API key (optional)"; }; pre.onchange = fill; fill();
  b.append(el("div", { class: "row" }, pre, nm), el("div", { class: "row" }, url, key), el("button", { class: "btn primary", onclick: async () => { try { await api("/providers", { method: "POST", body: { name: nm.value, kind: S.presets[pre.value].kind, base_url: url.value, api_key: key.value || null } }); toast("Saved"); openPanel("settings"); } catch (e) { toast(e.message, true); } } }, "Add / update provider"));
  }
  b.append(el("h3", {}, "Personality"));
  const per = el("select", {}, ...s.personas.map(p => el("option", { value: p }, p[0].toUpperCase() + p.slice(1))), el("option", { value: "custom" }, "Custom (instructions only)")); per.value = s.persona;
  const ci = el("textarea", { maxlength: 4000, placeholder: "e.g. Always answer in Portuguese. I work with Kotlin and Spring." }); ci.value = s.custom_instructions;
  const temp = el("input", { type: "range", min: 0, max: 1.5, step: 0.05, value: s.temperature }), ctx = el("input", { type: "number", min: 2000, max: 400000, value: s.context_chars });
  const um = el("input", { type: "checkbox" }), uk = el("input", { type: "checkbox" }); um.checked = s.use_memory; uk.checked = s.use_knowledge;
  const vr = el("input", { type: "range", min: .5, max: 2, step: .1, value: s.voice?.rate || 1 }), vp = el("input", { type: "range", min: .5, max: 2, step: .1, value: s.voice?.pitch || 1 }), vs = el("select", {}, el("option", { value: "" }, "Default voice"));
  const loadV = () => speechSynthesis.getVoices().forEach(v => vs.append(el("option", { value: v.name }, v.name))); loadV(); vs.value = s.voice?.voice || "";
  b.append(field("Preset (changes style only, not factual standards)", per), field("Custom instructions", ci), field("Temperature " + s.temperature, temp), field("Context budget (characters sent per request)", ctx),
    el("label", { class: "row" }, um, "Use approved memories in answers"), el("label", { class: "row" }, uk, "Retrieve from my knowledge base automatically"),
    el("h3", {}, "Voice (browser speech synthesis)"), field("Voice", vs), field("Speed", vr), field("Pitch", vp),
    el("button", { class: "btn primary", onclick: async () => { await api("/settings", { method: "PUT", body: { persona: per.value, custom_instructions: ci.value, temperature: +temp.value, context_chars: +ctx.value, use_memory: um.checked, use_knowledge: uk.checked, voice: { voice: vs.value, rate: +vr.value, pitch: +vp.value }, default_model: S.model || "" } }); S.settings = await api("/settings"); toast("Settings saved"); } }, "Save settings"));
  b.append(el("h3", {}, "Account & privacy"),
    el("div", { class: "row" }, el("button", { class: "btn", onclick: async () => { const r = await api("/data/export", { raw: true }); const bl = await r.blob(); el("a", { href: URL.createObjectURL(bl), download: "sage-export.json" }).click(); } }, "Export all my data"),
      ...["conversations", "memories", "documents", "logs", "workspace"].map(w => el("button", { class: "btn danger sm", onclick: async () => { if (await confirmBox("Delete " + w + "?", "This permanently deletes all your " + w + ". It cannot be undone.", "Delete", true)) { await api("/data/wipe", { method: "POST", body: { what: w } }); toast(w + " deleted"); if (w === "conversations") newChatView(); } } }, "Delete " + w))),
    el("div", { class: "row" }, el("button", { class: "btn", onclick: async () => { const o = await promptBox("Change password", "Current password"); if (!o) return; const n = await promptBox("Change password", "New password (min 10 chars)"); if (!n) return; try { await api("/auth/password", { method: "POST", body: { old: o, new: n } }); toast("Password changed; other sessions signed out"); } catch (e) { toast(e.message, true); } } }, "Change password"),
      el("button", { class: "btn danger", onclick: async () => { const p = await promptBox("Delete account", "Type your password to delete your account and ALL data"); if (!p) return; try { await api("/account/delete", { method: "POST", body: { password: p } }); location.reload(); } catch (e) { toast(e.message, true); } } }, "Delete my account")),
    el("h3", {}, "Keyboard shortcuts"), el("div", { class: "muted tiny" }, "Alt+N new chat · / focus search · Ctrl/Cmd+K model picker · Alt+1..4 modes · Esc close panels · Enter send · Shift+Enter newline"));
}

async function pMemory(b, title) {
  title.textContent = "Long-term memory";
  b.append(el("p", { class: "muted tiny" }, "Only memories you approve are stored. Facts you stated, inferences and assumptions are labelled differently; assumptions are shown to the model as unverified. Retrieval uses local lexical-semantic vectors (not a neural embedding model)."));
  const q = el("input", { placeholder: "Search memories…" }), list = el("div"), arch = el("input", { type: "checkbox" });
  const draw = async () => { const r = await api("/memories?include_archived=" + arch.checked + (q.value ? "&q=" + encodeURIComponent(q.value) : "")); list.innerHTML = ""; if (!r.length) list.append(el("div", { class: "muted" }, "No memories yet. Use “Remember…” under an answer, or add one here."));
    r.forEach(m => list.append(el("div", { class: "item", style: m.status !== "active" ? "opacity:.55" : "" }, el("span", { class: "tag " + (m.confidence === "assumption" ? "assumption" : "") }, m.kind + " · " + m.confidence), m.status !== "active" ? kv(m.status) : "", " " + m.content, el("div", { class: "meta" }, new Date(m.updated * 1000).toLocaleString()), el("div", { class: "row" },
      el("button", { class: "btn sm", onclick: async () => { const t = await promptBox("Update memory", "New text", m.content); if (t) { await api("/memories", { method: "POST", body: { content: t, kind: m.kind, confidence: "stated", supersedes: m.id } }); draw(); } } }, "Update (keeps history)"), el("button", { class: "btn sm danger", onclick: async () => { await api("/memories/" + m.id, { method: "DELETE" }); draw(); } }, "Delete"))))); };
  q.oninput = () => { clearTimeout(q.t); q.t = setTimeout(draw, 250); }; arch.onchange = draw;
  const nt = el("input", { placeholder: "Add a memory…" }), nk = el("select", {}, ...["fact", "preference", "decision", "project", "assumption"].map(k => el("option", {}, k)));
  b.append(el("div", { class: "row" }, nt, nk, el("button", { class: "btn primary", onclick: async () => { if (!nt.value) return; await api("/memories", { method: "POST", body: { content: nt.value, kind: nk.value, confidence: nk.value === "assumption" ? "assumption" : "stated" } }); nt.value = ""; draw(); } }, "Add")), el("div", { class: "row" }, q, el("label", { class: "tiny" }, arch, " show superseded")), list,
    el("button", { class: "btn danger", onclick: async () => { if (await confirmBox("Delete ALL memories?", "This cannot be undone.", "Delete all", true)) { await api("/memories", { method: "DELETE" }); draw(); } } }, "Delete all memories")); draw();
}

async function pKnowledge(b, title) {
  title.textContent = "Knowledge base"; const cols = await api("/collections");
  const colSel = el("select", {}, el("option", { value: "" }, "No collection"), ...cols.map(c => el("option", { value: c.id }, c.name + " (" + c.docs + ")")));
  const list = el("div"), res = el("div");
  const draw = async () => { const d = await api("/documents"); list.innerHTML = ""; if (!d.length) list.append(el("div", { class: "muted" }, "Nothing here yet. Upload files or add notes. Files are parsed and indexed (keyword + local vector search)."));
    d.forEach(x => list.append(el("div", { class: "item" }, el("b", {}, x.name), " ", kv(x.kind), kv(Math.round(x.size / 1024) + " KB"), x.meta?.warning ? el("span", { class: "tag assumption" }, x.meta.warning) : "", el("div", { class: "row" },
      el("button", { class: "btn sm", onclick: () => { S.docs.push({ id: x.id, name: x.name }); renderAttach(); toast("Attached to next message"); } }, "Attach to chat"),
      el("button", { class: "btn sm", onclick: async () => { const r = await api("/documents/" + x.id); const m = $("#modal"), c = $("#modalCard"); c.innerHTML = ""; c.append(el("h3", {}, x.name), el("div", { class: "out" }, r.text.slice(0, 20000)), el("button", { class: "btn", onclick: () => m.classList.add("hidden") }, "Close")); m.classList.remove("hidden"); } }, "View extracted text"),
      el("button", { class: "btn sm danger", onclick: async () => { await api("/documents/" + x.id, { method: "DELETE" }); draw(); } }, "Delete"))))); };
  const fi = el("input", { type: "file", multiple: "multiple" }); fi.onchange = async () => { for (const f of fi.files) { const r = await upload(f, colSel.value ? { collection_id: colSel.value } : {}); } draw(); };
  const nt = el("input", { placeholder: "Note title" }), nb = el("textarea", { placeholder: "Write a note…" });
  const q = el("input", { placeholder: "Search your knowledge…" });
  q.onkeydown = async e => { if (e.key === "Enter") { const r = await api("/knowledge/search?q=" + encodeURIComponent(q.value)); res.innerHTML = ""; if (!r.length) res.append(el("div", { class: "muted" }, "No relevant passages found.")); r.forEach(h => res.append(el("div", { class: "item" }, el("b", {}, h.doc), " ", kv("score", h.score), el("div", { class: "meta" }, h.text.slice(0, 400))))); } };
  b.append(el("h3", {}, "Search"), q, res, el("h3", {}, "Collections"), el("div", { class: "row" }, colSel, el("button", { class: "btn", onclick: async () => { const n = await promptBox("New collection", "Name"); if (n) { await api("/collections", { method: "POST", body: { name: n } }); openPanel("knowledge"); } } }, "＋ Collection")),
    el("h3", {}, "Upload"), fi, el("p", { class: "tiny muted" }, "PDF, DOCX, TXT, CSV, XLSX, images (OCR), Markdown and source code. Scanned PDFs are not OCR'd."), el("h3", {}, "Add note"), nt, nb,
    el("button", { class: "btn primary", onclick: async () => { if (!nt.value || !nb.value) return; await api("/notes", { method: "POST", body: { title: nt.value, text: nb.value, collection_id: colSel.value ? +colSel.value : null } }); nt.value = nb.value = ""; draw(); } }, "Save note"), el("h3", {}, "Documents"), list); draw();
}

// ---------- code editor
const LANGS = { python: "py", javascript: "js", typescript: "ts", cpp: "cpp", java: "java", kotlin: "kt", sql: "sql", bash: "sh", html: "html", css: "css" };
let codeState = { lang: "python", code: "print('Hello from the Sage sandbox')\n", path: "" };
function openCode(code, lang) { if (lang) { lang = { py: "python", js: "javascript", ts: "typescript", "c++": "cpp", sh: "bash", shell: "bash" }[lang] || lang; if (LANGS[lang]) codeState.lang = lang; } codeState.code = code; openPanel("code"); }
async function pCode(b, title) {
  title.textContent = "Code editor & sandbox"; const info = await api("/tools"); const av = info.sandbox;
  const ls = el("select", {}, ...Object.keys(LANGS).map(l => el("option", { value: l }, l + (av.languages[l] === false ? " (runtime not installed)" : "")))); ls.value = codeState.lang;
  const pre = el("pre", { "aria-hidden": "true" }, el("code")), ta = el("textarea", { spellcheck: "false", "aria-label": "Code editor" }); ta.value = codeState.code;
  const paint = () => { codeState.code = ta.value; const c = pre.firstChild; try { const l = ls.value === "cpp" ? "cpp" : ls.value === "html" ? "xml" : ls.value; c.innerHTML = hljs.highlight(ta.value + "\n", { language: hljs.getLanguage(l) ? l : "plaintext" }).value; } catch { c.textContent = ta.value; } pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; };
  ta.oninput = paint; ta.onscroll = () => { pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; }; ls.onchange = () => { codeState.lang = ls.value; paint(); };
  ta.onkeydown = e => { if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.value = ta.value.slice(0, s) + "  " + ta.value.slice(ta.selectionEnd); ta.selectionStart = ta.selectionEnd = s + 2; paint(); } };
  const stdin = el("input", { placeholder: "stdin (optional)" }), out = el("div", { class: "out", style: "display:none" }), prev = el("div"), path = el("input", { placeholder: "workspace path e.g. site/index.html", value: codeState.path });
  const run = async () => {
    if (ls.value === "html" || ls.value === "css") { prev.innerHTML = ""; const html = ls.value === "css" ? `<style>${ta.value}</style><h1>Heading</h1><p>Paragraph <a href="#">link</a></p><button>Button</button>` : ta.value; prev.append(el("iframe", { class: "prev", sandbox: "", srcdoc: html, title: "Isolated preview" }), el("div", { class: "tiny muted" }, "Rendered in a sandboxed iframe (scripts disabled).")); return; }
    if (!await confirmBox("Run code in sandbox?", `Language: ${ls.value}\n\nThe code runs in an isolated container (no network, read-only system, 10 s CPU, 1 GB RAM). Review it first:\n\n` + ta.value.slice(0, 1500), "Run")) return;
    out.style.display = "block"; out.textContent = "Running…";
    try { const r = await api("/code/run", { method: "POST", body: { language: ls.value, code: ta.value, stdin: stdin.value, approved: true } }); const o = r.output || r; out.innerHTML = ""; if (r.ok === false && !o.stdout && !o.stderr) out.append(el("span", { class: "e" }, r.error || o.error)); else { out.append(document.createTextNode(o.stdout || "")); if (o.stderr) out.append(el("span", { class: "e" }, o.stderr)); out.append(el("div", { class: "tiny muted" }, `exit ${o.code} · ${o.sandbox || ""}`)); if (o.error && !o.stderr && o.code !== 0) out.append(el("span", { class: "e" }, o.error)); } } catch (e) { out.textContent = e.message; }
  };
  const wl = el("div"); const loadWs = async () => { const f = await api("/workspace"); wl.innerHTML = ""; if (!f.length) wl.append(el("div", { class: "muted tiny" }, "Workspace is empty. Agent-created and saved files appear here.")); f.forEach(x => wl.append(el("div", { class: "row" }, el("button", { class: "btn sm", onclick: async () => { const r = await api("/workspace/file?path=" + encodeURIComponent(x.path)); ta.value = r.content; path.value = x.path; codeState.path = x.path; const ext = x.path.split(".").pop(); const l = Object.entries(LANGS).find(([, e]) => e === ext); if (l) ls.value = l[0]; paint(); } }, x.path), kv(x.size + " B"), el("a", { class: "link tiny", href: "/api/workspace/download?path=" + encodeURIComponent(x.path) }, "download"), el("button", { class: "btn sm danger", onclick: async () => { await api("/workspace/file?path=" + encodeURIComponent(x.path), { method: "DELETE" }); loadWs(); } }, "✕")))); };
  b.append(el("div", { class: "row" }, ls, el("button", { class: "btn primary", onclick: run }, "▶ Run"), el("button", { class: "btn", onclick: async () => { if (!path.value) return toast("Enter a path", true); await api("/workspace/file", { method: "PUT", body: { path: path.value, content: ta.value } }); codeState.path = path.value; toast("Saved to workspace"); loadWs(); } }, "Save to workspace")), path,
    el("div", { class: "editor" }, pre, ta), stdin, out, prev,
    el("div", { class: "row" }, el("button", { class: "btn sm", onclick: () => { closePanel(); setMode("code"); $("#input").value = `Explain and review this ${ls.value} code:\n\n\`\`\`${ls.value}\n${ta.value}\n\`\`\``; autosize(); $("#input").focus(); } }, "Ask Sage about this code"), el("button", { class: "btn sm", onclick: async () => { const r = await api("/workspace/analyze", { method: "POST" }); const m = $("#modal"), c = $("#modalCard"); c.innerHTML = ""; c.append(el("h3", {}, "Workspace analysis"), el("div", { class: "out" }, JSON.stringify(r.output ?? r, null, 1)), el("button", { class: "btn", onclick: () => m.classList.add("hidden") }, "Close")); m.classList.remove("hidden"); } }, "Analyze workspace")),
    el("p", { class: "tiny muted" }, av.sandbox ? "Sandbox: " + av.sandbox + ". Not installed on this server: " + Object.entries(av.languages).filter(([, v]) => !v).map(([k]) => k).join(", ") : "No sandbox available: execution is disabled."), el("h3", {}, "Workspace files"), wl); paint(); loadWs();
}

async function pTools(b, title) {
  title.textContent = "Tools & execution logs"; const t = await api("/tools"), logs = await api("/tools/logs");
  b.append(el("h3", {}, "Registered tools"), ...t.tools.map(x => el("div", { class: "item" }, el("b", {}, x.name), " ", kv(x.permission === "ask" ? "asks permission" : "auto"), el("div", { class: "meta" }, x.description), el("div", { class: "tcall" }, "input: " + JSON.stringify(x.input)))),
    el("h3", {}, "Execution log"), ...(logs.length ? logs.map(l => el("div", { class: "item" }, el("span", { class: "tag " + (l.ok ? "ok" : "bad") }, l.ok ? "ok" : "error"), el("b", {}, l.tool), " " + l.ms + " ms", el("div", { class: "tcall" }, l.args.slice(0, 300) + "\n→ " + l.output.slice(0, 300)))) : [el("div", { class: "muted" }, "No tool calls yet.")]));
}

async function pAdvanced(b, title) {
  title.textContent = "Advanced"; const tabs = ["Usage", "Knowledge graph", "Schedules", "Workflows", "Custom tools", "Projects"], area = el("div");
  const bar = el("div", { class: "tabs" }); b.append(bar, area);
  const views = {
    async Usage() { const u = await api("/usage"); area.append(el("div", { class: "row" }, ...Object.entries(u.counts).map(([k, v]) => kv(k, v))), el("h3", {}, "By model"), ...(u.by_model.length ? u.by_model.map(m => el("div", { class: "item" }, el("b", {}, m.model), el("div", { class: "meta" }, `${m.requests} requests (${m.ok} ok) · ${m.prompt_chars} chars in · ${m.completion_chars} chars out · avg ${m.avg_ms} ms`))) : [el("div", { class: "muted" }, "No usage yet.")]), el("h3", {}, "Tool calls"), ...u.tool_calls.map(t => el("div", { class: "item" }, t.tool + ": " + t.calls + " (" + t.ok + " ok)")), el("p", { class: "tiny muted" }, u.note)); },
    async "Knowledge graph"() { const g = await api("/graph"); const W = 700, H = 380, col = { project: "#c4a6ff", conversation: "#7c3aed", document: "#5de0a5", collection: "#ffc65c" }; const pos = {}; g.nodes.forEach((n, i) => { const a = i / g.nodes.length * 6.283, r = 120 + (i % 3) * 40; pos[n.id] = [W / 2 + Math.cos(a) * r * 1.5, H / 2 + Math.sin(a) * r]; });
      const ns = "http://www.w3.org/2000/svg"; const svg = document.createElementNS(ns, "svg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "graph");
      g.edges.forEach(e => { if (pos[e.from] && pos[e.to]) { const l = document.createElementNS(ns, "line"); l.setAttribute("x1", pos[e.from][0]); l.setAttribute("y1", pos[e.from][1]); l.setAttribute("x2", pos[e.to][0]); l.setAttribute("y2", pos[e.to][1]); l.setAttribute("stroke", e.rel === "similar" ? "#9d6bff55" : "#ffffff30"); svg.append(l); } });
      g.nodes.forEach(n => { const [x, y] = pos[n.id]; const c = document.createElementNS(ns, "circle"); c.setAttribute("cx", x); c.setAttribute("cy", y); c.setAttribute("r", n.type === "project" ? 9 : 6); c.setAttribute("fill", col[n.type] || "#e879f9"); const t = document.createElementNS(ns, "text"); t.setAttribute("x", x + 9); t.setAttribute("y", y + 4); t.setAttribute("fill", "#cfc7e6"); t.setAttribute("font-size", "9"); t.textContent = n.label.slice(0, 26); svg.append(c, t); });
      area.append(el("p", { class: "tiny muted" }, `${g.nodes.length} nodes, ${g.edges.length} edges derived from your projects, chats, documents and memories (memories link when textually similar).`), svg); },
    async Schedules() { const r = await api("/schedules"); const n = el("input", { placeholder: "Name" }), p = el("textarea", { placeholder: "Prompt to run on a schedule (no tools; plain model call, result stored below)" }), iv = el("input", { type: "number", value: 60, min: 5 });
      area.append(el("p", { class: "tiny muted" }, "Runs only while this server is running, using the selected model. Each schedule requires your explicit approval."), ...r.map(s => el("div", { class: "item" }, el("b", {}, s.name), " " + s.model + " · every " + s.interval_min + " min", el("div", { class: "tcall" }, (s.last_result || "(not run yet)").slice(0, 600)), el("button", { class: "btn sm danger", onclick: async () => { await api("/schedules/" + s.id, { method: "DELETE" }); openPanel("advanced"); } }, "Delete"))), n, p, el("label", { class: "field" }, "Interval (minutes)", iv),
        el("button", { class: "btn primary", onclick: async () => { if (!S.model) return toast("No model", true); if (await confirmBox("Approve recurring task?", `Sage will call ${S.model} every ${iv.value} minutes with your prompt until you delete it.`, "Approve")) { try { await api("/schedules", { method: "POST", body: { name: n.value, prompt: p.value, model: S.model, interval_min: +iv.value, approved: true } }); openPanel("advanced"); } catch (e) { toast(e.message, true); } } } }, "Create (asks approval)")); },
    async Workflows() { const r = await api("/workflows"); const n = el("input", { placeholder: "Workflow name" }), st = el("textarea", { placeholder: "One step per line. Use {{input}} for the previous step's output.\nSummarize this text in 5 bullets:\n{{input}}" });
      area.append(el("p", { class: "tiny muted" }, "Chains prompts: each step receives the previous step's output."), ...r.map(w => el("div", { class: "item" }, el("b", {}, w.name), el("div", { class: "meta" }, w.steps.length + " steps"), el("div", { class: "row" }, el("button", { class: "btn sm primary", onclick: async () => { const inp = await promptBox("Run workflow", "Input text"); if (inp === null) return; const o = el("div", { class: "out" }, "Running…"); area.append(o); const rr = await fetch(API + "/api/workflows/" + w.id + "/run", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRF-Token": S.csrf }, body: JSON.stringify({ model: S.model, input: inp }) }); const rd = rr.body.getReader(), dc = new TextDecoder(); o.textContent = ""; let bf = ""; while (true) { const { value, done } = await rd.read(); if (done) break; bf += dc.decode(value, { stream: true }); let i; while ((i = bf.indexOf("\n\n")) >= 0) { const l = bf.slice(0, i); bf = bf.slice(i + 2); if (l.startsWith("data:")) { const ev = JSON.parse(l.slice(5)); if (ev.type === "token") o.textContent += ev.text; if (ev.type === "error") o.textContent += "\n✕ " + ev.message; } } } } }, "Run"), el("button", { class: "btn sm danger", onclick: async () => { await api("/workflows/" + w.id, { method: "DELETE" }); openPanel("advanced"); } }, "Delete")))), n, st, el("button", { class: "btn primary", onclick: async () => { const steps = st.value.split(/\n(?=\S)/).map(s => s.trim()).filter(Boolean); if (!n.value || !steps.length) return; await api("/workflows", { method: "POST", body: { name: n.value, steps } }); openPanel("advanced"); } }, "Save workflow")); },
    async "Custom tools"() { const r = await api("/custom_tools"); const n = el("input", { placeholder: "tool_name (lowercase)" }), d = el("input", { placeholder: "Description the agent sees" }), c = el("textarea", { placeholder: "Python. `args` is a dict from the agent. print() the result.\nprint(args['a'] + args['b'])", style: "min-height:130px;font-family:monospace" });
      area.append(el("p", { class: "tiny muted" }, "Custom tools run in the same network-less sandbox and always ask permission before each use. The agent can call them as custom:<name>."), ...r.map(t => el("div", { class: "item" }, el("b", {}, t.name), el("div", { class: "meta" }, t.description), el("button", { class: "btn sm danger", onclick: async () => { await api("/custom_tools/" + t.name, { method: "DELETE" }); openPanel("advanced"); } }, "Delete"))), n, d, c, el("button", { class: "btn primary", onclick: async () => { try { await api("/custom_tools", { method: "POST", body: { name: n.value, description: d.value, code: c.value } }); openPanel("advanced"); } catch (e) { toast(e.message, true); } } }, "Save tool")); },
    async Projects() { await loadProjects(); area.append(...S.projects.map(p => { const i = el("textarea", { placeholder: "Project instructions (applied to every chat in this project)" }); i.value = p.instructions; return el("div", { class: "item" }, el("b", {}, "📁 " + p.name), i, el("div", { class: "row" }, el("button", { class: "btn sm primary", onclick: async () => { await api("/projects/" + p.id, { method: "PUT", body: { name: p.name, description: p.description, instructions: i.value } }); toast("Saved"); } }, "Save"), el("button", { class: "btn sm", onclick: () => { S.projFilter = String(p.id); $("#projFilter").value = p.id; closePanel(); loadConvs(); } }, "Open"), el("button", { class: "btn sm danger", onclick: async () => { if (await confirmBox("Delete project?", "Chats stay but lose the project link; project memories are deleted.", "Delete", true)) { await api("/projects/" + p.id, { method: "DELETE" }); openPanel("advanced"); loadProjects(); } } }, "Delete"))); }), S.projects.length ? "" : el("div", { class: "muted" }, "No projects. Use the project dropdown in the sidebar to create one. Project instructions, memories and knowledge stay scoped to it.")); }
  };
  tabs.forEach(t => bar.append(el("button", { onclick: async () => { $$("button", bar).forEach(x => x.classList.remove("on")); event.currentTarget.classList.add("on"); area.innerHTML = ""; try { await views[t](); } catch (e) { area.append(el("div", { class: "errbox" }, e.message)); } } }, t)));
  bar.firstChild.click();
}

// ---------- shortcuts
document.addEventListener("keydown", e => {
  if ($("#app").classList.contains("hidden")) return;
  if (e.altKey && e.key.toLowerCase() === "n") { e.preventDefault(); newChatView(); }
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#modelSel").focus(); }
  else if (e.altKey && /^[1-4]$/.test(e.key)) { e.preventDefault(); setMode(["chat", "research", "code", "agent"][+e.key - 1]); }
  else if (e.key === "Escape") { if (!$("#modal").classList.contains("hidden")) $("#modal").classList.add("hidden"); else closePanel(); closeSide(); }
  else if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) { e.preventDefault(); $("#side").classList.add("open"); $("#searchBox").focus(); }
});
init();
