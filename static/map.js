// The canvas. A question is a card, every model that shares the work gets a card of its own, and wires show what
// flows where. The same drawing exists in three sizes: the full canvas, the trail of questions in a chat, and the
// thumbnail in the list of chats.
import { calm, h, icon, svg } from "./dom.js";

// Parts ------------------------------------------------------------------------

export const ROLE_COLOUR = { coder: "violet", thinker: "blue", writer: "green", document: "brown", research: "red", easy: "pink" };
const COLOURS = [...Object.values(ROLE_COLOUR), "cyan"];

/** Every part gets a colour of its own while there are enough. Its kind of work picks first, then agents the owner added. */
export function colourParts(parts) {
  const taken = new Set(), rest = [];
  for (const part of parts) {
    const wish = ROLE_COLOUR[part.role];
    if (wish && !taken.has(wish)) taken.add(part.colour = wish);
    else rest.push(part);
  }
  const free = COLOURS.filter(colour => !taken.has(colour));
  rest.forEach((part, n) => { part.colour = free[n] || COLOURS[(n - free.length) % COLOURS.length]; });
  return parts;
}

const ACTIVE = ["working", "checking", "fixing"];

/** What the reader should know about a finished part, in two words. The server puts the full story in its note. */
export function warning(part) {
  const note = part.status === "done" && part.note || "";
  const found = [[/cut off/i, "cut off"], [/not checked/i, "not checked"], [/not fixed|something is wrong/i, "has problems"]].filter(([sign]) => sign.test(note));
  return found.map(([, words]) => words).join(", ");
}

export function describe(part, parts) {
  const by = part.model;
  if (part.status === "waiting") {
    const names = (part.needs || []).map(id => parts.find(p => p.id === id)?.title).filter(Boolean);
    return names.length ? `Waits for ${names.join(" and ")}` : "Waiting";
  }
  if (part.status === "skipped") return "Not started";
  if (part.status === "failed") return "Not finished";
  if (!by) return "Working";
  return { working: `${by} is writing`, checking: `${by}, being checked`, fixing: `${by}, being fixed`, done: [by, warning(part)].filter(Boolean).join(", ") }[part.status];
}

// Geometry -----------------------------------------------------------------------

const clamp = (low, x, high) => Math.max(low, Math.min(high, x));

/** Columns of parts: a part stands one column to the right of everything it waits for. */
function columns(parts) {
  const depth = new Map(), cols = [];
  for (const part of parts) {
    const needs = (part.needs || []).filter(id => depth.has(id));
    const d = needs.length ? 1 + Math.max(...needs.map(id => depth.get(id))) : 0;
    depth.set(part.id, d);
    (cols[d] ||= []).push(part);
  }
  for (let d = 1; d < cols.length; d++) {
    const place = part => { const at = (part.needs || []).map(id => cols[d - 1].findIndex(p => p.id === id)).filter(n => n >= 0); return at.reduce((a, b) => a + b, 0) / (at.length || 1); };
    cols[d].sort((a, b) => place(a) - place(b));
  }
  return cols;
}

const curve = (x1, y1, x2, y2) => { const bend = Math.max(36, Math.abs(x2 - x1) * .5); return `M${x1} ${y1}C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`; };
const last = (parts, part) => !parts.some(other => other.needs?.includes(part.id)); // nothing else waits for it

