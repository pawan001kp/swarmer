// Settings. Each tab is one function that fills the sheet.
import { api, attempt, h, loadDefaults, post, saved, session, sureButton, toast } from "./dom.js";
import { devicesTab } from "./devices.js";
import { serviceList } from "./services.js";
import { page, visit } from "./shell.js";
import { summaryList } from "./welcome.js";

const JOBS = {
  planner: "plans", easy: "quick answers", coder: "code", thinker: "hard thinking", writer: "writing", document: "documents",
  research: "looking things up", questioner: "questioning you", checker: "checks code", combiner: "combines the parts",
};
const row = (name, about, ...tools) => h("li", { class: "row" }, h("div", { class: "about" }, h("b", {}, name), about && h("span", { class: "soft" }, about)), tools);
const rows = items => h("ul", { class: "rows" }, items);
const redraw = () => openSettings(location.hash.split("/")[2]);

const TABS = {
  about: ["About you", async () => {
    const profile = await api("/profile").catch(error => { if (error.missing) return null; throw error; });
    if (!profile) return [h("p", {}, "This server doesn't have welcome questions yet. Update Swarmer to use them.")];
    const set = Object.keys(profile.answers || {}).length > 0;
    return [h("h2", {}, set ? "How Swarmer is set up for you" : "Nothing here yet"),
      set ? summaryList(profile.summary) : h("p", { class: "soft" }, "Answer a few short questions and Swarmer will adapt its tone, detail and choice of models to you."),
      h("p", { class: "buttons" }, h("a", { class: "btn", href: "#/welcome" }, set ? "Answer the questions again" : "Answer the questions"),
        set && sureButton("Clear this", "Clear it for good?", async () => { await api("/profile", { method: "DELETE" }); await loadDefaults(); toast("Cleared"); redraw(); })),
      h("p", { class: "soft" }, "Only you have this profile. It's stored on this server and shapes what models are told when you ask something.")];
  }],

  keys: ["AI services", async () => {
    const status = await api("/status"), guest = status.guest;
    return [h("h2", {}, "AI services"),
      h("p", { class: "soft" }, guest ? `You can ask ${guest.limit} times a day with the owner's keys, and have used ${guest.used}. Add your own free keys to use your own limits.`
        : "Your keys are stored encrypted on this computer. Keys in the .env file, and keys you share here, can be used by people you invite."),
      status.config_error && h("p", { class: "notice" }, status.config_error), serviceList(status, redraw)];
  }],

  models: ["Models", async () => {
    const status = await api("/status"), ready = status.models.filter(m => m.ready), off = status.models.filter(m => !m.ready);
    const usage = model => {
      const bar = model.limit && h("i", {}, h("b"));
      if (bar) bar.firstChild.style.width = Math.min(100, model.used / model.limit * 100) + "%";
      return h("div", { class: "meter" }, model.limit ? `${model.used} of ${model.limit}` : `${model.used} today`, bar);
    };
    const about = model => model.blocked ? `Resting: ${model.blocked}` : model.roles.map(role => JOBS[role]).filter(Boolean).join(", ");
    const errors = Object.entries(status.plugin_errors || {});
    return [status.config_error && h("p", { class: "notice" }, status.config_error),
      h("h2", {}, "Models"), h("p", { class: "soft" }, "What each model is good at, and its requests today. ", h("a", { href: "#/usage" }, "See everything you've used and what's left")),
      ready.length ? rows(ready.map(m => row(m.name, about(m), usage(m)))) : h("p", {}, "No models are connected yet. ", h("a", { href: "#/settings/keys" }, "Add a service first.")),
      off.length > 0 && [h("h2", {}, "Not connected"), h("p", { class: "soft" }, "These need a key for their service."), rows(off.map(m => row(m.name, about(m))))],
      h("h2", {}, "Tools"), h("p", { class: "soft" }, "Models can ask to use these while they work."),
      errors.map(([file, problem]) => h("p", { class: "notice" }, `${file} couldn't be loaded. ${problem}`)),
      rows(status.plugins.map(p => row(p.name.replace(/_/g, " "), p.about.split(". ")[0].replace(/\.$/, "") + (p.ask ? ". Asks you first." : "."))))];
  }],

  devices: ["Devices", devicesTab],

  files: ["Files", async () => {
    const files = await api("/files"), size = bytes => bytes > 1e6 ? (bytes / 1e6).toFixed(1) + " MB" : Math.ceil(bytes / 1e3) + " KB";
    const picker = h("input", { type: "file", hidden: true, onchange: attempt(async () => {
      if (!picker.files[0]) return;
      const form = new FormData();
      form.append("file", picker.files[0]);
      const { name } = await api("/files", { method: "POST", form });
      toast(`Uploaded ${name}`);
      redraw();
    }) });
    return [h("h2", {}, "Files"), h("p", { class: "soft" }, "Models can read these when you mention them by name. Only you can see them."),
      files.length ? rows(files.map(f => row(f.name, size(f.size), sureButton("Delete", "Delete for good?", async () => {
        await api("/files/" + encodeURIComponent(f.name), { method: "DELETE" });
        toast(`${f.name} deleted`);
        redraw();
      })))) : h("p", {}, "No files yet."),
      picker, h("p", {}, h("button", { type: "button", class: "btn", onclick: () => picker.click() }, "Upload a file"))];
  }],

  people: ["People", async () => {
    const people = await api("/people");
    const name = h("input", { required: true, autocomplete: "off", autocapitalize: "none" }), password = h("input", { required: true, minlength: "8", autocomplete: "off" });
    return [h("h2", {}, "People"), h("p", { class: "soft" }, "Everyone has their own chats. As the owner of this computer you could open the stored chats, so tell people that."),
      rows(people.map(p => row(p.name, p.admin ? "Owner" : null, !p.admin && sureButton("Remove", "Delete their chats too?", async () => {
        const { note } = await api("/people/" + p.id, { method: "DELETE" });
        toast([`${p.name} removed.`, note].filter(Boolean).join(" "));
        redraw();
      })))),
      h("h2", {}, "Add someone"), h("form", { class: "stack", onsubmit: attempt(async event => {
        event.preventDefault();
        await post("/people", { name: name.value, password: password.value });
        toast(`${name.value} can sign in now`);
        redraw();
      }) }, h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "First password, 8 or more characters", password, h("small", {}, "Tell it to them yourself. They can change it after signing in.")), h("p", {}, h("button", { class: "btn" }, "Add person")))];
  }, "owner"],

  account: ["Account", async () => {
    const old = h("input", { type: "password", required: true, autocomplete: "current-password" });
    const fresh = h("input", { type: "password", required: true, minlength: "8", autocomplete: "new-password" });
    const themes = [["", "Black"], ["light", "Light"], ["auto", "Same as this device"]], now = ["light", "auto"].includes(saved.get("theme")) ? saved.get("theme") : "";
    const choose = theme => { saved.set("theme", theme); if (theme) document.documentElement.dataset.theme = theme; else delete document.documentElement.dataset.theme; };
    return [h("h2", {}, "Look"), h("fieldset", { class: "ways" }, h("legend", { class: "offscreen" }, "Theme"), themes.map(([value, name]) =>
        h("label", {}, h("input", { type: "radio", name: "theme", value, checked: now === value, onchange: () => choose(value) }), h("span", {}, name)))),
      h("h2", {}, "Change password"), h("form", { class: "stack", onsubmit: attempt(async event => {
        event.preventDefault();
        await post("/password", { old: old.value, new: fresh.value });
        event.target.reset();
        toast("Password changed. Other devices were signed out.");
      }) }, h("label", { class: "field" }, "Current password", old), h("label", { class: "field" }, "New password, 8 or more characters", fresh), h("p", {}, h("button", { class: "btn" }, "Change password"))),
      h("h2", {}, "This device"), h("p", {}, `You're signed in as ${session.me.name}.`), h("p", {}, h("button", { type: "button", class: "btn plain", onclick: attempt(async () => {
        await post("/logout");
        session.me = null;
        history.replaceState(null, "", "#/");
        session.onSignedOut();
      }) }, "Sign out"))];
  }],
};

export async function openSettings(tab) {
  const stamp = ++visit.now;
  const tabs = Object.entries(TABS).filter(([, [, , who]]) => who !== "owner" || session.me.admin);
  if (!tabs.some(([id]) => id === tab)) tab = "keys";
  const content = await TABS[tab][1]();
  if (stamp !== visit.now) return;
  const nav = h("nav", { class: "tabs", "aria-label": "Settings" }, tabs.map(([id, [name]]) => h("a", { href: "#/settings/" + id, "aria-current": id === tab ? "page" : null }, name)));
  page({ title: "Settings", kind: "plain", band: nav, sheet: h("div", { class: "text settings" }, content) });
  const here = nav.querySelector("[aria-current]");
  nav.scrollLeft = here.offsetLeft - nav.clientWidth / 3;
}
