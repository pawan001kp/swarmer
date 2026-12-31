"use strict";
const $app = document.getElementById("app"), $toast = document.getElementById("toast");
const ICONS = {
  menu: "M4 7h16M4 12h16M4 17h16", plus: "M12 5v14M5 12h14", gear: "M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4ZM19 12l2-1.6-2-3.5-2.4 1a7 7 0 0 0-1.8-1L14.4 4h-4l-.4 2.900a7 7 0 0 0-1.800 1l-2.400-1-2 3.500L5.800 12l-2 1.600 2 3.500 2.400-1a7 7 0 0 0 1.800 1l.4 2.900h4l.4-2.900a7 7 0 0 0 1.800-1l2.400 1 2-3.500Z",
  up: "M12 19V5M6 11l6-6 6 6", stop: "M7 7h10v10H7z", lock: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v9H5z", clip: "M20 11l-8.500 8.500a5 5 0 0 1-7-7L13 4a3.300 3.300 0 0 1 4.700 4.700L9.300 17a1.700 1.700 0 0 1-2.400-2.400L14.500 7",
  dots: "M5 12h.01M12 12h.01M19 12h.01", down: "M6 9l6 6 6-6", people: "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7ZM2.500 20a6.500 6.500 0 0 1 13 0M16 4.300a3.500 3.500 0 0 1 0 6.400M18.500 14a6.500 6.500 0 0 1 3 6",
};
const add = (el, ...kids) => el.append(...kids.flat(9).filter(k => k != null && k !== false));
const icon = n => glyph(ICONS[n]);
const touch = matchMedia("(pointer: coarse)").matches;
const saved = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch {} } };
let me = null, chats = [], view = 0, draft = "", mode = ["auto", "quick", "swarm"].includes(saved.get("mode")) ? saved.get("mode") : "auto", priv = false, challenge = false;

function toast(text) { $toast.textContent = text; clearTimeout(toast.t); toast.t = setTimeout(() => $toast.textContent = "", 4000); }

async function api(path, { method = "GET", body, form } = {}) {
  let r;
  try {
    r = await fetch("/api" + path, { method, headers: { "x-swarm": "1", ...(body ? { "content-type": "application/json" } : {}) }, body: form || (body && JSON.stringify(body)) });
  } catch { throw new Error("Can't reach the server. Check that it's on and you're connected."); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/login") { me = null; signIn(); throw new Error("Please sign in again."); }
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something in that request wasn't right.");
  return data;
}
const attempt = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };
const mark = () => h("div", { class: "wordmark" }, svg("svg", { viewBox: "0 0 64 64", "aria-hidden": "true" }, ...["M32 11c0 10-17 8-17 21s17 11 17 21|coder", "M32 11v42|thinker", "M32 11c0 10 17 8 17 21s-17 11-17 21|research"].map(x => { const [d, c] = x.split("|"); const p = svg("path", { d, class: c, "stroke-width": 7 }); p.style.stroke = "var(--c)"; return p; })), "Swarm");

// signing in ---------------------------------------------------------------
function signIn() {
  view++;
  const problem = h("p", { class: "bad small", role: "alert" }), go = h("button", { class: "btn" }, "Sign in");
  const name = h("input", { name: "username", autocomplete: "username", required: true, autocapitalize: "none" }), pass = h("input", { type: "password", name: "password", autocomplete: "current-password", required: true });
  $app.replaceChildren(h("main", { class: "gate" }, h("form", { onsubmit: async e => {
    e.preventDefault(); go.disabled = true; problem.textContent = "";
    try { await api("/login", { method: "POST", body: { name: name.value, password: pass.value } }); await start(); }
    catch (err) { problem.textContent = err.message; go.disabled = false; }
  } }, mark(), h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "Password", pass), problem, go)));
  document.title = "Sign in to Swarm";
}

