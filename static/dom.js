// Small helpers that every other file uses: making elements, icons, talking to the server.

/** Make an element: h("a", { href: "#/", class: "x", onclick: fn }, "text", child, [more]) */
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  return add(el, ...kids);
}

/** Append children, skipping null and false so that `condition && element` works. */
export function add(el, ...kids) {
  el.append(...kids.flat(9).filter(kid => kid != null && kid !== false));
  return el;
}

export function svg(tag, attrs, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) if (value != null) el.setAttribute(key, value);
  el.append(...kids);
  return el;
}

const ICONS = {
  back: "M15 5l-7 7 7 7",
  next: "M9 5l7 7-7 7",
  down: "M6 9l6 6 6-6",
  dots: "M5 12h.01M12 12h.01M19 12h.01",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M5 11h14v9H5z",
  clip: "M20 11l-8.500 8.500a5 5 0 0 1-7-7L13 4a3.300 3.300 0 0 1 4.700 4.700L9.300 17a1.700 1.700 0 0 1-2.400-2.400L14.500 7",
  people: "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7ZM2.500 20a6.500 6.500 0 0 1 13 0M16 4.300a3.500 3.500 0 0 1 0 6.400M18.500 14a6.500 6.500 0 0 1 3 6",
  settings: "M4 7h9M19 7h1M4 17h1M11 17h9M16 4.500v5M8 14.500v5",
  question: "M8.500 9a3.500 3.500 0 1 1 5 3.200c-1 .5-1.500 1.200-1.500 2.300M12 18.500h.01",
  plus: "M12 6v12M6 12h12",
  minus: "M6 12h12",
  gauge: "M5 20v-6M12 20V5M19 20v-9",
  canvas: "M4 5h6v5H4zM14 14h6v5h-6zM10 7.500h3.500v9",
  text: "M5 6h14M5 11h14M5 16h9",
  tick: "M5 12.500l4.500 4.500L19 7.500",
};
export const icon = name => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: "icon" }, svg("path", { d: ICONS[name] }));

/** Settings that belong to this device only. Storage can be blocked, so every call is allowed to fail. */
export const saved = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { value ? localStorage.setItem(key, value) : localStorage.removeItem(key); } catch {} },
};

export const touch = matchMedia("(pointer: coarse)").matches;
export const calm = matchMedia("(prefers-reduced-motion: reduce)");

const $toast = document.getElementById("toast");
let toastTimer;
export function toast(text) {
  $toast.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $toast.textContent = ""; }, Math.max(4000, text.length * 80));
}

/** Wrap an action so that a failure becomes a message on screen. */
export const attempt = fn => async (...args) => {
  try { return await fn(...args); } catch (error) { toast(error.message); }
};

// The server ------------------------------------------------------------------

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
  /** True when this server is older than the page and doesn't have the feature yet. */
  get missing() { return this.status === 404 || this.status === 405; }
}

/** Who is signed in. `defaults` is how this person's welcome answers set the buttons: { mode, private, challenge }. */
export const session = { me: null, defaults: {}, onSignedOut: () => {}, clockOffset: 0 };

export async function api(path, { method = "GET", body, form } = {}) {
  let reply;
  try {
    reply = await fetch("/api" + path, {
      method,
      headers: { "x-swarm": "1", ...(body ? { "content-type": "application/json" } : {}) },
      body: form || (body && JSON.stringify(body)),
    });
  } catch {
    throw new ApiError("Can't reach the server. Check that it's on and you're connected.", 0);
  }
  const sent = Date.parse(reply.headers.get("date"));
  if (sent) session.clockOffset = sent - Date.now();
  const data = await reply.json().catch(() => ({}));
  if (reply.status === 401 && path !== "/login") {
    session.me = null;
    session.onSignedOut();
    throw new ApiError("Please sign in again.", 401);
  }
  if (!reply.ok) throw new ApiError(typeof data.detail === "string" ? data.detail : "Something in that request wasn't right.", reply.status);
  return data;
}
export const post = (path, body = {}) => api(path, { method: "POST", body });

export async function loadDefaults() {
  session.defaults = (await api("/profile").catch(() => null))?.defaults || {};
}

/** Copy text. Plain http addresses on a home network have no clipboard access, so there is a second way. */
export async function copy(text, button) {
  const before = button.textContent;
  try {
    if (navigator.clipboard) await navigator.clipboard.writeText(text);
    else {
      const box = h("textarea", { "aria-hidden": "true", class: "offscreen" });
      box.value = text;
      document.body.append(box);
      box.select();
      const worked = document.execCommand("copy");
      box.remove();
      button.focus();
      if (!worked) throw new Error("refused");
    }
    button.textContent = "Copied";
  } catch {
    button.textContent = "Couldn't copy";
  }
  setTimeout(() => { button.textContent = before; }, 1500);
}

/** A button that asks once more before it does something that can't be undone. */
export function sureButton(label, question, action) {
  const button = h("button", { type: "button", class: "btn danger", onclick: attempt(async () => {
    if (button.dataset.sure) return action();
    button.dataset.sure = "yes";
    button.textContent = question;
    setTimeout(() => { delete button.dataset.sure; button.textContent = label; }, 5000);
  }) }, label);
  return button;
}

export function ago(unixSeconds) {
  const date = new Date(unixSeconds * 1000), now = new Date(Date.now() + session.clockOffset);
  const minutes = Math.round((now - date) / 60000);
  if (minutes < 2) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (date.toDateString() === now.toDateString()) return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (now - date < 6 * 86400e3) return date.toLocaleDateString([], { weekday: "long" });
  return date.toLocaleDateString([], { day: "numeric", month: "short", ...(date.getFullYear() !== now.getFullYear() && { year: "numeric" }) });
}

export const seconds = s => s < 1.5 ? "1 second" : s < 59.5 ? `${Math.round(s)} seconds` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
