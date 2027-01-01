// Keeps two devices the same. Chats are stored on the server, so a phone and a laptop already share them; this asks
// every few seconds whether something changed elsewhere. It sends a few bytes, and nothing while the page is hidden.
import { api } from "./dom.js";
import { visit } from "./shell.js";

/** Call `changed(state)` with the server's state until the page changes. `chat` also watches one chat. */
export function watch(changed, chat = null) {
  const stamp = visit.now;
  let timer = 0, busy = false;
  const look = async () => {
    clearTimeout(timer);
    if (stamp !== visit.now) return document.removeEventListener("visibilitychange", look);
    if (document.hidden || busy) return; // coming back to the page looks at once
    busy = true;
    try { const state = await api("/sync" + (chat ? `?chat=${encodeURIComponent(chat)}` : "")); if (stamp === visit.now) changed(state); } catch {}
    busy = false;
    if (stamp === visit.now) timer = setTimeout(look, 4000);
  };
  document.addEventListener("visibilitychange", look);
  timer = setTimeout(look, 1500);
}
