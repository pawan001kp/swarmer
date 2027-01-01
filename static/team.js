// The Team tab in Settings: who works here, hiring agents, adding models and AI services.
// Lists redraw on their own and the forms stay, so nothing that was typed gets lost.
import { api, attempt, h, post, session, sureButton, toast } from "./dom.js";
import { ROLE_COLOUR } from "./map.js";

const WORKERS = ["coder", "thinker", "writer", "document", "research", "easy"], QUALITY = ["questioner", "checker", "combiner"];
const MOST = 300; // model ids offered at once. Typing narrows them down
const handles = () => [0, 1, 2, 3].map(() => h("i", { class: "handle" }));
const nice = name => { const text = name.replace(/-/g, " "); return text[0].toUpperCase() + text.slice(1); };
const titleOf = person => person.added ? nice(person.title) : person.title;
const keysLink = text => h("a", { href: "#/settings/keys" }, text);
const options = (select, list, keep = select.value) => {
  select.replaceChildren(...list.map(([value, text]) => h("option", { value }, text)));
  select.value = list.some(([value]) => value === keep) ? keep : list[0]?.[0] ?? "";
};
const pick = (name, label, choices, now, change) => h("fieldset", { class: "ways" }, h("legend", { class: "offscreen" }, label), choices.map(([value, text]) =>
  h("label", {}, h("input", { type: "radio", name, value, checked: value === now, onchange: change }), h("span", {}, text))));
const picked = box => box.querySelector(":checked")?.value;
const ticks = (team, label, on = []) => h("fieldset", { class: "t-jobs" }, h("legend", {}, label), h("div", {}, team.staff.filter(person => !person.added).map(person =>
  h("label", { class: "check" }, h("input", { type: "checkbox", value: person.id, checked: on.includes(person.id) }), h("span", {}, person.title)))));
const ticked = box => [...box.querySelectorAll(":checked")].map(input => input.value);
const ORDER = [["first", "Ask it first"], ["backup", "Keep it as a backup"]];

/** Send a form once. A problem is written under the form, and what was typed stays. */
const sending = (button, message, busy, send) => async event => {
  event.preventDefault();
  if (button.disabled) return;
  const label = button.textContent;
  button.disabled = true;
  button.textContent = busy;
  message.className = "message";
  message.textContent = "";
  let after;
  try { after = await send(); }
  catch (error) { message.className = "message bad"; message.textContent = error.message; }
  button.disabled = false;
  button.textContent = label;
  after?.();
};

function card(person, edit, letGo) {
  const ready = [...new Set(person.models.filter(model => model.ready).map(model => model.name))], owner = session.me.admin;
  const colour = ROLE_COLOUR[person.added ? person.like : person.id] || (person.id === "planner" ? "white" : "cyan");
  return h("li", { class: `t-card ${colour}` }, handles(), h("h4", {}, titleOf(person)), h("p", {}, person.about),
    h("p", { class: "soft" }, ready.length ? `Works on: ${ready[0]}` : ["No model connected yet. ", keysLink("Connect a service")],
      ready.length > 1 && [h("br"), `Covered by: ${ready.slice(1, 3).join(", ")}`]),
    person.added && h("p", { class: "soft" }, "To ask them directly, start a question with ", h("b", { class: "t-at" }, "@" + person.id), "."),
    person.added && owner && h("div", { class: "t-do" }, h("button", { type: "button", class: "btn plain", "aria-label": `Edit ${titleOf(person)}`, onclick: () => edit(person) }, "Edit"),
      sureButton("Let go", "Let go for good?", () => letGo(person))));
}

