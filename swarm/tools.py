"""Plugins. Every .py file in plugins/ is one tool that any model can ask for.

The model only asks. This program decides, runs the tool and sends the result back.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import ROOT

MAX_RESULT = 12000


def clean(text: str) -> str:
    """Broken halves of characters, which some pages and PDFs contain, can't be sent or saved."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


@dataclass
class ToolContext:
    """What a plugin is given to work with."""
    user: dict
    files: Path  # this person's own uploaded files
    http: httpx.AsyncClient
    links: set = field(default_factory=set)  # web addresses the model may open
    private: bool = False  # private chats can't use tools that go online


class Tools:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder or ROOT / "plugins")
        self.plugins: dict = {}
        self.errors: dict[str, str] = {}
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
                self.errors[path.name] = f"{type(e).__name__}: {e}"

    def allowed(self, user: dict, private: bool = False) -> dict:
        return {n: p for n, p in self.plugins.items() if (user["admin"] or not getattr(p, "ADMIN_ONLY", False))
                and not (private and getattr(p, "GOES_ONLINE", True))}

    def schemas(self, user: dict, private: bool = False) -> list[dict]:
        return [{"type": "function", "function": {"name": n, "description": p.DESCRIPTION, "parameters": p.PARAMETERS}}
                for n, p in self.allowed(user, private).items()]

    async def run(self, name: str, arguments: str, ctx: ToolContext, approve) -> str:
        plugin = self.allowed(ctx.user, ctx.private).get(name)
        if not plugin:
            return f"There is no tool called {name}."
        try:
            args = json.loads(arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return "The tool input was not valid JSON. Try again."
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
        text = str(result)
        return clean(text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + "\n[cut here, the rest is too long]")
