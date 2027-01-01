"""Skills: short instructions for doing one kind of job well, in the SKILL.md format that Claude Code also uses.

Where they come from, later ones win:
  skills/          come with Swarmer
  data/skills/     added by the owner, in Settings or by copying a folder there. An update never touches these

A folder is a skill when it has a SKILL.md. A whole plugin made for Claude Code can be copied there too: its skills/ and
commands/ are found inside it. Only text is used. Scripts, hooks and programs in such a plugin never run.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT

MAX_TEXT = 20_000  # letters of instructions sent to a model
MAX_SKILLS = 300
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
COMMON = set("the and for with that this from you your are was use used using when what how why can not into about any all "
             "please help make give want need like does have has will should would could write me my our its it".split())


@dataclass
class Skill:
    name: str
    about: str
    text: str
    folder: Path | None  # None for a single command file, which has no files beside it
    hint: str = ""
    own: bool = False  # added by the owner, so it can be removed in Settings
    auto: bool = True  # may a model choose it by itself


def parse(text: str) -> tuple[dict, str]:
    """The settings between the --- lines at the top, and the text below. Only simple "name: value" lines are understood."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    found = re.match(r"---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
    if not found:
        return {}, text.strip()
    values: dict[str, str] = {}
    key = None
    for line in found[1].split("\n"):
        start = re.match(r"([A-Za-z][\w-]*):\s*(.*)$", line)
        if start:
            key = start[1].lower()
            value = start[2].strip()
            values[key] = "" if re.fullmatch(r"[>|][+-]?\d?", value) else value
        elif key and line.startswith((" ", "\t")):  # a long value that goes on in the next lines
            values[key] = f"{values[key]} {line.strip()}".strip()
    for key, value in values.items():
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            values[key] = value[1:-1]
    return values, text[found.end():].strip()


def read(path: Path, own: bool) -> Skill | None:
    try:
        if path.stat().st_size > 400_000:
            return None
        values, text = parse(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    folder = path.parent if path.name.lower() == "skill.md" else None
    name = re.sub(r"[^a-z0-9]+", "-", (values.get("name") or (folder.name if folder else path.stem)).lower()).strip("-")[:64]
    if not text or not NAME.fullmatch(name):
        return None
    about = values.get("description") or text.lstrip("# ").split("\n", 1)[0]
    return Skill(name, " ".join(about.split())[:400], text, folder, values.get("argument-hint", "")[:80], own,
                 values.get("disable-model-invocation", "").lower() != "true")


def words(text: str) -> set[str]:
    """Words to compare by, without plural endings, so "tests" finds "test"."""
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in set(re.findall(r"[^\W_]{3,}", text.lower())) - COMMON} - COMMON


