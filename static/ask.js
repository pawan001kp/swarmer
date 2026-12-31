// Where a question is asked. The question is the first station, the Ask button is where the line leaves,
// and the lines after it show what will happen: one model, or a team that shares the work.
import { api, attempt, calm, h, icon, post, saved, session, svg, toast, touch } from "./dom.js";

const WAYS = [
  ["auto", "Auto", "Splits the question between models when that helps."],
  ["quick", "Quick", "One model answers straight away."],
  ["swarm", "Full team", "Several models share the work, and it takes a little longer."],
];
const TEAM = ["violet", "blue", "trunk", "green", "red"];

// Kept while moving around the page, so a half-written question isn't lost.
let draft = "";

/** The way chosen last on this device, or else the one that fits this person's welcome answers. */
const wayKey = () => "mode of " + session.me.name;
function chosenWay() {
  const wish = saved.get(wayKey()) || session.defaults.mode;
  return WAYS.some(([id]) => id === wish) ? wish : "auto";
}
export const forgetWay = () => saved.set(wayKey(), null);

/** The line that leaves the question. */
function departure(button) {
  const canvas = svg("svg", { "aria-hidden": "true" });
  const el = h("div", { class: "track" }, canvas, button);
  let spread = 0, frame, now = "quick";
  function draw() {
    const width = el.clientWidth, start = 14, out = button.offsetLeft + button.offsetWidth / 2, y = 28;
    const edge = el.getBoundingClientRect(), far = document.documentElement.clientWidth - edge.left;
    if (!width) return;
    canvas.setAttribute("width", far);
    canvas.setAttribute("height", 56);
    const from = out + button.offsetWidth / 2 - 6;
    const path = (cls, dy) => svg("path", { class: cls, "stroke-width": 6, d: `M${from} ${y}h6l${Math.abs(dy)} ${dy}H${far}` });
    const lines = now === "quick" ? [] : TEAM.map((colour, n) => path(now === "swarm" ? colour : "bed", (n - 2) * 11 * spread));
    canvas.replaceChildren(svg("path", { class: "trunk", "stroke-width": 6, d: `M${start} ${y}H${out}` }),
      ...lines, ...(now === "swarm" ? [] : [path("trunk", 0)]),
      svg("circle", { class: "station here", cx: start, cy: y, r: 10 }));
  }
  new ResizeObserver(draw).observe(el);
  return { el, choose(next) {
    now = next;
    cancelAnimationFrame(frame);
    const begun = performance.now(), from = next === "quick" ? 1 : 0;
    const step = time => {
      const t = calm.matches ? 1 : Math.min(1, Math.max(0, (time - begun) / 280));
      spread = from === 1 ? 1 : 1 - (1 - t) ** 3;
      draw();
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  } };
}

/**
 * The form. `chat` is the chat this question belongs to, or null for a new one. `reply` is true when the
 * models asked the person something first and are waiting for their answer.
 */
export function askForm({ chat = null, reply = false, placeholder, onSent, onCancel }) {
  const mustBePrivate = !!(chat?.private || session.defaults.private);
  // null means "not touched": then the server decides, and people who like a challenge get one for plans and ideas.
  let isPrivate = mustBePrivate, challenge = reply || null, busy = false;

  const area = h("textarea", { rows: "1", "aria-label": "Your question", placeholder, oninput: () => { draft = area.value; fit(); } });
  const button = h("button", { class: "go" }, reply ? "Reply" : "Ask");
  const track = departure(button);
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
    track.choose(challenge ? "quick" : chosenWay());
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

  async function send() {
    const text = area.value.trim();
    if (!text) return area.focus();
    if (busy) return;
    busy = button.disabled = true;
    try {
      const { chat_id } = await post("/ask", { text, mode: chosenWay(), chat_id: chat?.id ?? null, private: isPrivate, challenge });
      draft = area.value = "";
      onSent(chat_id);
    } catch (error) {
      toast(error.message);
    } finally {
      busy = button.disabled = false;
    }
  }

  function set(text) {
    area.value = draft = text;
    fit();
    area.focus();
    area.setSelectionRange(text.length, text.length);
  }

  area.value = draft;
  area.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touch) { event.preventDefault(); send(); }
    if (event.key === "Escape" && onCancel) onCancel();
  });
  const el = h("form", { class: "ask", onsubmit: event => { event.preventDefault(); send(); } },
    area, track.el,
    h("div", { class: "choices" }, ways, privately, questionMe,
      h("button", { type: "button", class: "toggle", onclick: () => file.click() }, icon("clip"), "Add a file"), file,
      onCancel && h("button", { type: "button", class: "toggle", onclick: onCancel }, "Close")),
    hint);
  paint();
  requestAnimationFrame(fit);
  new ResizeObserver(() => fit()).observe(el);
  return { el, set, get text() { return area.value; }, focus: () => area.focus() };
}
