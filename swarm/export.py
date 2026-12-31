"""Turns an answer written in Markdown into a Word or PDF file."""
from __future__ import annotations

import io
import re
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fpdf.errors import FPDFException

FONTS = Path(__file__).resolve().parent / "fonts"
TYPES = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pdf": "application/pdf"}
INLINE = re.compile(r"(`[^`]+`|\*\*.+?\*\*|__.+?__|(?<![\w*])\*[^*\s](?:[^*]*[^*\s])?\*(?![\w*])|\[[^\[\]]+\]\([^)\s]{1,1000}\))")
RULER = set("|:- \t")


class CantShow(Exception):
    pass


def heading(line: str) -> tuple[int, str] | None:
    m = re.match(r"(#{1,6})\s+(.*)", line)
    if not m:
        return None
    text = m[2].strip()
    bare = text.rstrip("#")  # "## Title ##" is closed by its last marks, but "C#" keeps its own
    return len(m[1]), text if bare and not bare[-1].isspace() else bare.rstrip()


def is_rule(line: str) -> bool:
    marks = "".join(line.split())
    return len(marks) >= 3 and marks[0] in "-*_" and not marks.strip(marks[0])


def is_table(lines: list[str], i: int) -> bool:
    """A row, then a line of dashes that also has a bar. A bar followed by a plain --- is not a table."""
    if i + 1 >= len(lines) or not lines[i].lstrip().startswith("|"):
        return False
    under = lines[i + 1].strip()
    return "-" in under and "|" in under and set(under) <= RULER


