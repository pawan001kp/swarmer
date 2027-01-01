// The first minutes: creating the owner, signing in, and the short welcome questions.
import { forgetWay } from "./ask.js";
import { api, attempt, h, icon, loadDefaults, post, session } from "./dom.js";
import { board, colourParts, trail } from "./map.js";
import { connected } from "./services.js";
import { page, visit } from "./shell.js";

/** The map explains what Swarmer does by doing it once: one question, three models, one answer. */
function example() {
  const map = board({ still: true });
  const parts = colourParts([
    { id: "t1", title: "Write the code", model: "One model", role: "coder" },
    { id: "t2", title: "Explain it", model: "Another model", role: "writer" },
    { id: "t3", title: "Check the facts", model: "A third model", role: "research" },
  ]);
  const show = done => {
    parts.forEach((part, n) => { part.status = n < done ? "done" : "working"; });
    map.show(stop, { status: done === 3 ? "done" : "waiting", text: done === 3 ? "All three parts, checked and joined." : "" });
  };
  const stop = { heading: "Your question", label: "Build a login page and explain how it keeps passwords safe", parts };
  show(0);
  map.el.setAttribute("aria-label", "One question is split between several models, and their work becomes one answer");
  [1, 2, 3].forEach(n => setTimeout(() => show(n), 900 + n * 800));
  return map.el;
}

function gate({ title, intro, fields, button, action }) {
  const problem = h("p", { class: "message bad", role: "alert" }), go = h("button", { class: "btn" }, button);
  page({ title, heading: "", home: false, kind: "gate", sheet: h("div", { class: "gate-grid" }, h("form", { class: "text stack", onsubmit: async event => {
    event.preventDefault();
    go.disabled = true;
    problem.textContent = "";
    try { await action(); } catch (error) { problem.textContent = error.message; } finally { go.disabled = false; }
  } }, h("h2", { class: "question" }, title), intro && h("p", {}, intro), fields, problem, h("p", {}, go)), example()) });
}
const nameInput = () => h("input", { name: "username", autocomplete: "username", required: true, autocapitalize: "none", maxlength: "30" });

/** Shown when nobody is signed in: the setup page on a new server, otherwise the sign-in page. */
export async function entryPage(start) {
  visit.now++;
  const stamp = visit.now;
  const setup = await api("/setup").catch(() => ({ needed: false }));
  if (stamp !== visit.now) return;
  if (setup.needed) setupPage(start, setup.code_required); else signInPage(start);
}

function signInPage(start) {
  const name = nameInput(), password = h("input", { type: "password", name: "password", autocomplete: "current-password", required: true });
  gate({ title: "Sign in", button: "Sign in",
    fields: [h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "Password", password)],
    action: async () => { await post("/login", { name: name.value, password: password.value }); await start(); } });
}

function setupPage(start, codeRequired) {
  const name = nameInput(), password = h("input", { type: "password", name: "password", autocomplete: "new-password", required: true, minlength: "8" });
  const code = h("input", { name: "code", autocomplete: "one-time-code", autocapitalize: "none", spellcheck: "false", required: true });
  gate({ title: "Set up Swarmer", button: "Create my account",
    intro: "You're the first person here, so you'll be the owner. Your account and chats are stored on the computer that runs Swarmer.",
    fields: [h("label", { class: "field" }, "Your name", name), h("label", { class: "field" }, "Choose a password, 8 or more characters", password),
      codeRequired && h("label", { class: "field" }, "Setup code", code, h("small", {}, "It's printed in the window where Swarmer was started."))],
    action: async () => {
      try { await post("/setup", { name: name.value, password: password.value, ...(codeRequired && { code: code.value.trim() }) }); } catch (error) {
        const now = await api("/setup").catch(() => null);
        if (now && !now.needed) { signInPage(start); throw error; }
        throw error;
      }
      await start();
    } });
}

// Welcome questions ---------------------------------------------------------------------