// frame ------------------------------------------------------------------------
let $list, $main, $frame;
function frame() {
  $list = h("ul", { class: "list" });
  $main = h("main", { class: "main" });
  const close = () => $frame.classList.remove("open");
  $frame = h("div", { class: "frame" },
    h("nav", { class: "side", "aria-label": "Chats" },
      h("header", {}, mark(), h("button", { class: "icon menu", "aria-label": "Close menu", onclick: close }, glyph("M6 6l12 12M18 6L6 18"))),
      h("button", { class: "btn", onclick: () => { close(); location.hash === "" || location.hash === "#/" ? route() : location.hash = "#/"; } }, "New chat"), $list,
      h("div", { class: "foot" }, h("span", {}, me.name), h("a", { class: "icon", href: "#/settings/keys", "aria-label": "Settings", title: "Settings" }, icon("gear")))),
    h("div", { class: "shade", onclick: close }), $main);
  $frame.addEventListener("click", e => { if (e.target.closest(".side a")) close(); });
  $app.replaceChildren($frame);
}
const bar = (title, ...tools) => { document.title = title ? `${title} - Swarm` : "Swarm"; return h("div", { class: "bar" }, h("button", { class: "icon menu", "aria-label": "Open menu", onclick: () => $frame.classList.add("open") }, icon("menu")), h("h1", {}, title), tools); };

async function loadChats() {
  chats = await api("/chats");
  const now = location.hash.match(/^#\/c\/(.+)/)?.[1];
  $list.replaceChildren(...(chats.length ? chats.map(c => h("li", {}, h("a", { href: "#/c/" + c.id, "aria-current": c.id === now ? "page" : null, title: c.title },
    c.running && h("i", { class: "busy", title: "Answering" }), h("span", {}, c.title), c.private ? icon("lock") : null, c.shared || !c.mine ? icon("people") : null))) : [h("li", { class: "hush small" }, "Your chats will be listed here.")]));
}

// writing box ----------------------------------------------------------------------
function dock({ chat, onSent }) {
  const area = h("textarea", { rows: "1", "aria-label": "Your question", placeholder: "Ask anything", oninput: () => { draft = area.value; fit(); } });
  area.value = draft;
  const fit = () => { area.style.height = "auto"; area.style.height = area.scrollHeight + "px"; };
  const locked = chat?.private;
  const box = h("form", { class: "box", onsubmit: e => { e.preventDefault(); send(); } });
  const hint = h("p", { class: "hint small hush" });
  const seal = h("button", { type: "button", class: "chip seal", disabled: !!locked, title: locked ? "This chat stays private" : "Only use services that don't train on your messages", onclick: () => { priv = !priv; paint(); } }, icon("lock"), h("span", { class: "word" }, "Private"));
  const hard = h("button", { type: "button", class: "chip", title: "Be asked hard questions before you get an answer", onclick: () => { challenge = !challenge; paint(); } }, h("span", { class: "word" }, "Question me"));
  const pick = h("select", { "aria-label": "How to answer", onchange: () => { mode = pick.value; saved.set("mode", mode); } }, [["auto", "Auto"], ["quick", "Quick"], ["swarm", "Full team"]].map(([v, t]) => h("option", { value: v }, t)));
  pick.value = mode;
  const file = h("input", { type: "file", hidden: true, onchange: attempt(async () => {
    if (!file.files[0]) return;
    const form = new FormData(); form.append("file", file.files[0]); file.value = "";
    const { name } = await api("/files", { method: "POST", form });
    area.value = draft = (area.value ? area.value.trimEnd() + " " : "") + `Use my file "${name}": `; fit(); area.focus(); toast(`Uploaded ${name}`);
  }) });
  const button = h("button", { class: "send", "aria-label": "Send" }, icon("up"));
  function paint() {
    const on = !!(locked || priv);
    seal.setAttribute("aria-pressed", String(on)); hard.setAttribute("aria-pressed", String(challenge)); box.classList.toggle("sealed", on);
    hint.textContent = on ? "Private: only Groq or this computer will see this chat. Web search is off." : challenge ? "You'll get hard questions first, then an honest verdict on your reply." : "";
    hint.hidden = !hint.textContent;
  }
  let busy = false;
  async function send() {
    const text = area.value.trim();
    if (!text || busy) return;
    busy = button.disabled = true;
    try {
      const { chat_id } = await api("/ask", { method: "POST", body: { text, mode, chat_id: chat?.id ?? null, private: !!(locked || priv), challenge } });
      draft = area.value = ""; fit(); onSent(chat_id);
    } catch (e) { toast(e.message); } finally { busy = button.disabled = false; }
  }
  area.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !touch) { e.preventDefault(); send(); } });
  box.append(area, h("div", { class: "tray" }, h("button", { type: "button", class: "icon", "aria-label": "Upload a file", title: "Upload a file", onclick: () => file.click() }, icon("clip")), file,
    h("span", { class: "pick" }, pick, icon("down")), seal, hard, h("span", { class: "gap" }), button));
  paint(); requestAnimationFrame(fit);
  return { el: h("div", { class: "dock" }, box, hint), focus: () => { if (!touch) area.focus(); }, set: t => { area.value = draft = t; fit(); area.focus(); } };
}

