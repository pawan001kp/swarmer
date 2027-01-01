// The usage page: what was used today and what is left. The server counts this itself, so looking costs no calls.
import { api, h, plural } from "./dom.js";
import { page, visit } from "./shell.js";

const EVERY = 10000; // milliseconds between two looks at the numbers
const num = n => Number(n || 0).toLocaleString("en-IN");
const sum = list => list.reduce((a, b) => a + b, 0);
const lower = (a, b) => a == null ? b : b == null ? a : Math.min(a, b);

function span(seconds) {
  const minutes = Math.max(1, Math.ceil(seconds / 60)), hours = Math.floor(minutes / 60);
  return [hours && `${hours} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(" ");
}

// What is left ---------------------------------------------------------------

/** The service's own report wins when it is lower: the same key may also be used outside Swarmer. */
const modelLeft = m => lower(m.left, m.service_left);
const modelLimit = m => m.limit ?? m.service_limit ?? null;

/** What one service can still answer today, or null when that isn't known. `part` means some of its models publish no limit. */
function serviceLeft(service) {
  const known = service.models.map(modelLeft).filter(left => left != null);
  const part = known.length < service.models.length;
  const models = known.length ? sum(known) : null;
  if (service.left != null) return { left: part ? service.left : lower(service.left, models), part: false };
  return { left: models, part };
}

function stateOf(model, service) {
  if (modelLeft(model) === 0 || service.left === 0 || /^daily limit/.test(model.blocked || "")) return ["Used up", "out"];
  if (model.blocked) return [`Resting: ${model.blocked}`, "rest"];
  return ["Ready", "ready"];
}

// Parts of the page ------------------------------------------------------------

function bar(left, limit) {
  const used = Math.min(1, Math.max(0, 1 - left / limit));
  const fill = h("span", { class: "u-fill" + (left <= 0 ? " u-out" : used > .75 ? " u-high" : "") });
  fill.style.width = `${used * 100}%`;
  return h("span", { class: "u-bar" }, fill, h("span", { class: "u-sr" }, `${Math.round(used * 100)}% used`));
}

const big = (label, value, note, colour) => h("div", { class: "u-big " + colour }, h("dt", {}, label), h("dd", {}, h("b", {}, value), h("span", {}, note)));

function numbers(services) {
  const left = services.map(serviceLeft), known = left.filter(l => l.left != null), open = left.some(l => l.left == null || l.part);
  const models = services.flatMap(s => s.models), sent = sum(models.map(m => m.sent)), received = sum(models.map(m => m.received));
  return h("dl", { class: "u-numbers" },
    big("Requests used today", num(sum(services.map(s => s.used))), `Across ${plural(services.length, "service")}`, "u-blue"),
    big("Requests left today", known.length ? num(sum(known.map(l => l.left))) : "Not known",
      !known.length ? "Your services publish no daily limit" : open ? "Plus services with no published limit" : "Until each service starts a new day", "u-cyan"),
    big("Tokens used today", num(sent + received), `${num(sent)} sent, ${num(received)} received`, "u-violet"));
}

// Phones show the rows as cards, and browsers then forget that this is a table. The roles keep it one for screen readers.
const cell = (label, kind, ...kids) => h("td", { role: "cell", class: kind, "data-label": label }, ...kids);

function modelRow(model, service) {
  const left = modelLeft(model), limit = modelLimit(model), [state, tone] = stateOf(model, service);
  const shared = left == null && service.limit != null;
  return h("tr", { role: "row", class: "u-model" },
    h("th", { role: "rowheader", scope: "row" }, model.name),
    cell("Used", "u-num", num(model.used)),
    left != null ? cell("Left", "u-num", num(left), limit && h("small", {}, ` of ${num(limit)}`))
      : cell("Left", "u-num u-none", shared ? "Shared" : "No limit given"),
    cell("Used so far", "u-meter", left != null && limit ? bar(left, limit) : h("span", { class: "u-sr" }, shared ? "Counts towards the service's limit" : "Not known")),
    cell("Tokens sent", "u-num", num(model.sent)),
    cell("Tokens received", "u-num", num(model.received)),
    cell("State", "u-state", h("span", { class: "u-" + tone }, state)));
}

function serviceRows(service) {
  const { left, part } = serviceLeft(service);
  const facts = service.offline ? `${num(service.used)} used. Runs on your computer, so there is no limit.`
    : left == null ? `${num(service.used)} used. This service publishes no daily limit.`
    : `${num(service.used)} used, ${num(left)} left${service.limit != null ? `. ${num(service.limit)} a day, shared by all its models` : part ? ", plus models with no published limit" : ""}`;
  return h("tbody", { role: "rowgroup" },
    h("tr", { role: "row", class: "u-service" }, h("th", { role: "rowheader", scope: "rowgroup", colspan: "7" }, h("div", { class: "u-head" },
      h("span", { class: "u-name" }, service.label),
      h("span", { class: "u-facts" }, facts),
      !service.offline && h("span", { class: "u-new" }, `New day in ${span(service.resets_in)}`),
      service.limit != null && bar(left, service.limit)))),
    service.models.map(model => modelRow(model, service)));
}

const head = (text, kind) => h("th", { role: "columnheader", scope: "col", class: kind }, text);
const table = services => h("table", { class: "u-table", role: "table" },
  h("caption", {}, "Each service and its models today"),
  h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, head("Model"), head("Used", "u-num"), head("Left", "u-num"), head("Used so far", "u-meter"),
    head("Tokens sent", "u-num"), head("Tokens received", "u-num"), head("State", "u-state"))),
  services.map(serviceRows));

function week(days) {
  const most = Math.max(1, ...days.map(d => d.calls));
  return h("section", { class: "u-panel u-week" }, h("h2", {}, "Your last 7 days"),
    h("p", { class: "u-soft" }, `${num(sum(days.map(d => d.calls)))} requests and ${num(sum(days.map(d => d.tokens)))} tokens`),
    h("ol", { class: "u-days" }, days.map(({ day, calls, tokens }, i) => {
      const date = new Date(day + "T00:00:00Z"), name = style => date.toLocaleDateString("en-IN", { weekday: style, timeZone: "UTC" });
      const column = h("span", { class: "u-column" + (calls ? "" : " u-zero") });
      if (calls) column.style.height = `calc((100% - 1.9rem) * ${Math.max(.03, calls / most).toFixed(3)})`; // 1.9rem is for the number above it
      return h("li", { class: i === days.length - 1 ? "u-today" : "", title: `${num(calls)} requests, ${num(tokens)} tokens` },
        h("span", { class: "u-sr" }, `${name("long")}: ${num(calls)} requests, ${num(tokens)} tokens`),
        h("span", { class: "u-plot", "aria-hidden": "true" }, h("span", { class: "u-count" }, num(calls)), column),
        h("span", { class: "u-day", "aria-hidden": "true" }, name("short")));
    })));
}

const guestPanel = guest => h("section", { class: "u-panel u-guest" }, h("h2", {}, "The owner's keys"),
  h("p", {}, `${num(guest.used)} of ${num(guest.limit)} questions with the owner's keys today`),
  guest.limit > 0 && bar(Math.max(0, guest.limit - guest.used), guest.limit),
  h("p", { class: "u-soft" }, h("a", { href: "#/connect" }, "Add your own key"), " to ask more."));

const empty = () => h("section", { class: "u-panel u-empty" }, h("h2", {}, "No service is connected yet"),
  h("p", {}, "Connect an AI service and its requests will be counted here. A free key takes about two minutes."),
  h("p", {}, h("a", { class: "btn", href: "#/connect" }, "Connect a service")));

const content = ({ services, week: days, guest }) => h("div", { class: "u-body" },
  services.length ? [numbers(services), h("section", { class: "u-panel u-wide" }, table(services))] : empty(),
  (services.length > 0 || days.some(d => d.calls)) && h("div", { class: "u-row" }, week(days), guest && guestPanel(guest)));

// Keeping it fresh ----------------------------------------------------------------

/** Change only what differs between the old and the new page, so that scrolling, focus and selected text stay as they are. */
function update(old, fresh) {
  if (old.nodeType !== fresh.nodeType || old.nodeName !== fresh.nodeName) return old.replaceWith(fresh);
  if (old.nodeType === Node.TEXT_NODE) { if (old.data !== fresh.data) old.data = fresh.data; return; }
  for (const { name } of [...old.attributes]) if (name !== "style" && !fresh.hasAttribute(name)) old.removeAttribute(name);
  for (const { name, value } of fresh.attributes) if (name !== "style" && old.getAttribute(name) !== value) old.setAttribute(name, value);
  if (old.style.cssText !== fresh.style.cssText) old.style.cssText = fresh.style.cssText;
  const before = [...old.childNodes], after = [...fresh.childNodes];
  after.forEach((kid, i) => before[i] ? update(before[i], kid) : old.append(kid));
  before.slice(after.length).forEach(kid => kid.remove());
}

export async function usagePage() {
  const stamp = visit.now, first = await api("/usage");
  if (stamp !== visit.now) return;
  const body = content(first), problem = h("p", { class: "u-problem", role: "status" });
  page({ title: "Usage", kind: "plain u-app", sheet: h("div", { class: "u-page" },
    h("p", { class: "u-intro" }, "Counted on this computer, so looking here costs nothing. Free limits are counted in requests. Tokens are shown for information."),
    problem, body) });

  // Not awaited, so the page counts as open while this goes on.
  (async () => {
    while (true) {
      await new Promise(done => setTimeout(done, EVERY));
      if (stamp !== visit.now || !body.isConnected) return;
      if (document.hidden) continue;
      try {
        const fresh = await api("/usage");
        if (stamp !== visit.now || !body.isConnected) return;
        update(body, content(fresh));
        if (problem.textContent) problem.textContent = "";
      } catch (error) {
        if (stamp !== visit.now || !body.isConnected) return;
        const text = `${error.message} These are the last numbers that arrived.`;
        if (problem.textContent !== text) problem.textContent = text;
      }
    }
  })();
}
