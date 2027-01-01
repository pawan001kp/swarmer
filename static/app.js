// Starts the page and decides which screen the address stands for.
//   #/                 ask something, and all chats
//   #/c/ID             a chat, at its latest question
//   #/c/ID/3           the third question of that chat
//   #/c/ID/3/t1        what one model wrote for it
//   #/c/ID/ask         the next question
//   #/usage            what was used today and what is left
//   #/settings/TAB, #/welcome, #/connect
import { api, loadDefaults, session } from "./dom.js";
import { forgetPerson } from "./ask.js";
import { chatPage } from "./chat.js";
import { homePage } from "./home.js";
import { connectPage } from "./services.js";
import { openSettings } from "./settings.js";
import { $app, problemPage, visit } from "./shell.js";
import { usagePage } from "./usage.js";
import { entryPage, welcomePage } from "./welcome.js";

async function route() {
  if (!session.me) return;
  const [, name, ...rest] = location.hash.split("/");
  // Moving inside a chat doesn't load it again.
  if (name === "c" && visit.page?.key === "c/" + rest[0]) return visit.page.go(...rest.slice(1));
  visit.page = null;
  const stamp = ++visit.now;
  try {
    if (name === "c") await chatPage(rest[0], rest.slice(1));
    else if (name === "settings") await openSettings(rest[0]);
    else if (name === "usage") await usagePage();
    else if (name === "welcome") await welcomePage();
    else if (name === "connect") await connectPage();
    else await homePage();
  } catch (error) {
    if (session.me && (stamp === visit.now || name === "settings")) problemPage(error, route);
  }
}

async function start() {
  session.me = await api("/me");
  await loadDefaults();
  visit.page = null;
  if (session.me.onboarded === false) history.replaceState(null, "", "#/welcome");
  await route();
}

session.onSignedOut = () => { visit.page = null; forgetPerson(); entryPage(start).catch(error => problemPage(error, () => location.reload())); };
addEventListener("hashchange", route);
addEventListener("keydown", event => {
  const typing = event.target.closest?.("input, textarea, select, dialog");
  if (event.key === "Escape" && !typing && visit.page?.back?.()) return;
  if (typing || event.key.length !== 1 || event.key === " " || event.ctrlKey || event.metaKey || event.altKey || event.isComposing || !visit.page?.type) return;
  event.preventDefault();
  visit.page.type(event.key);
});
start().catch(error => { if (error.status !== 401 && !$app.childNodes.length) problemPage(error, () => location.reload()); });
