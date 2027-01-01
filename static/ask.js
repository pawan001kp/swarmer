// Where a question is asked: a selected card on the canvas. On the start page, wires lead from it to the models
// that will work on it, so choosing Quick or Full team shows what that means.
import { api, attempt, h, icon, post, saved, session, svg, toast, touch } from "./dom.js";

const WAYS = [
  ["auto", "Auto", "Splits the question between models when that helps."],
  ["quick", "Quick", "One model answers straight away."],
  ["swarm", "Full team", "Several models share the work, and it takes a little longer."],
];
const TEAM = ["cyan", "violet", "green", "brown", "pink"];

// Kept while moving around the page, one for each chat, so a half-written question isn't lost.
const drafts = new Map();
export const keepDraft = (text, chatId = "new") => drafts.set(chatId, text);
/** Another person may sign in on this page next, so nothing of this one may stay. */
export const forgetPerson = () => { drafts.clear(); crew = null; };

/** The way chosen last on this device, or else the one that fits this person's welcome answers. */
const wayKey = () => "mode of " + session.me.name;
function chosenWay() {
  const wish = saved.get(wayKey()) || session.defaults.mode;
  return WAYS.some(([id]) => id === wish) ? wish : "auto";
}
export const forgetWay = () => saved.set(wayKey(), null);

/** Jobs the preview shows, in this order, with the words people use for them. */
const JOBS = [["thinker", "Thinks it through"], ["coder", "Writes code"], ["writer", "Explains it"], ["research", "Looks things up"], ["checker", "Checks the work"]];
let crew = null; // the models that are ready on this server, remembered while the page is open

/** Beside the question: who will work on it. Uses the real models that are connected. */
function teamPreview() {
  const canvas = svg("svg", { "aria-hidden": "true" }), list = h("ul", {});
  const el = h("div", { class: "team-preview", "aria-hidden": "true" }, canvas, list);
  let now = "auto", privately = false;
  function rows() {
    const taken = new Set(), team = crew?.filter(m => m.private || !privately);
    if (now === "quick") return [h("li", { class: TEAM[0] }, h("b", {}, "One model"), h("span", {}, privately ? "Marked private" : "Answers straight away"))];
    return JOBS.map(([role, job], n) => {
      const model = team?.find(m => m.roles.includes(role) && !taken.has(m.id));
      if (model) taken.add(model.id);
      return h("li", { class: TEAM[n] }, h("b", {}, model?.name || job), model && h("span", {}, job));
    });
  }
  function draw() {
    const box = el.getBoundingClientRect(), cards = [...list.children];
    if (!box.width || !cards.length) return;
    canvas.setAttribute("width", box.width);
    canvas.setAttribute("height", box.height);
    const from = box.height / 2;
    canvas.replaceChildren(...cards.flatMap((card, n) => {
      const spot = card.getBoundingClientRect(), x = spot.left - box.left, y = spot.top - box.top + spot.height / 2;
      const d = `M0 ${from}C${x * .55} ${from} ${x * .45} ${y} ${x} ${y}`, on = now === "swarm" || (now !== "auto" && n === 0);
      return [svg("path", { d, class: on ? `wire ${TEAM[n]}` : now === "auto" ? "wire maybe" : "wire" }), ...(on ? [svg("path", { d, class: `flow ${TEAM[n]}` })] : [])];
    }));
  }
  const fill = () => { list.replaceChildren(...rows()); requestAnimationFrame(draw); };
  fill();
  if (!crew) api("/status").then(status => {
    const safe = new Set(status.providers.filter(p => p.private).map(p => p.id));
    crew = status.models.filter(m => m.ready && !m.blocked).map(m => ({ ...m, private: safe.has(m.provider) }));
    fill();
  }, () => {});
  new ResizeObserver(draw).observe(el);
  return { el, choose(next, secret) { if (now === next && privately === secret) return; now = next; privately = secret; el.dataset.way = next; fill(); } };
}

/**
 * The form. `chat` is the chat this question belongs to, or null for a new one. `reply` is true when the
 * models asked the person something first and are waiting for their answer.
 */
