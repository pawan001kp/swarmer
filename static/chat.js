// One chat: the map in the band, and one question with its answer on the sheet below.
import { api, attempt, copy, h, icon, plural, post, seconds, session, sureButton, toast, touch } from "./dom.js";
import { askForm } from "./ask.js";
import { colourParts, describe, journeyMap, warning } from "./map.js";
import { markdown } from "./markdown.js";
import { page, visit } from "./shell.js";
import { toStops } from "./stops.js";

const TOOLS = { web_search: "Searching the web", read_page: "Reading a web page", read_file: "Reading a file", calculator: "Calculating" };

/** The server ends an answer with this sentence when the model ran out of room. */
const CUT_OFF = /\*The answer stops here because [^*]{1,200}\*/;
/** What the server had to admit about an answer, such as a part that wasn't checked, comes last under this heading. */
const WORTH_KNOWING = "\n\n**Worth knowing**\n\n";

// The answer ----------------------------------------------------------------------

/**
 * Find which stretches of an answer came word for word from one part, so the reader can see who wrote what.
 * Returns pieces in order: { text } for the combined text, { text, part } for a part's own work.
 */
function trace(answer, parts) {
  const found = [];
  for (const part of parts) {
    const text = part.output?.trim();
    const at = text && text.length > 30 ? answer.indexOf(text) : -1;
    if (at < 0) continue;
    const before = answer.slice(answer.lastIndexOf("\n", at - 1) + 1, at), after = answer.slice(at + text.length).split("\n", 1)[0];
    if (!(at && before.trim()) && !after.trim() && !found.some(f => at < f.end && at + text.length > f.at)) found.push({ part, at, end: at + text.length });
  }
  const pieces = [];
  let at = 0;
  for (const piece of found.sort((a, b) => a.at - b.at)) {
    pieces.push({ text: answer.slice(at, piece.at) }, { text: answer.slice(piece.at, piece.end), part: piece.part });
    at = piece.end;
  }
  pieces.push({ text: answer.slice(at) });
  return pieces.filter(piece => piece.text.trim());
}

function answerBody(answer, parts, openPart) {
  const end = answer.lastIndexOf(WORTH_KNOWING);
  const caveats = end >= 0 && h("section", { class: "notice" }, markdown(answer.slice(end)));
  const pieces = trace(end >= 0 ? answer.slice(0, end) : answer, parts).map(({ text, part }) => part
    ? h("section", { class: `from ${part.colour}` },
        h("button", { type: "button", class: "origin", onclick: () => openPart(part) }, h("b", {}, part.title), ` by ${part.model}`, warning(part) && h("em", {}, `, ${warning(part)}`)), markdown(text))
    : h("section", {}, markdown(text)));
  return caveats ? [...pieces, caveats] : pieces;
}

/** Change `box` to show `fresh`, touching only what differs, so selected text and scrolled code stay put while an answer grows. */
function patch(box, fresh) {
  const old = [...box.childNodes];
  fresh.forEach((node, n) => {
    if (!old[n]) return box.append(node);
    if (old[n].isEqualNode(node)) return;
    const container = node.nodeType === 1 && node.matches("section, .md, .from") && node.className === old[n].className && node.tagName === old[n].tagName;
    if (container) patch(old[n], [...node.childNodes]); else old[n].replaceWith(node);
  });
  old.slice(fresh.length).forEach(node => node.remove());
}

function questionHeading(message) {
  const long = message.content.length > 260 || message.content.split("\n").length > 4;
  const text = h("h2", { class: long ? "question long folded" : "question" }, message.content);
  const more = long && h("button", { type: "button", class: "quiet", onclick: () => { more.textContent = text.classList.toggle("folded") ? "Show all of it" : "Show less"; } }, "Show all of it");
  return [message.author !== session.me.name && h("p", { class: "soft" }, `${message.author} asked`), text, more];
}

