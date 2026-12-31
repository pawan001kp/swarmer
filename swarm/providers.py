"""Talks to the models: picks one that has room, streams its reply, moves to the next on failure."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from .config import Config
from .db import DB


class ModelError(Exception):
    """One model failed. `wait` is how long to leave it alone, in seconds."""

    def __init__(self, message: str, wait: float = 0, whole_provider: bool = False, bad_request: bool = False):
        super().__init__(message)
        self.wait, self.whole_provider, self.bad_request = wait, whole_provider, bad_request


class NoModelLeft(Exception):
    pass


class BudgetUsed(Exception):
    pass


def estimate_tokens(messages: list[dict]) -> int:
    return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) for m in messages) // 3


class ThinkFilter:
    """Removes <think>...</think> text from a stream, even when a tag is cut in two."""

    def __init__(self):
        self.buf, self.inside = "", False

    def feed(self, text: str, end: bool = False) -> str:
        self.buf += text
        out = ""
        while True:
            tag = "</think>" if self.inside else "<think>"
            at = self.buf.find(tag)
            if at >= 0:
                if not self.inside:
                    out += self.buf[:at]
                self.buf, self.inside = self.buf[at + len(tag):], not self.inside
                continue
            keep = 0
            if not end:
                keep = next((n for n in range(len(tag) - 1, 0, -1) if self.buf.endswith(tag[:n])), 0)
            cut = len(self.buf) - keep
            if not self.inside:
                out += self.buf[:cut]
            self.buf = self.buf[cut:]
            return out


class Pool:
    """Shared by everyone. Tracks limits per API key, so people never use each other's room."""

    def __init__(self, cfg: Config, db: DB, client: httpx.AsyncClient | None = None):
        self.cfg, self.db = cfg, db
        self.http = client or httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10), follow_redirects=False)
        self.minute: dict = defaultdict(deque)  # (key, provider) -> call times
        self.tokens: dict = defaultdict(deque)  # (key, model) -> (time, tokens)
        self.resting: dict = {}  # (key, provider or model) -> (until, reason)
        self.slots: dict = {}

    @staticmethod
    def key_tag(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:16] if key else "none"

    def day(self, provider: str) -> str:
        zone = self.cfg.providers[provider].get("day_resets_in")
        return datetime.now(ZoneInfo(zone) if zone else timezone.utc).strftime("%Y-%m-%d")

    def slot(self, tag: str, provider: str) -> asyncio.Semaphore:
        if (tag, provider) not in self.slots:
            self.slots[tag, provider] = asyncio.Semaphore(int(self.cfg.providers[provider].get("parallel", 2)))
        return self.slots[tag, provider]

    def rest(self, tag: str, what: str, seconds: float, reason: str) -> None:
        if seconds > 0:
            self.resting[tag, what] = (time.monotonic() + seconds, reason)

    def blocked(self, tag: str, name: str, tokens: int = 0) -> tuple[float, str] | None:
        """(seconds until it may work, reason), or None when the model has room now."""
        model = self.cfg.models[name]
        prov_name = model["provider"]
        prov = self.cfg.providers[prov_name]
        now = time.monotonic()
        for what in (prov_name, "model:" + name):
            until, reason = self.resting.get((tag, what), (0, ""))
            if until > now:
                return until - now, reason
        day = self.day(prov_name)
        if prov.get("rpd") and self.db.calls(day, tag, prov_name) >= prov["rpd"]:
            return 86400, "daily limit reached"
        if model.get("rpd") and self.db.calls(day, tag, prov_name, name) >= model["rpd"]:
            return 86400, "daily limit reached"
        times = self.minute[tag, prov_name]
        while times and times[0] < now - 60:
            times.popleft()
        if prov.get("rpm") and len(times) >= prov["rpm"]:
            return times[0] + 60 - now, "busy, minute limit reached"
        if model.get("tpm"):
            used = self.tokens[tag, name]
            while used and used[0][0] < now - 60:
                used.popleft()
            if tokens > model["tpm"]:
                return 86400, "question too long for this model"
            if used and tokens + sum(t for _, t in used) > model["tpm"]:
                return used[0][0] + 60 - now, "busy, token limit reached"
        return None

    def book(self, tag: str, name: str, tokens: int, user_id: int, shared: bool) -> None:
        prov = self.cfg.models[name]["provider"]
        now = time.monotonic()
        self.minute[tag, prov].append(now)
        if self.cfg.models[name].get("tpm"):
            self.tokens[tag, name].append((now, tokens))
        self.db.count_call(self.day(prov), tag, prov, name, user_id, shared)

    async def stream(self, name: str, key: str, messages: list[dict], tools: list[dict] | None = None):
        """Yields ("text", str) while the model writes, then ("done", assistant_message)."""
        model = self.cfg.models[name]
        base = self.cfg.base_url(model["provider"])
        prov = self.cfg.providers[model["provider"]]
        body = {"model": model["id"], "messages": messages, "stream": True,
                "max_tokens": int(model.get("max_tokens", 8000)), **model.get("params", {})}
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        text, calls, think, finished = "", [], ThinkFilter(), False
        timeout = httpx.Timeout(float(prov.get("timeout", 120)), connect=10)
        try:
            async with self.http.stream("POST", base + "/chat/completions", json=body, headers=headers,
                                        timeout=timeout) as r:
                if r.status_code != 200:
                    raise self._error(r, (await r.aread()).decode("utf-8", "replace"))
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    chunk = json.loads(data)
                    if chunk.get("error"):
                        raise ModelError("the service stopped partway", wait=30)
                    for choice in (chunk.get("choices") or [])[:1]:
                        delta = choice.get("delta") or {}
                        finished = finished or bool(choice.get("finish_reason"))
                        _merge_calls(calls, delta.get("tool_calls") or [])
                        piece = think.feed(delta.get("content") or "")
                        if piece:
                            text += piece
                            yield "text", piece
        except httpx.TimeoutException:
            raise ModelError("took too long to answer", wait=60)
        except (httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError):
            raise ModelError("could not be reached", wait=30)
        tail = think.feed("", end=True)
        if tail:
            text += tail
            yield "text", tail
        if not finished:
            raise ModelError("the reply was cut off", wait=10)
        if not text.strip() and not calls:
            raise ModelError("sent an empty reply", wait=10)
        message = {"role": "assistant", "content": text}
        if calls:
            for n, c in enumerate(calls):
                c.pop("index", None)
                c.setdefault("id", f"call_{n}")
            message["tool_calls"] = calls
        yield "done", message

    @staticmethod
    def _error(r: httpx.Response, body: str) -> ModelError:
        low = body.lower()
        if r.status_code in (401, 403):
            return ModelError("the API key was refused", wait=300, whole_provider=True)
        if r.status_code == 402:
            return ModelError("the service wants payment", wait=3600)
        if r.status_code == 404:
            return ModelError("this model no longer exists, check its id in models.json", wait=3600)
        if r.status_code == 429:
            daily = re.search(r"per.?day|perday|daily", low)
            try:
                after = float(r.headers.get("retry-after", ""))
            except ValueError:
                after = 0
            return ModelError("free limit reached", wait=max(after, 3600 if daily else 45))
        if r.status_code in (400, 413, 422):
            # Some services report a wrong key or an unknown model as a plain 400.
            if "api key" in low or "api_key" in low:
                return ModelError("the API key was refused", wait=300, whole_provider=True)
            return ModelError(f"did not accept the request ({r.status_code})", bad_request=True)
        return ModelError(f"had a problem on its side ({r.status_code})", wait=30)


def _merge_calls(calls: list[dict], parts: list[dict]) -> None:
    """Join streamed tool-call pieces. Unknown fields are kept: Gemini needs its own sent back."""
    for part in parts:
        index = part.get("index")
        slot = None
        if index is not None:
            slot = next((c for c in calls if c.get("index") == index), None)
        elif not part.get("id") and calls:
            slot = calls[-1]
        if slot is None:
            slot = {"function": {"name": "", "arguments": ""}, "type": "function"}
            if index is not None:
                slot["index"] = index
            calls.append(slot)
        fn = part.get("function") or {}
        slot["function"]["name"] += fn.get("name") or ""
        slot["function"]["arguments"] += fn.get("arguments") or ""
        for k, v in part.items():
            if k not in ("function", "index") and v:
                slot[k] = v
