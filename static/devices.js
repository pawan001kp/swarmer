// Where things run: one thin line from this device to the server to the AI services, and the Devices tab in Settings.
import { ago, api, copy, h, session, touch } from "./dom.js";

const device = () => touch && Math.min(screen.width, screen.height) < 600 ? "phone" : touch ? "tablet" : "laptop";
const size = bytes => bytes == null ? "Not known" : bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.ceil(bytes / 1e3)} KB`;
const services = n => `${n} AI service${n === 1 ? "" : "s"}`;

/** Ask the server about itself, and time the trip there and back. */
async function look() {
  const from = performance.now();
  const info = await api("/server");
  return { ...info, ms: Math.max(1, Math.round(performance.now() - from)) };
}

/**
 * One calm line: this device, the server, the AI services. It asks the server once, when it's made, and never again.
 * Pass what `look` found to skip that. `dataLine.busy(true)` sends a dot along every line on the page until `busy(false)`.
 */
export function dataLine(known) {
  const name = h("span", { class: "d-name" }, "Server"), trip = h("span", { class: "d-trip" }), last = h("span", {}, "AI services");
  const point = (kind, ...label) => h("span", { class: `d-point ${kind}` }, h("i"), label);
  const wire = () => h("span", { class: "d-wire" }, h("i"));
  const line = h("div", { class: "d-line", role: "img", "aria-label": "From this device to the server to the AI services" },
    point("d-here", h("span", {}, h("span", { class: "d-this" }, "This "), h("span", { class: "d-kind" }, device()))), wire(),
    point("d-server", name, h("span", { class: "d-short" }, "Server"), trip), wire(), point("d-away", last));
  const fill = info => {
    name.textContent = info.name;
    name.title = info.name;
    trip.textContent = `${info.ms} ms`;
    last.replaceChildren(`${info.services} `, h("span", { class: "d-ai" }, "AI "), info.services === 1 ? "service" : "services");
    line.setAttribute("aria-label", `Your question goes from this ${device()} to ${info.name}, then to ${services(info.services)}. The server answers in ${info.ms} milliseconds.`);
  };
  if (known) fill(known);
  else look().then(fill, () => {});
  return line;
}

/** Only a class on the page, so it costs nothing while still. Browsers stop the movement in a hidden tab by themselves. */
dataLine.busy = on => document.documentElement.classList.toggle("d-busy", !!on);

const row = (name, about) => h("li", { class: "row" }, h("div", { class: "about" }, h("b", {}, name), h("span", { class: "soft" }, about)));
const PLACES = {
  wifi: ["On the same Wi-Fi", "For a phone or laptop at home."],
  tailscale: ["Through Tailscale", "From anywhere, on a device with Tailscale signed in to your account."],
};

function place({ kind, url, public: open }, i) {
  const [name, about] = PLACES[kind];
  const button = h("button", { type: "button", class: "btn plain", onclick: () => copy(url, button) }, "Copy address");
  return h("section", { class: "d-place" }, h("img", { class: "d-qr", src: `/api/server/qr?i=${i}`, width: 168, height: 168, alt: `QR code for ${url}` }),
    h("div", {}, h("h3", {}, name), h("p", { class: "soft" }, about), h("a", { class: "d-address", href: url }, url), button,
      open && h("p", { class: "notice" }, "The whole internet can reach this address, and the connection isn't encrypted. Read SECURITY.md.")));
}

export async function devicesTab() {
  const info = await look(), fact = (name, value) => h("div", {}, h("dt", {}, name), h("dd", {}, value));
  const found = info.addresses || [], owner = session.me?.admin;
  return [h("h2", {}, "Where your questions go"), dataLine(info),
    h("p", { class: "soft" }, "Your chats and files are kept on the server, so your phone and laptop show the same ones. Only what a model needs to answer is sent to an AI service."),
    h("h2", {}, "Server"), h("dl", { class: "d-facts" }, fact("Name", info.name), fact("Running since", ago(info.started)),
      fact("Memory used", info.memory_mb == null ? "Not known" : `${info.memory_mb} MB`), fact("Chats and files", size(info.data_bytes)),
      owner && fact("Free disk space", size(info.free_bytes))),
    h("h2", {}, "Open on another device"),
    !owner ? h("p", {}, `Use the same address as here, ${location.origin}, while that device is on the same network.`)
      : found.length ? [h("p", { class: "soft" }, "Point your phone's camera at the code, or type the address in a browser."), found.map(place)]
        : h("p", {}, "No address is known for other devices. Swarmer may be set to this computer only, be in Docker, or have no network."),
    owner && [h("h2", {}, "Setup files"), h("p", { class: "soft" }, "They're in Swarmer's setup folder. Each name says where to use it."),
      h("ul", { class: "rows" }, row("SERVER-LAPTOP-setup.sh", "Run it on the old laptop. It keeps Swarmer on with the lid closed and saves power."),
        row("SERVER-LAPTOP-update.sh", "Run it there later to get a new version from GitHub. Your chats and keys stay."),
        row("MAIN-LAPTOP-open-swarmer", "Copy it to your main laptop. It opens Swarmer in its own window: .bat for Windows, .sh for Mac and Linux."),
        row("PHONE-read-me.md", "How to put Swarmer on your phone's home screen."))]];
}
