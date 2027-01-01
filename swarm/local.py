"""Models on this computer, through Ollama: what is installed, downloading one, and removing it.

A downloaded model becomes the backup: it joins the end of every worker's list (see `overlay` in team.py), so it only
answers when no online service can.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import Config

SERVICE = "offline"  # the entry for Ollama in config/models.json
MODEL_ID = re.compile(r"[a-zA-Z0-9][\w.-]*(/[\w.-]+){0,2}(:[\w.-]+)?")
SUGGESTED = [  # sizes are downloads, from Ollama's registry on 1 January 2027
    {"id": "qwen2.5-coder:1.5b", "size": 0.99, "about": "The quickest. Fits an old laptop with 8 GB of memory. Best at code."},
    {"id": "qwen2.5:3b", "size": 1.93, "about": "Better at writing, about half as fast. Still fits 8 GB."},
    {"id": "llama3.2:3b", "size": 2.02, "about": "Good at plain conversation. Still fits 8 GB."},
]


class LocalError(Exception):
    """The text is shown to the owner."""


class Local:
    def __init__(self, cfg: Config, http: httpx.AsyncClient):
        self.cfg, self.http = cfg, http
        self.task: asyncio.Task | None = None
        self.pull: dict | None = None  # {"id", "percent", "state": "working" | "done" | "stopped" | "failed", "message"}

    def address(self) -> str:
        base = self.cfg.base_url(SERVICE) if SERVICE in self.cfg.providers else None
        if not base:
            raise LocalError("The service for this computer is missing from config/models.json.")
        return base.rstrip("/").removesuffix("/v1")

    async def installed(self) -> list[dict] | None:
        """None when Ollama isn't running."""
        try:
            r = await self.http.get(self.address() + "/api/tags", timeout=httpx.Timeout(5, connect=2))
            return [{"id": str(m["name"]), "size": round(m.get("size", 0) / 1e9, 2)} for m in r.json()["models"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, LocalError):
            return None

    def free_space(self) -> float | None:
        """Gigabytes free, when Ollama is on this computer."""
        try:
            if urlsplit(self.address()).hostname in ("127.0.0.1", "localhost", "::1"):
                return round(shutil.disk_usage(Path.home()).free / 1e9, 1)
        except (OSError, LocalError):
            pass
        return None

    def start(self, model: str, added) -> None:
        """Download in the background. `added` is called once the model is there."""
        if self.task and not self.task.done():
            raise LocalError("Another model is still downloading.")
        if len(model) > 200 or not MODEL_ID.fullmatch(model):
            raise LocalError("Write the model's name the way Ollama does, such as qwen2.5:3b.")
        address = self.address()
        self.pull = {"id": model, "percent": 0, "state": "working", "message": ""}
        self.task = asyncio.create_task(self._pull(address, model, added))

    async def stop(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.wait([self.task], timeout=5)

    async def remove(self, model: str) -> None:
        try:
            r = await self.http.request("DELETE", self.address() + "/api/delete", json={"model": model}, timeout=30)
        except httpx.HTTPError:
            raise LocalError("Ollama isn't running on this computer.")
        if r.status_code not in (200, 404):
            raise LocalError("Ollama couldn't remove this model.")

    async def _pull(self, address: str, model: str, added) -> None:
        now, parts, finished = self.pull, {}, False
        try:
            async with self.http.stream("POST", address + "/api/pull", json={"model": model, "stream": True},
                                        timeout=httpx.Timeout(300, connect=5)) as r:
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    said = json.loads(line)
                    if said.get("error"):
                        raise LocalError(f"Ollama says: {str(said['error'])[:300]}")
                    if said.get("total"):
                        parts[said.get("digest")] = (said.get("completed") or 0, said["total"])
                        have, whole = (sum(x) for x in zip(*parts.values()))
                        now["percent"] = max(now["percent"], min(99, int(100 * have / whole)))
                    finished = finished or said.get("status") == "success"
                if r.status_code != 200 or not finished:
                    raise LocalError("The download stopped early. Try again, it goes on where it stopped.")
            added(model)
            now.update(percent=100, state="done")
        except asyncio.CancelledError:
            now.update(state="stopped", message="Stopped. Downloading it again goes on where it stopped.")
            raise
        except LocalError as e:
            now.update(state="failed", message=str(e))
        except httpx.HTTPError:
            now.update(state="failed", message="Ollama isn't running, or the connection broke. Check it and try again.")
        except Exception as e:  # never leaves the page waiting for a download that is over
            now.update(state="failed", message=str(getattr(e, "detail", "")) or "The download failed. Try again.")
