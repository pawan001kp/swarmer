"""Talks to the models: picks one that has room, streams its reply, moves to the next on failure."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .config import Config
from .db import DB
from .tools import clean as clean_text


class ModelError(Exception):
    """One model failed. `wait` is how long to leave it alone, in seconds."""

    def __init__(self, message: str, wait: float = 0, whole_provider: bool = False, bad_request: bool = False):
        super().__init__(message)
        self.wait, self.whole_provider, self.bad_request = wait, whole_provider, bad_request


TOO_LONG = "question too long for this model"


class Full(ModelError):
    """The model has no room now. `wait` is how long until it may have some. Not the model's fault."""


class Unreachable(ModelError):
    """No connection to the service at all, so its other models can't be reached either."""


class NoModelLeft(Exception):
    pass


class BudgetUsed(Exception):
    pass


def looks_like_key(key: str) -> bool:
    return bool(re.fullmatch(r"[\x21-\x7e]{10,400}", key))


def estimate_tokens(messages: list[dict]) -> int:
    return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) for m in messages) // 3


class ThinkFilter:
    """Removes <think>...</think> from the start of a streamed reply, even when a tag is cut in two.

    Only the start: an answer may mention the tag later, for example when it explains code.
    """

    def __init__(self):
        self.buf, self.state = "", "start"

    def feed(self, text: str, end: bool = False) -> str:
        if self.state == "answer":
            return text
        self.buf += text
        if self.state == "start":
            begin = self.buf.lstrip()
            if not begin.startswith("<think>"):
                if not end and "<think>".startswith(begin):
                    return ""  # too early to tell
                self.state = "answer"
                return self.buf
            self.buf, self.state = begin[len("<think>"):], "thinking"
        at = self.buf.find("</think>")
        if at < 0:
            self.buf = self.buf[-len("</think>"):]
            return ""
        self.state = "answer"
        return self.buf[at + len("</think>"):]


def after_stray_think(text: str) -> str | None:
    """Some models send only the closing </think>. Then everything before it was reasoning. Returns what follows."""
    at = text.find("</think>")
    if at < 0 or "<think>" in text[:at] or text[at - 1:at] in tuple(" `'\"") or text[:at].count("```") % 2:
        return None
    return text[at + len("</think>"):]


def _check_stream(text: str) -> None:
    """Raises when a reply isn't the kind of stream that stream() reads."""
    for line in text.splitlines():
        if line.startswith("data:") and line[5:].strip() != "[DONE]" and json.loads(line[5:]).get("choices"):
            return
    raise ValueError("no stream")


