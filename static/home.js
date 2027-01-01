// The start page: ask something, or go back to an earlier chat.
import { api, h, session, touch } from "./dom.js";
import { askForm } from "./ask.js";
import { chatList } from "./chats.js";
import { dataLine } from "./devices.js";
import { ROLE_COLOUR } from "./map.js";
import { page, visit } from "./shell.js";
import { watch } from "./sync.js";

const IDEAS = [
  { role: "coder", text: "Build a login page with FastAPI and explain how the password is stored" },
  { role: "document", text: "Write a two-page report on threading and multiprocessing in Python" },
  { role: "research", text: "Find out how UPI works and explain it to a beginner" },
];

export async function homePage() {
  const stamp = visit.now, first = session.me.name.split(" ")[0];
  const form = askForm({ placeholder: `What do you need, ${first}?`, onSent: id => { location.hash = "#/c/" + id; } });
  const notice = h("div", {}), ideas = h("ul", { class: "ideas" }), chatsBox = h("div", {});
  const showIdeas = list => ideas.replaceChildren(...list.map(idea => h("li", {},
    h("button", { type: "button", onclick: () => form.set(idea.text) }, h("i", { class: ROLE_COLOUR[idea.role] || "trunk" }), h("span", {}, idea.text)))));

  const reload = async () => { const fresh = await api("/chats"); if (stamp === visit.now) chatsBox.replaceChildren(...(fresh.length ? [chatList(fresh, { reload })] : [])); };
  const chats = await api("/chats");
  if (stamp !== visit.now) return;
  if (chats.length) chatsBox.append(chatList(chats, { reload }));
  page({ kind: "at-home", sheet: h("div", { class: "home-grid" }, h("div", { class: "ask-area" }, form.el, dataLine()), notice,
    h("section", {}, h("div", { class: "heading" }, h("h2", {}, chats.length ? "Ideas for you" : "Not sure where to start? Try one of these")), ideas), chatsBox) });
  if (!touch) form.focus();

  api("/home").then(reply => showIdeas(reply.suggestions?.length ? reply.suggestions : IDEAS), () => showIdeas(IDEAS));
  api("/status").then(status => {
    if (status.config_error) notice.append(h("p", { class: "notice" }, status.config_error));
    if (!status.models.some(m => m.ready && status.providers.find(p => p.id === m.provider)?.needs_key))
      notice.append(h("div", { class: "notice" }, h("p", {}, "No AI service is connected yet, so nothing can answer. A free key takes about two minutes."), h("a", { href: "#/connect", class: "btn" }, "Connect a service")));
  }).catch(() => {});

  // A chat that was started, answered or starred on another device shows up here by itself.
  let known = null;
  watch(state => { if (known && state.list !== known) reload().catch(() => {}); known = state.list; });
}