/** The PDF is fetched first, so a problem shows as a message instead of an empty page. */
const downloadPdf = id => attempt(async event => {
  event.preventDefault();
  const reply = await fetch(`/api/messages/${id}/download?kind=pdf`);
  if (!reply.ok) throw new Error((await reply.json().catch(() => ({}))).detail || "The PDF couldn't be made. Try Word instead.");
  const url = URL.createObjectURL(await reply.blob());
  h("a", { href: url, download: reply.headers.get("content-disposition")?.match(/"(.+)"/)?.[1] || "Answer.pdf" }).click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
});

function factsOf(detail) {
  const models = detail.models || [];
  return [detail.tasks?.length > 1 && plural(detail.tasks.length, "part"),
    models.length > 2 ? `${models.length} models` : models.join(" and "),
    detail.seconds && seconds(detail.seconds)].filter(Boolean).join(", ");
}

// The page -------------------------------------------------------------------------------

export async function chatPage(id, where) {
  const stamp = visit.now;
  const chat = await api("/chats/" + id);
  if (stamp !== visit.now) return;

  const stops = toStops(chat), running = () => stops.at(-1)?.status === "planning" || stops.at(-1)?.status === "working";
  const link = (...rest) => ["#/c", id, ...rest].join("/");
  let current = stops.length - 1, partId = null, asking = false, form = null;

  const map = journeyMap({
    onStop: n => { n === current && !partId && !asking ? map.setOpen(!map.open) : location.hash = link(n + 1); },
    onPart: part => { location.hash = link(current + 1, part.id); },
    onLast: () => { location.hash = link("ask"); },
  });
  const formBox = h("div", {}), liveBox = h("div", { class: "live" });
  const more = chat.mine && h("button", { class: "tool", "aria-label": "Chat options", title: "Chat options", onclick: () => optionsDialog(chat, reopen) }, icon("dots"));
  // With one question, the title usually repeats it. Then it's left out of the header.
  const repeats = stops.length === 1 && stops[0].question.content.replace(/\s+/g, " ").trim().startsWith(chat.title.replace(/\.\.\.$/, ""));
  const scroll = page({ title: chat.title, heading: repeats ? "" : chat.title, home: "back", tools: more, kind: "in-chat", band: [map.el, liveBox, formBox], sheet: null });

  /** Load the chat again, for example after a new question. */
  function reopen() {
    if (stamp !== visit.now) return;
    visit.now++;
    history.replaceState(null, "", link());
    chatPage(id).catch(error => toast(error.message));
  }
  const retry = attempt(async () => { await post(`/chats/${id}/retry`); reopen(); });
  const mayRetry = stops.at(-1)?.question.author === session.me.name; // the server lets only the person who asked try again
  const openPart = part => { location.hash = link(current + 1, part.id); };

  function paintMap() {
    map.show({ stops, current: asking ? stops.length : current, part: partId, bare: asking, last: { label: running() ? "Answer" : "Ask next", enabled: !running() } });
  }

  /** `what` is what the address says after the chat: a question's number, "ask", or nothing; then maybe a part. */
  function go(what, part) {
    const before = `${asking}${current}${partId}`;
    asking = what === "ask" && !running();
    const n = parseInt(what) - 1;
    current = stops[n] ? n : stops.length - 1;
    partId = stops[current]?.parts.some(p => p.id === part && (p.output || p.note)) ? part : null;
    if (asking !== !!form) {
      const asked = stops.at(-1)?.answer?.detail?.asked;
      form = asking ? askForm({ chat, reply: !!asked, placeholder: asked ? "Your reply" : "What next?", onSent: reopen, onCancel: () => { location.hash = link(); } }) : null;
      formBox.replaceChildren(...(form ? [form.el] : []));
      if (form && (what === "ask")) form.focus();
    }
    paintMap();
    if (asking) map.setOpen(false);
    else if (running() && current === stops.length - 1) map.setOpen(!live?.text, { now: before === `${asking}${current}${partId}` });
    paintSheet();
    if (before !== `${asking}${current}${partId}`) scroll.scrollTop = 0;
  }

  function paintSheet() {
    const stop = stops[current];
    if (!stop) return scroll.replaceChildren(h("div", { class: "text" }, h("p", { class: "soft" }, "Nothing has been asked here yet.")));
    if (partId) return scroll.replaceChildren(partView(stop, stop.parts.find(p => p.id === partId)));
    scroll.replaceChildren(stopView(stop));
  }

  function partView(stop, part) {
    const copyButton = h("button", { type: "button", onclick: () => copy(part.output, copyButton) }, "Copy");
    return h("article", { class: "reader" }, h("div", { class: "text" },
      h("a", { class: "quiet", href: link(current + 1) }, icon("back"), stop.answer ? "Back to the answer" : "Back to the question"),
      h("h2", { class: "question" }, part.title),
      h("p", { class: "soft" }, part.output ? `${part.model} wrote this part.` : describe(part, stop.parts) + ".", !warning(part) && part.note ? " " + part.note : ""),
      warning(part) && h("p", { class: "notice" }, part.note),
      part.output && [h("section", { class: `from ${part.colour}` }, markdown(part.output)), h("div", { class: "after" }, copyButton)]));
  }

  function stopView(stop) {
    const last = current === stops.length - 1, answer = stop.answer, detail = answer?.detail || {};
    const text = h("div", { class: "text" }, questionHeading(stop.question));
    if (last && running()) {
      text.append(live.view);
      return h("article", { class: "reader" }, text);
    }
    if (!answer) {
      text.append(h("p", { class: "soft" }, "The server stopped before this was answered."), last && mayRetry ? h("p", {}, h("button", { type: "button", class: "btn", onclick: retry }, "Try again")) : "");
      return h("article", { class: "reader" }, text);
    }
    const facts = factsOf(detail);
    const team = stop.parts.length
      ? h("button", { type: "button", class: "quiet team", title: "Open or close the map", onclick: () => map.setOpen(!map.open) }, h("span", { class: "bundle" }, stop.parts.map(p => h("i", { class: p.colour }))), facts, icon("down"))
      : facts && h("p", { class: "soft" }, facts);
    const copyButton = h("button", { type: "button", onclick: () => copy(answer.content, copyButton) }, "Copy");
    const next = stops[current + 1], cutOff = last && !detail.failed && CUT_OFF.test(answer.content);
    const goOn = cutOff && h("div", { class: "notice" }, h("p", {}, "This answer was cut off because the model reached its length limit."), h("button", { type: "button", class: "btn", onclick: attempt(async () => {
      await post("/ask", { text: "Go on", mode: "quick", chat_id: id, private: chat.private, challenge: false });
      reopen();
    }) }, "Go on"));
    const body = answerBody(cutOff ? answer.content.replace(CUT_OFF, "") : answer.content, stop.parts, openPart);
    const after = detail.failed
      ? last && mayRetry && h("button", { type: "button", class: "btn", onclick: retry }, "Try again")
      : [copyButton, h("a", { href: `/api/messages/${answer.id}/download?kind=docx`, download: "" }, "Word"), h("a", { href: `/api/messages/${answer.id}/download?kind=pdf`, onclick: downloadPdf(answer.id) }, "PDF")];
    text.append(...[team, h("div", { class: "answer" }, body), goOn, h("div", { class: "after" }, after),
      next ? h("a", { class: "onward", href: link(current + 2) }, h("span", { class: "soft" }, "Next question"), h("b", {}, next.label))
        : !detail.failed && !asking && h("a", { class: "onward", href: link("ask") }, h("b", {}, detail.asked ? "Reply to the questions" : "Ask next"))].filter(Boolean));
    return h("article", { class: "reader" }, text, sidebar(stop, body));
  }

  /** On a wide screen: who did which part, and the headings of a long answer. */
  function sidebar(stop, body) {
    const headings = body.flatMap(section => [...section.querySelectorAll("h3, h4")]);
    if (!stop.parts.length && headings.length < 3) return null;
    return h("aside", {},
      stop.parts.length > 0 && [h("h3", {}, "Who did what"), h("ul", {}, stop.parts.map(part => h("li", {},
        h("button", { type: "button", class: `key ${part.colour}`, disabled: !(part.output || part.note), onclick: () => openPart(part) }, h("b", {}, part.title), h("span", {}, describe(part, stop.parts))))))],
      headings.length > 2 && [h("h3", {}, "In this answer"), h("ul", {}, headings.map(heading => h("li", {},
        h("button", { type: "button", class: "jump", onclick: () => heading.scrollIntoView({ block: "start" }) }, heading.textContent))))]);
  }

  // While it is being answered -----------------------------------------------------------

  const live = running() ? liveRun() : null;

  function liveRun() {
    const stop = stops.at(-1);
    const status = h("span", { role: "status" }, "Starting"), clock = h("span", { class: "clock" }), count = h("span", { class: "count" });
    const halt = h("button", { type: "button", class: "btn", onclick: attempt(async () => { halt.disabled = true; await post(`/chats/${id}/stop`); }) }, "Stop");
    const approvals = h("div", {}), tip = h("p", { class: "soft" }), words = h("div", { class: "answer" });
    const run = { view: h("div", {}, tip, words), text: "" };
    liveBox.replaceChildren(h("div", { class: "status" }, h("i", { class: "beat" }), h("div", {}, status, count, clock), halt), approvals);

    let stage = "", painting = 0;
    const paint = () => {
      painting ||= setTimeout(() => {
        painting = 0;
        patch(words, run.text ? answerBody(run.text, stop.parts, openPart) : []);
      }, run.text.length > 20000 ? 400 : 90);
    };
    const refresh = () => {
      const done = stop.parts.filter(p => p.status === "done").length;
      count.textContent = stop.parts.length ? `${done} of ${stop.parts.length} parts done` : "";
      tip.textContent = done && !run.text ? "Choose a finished part on the map to read it now." : "";
      paintMap();
    };
    const tick = () => {
      if (stamp !== visit.now || !running()) return;
      const passed = Math.floor((Date.now() + session.clockOffset) / 1000 - stop.question.created);
      clock.textContent = passed > 2 ? `${Math.floor(passed / 60)}:${String(passed % 60).padStart(2, "0")}` : "";
      setTimeout(tick, 1000);
    };
    tick();

    const on = {
      stage(e) { stage = status.textContent = e.text; },
      model(e) { status.textContent = `${e.name} is answering`; },
      note(e) { status.textContent = e.text; },
      tool(e) { status.textContent = TOOLS[e.name] || `Using ${e.name.replace(/_/g, " ")}`; },
      text(e) {
        if (!run.text && stop.parts.length) map.setOpen(false); // the parts have met, so make room to read
        run.text += e.text;
        tip.textContent = "";
        paint();
      },
      reset() { run.text = ""; paint(); },
      plan(e) {
        stop.parts = colourParts(e.tasks);
        stop.status = "working";
        refresh();
        if (current === stops.length - 1) map.setOpen(true);
      },
      task({ id: which, n, type, ...changes }) {
        const part = stop.parts.find(p => p.id === which);
        if (part) Object.assign(part, changes);
        status.textContent = stage;
        refresh();
      },
      approve(e) {
        const decide = yes => attempt(() => post(`/chats/${id}/approve`, { id: e.id, yes }));
        approvals.append(h("div", { class: "approval", "data-id": e.id, role: "alert" }, h("b", {}, `Allow "${e.tool.replace(/_/g, " ")}" to run?`), h("pre", { tabindex: "0" }, JSON.stringify(e.args, null, 2)),
          h("div", {}, h("button", { type: "button", class: "btn", onclick: decide(true) }, "Allow"), h("button", { type: "button", class: "btn plain", onclick: decide(false) }, "Don't allow"))));
        status.textContent = "Waiting for your decision";
      },
      approved(e) { approvals.querySelector(`[data-id="${CSS.escape(e.id)}"]`)?.remove(); status.textContent = stage; },
      end(e) {
        if (!e.id) { location.hash = "#/"; return; } // the chat was deleted meanwhile
        const needs = new Map(stop.parts.map(p => [p.id, p.needs]));
        stop.answer = { id: e.id, role: "assistant", content: e.text, detail: e.detail, created: Date.now() / 1000 };
        const finished = toStops({ messages: [stop.question, stop.answer] })[0];
        finished.parts.forEach(p => { p.needs = needs.get(p.id); });
        Object.assign(stop, { parts: finished.parts, status: finished.status });
        liveBox.replaceChildren();
        const wasHere = current === stops.length - 1, at = scroll.scrollTop;
        if (!wasHere) return paintMap();
        go(e.detail.asked && !touch ? "ask" : String(current + 1), partId);
        map.setOpen(map.open && !run.text);
        scroll.scrollTop = at;
      },
      gone: reopen,
    };
    listen(id, stamp, event => on[event.type]?.(event), () => { status.textContent = "Reconnecting"; });
    return run;
  }

  visit.page = {
    key: "c/" + id, go,
    /** Typing anywhere on the page starts the next question. */
    type(letter) { if (!running() && !asking) { go("ask"); history.replaceState(null, "", link("ask")); form.set(form.text + letter); } },
  };
  // After hard questions the natural next step is the reply, so the box is ready.
  if (!where?.[0] && stops.at(-1)?.answer?.detail?.asked && !touch) go("ask"); else go(...(where || []));
}

