// The frame around every page: the yellow band with the title and the map, and the white sheet below it.
import { h, icon, session, svg } from "./dom.js";

export const $app = document.getElementById("app");

/** Counts page changes. Slow work checks it, so an old page never draws over a new one. */
export const visit = { now: 0 };

export function mark(word = true) {
  const line = (d, colour) => svg("path", { d, class: colour, "stroke-width": 8 });
  const stop = cy => svg("circle", { cx: 32, cy, r: 8, class: "station" });
  return h("span", { class: "mark" }, svg("svg", { viewBox: "0 0 64 64", "aria-hidden": "true" },
    line("M32 10L14 28v8l18 18", "violet"), line("M32 10v44", "trunk"), line("M32 10l18 18v8L32 54", "blue"), stop(10), stop(54)),
    word && h("span", {}, "Swarm"));
}

/**
 * Put a page on screen. `band` goes in the yellow part, `sheet` in the white part.
 * `tools` are extra buttons for the top right corner. Returns the scrolling element.
 */
export function page({ title = "", heading = title, home = true, tools = [], band = null, sheet = null, kind = "" }) {
  document.title = title ? `${title} - Swarm` : "Swarm";
  const back = h("a", { class: "home", href: "#/", "aria-label": home === "back" ? "All chats" : "Swarm, start page" }, home === "back" && icon("back"), mark());
  const scroll = h("main", { class: "sheet" }, sheet);
  $app.className = kind;
  $app.replaceChildren(
    h("header", { class: "band" },
      h("div", { class: "top" }, home ? back : mark(), heading ? h("h1", {}, heading) : h("span", { class: "gap" }), tools,
        session.me && home && title !== "Settings" && h("a", { class: "tool settings-link", href: "#/settings", "aria-label": "Settings" }, icon("settings"), h("span", {}, "Settings"))),
      band),
    scroll);
  return scroll;
}

export function problemPage(error, retry) {
  page({ title: "Something went wrong", sheet: h("div", { class: "text" }, h("h2", {}, "This page couldn't be opened"), h("p", {}, error.message), h("p", { class: "buttons" }, h("button", { class: "btn", onclick: retry }, "Try again"), h("a", { class: "btn plain", href: "#/" }, "Go to the start page"))) });
}
