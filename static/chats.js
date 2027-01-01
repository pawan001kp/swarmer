// The list of earlier chats on the start page: stars, folders, search inside messages, and downloading a chat.
import { ago, api, attempt, h, icon, plural, saved, session, svg, toast } from "./dom.js";
import { thumbnail } from "./map.js";
import { toStops } from "./stops.js";

const FIRST = 8; // chats shown before "Show all", besides the starred ones
const MOST_HITS = 30; // the server stops looking after this many
const PLACE = "swarm-chats-view"; // "starred", "folder:College", or nothing for all chats
const SHAPES = {
  star: "M12 3.500l2.600 5.500 6 .8-4.400 4.200 1.100 6L12 17.100 6.700 20l1.100-6L3.400 9.800l6-.8z",
  folder: "M3.500 6h6l2 2.500h9V19h-17z",
};
const shape = name => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: "icon" }, svg("path", { d: SHAPES[name] }));

// The small maps need each chat's messages, so they are loaded only for chats in view and kept until the chat changes.
const drawings = new Map();
async function stopsOf(chat) {
  const key = `${chat.id} ${chat.updated} ${chat.running}`;
  if (!drawings.has(key)) drawings.set(key, await api("/chats/" + chat.id).then(toStops));
  return drawings.get(key);
}

const squash = text => text.toLowerCase().trim().replace(/\s+/g, " ");
const byName = (a, b) => a.localeCompare(b, undefined, { numeric: true });

/** "Today", "This week" or "Older", by the clock of the server. */
function ageOf(chat) {
  const date = new Date(chat.updated * 1000), now = new Date(Date.now() + session.clockOffset);
  if (chat.running || date.toDateString() === now.toDateString()) return "Today";
  return now - date < 7 * 86400e3 ? "This week" : "Older";
}

/** Text with the words someone searched for marked in it. */
function marked(text, words) {
  const at = text.toLowerCase().indexOf(words);
  return at < 0 ? [text] : [text.slice(0, at), h("mark", { class: "k-hit" }, text.slice(at, at + words.length)), text.slice(at + words.length)];
}

function card(chat, watcher, { onStar, onFolder }) {
  const picture = h("span", { class: "picture" }), facts = h("span", { class: "facts" });
  const tag = h("span", { class: "k-tag" }), quote = h("span", { class: "k-quote", hidden: true });
  const when = chat.running ? "Answering now" : ago(chat.updated);
  facts.textContent = when;
  const star = h("button", { type: "button", class: "k-star", title: "Star", "aria-label": `Star ${chat.title}`, onclick: () => onStar(chat) }, shape("star"));
  const move = h("button", { type: "button", class: "k-move", title: "Move to folder", "aria-haspopup": "dialog", onclick: () => onFolder(chat) }, shape("folder"));
  const el = h("li", { class: "k-card" }, h("a", { href: "#/c/" + chat.id }, picture, tag,
    h("span", { class: "name" }, h("b", {}, chat.title), chat.private ? icon("lock") : null, chat.shared || !chat.mine ? icon("people") : null),
    quote, facts), star, move);
  el.draw = async () => {
    const stops = await stopsOf(chat).catch(() => null);
    if (!stops?.length) return;
    picture.replaceChildren(thumbnail(stops));
    facts.textContent = `${when}, ${plural(stops.length, "question")}`;
  };
  watcher.observe(el);
  return {
    el, star, move,
    /** Show the star and folder as they are now, and the piece of a message that was found, if any. */
    refresh(snippet = "", words = "", inFolder = false) {
      star.setAttribute("aria-pressed", String(!!chat.starred));
      move.setAttribute("aria-label", chat.folder ? `Move ${chat.title} out of ${chat.folder} or to another folder` : `Move ${chat.title} to a folder`);
      tag.textContent = chat.folder || "";
      tag.hidden = !chat.folder || inFolder;
      quote.replaceChildren(...marked(snippet, words));
      quote.hidden = !snippet;
      return el;
    },
  };
}