/** Side by side on a wide screen: question, parts, answer. */
function wideLayout(parts, width, room) {
  const cols = columns(parts), tallest = Math.max(1, ...cols.map(col => col.length));
  const [askW, cardW, gapX, answerW] = [[280, 330, 110, 330], [280, 330, 110, 330], [240, 310, 70, 310]][cols.length] || [205, 262, 48, 262];
  const gapY = tallest > 3 ? 24 : 36, full = askW + cols.length * (cardW + gapX) + gapX + answerW, fit = clamp(.5, width / full, 1.3);
  const cardH = clamp(132, (room / fit - gapY * (tallest - 1)) / tallest, cols.length > 2 ? 290 : 240);
  const boxes = { question: { w: askW, h: 210 }, answer: { w: answerW, h: 300 } };
  const total = Math.max(tallest * cardH + (tallest - 1) * gapY, 300), mid = total / 2;
  Object.assign(boxes.question, { x: 0, y: mid - 105 });
  let x = askW + gapX;
  for (const col of cols) {
    // The first column is centred. A later card stands level with the work it waits for, so wires to the answer stay clear.
    const colH = col.length * cardH + (col.length - 1) * gapY;
    let free = -Infinity;
    col.forEach((part, n) => {
      const needs = (part.needs || []).map(id => boxes[id]).filter(Boolean);
      const wish = needs.length ? needs.reduce((sum, b) => sum + b.y, 0) / needs.length : mid - colH / 2 + n * (cardH + gapY);
      const y = Math.min(Math.max(wish, free), total - cardH - (col.length - 1 - n) * (cardH + gapY));
      boxes[part.id] = { x, y, w: cardW, h: cardH };
      free = y + cardH + gapY;
    });
    x += cardW + gapX;
  }
  Object.assign(boxes.answer, { x, y: mid - 150 });
  const out = b => [b.x + b.w, b.y + b.h / 2], into = b => [b.x, b.y + b.h / 2], wires = [];
  for (const part of parts) {
    const needs = (part.needs || []).filter(id => boxes[id]);
    for (const from of needs.length ? needs : ["question"]) wires.push({ d: curve(...out(boxes[from]), ...into(boxes[part.id])), from, part });
    if (last(parts, part)) {
      const [fx, fy] = out(boxes[part.id]), turn = boxes.answer.x - gapX;
      wires.push({ d: fx < turn ? `M${fx} ${fy}H${turn}` + curve(turn, fy, ...into(boxes.answer)).replace(/^M\S+ [^C]+/, "") : curve(fx, fy, ...into(boxes.answer)), from: part.id, part, end: true });
    }
  }
  if (!parts.length) wires.push({ d: curve(...out(boxes.question), ...into(boxes.answer)), from: "question", end: true });
  return { boxes, wires, w: x + answerW, h: total };
}

/** One below the other on a phone: work arrives along the left edge and leaves along the right edge. */
function tallLayout(parts, width) {
  const big = Math.max(1, parseFloat(getComputedStyle(document.documentElement).fontSize) / 16); // cards grow with the text size people set
  const askH = 104 * big, partH = 158 * big;
  const boxes = { question: { x: 0, y: 0, w: width, h: askH } }, wires = [], cols = columns(parts).flat(), side = 30;
  let y = askH + 34;
  for (const part of cols) { boxes[part.id] = { x: side, y, w: width - 2 * side, h: partH }; y += partH + 20; }
  y += 14;
  boxes.answer = { x: 0, y, w: width, h: 190 * big };
  const r = 12, step = Math.min(5, 15 / Math.max(1, cols.length));
  cols.forEach((part, n) => {
    const b = boxes[part.id], rail = 6 + n * step, needs = (part.needs || []).filter(id => boxes[id]);
    if (needs.length) for (const from of needs) {
      const f = boxes[from];
      wires.push({ from, part, d: `M${side} ${f.y + f.h - 24}H${rail + r}Q${rail} ${f.y + f.h - 24} ${rail} ${f.y + f.h - 24 + r}V${b.y + 30 - r}Q${rail} ${b.y + 30} ${rail + r} ${b.y + 30}H${side}` });
    } else wires.push({ from: "question", part, d: `M${rail} ${askH}V${b.y + 30 - r}Q${rail} ${b.y + 30} ${rail + r} ${b.y + 30}H${side}` });
    const back = width - 6 - (cols.length - 1 - n) * step, at = b.y + b.h - 30;
    if (last(parts, part)) wires.push({ from: part.id, part, end: true, d: `M${width - side} ${at}H${back - r}Q${back} ${at} ${back} ${at + r}V${boxes.answer.y}` });
  });
  return { boxes, wires, w: width, h: y + 190 * big };
}

// The full canvas ----------------------------------------------------------------------

const handles = () => [0, 1, 2, 3].map(() => h("i", { class: "handle" }));
const pointer = () => svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("path", { d: "M1 1l5.500 14 2.300-6.200L15 6.500z" }));

/** Markdown signs are noise at this size. */
const plainText = text => text.replace(/```\w*\n?/g, "").replace(/^\s*\|?[\s:|-]*-{3}[\s:|-]*$\n?/gm, "").replace(/^\s*\|(.*)\|\s*$/gm, (_, row) => row.split("|").map(cell => cell.trim()).join("   ")).replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/gm, "$1$2").replace(/^#{1,6} /gm, "").replace(/\*\*|`/g, "").replace(/^(\s*)[-*] /gm, "$1• ").replace(/\n{3,}/g, "\n\n");

