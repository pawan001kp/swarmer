// The start page: ask something, or go back to an earlier chat.
import { ago, api, h, icon, plural, session, touch } from "./dom.js";
import { askForm } from "./ask.js";
import { ROLE_COLOUR, tinyMap } from "./map.js";
import { toStops } from "./stops.js";
import { page, visit } from "./shell.js";

const FIRST = 8; // chats shown before "Show all"
const IDEAS = [
  { role: "coder", text: "Build a login page with FastAPI and explain how the password is stored" },
  { role: "document", text: "Write a two-page report on threading and multiprocessing in Python" },
  { role: "research", text: "Find out how UPI works and explain it to a beginner" },
];

// The small maps need each chat's messages, so they are loaded only for chats in view and kept until the chat changes.
const drawings = new Map();
async function stopsOf(chat) {
  const key = `${chat.id} ${chat.updated} ${chat.running}`;
  if (!drawings.has(key)) drawings.set(key, await api("/chats/" + chat.id).then(toStops));
  return drawings.get(key);
}

function chatRow(chat, watcher) {
  const picture = h("span", { class: "picture" }), facts = h("span", { class: "facts" });
  const when = chat.running ? "Answering now" : ago(chat.updated);
  facts.textContent = when;
  const row = h("li", {}, h("a", { href: "#/c/" + chat.id },
    h("span", { class: "name" }, h("b", {}, chat.title), chat.private ? icon("lock") : null, chat.shared || !chat.mine ? icon("people") : null),
    picture, facts));
  row.draw = async () => {
    const stops = await stopsOf(chat).catch(() => null);
    if (!stops?.length || !picture.clientWidth) return;
    picture.replaceChildren(tinyMap(stops, picture.clientWidth));
    facts.textContent = `${when}, ${plural(stops.length, "question")}`;
  };
  watcher.observe(row);
  return row;
}

function chatList(chats) {
  const watcher = new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) { watcher.unobserve(entry.target); entry.target.draw(); }
  }, { rootMargin: "200px" });
  const list = h("ul", { class: "chats" }), none = h("p", { class: "soft", hidden: true }, "No chat has that name.");
  const all = h("button", { type: "button", class: "quiet", onclick: () => show("", true) }, `Show all ${chats.length} chats`);
  const show = (words, everything = false) => {
    const found = chats.filter(chat => chat.title.toLowerCase().includes(words.toLowerCase().trim()));
    const shown = words || everything || chats.length <= FIRST + 2 ? found : found.slice(0, FIRST);
    list.replaceChildren(...shown.map(chat => chatRow(chat, watcher)));
    none.hidden = found.length > 0;
    all.hidden = shown.length === found.length;
  };
  show("");
  const search = chats.length > 8 && h("input", { type: "search", placeholder: "Find a chat", "aria-label": "Find a chat", oninput: () => show(search.value) });
  return h("section", {}, h("div", { class: "heading" }, h("h2", {}, "Your chats"), search), list, all, none);
}

export async function homePage() {
  const stamp = visit.now, first = session.me.name.split(" ")[0];
  const form = askForm({ placeholder: `What do you need, ${first}?`, onSent: id => { location.hash = "#/c/" + id; } });
  const notice = h("div", {}), ideas = h("ul", { class: "ideas" }), chatsBox = h("div", {});
  const showIdeas = list => ideas.replaceChildren(...list.map(idea => h("li", {},
    h("button", { type: "button", onclick: () => form.set(idea.text) }, h("i", { class: ROLE_COLOUR[idea.role] || "trunk" }), h("span", {}, idea.text)))));

  const chats = await api("/chats");
  if (stamp !== visit.now) return;
  if (chats.length) chatsBox.append(chatList(chats));
  page({ kind: "at-home", band: form.el, sheet: h("div", { class: "home-grid" + (chats.length ? "" : " new") }, notice, chatsBox,
    h("section", {}, h("div", { class: "heading" }, h("h2", {}, chats.length ? "Ideas for you" : "Not sure where to start? Try one of these")), ideas)) });
  if (!touch) form.focus();

  api("/home").then(reply => showIdeas(reply.suggestions?.length ? reply.suggestions : IDEAS), () => showIdeas(IDEAS));
  api("/status").then(status => {
    if (status.config_error) notice.append(h("p", { class: "notice" }, status.config_error));
    if (!status.models.some(m => m.ready && status.providers.find(p => p.id === m.provider)?.needs_key))
      notice.append(h("div", { class: "notice" }, h("p", {}, "No AI service is connected yet, so nothing can answer. A free key takes about two minutes."), h("a", { href: "#/connect", class: "btn" }, "Connect a service")));
  }).catch(() => {});

  // While something is being answered, look again now and then so the list says when it's done.
  let left = chats.some(chat => chat.running);
  while (left) {
    await new Promise(done => setTimeout(done, 4000));
    if (stamp !== visit.now) return;
    const fresh = await api("/chats").catch(() => null);
    if (stamp !== visit.now || !fresh) continue;
    if (JSON.stringify(fresh) !== JSON.stringify(chats)) { chatsBox.replaceChildren(chatList(fresh)); }
    left = fresh.some(chat => chat.running);
  }
}
