// Turns Markdown into page elements. Text is only ever added as text, so an answer can't put its own HTML in the page.
import { copy, h } from "./dom.js";

// Models can write anything, so every step here takes time in proportion to the length of the text. Closing marks are
// looked up with indexOf, and once a kind of closing mark is known to be missing it isn't searched for again.
const SPECIAL = /[`*~[]|https?:\/\//g;
const LINK_TARGET = /\((https?:\/\/[^\s)]{1,2000})\)/y;
const BARE_LINK = /https?:\/\/[^\s<>()"'`]+/y;
const matchAt = (pattern, text, at) => { pattern.lastIndex = at; return pattern.exec(text); };
const link = (href, label) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, label);

/** Bold, italic, struck, `code` and links inside one line of text. */
function inline(text) {
  const out = [];
  let done = 0, next = 0; // everything before `done` is in `out`, and the search goes on at `next`
  const put = (from, to, node) => {
    if (from > done) out.push(text.slice(done, from));
    out.push(node);
    done = next = to;
  };

  const nextAt = {}; // mark -> where it was last found, so that a long search isn't repeated
  const find = (mark, from) => {
    if (!(nextAt[mark] >= from || nextAt[mark] === -1)) nextAt[mark] = text.indexOf(mark, from);
    return nextAt[mark];
  };
  let ticks; // length of a run of backticks -> where runs of that length start
  const closingTicks = (length, from) => {
    if (!ticks) {
      ticks = {};
      for (const run of text.matchAll(/`+/g)) (ticks[run[0].length] ??= []).push(run.index);
    }
    const places = ticks[length];
    places.seen ??= 0;
    while (places[places.seen] < from) places.seen++;
    return places[places.seen] ?? -1;
  };

  for (let m; (m = matchAt(SPECIAL, text, next));) {
    const at = m.index, two = text.slice(at, at + 2);
    next = at + 1; // carry on after this character, unless something below uses it up
    if (m[0] === "`") {
      let length = 1;
      while (text[at + length] === "`") length++;
      const end = closingTicks(length, at + length);
      if (end > 0) put(at, end + length, h("code", {}, text.slice(at + length, end).trim()));
      else next = at + length;
    } else if (two === "**") {
      let end = find("**", at + 3);
      if (end > 0) {
        if (text[end + 2] === "*") end++; // ***both***: the outer pair is the bold one
        put(at, end + 2, h("strong", {}, inline(text.slice(at + 2, end))));
      } else next = at + 2;
    } else if (m[0] === "*") {
      const end = find("*", at + 1), inside = end > at + 1 && !/\s/.test(text[at + 1] + text[end - 1]);
      if (inside && !/[\w*]/.test((text[at - 1] || " ") + (text[end + 1] || " "))) {
        put(at, end + 1, h("em", {}, inline(text.slice(at + 1, end))));
      }
    } else if (two === "~~") {
      const end = find("~~", at + 3);
      if (end > 0) put(at, end + 2, h("s", {}, text.slice(at + 2, end)));
    } else if (m[0] === "[") {
      const end = find("]", at + 1), target = end > at + 1 && matchAt(LINK_TARGET, text, end + 1);
      if (target) put(at, LINK_TARGET.lastIndex, link(target[1], text.slice(at + 1, end)));
    } else if (m[0].startsWith("http")) {
      let href = matchAt(BARE_LINK, text, at)?.[0] || "", end = href.length;
      while (end && ".,;:!?".includes(href[end - 1])) end--;
      href = href.slice(0, end);
      if (href.length > m[0].length) put(at, at + end, link(href, href));
    }
  }
  if (done < text.length) out.push(text.slice(done));
  return out;
}

export function codeBlock(code, language) {
  const copyButton = h("button", { type: "button", onclick: () => copy(code, copyButton) }, "Copy");
  const wrapButton = h("button", { type: "button", "aria-pressed": "false", onclick: () => {
    const on = block.classList.toggle("wrap");
    wrapButton.setAttribute("aria-pressed", String(on));
  } }, "Wrap");
  const block = h("div", { class: "block" },
    h("header", {}, h("span", {}, language || "text"), code.split("\n").some(line => line.length > 60) && wrapButton, copyButton),
    h("pre", { tabindex: "0" }, h("code", {}, code)));
  return block;
}

const FENCE = /^\s*(`{3,}|~{3,})\s*(\S*)/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const MOST_COLUMNS = 200, DEEPEST_QUOTE = 8;
const isTableLine = line => line.includes("-") && /^[\s:|-]+$/.test(line);
const indent = line => line.match(/^\s*/)[0].replace(/\t/g, "    ").length;
const cells = row => row.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, "|"));

/** "Title ##" closes with #s after a space. In "Learning C#" the # belongs to the title. */
function headingText(line) {
  const text = line.trimEnd();
  let end = text.length;
  while (text[end - 1] === "#") end--;
  return end === 0 || /\s/.test(text[end - 1]) ? text.slice(0, end).trimEnd() : text;
}

export function markdown(text, quoted = 0) {
  const root = h("div", { class: "md" });
  const lines = text.replace(/\r/g, "").replace(/[\u2028\u2029]/g, "\n").split("\n");
  const quotes = line => line.startsWith(">") && quoted < DEEPEST_QUOTE;
  let paragraph = [], i = 0;

  function endParagraph() {
    if (!paragraph.length) return;
    root.append(h("p", {}, paragraph.flatMap((line, n) => {
      const join = n === 0 ? [] : [/ {2}$/.test(paragraph[n - 1]) ? h("br") : " "];
      return [...join, ...inline(line.trim())];
    })));
    paragraph = [];
  }

  function readCode([, fence, language]) {
    const pad = indent(lines[i]), end = new RegExp(`^\\s*${fence[0]}{${fence.length},}\\s*$`), body = [];
    for (i++; i < lines.length && !end.test(lines[i]); i++) body.push(lines[i].slice(Math.min(pad, indent(lines[i]))));
    i++; // the closing fence
    return codeBlock(body.join("\n"), language);
  }

  function readTable() {
    const head = cells(lines[i]).slice(0, MOST_COLUMNS), body = [];
    for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) body.push(cells(lines[i]));
    return h("div", { class: "table", tabindex: "0" }, h("table", {},
      h("thead", {}, h("tr", {}, head.map(cell => h("th", {}, inline(cell))))),
      h("tbody", {}, body.map(row => h("tr", {}, head.map((_, n) => h("td", {}, inline(row[n] || ""))))))));
  }

  function readList(depth) {
    const first = lines[i].match(ITEM), numbered = /\d/.test(first[2]), from = parseInt(first[2]);
    const list = h(numbered ? "ol" : "ul", numbered && from !== 1 ? { start: String(from) } : {});
    while (i < lines.length) {
      const line = lines[i], m = line.match(ITEM), last = list.lastElementChild;
      if (!m) {
        const following = lines[i + 1] || "";
        const goesOn = ITEM.test(following) ? indent(following) >= depth : /^\s{2,}\S/.test(following);
        if (!line.trim() && goesOn) { i++; continue; }
        if (last && /^\s{2,}\S/.test(line)) {
          const fence = line.match(FENCE);
          if (fence) last.append(readCode(fence));
          else { last.append(" ", ...inline(line.trim())); i++; }
          continue;
        }
        break;
      }
      const pad = indent(line);
      if (pad < depth) break;
      if (pad > depth + 1 && last) { last.append(readList(pad)); continue; }
      if (/\d/.test(m[2]) !== numbered) break;
      list.append(h("li", {}, inline(m[3])));
      i++;
    }
    return list;
  }

  function readQuote() {
    const inside = [];
    while (i < lines.length && quotes(lines[i])) inside.push(lines[i++].replace(/^>\s?/, ""));
    return h("blockquote", {}, ...markdown(inside.join("\n"), quoted + 1).childNodes);
  }

  while (i < lines.length) {
    const line = lines[i], fence = line.match(FENCE), heading = line.match(HEADING);
    const table = line.trim().startsWith("|") && isTableLine(lines[i + 1] || "");
    const special = fence || heading || table || RULE.test(line) || ITEM.test(line) || quotes(line) || !line.trim();
    if (!special) { paragraph.push(line); i++; continue; }
    endParagraph();
    if (fence) root.append(readCode(fence));
    else if (heading) { root.append(h("h" + Math.min(5, heading[1].length + 2), {}, inline(headingText(heading[2])))); i++; }
    else if (RULE.test(line)) { root.append(h("hr")); i++; }
    else if (table) root.append(readTable());
    else if (ITEM.test(line)) root.append(readList(indent(line)));
    else if (quotes(line)) root.append(readQuote());
    else i++; // an empty line
  }
  endParagraph();
  return root;
}
