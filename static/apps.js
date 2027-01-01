// The Apps tab in Settings: keys and instructions for using Swarmer from VS Code and other programs.
import { ago, api, attempt, copy, h, post, sureButton, toast } from "./dom.js";
import { codeBlock } from "./markdown.js";

const continueFile = (address, key) => `name: Swarmer
version: 1.0.0
schema: v1
models:
  - name: Swarmer
    provider: openai
    model: swarmer-code
    apiBase: ${address}
    apiKey: ${key}
    roles: [chat, edit, apply]
    capabilities: [tool_use]
`;
const editorModels = address => '"models": ' + JSON.stringify([["swarmer-code", "Swarmer Code", true], ["swarmer-team", "Swarmer Team", false]].map(([id, name, toolCalling]) =>
  ({ id, name, url: address + "/chat/completions", toolCalling, vision: false, maxInputTokens: 100000, maxOutputTokens: 8000 })), null, 2);

const copyButton = (text, label) => {
  const button = h("button", { type: "button", class: "btn", "aria-label": label, onclick: () => copy(text, button) }, "Copy");
  return button;
};
const when = (words, time) => { const text = ago(time); return `${words} ${text === "Just now" ? "just now" : text}`; };
const steps = (...lines) => h("ol", { class: "p-steps" }, lines.map(line => h("li", {}, line)));
const b = text => h("b", {}, text);
const code = text => h("code", {}, text);

export async function appsTab() {
  const address = location.origin + "/v1";
  const keysBox = h("div", { class: "p-list" }), freshBox = h("div", { class: "p-list" }), example = h("div", {});
  let fresh = null; // a key that was just made. It lives only here, until this page is left

  const showExample = () => example.replaceChildren(codeBlock(continueFile(address, fresh?.key || "YOUR-KEY"), "config.yaml"));
  function showFresh() {
    freshBox.replaceChildren(...(fresh ? [h("div", { class: "p-fresh", role: "group", "aria-label": "Your new key" }, [0, 1, 2, 3].map(() => h("i", { class: "handle" })),
      h("h3", {}, `Key for ${fresh.name}`), h("code", { class: "p-key" }, fresh.key),
      h("p", {}, "Copy it now. You won't see it again. It's already filled in below, in the setup for Continue."), copyButton(fresh.key, "Copy the new key"))] : []));
    showExample();
  }
  const showKeys = keys => keysBox.replaceChildren(keys.length ? h("ul", { class: "rows" }, keys.map(key => h("li", { class: "row" },
    h("div", { class: "about" }, b(key.name), h("span", { class: "soft" }, `Ends in ${key.ending}. ${when("Made:", key.created)}. ${key.used ? when("Last used:", key.used) : "Never used"}.`)),
    sureButton("Delete", "Delete for good?", async () => {
      await api("/app-keys/" + key.id, { method: "DELETE" });
      if (fresh?.id === key.id) { fresh = null; showFresh(); }
      toast(`${key.name} can't connect any more`);
      await reload();
    })))) : h("p", { class: "soft" }, "No keys yet."));
  const reload = async () => showKeys((await api("/app-keys")).keys);

  const { keys, models } = await api("/app-keys");
  const name = h("input", { required: true, maxlength: "40", autocomplete: "off", placeholder: "VS Code on my laptop" }), make = h("button", { class: "btn" }, "Make a key");
  showKeys(keys);
  showExample();

  return [h("h2", {}, "Use Swarmer in VS Code and other programs"),
    h("p", { class: "soft" }, "Any program that lets you set an OpenAI-compatible address can use Swarmer. It needs a key and the address below."),

    h("h2", {}, "Keys"), h("p", { class: "soft" }, "Make one for each program. Whoever has a key can ask questions as you, so delete it when you stop using the program."),
    keysBox, freshBox,
    h("form", { class: "p-make", onsubmit: attempt(async event => {
      event.preventDefault();
      if (make.disabled) return;
      make.disabled = true;
      try {
        const called = name.value.trim(), { id, key } = await post("/app-keys", { name: called });
        fresh = { id, key, name: called };
        name.value = "";
        showFresh();
        freshBox.querySelector("button").focus();
        await reload();
      } finally { make.disabled = false; }
    }) }, h("label", { class: "field" }, "What is the key for?", name), make),

    h("h2", {}, "Address"), h("div", { class: "p-address" }, code(address), copyButton(address, "Copy the address")),
    h("h3", { class: "p-sub" }, "Models to choose from"),
    h("ul", { class: "rows" }, models.map(model => h("li", { class: "row" }, h("div", { class: "about" }, h("b", { class: "p-name" }, model.id), h("span", { class: "soft" }, model.about))))),

    h("h2", {}, "Set up VS Code"),
    h("p", { class: "notice" }, "VS Code sends your code to the AI services you connected. Free ones may keep it."),
    h("details", { class: "p-fold p-setup", open: true }, h("summary", {}, "With the Continue extension"),
      steps(["Install ", b("Continue"), " from the Extensions view in VS Code."],
        ["Open ", code("~/.continue/config.yaml"), ". On Windows it's ", code("%USERPROFILE%\\.continue\\config.yaml"), "."],
        "Put this in it, with your own key, and save."), example),
    h("details", { class: "p-fold p-setup" }, h("summary", {}, "With VS Code's own chat"),
      steps(["Open the Command Palette and run ", b("Chat: Manage Language Models"), "."],
        ["Choose ", b("Add Models"), ", then ", b("Custom Endpoint"), "."],
        ["Name the group ", b("Swarmer"), ", paste your key, and choose the type ", b("Chat Completions"), "."],
        ["VS Code opens a file. Set ", code('"models"'), " in it to this list and save."]),
      codeBlock(editorModels(address), "JSON"))];
}