/** Every connected AI as an employee, refreshed while the page is open. */
function employees(team) {
  const list = h("ul", { class: "t-cards" }), sum = h("p", { class: "soft", role: "status" }), cards = new Map();
  const job = id => team.staff.find(person => person.id === id), title = id => job(id) ? titleOf(job(id)) : nice(id);
  const good = { speed: "Quick worker", care: "Careful with hard problems" };
  function make(one) {
    const mark = h("p", { class: "t-state" }), work = h("p", { class: "t-work" }), count = h("p", { class: "soft" });
    const jobs = [...one.agents, ...one.jobs].map(title), main = job(one.agents[0] || one.jobs[0]);
    const el = h("li", { class: `t-card ${ROLE_COLOUR[main?.added ? main.like : main?.id] || "cyan"}` }, handles(), h("h4", {}, one.name),
      h("p", {}, h("b", {}, one.backup ? "Stand-in for everyone" : jobs[0] || "Waiting for a job"), jobs.length > 1 && !one.backup && h("span", { class: "soft" }, `, also ${jobs.slice(1, 4).join(", ")}`)),
      h("p", { class: "soft" }, [good[one.good_for], one.service].filter(Boolean).join(". ")), mark, work, count);
    list.append(el);
    return { el, mark, work, count };
  }
  async function look() {
    const now = await api("/team/now");
    for (const one of now) {
      if (!cards.has(one.id)) cards.set(one.id, make(one));
      const { el, mark, work, count } = cards.get(one.id), busy = one.doing.length > 0;
      el.classList.toggle("busy", busy);
      mark.textContent = busy ? "Working" : one.resting ? "Resting" : "Free";
      work.textContent = busy ? one.doing.map(d => d.mine ? `${title(d.role)}: ${d.part || "your question"} (${d.seconds} s)` : "Someone else's question").join("; ") : one.resting || "";
      count.textContent = `${one.today} requests today${one.left == null ? "" : `, ${one.left} left`}`;
    }
    for (const [id, { el }] of cards) if (!now.some(one => one.id === id)) { el.remove(); cards.delete(id); }
    const busy = now.filter(one => one.doing.length).length;
    const text = now.length ? `${now.length} on the team, ${busy} working now.` : "Nobody yet. Connect an AI service to hire your first ones.";
    if (sum.textContent !== text) sum.textContent = text;
  }
  const again = () => setTimeout(async () => {
    if (!list.isConnected) return;
    if (!document.hidden) await look().catch(() => {});
    again();
  }, 2000);
  look().catch(error => { sum.textContent = error.message; }).finally(again);
  return [h("h2", {}, "AI employees"), h("p", { class: "soft" }, "Each AI gets work that suits it. This shows who is doing what right now."), sum, list];
}

// OpenAI-compatible services that only need a key. Anything else can be typed.
const KNOWN = [["OpenAI", "https://api.openai.com/v1"], ["Anthropic (Claude)", "https://api.anthropic.com/v1"], ["DeepSeek", "https://api.deepseek.com/v1"],
  ["Mistral", "https://api.mistral.ai/v1"], ["xAI (Grok)", "https://api.x.ai/v1"], ["Together AI", "https://api.together.xyz/v1"],
  ["Cerebras", "https://api.cerebras.ai/v1"], ["Hugging Face", "https://router.huggingface.co/v1"]];