/** Read the live events of a chat. Reconnects by itself when a phone wakes up or the Wi-Fi drops. */
async function listen(id, stamp, handle, lost) {
  let at = 0;
  while (stamp === visit.now) {
    try {
      const reply = await fetch(`/api/chats/${id}/live?start=${at}`);
      if (reply.status === 401 || reply.status === 404) return handle({ type: "gone" });
      if (!reply.ok) throw new Error("not ready");
      const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (stamp !== visit.now) return reader.cancel();
        if (done) break;
        const lines = (rest + value).split("\n");
        rest = lines.pop();
        for (const line of lines) {
          const event = JSON.parse(line);
          if (event.n) at = event.n;
          handle(event);
          if (event.type === "end" || event.type === "gone") return;
        }
      }
    } catch {
      if (stamp === visit.now) lost();
    }
    await new Promise(done => setTimeout(done, 1500));
  }
}

// Name, sharing and deleting -----------------------------------------------------------------

function optionsDialog(chat, reopen) {
  const box = h("dialog", { onclose: () => box.remove(), "aria-label": "Chat options" });
  const title = h("input", { value: chat.title, maxlength: "80", required: true });
  const who = h("input", { placeholder: "Their sign-in name", "aria-label": "Their sign-in name", autocapitalize: "none" });
  const members = h("div", { class: "rows" });
  const share = async (name, on) => (await post(`/chats/${chat.id}/share`, { name, on })).members;
  const showMembers = names => {
    chat.members = names;
    members.replaceChildren(...names.map(name => h("div", { class: "row" }, h("span", { class: "about" }, name),
      h("button", { class: "btn plain", type: "button", onclick: attempt(async () => showMembers(await share(name, false))) }, "Remove"))));
  };
  showMembers(chat.members);
  const addMember = attempt(async () => { showMembers(await share(who.value, true)); who.value = ""; });
  who.addEventListener("keydown", event => { if (event.key === "Enter") { event.preventDefault(); addMember(); } });

  box.append(h("form", { onsubmit: attempt(async event => {
    event.preventDefault();
    await api("/chats/" + chat.id, { method: "PATCH", body: { title: title.value } });
    box.close();
    reopen();
  }) },
    h("label", { class: "field" }, "Chat name", title),
    h("div", {}, h("h2", {}, "Shared with"), h("p", { class: "soft" }, "They can read everything here and ask in it. Their questions use their own limits."), members,
      h("div", { class: "row" }, h("span", { class: "about" }, who), h("button", { type: "button", class: "btn plain", onclick: addMember }, "Share"))),
    h("div", { class: "ends" }, sureButton("Delete chat", "Delete for good?", async () => { await api("/chats/" + chat.id, { method: "DELETE" }); box.close(); location.hash = "#/"; }),
      h("button", { type: "button", class: "btn plain", onclick: () => box.close() }, "Cancel"), h("button", { class: "btn" }, "Save"))));
  document.body.append(box);
  box.showModal();
}
