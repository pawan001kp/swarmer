// The map. A chat is one continuous line: every question is a station, and the stretch after it is its answer.
// When several models share the work, the line splits into one coloured line per part and they meet again at the
// next station. The map has two shapes, folded (a slim strip) and open (one labelled lane per part), and every
// position is a blend between the two, so opening it is the same drawing pulled apart.
import { calm, h, icon, svg } from "./dom.js";

// Lines ------------------------------------------------------------------------

export const ROLE_COLOUR = { coder: "violet", thinker: "blue", writer: "green", document: "brown", research: "red", easy: "pink" };
const COLOURS = Object.values(ROLE_COLOUR);

/** Every part of a question gets its own colour. Its kind of work picks the colour, unless another part has it. */
export function colourParts(parts) {
  const taken = new Set();
  for (const part of parts) {
    const wish = ROLE_COLOUR[part.role];
    part.colour = wish && !taken.has(wish) ? wish : COLOURS.find(c => !taken.has(c)) || COLOURS[taken.size % COLOURS.length];
    taken.add(part.colour);
  }
  return parts;
}

const ACTIVE = ["working", "checking", "fixing"];

/** What the reader should know about a finished part, in two words. The server puts the full story in its note. */
export function warning(part) {
  const note = part.status === "done" && part.note || "";
  const found = [[/cut off/i, "cut off"], [/not checked/i, "not checked"], [/not fixed|something is wrong/i, "has problems"]].filter(([sign]) => sign.test(note));
  return found.map(([, words]) => words).join(", ");
}

/** Does a second model read this part? Known once it's done, otherwise a good guess. */
function isChecked(part) {
  if (part.status === "done") return /read it|not checked|problem|something is wrong/i.test(part.note || "");
  return part.role === "coder" || part.status === "checking" || part.status === "fixing";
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
  return { working: `${by} is working`, checking: `${by}, being checked`, fixing: `${by}, being fixed`, done: [by, warning(part)].filter(Boolean).join(", ") }[part.status];
}

// Geometry -----------------------------------------------------------------------

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (low, x, high) => Math.max(low, Math.min(high, x));