export function askForm({ chat = null, reply = false, placeholder, onSent, onCancel }) {
  const mustBePrivate = !!(chat?.private || session.defaults.private);
  // null means "not touched": then the server decides, and people who like a challenge get one for plans and ideas.
  let isPrivate = mustBePrivate, challenge = reply || null, busy = false;

  const area = h("textarea", { rows: "1", "aria-label": "Your question", placeholder, oninput: () => { drafts.set(key, area.value); fit(); } });
  const button = h("button", { class: "go" }, reply ? "Reply" : "Ask");
  const preview = chat ? null : teamPreview(), key = chat?.id ?? "new";
  let replaced = null; // the draft that an edited question pushed aside
  const hint = h("p", { class: "hint" });

  const ways = h("fieldset", { class: "ways" }, h("legend", { class: "offscreen" }, "How to answer"), WAYS.map(([id, name]) =>
    h("label", {}, h("input", { type: "radio", name: "way", value: id, checked: chosenWay() === id, onchange: () => { saved.set(wayKey(), id); paint(); } }), h("span", {}, name))));
  const toggle = (picture, name, change) => h("button", { type: "button", class: "toggle", onclick: () => { change(); paint(); } }, icon(picture), name);
  const privately = toggle("lock", "Private", () => { isPrivate = !isPrivate; });
  privately.disabled = mustBePrivate;
  const questionMe = toggle("question", "Question me", () => { challenge = !challenge; });
  const file = h("input", { type: "file", hidden: true, onchange: attempt(upload) });

  function fit() {
    area.dataset.size = area.value.length > 220 || area.value.split("\n").length > 4 ? "small" : area.value.length > 70 ? "medium" : "large";
    area.style.height = "auto";
    area.style.height = area.scrollHeight + "px";
  }

  function paint() {
    privately.setAttribute("aria-pressed", String(isPrivate));
    questionMe.setAttribute("aria-pressed", String(!!challenge));
    ways.classList.toggle("idle", !!challenge);
    const notes = [];
    if (reply) notes.push("Reply to the questions and you'll get an honest verdict.");
    else if (challenge) notes.push("You'll get hard questions first, then an honest verdict on your reply.");
    else notes.push(WAYS.find(([id]) => id === chosenWay())[2]);
    if (challenge === null && session.defaults.challenge) notes.push("Plans and ideas get hard questions first.");
    if (isPrivate) notes.push(chat?.private ? "This chat is private and stays private. Web search is off."
      : mustBePrivate ? "Every chat of yours is private, as you chose in Settings, About you." : "Private: only services marked private will see this chat. Web search is off.");
    hint.textContent = notes.join(" ");
    preview?.choose(challenge ? "quick" : chosenWay(), isPrivate);
  }

  async function upload() {
    if (!file.files[0]) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    file.value = "";
    const { name } = await api("/files", { method: "POST", form });
    set(`${area.value ? area.value.trimEnd() + " " : ""}Use my file "${name}": `);
    toast(`Uploaded ${name}`);
  }

  function close() {
    if (replaced !== null) drafts.set(key, replaced);
    onCancel();
  }

  async function send() {
    const text = area.value.trim();
    if (!text) return area.focus();
    if (busy) return;
    busy = button.disabled = true;
    try {
      const { chat_id } = await post("/ask", { text, mode: chosenWay(), chat_id: chat?.id ?? null, private: isPrivate, challenge });
      area.value = "";
      drafts.delete(key);
      onSent(chat_id);
    } catch (error) {
      toast(error.message);
    } finally {
      busy = button.disabled = false;
    }
  }

  function set(text) {
    area.value = text;
    drafts.set(key, text);
    fit();
    area.focus();
    area.setSelectionRange(text.length, text.length);
  }

  area.value = drafts.get(key) || "";
  area.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touch) { event.preventDefault(); send(); }
    if (event.key === "Escape" && onCancel) close();
  });
  const card = h("div", { class: "ask-card" }, [0, 1, 2, 3].map(() => h("i", { class: "handle" })), area,
    h("div", { class: "choices" }, ways, privately, questionMe,
      h("button", { type: "button", class: "toggle", onclick: () => file.click() }, icon("clip"), "Add a file"), file,
      onCancel && h("button", { type: "button", class: "toggle", onclick: close }, "Close"), h("span", { class: "gap" }), button),
    hint);
  const el = h("form", { class: "ask", onsubmit: event => { event.preventDefault(); send(); } }, card, preview?.el);
  paint();
  requestAnimationFrame(fit);
  new ResizeObserver(() => fit()).observe(el);
  return { el, set, edit: text => { replaced = drafts.get(key) || ""; set(text); }, get text() { return area.value; }, focus: () => area.focus() };
}