/** Models on the computer that runs Swarmer: download one, and it answers when no online service can. */
function localSection(changed) {
  const box = h("div", { class: "p-list", role: "group", "aria-label": "Models on this computer" }), state = h("p", { class: "message", role: "status" });
  const bar = h("progress", { max: "100", value: "0", hidden: true, "aria-label": "Download" });
  const other = h("input", { maxlength: "200", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "qwen2.5:3b" });
  let timer, was;
  const act = (path, body) => attempt(async () => { await post("/local/" + path, body); await look(); if (path !== "pull") await changed(); });
  const form = h("form", { class: "stack t-form", onsubmit: event => { event.preventDefault(); if (other.value.trim()) act("pull", { model: other.value.trim() })(); } },
    h("label", { class: "field" }, "Another model from Ollama", other, h("small", {}, "With 8 GB of memory, stay under about 3 GB.")), h("p", {}, h("button", { class: "btn plain" }, "Download")));
  async function look() {
    clearTimeout(timer);
    const now = await api("/local"), pull = now.pull, busy = pull?.state === "working";
    const have = new Set(now.models.map(m => m.id));
    bar.hidden = !busy;
    if (busy) bar.value = pull.percent;
    state.className = pull?.state === "failed" ? "message bad" : "message";
    state.textContent = !pull ? "" : busy ? `Downloading ${pull.id}: ${pull.percent}%. You can leave this page.` : pull.state === "done" ? `${pull.id} is ready and is now a backup.` : pull.message;
    form.hidden = !now.running || busy;
    const row = (m, about, ...buttons) => h("li", { class: "row" }, h("div", { class: "about" }, h("b", {}, m.id), h("span", { class: "soft" }, about)), h("div", { class: "t-do" }, buttons));
    box.replaceChildren(...(!now.running ? [h("p", {}, "Ollama isn't running on the computer that runs Swarmer. Install it from ",
      h("a", { href: "https://ollama.com/download", target: "_blank", rel: "noopener" }, "ollama.com"), ". On the server laptop, SERVER-LAPTOP-setup.sh can do it."),
      h("button", { type: "button", class: "btn plain", onclick: attempt(look) }, "Check again")] : [h("ul", { class: "rows" },
      now.models.map(m => row(m, `${m.size} GB. ${m.backup ? "Answers when online services can't." : "Not used as a backup."}`,
        h("button", { type: "button", class: "btn plain", onclick: act("backup", { model: m.id, on: !m.backup }) }, m.backup ? "Stop using" : "Use as backup"),
        sureButton("Delete", "Delete from the disk?", act("remove", { model: m.id })))),
      now.suggested.filter(m => !have.has(m.id)).map(m => row(m, `${m.size} GB. ${m.about}`,
        !busy && h("button", { type: "button", class: "btn", onclick: act("pull", { model: m.id }) }, "Download"))),
      ), now.free != null && h("p", { class: "soft" }, `${now.free} GB free on this computer.`),
      busy && h("button", { type: "button", class: "btn plain", onclick: act("stop", {}) }, "Stop the download")].filter(Boolean)));
    if (was === "working" && pull.state === "done") await changed();
    was = pull?.state;
    if (busy) timer = setTimeout(() => { if (box.isConnected) look().catch(() => { timer = setTimeout(() => box.isConnected && look().catch(() => {}), 5000); }); }, 1500);
  }
  look().catch(error => { state.textContent = error.message; });
  return [h("h2", {}, "A backup on this computer"), h("p", { class: "soft" }, "Download a small model once. When every online service fails or is used up, it answers instead, even without internet. It is slower and weaker than the online ones."),
    box, state, bar, form];
}

