// Turns Markdown into page elements. Text is only ever added as text, so an answer can't put its own HTML in the page.
"use strict";

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(9).filter(k => k != null && k !== false));
  return el;
}

function inline(text) {
  const out = [];
  const pattern = /(`+)([\s\S]*?[^`])\1(?!`)|\*\*([\s\S]+?)\*\*|(?<![\w*])\*([^*\s](?:[^*]*[^*\s])?)\*(?![\w*])|~~([^~]+)~~|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()"'`]+[^\s<>()"'`.,;:!?])/g;
  let at = 0;
  for (const m of text.matchAll(pattern)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    if (m[2] != null) out.push(h("code", {}, m[2].trim()));
    else if (m[3] != null) out.push(h("strong", {}, inline(m[3])));
    else if (m[4] != null) out.push(h("em", {}, inline(m[4])));
    else if (m[5] != null) out.push(h("s", {}, m[5]));
    else out.push(h("a", { href: m[7] || m[8], target: "_blank", rel: "noopener noreferrer" }, m[6] || m[8]));
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}

async function copy(text, button) {
  const before = button.textContent;
  try {
    if (navigator.clipboard) await navigator.clipboard.writeText(text);
    else { // plain http addresses on a home network have no clipboard access
      const t = h("textarea", { "aria-hidden": "true" }); t.value = text; document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
    }
    button.textContent = "Copied";
  } catch { button.textContent = "Couldn't copy"; }
  setTimeout(() => button.textContent = before, 1500);
}

function codeBlock(code, lang) {
  const button = h("button", { type: "button", onclick: () => copy(code, button) }, "Copy");
  return h("div", { class: "block" }, h("header", {}, h("span", {}, lang || "text"), button), h("pre", { tabindex: "0" }, h("code", {}, code)));
}

function markdown(text) {
  const root = h("div", { class: "md" }), lines = text.replace(/\r/g, "").split("\n");
  let para = [], i = 0;
  const flush = () => { if (para.length) root.append(h("p", {}, para.flatMap((l, n) => [...(n ? [/ {2}$/.test(para[n - 1]) ? h("br") : " "] : []), ...inline(l.trim())]))); para = []; };
  const item = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

  function list(depth) {
    const first = lines[i].match(item), numbered = /\d/.test(first[2]);
    const el = h(numbered ? "ol" : "ul", numbered && parseInt(first[2]) !== 1 ? { start: String(parseInt(first[2])) } : {});
    while (i < lines.length) {
      const m = lines[i].match(item);
      if (!m) {
        if (!lines[i].trim() && lines[i + 1] && (item.test(lines[i + 1]) && lines[i + 1].match(item)[1].length >= depth || /^\s{2,}\S/.test(lines[i + 1]))) { i++; continue; }
        const last = el.lastElementChild, fence = lines[i].match(/^\s{2,}(`{3,})\s*(\S*)/);
        if (last && fence) { last.append(readCode(fence)); continue; }
        if (last && /^\s{2,}\S/.test(lines[i])) { last.append(" ", ...inline(lines[i++].trim())); continue; }
        break;
      }
      const pad = m[1].replace(/\t/g, "    ").length;
      if (pad < depth) break;
      if (pad > depth + 1 && el.lastElementChild) { el.lastElementChild.append(list(pad)); continue; }
      if (/\d/.test(m[2]) !== numbered) break;
      el.append(h("li", {}, inline(m[3]))); i++;
    }
    return el;
  }
  function readCode(fence) {
    const body = [], end = new RegExp("^\\s*" + fence[1][0] + "{" + fence[1].length + ",}\\s*$"), pad = lines[i].match(/^\s*/)[0].length;
    for (i++; i < lines.length && !end.test(lines[i]); i++) body.push(lines[i].slice(Math.min(pad, lines[i].match(/^\s*/)[0].length)));
    i++;
    return codeBlock(body.join("\n"), fence[2]);
  }
  const cells = row => row.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, "|"));

  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = line.match(/^\s*(`{3,}|~{3,})\s*(\S*)/))) { flush(); root.append(readCode(m)); }
    else if ((m = line.match(/^(#{1,6})\s+(.*?)\s*#*$/))) { flush(); root.append(h("h" + Math.min(4, m[1].length + 1), {}, inline(m[2]))); i++; }
    else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); root.append(h("hr")); i++; }
    else if (line.trim().startsWith("|") && /^\s*\|?[\s:|-]*-[\s:|-]*$/.test(lines[i + 1] || "")) {
      flush();
      const head = cells(line), body = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) body.push(cells(lines[i]));
      root.append(h("div", { class: "table", tabindex: "0" }, h("table", {}, h("thead", {}, h("tr", {}, head.map(c => h("th", {}, inline(c))))),
        h("tbody", {}, body.map(r => h("tr", {}, head.map((_, n) => h("td", {}, inline(r[n] || "")))))))));
    }
    else if ((m = line.match(item))) { flush(); root.append(list(m[1].replace(/\t/g, "    ").length)); }
    else if (line.startsWith(">")) { flush(); const q = []; while (i < lines.length && lines[i].startsWith(">")) q.push(lines[i++].replace(/^>\s?/, "")); const b = markdown(q.join("\n")); root.append(h("blockquote", {}, ...b.childNodes)); }
    else if (!line.trim()) { flush(); i++; }
    else { para.push(line); i++; }
  }
  flush();
  return root;
}