/** A path through the points with rounded corners. */
function rounded(points, radius) {
  let d = `M${points[0]}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [before, corner, after] = [points[i - 1], points[i], points[i + 1]];
    const towards = to => {
      const dx = to[0] - corner[0], dy = to[1] - corner[1], length = Math.hypot(dx, dy) || 1, r = Math.min(radius, length / 2);
      return [corner[0] + dx / length * r, corner[1] + dy / length * r];
    };
    d += `L${towards(before)}Q${corner} ${towards(after)}`;
  }
  return d + `L${points.at(-1)}`;
}

/** Order the lanes so that a part comes right after the part it waits for, and count how deep each one waits. */
function arrange(parts) {
  const depth = new Map(), order = [];
  for (const part of parts) {
    const needs = (part.needs || []).filter(id => depth.has(id));
    let at = order.length;
    if (needs.length) {
      const last = Math.max(...needs.map(id => order.findIndex(p => p.id === id)));
      at = last + 1;
      while (order[at] && depth.get(order[at].id) > depth.get(order[last].id)) at++;
    }
    depth.set(part.id, needs.length ? 1 + Math.max(...needs.map(id => depth.get(id))) : 0);
    order.splice(at, 0, part);
  }
  return { order, depth };
}

/** Where everything goes. `open` runs from 0 (folded) to 1 (open) and only affects the current stop. */
function geometry(stops, { width, open = 0, current = -1, pad, stopWidth, endRoom = 118, y = 20 }) {
  const narrow = width < 700;
  pad ??= narrow ? 20 : 34;
  const folded = stopWidth ?? Math.max(narrow ? 152 : 176, (width - 2 * pad - endRoom) / Math.max(1, stops.length));
  const headroom = narrow ? 56 : 38;
  // Few parts on a tall screen get more room. Many parts on a small one still fit.
  const most = Math.max(1, stops[current]?.parts.length || 1), room = innerHeight * (narrow ? .4 : .44) / most;
  const pitch = clamp(narrow ? 67 : 48, room, narrow ? 72 : 76);
  const y0 = lerp(y, headroom, open);
  let x = pad, bottom = y0;

  const drawn = stops.map((stop, index) => {
    const o = index === current ? open : 0;
    const from = x, to = x + lerp(folded, width - 2 * pad, o);
    x = to;
    const parts = stop.parts.length ? stop.parts : [{ id: "direct", colour: "trunk", status: stop.status, direct: true }];
    const { order, depth } = arrange(parts), n = order.length, deepest = Math.max(...depth.values());
    const gap = lerp(0, narrow ? 9 : 12, o), slope = lerp(1, narrow ? 0 : 1, o), lead = 14 * (1 - o);
    const lanes = [], byId = new Map();

    order.forEach((part, row) => {
      const laneY = lerp(y0 + (row - (n - 1) / 2) * 6, y0 + row * pitch, o);
      const run = other => Math.abs(laneY - other) * slope;
      const needs = (part.needs || []).map(id => byId.get(id)).filter(Boolean).sort((a, b) => a.row - b.row);
      const lane = { part, row, y: laneY, links: [] };
      if (needs.length) {
        const parent = needs.at(-1);
        const siblings = lanes.filter(other => other.parent === parent).length;
        const column = narrow ? parent.labelX + 16 : lerp(from, to, depth.get(part.id) / (deepest + 1));
        const branch = Math.max(parent.labelX + 4, lerp(lerp(from, to, .45), column, o) - siblings * gap);
        lane.parent = parent;
        lane.entry = [[branch, parent.y], [branch + run(parent.y), laneY]];
        lane.links = needs.slice(0, -1).map((need, k) => [[branch - gap * (k + 1), need.y], [branch - gap * (k + 1) + run(need.y), laneY], [branch + run(need.y) + 16, laneY]]);
        if (!narrow) for (const need of needs) need.limit = Math.min(need.limit, branch - 6);
      } else {
        const start = from + (n - 1 - row) * gap;
        lane.entry = [[start, y0], [start + lead, y0], [start + lead + run(y0), laneY]];
      }
      const end = to - (n - 1 - row) * gap;
      lane.exit = [[end - lead - run(y0), laneY], [end - lead, y0], [end, y0]];
      lane.labelX = lane.entry.at(-1)[0] + 12;
      lane.limit = lane.exit[0][0] - 4;
      byId.set(part.id, lane);
      lanes.push(lane);
      if (o) bottom = Math.max(bottom, laneY);
    });
    for (const lane of lanes) {
      const checked = isChecked(lane.part);
      lane.written = lane.part.direct ? lane.limit : lerp(lane.labelX, lane.limit, checked ? .62 : .78);
      lane.checked = checked ? lerp(lane.labelX, lane.limit, .86) : null;
    }
    return { stop, index, from, to, lanes, o, hub: (n - 1) * gap };
  });
  return { drawn, y0, bottom, end: x, narrow, headroom, total: x + (open > .5 ? pad : endRoom), pad };
}

// Drawing ---------------------------------------------------------------------------

function drawLane(lane, o) {
  const { part, entry, exit, y } = lane, radius = 16, width = part.direct ? 6 : lerp(4, 7, o);
  const line = (points, cls) => svg("path", { d: rounded(points, radius), class: cls, "stroke-width": width });
  const back = [line([...entry, ...exit], "bed"), ...lane.links.map(points => line(points, "bed"))];
  const front = [], colour = part.colour;
  const reach = { working: lane.labelX, planning: lane.labelX, checking: lane.written, fixing: lane.written, failed: lane.written }[part.status];
  if (part.status === "done") front.push(line([...entry, ...exit], colour));
  else if (reach) front.push(line([...entry, [reach, y]], colour));
  if (!["waiting", "skipped"].includes(part.status)) front.push(...lane.links.map(points => line(points, colour)));

  if (ACTIVE.includes(part.status) || part.status === "planning") {
    const to = part.status === "working" || part.status === "planning" ? lane.written : lane.checked ?? lane.limit;
    front.push(line([[reach, y], [to, y]], `${colour} moving`));
  }
  if (part.status === "failed") front.push(svg("path", { d: `M${lane.written} ${y - 8}v16`, class: "buffer", "stroke-width": 5 }));
  if (o > .5 && !part.direct) {
    for (const x of [part.status === "failed" ? null : lane.written, lane.checked]) {
      if (x) front.push(svg("circle", { cx: x, cy: y, r: 5, class: "stopmark" }));
    }
  }
  return { back, front };
}

function drawStation(x, y, { left = 0, right = 0, r = 8, cls = "" }) {
  return svg("rect", { x: x - left - r, y: y - r, width: left + right + 2 * r, height: 2 * r, rx: r, class: `station ${cls}` });
}

function drawStops(canvas, geo, { current = -1, r = 8, unfinished = false } = {}) {
  const back = [], front = [], stations = [];
  geo.drawn.forEach(({ stop, from, lanes, o, hub, index }) => {
    for (const lane of lanes) {
      const drawing = drawLane(lane, o);
      back.push(...drawing.back);
      front.push(...drawing.front);
    }
    const previous = geo.drawn[index - 1];
    stations.push(drawStation(from, geo.y0, { left: previous?.hub || 0, right: hub, r, cls: index === current ? "here" : stop.disabled ? "off" : "" }));
  });
  stations.push(drawStation(geo.end, geo.y0, { left: geo.drawn.at(-1)?.hub || 0, r, cls: (current === geo.drawn.length ? "here " : "") + (unfinished ? "off" : "") }));
  canvas.replaceChildren(...back, ...front, ...stations);
}

/** The small picture of a whole chat in the list of chats. Long chats show their latest part. */
export function tinyMap(stops, width) {
  const canvas = svg("svg", { class: "tiny", "aria-hidden": "true", width, height: 32, viewBox: `0 0 ${width} 32` });
  const shown = stops.slice(-Math.max(1, Math.floor((width - 16) / 44)));
  const geo = geometry(shown, { width, pad: 8, stopWidth: Math.min(96, (width - 16) / shown.length), endRoom: 8, y: 16 });
  drawStops(canvas, geo, { r: 5, unfinished: stops.at(-1)?.status !== "done" });
  if (shown.length < stops.length) canvas.prepend(svg("path", { d: "M0 16H8", class: "trunk", "stroke-width": 6 }));
  return canvas;
}

/** The map of one chat. Call show() with new data, setOpen() to fold or unfold it. `bare` leaves out the names. */
export function journeyMap({ onStop, onPart, onLast }) {
  const canvas = svg("svg", { "aria-hidden": "true" });
  const buttons = h("div", {}), sizer = h("div", { class: "canvas" }, canvas, buttons);
  const el = h("nav", { class: "map", "aria-label": "Questions in this chat" }, sizer);
  let state = { stops: [], current: 0, last: null, part: null, bare: false }, open = 0, goal = 0, frame = 0, stations = [], lanes = [];

  function build() {
    const focused = buttons.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    stations = state.stops.map((stop, n) => h("button", { type: "button", class: "stop", "data-key": "s" + n, title: stop.label, disabled: !!stop.disabled,
      "aria-current": n === state.current ? "true" : null, onclick: () => onStop(n) }, h("span", {}, stop.label)));
    if (state.last) stations.push(h("button", { type: "button", class: "stop last", "data-key": "last", disabled: !state.last.enabled,
      "aria-current": state.current === state.stops.length ? "true" : null, onclick: onLast }, h("span", {}, state.last.label)));
    const parts = state.stops[state.current]?.parts || [];
    lanes = parts.map(part => ({ part, button: h("button", { type: "button", class: `lane ${part.colour}`, "data-key": "p" + part.id,
      disabled: !(part.output || part.note), "aria-current": part.id === state.part ? "true" : null, onclick: () => onPart(part) },
      h("b", {}, part.title), h("span", {}, describe(part, parts))) }));
    buttons.replaceChildren(...stations, ...lanes.map(lane => lane.button));
    if (focused) buttons.querySelector(`[data-key="${focused}"]`)?.focus({ preventScroll: true });
  }

  function draw() {
    const width = el.clientWidth;
    if (!width || !state.stops.length) return;
    const geo = geometry(state.stops, { width, open, current: state.current });
    const stopY = geo.y0 - 20, height = lerp(state.bare ? 46 : 92, geo.bottom + 24, open);
    sizer.style.width = Math.max(width, geo.total) + "px";
    el.style.height = height + "px";
    canvas.setAttribute("width", Math.max(width, geo.total));
    canvas.setAttribute("height", height);
    drawStops(canvas, geo, { current: state.current, unfinished: !state.last?.enabled });

    el.classList.toggle("bare", state.bare);
    stations.forEach((button, n) => {
      const spot = geo.drawn[n], x = spot ? spot.from : geo.end;
      button.style.left = x - 14 + "px";
      button.style.top = stopY + "px";
      button.style.width = (spot ? spot.to - spot.from - 4 : 116) + "px";
      button.style.opacity = 1 - open;
      button.style.visibility = open > .6 ? "hidden" : "";
    });
    const placed = geo.drawn[state.current]?.lanes || [];
    for (const { part, button } of lanes) {
      const spot = placed.find(lane => lane.part.id === part.id);
      button.style.left = spot.labelX - 4 + "px";
      button.style.top = spot.y - geo.headroom + "px";
      button.style.height = geo.headroom + 10 + "px";
      button.style.width = Math.max(44, spot.limit - spot.labelX) + "px";
      button.style.opacity = open;
      button.style.visibility = open < .4 ? "hidden" : "";
    }
    return geo;
  }

  /** Keep the current station in view: at the left edge when open, comfortably inside when folded. */
  function follow(geo, smooth) {
    if (!geo) return;
    const x = geo.drawn[state.current]?.from ?? geo.end;
    const left = lerp(x - el.clientWidth * (geo.narrow ? .22 : .4), x - geo.pad, open);
    el.scrollTo({ left, behavior: smooth && !calm.matches ? "smooth" : "instant" });
  }

  function animate() {
    cancelAnimationFrame(frame);
    if (calm.matches || !el.isConnected) { open = goal; return follow(draw()); }
    const from = open, begun = performance.now(), length = 520;
    const step = now => {
      const t = clamp(0, (now - begun) / length, 1), eased = 1 - (1 - t) ** 4;
      open = lerp(from, goal, eased);
      follow(draw());
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  }

  el.addEventListener("keydown", event => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    const list = [...buttons.children].filter(b => b.style.visibility !== "hidden" && !b.disabled), at = list.indexOf(document.activeElement);
    if (!move || at < 0) return;
    event.preventDefault();
    list[at + move]?.focus();
  });
  new ResizeObserver(() => follow(draw())).observe(el);

  return {
    el,
    get open() { return goal === 1; },
    show(next) { const moved = next.current !== undefined && next.current !== state.current; state = { ...state, ...next }; build(); follow(draw(), moved); },
    setOpen(yes, { now = false } = {}) {
      const canOpen = yes && state.stops[state.current]?.parts.length > 0;
      goal = canOpen ? 1 : 0;
      if (now) { open = goal; follow(draw()); } else if (open !== goal) animate();
    },
  };
}