export async function teamTab() {
  let team = await api("/team");
  const owner = session.me.admin;
  const notes = h("div", { class: "p-list t-notes" }), staffBox = h("div", { class: "t-staff" });
  const heading = h("h2", { tabindex: "-1" }, "Your team");
  let drawForms = () => {}, edit, letGo;

  function draw() {
    const find = ids => ids.map(id => team.staff.find(person => person.id === id)).filter(Boolean);
    const groups = [["Lead", find(["planner"])], ["Workers", [...find(WORKERS), ...team.staff.filter(person => person.added)]], ["Quality", find(QUALITY)]];
    notes.replaceChildren(...team.notes.map(note => h("p", { class: "notice" }, note)));
    staffBox.replaceChildren(...groups.map(([name, people]) => h("section", {}, h("h3", {}, name), h("ul", { class: "t-cards" }, people.map(person => card(person, edit, letGo))))));
    drawForms();
  }
  const reload = async () => { team = await api("/team"); draw(); };
  const intro = [notes, heading, h("p", { class: "soft" }, "Each AI agent here has a job, like people in a small company. The manager reads your question and decides who works on it."), staffBox, h("section", {}, employees(team))];
  if (!owner) { draw(); return intro; }

  // Hiring -------------------------------------------------------------------------
  let editing = null;
  const hireTitle = h("h2", {}), hireMessage = h("p", { class: "message", role: "alert" }), hire = h("button", { class: "btn" });
  const name = h("input", { required: true, maxlength: "40", autocomplete: "off", placeholder: "Legal expert" });
  const about = h("input", { required: true, maxlength: "200", autocomplete: "off", placeholder: "Explains Indian law in simple words" });
  const how = h("textarea", { rows: "5", maxlength: "4000", placeholder: "Name the law you rely on. Say when someone should see a lawyer." });
  const like = h("select", {}), model = h("select", {});
  const cancel = h("button", { type: "button", class: "btn plain", onclick: () => { fill(null); heading.focus(); } }, "Cancel");
  function modelChoices(keep) {
    const gone = keep && team.models.find(m => m.id === keep && !m.ready);
    options(model, [["", "The usual ones"], ...team.models.filter(m => m.ready).map(m => [m.id, m.name]), ...(gone ? [[gone.id, `${gone.name} (not connected)`]] : [])], keep);
  }
  function fill(person) {
    editing = person?.id || null;
    hireTitle.textContent = person ? `Edit ${titleOf(person)}` : "Hire an agent";
    hire.textContent = person ? "Save changes" : "Hire";
    cancel.hidden = !person;
    name.value = person ? titleOf(person) : "";
    name.readOnly = !!person;
    about.value = person?.about || "";
    how.value = person?.instructions || "";
    hireMessage.textContent = "";
    like.value = person?.like || "thinker";
    modelChoices(person?.model || "");
  }
  edit = person => { fill(person); hireTitle.scrollIntoView({ block: "start" }); about.focus({ preventScroll: true }); };
  letGo = async person => {
    await api("/team/agents/" + encodeURIComponent(person.id), { method: "DELETE" });
    toast(`${titleOf(person)} doesn't work here any more`);
    if (editing === person.id) fill(null);
    await reload();
    heading.focus({ preventScroll: true });
  };
  const hireForm = h("form", { class: "stack t-form", onsubmit: sending(hire, hireMessage, "Saving", async () => {
    const called = name.value.trim(), was = editing;
    const { id } = await api("/team/agents/" + encodeURIComponent(was || called.replace(/[/\\.]+/g, " ")), { method: "PUT",
      body: { about: about.value, instructions: how.value, like: like.value, model: model.value || null, ...(!was && { new: true }) } });
    toast(was ? "Changes saved" : `${nice(id)} is hired. Start a question with @${id} to ask them directly`);
    await reload();
    return () => { fill(null); heading.focus(); };
  }) },
    h("label", { class: "field" }, "Name", name),
    h("label", { class: "field" }, "What is it for?", about, h("small", {}, "The manager reads this to decide when to use it.")),
    h("label", { class: "field" }, "How should it work? (optional)", how),
    h("label", { class: "field" }, "Works like", like, h("small", {}, "It gets the same models as this colleague.")),
    h("label", { class: "field" }, "Model", model), hireMessage, h("p", { class: "buttons" }, hire, cancel));

  // How many -----------------------------------------------------------------------
  const count = pick("t-parts", "How many agents can work on one question", [2, 3, 4, 5, 6, 7, 8].map(n => [String(n), String(n)]), String(team.parts), attempt(async () => {
    try {
      const parts = Number(picked(count));
      await api("/team/parts", { method: "PUT", body: { parts } });
      team.parts = parts;
      toast(`Up to ${parts} agents can work on one question`);
    } catch (error) { count.querySelector(`[value="${team.parts}"]`).checked = true; throw error; }
  }));
  count.classList.add("t-count");

  // Models -------------------------------------------------------------------------
  const service = h("select", { required: true, onchange: () => offer() }), list = h("datalist", { id: "t-models" });
  const wanted = h("input", { required: true, maxlength: "200", list: "t-models", autocomplete: "off", autocapitalize: "none", spellcheck: "false", oninput: () => { if (offered.length > MOST) suggest(); } });
  const called = h("input", { maxlength: "60", autocomplete: "off" }), listNote = h("small", { role: "status" }), costs = h("p", { class: "notice", hidden: true }, "On OpenRouter, a model can cost money unless its id ends in \":free\".");
  const jobs = ticks(team, "Which jobs should it do?"), order = pick("t-first", "When to use it", ORDER, "first");
  const test = h("button", { class: "btn" }, "Test and add"), modelMessage = h("p", { class: "message", role: "status" });
  const noService = h("p", {}, "No AI service is connected yet. ", keysLink("Connect one first.")), modelsBox = h("div", { class: "p-list" });
  let offered = [], asked = 0;

  function suggest() {
    const words = wanted.value.trim().toLowerCase();
    list.replaceChildren(...offered.filter(id => id.toLowerCase().includes(words)).slice(0, MOST).map(id => h("option", { value: id })));
  }
  async function offer() {
    const turn = ++asked, id = service.value;
    offered = [];
    suggest();
    costs.hidden = id !== "openrouter";
    listNote.textContent = id ? "Getting the list of models" : "Choose a service first.";
    if (!id) return;
    let note;
    try {
      const { models, have } = await api(`/team/services/${encodeURIComponent(id)}/models`);
      if (turn !== asked) return;
      offered = models.filter(model => !have.includes(model));
      note = offered.length ? `${offered.length} to choose from. Type a few letters to search, or type an id yourself.` : models.length ? "You already have every model on its list. You can still type an id." : "This service didn't send a list. Type the model's id yourself.";
    } catch (error) { note = `${error.message} You can still type the model's id.`; }
    if (turn !== asked) return;
    suggest();
    listNote.textContent = note;
  }
  const modelForm = h("form", { class: "stack t-form", onsubmit: sending(test, modelMessage, "Testing the model", async () => {
    modelMessage.textContent = "Swarmer is asking it a short question. This can take a minute.";
    const { message } = await post("/team/models", { provider: service.value, model: wanted.value.trim(), name: called.value.trim(), jobs: ticked(jobs), first: picked(order) === "first", good_for: null });
    offered = offered.filter(id => id !== wanted.value.trim());
    wanted.value = called.value = "";
    for (const box of jobs.querySelectorAll(":checked")) box.checked = false;
    suggest();
    modelMessage.textContent = `Added. ${message || ""}`;
    await reload();
  }) },
    h("label", { class: "field" }, "Service", service), costs,
    h("label", { class: "field" }, "Model", wanted, listNote), list,
    h("label", { class: "field" }, "Name to show (optional)", called),
    jobs, h("p", { class: "soft" }, "Leave all of them empty to keep it for an agent you hire."), h("div", {}, order), modelMessage, h("p", {}, test));

  /** The server lists models in the order they're asked. One that stands before every built-in model is asked first. */
  const isFirst = m => m.jobs.every(job => {
    const line = team.staff.find(person => person.id === job).models.map(x => x.id);
    return line.slice(0, line.indexOf(m.id)).every(id => team.models.find(x => x.id === id)?.added);
  });
  function modelRow(m) {
    const change = h("button", { type: "button", class: "btn plain", "aria-expanded": "false", "aria-label": `Change the jobs of ${m.name}`, onclick: () => show(form.hidden) }, "Change jobs");
    const boxes = ticks(team, `Jobs of ${m.name}`, m.jobs), when = pick("t-first-" + m.id, "When to use it", ORDER, isFirst(m) ? "first" : "backup");
    const save = h("button", { class: "btn" }, "Save jobs"), message = h("p", { class: "message", role: "alert" });
    const form = h("form", { class: "stack t-change", hidden: true, onsubmit: sending(save, message, "Saving", async () => {
      await api("/team/models/" + encodeURIComponent(m.id), { method: "PUT", body: { jobs: ticked(boxes), first: picked(when) === "first" } });
      toast(`Jobs of ${m.name} saved`);
      await reload();
      modelsBox.querySelector(`[data-model="${CSS.escape(m.id)}"] button`)?.focus({ preventScroll: true });
    }) }, boxes, h("div", {}, when), message, h("p", {}, save));
    const show = open => { form.hidden = !open; change.setAttribute("aria-expanded", open); };
    const from = team.services.find(s => s.id === m.provider)?.label || m.provider;
    const doing = m.jobs.map(job => team.staff.find(person => person.id === job).title).join(", ") || "No jobs of its own";
    return h("li", { class: "row", "data-model": m.id }, h("div", { class: "about" }, h("b", {}, m.name), h("span", { class: "soft" }, `${from}${m.ready ? "" : ", not connected"}. ${doing}.${m.tools ? "" : " Can't use plugins."}`)),
      h("div", { class: "t-do" }, change, sureButton("Remove", "Remove for good?", async () => {
        await api("/team/models/" + encodeURIComponent(m.id), { method: "DELETE" });
        toast(`${m.name} removed`);
        await reload();
        modelsTitle.focus({ preventScroll: true });
      })), form);
  }
  const modelsTitle = h("h3", { class: "p-sub", tabindex: "-1" }, "Models you added");

  // Services -----------------------------------------------------------------------
  const label = h("input", { required: true, maxlength: "40", autocomplete: "off" }), address = h("input", { required: true, type: "url", autocomplete: "off", placeholder: "https://api.example.com/v1" });
  const known = h("select", { onchange: () => { const found = KNOWN.find(([name]) => name === known.value); label.value = found?.[0] || ""; address.value = found?.[1] || ""; (found ? secret : label).focus(); } },
    [["", "Something else"], ...KNOWN.map(([name]) => [name, name])].map(([value, text]) => h("option", { value }, text)));
  const secret = h("input", { type: "password", autocomplete: "off", spellcheck: "false" });
  const needsKey = h("input", { type: "checkbox", checked: true }), trusted = h("input", { type: "checkbox" });
  const addService = h("button", { class: "btn" }, "Add service"), serviceMessage = h("p", { class: "message", role: "status" }), servicesBox = h("div", { class: "p-list" });
  const serviceForm = h("form", { class: "stack t-form", onsubmit: sending(addService, serviceMessage, "Saving", async () => {
    const key = needsKey.checked, typed = key && secret.value.trim();
    const { id } = await post("/team/services", { label: label.value.trim(), address: address.value.trim(), private: trusted.checked, needs_key: key });
    let problem = "";
    if (typed) try { await api("/keys/" + encodeURIComponent(id), { method: "PUT", body: { key: typed } }); } catch (error) { problem = error.message + " "; }
    serviceForm.reset();
    needsKey.checked = true;
    serviceMessage.replaceChildren(problem, ...(key && (!typed || problem) ? ["Saved. Now add its key under ", keysLink("AI services"), ", then come back and add a model."] : ["Saved. Now choose it under \"Add a model\" above."]));
    await reload();
  }) },
    h("label", { class: "field" }, "Service", known),
    h("label", { class: "field" }, "Name", label), h("label", { class: "field" }, "Address", address, h("small", {}, "The service has to be OpenAI-compatible. Its own help page lists this address.")),
    h("div", {}, h("label", { class: "check" }, needsKey, h("span", {}, "It needs a key")), h("label", { class: "check" }, trusted, h("span", {}, "I trust it with private chats"))),
    h("label", { class: "field" }, "API key", secret, h("small", {}, "Stored encrypted on this server. Most of these services charge for use.")),
    serviceMessage, h("p", {}, addService));
  const serviceRow = s => h("li", { class: "row" }, h("div", { class: "about" }, h("b", {}, s.label),
    h("span", { class: "soft" }, s.address), h("span", { class: "soft" }, s.ready ? "Connected." : ["Not connected. ", keysLink("Add its key")], s.private && " Used in private chats.")),
  sureButton("Remove", "Remove its models too?", async () => {
    await api("/team/services/" + encodeURIComponent(s.id), { method: "DELETE" });
    toast(`${s.label} removed`);
    await reload();
    fold.querySelector("summary").focus({ preventScroll: true });
  }));
  const fold = h("details", { class: "p-fold p-setup" }, h("summary", {}, "Add another AI service"),
    h("p", { class: "soft" }, "For a service that isn't under AI services yet, or a model server at home."), serviceForm, servicesBox);

  drawForms = () => {
    options(like, WORKERS.map(id => [id, team.staff.find(person => person.id === id).title]));
    modelChoices(model.value);
    const ready = team.services.filter(s => s.ready), before = service.value;
    options(service, [["", "Choose a service"], ...ready.map(s => [s.id, s.label])]);
    if (service.value !== before) offer();
    modelForm.hidden = !ready.length;
    noService.hidden = ready.length > 0;
    const mine = team.models.filter(m => m.added), own = team.services.filter(s => s.added);
    modelsBox.replaceChildren(mine.length ? h("ul", { class: "rows" }, mine.map(modelRow)) : h("p", { class: "soft" }, "None yet."));
    servicesBox.replaceChildren(...(own.length ? [h("h3", { class: "p-sub" }, "Services you added"), h("ul", { class: "rows" }, own.map(serviceRow))] : []));
  };
  draw();
  fill(null);
  offer();
  return [...intro, hireTitle, hireForm,
    h("h2", {}, "How many can work on one question"), h("div", {}, count), h("p", { class: "soft" }, "More agents can split bigger work, but they use up free limits faster."),
    h("h2", {}, "Add a model"), h("p", { class: "soft" }, "Use any model from a service you connected. Swarmer tests it before it joins the team."), noService, modelForm, modelsTitle, modelsBox, fold, ...localSection(reload)];
}
