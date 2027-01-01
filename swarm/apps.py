"""Lets other programs, such as VS Code, use Swarmer as if it were one AI model.

It speaks the "chat completions" format that most programs know. The program sends the whole conversation each time, so
nothing is saved as a chat here. Two things differ from a question asked on the page:

- The program's own tools (reading and changing files, running commands) are passed on to the model, and the model's
  wishes are passed back. The program runs them and asks its user, never this server.
- Swarmer's own plugins are off. What a program sends can contain text from anywhere, and that text must not be able to
  reach this person's files or plugins here.
"""
from __future__ import annotations

import asyncio
import json
import math
import secrets
import time
import traceback
from collections import OrderedDict

from .orchestrator import Job, Orchestrator, Question, guess_role
from .providers import BudgetUsed, NoModelLeft
from .tools import clean

MODELS = {  # name -> (how to answer, kind of work or None to guess, private)
    "swarmer": ("auto", None, False),
    "swarmer-code": ("quick", "coder", False),
    "swarmer-quick": ("quick", None, False),
    "swarmer-team": ("swarm", None, False),
    "swarmer-private": ("quick", None, True),
}
MAX_MESSAGES = 2000
MAX_TOOLS = 128


class BadRequest(ValueError):
    """Something in the request that the program has to change."""