class Skills:
    def __init__(self, data: Path, shipped: Path | None = None):
        self.shipped, self.added = Path(shipped or ROOT / "skills"), Path(data) / "skills"
        self._found: dict[str, Skill] = {}
        self._looked = 0.0

    def all(self) -> dict[str, Skill]:
        if time.monotonic() - self._looked > 5 or not self._looked:
            found: dict[str, Skill] = {}
            for folder, own in ((self.shipped, False), (self.added, True)):
                # Links are not followed, so a copied folder can't point at other files of this computer.
                paths = [p for pattern in ("SKILL.md", "*/SKILL.md", "*/skills/*/SKILL.md", "*/commands/*.md", "commands/*.md")
                         for p in sorted(folder.glob(pattern)) if p.is_file() and self._inside(p, folder)] if folder.is_dir() else []
                for path in paths[:MAX_SKILLS]:
                    skill = read(path, own)
                    if skill:
                        found[skill.name] = skill
            self._found, self._looked = found, time.monotonic()
        return self._found

    @staticmethod
    def _inside(path: Path, folder: Path) -> bool:
        try:
            return path.resolve().is_relative_to(folder.resolve())
        except OSError:
            return False

    def asked_for(self, question: str, off: set[str]) -> tuple[Skill, str] | None:
        """"/review this code" → the skill called review, and "this code"."""
        found = re.match(r"/([A-Za-z0-9][\w:-]*)(?:\s+(.*))?$", question.strip(), re.S)
        if not found:
            return None
        skill = self.all().get(found[1].lower().split(":")[-1].replace("_", "-"))
        return (skill, (found[2] or "").strip()) if skill and skill.name not in off else None

    def likely(self, text: str, off: set[str], most: int = 4) -> list[Skill]:
        """Skills whose description shares words with the question. Only these are mentioned to the model, to save tokens."""
        said = words(text[:4000])
        scored = []
        for s in self.all().values():
            if s.auto and s.name not in off:
                score = 2 * len(said & words(s.name.replace("-", " "))) + len(said & words(s.about))
                if score >= 2:
                    scored.append((-score, s.name, s))
        return [s for *_, s in sorted(scored, key=lambda x: x[:2])[:most]]

    def instructions(self, skill: Skill, asked: str = "") -> str:
        text = skill.text
        if "$ARGUMENTS" in text or re.search(r"\$\d", text):
            parts = asked.split()
            if len(asked) > 2000:  # sending it twice costs tokens, and would push the instructions out
                asked = "(the text in the person's message)"
            text = re.sub(r"\$([1-9])(?!\d)", lambda m: parts[int(m[1]) - 1] if len(parts) >= int(m[1]) else "", text.replace("$ARGUMENTS", "\0"))
            text = text.replace("\0", asked)
        more = [f.name for f in self.files(skill)]
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT] + "\n[the rest is too long]"
        return text + (f"\n\nFiles that belong to this skill, readable with use_skill: {', '.join(more[:30])}" if more else "")

    def files(self, skill: Skill) -> list[Path]:
        if not skill.folder:
            return []
        found = [p for p in sorted([*skill.folder.glob("*"), *skill.folder.glob("*/*")]) if p.is_file() and p.name.lower() != "skill.md"
                 and p.suffix.lower() in (".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".py", ".js", ".sh", ".html", ".css", ".sql")]
        return [p for p in found if self._inside(p, skill.folder)]

    def open(self, name: str, file: str, off: set[str]) -> str:
        """What the model gets when it asks for a skill, or for one of its files."""
        skill = self.all().get(str(name).lower())
        if not skill or skill.name in off:
            return "There is no skill with that name."
        if not file:
            return self.instructions(skill)
        path = next((p for p in self.files(skill) if p.name == file or p.relative_to(skill.folder).as_posix() == file), None)
        if not path:
            return "That skill has no such file."
        with path.open(encoding="utf-8", errors="replace") as f:  # it can be huge, so only the start is read
            return f.read(MAX_TEXT)

    def schema(self, skills: list[Skill]) -> dict:
        return {"type": "function", "function": {"name": "use_skill", "description":
                "Get step-by-step instructions for a kind of job before you do it. Use one only if it clearly fits. " +
                " ".join(f"{s.name}: {s.about[:160]}" for s in skills),
                "parameters": {"type": "object", "properties": {
                    "name": {"type": "string", "enum": [s.name for s in skills]},
                    "file": {"type": "string", "description": "Leave out, or a file named in the skill"}}, "required": ["name"]}}}

    def add(self, text: str) -> Skill:
        """Save a SKILL.md given by the owner."""
        values, body = parse(text)
        name = re.sub(r"[^a-z0-9]+", "-", values.get("name", "").lower()).strip("-")[:64]
        if not NAME.fullmatch(name):
            raise ValueError("The text needs a name at the top, like this:\n---\nname: my-skill\ndescription: When to use it\n---")
        if not values.get("description"):
            raise ValueError("Add a description at the top, so Swarmer knows when to use it.")
        if not body:
            raise ValueError("Write the instructions below the second --- line.")
        folder = self.added / name
        file = folder / "SKILL.md"
        if folder.is_symlink() or file.is_symlink() or folder.exists() and (not folder.is_dir() or {p.name for p in folder.iterdir()} - {"SKILL.md"}):
            raise ValueError(f"There is already a folder called {name} in data/skills that was copied there. Choose another name.")
        folder.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        self._looked = 0.0
        return read(file, True)

    def remove(self, name: str) -> bool:
        """Only what was added in Settings: a folder in data/skills with nothing but its SKILL.md."""
        skill = self.all().get(name)
        if not skill or not skill.own or not skill.folder or skill.folder.parent != self.added or len(list(skill.folder.iterdir())) != 1:
            return False
        (skill.folder / "SKILL.md").unlink()
        skill.folder.rmdir()
        self._looked = 0.0
        return True