/** The little window for one chat: pick a folder, make one, take it out, or download the chat. */
function folderDialog(chat, folders, put) {
  const box = h("dialog", { class: "k-dialog", "aria-label": "Move to folder", onclose: () => box.remove(), onclick: event => { if (event.target === box) box.close(); } });
  const choose = attempt(async folder => { await put(folder); box.close(); });
  const name = h("input", { type: "text", maxlength: "30", autocomplete: "off", placeholder: "For example, College" });
  box.append(h("form", { onsubmit: event => {
    event.preventDefault();
    if (name.value.trim()) choose(name.value.trim()); else name.focus();
  } },
  h("div", {}, h("h2", {}, "Move to folder"), h("p", { class: "soft k-which" }, chat.title)),
  folders.length ? h("ul", { class: "k-folders" }, folders.map(folder => h("li", {},
    h("button", { type: "button", "aria-pressed": String(folder === chat.folder), onclick: () => folder === chat.folder ? box.close() : choose(folder) },
      shape("folder"), h("span", {}, folder), folder === chat.folder ? icon("tick") : null)))) : null,
  h("div", { class: "k-new" }, h("label", { class: "field" }, "New folder", name), h("button", { class: "btn" }, "Add")),
  h("div", { class: "k-more" },
    chat.folder ? h("button", { type: "button", class: "btn plain", onclick: () => choose("") }, "Remove from folder") : null,
    h("a", { class: "btn plain", href: `/api/chats/${encodeURIComponent(chat.id)}/download`, download: "" }, "Download chat"),
    h("button", { type: "button", class: "quiet k-close", onclick: () => box.close() }, "Close"))));
  document.body.append(box);
  box.showModal();
}

// The list that is on screen. When a fresh one takes its place, the search goes on where it was.
let current = null;

