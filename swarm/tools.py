"""Plugins. Every .py file in plugins/ is one tool that any model can ask for.

The model only asks. This program decides, runs the tool and sends the result back.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import re
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import ROOT
from .mcp import Mcp

MAX_RESULT = 12000
NEEDS_FILES = {"read_file", "table"}
# Every description is sent along with every call and costs tokens, so these special tools are offered only when the
# conversation has a word like these. Your own plugin can have one too: WHEN = r"pizza|dough". Without it, it's always offered.
WHEN = {
    "weather": r"weather|forecast|temperature|rain|snow|wind|humid|sunny|umbrella|climate|storm|monsoon|hot|cold|warm|degrees",
    "currency": r"currenc|convert|conversion|exchange|rates?\b|pric|cost|money|budget|worth|pay|dollar|euro|rupee|pound|yen|"
                r"yuan|usd|eur|inr|gbp|jpy|\$",
    "units": r"convert|conversion|units?\b|measure|miles?\b|feet|foot|inch|yard|metre|meter|acre|hectare|litre|liter|gallon|"
             r"ounce|pounds?\b|kilo|gram|celsius|fahrenheit|kelvin|megabyte|gigabyte|"
             r"[\d.]+ ?(km|cm|mm|m|kg|g|mg|lbs?|oz|ft|in|mph|kmh|km/h|[kmgt]i?b|ml|l|c|f)\b",
    "dates": r"date|day|week|month|year|time|when|until|ago|deadline|calendar|schedul|birth|age|old|clock|hour|"
             r"(mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|\d{4}",
    "github_repo": r"github|repo|readme|open.source|library|package",
    "papers": r"papers?\b|arxiv|research|stud(y|ies)|literature|cit(e|ation)|journal|thesis|publication|publish|survey|scien",
}


def clean(text: str) -> str:
    """Broken halves of characters, which some pages and PDFs contain, can't be sent or saved."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def fits(when: str | None, text: str) -> bool:
    return not when or bool(re.search(rf"(?<![a-z])({when})", text, re.I))


@dataclass
class ToolContext:
    """What a plugin is given to work with."""
    user: dict
    files: Path  # this person's own uploaded files
    http: httpx.AsyncClient
    links: set = field(default_factory=set)  # web addresses the model may open
    private: bool = False  # private chats can't use tools that go online
    shared: bool = False  # others write here too, so even trusted MCP tools ask first


class Tools:
    def __init__(self, folder: Path | None = None, data: Path | None = None):
        self.folder = Path(folder or ROOT / "plugins")
        self.plugins: dict = {}
        self.broken: dict[str, str] = {}
        self.mcp = Mcp(Path(data) / "mcp.json" if data else None)  # without a data folder there are no MCP servers
        for path in sorted(self.folder.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                spec = importlib.util.spec_from_file_location("swarm_plugin_" + path.stem, path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                for need in ("NAME", "DESCRIPTION", "PARAMETERS", "run"):
                    if not hasattr(module, need):
                        raise ValueError(f"{need} is missing")
                if not inspect.iscoroutinefunction(module.run):
                    raise ValueError("run must be an async function")
                self.plugins[module.NAME] = module
            except Exception as e:  # one broken plugin must not stop the server
                self.broken[path.name] = f"{type(e).__name__}: {e}"

    @property
    def errors(self) -> dict[str, str]:
        """Problems by file name, for the owner."""
        return {**self.broken, **({"mcp.json": self.mcp.error} if self.mcp.error else {})}

    async def start(self) -> None:
        """Once, when the app starts. Returns at once; the MCP servers' tools are looked up in the background."""
        self.mcp.start()

    async def stop(self) -> None:
        await self.mcp.stop()

    def mcp_status(self) -> list[dict]:
        """For the plugins page. Problems can name files and programs, so only the owner may see this."""
        return self.mcp.status()

    async def mcp_refresh(self) -> None:
        """Read mcp.json again and connect to every server in it."""
        await self.mcp.refresh()

    def allowed(self, user: dict, private: bool = False) -> dict:
        return {n: p for n, p in self.plugins.items() if (user["admin"] or not getattr(p, "ADMIN_ONLY", False))
                and not (private and getattr(p, "GOES_ONLINE", True))}

    def schemas(self, user: dict, private: bool = False, ctx: ToolContext | None = None,
                about: str = "") -> list[dict]:
        """What the model is told about the tools. ctx and about leave out the ones that could not help here."""
        names = self.allowed(user, private)
        if ctx and not (ctx.files.exists() and any(ctx.files.iterdir())):
            names = {n: p for n, p in names.items() if n not in NEEDS_FILES}
        if about.isascii():  # the words are English, so for other languages every tool stays
            names = {n: p for n, p in names.items() if not about or fits(getattr(p, "WHEN", WHEN.get(n)), about)}
        return [{"type": "function", "function": {"name": n, "description": p.DESCRIPTION, "parameters": p.PARAMETERS}}
                for n, p in names.items()] + self.mcp.schemas(user, private, about)

    async def run(self, name: str, arguments: str, ctx: ToolContext, approve) -> str:
        plugin = self.allowed(ctx.user, ctx.private).get(name)
        outside = not plugin and name in self.mcp.names
        if not plugin and not outside:
            return f"There is no tool called {name}."
        try:
            args = json.loads(arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return "The tool input was not valid JSON. Try again."
        if outside:
            return self.cut(await self.mcp.run(name, args, ctx, approve))
        if getattr(plugin, "ASK_FIRST", False) and not await approve(name, args):
            return "The person said no to this action. Do not try it again."
        try:
            result = await asyncio.wait_for(plugin.run(ctx, **args), getattr(plugin, "TIMEOUT", 40))
        except asyncio.TimeoutError:
            return "The tool took too long."
        except TypeError as e:
            return f"Wrong tool input: {e}"
        except Exception as e:
            traceback.print_exc()
            return f"The tool failed: {e}"
        return self.cut(str(result))

    @staticmethod
    def cut(text: str) -> str:
        return clean(text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + "\n[cut here, the rest is too long]")
