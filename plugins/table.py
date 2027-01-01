"""Exact totals from a CSV file the person uploaded. The model gets the answer without reading every row.

It reads the same folder as read_file and nothing else, and never calculates formulas found in a file.
"""
import asyncio
import csv
import io
import re
from collections import Counter
from decimal import Decimal

NAME = "table"
DESCRIPTION = ("Count, sum, average, min and max of a column in an uploaded CSV file, also per group. "
               "Without a column it shows the columns and first rows.")
GOES_ONLINE = False  # it stays on this computer, so private chats may use it
# In a shared chat the others see the answer, so there the engine asks the person first, as it does for read_file.
ASK_FIRST = False
PARAMETERS = {"type": "object", "properties": {"name": {"type": "string", "description": "File name"}, "column": {"type": "string"},
                                               "group_by": {"type": "string", "description": "Column to group by"}}, "required": ["name"]}
MAX_BYTES, MAX_ROWS, MAX_GROUPS = 30_000_000, 300_000, 50
# 1234.5, 1,234.50, 12,34,567 or 1.5e6
NUMBER = re.compile(r"[-+]?(\d{1,3}(,\d{2,3})*,\d{3}|\d+)?(\.\d*)?([eE][-+]?\d{1,2})?", re.ASCII)


def number(cell: str) -> Decimal | None:
    cell = cell.strip().strip("₹$€£% ")
    if not cell or len(cell) > 40 or not NUMBER.fullmatch(cell):
        return None
    try:
        return Decimal(cell.replace(",", ""))
    except ArithmeticError:  # only a sign or a dot
        return None


def show(x: Decimal) -> str:
    text = f"{x:,.8f}"
    return text.rstrip("0").rstrip(".")


def brief(cell: str, limit: int = 60) -> str:
    cell = " ".join(cell.split())
    return cell if len(cell) <= limit else cell[:limit] + "..."


def totals(found: list) -> str:
    return (f"count {len(found):,}, sum {show(sum(found))}, average {show(sum(found) / len(found))}, "
            f"min {show(min(found))}, max {show(max(found))}") if found else "no numbers"


def answer(path, column: str, group_by: str) -> str:
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return "This file is too large. The limit is 30 MB."
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace").replace("\0", "")  # Python 3.10 can't read a table with empty bytes in it
    text = text.lstrip("\r\n")
    first = text.split("\n", 1)[0]
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t|", key=first.count))
    head, body, more = [h.strip() for h in next(rows, [])], [], False
    for row in rows:
        if any(row):
            if len(body) == MAX_ROWS:
                more = True
                break
            body.append(row)
    if not head:
        return "The file is empty."
    size = f"{path.name}: {len(body):,} rows" + (" (only these first rows were read)" if more else "")
    columns = ", ".join(brief(h) or "(no name)" for h in head[:60])
    if not column and not group_by:
        sample = "\n".join(" | ".join(brief(c) for c in row[:60]) for row in body[:3])
        return f"{size}\nColumns: {columns}\nFirst rows:\n{sample}"
    places = {}
    for wanted in filter(None, (column, group_by)):
        places[wanted] = next((n for n, h in enumerate(head) if h.lower() == wanted.strip().lower()), None)
        if places[wanted] is None:
            return f"There is no column called {brief(wanted)}. The columns are: {columns}"

    def cells(name):
        return [row[places[name]].strip() if places[name] < len(row) else "" for row in body]
    out, values, numbers = [size], [], []
    if column:
        values = cells(column)
        numbers = [number(v) for v in values]
        skipped = sum(1 for v, n in zip(values, numbers) if v and n is None)
        out.append(f"{brief(column)}: " + totals([n for n in numbers if n is not None]))
        out.append(f"Empty cells: {values.count(''):,}. Cells that are not numbers and were left out: {skipped:,}")
        formulas = sum(v.startswith("=") for v in values)
        if formulas:
            out.append(f"{formulas:,} of them are formulas, which are not calculated. Save the sheet as values first.")
        if not any(n is not None for n in numbers):
            out.append("Most common: " + "; ".join(f"{brief(v)} ({n:,})" for v, n in Counter(filter(None, values)).most_common(10)))
    if group_by:
        groups: dict = {}
        for n, key in enumerate(cells(group_by)):
            group = groups.setdefault(key, [0, []])
            group[0] += 1
            if column and numbers[n] is not None:
                group[1].append(numbers[n])
        out.append(f"By {brief(group_by)}, largest groups first ({len(groups):,} groups):")
        for key, (count, found) in sorted(groups.items(), key=lambda g: -g[1][0])[:MAX_GROUPS]:
            out.append(f"{brief(key) or '(empty)'}: {count:,} rows" + (f", {totals(found)}" if column else ""))
        if len(groups) > MAX_GROUPS:
            out.append(f"[{len(groups) - MAX_GROUPS:,} more groups are not shown]")
    return "\n".join(out)


async def run(ctx, name: str, column: str = "", group_by: str = "") -> str:
    # The name is looked up among the person's own files and never used as a path.
    files = {p.name: p for p in ctx.files.iterdir() if p.is_file() and not p.is_symlink()} if ctx.files.exists() else {}
    path = files.get(str(name))
    if not path or path.suffix.lower() not in (".csv", ".tsv", ".txt"):
        names = [n for n in sorted(files) if n.lower().endswith((".csv", ".tsv", ".txt"))]
        return "No CSV file has that name. " + ("The files are:\n" + "\n".join(names[:100]) if names else "None has been uploaded.")
    try:
        return await asyncio.to_thread(answer, path, str(column or ""), str(group_by or ""))
    except csv.Error:
        return "This file can't be read as a table."
