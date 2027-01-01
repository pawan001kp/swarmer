// The Plugins tab in Settings: skills, MCP servers and the built-in tools. Each list redraws on its own, so nothing jumps.
import { api, attempt, h, plural, post, session, sureButton, toast } from "./dom.js";
import { forgetSkills } from "./ask.js";
import { codeBlock } from "./markdown.js";

const SKILL_EXAMPLE = `---
name: release-notes
description: Turn a list of changes into short release notes
argument-hint: paste the changes
---
Write release notes for people who use the program, not for its developers.

1. Start with the one change that matters most to them.
2. Put the rest in a short list. Leave out what nobody will notice.
3. If something must be done after updating, say so at the end.
`;
const MCP_EXAMPLE = `{
  "mcpServers": {
    "documents": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/you/Documents"]
    }
  }
}`;
const STATES = {
  ready: ["Ready", "green"], resting: ["Resting. It starts when a model needs it", "cyan"], starting: ["Starting", "brown"],
  off: ["Switched off", ""], problem: ["Not working", "red"],
};
const asksFirst = () => h("em", { class: "p-asks" }, "Asks you first");
const sentence = text => { const first = (text || "").split(". ")[0].replace(/\.$/, ""); return first && first + "."; };
const toolList = tools => h("ul", { class: "rows" }, tools.map(tool => h("li", { class: "row p-tool" },
  h("div", { class: "about" }, h("b", {}, tool.name.replace(/_/g, " ")), h("span", { class: "soft" }, sentence(tool.about))), (tool.ask || tool.asks) && asksFirst())));

/** A dialog that removes itself when it closes. `fill` gets a function that closes it. */
function dialog(title, fill) {
  const box = h("dialog", { class: "p-dialog", "aria-label": title, onclose: () => box.remove() });
  box.append(h("h2", {}, title), ...fill(() => box.close()));
  document.body.append(box);
  box.showModal();
}

const showText = attempt(async name => {
  const { text } = await api("/skills/" + encodeURIComponent(name));
  dialog("/" + name, close => [h("pre", { class: "p-text", tabindex: "0", role: "region", "aria-label": "Instructions" }, text),
    h("div", { class: "ends" }, h("button", { type: "button", class: "btn", onclick: close }, "Close"))]);
});

function addSkill(done) {
  dialog("Add a skill", close => {
    const problem = h("p", { class: "bad message", role: "alert" }), save = h("button", { class: "btn" }, "Add skill");
    const text = h("textarea", { class: "p-write", rows: "12", required: true, spellcheck: "false", autocapitalize: "none" });
    text.value = SKILL_EXAMPLE;
    const file = h("input", { type: "file", accept: ".md,text/markdown,text/plain", hidden: true, onchange: async () => {
      if (!file.files[0]) return;
      try { text.value = await file.files[0].text(); problem.textContent = ""; text.focus(); text.setSelectionRange(0, 0); text.scrollTop = 0; }
      catch { problem.textContent = "That file couldn't be read."; }
      file.value = "";
    } });
    return [h("form", { onsubmit: async event => {
      event.preventDefault();
      problem.textContent = "";
      save.disabled = true;
      try {
        const { name } = await post("/skills", { text: text.value });
        close();
        toast(`Added. Type /${name} to use it`);
        await done();
      } catch (error) { // a message at the bottom of the page would be behind this dialog
        if (save.isConnected) problem.textContent = error.message;
        else toast(error.message);
      } finally { save.disabled = false; }
    } },
      h("p", { class: "soft" }, "The name is what you type after the slash. The description tells Swarmer when to pick it. This is the same SKILL.md format that Claude Code uses."),
      h("label", { class: "field" }, "Skill", text), problem,
      h("div", { class: "ends" }, h("button", { type: "button", class: "btn plain p-left", onclick: () => file.click() }, "Open a .md file"), file,
        h("button", { type: "button", class: "btn plain", onclick: close }, "Cancel"), save))];
  });
}

function skillRow(skill, reload) {
  const use = h("input", { type: "checkbox", role: "switch", checked: skill.on, "aria-label": `Use /${skill.name}`, onchange: async () => {
    use.disabled = true;
    try { await api("/skills/" + encodeURIComponent(skill.name), { method: "PUT", body: { on: use.checked } }); forgetSkills(); }
    catch (error) { use.checked = !use.checked; toast(error.message); }
    use.disabled = false;
    use.focus({ preventScroll: true });
  } });
  return h("li", { class: "row p-skill" }, h("div", { class: "about" }, h("b", { class: "p-name" }, "/" + skill.name),
    h("span", { class: "soft" }, skill.auto ? skill.about : `${skill.about.replace(/\.$/, "")}. Only runs when you type it.`)),
  h("div", { class: "p-do" }, h("button", { type: "button", class: "quiet", "aria-label": `View the text of /${skill.name}`, onclick: () => showText(skill.name) }, "View text"),
    skill.own && sureButton("Remove", "Remove for good?", async () => {
      await api("/skills/" + encodeURIComponent(skill.name), { method: "DELETE" });
      toast(`/${skill.name} removed`);
      await reload();
    })), h("label", { class: "p-switch" }, use));
}

