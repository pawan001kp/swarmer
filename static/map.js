// The live map. The question is the first stop, every part is its own line, and they meet again at the answer.
"use strict";
const SVG = "http://www.w3.org/2000/svg";
const STATES = { waiting: "Waiting", working: "Working", checking: "Being checked", fixing: "Being fixed", done: "Done", failed: "Not finished" };
const CHEVRON = "M9 5l7 7-7 7";

function svg(tag, attrs, ...kids) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
const glyph = (d, cls) => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: cls }, svg("path", { d }));

function lineMap(tasks, { finished = false } = {}) {
  const GAP = 15, X0 = 9, gutter = X0 + (tasks.length - 1) * GAP + 26;
  const canvas = svg("svg", { "aria-hidden": "true" });
  const top = h("div", { class: "halt edge" }, `Split into ${tasks.length} ${tasks.length === 1 ? "part" : "parts"}`);
  const bottom = h("div", { class: "halt edge" }, "Combined into one answer");
  const rows = tasks.map(task => {
    const state = h("span", { class: "state" }), result = h("div", { class: "result", hidden: true });
    const button = h("button", { type: "button", "aria-expanded": "false", onclick: () => {
      const open = result.hidden;
      if (open && !result.childNodes.length) fill(task, result);
      result.hidden = !open; button.setAttribute("aria-expanded", String(open)); draw();
    } }, h("span", { class: "name" }, task.title), state, glyph(CHEVRON, "chev"));
    return { task, el: h("div", { class: "halt" }, button, result), button, state, result };
  });
  const el = h("div", { class: "map" }, canvas, top, rows.map(r => r.el), bottom);
  el.style.setProperty("--gut", gutter + "px");

  function fill(task, box) {
    if (task.note) box.append(h("p", { class: "note hush small" }, task.note));
    if (task.output) box.append(markdown(task.output));
  }
  function label(task) {
    const names = (task.needs || []).map(n => tasks.find(t => t.id === n)?.title).filter(Boolean);
    if (task.status === "waiting" && names.length) return `Waiting for ${names.join(" and ")}`;
const by = task.model;
    if (!by) return STATES[task.status];
    return { working: `${by} is working`, checking: `Written by ${by}, being checked`, fixing: `Written by ${by}, being fixed`, done: `Done by ${by}`, failed: "Not finished" }[task.status] || STATES[task.status];
  }
  function draw() {
    if (!el.isConnected || !el.offsetHeight) return;
    canvas.replaceChildren();
    const yTop = top.offsetTop + top.offsetHeight / 2, yEnd = bottom.offsetTop + bottom.offsetHeight / 2;
    const over = finished || tasks.every(t => t.status === "done" || t.status === "failed");
    const front = [];
    rows.forEach((row, n) => {
      const { task } = row, x = X0 + n * GAP, y = row.el.offsetTop + row.button.offsetHeight / 2, bend = 20 + n * 3;
      const enter = `M${X0} ${yTop} C${X0} ${yTop + bend} ${x} ${yTop + 4} ${x} ${yTop + bend + 8} V${y}`;
      const leave = `M${x} ${y} V${yEnd - bend - 8} C${x} ${yEnd - 4} ${X0} ${yEnd - bend} ${X0} ${yEnd}`;
      const started = task.status !== "waiting", moving = ["working", "checking", "fixing"].includes(task.status);
      canvas.append(svg("path", { d: enter, class: "bed" }), svg("path", { d: leave, class: "bed" }));
      if (started && task.status !== "failed") front.push(svg("path", { d: enter, class: `run ${task.role} ${moving ? "going" : ""}` }));
      if (task.status === "done") front.push(svg("path", { d: leave, class: `run ${task.role}` }));
      front.push(svg("circle", { cx: x, cy: y, r: 6, class: task.status === "failed" ? "lost" : started ? `lit ${task.role}` : "" }));
    });
    canvas.append(...front, svg("circle", { cx: X0, cy: yTop, r: 7, class: "end" }), svg("circle", { cx: X0, cy: yEnd, r: 7, class: over ? "end" : "end off" }));
  }
  function show(row) {
    row.state.textContent = label(row.task);
    row.button.disabled = !(row.task.output || row.task.note);
    row.button.querySelector(".chev").style.visibility = row.button.disabled ? "hidden" : "";
  }
  rows.forEach(show);
  new ResizeObserver(draw).observe(el);
  requestAnimationFrame(draw);
  return {
    el,
    update(id, changes) {
      const row = rows.find(r => r.task.id === id);
      if (!row) return;
      Object.assign(row.task, changes); show(row); draw();
    },
  };
}

// After the answer is ready the map folds to one line, and opens again on a tap.
function foldedMap(tasks, facts) {
  let map;
  const box = h("div", { hidden: true });
  const button = h("button", { type: "button", class: "folded", "aria-expanded": "false", onclick: () => {
    if (!map) { map = lineMap(tasks, { finished: true }); box.append(map.el); }
    box.hidden = !box.hidden; button.setAttribute("aria-expanded", String(!box.hidden));
  } }, h("span", { class: "dots" }, tasks.map(t => h("i", { class: t.role }))), facts);
  return h("div", {}, button, box);
}
