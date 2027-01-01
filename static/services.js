// Connecting AI services: used on the first run and in settings.
import { ApiError, api, h, icon, plural, post, session, toast } from "./dom.js";
import { page, visit } from "./shell.js";

/** Try the key, then save it. Older servers can't test keys, so there it's only saved. */
async function testAndSave(provider, key, shared) {
  try {
    const result = await post(`/keys/${provider.id}/test`, { key });
    if (!result.ok) return result;
  } catch (error) {
    if (!(error instanceof ApiError && error.missing)) throw error;
  }
  await saveKey(provider, key, shared);
  return { ok: true };
}
const saveKey = (provider, key, shared) => api("/keys/" + provider.id, { method: "PUT", body: { key, ...(session.me.admin && { shared }) } });

function stateOf(provider) {
  if (provider.mine) return "Connected with your own key";
  if (provider.shared) return session.me.admin ? "Connected for everyone here" : "Connected with the owner's key";
  if (provider.owner_only) return "Set up in the .env file";
  return null;
}

/** One service: what it's for, where to get a key, and a box to paste it. `changed` runs after a save or removal. */
function serviceRow(provider, changed, startOpen = false) {
  const state = stateOf(provider);
  const input = h("input", { type: "password", autocomplete: "off", spellcheck: "false", required: true, placeholder: "Paste your key" });
  const share = h("input", { type: "checkbox" });
  const message = h("p", { class: "message", role: "alert" });
  const go = h("button", { class: "btn" }, "Test and save");
  const anyway = h("button", { type: "button", class: "btn plain", hidden: true, onclick: () => save(true) }, "Save without testing");

  async function save(skipTest = false) {
    const key = input.value.trim();
    if (!key) return input.focus();
    go.disabled = anyway.disabled = true;
    message.className = "message";
    message.textContent = skipTest ? "" : "Testing the key...";
    try {
      const result = skipTest ? (await saveKey(provider, key, share.checked), { ok: true }) : await testAndSave(provider, key, share.checked);
      if (result.ok) { input.value = ""; toast(`${provider.label} is connected`); return await changed(); }
      message.textContent = result.message || "The service didn't accept this key. Check that you copied all of it.";
      anyway.hidden = false;
    } catch (error) {
      message.textContent = error.message;
    } finally {
      go.disabled = anyway.disabled = false;
    }
    message.className = "message bad";
  }

  const form = h("form", { class: "keyform", hidden: !startOpen, onsubmit: event => { event.preventDefault(); save(); } },
    provider.signup && h("p", {}, h("a", { href: provider.signup, target: "_blank", rel: "noopener noreferrer" }, `Get a free key from ${provider.label}`), " (opens in a new tab), then paste it here."),
    h("label", { class: "field" }, "Key", input),
    session.me.admin && h("label", { class: "check" }, share, h("span", {}, "Let people I invite use this key too, up to a daily limit")),
    message, h("div", { class: "buttons" }, go, anyway));
  const invite = provider.mine ? "Change key" : provider.shared && !session.me.admin ? "Use my own key" : provider.shared ? "Change key" : "Add a key";
  const opener = h("button", { type: "button", class: "btn plain", "aria-expanded": String(startOpen), onclick: () => {
    form.hidden = !form.hidden;
    opener.textContent = form.hidden ? invite : "Close";
    opener.setAttribute("aria-expanded", String(!form.hidden));
    if (!form.hidden) input.focus();
  } }, startOpen ? "Close" : invite);

  return h("li", { class: "service" + (state ? " on" : "") },
    h("div", { class: "row" }, h("i", { class: "dot" }, state && icon("tick")),
      h("div", { class: "about" }, h("b", {}, provider.label), provider.recommended && !state && h("em", {}, "Recommended"),
        h("span", { class: "soft" }, state ? state + "." : provider.why)),
      (provider.mine || provider.saved) && h("button", { type: "button", class: "btn danger", onclick: async () => {
        try { await api("/keys/" + provider.id, { method: "PUT", body: { key: "" } }); toast(`${provider.label} key removed`); await changed(); } catch (error) { toast(error.message); }
      } }, "Remove"),
      !provider.owner_only && opener),
    !provider.owner_only && form);
}

/** Models on this computer need no key, only a program that runs them. */
function localRow(provider) {
  const result = h("p", { class: "message", role: "status" });
  const check = h("button", { type: "button", class: "btn plain", onclick: async () => {
    result.textContent = "Looking for it...";
    try { result.textContent = (await post(`/keys/${provider.id}/test`, { key: "" })).message; } catch (error) { result.textContent = error.message; }
  } }, "Check");
  return h("li", { class: "service" }, h("div", { class: "row" }, h("i", { class: "dot" }),
    h("div", { class: "about" }, h("b", {}, provider.label), h("span", { class: "soft" }, provider.why, " ",
      provider.signup && h("a", { href: provider.signup, target: "_blank", rel: "noopener noreferrer" }, "Where to get it")), result), check));
}

export function serviceList(status, changed, { openFirst = false } = {}) {
  const list = status.providers.filter(p => p.needs_key).sort((a, b) => !!b.recommended - !!a.recommended);
  const first = openFirst ? list.find(p => !stateOf(p) && !p.owner_only) : null;
  const local = status.providers.filter(p => !p.needs_key && p.why);
  return h("ul", { class: "services" }, list.map(p => serviceRow(p, changed, p === first)), local.map(localRow));
}

export const connected = status => status.models.some(m => m.ready && status.providers.find(p => p.id === m.provider)?.needs_key);

/** The first-run step. One service is enough to start. */
export async function connectPage() {
  const stamp = visit.now, status = await api("/status");
  if (stamp !== visit.now) return;
  const ready = status.models.filter(m => m.ready).length, works = connected(status);
  page({ title: "Connect a service", kind: "plain", sheet: h("div", { class: "text" },
    h("h2", { class: "question" }, works ? "You can start asking now" : "Connect an AI service"),
    h("p", {}, works
      ? `${plural(ready, "model")} can answer. Every service you add gives the team more models and more free questions a day.`
      : "Swarmer asks AI models that run at these services. Each gives you a free key. It works like a password, so keep it to yourself. One is enough to start, and you can add more later."),
    works && h("p", {}, h("a", { class: "btn", href: "#/" }, "Start asking")),
    serviceList(status, async () => { if (stamp === visit.now) { visit.now++; await connectPage(); } }, { openFirst: !works }),
    !works && h("p", {}, h("a", { href: "#/" }, "Skip for now"))) });
}