// start screen ---------------------------------------------------------------------------
async function home(stamp) {
  priv = challenge = false;
  const d = dock({ onSent: id => location.hash = "#/c/" + id });
  const tries = [["coder", "Build a login page with FastAPI and explain how the password is stored"], ["document", "Write a two-page report on threading and multiprocessing in Python"], ["research", "Find out how UPI works and explain it to a beginner"]];
  const col = h("div", { class: "col hello" }, h("h2", {}, `What are we working on, ${me.name.split(" ")[0]}?`), h("ul", { class: "tries" }, tries.map(([r, t]) => h("li", {}, h("button", { type: "button", onclick: () => d.set(t) }, h("i", { class: "stop " + r }), t)))));
  $main.replaceChildren(bar(""), h("div", { class: "scroll" }, col), d.el);
  d.focus();
  const s = await api("/status").catch(() => null);
  if (stamp === view && s && !s.models.some(m => m.ready && m.provider !== "dell"))
    col.insertBefore(h("p", { class: "ask" }, "No AI service is connected yet. ", h("a", { href: "#/settings/keys", class: "btn" }, "Add a key")), col.lastChild);
}

// a chat ----------------------------------------------------------------------------------------
const seconds = s => s < 1.5 ? "1 second" : s < 59.5 ? `${Math.round(s)} seconds` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
function answer(m, chat, retry) {
  const d = m.detail || {}, many = d.tasks?.length > 1;
  const facts = [d.models?.length ? (d.models.length > 2 ? `${d.models.length} models` : d.models.join(" and ")) : null, d.seconds ? seconds(d.seconds) : null].filter(Boolean).join(", ");
  const copyButton = h("button", { type: "button", onclick: () => copy(m.content, copyButton) }, "Copy");
  return h("article", { class: "turn" }, many && foldedMap(d.tasks, `${d.tasks.length} parts, ${facts}`), h("div", { class: d.failed ? "hush" : "" }, markdown(m.content)),
    h("div", { class: "after" }, d.failed ? (retry && h("button", { type: "button", onclick: retry }, "Try again")) : [copyButton, h("a", { href: `/api/messages/${m.id}/download?kind=docx`, download: "" }, "Word"), h("a", { href: `/api/messages/${m.id}/download?kind=pdf`, onclick: e => pdf(e, m.id) }, "PDF")],
      !many && facts ? h("span", { class: "facts" }, facts) : null));
}
const pdf = async (e, id) => { // fetched first, so a problem shows as a message instead of a blank page
  e.preventDefault();
  try {
    const r = await fetch(`/api/messages/${id}/download?kind=pdf`);
    if (!r.ok) throw new Error((await r.json()).detail);
    const url = URL.createObjectURL(await r.blob()), name = r.headers.get("content-disposition").match(/"(.+)"/)[1];
    const a = h("a", { href: url, download: name }); a.click(); setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (err) { toast(err.message); }
};
function question(m) {
  const long = m.content.length > 900 || m.content.split("\n").length > 14, el = h("div", { class: "mine" + (long ? " long" : "") }, m.author !== me.name && h("div", { class: "who" }, m.author), h("pre", {}, m.content));
  if (long) { const b = h("button", { type: "button", class: "more", onclick: () => { b.textContent = el.classList.toggle("long") ? "Show all" : "Show less"; } }, "Show all"); el.append(b); }
  return h("article", { class: "turn" }, el);
}

async function chatPage(id, stamp) {
  const chat = await api("/chats/" + id);
  if (stamp !== view) return;
  priv = false; challenge = false;
  const col = h("div", { class: "col" }), scroll = h("div", { class: "scroll" }, col);
  const reload = () => { if (stamp === view) route(); };
  const retry = attempt(async () => { await api(`/chats/${id}/retry`, { method: "POST", body: {} }); reload(); });
  const last = chat.messages.at(-1);
  if (last?.detail?.asked) challenge = true; // the reply to the hard questions gets the verdict
  const d = dock({ chat, onSent: reload });
  const more = h("button", { class: "icon", "aria-label": "Chat options", title: "Chat options", onclick: () => options(chat, reload) }, icon("dots"));
  $main.replaceChildren(bar(chat.title, chat.mine && more), scroll, d.el);
  const seen = chat.messages;
  col.append(...seen.map((m, n) => m.role === "user" ? question(m) : answer(m, chat, n === seen.length - 1 ? retry : null)));
  if (chat.running) follow(id, stamp, col, scroll, d, reload);
  else if (last?.role === "user") col.append(h("article", { class: "turn" }, h("p", { class: "hush" }, "The server stopped before this was answered."), h("div", { class: "after" }, h("button", { type: "button", onclick: retry }, "Try again"))));
  scroll.scrollTop = scroll.scrollHeight;
  if (!chat.running) d.focus();
}

async function follow(id, stamp, col, scroll, d, reload) {
  const status = h("span", {}, "Starting"), text = h("div"), mapBox = h("div"), asks = h("div");
  const halt = h("button", { type: "button", class: "btn plain", onclick: attempt(() => { halt.disabled = true; return api(`/chats/${id}/stop`, { method: "POST", body: {} }); }) }, "Stop");
  const line = h("div", { class: "live", role: "status" }, h("i", { class: "busy" }), status, h("span", { class: "gap" }), halt);
  col.append(h("article", { class: "turn" }, mapBox, text, asks, line));
  let raw = "", at = 0, map, painting = false, stage = "";
  const near = () => scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 120;
  const keep = fn => { const stick = near(); fn(); if (stick) scroll.scrollTop = scroll.scrollHeight; };
  const paint = () => { if (painting) return; painting = true; setTimeout(() => { painting = false; keep(() => text.replaceChildren(...(raw ? [markdown(raw)] : []))); }, 90); };
  const tool = { web_search: "Searching the web", read_page: "Reading a web page", read_file: "Reading a file", calculator: "Calculating" };
  const on = {
    stage: e => { stage = status.textContent = e.text; }, model: e => { status.textContent = `${e.name} is answering`; }, note: e => { status.textContent = e.text; },
    tool: e => { status.textContent = tool[e.name] || `Using ${e.name}`; }, text: e => { raw += e.text; paint(); }, reset: () => { raw = ""; paint(); },
    plan: e => keep(() => { map = lineMap(e.tasks); mapBox.replaceChildren(map.el); }), task: ({ id: t, n, type, ...rest }) => keep(() => { map?.update(t, rest); status.textContent = stage; }),
    approve: e => keep(() => { const say = yes => attempt(() => api(`/chats/${id}/approve`, { method: "POST", body: { id: e.id, yes } })); asks.append(h("div", { class: "ask", id: "ask-" + e.id }, h("strong", {}, `Allow “${e.tool}” to run?`), h("pre", {}, JSON.stringify(e.args, null, 2)), h("div", {}, h("button", { class: "btn", onclick: say(true) }, "Allow"), h("button", { class: "btn plain", onclick: say(false) }, "Don't allow")))); }),
    approved: e => document.getElementById("ask-" + e.id)?.remove(),
  };
  while (stamp === view) { // reconnects by itself when a phone wakes up or the Wi-Fi drops
    try {
      const r = await fetch(`/api/chats/${id}/live?start=${at}`);
      if (!r.ok) throw 0;
      const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (stamp !== view) return reader.cancel();
        if (done) break;
        const parts = (rest + value).split("\n"); rest = parts.pop();
        for (const p of parts) {
          const e = JSON.parse(p);
          if (e.n) at = e.n;
          if (e.type === "end" || e.type === "gone") { loadChats().catch(() => {}); return reload(); }
          on[e.type]?.(e);
        }
      }
    } catch { status.textContent = "Reconnecting"; }
    await new Promise(r => setTimeout(r, 1500));
  }
}