/**
 * One question on the canvas. show() takes the stop and how far its answer is, write() adds live text to a part.
 * `still` is for the sign-in page: nothing to click and no zoom buttons.
 */
export function board({ onPart = () => {}, onAnswer = () => {}, still = false } = {}) {
  const wires = svg("svg", { "aria-hidden": "true", class: "wires" }), world = h("div", { class: "world" }, wires);
  const percent = h("button", { type: "button", class: "percent", title: "Fit everything on screen", "aria-label": "Fit everything on screen", onclick: () => { free = false; place(); } }, "100%");
  const zoomer = h("div", { class: "zoomer" }, h("button", { type: "button", "aria-label": "Zoom out", onclick: () => zoom(1 / 1.2) }, icon("minus")), percent, h("button", { type: "button", "aria-label": "Zoom in", onclick: () => zoom(1.2) }, icon("plus")));
  const el = h("section", { class: still ? "board still" : "board", "aria-label": "How the work is shared" }, world, !still && zoomer);
  const nodes = new Map(), words = new Map();
  let stop = null, answer = { status: "waiting", text: "" }, view = { x: 0, y: 0, k: 1 }, free = false, size = { w: 1, h: 1 }, narrow = false, drawn = "";

  function node(id, kind) {
    let n = nodes.get(id);
    if (!n) {
      const title = h("b", {}), about = h("span", { class: "about" }), text = h("div", { class: "words" }, h("p", {})), tag = h("span", { class: "tag" }, pointer(), h("em", {}));
      const button = h("button", { type: "button", class: "node " + kind }, h("span", { class: "head" }, title, h("span", { class: "tickbox" }, icon("tick"))), about, text, handles(), tag);
      n = { button, title, about, text: text.firstChild, tag: tag.lastChild };
      nodes.set(id, n);
      world.append(button);
    }
    return n;
  }

  function set(n, { cls, title, about, text, tag, code, disabled, label, click }) {
    if (n.button.className !== cls) n.button.className = cls;
    if (n.title.textContent !== title) n.title.textContent = title;
    if (n.about.textContent !== about) n.about.textContent = about;
    if (n.text.textContent !== text) n.text.textContent = text;
    if (n.tag.textContent !== tag) n.tag.textContent = tag;
    n.text.classList.toggle("code", !!code);
    n.button.disabled = !!disabled || still;
    n.button.onclick = click;
    n.button.setAttribute("aria-label", label);
  }

  const settled = part => part.status === "done" || part.status === "failed" || part.status === "skipped";

  function paintPart(part) {
    const n = node(part.id, "part"), busy = ACTIVE.includes(part.status), live = words.get(part.id) || "";
    const source = part.status === "done" ? part.output || live : live;
    const text = busy ? plainText(source.slice(-900)) : plainText(source.slice(0, 900));
    const about = describe(part, stop.parts);
    set(n, { cls: `node part ${part.colour} ${part.status}${busy && text ? " typing" : ""}${warning(part) ? " warned" : ""}`, title: part.title, about,
      text: text || (part.status === "failed" ? part.note || "" : ""), code: source.includes("```"),
      tag: { working: part.model || "Starting", checking: "Second model is checking", fixing: "Fixing the problems" }[part.status] || "",
      disabled: !(part.output || part.note), label: `${part.title}. ${about}`, click: () => onPart(part) });
  }

  function paint() {
    if (!stop) return;
    const parts = stop.parts, ready = parts.filter(p => p.status === "done").length;
    for (const [id, n] of nodes) if (!["question", "answer"].includes(id) && !parts.some(p => p.id === id)) { n.button.remove(); nodes.delete(id); }
    set(node("question", "asked"), { cls: "node asked", title: stop.heading || "You asked", about: "", text: stop.question?.content || stop.label || "", tag: "", disabled: true, label: "Your question" });
    parts.forEach(paintPart);
    const busy = answer.status === "working";
    set(node("answer", "result"), { cls: `node result ${answer.status}${busy && answer.text ? " typing" : ""}`, title: "Answer",
      about: answer.status === "done" ? "Everything in one piece" : busy ? "Putting the parts together" : answer.status === "failed" ? "Not finished" : `${ready} of ${parts.length} parts are ready`,
      text: answer.text ? plainText(busy ? answer.text.slice(-1200) : answer.text.slice(0, 1200)) : "", tag: busy ? "Combining" : "",
      disabled: !answer.text, label: "Read the answer", click: onAnswer });
    place();
  }

  function wirePaths(wire) {
    const { part, from, end } = wire, source = from === "question" ? { status: "done" } : stop.parts.find(p => p.id === from);
    const colour = from === "question" ? part?.colour : source.colour;
    const sent = source.status === "done", flowing = end ? sent && answer.status === "working" : sent && part && ACTIVE.includes(part.status);
    const reached = end ? sent : sent && part && part.status !== "waiting" && part.status !== "skipped";
    return [svg("path", { d: wire.d, class: reached ? `wire ${colour}` : "wire" }), flowing && svg("path", { d: wire.d, class: `flow ${colour}` })].filter(Boolean);
  }

  function place() {
    const width = el.clientWidth, height = still ? el.clientHeight : el.parentElement?.clientHeight || el.clientHeight;
    if (!width || !stop) return;
    const room = Math.max(320, height - (still ? 60 : 150));
    // Side by side only where it can be read. Otherwise the cards stand below each other, as on a phone.
    let layout = width >= 700 && wideLayout(stop.parts, width - (still ? 80 : 68), room);
    const large = parseFloat(getComputedStyle(document.documentElement).fontSize) > 20;
    narrow = !still && (!layout || large || Math.min((width - 68) / layout.w, room / layout.h) < .72);
    if (narrow) layout = tallLayout(stop.parts, Math.min(width - 32, 640));
    el.classList.toggle("narrow", narrow);
    size = { w: layout.w, h: layout.h };
    for (const [id, n] of nodes) {
      const box = layout.boxes[id];
      if (!box) continue;
      Object.assign(n.button.style, { left: box.x + "px", top: box.y + "px", width: box.w + "px", height: box.h + "px" });
    }
    wires.setAttribute("width", size.w);
    wires.setAttribute("height", size.h);
    const key = JSON.stringify([layout.wires.map(w => w.d), stop.parts.map(p => p.status), answer.status]);
    if (key !== drawn) { drawn = key; wires.replaceChildren(...layout.wires.flatMap(wirePaths)); }
    if (narrow) {
      world.style.transform = "";
      world.style.width = size.w + "px";
      world.style.height = size.h + "px";
      return;
    }
    world.style.width = world.style.height = "";
    if (!free) {
      const side = still ? 40 : 34, k = clamp(.5, Math.min((width - 2 * side) / size.w, room / size.h), 1.3);
      view = { k, x: Math.max(24, (width - size.w * k) / 2), y: Math.max(28, (height - (still ? 0 : 78) - size.h * k) / 2) };
    }
    move();
  }

  function move() {
    world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
    el.style.backgroundPosition = `${view.x}px ${view.y}px`;
    el.style.backgroundSize = `${24 * view.k}px ${24 * view.k}px`;
    percent.textContent = Math.round(view.k * 100) + "%";
  }

  function zoom(by, x = el.clientWidth / 2, y = el.clientHeight / 2) {
    if (narrow) return;
    const k = clamp(.3, view.k * by, 2.2), real = k / view.k;
    view = { k, x: x - (x - view.x) * real, y: y - (y - view.y) * real };
    free = true;
    move();
  }

  if (!still) {
    el.addEventListener("wheel", event => {
      if (narrow) return;
      event.preventDefault();
      const box = el.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) return zoom(Math.exp(-event.deltaY * .01), event.clientX - box.left, event.clientY - box.top);
      view.x -= event.shiftKey ? event.deltaY : event.deltaX;
      view.y -= event.shiftKey ? 0 : event.deltaY;
      free = true;
      move();
    }, { passive: false });
    let held = null, dragged = false;
    el.addEventListener("pointerdown", event => {
      if (narrow || event.button || event.target.closest(".zoomer")) return;
      held = { x: event.clientX - view.x, y: event.clientY - view.y, from: [event.clientX, event.clientY], moved: false };
    });
    el.addEventListener("pointermove", event => {
      if (!held) return;
      if (!held.moved) { // a few pixels are still a click on a card
        if (Math.hypot(event.clientX - held.from[0], event.clientY - held.from[1]) < 6) return;
        held.moved = dragged = true;
        el.setPointerCapture(event.pointerId);
        el.classList.add("held");
      }
      view.x = event.clientX - held.x;
      view.y = event.clientY - held.y;
      free = true;
      move();
    });
    el.addEventListener("click", event => { if (dragged) { event.stopPropagation(); event.preventDefault(); dragged = false; } }, true);
    const release = () => { held = null; el.classList.remove("held"); setTimeout(() => { dragged = false; }); };
    el.addEventListener("pointerup", release);
    el.addEventListener("pointercancel", release);
  }
  new ResizeObserver(() => place()).observe(el);

  return {
    el,
    show(next, state) {
      if (next !== stop) { words.clear(); free = false; for (const n of nodes.values()) n.button.remove(); nodes.clear(); }
      stop = next;
      if (state) answer = { ...answer, ...state };
      paint();
    },
    /** Live text of one part. `fresh` starts over, for example when another model takes the part. */
    write(id, text, fresh) {
      words.set(id, (fresh ? "" : words.get(id) || "") + text);
      const part = stop?.parts.find(p => p.id === id);
      if (part && !settled(part)) paintPart(part);
    },
    answer(state) {
      const was = answer.status;
      answer = { ...answer, ...state };
      if (!stop) return;
      paint();
      return was;
    },
  };
}