function serverCard(server, opened) {
  const [words, colour] = STATES[server.state] || [server.state, ""], owner = session.me.admin;
  const who = [server.kind === "web" ? "On the web" : owner ? "A program on the server laptop" : "Runs on the server",
    owner && (server.everyone ? "people you invite can use it" : "only you can use it"), server.private ? "also works in private chats" : "not used in private chats"];
  const tools = server.tools.length > 0 && h("details", { class: "p-fold", open: opened.has(server.name), ontoggle: () => opened[tools.open ? "add" : "delete"](server.name) },
    h("summary", {}, plural(server.tools.length, "tool")), toolList(server.tools));
  return h("li", { class: "p-card" }, h("div", { class: "p-head" }, h("h3", {}, server.name), h("span", { class: `p-state ${colour}` }, h("i"), words)),
    h("p", { class: "soft" }, who.filter(Boolean).join(", ") + "."), server.problem && h("p", { class: "p-problem" }, server.problem), tools);
}

export async function pluginsTab() {
  const skillsBox = h("div", { class: "p-list" }), serversBox = h("div", { class: "p-list" }), toolsBox = h("div", { class: "p-list" });
  const owner = session.me.admin, opened = new Set();
  let shown = "", looks = 0, timer;

  const loadSkills = async () => {
    const { skills } = await api("/skills");
    skillsBox.replaceChildren(skills.length ? h("ul", { class: "rows" }, skills.map(skill => skillRow(skill, skillsChanged))) : h("p", {}, "No skills yet."));
  };
  const skillsChanged = () => { forgetSkills(); return loadSkills(); };

  function showPlugins(found) {
    const text = JSON.stringify(found);
    if (text !== shown) {
      shown = text;
      serversBox.replaceChildren(found.mcp.length ? h("ul", { class: "p-cards" }, found.mcp.map(server => serverCard(server, opened)))
        : h("p", {}, owner ? "None yet. Here's how to add the first one." : "The owner hasn't added one that you can use."));
      toolsBox.replaceChildren(...Object.entries(found.errors || {}).map(([file, problem]) => h("p", { class: "notice" }, `${file} couldn't be loaded. ${problem}`)), toolList(found.tools));
    }
    // A server that is starting is ready or has failed within about half a minute, so look again a few times.
    clearTimeout(timer);
    if (found.mcp.some(server => server.state === "starting") && looks++ < 15) timer = setTimeout(() => {
      if (serversBox.isConnected) api("/plugins").then(showPlugins, () => {});
    }, 2500);
  }

  const again = h("button", { type: "button", class: "btn", onclick: attempt(async () => {
    again.disabled = true;
    again.textContent = "Reading the file";
    try {
      const found = await post("/plugins/refresh");
      looks = 0;
      showPlugins(found);
      toast(`File read. ${plural(found.mcp.length, "MCP server")} in it`);
    } finally {
      again.disabled = false;
      again.textContent = "Read the file again";
      again.focus({ preventScroll: true });
    }
  }) }, "Read the file again");

  const [, found] = await Promise.all([loadSkills(), api("/plugins")]);
  showPlugins(found);
  const file = found.mcp_file;
  return [h("h2", {}, "Skills"), h("p", { class: "soft" }, "Instructions for a kind of job. Type / in the question box, or let Swarmer pick one."), skillsBox,
    owner && h("p", {}, h("button", { type: "button", class: "btn", onclick: () => addSkill(skillsChanged) }, "Add a skill")),
    owner && h("p", { class: "soft" }, "You can also copy a skill's folder into ", h("code", {}, "data/skills"), " on the server laptop."),

    h("h2", {}, "MCP servers"), h("p", { class: "soft" }, "Extra tools from other makers, such as a calendar, a database or GitHub."), serversBox,
    owner && file && [h("h3", { class: "p-sub" }, "Add an MCP server"),
      h("p", { class: "notice" }, "An MCP server is a program with access to the computer it runs on, so only add ones you trust."),
      h("ol", { class: "p-steps" }, h("li", {}, "On the server laptop, open ", h("code", {}, file), " in Swarmer's folder. Make the file if it isn't there."),
        h("li", {}, "Put the server in it. It's the same format as Claude Code, so you can paste what a server's own page tells you to add."),
        h("li", {}, "Save the file and press the button below.")),
      codeBlock(MCP_EXAMPLE, "Example"),
      h("p", { class: "soft" }, "For a server on the web, use ", h("code", {}, '"type": "http"'), " and ", h("code", {}, '"url"'), " in place of the command. Add ", h("code", {}, '"everyone": true'),
        " to let people you invite use it, and ", h("code", {}, '"private": true'), " to allow it in private chats."),
      h("p", {}, again)],

    h("h2", {}, "Built-in tools"), h("p", { class: "soft" }, "Models can ask to use these while they work."), toolsBox];
}