def tidy(value, depth: int = 0):
    """Refuse or repair what could not be sent on. Otherwise every service would seem broken, one after the other."""
    if depth > 60:
        raise BadRequest("the request is nested too deeply")
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise BadRequest("the request contains a number that isn't valid JSON")
    if isinstance(value, list):
        return [tidy(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {clean(k): tidy(v, depth + 1) for k, v in value.items()}
    return value


def words_of(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return clean(content)
    if not isinstance(content, list):
        raise BadRequest("content has to be text")
    out = []
    for part in content:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            out.append(part["text"])
        elif isinstance(part, dict) and "image" in str(part.get("type")):
            raise BadRequest("Swarmer can't read pictures yet. Send text only.")
        elif isinstance(part, dict) and any(kind in str(part.get("type")) for kind in ("audio", "video", "file")):
            raise BadRequest("Swarmer can't read attached files, sound or video here. Send text only.")
    return clean("\n".join(out))


def read_messages(given) -> list[dict]:
    if not isinstance(given, list) or not given:
        raise BadRequest("messages has to be a list with at least one message")
    if len(given) > MAX_MESSAGES:
        raise BadRequest(f"Too many messages. The limit is {MAX_MESSAGES}.")
    out: list[dict] = []
    for m in given:
        if not isinstance(m, dict):
            raise BadRequest("every message has to have a role and content")
        role, text = str(m.get("role")), words_of(m.get("content"))
        role = {"developer": "system", "function": "tool"}.get(role, role)
        if role == "system":
            if out and out[0]["role"] == "system":
                out[0]["content"] += "\n\n" + text  # most services accept only one, at the start
            else:
                out.insert(0, {"role": "system", "content": text})
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": str(m.get("tool_call_id") or ""), "content": text or "(nothing)"})
        elif role == "assistant":
            asked = m.get("tool_calls")
            calls = [c for c in (asked if isinstance(asked, list) else []) if isinstance(c, dict) and isinstance(c.get("function"), dict)]
            if text or calls:
                out.append({"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {})})
        elif role == "user":
            out.append({"role": "user", "content": text})
        else:
            raise BadRequest(f"unknown role: {role[:30]}")
    if not any(m["role"] == "user" and m["content"].strip() for m in out):
        raise BadRequest("there is no question in the messages")
    return out


def read_tools(given) -> list[dict]:
    if not given:
        return []
    if not isinstance(given, list) or len(given) > MAX_TOOLS:
        raise BadRequest(f"tools has to be a list of at most {MAX_TOOLS}")
    for t in given:
        if not isinstance(t, dict) or t.get("type") != "function" or not isinstance(t.get("function"), dict) \
                or not isinstance(t["function"].get("name"), str):
            raise BadRequest("only tools of the type function are supported")
    return given


class Calls:
    """Remembers, for a while, which model asked for which tool.

    Some services attach a signature to a tool call and refuse the next message without it, and most programs drop what
    they don't know. So the original is kept here and put back when the same model goes on.
    """

    def __init__(self):
        self.seen: OrderedDict[tuple, tuple[str, dict]] = OrderedDict()

    def keep(self, user_id: int, model: str, calls: list[dict]) -> list[dict]:
        out = []
        for c in calls:
            ident = str(c.get("id") or "")
            if len(ident) < 8 or (user_id, ident) in self.seen:  # some services number them from 0 every time
                ident = "call_" + secrets.token_hex(8)
            fn = {**c["function"], "arguments": c["function"].get("arguments") or "{}"}  # programs read it as JSON, also when empty
            self.seen[user_id, ident] = (model, {**c, "id": ident, "function": fn})
            out.append({"id": ident, "type": "function", "function": dict(fn)})
        while len(self.seen) > 2000:
            self.seen.popitem(last=False)
        return out

    def model(self, user_id: int, messages: list[dict]) -> str | None:
        """The model that has to go on, when the last thing that happened is a tool it asked for."""
        if messages[-1]["role"] != "tool":
            return None
        return self.seen.get((user_id, messages[-1]["tool_call_id"]), (None,))[0]

    def restore(self, user_id: int, model: str, messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m.get("tool_calls"):
                calls = []
                for c in m["tool_calls"]:
                    origin, full = self.seen.get((user_id, str(c.get("id"))), (None, None))
                    fn = c["function"]
                    calls.append(full if origin == model else {"id": str(c.get("id") or ""), "type": "function", "function": {
                        "name": str(fn.get("name") or ""), "arguments": fn.get("arguments") if isinstance(fn.get("arguments"), str) else json.dumps(fn.get("arguments") or {})}})
                m = {**m, "tool_calls": calls}
            out.append(m)
        return out


class AppQuestion(Question):
    """A question from another program: its conversation instead of a saved chat, its tools instead of plugins."""

    def __init__(self, boss: Orchestrator, job: Job, messages: list[dict], tools: list[dict], private: bool, role: str | None, calls: Calls):
        super().__init__(boss, job)
        self.messages, self.app_tools, self.role, self.kept = messages, tools, role, calls
        self.private = private or self.setup["private"]  # someone who chose "only the private ones" gets that here too
        self.hands_over, self.cut = bool(tools), False
        self.sticky = calls.model(job.user["id"], messages)
        self.skill = None
        self.files = self.files.parent / "none"  # not even the names of this person's files are mentioned

    def tool_list(self, messages: list[dict]) -> list[dict]:
        return self.app_tools

    async def use_tool(self, call: dict) -> str:
        return "There is no such tool."  # a model can ask for one that it was never offered

    async def approve(self, tool: str, args: dict) -> bool:
        return False  # nobody is looking at a page where they could say yes

    def candidates(self, role: str) -> list[str]:
        names = super().candidates(role)
        if self.hands_over:
            names = [n for n in names if self.cfg.models[n].get("tools", True)]
            if self.sticky in names:
                names.remove(self.sticky)
                names.insert(0, self.sticky)
        return names

    async def _talk(self, name, key, shared, messages, *rest):
        if any(m.get("tool_calls") for m in messages):
            messages = self.kept.restore(self.job.user["id"], name, messages)
        return await super()._talk(name, key, shared, messages, *rest)

    def history(self) -> list[dict]:
        """For a plan: what was said, without the program's tool traffic."""
        out: list[dict] = []
        for m in [m for m in self.messages if m["role"] in ("user", "assistant") and m["content"].strip()][-16:]:
            if out and out[-1]["role"] == m["role"]:
                out[-1]["content"] += "\n\n" + m["content"]
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def rules(self) -> str:
        given = self.messages[0]["content"][:12000] if self.messages[0]["role"] == "system" else ""
        return super().rules() + (f"\n\nThe program this is for asks:\n{given}" if given else "")

    async def answer(self) -> str:
        if self.hands_over or self.job.mode == "quick":
            return await self.direct(self.role or ("coder" if self.hands_over else guess_role(self.job.question, self.setup["focus"])))
        return await super().answer()

    async def direct(self, role: str) -> str:
        # The program's own instructions are used as they are. Editors rely on an exact form of answer.
        messages = self.messages if self.messages[0]["role"] == "system" else [{"role": "system", "content": self.rules()}, *self.messages]
        reply = await self.ask(role, messages, tools=self.hands_over, on_text=self.show, on_model=self.show_model)
        self.cut = reply.cut
        return self.shown.strip()

    async def finish(self, cut: bool = False) -> str:
        self.cut = cut
        return await super().finish(False)

    async def shorten_history(self) -> None:
        pass


class Apps:
    def __init__(self, boss: Orchestrator):
        self.boss, self.calls = boss, Calls()

    def start(self, user: dict, body: dict) -> tuple[Job, str]:
        """Check the request and begin. Raises BadRequest."""
        body = tidy(body)
        name = str(body.get("model") or "swarmer").split("/")[-1]
        if name not in MODELS:
            raise BadRequest(f"There is no model called {name[:60]}. Use one of: {', '.join(MODELS)}.")
        mode, role, private = MODELS[name]
        messages, tools = read_messages(body.get("messages")), read_tools(body.get("tools"))
        if body.get("tool_choice") == "none":
            tools = []
        question = next(m["content"] for m in reversed(messages) if m["role"] == "user" and m["content"].strip())
        job = Job("app-" + secrets.token_hex(8), user, question, mode)
        self.boss.jobs[job.chat_id] = job  # so it is stopped when the server stops
        job.task = asyncio.create_task(self._run(job, messages, tools, private, role))
        return job, name

    async def _run(self, job: Job, *given) -> None:
        q, end = None, {}
        try:
            self.boss.cfg.refresh()
            q = AppQuestion(self.boss, job, *given, self.calls)
            text = await q.answer()
            end = {"text": text, "reason": "length" if q.cut else "stop"}
            if q.handed_over:
                # Cut off in the middle of a tool call: say so, or half a file could be written.
                end.update(reason="length" if q.cut else "tool_calls", calls=self.calls.keep(job.user["id"], *q.handed_over))
        except asyncio.CancelledError:
            end = {"error": "Stopped."}
        except (NoModelLeft, BudgetUsed) as e:
            end = {"error": str(e)}
        except Exception as e:
            traceback.print_exc()
            end = {"error": f"Something went wrong inside the server ({type(e).__name__})."}
        finally:
            await job.emit("end", **end, sent=q.sent if q else 0, received=q.received if q else 0)
            self.boss.jobs.pop(job.chat_id, None)

    @staticmethod
    def stop(job: Job) -> None:
        if job.task and not job.task.done():
            job.task.cancel()

    async def whole(self, job: Job, model: str) -> tuple[int, dict]:
        try:
            async for e in job.follow():
                if e["type"] == "end":
                    break
        finally:
            self.stop(job)  # the program went away
        if e.get("error"):
            return 503, problem(e["error"], "no_model")
        message = {"role": "assistant", "content": e["text"] or None, **({"tool_calls": e["calls"]} if e.get("calls") else {})}
        return 200, {**head(job, model, "chat.completion"), "choices": [{"index": 0, "message": message, "finish_reason": e["reason"]}],
                     "usage": usage(e)}

    async def pieces(self, job: Job, model: str, count: bool):
        """The same answer, sent while it is written."""
        top, said = head(job, model, "chat.completion.chunk"), False

        def line(delta: dict, reason=None, **more) -> str:
            return "data: " + json.dumps({**top, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}], **more}) + "\n\n"

        try:
            yield line({"role": "assistant", "content": ""})
            async for e in job.follow():
                if e["type"] == "text":
                    said = True
                    yield line({"content": e["text"]})
                elif e["type"] == "reset" and said:
                    # Sent words can't be taken back here, and two half answers could end up in someone's code.
                    yield "data: " + json.dumps(problem("The model stopped halfway. Please ask again.", "cut_off")) + "\n\n"
                    return
                elif e["type"] == "end":
                    if e.get("error"):
                        yield "data: " + json.dumps(problem(e["error"], "no_model")) + "\n\n"
                        return
                    for n, call in enumerate(e.get("calls") or []):
                        yield line({"tool_calls": [{"index": n, **call}]})
                    yield line({}, e["reason"])
                    if count:
                        yield "data: " + json.dumps({**top, "choices": [], "usage": usage(e)}) + "\n\n"
                    yield "data: [DONE]\n\n"
                elif not said:
                    yield ": working\n\n"  # a comment, so the program knows the connection is alive
        finally:
            self.stop(job)


def head(job: Job, model: str, kind: str) -> dict:
    return {"id": "chatcmpl-" + job.chat_id[4:], "object": kind, "created": int(time.time()), "model": model}


def usage(end: dict) -> dict:
    return {"prompt_tokens": end["sent"], "completion_tokens": end["received"], "total_tokens": end["sent"] + end["received"]}


def problem(text: str, code: str, kind: str = "server_error") -> dict:
    return {"error": {"message": text, "type": kind, "param": None, "code": code}}
