// The frame around every page: a slim top bar, whatever the page pins under it, and the scrolling sheet.
import { h, icon, session, svg } from "./dom.js";

export const $app = document.getElementById("app");

/** Counts page changes. Slow work checks it, so an old page never draws over a new one. */
export const visit = { now: 0 };

/** A bee. Its two stripes cut the body into an S. */
const BEE = {
  wings: ["M15.800 27.500C8.500 29.500 2.500 25 2.600 18.800 2.700 13.600 8.700 11.800 12.600 15.800c2.700 2.800 3.600 7 3.200 11.700Z", "M48.200 27.500c7.300 2 13.300-2.500 13.200-8.700-.1-5.200-6.100-7-10-3-2.700 2.800-3.600 7-3.200 11.700Z"],
  feelers: ["M27 15.500C26.500 11.500 24.500 8.500 21.500 7M37 15.500c.5-4 2.500-7 5.500-8.500"],
  body: ["M32 14c7.300 0 12.900 4.700 13.900 11.300H30.200a3.200 3.200 0 0 0 0 6.400H46V46c0 8.300-5.700 14.500-14 14.500-7.200 0-12.700-4.600-13.800-11.300h15.600a3.200 3.200 0 0 0 0-6.400H18V28.500C18 20.200 23.700 14 32 14Z"],
};
export function mark(word = true) {
  return h("span", { class: "mark" }, svg("svg", { viewBox: "1 5 62 57", "aria-hidden": "true" },
    ...Object.entries(BEE).flatMap(([part, shapes]) => shapes.map(d => svg("path", { d, class: part })))), word && h("span", {}, "Swarmer"));
}

/**
 * Put a page on screen. `band` stays at the top, `sheet` scrolls below it, `dock` floats at the bottom.
 * `tools` are extra buttons for the top right corner. Returns the scrolling element.
 */
export function page({ title = "", heading = title, home = true, tools = [], band = null, sheet = null, dock = null, kind = "" }) {
  document.title = title ? `${title} - Swarmer` : "Swarmer";
  const back = h("a", { class: "home", href: "#/", "aria-label": home === "back" ? "All chats" : "Swarmer, start page" }, home === "back" && icon("back"), mark());
  const scroll = h("main", { class: "sheet" }, sheet);
  const link = (href, picture, name) => h("a", { class: "tool nav-link", href, "aria-label": name, "aria-current": location.hash.startsWith(href) ? "page" : null }, icon(picture), h("span", {}, name));
  document.documentElement.classList.remove("d-busy"); // the dot on the data line moves only while an answer is on its way
  $app.className = kind;
  $app.replaceChildren(
    h("header", { class: "band" },
      h("div", { class: "top" }, home ? back : mark(), h("h1", { class: heading ? null : "silent" }, h("span", {}, heading || title || "Start page")), tools,
        session.me && home && [link("#/usage", "gauge", "Usage"), link("#/settings", "settings", "Settings")]),
      band),
    scroll, ...(dock ? [dock] : []));
  return scroll;
}

export function problemPage(error, retry) {
  page({ title: "Something went wrong", sheet: h("div", { class: "text" }, h("h2", {}, "This page couldn't be opened"), h("p", {}, error.message), h("p", { class: "buttons" }, h("button", { class: "btn", onclick: retry }, "Try again"), h("a", { class: "btn plain", href: "#/" }, "Go to the start page"))) });
}