function options(chat, reload) {
  const box = h("dialog", { onclose: () => box.remove() }), done = () => box.close();
  const title = h("input", { value: chat.title, maxlength: "80", required: true }), who = h("input", { placeholder: "Their sign-in name", "aria-label": "Their sign-in name" });
  const members = h("div", {});
  const draw = names => members.replaceChildren(...names.map(n => h("div", { class: "row" }, h("span", { class: "about" }, n), h("button", { class: "btn plain", type: "button", onclick: attempt(async () => draw((await api(`/chats/${chat.id}/share`, { method: "POST", body: { name: n, on: false } })).members)) }, "Remove"))));
  draw(chat.members);
  const del = h("button", { type: "button", class: "btn danger", onclick: attempt(async () => { if (del.dataset.sure) { await api("/chats/" + chat.id, { method: "DELETE" }); done(); location.hash = "#/"; } else { del.dataset.sure = 1; del.textContent = "Delete for good?"; } }) }, "Delete chat");
  box.append(h("form", { onsubmit: attempt(async e => { e.preventDefault(); await api("/chats/" + chat.id, { method: "PATCH", body: { title: title.value } }); done(); loadChats(); reload(); }) },
    h("label", { class: "field" }, "Chat name", title),
    h("div", {}, h("strong", {}, "Shared with"), h("p", { class: "hush small" }, "They can read everything here and ask in it. Their questions use their own limits."), members, h("div", { class: "row" }, h("span", { class: "about" }, who), h("button", { type: "button", class: "btn plain", onclick: attempt(async () => { draw((await api(`/chats/${chat.id}/share`, { method: "POST", body: { name: who.value } })).members); who.value = ""; loadChats(); }) }, "Share"))),
    h("div", { class: "ends" }, del, h("button", { type: "button", class: "btn plain", onclick: done }, "Cancel"), h("button", { class: "btn" }, "Save"))));
  document.body.append(box); box.showModal();
}