/** The section with all chats. `reload` is called when the list turns out to be out of date. */
export function chatList(chats, { reload } = {}) {
  const before = current?.section.isConnected ? current : null;
  const watcher = new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) { watcher.unobserve(entry.target); entry.target.draw(); }
  }, { rootMargin: "200px" });
  let view = saved.get(PLACE) || "", everything = before?.everything() || false, hits = null, problem = false, turn = 0, timer;

  const search = h("input", { type: "search", class: "k-search", placeholder: "Search your chats", "aria-label": "Search your chats and the messages in them", maxlength: "200", oninput: () => look() });
  const chips = h("div", { class: "k-chips", role: "group", "aria-label": "Which chats to show" });
  const lists = h("div", { class: "k-lists" }), note = h("p", { class: "soft k-note", role: "status" });
  const all = h("button", { type: "button", class: "quiet", onclick: () => { everything = true; show(); } });
  const section = h("section", { class: "k-section" }, h("div", { class: "heading k-heading" }, h("h2", {}, "Your chats"), search), chips, lists, all, note);

  const cards = new Map();
  const cardOf = chat => {
    if (!cards.has(chat.id)) cards.set(chat.id, card(chat, watcher, { onStar, onFolder }));
    return cards.get(chat.id);
  };
  const folders = () => [...new Set(chats.map(chat => chat.folder).filter(Boolean))].sort(byName);
  const grid = (list, draw) => h("ul", { class: "chats" }, list.map(draw));

  function drawChips(words) {
    const names = folders(), chip = (value, label, count, picture) => h("button", { type: "button", "aria-pressed": String(!words && view === value), onclick: () => {
      view = value;
      saved.set(PLACE, value);
      search.value = "";
      everything = false;
      look();
      [...chips.children].find(button => button.getAttribute("aria-pressed") === "true")?.focus({ preventScroll: true });
    } }, picture && shape(picture), h("span", {}, label), h("small", {}, String(count)));
    if (view !== "" && view !== "starred" && !names.includes(view.replace(/^folder:/, ""))) view = ""; // emptied, or someone else's
    const left = chips.scrollLeft;
    chips.replaceChildren(chip("", "All", chats.length), chip("starred", "Starred", chats.filter(chat => chat.starred).length, "star"),
      ...names.map(name => chip("folder:" + name, name, chats.filter(chat => chat.folder === name).length, "folder")));
    chips.scrollLeft = left;
  }

  function show() {
    const words = squash(search.value);
    drawChips(words);
    all.hidden = true;
    note.textContent = "";
    if (words) {
      const snippets = new Map((hits || []).map(hit => [hit.id, hit.snippet]));
      const found = chats.filter(chat => snippets.has(chat.id) || squash(chat.title).includes(words));
      lists.replaceChildren(grid(found, chat => cardOf(chat).refresh(snippets.get(chat.id), words)));
      note.textContent = problem ? "Only chat names were searched, because looking inside messages didn't work."
        : !hits ? (found.length ? "" : "Looking inside your messages...")
        : !found.length ? "No chat has those words."
        : hits.length >= MOST_HITS ? "There may be more. Add a word to narrow it down." : `${plural(found.length, "chat")} found.`;
      return;
    }
    if (view) {
      const folder = view.slice("folder:".length), list = chats.filter(chat => view === "starred" ? chat.starred : chat.folder === folder);
      lists.replaceChildren(grid(list, chat => cardOf(chat).refresh("", "", view !== "starred")));
      if (!list.length) note.textContent = "No starred chats yet. Press the star on a chat that matters to keep it here.";
      return;
    }
    const starred = chats.filter(chat => chat.starred), rest = chats.filter(chat => !chat.starred);
    const shown = everything || rest.length <= FIRST + 2 ? rest : rest.slice(0, FIRST);
    const groups = { Starred: starred, Today: [], "This week": [], Older: [] };
    for (const chat of shown) groups[ageOf(chat)].push(chat);
    lists.replaceChildren(...Object.entries(groups).filter(([, list]) => list.length).map(([name, list]) =>
      h("div", { class: "k-group" }, h("h3", { class: name === "Starred" ? "k-gold" : null }, name), grid(list, chat => cardOf(chat).refresh()))));
    all.textContent = `Show all ${chats.length} chats`;
    all.hidden = shown.length === rest.length;
  }

  /** Names are searched at once; messages after a short pause in typing. */
  function look(wait = 250) {
    const words = squash(search.value), mine = ++turn;
    clearTimeout(timer);
    hits = null;
    problem = false;
    show();
    if (words) timer = setTimeout(async () => {
      const found = await api("/chats/search?q=" + encodeURIComponent(words)).catch(() => null);
      if (mine !== turn) return; // something else was typed meanwhile
      hits = found || [];
      problem = !found;
      show();
    }, wait);
  }

  async function mark(chat, change) {
    try {
      Object.assign(chat, await api(`/chats/${encodeURIComponent(chat.id)}/mark`, { method: "PATCH", body: change }));
    } catch (error) {
      if (error.status === 404) reload?.(); // deleted, or not shared with this person any more
      throw error;
    }
  }

  /** Draw the list again and keep the keyboard where it was, or near it if that card has left the list. */
  function settle(chat, button, order) {
    show();
    const target = [chat.id, ...order].map(id => cards.get(id)).find(one => one?.el.isConnected && lists.contains(one.el));
    (target ? target[button] : chips.querySelector("[aria-pressed='true']"))?.focus({ preventScroll: true });
  }
  const after = chat => {
    const ids = [...lists.querySelectorAll(".k-card")].map(el => [...cards].find(([, one]) => one.el === el)[0]), at = ids.indexOf(chat.id);
    return [...ids.slice(at + 1), ...ids.slice(0, at).reverse()];
  };

  const onStar = attempt(async chat => {
    const order = after(chat);
    await mark(chat, { starred: !chat.starred });
    settle(chat, "star", order);
  });
  const onFolder = chat => folderDialog(chat, folders(), async folder => {
    const order = after(chat);
    await mark(chat, { folder });
    setTimeout(() => settle(chat, "move", order)); // after the window has closed and given the keyboard back
    toast(chat.folder ? `Moved to ${chat.folder}.` : "Taken out of the folder.");
  });

  if (before) {
    search.value = before.search.value;
    if (document.activeElement === before.search) {
      const { selectionStart: from, selectionEnd: to } = before.search;
      setTimeout(() => { if (section.isConnected) { search.focus({ preventScroll: true }); search.setSelectionRange(from, to); } });
    }
  }
  current = { section, search, everything: () => everything };
  look(0);
  return section;
}