/** One question at a time. The server picks each next question from the answers so far. */
export async function welcomePage() {
  const stamp = visit.now, again = session.me.onboarded !== false;
  const answered = []; // { question, value, label }
  const answers = () => Object.fromEntries(answered.map(a => [a.question.id, a.value]));
  const map = trail({ onStop: n => { const step = answered[n]; answered.length = n; ask(step.question, step.value); }, });
  const body = h("div", { class: "text" });
  let expected = 5, busy = false;

  const leave = attempt(async () => {
    if (!again) { await post("/onboarding/finish", { skip: true }); session.me.onboarded = true; }
    location.hash = again ? "#/settings/about" : "#/";
  });
  page({ title: again ? "About you" : "Welcome", heading: again ? "About you" : `Welcome, ${session.me.name.split(" ")[0]}`, home: again, kind: "welcome", band: map.el, sheet: body,
    tools: h("button", { type: "button", class: "tool word", onclick: leave }, again ? "Cancel" : "Skip for now") });

  function paintMap(finished = false) {
    const ahead = finished ? 0 : Math.max(0, expected - answered.length - 1);
    const stops = [...answered.map(a => ({ label: a.label, parts: [], status: "done" })),
      ...(finished ? [] : [{ label: "This question", parts: [], status: "waiting", disabled: true }]),
      ...Array.from({ length: ahead }, () => ({ label: "", parts: [], status: "waiting", disabled: true }))];
    map.show({ stops, current: answered.length, last: { label: "Ready", enabled: false } });
  }

  async function next() {
    if (busy) return;
    busy = true;
    try {
      const reply = await post("/onboarding/next", { answers: answers() });
      if (stamp !== visit.now) return;
      expected = Math.max(reply.about || 0, answered.length + 1);
      if (reply.question) ask(reply.question); else await finish();
    } catch (error) {
      if (error.missing) { session.me.onboarded = true; location.hash = "#/"; return; } // an older server has no questions
      body.replaceChildren(h("h2", { class: "question" }, "The next question couldn't be loaded"), h("p", {}, error.message), h("p", {}, h("button", { class: "btn", onclick: next }, "Try again")));
    } finally { busy = false; }
  }

  function answer(question, value, label) {
    if (busy) return;
    answered.push({ question, value, label });
    next();
  }

  function ask(question, before) {
    paintMap();
    const heading = h("h2", { class: "question", tabindex: "-1" }, question.text);
    const back = answered.length > 0 && h("button", { type: "button", class: "btn plain", onclick: () => { const step = answered.pop(); ask(step.question, step.value); } }, "Back");
    const skip = question.optional && h("button", { type: "button", class: "btn plain", onclick: () => answer(question, question.kind === "many" ? [] : "", "Skipped") }, "Skip this one");
    const go = h("button", { class: "btn" }, "Continue");
    let form;

    if (question.kind === "one") {
      form = h("div", {}, h("ul", { class: question.options.length > 7 ? "options many" : "options" }, question.options.map(option => h("li", {},
        h("button", { type: "button", "aria-pressed": before === option.id ? "true" : null, onclick: () => answer(question, option.id, option.label) },
          h("i", { class: "dot" }), h("span", {}, h("b", {}, option.label), option.hint && h("small", {}, option.hint)))))),
        h("div", { class: "buttons" }, back, skip));
    } else if (question.kind === "many") {
      const boxes = question.options.map(option => h("input", { type: "checkbox", value: option.id, checked: !!before?.includes(option.id) }));
      form = h("form", { class: "boxes", onsubmit: event => {
        event.preventDefault();
        const chosen = question.options.filter((_, n) => boxes[n].checked);
        if (!chosen.length && !question.optional) { heading.focus(); return note.textContent = "Choose at least one."; }
        answer(question, chosen.map(o => o.id), chosen.map(o => o.label).join(", ") || "Skipped");
      } }, h("ul", { class: question.options.length > 7 ? "options many" : "options" }, question.options.map((option, n) => h("li", {}, h("label", {}, boxes[n], h("i", { class: "dot" }, icon("tick")), h("span", {}, h("b", {}, option.label), option.hint && h("small", {}, option.hint)))))),
        h("div", { class: "buttons" }, go, back, skip));
    } else {
      const area = h("textarea", { rows: "4", maxlength: "600", "aria-label": question.text });
      area.value = before || "";
      form = h("form", { onsubmit: event => {
        event.preventDefault();
        const text = area.value.trim();
        if (!text && !question.optional) return area.focus();
        answer(question, text, text ? "Your note" : "Skipped");
      } }, area, h("div", { class: "buttons" }, go, back, skip));
    }
    const note = h("p", { class: "soft", role: "status" }, question.help || (question.kind === "many" ? "Choose as many as you like." : ""));
    body.replaceChildren(heading, note, form);
    body.parentElement.scrollTop = 0;
    heading.focus({ preventScroll: true });
  }

  async function finish() {
    const reply = await post("/onboarding/finish", { answers: answers() });
    session.me.onboarded = true;
    forgetWay(); // the new answers choose it now
    await loadDefaults();
    const status = await api("/status").catch(() => null);
    if (stamp !== visit.now) return;
    paintMap(true);
    const needsService = session.me.admin && status && !connected(status);
    document.querySelector(".tool.word")?.remove();
    body.replaceChildren(h("h2", { class: "question", tabindex: "-1" }, "Here's how Swarmer is set up for you"),
      summaryList(reply.summary),
      h("p", { class: "soft" }, "You can change this any time in Settings, under About you."),
      h("p", {}, needsService ? h("a", { class: "btn", href: "#/connect" }, "Connect an AI service") : h("a", { class: "btn", href: "#/" }, "Start asking")));
    body.querySelector("h2").focus({ preventScroll: true });
  }
  await next();
}

const COLOURS = ["violet", "blue", "green", "brown", "red", "pink"];
export const summaryList = lines => h("ul", { class: "summary" }, (lines || []).map((line, n) => h("li", { class: COLOURS[n % COLOURS.length] }, line)));