// settings ---------------------------------------------------------------------------------------------
const GET_KEY = { google: "aistudio.google.com", groq: "console.groq.com", openrouter: "openrouter.ai/keys", nvidia: "build.nvidia.com", zai: "z.ai", cohere: "dashboard.cohere.com" };
const JOBS = { planner: "plans", easy: "quick answers", coder: "code", thinker: "hard thinking", writer: "writing", document: "documents", research: "looking things up", questioner: "questioning you", checker: "checks code", combiner: "combines" };
const PAGES = {
  async keys(el) {
    const s = await api("/status");
    add(el, h("h2", {}, "Keys"), h("p", { class: "hush" }, me.admin ? "Keys in the .env file are shared with the people you invite, up to a daily limit. A key you add here is used only for you." : `You can ask ${s.guest.limit} times a day with the owner's keys, and have used ${s.guest.used}. Add your own free keys to use your own limits.`),
      s.config_error && h("p", { class: "bad" }, s.config_error),
      h("div", { class: "rows" }, s.providers.filter(p => p.needs_key).map(p => {
        const input = h("input", { type: "password", autocomplete: "off", placeholder: "Paste your key", "aria-label": `Key for ${p.label}` });
        const save = key => attempt(async () => { await api("/keys/" + p.id, { method: "PUT", body: { key: key ?? input.value } }); toast(key === "" ? "Key removed" : "Key saved"); route(); });
        const form = h("form", { hidden: true, onsubmit: e => { e.preventDefault(); save()(); } }, input, h("button", { class: "btn" }, "Save"));
        return h("div", { class: "row" }, h("div", { class: "about" }, h("b", {}, p.label), h("span", { class: "hush small" }, p.mine ? "Using your own key" : p.shared ? (me.admin ? "Using the key in your .env file" : "Using the owner's key") : p.owner_only ? "Set up in the .env file" : ["Get a free key at ", h("a", { href: "https://" + GET_KEY[p.id], target: "_blank", rel: "noopener noreferrer" }, GET_KEY[p.id])], p.private ? ". Used for private chats" : "")),
          p.mine && h("button", { class: "btn danger", onclick: save("") }, "Remove"), !p.owner_only && h("button", { class: "btn plain", onclick: () => { form.hidden = !form.hidden; if (!form.hidden) input.focus(); } }, p.mine ? "Change" : "Add key"), form);
      })));
  },
  async models(el) {
    const s = await api("/status"), ready = s.models.filter(m => m.ready), off = s.models.filter(m => !m.ready);
    const row = m => h("div", { class: "row" }, h("div", { class: "about" }, h("b", {}, m.name), h("span", { class: "hush small" }, m.blocked ? `Resting: ${m.blocked}` : m.roles.filter(r => JOBS[r]).map(r => JOBS[r]).join(", "))),
      m.ready && h("div", { class: "meter" }, m.limit ? `${m.used} of ${m.limit}` : `${m.used} today`, m.limit ? (() => { const b = h("b"); b.style.width = Math.min(100, m.used / m.limit * 100) + "%"; return h("i", {}, b); })() : null));
    add(el, h("h2", {}, "Models"), h("p", { class: "hush" }, "Requests used today. Models on OpenRouter and Cohere share one daily limit."), ready.length ? h("div", { class: "rows" }, ready.map(row)) : h("p", {}, "No models are connected yet. Add a key first."),
      off.length ? [h("h2", {}, "Not connected"), h("p", { class: "hush" }, "These need a key for their service."), h("div", { class: "rows" }, off.map(row))] : null,
      h("h2", {}, "Tools"), h("p", { class: "hush" }, "Models can ask to use these while they work."), h("div", { class: "rows" }, s.plugins.map(p => h("div", { class: "row" }, h("div", { class: "about" }, h("b", {}, p.name.replace(/_/g, " ")), h("span", { class: "hush small" }, p.about.split(". ")[0] + (p.ask ? ". Asks you first" : "")))))),
      Object.entries(s.plugin_errors).map(([f, e]) => h("p", { class: "bad" }, `${f} couldn't be loaded. ${e}`)));
  },
  async files(el) {
    const files = await api("/files");
    add(el, h("h2", {}, "Files"), h("p", { class: "hush" }, "Models can read these when you mention them. Only you can see them. Upload with the paperclip next to your question."),
      files.length ? h("div", { class: "rows" }, files.map(f => h("div", { class: "row" }, h("div", { class: "about" }, h("b", {}, f.name), h("span", { class: "hush small" }, f.size > 1e6 ? (f.size / 1e6).toFixed(1) + " MB" : Math.ceil(f.size / 1e3) + " KB")), h("button", { class: "btn danger", onclick: attempt(async () => { await api("/files/" + encodeURIComponent(f.name), { method: "DELETE" }); toast("File deleted"); route(); }) }, "Delete")))) : h("p", {}, "No files yet."));
  },
  async people(el) {
    const people = await api("/people"), name = h("input", { required: true, autocomplete: "off" }), pass = h("input", { required: true, minlength: "8", autocomplete: "new-password" });
    add(el, h("h2", {}, "People"), h("p", { class: "hush" }, "Everyone has private chats. As the owner of this computer you could open the stored chats, so tell people that."),
      h("div", { class: "rows" }, people.map(p => { const b = h("button", { class: "btn danger", onclick: attempt(async () => { if (!b.dataset.sure) { b.dataset.sure = 1; b.textContent = "Delete their chats too?"; return; } await api("/people/" + p.id, { method: "DELETE" }); toast(`${p.name} removed`); route(); }) }, "Remove"); return h("div", { class: "row" }, h("div", { class: "about" }, h("b", {}, p.name), p.admin ? h("span", { class: "hush small" }, "Owner") : null), !p.admin && b); })),
      h("h2", {}, "Add someone"), h("form", { class: "stack", onsubmit: attempt(async e => { e.preventDefault(); await api("/people", { method: "POST", body: { name: name.value, password: pass.value } }); toast(`${name.value} can sign in now`); route(); }) }, h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "First password, 8 or more characters", pass), h("button", { class: "btn" }, "Add person")));
  },
  async account(el) {
    const old = h("input", { type: "password", required: true, autocomplete: "current-password" }), fresh = h("input", { type: "password", required: true, minlength: "8", autocomplete: "new-password" });
    const theme = h("select", { "aria-label": "Theme", onchange: () => { const t = theme.value; saved.set("theme", t || null); t ? document.documentElement.dataset.theme = t : delete document.documentElement.dataset.theme; } }, [["", "Same as this device"], ["light", "Light"], ["dark", "Dark"]].map(([v, t]) => h("option", { value: v }, t)));
    theme.value = saved.get("theme") || "";
    add(el, h("h2", {}, "Look"), h("span", { class: "pick" }, theme, icon("down")), h("h2", {}, "Change password"), h("form", { class: "stack", onsubmit: attempt(async e => { e.preventDefault(); await api("/password", { method: "POST", body: { old: old.value, new: fresh.value } }); toast("Password changed. Other devices were signed out."); e.target.reset(); }) }, h("label", { class: "field" }, "Current password", old), h("label", { class: "field" }, "New password, 8 or more characters", fresh), h("button", { class: "btn" }, "Change password")),
      h("h2", {}, "This device"), h("button", { class: "btn plain", onclick: attempt(async () => { await api("/logout", { method: "POST", body: {} }); me = null; location.hash = ""; signIn(); }) }, "Sign out"));
  },
};
async function settings(tab, stamp) {
  const tabs = [["keys", "Keys"], ["models", "Models"], ["files", "Files"], ...(me.admin ? [["people", "People"]] : []), ["account", "Account"]];
  if (!tabs.some(t => t[0] === tab)) tab = "keys";
  const body = h("div", { class: "set" });
  await PAGES[tab](body);
  if (stamp !== view) return;
  $main.replaceChildren(bar("Settings"), h("div", { class: "scroll" }, h("div", { class: "col" }, h("nav", { class: "tabs", "aria-label": "Settings" }, tabs.map(([k, t]) => h("a", { href: "#/settings/" + k, "aria-current": k === tab ? "page" : null }, t))), body)));
}

// where to go ---------------------------------------------------------------------------------------------
async function route() {
  if (!me) return;
  const stamp = ++view, [, page, arg] = location.hash.split("/");
  try {
    if (page === "c") await chatPage(arg, stamp); else if (page === "settings") await settings(arg, stamp); else await home(stamp);
    if (stamp === view) await loadChats();
  } catch (e) {
    if (me && stamp === view) $main.replaceChildren(bar(""), h("div", { class: "scroll" }, h("div", { class: "col hello" }, h("h2", {}, "This page couldn't be opened"), h("p", { class: "hush" }, e.message), h("p", {}, h("button", { class: "btn", onclick: route }, "Try again")))));
  }
}
async function start() { me = await api("/me"); frame(); await route(); }
addEventListener("hashchange", route);
start().catch(e => { if (me === null && !document.querySelector(".gate")) { signIn(); if (!/sign in/i.test(e.message)) toast(e.message); } });