def blocks(text: str) -> list[tuple]:
    """(kind, content) pairs: h, p, li, code, table, quote, rule."""
    out, lines, i = [], text.replace("\r", "").split("\n"), 0
    para: list[str] = []

    def flush():
        if para:
            out.append(("p", " ".join(para)))
            para.clear()

    while i < len(lines):
        line = lines[i]
        fence = re.match(r"\s*(`{3,}|~{3,})\s*(\S*)", line)
        if fence:
            flush()
            body, i = [], i + 1
            while i < len(lines) and not re.match(r"\s*" + re.escape(fence[1]) + r"\s*$", lines[i]):
                body.append(lines[i])
                i += 1
            out.append(("code", "\n".join(body)))
        elif found := heading(line):
            flush()
            out.append(("h", found))
        elif is_rule(line):
            flush()
            out.append(("rule", ""))
        elif is_table(lines, i):
            flush()
            rows, start = [], i
            # The line of dashes, and the rows after a ruler without outer bars, may leave out the first bar.
            loose = not lines[i + 1].lstrip().startswith("|")
            while i < len(lines) and (i == start + 1 or lines[i].lstrip().startswith("|") or loose and "|" in lines[i]):
                if i != start + 1:
                    rows.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", lines[i].strip().strip("|"))])
                i += 1
            width = len(rows[0])
            out.append(("table", [(r + [""] * width)[:width] for r in rows]))
            continue
        elif m := re.match(r"(\s*)([-*+]|\d+[.)])\s+(.*)", line):
            flush()
            body = m[3]
            while i + 1 < len(lines) and re.match(r"\s{2,}\S", lines[i + 1]) and not re.match(r"\s*([-*+]|\d+[.)]|```)", lines[i + 1]):
                i += 1
                body += " " + lines[i].strip()
            out.append(("li", (min(len(m[1].expandtabs(4)) // 2, 3), m[2] if m[2][0].isdigit() else "", body)))
        elif line.startswith(">"):
            flush()
            body = [line.lstrip("> ")]
            while i + 1 < len(lines) and lines[i + 1].startswith(">"):
                i += 1
                body.append(lines[i].lstrip("> "))
            out.append(("quote", " ".join(body)))
        elif not line.strip():
            flush()
        else:
            para.append(line.strip())
        i += 1
    flush()
    return out


def spans(text: str):
    """(text, style) where style is '', 'b', 'i' or 'code'."""
    for part in INLINE.split(text):
        if not part:
            continue
        if len(part) > 2 and part[0] == part[-1] == "`":
            yield part[1:-1], "code"
        elif len(part) > 4 and part[:2] in ("**", "__") and part[:2] == part[-2:]:
            yield part[2:-2].strip("*`"), "b"
        elif len(part) > 2 and part[0] == part[-1] == "*":
            yield part[1:-1], "i"
        elif m := re.fullmatch(r"\[([^\]]+)\]\(([^)\s]+)\)", part):
            yield m[1] if m[1] == m[2] else f"{m[1]} ({m[2]})", ""
        else:
            yield part, ""


def plain(text: str) -> str:
    return "".join(t for t, _ in spans(text))


def title_of(text: str) -> str:
    return next((plain(c[1]) for k, c in blocks(text) if k == "h"), "")


def to_docx(text: str) -> bytes:
    # Control characters are not allowed inside a Word file.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", text)
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    def fill(p, content):
        for t, style in spans(content):
            run = p.add_run(t)
            run.bold, run.italic = style == "b" or None, style == "i" or None
            if style == "code":
                run.font.name, run.font.size = "Consolas", Pt(10)

    for kind, c in blocks(text):
        if kind == "h":
            fill(doc.add_heading(level=min(c[0], 4)), c[1])
        elif kind == "p":
            fill(doc.add_paragraph(), c)
        elif kind == "li":
            depth, number, body = c
            p = doc.add_paragraph(style=None if number else "List Bullet")
            p.paragraph_format.left_indent = Pt(18 * (depth + 1))
            p.paragraph_format.first_line_indent = Pt(-18)
            p.paragraph_format.space_after = Pt(3)
            if number:  # typed numbers keep the exact numbering of the answer
                p.paragraph_format.tab_stops.add_tab_stop(Pt(18 * (depth + 1)))
                p.add_run(number + "\t")
            fill(p, body)
        elif kind == "quote":
            fill(doc.add_paragraph(style="Quote"), c)
        elif kind == "code":
            p = doc.add_paragraph()
            run = p.add_run(c)
            run.font.name, run.font.size, run.font.color.rgb = "Consolas", Pt(9.5), RGBColor(0x1F, 0x29, 0x3D)
            shade = OxmlElement("w:shd")
            for k, v in (("val", "clear"), ("color", "auto"), ("fill", "EEF1F6")):
                shade.set(qn("w:" + k), v)
            p._p.get_or_add_pPr().append(shade)
        elif kind == "table":
            table = doc.add_table(rows=len(c), cols=len(c[0]), style="Table Grid")
            for r, row in enumerate(c):
                for n, cell in enumerate(row):
                    p = table.cell(r, n).paragraphs[0]
                    fill(p, cell)
                    if r == 0:
                        for run in p.runs:
                            run.bold = True
            doc.add_paragraph()
        elif kind == "rule":
            doc.add_paragraph()
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def to_pdf(text: str) -> bytes:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufe0f\u200d]", "", text)
    pdf = FPDF(format="A4")
    pdf.set_margins(22, 20, 22)
    pdf.set_auto_page_break(True, 20)
    for style, file in (("", "DejaVuSans"), ("B", "DejaVuSans-Bold"), ("I", "DejaVuSans-Oblique")):
        pdf.add_font("body", style, FONTS / (file + ".ttf"))
    pdf.add_font("code", "", FONTS / "DejaVuSansMono.ttf")
    known = pdf.fonts["body"].cmap
    letters = [ch for ch in text if ch.isalpha()]
    if letters and sum(ord(ch) not in known for ch in letters) > len(letters) * 0.02:
        raise CantShow("The PDF can't show this language yet. Download it as Word instead.")
    text = "".join(ch if ch in "\n\t" or ord(ch) in known else "" for ch in text)
    pdf.add_page()

    def write(content, size=10.5, height=6.0, bold=False):
        for t, style in spans(content):
            if style == "code":
                pdf.set_font("code", size=size - 1)
            else:
                pdf.set_font("body", "B" if bold or style == "b" else "I" if style == "i" else "", size)
            pdf.write(height, t)
        pdf.ln(height)

    for kind, c in blocks(text):
        if kind == "h":
            size = {1: 19, 2: 14.5, 3: 12.5}.get(c[0], 11)
            pdf.ln(3)
            if pdf.will_page_break(size * 1.4):  # a heading never sits alone at the foot of a page
                pdf.add_page()
            write(c[1], size, size * 0.5, bold=True)
            pdf.ln(1.5)
        elif kind == "p":
            write(c)
            pdf.ln(2.2)
        elif kind == "li":
            depth, number, body = c
            left = pdf.l_margin
            pdf.set_x(left + depth * 6)
            pdf.set_font("body", size=10.5)
            pdf.cell(7, 6, number or "•")
            pdf.set_left_margin(left + depth * 6 + 7)
            write(body)
            pdf.set_left_margin(left)
            pdf.set_x(left)
            pdf.ln(0.8)
        elif kind == "quote":
            left = pdf.l_margin
            pdf.set_left_margin(left + 7)
            pdf.set_x(left + 7)
            write(c)
            pdf.set_left_margin(left)
            pdf.set_x(left)
            pdf.ln(2)
        elif kind == "code":
            pdf.set_font("code", size=8.6)
            pdf.set_fill_color(238, 241, 246)
            for line in c.expandtabs(4).split("\n"):
                pdf.multi_cell(0, 4.8, line or " ", fill=True, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(3)
        elif kind == "table":
            pdf.set_font("body", size=9)
            try:
                with pdf.table(line_height=5.4, padding=1.2, text_align="LEFT") as table:
                    for row in c:
                        cells = table.row()
                        for cell in row:
                            cells.cell(plain(cell))
            except (ValueError, FPDFException):
                raise CantShow("A table in this answer is too big for a PDF page. Download it as Word instead.")
            pdf.ln(3)
        elif kind == "rule":
            pdf.ln(2)
            pdf.set_draw_color(190, 196, 208)
            pdf.line(pdf.l_margin, pdf.y, pdf.w - pdf.r_margin, pdf.y)
            pdf.ln(4)
    return bytes(pdf.output())


MAKERS = {"docx": to_docx, "pdf": to_pdf}