// The trail of questions -----------------------------------------------------------------

/** Every question of a chat as a linked card. Also shows how far the welcome questions are. */
export function trail({ onStop = () => {}, onLast = () => {} } = {}) {
  const list = h("ol", {}), el = h("nav", { class: "trail", "aria-label": "Questions in this chat" }, list);
  return {
    el,
    show({ stops, current, last: end }) {
      const item = (label, here, disabled, go, cls = "") => h("li", { class: cls }, h("button", { type: "button", disabled, title: label || null, "aria-label": label || "A later question", "aria-current": here ? "true" : null, onclick: go },
        h("span", {}, label), here && handles()));
      const items = stops.map((stop, n) => item(stop.label, n === current, !!stop.disabled, () => onStop(n), stop.label ? "" : "empty"));
      if (end) items.push(item(end.label, current === stops.length, !end.enabled, onLast, "last"));
      list.replaceChildren(...items);
      const here = list.querySelector("[aria-current]");
      if (here) requestAnimationFrame(() => el.scrollTo({ left: here.parentElement.offsetLeft - el.clientWidth / 2 + here.clientWidth / 2, behavior: calm.matches ? "instant" : "smooth" }));
    },
  };
}

// The thumbnail --------------------------------------------------------------------------

/** A small picture of a chat: each question, the models that worked on it, and the answers. */
export function thumbnail(stops) {
  const W = 300, H = 104, shown = stops.slice(-3), cols = [];
  for (const stop of shown) {
    cols.push([{ cls: "q" }]);
    cols.push(stop.parts.length ? stop.parts.slice(0, 5).map(p => ({ cls: p.colour + (p.status === "done" ? "" : " off") })) : [{ cls: stop.status === "done" ? "plain" : "plain off" }]);
  }
  if (shown.at(-1)?.parts.length) cols.push([{ cls: "q" }]);
  const gap = Math.min(62, (W - 116) / Math.max(1, cols.length - 1)), left = (W - gap * (cols.length - 1)) / 2, w = Math.min(34, gap - 16);
  const back = [], front = [];
  cols.forEach((col, c) => {
    const x = left + c * gap, h1 = Math.min(18, (H - 20) / col.length - 5), step = h1 + 6;
    col.forEach((box, n) => { box.x = x; box.y = H / 2 + (n - (col.length - 1) / 2) * step; front.push(svg("rect", { x: x - w / 2, y: box.y - h1 / 2, width: w, height: h1, rx: 2, class: box.cls })); });
    for (const from of cols[c - 1] || []) for (const to of col) back.push(svg("path", { d: curve(from.x + w / 2, from.y, to.x - w / 2, to.y).replace(/C\S+ \S+ \S+ /, m => m), class: from.cls === "q" ? to.cls : from.cls }));
  });
  return svg("svg", { class: "thumb", viewBox: `0 0 ${W} ${H}`, "aria-hidden": "true" }, ...back, ...front);
}