class Pool:
    """Shared by everyone. Tracks limits per API key, so people never use each other's room."""

    def __init__(self, cfg: Config, db: DB, client: httpx.AsyncClient | None = None):
        self.cfg, self.db = cfg, db
        self.http = client or httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10), follow_redirects=False)
        self.minute: dict = defaultdict(deque)  # (key, provider) -> call times
        self.tokens: dict = defaultdict(deque)  # (key, model) -> (time, tokens)
        self.resting: dict = {}  # (key, provider or model) -> (until, reason)
        self.slots: dict = {}
        self.told: dict = {}  # (key, model) -> (day, calls left, daily limit) as the service itself reported it
        self.health: dict = {(h["key_tag"], h["model"]): (h["success"], h["seconds"], h["updated"]) for h in db.health()}

    @staticmethod
    def key_tag(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:16] if key else "none"

    def day(self, provider: str) -> str:
        zone = self.cfg.providers[provider].get("day_resets_in")
        return datetime.now(ZoneInfo(zone) if zone else timezone.utc).strftime("%Y-%m-%d")

    def resets_in(self, provider: str) -> int:
        """Seconds until this service starts a new day."""
        zone = self.cfg.providers[provider].get("day_resets_in")
        now = datetime.now(ZoneInfo(zone) if zone else timezone.utc)
        midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), now.tzinfo)
        return int(midnight.timestamp() - now.timestamp())

    def listen(self, tag: str, name: str, headers) -> None:
        """Some services put the calls left today in the headers of every reply, so reading it is free."""
        prov = self.cfg.models[name]["provider"]
        if not self.cfg.providers[prov].get("daily_headers"):
            return
        try:
            left, limit = int(headers["x-ratelimit-remaining-requests"]), int(headers["x-ratelimit-limit-requests"])
        except (KeyError, ValueError):
            return
        self.told[tag, name] = (self.day(prov), max(0, left), limit)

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
        if model.get("tpm") and tokens:
            if tokens > self.longest(name):
                return 86400, TOO_LONG
            if tokens > self.longest(name) - self._used(tag, name):
                return self.tokens[tag, name][0][0] + 60 - now, "busy, token limit reached"
        return None

    def _used(self, tag: str, name: str) -> int:
        """Tokens of the last minute."""
        used = self.tokens[tag, name]
        while used and used[0][0] < time.monotonic() - 60:
            used.popleft()
        return sum(t for _, t in used)

    def longest(self, name: str) -> float:
        """The longest prompt this model can take, in tokens, leaving room for at least half of its longest answer."""
        model = self.cfg.models[name]
        return model["tpm"] - int(model.get("max_tokens", 8000)) // 2 if model.get("tpm") else float("inf")

    def answer_limit(self, tag: str, name: str, tokens: int) -> int:
        """max_tokens for one call. Services may count all of it towards the minute limit, so it has to fit in there."""
        model = self.cfg.models[name]
        most = int(model.get("max_tokens", 8000))
        return min(most, int(model["tpm"] - self._used(tag, name) - tokens)) if model.get("tpm") else most

    def calls_left(self, tag: str, name: str) -> float:
        """Calls left today for this model and its service."""
        prov_name = self.cfg.models[name]["provider"]
        day, left = self.day(prov_name), [float("inf")]
        if limit := self.cfg.providers[prov_name].get("rpd"):
            left.append(limit - self.db.calls(day, tag, prov_name))
        if limit := self.cfg.models[name].get("rpd"):
            left.append(limit - self.db.calls(day, tag, prov_name, name))
        return min(left)

    # recent health ------------------------------------------------------------
    def learn(self, tag: str, name: str, worked: bool, seconds: float = 0) -> None:
        """Remember how a call went: a moving average of success, and of the seconds until the first words."""
        success, usual, _ = self.health.get((tag, name), (1.0, seconds, 0))
        success = 0.6 * success + 0.4 * worked
        usual = 0.6 * usual + 0.4 * seconds if worked else usual
        self.health[tag, name] = (success, usual, time.time())
        self.db.set_health(tag, name, success, usual)

    def penalty(self, tag: str, name: str) -> float:
        """How many places a model drops in its role's list. At most 4.5, and it halves every half hour.

        The list order in models.json is the owner's judgement of quality, so health only decides between
        neighbours: one failure costs about one place, and a slow start (20 seconds or more) costs one and a half.
        """
        if (tag, name) not in self.health:
            return 0
        success, seconds, at = self.health[tag, name]
        return (3 * (1 - success) + min(1.5, seconds / 13.4)) * 0.5 ** ((time.time() - at) / 1800)

    def book(self, tag: str, name: str, tokens: int, user_id: int, shared: bool) -> list:
        """Count a call. Returns its [time, tokens], so the tokens can be corrected when the real number is known."""
        prov = self.cfg.models[name]["provider"]
        now = time.monotonic()
        entry = [now, tokens]
        self.minute[tag, prov].append(now)
        if self.cfg.models[name].get("tpm"):
            self.tokens[tag, name].append(entry)
        self.db.count_call(self.day(prov), tag, prov, name, user_id, shared)
        return entry

    async def stream(self, name: str, key: str, messages: list[dict], tools: list[dict] | None = None, limit: int | None = None,
                     hurry: float | None = None):
        """Yields ("text", str) while the model writes, then ("done", assistant_message).

        Also ("restart", "") when the text so far turned out to be reasoning, and ("cut", "") before "done" when the
        model stopped at its length limit. Anything wrong is a ModelError, so the next model can be tried.
        hurry: give up after this many silent seconds, when another model could take over.
        """
        model = self.cfg.models[name]
        base = self.cfg.base_url(model["provider"])
        prov = self.cfg.providers[model["provider"]]
        body = {"model": model["id"], "messages": messages, "stream": True,
                prov.get("limit_field", "max_tokens"): limit or int(model.get("max_tokens", 8000)), **model.get("params", {})}
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        text, half, calls, think, finished, exact = "", "", [], ThinkFilter(), None, None
        longest = float(prov.get("timeout", 120))
        patience = min(longest, hurry or longest)
        begun = progress = time.monotonic()
        try:
            async with self.http.stream("POST", base + "/chat/completions", json=body, headers=headers,
                                        timeout=httpx.Timeout(patience, connect=10)) as r:
                self.listen(self.key_tag(key), name, r.headers)
                if r.status_code != 200:
                    raise self._error(r, (await r.aread()).decode("utf-8", "replace"))
                lines = r.aiter_lines()
                while True:
                    # Keep-alive lines don't count: the model has to make progress, and to finish at some point.
                    left = min(progress + patience, begun + 5 * longest) - time.monotonic()
                    line = await asyncio.wait_for(_next(lines), max(0.01, left))
                    if line is None:
                        break
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = finished or "stop"
                        break
                    chunk = json.loads(data)
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        raise ModelError("the service stopped partway", wait=30)
                    counted = chunk.get("usage")  # the exact number of tokens, from the services that send it
                    if isinstance(counted, dict) and isinstance(counted.get("completion_tokens"), int):
                        exact = (int(counted.get("prompt_tokens") or 0), counted["completion_tokens"])
                    for choice in (chunk.get("choices") or [])[:1]:
                        choice = choice or {}
                        delta = choice.get("delta") or {}
                        if any(delta.get(k) for k in delta if k != "role"):
                            progress = time.monotonic()
                        finished = choice.get("finish_reason") or finished
                        _merge_calls(calls, delta.get("tool_calls") or [])
                        piece = half + _plain(delta.get("content"))
                        half = piece[-1] if piece and "\ud800" <= piece[-1] <= "\udbff" else ""  # half an emoji
                        piece = think.feed(clean_text(piece[:len(piece) - len(half)]))
                        if piece:
                            text += piece
                            rest = after_stray_think(text)
                            if rest is not None:
                                text = piece = rest.lstrip()
                                yield "restart", ""
                            if piece:
                                yield "text", piece
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise Unreachable("could not be reached", wait=30)
        except (httpx.TimeoutException, asyncio.TimeoutError):
            raise ModelError("took too long to answer", wait=60)
        except httpx.HTTPError:
            raise ModelError("could not be reached", wait=30)
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):  # not the format we know
            raise ModelError("sent something unreadable", wait=30)
        tail = think.feed(clean_text(half), end=True)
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
        if exact:
            yield "tokens", exact
        if finished == "length":
            yield "cut", ""
        yield "done", message

    # testing a key ---------------------------------------------------------------
    async def try_key(self, provider: str, key: str, user_id: int) -> tuple[bool, str]:
        """Does this key work? The answer never contains the key, and it is sent only to its own service."""
        prov, base = self.cfg.providers[provider], self.cfg.base_url(provider)
        label = prov.get("label", provider)
        if base is None:
            return False, f"{label} also needs its account ID in the .env file. Add it there and restart Swarmer."
        ask = {"headers": {"Authorization": f"Bearer {key}"} if key else {}, "timeout": httpx.Timeout(20, connect=8),
               "follow_redirects": False}
        mine = {n: m for n, m in self.cfg.models.items() if m["provider"] == provider}
        try:
            if prov.get("key_check"):  # for services that show their model list to anyone
                r = await self.http.get(base + prov["key_check"], **ask)
                if r.status_code != 200:
                    return False, self._why_not(r, label)
            r = await self.http.get(base + "/models", **ask)
            if r.status_code not in (200, 404, 405):
                return False, self._why_not(r, label)
            try:
                have = {str(m["id"]).removeprefix("models/").removesuffix(":latest") for m in r.json()["data"]}
            except (ValueError, KeyError, TypeError):
                have = None
            missing = [m.get("name", n) for n, m in mine.items() if have is not None and m["id"].removesuffix(":latest") not in have]
            if mine and len(missing) == len(mine):
                return False, f"{label} accepted the request, but has none of the models Swarmer uses. Update their ids in config/models.json."
            if not prov.get("key_check") and (prov.get("open_list") or have is None):
                refused = await self._try_chat(provider, key, user_id, {n: m for n, m in mine.items() if m.get("name", n) not in missing}, ask)
                if refused:
                    return False, refused
        except httpx.TimeoutException:
            return False, f"{label} took too long to answer. Try again in a minute."
        except httpx.HTTPError:
            return False, f"{label} isn't running on this computer." if not key else \
                f"{label} could not be reached. Check this computer's internet connection and try again."
        works = f"{label} is running." if not key else "The key works."
        if missing:
            names = ", ".join(missing[:4]) + (f" and {len(missing) - 4} more" if len(missing) > 4 else "")
            works += f" Not available right now, so skipped: {names}."
        return True, works

    async def offered(self, provider: str, key: str) -> list[str]:
        """Model ids from the service's own list, free ones first where the name says so. Empty when it has no list."""
        try:
            r = await self.http.get(self.cfg.base_url(provider) + "/models", follow_redirects=False,
                                    headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=httpx.Timeout(20, connect=8))
            ids = {str(m["id"]).removeprefix("models/")[:200] for m in r.json()["data"]} if r.status_code == 200 else set()
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return []
        return sorted(ids, key=lambda i: (not i.endswith(":free"), i.lower()))[:2000]

    async def try_model(self, provider: str, key: str, model: str) -> tuple[bool, bool, str]:
        """(works, can use plugins, what to tell the owner), from one or two very short questions."""
        label = self.cfg.providers[provider].get("label", provider)
        ask = {"model": model, "messages": [{"role": "user", "content": "Say ok."}],
               self.cfg.providers[provider].get("limit_field", "max_tokens"): 200, "stream": True}  # asked the way real questions are
        tool = {"type": "function", "function": {"name": "clock", "description": "The time now.",
                                                 "parameters": {"type": "object", "properties": {}}}}
        slow = float(self.cfg.providers[provider].get("timeout", 120))

        async def call(body):
            self.db.count_call(self.day(provider), self.key_tag(key), provider, model, 0, False)
            return await self.http.post(self.cfg.base_url(provider) + "/chat/completions", json=body, follow_redirects=False,
                                        headers={"Authorization": f"Bearer {key}"} if key else {},
                                        timeout=httpx.Timeout(slow, connect=10))
        try:
            r = await call({**ask, "tools": [tool]})
            if r.status_code == 200:
                _check_stream(r.text)
                return True, True, "It works."
            if r.status_code in (400, 404, 422):
                r = await call(ask)
                if r.status_code == 200:
                    _check_stream(r.text)
                    return True, False, "It works, but it can't use plugins such as web search."
        except httpx.TimeoutException:
            return False, False, f"{model} took too long to answer."
        except httpx.HTTPError:
            return False, False, f"{label} could not be reached. Check the address, and that it's running."
        except (ValueError, TypeError, AttributeError):
            return False, False, f"{label} answered in a way Swarmer doesn't understand. It has to be an OpenAI-compatible service."
        if r.status_code in (400, 404, 422) and not self._error(r, r.text).whole_provider:
            return False, False, f"{label} doesn't know a model called {model}, or your key can't use it. Check the spelling."
        return False, False, self._why_not(r, label).replace(" Check its base_url in config/models.json.", " Check its address.")

    async def _try_chat(self, provider: str, key: str, user_id: int, models: dict, ask: dict) -> str | None:
        """Ask for one word, because listing models proves nothing here. Returns what went wrong, or None."""
        label = self.cfg.providers[provider].get("label", provider)
        r = None
        for name, m in list(models.items())[:3]:
            self.book(self.key_tag(key), name, 20, user_id, False)
            r = await self.http.post(self.cfg.base_url(provider) + "/chat/completions", **ask, json={
                "model": m["id"], "messages": [{"role": "user", "content": "Say ok."}],
                self.cfg.providers[provider].get("limit_field", "max_tokens"): 5})
            if r.status_code in (200, 429):  # 429: the key is fine, its free limit is used up for now
                return None
            if self._error(r, r.text).whole_provider:
                break
        if r is not None and r.status_code in (400, 404, 422) and not self._error(r, r.text).whole_provider:
            return f"{label} didn't accept any of the models Swarmer tried. Update their ids in config/models.json."
        return self._why_not(r, label) if r is not None else None

    def _why_not(self, r: httpx.Response, label: str) -> str:
        if r.status_code in (400, 401, 403) and (r.status_code != 400 or self._error(r, r.text).whole_provider):
            return f"{label} refused this key. Copy the whole key again, or make a new one."
        if r.status_code == 402:
            return f"{label} wants payment before this key can be used."
        if r.status_code == 429:
            return f"{label} is limiting requests right now. Wait a minute and test again."
        if r.status_code >= 500:
            return f"{label} is having trouble on its side ({r.status_code}). Try again later."
        return f"{label} answered in an unexpected way ({r.status_code}). Check its base_url in config/models.json."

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


async def _next(lines) -> str | None:
    return await anext(lines, None)


def _plain(content) -> str:
    """Most services send text. Some send a list of parts."""
    if isinstance(content, list):
        return "".join(str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in content)
    return content if isinstance(content, str) else ""


def _merge_calls(calls: list[dict], parts: list[dict]) -> None:
    """Join streamed tool-call pieces. Unknown fields are kept: Gemini needs its own sent back."""
    for part in parts:
        index, ident = part.get("index"), part.get("id")
        slot = None
        if index is not None:
            slot = next((c for c in reversed(calls) if c.get("index") == index), None)
        elif not ident and calls:
            slot = calls[-1]
        if slot and ident and slot.get("id") not in (None, ident):
            slot = None  # another call that reuses the number
        if slot is None:
            slot = {"function": {"name": "", "arguments": ""}, "type": "function"}
            if index is not None:
                slot["index"] = index
            calls.append(slot)
        fn = part.get("function") or {}
        arguments = fn.get("arguments") or ""
        slot["function"]["name"] += str(fn.get("name") or "")
        slot["function"]["arguments"] += clean_text(arguments if isinstance(arguments, str) else json.dumps(arguments))
        for k, v in part.items():
            if k not in ("function", "index") and v:
                slot[k] = v
