"""Plugins from elsewhere: a small client for MCP servers, the kind made for Claude Code and VS Code.

mcp.json in the data folder lists them. Only that file can add one, never a web request, because a server is a program that runs here.
A server is started when one of its tools is needed and stopped again after a quiet while.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

HANDSHAKE = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # versions that begin with "initialize"
MODERN = "2026-07-28"  # from here on there is no handshake: every request says which version it speaks
CLIENT = {"name": "swarmer", "version": "1"}
START_SECONDS, CALL_SECONDS, IDLE_SECONDS, RETRY_SECONDS = 30, 60, 600, 300
BACKGROUND_DELAY = 2  # seconds after startup before the tool lists are fetched
MAX_MESSAGE, MAX_RESULT, MAX_SCHEMA, MAX_ABOUT = 8_000_000, 12_000, 4000, 300
MAX_OFFERED, MAX_MENTIONED, MAX_TOOLS = 6, 12, 500
# What a server's program gets to see of this computer's environment. Swarmer's own keys are not in it.
SAFE_ENV = set("PATH HOME USER USERNAME LOGNAME SHELL USERPROFILE HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES "
               "PROGRAMFILES(X86) COMMONPROGRAMFILES SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT TEMP TMP TMPDIR LANG LC_ALL "
               "LC_CTYPE TZ TERM PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS".split())
# Words that say nothing about which tool is meant.
COMMON = set("the and for with from that this what which when where who how why are was were can could would should will does did "
             "not but you your yours mine its our have has had let all any some one two into out about than then them they there "
             "please want need tell give show also just like more most use using used get set list run make tool tools server mcp "
             "return returns given new".split())


class Trouble(Exception):
    """A problem in plain words. The detail is for the owner only, never for a model."""

    def __init__(self, text: str, detail: str = ""):
        super().__init__(text)
        self.detail = detail


class Gone(Trouble):
    """The server went away. sent: it may have received the request before that."""

    def __init__(self, text: str, sent: bool = True):
        super().__init__(text)
        self.sent = sent


class Refused(Exception):
    """The server answered with an error."""


# the file ------------------------------------------------------------------------
def read_file(text: str) -> dict:
    """{name: settings} from the text of mcp.json. VS Code's version may have comments and a comma too many."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        string = r'("(?:\\.|[^"\\])*")'
        bare = re.sub(string + r"|//[^\n]*|/\*.*?\*/", lambda m: m[1] or "", text, flags=re.S)
        try:
            raw = json.loads(re.sub(string + r"|,(?=\s*[}\]])", lambda m: m[1] or "", bare))
        except json.JSONDecodeError:
            raise Trouble(f"mcp.json is not valid JSON (line {e.lineno}): {e.msg}") from None
    parts = [raw.get(k, {}) for k in ("servers", "mcpServers")] if isinstance(raw, dict) else [None]
    if not all(isinstance(p, dict) for p in parts) or (raw and not raw.keys() & {"servers", "mcpServers"}):
        raise Trouble('mcp.json must look like {"mcpServers": {"name": {"command": "..."}}}.')
    return {**parts[0], **parts[-1]}


def fill(value: str) -> str:
    """Puts in the ${NAME} and ${NAME:-default} parts from .env."""
    def one(m):
        name = m[1].removeprefix("env:")
        if not re.fullmatch(r"\w+", name):
            raise Trouble(f"{m[0]} only works in VS Code. Put the value in .env and write ${{NAME}} here.")
        found = os.environ.get(name) or m[2]
        if found is None:
            raise Trouble(f"It needs {name}, which isn't set. Add {name}=... to .env and restart Swarmer.")
        return found
    return re.sub(r"\$\{((?:env:)?[^}:]+(?::[^}:-][^}:]*)?)(?::-([^}]*))?\}", one, value)


def texts(settings: dict, name: str) -> dict[str, str]:
    found = settings.get(name) or {}
    if not isinstance(found, dict) or not all(isinstance(v, (str, int, float)) for v in found.values()):
        raise Trouble(f'"{name}" must be a list of names and texts, like {{"NAME": "value"}}.')
    return {str(k): fill(str(v)) for k, v in found.items()}


# what the model gets to see ------------------------------------------------------
def words(text: str) -> set[str]:
    found = re.findall(r"[^\W_]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower())
    return {re.sub(r"(?<=\w{3})(ing|ed|es|s|e)$", "", w) for w in found if len(w) > 2 and w not in COMMON}


def slim(schema) -> dict:
    """A tool's inputs as a model should get them: an object, and not too long."""
    def strip(node, depth=0):
        """Without the explanations of the deeper parts. A field that happens to be called "description" stays."""
        if isinstance(node, list):
            return [strip(n, depth) for n in node]
        if not isinstance(node, dict):
            return node
        return {k: ({n: strip(v, depth + 1) for n, v in part.items()} if k == "properties" and isinstance(part, dict)
                    else strip(part, depth + (k != "properties")))
                for k, part in node.items() if not (k in ("description", "title", "examples") and depth > keep)}

    if not isinstance(schema, dict):
        schema = {}
    schema = {k: v for k, v in schema.items() if k not in ("$schema", "$id", "title")} | {"type": "object"}
    if not isinstance(schema.get("properties"), dict):
        schema["properties"] = {}
    for keep in (None, 1, -1):  # the whole of it, then without deeper descriptions, then without any
        short = schema if keep is None else strip(schema)
        if len(json.dumps(short)) <= MAX_SCHEMA:
            return short
    fields = {n: {"type": p["type"]} if isinstance(p, dict) and isinstance(p.get("type"), str) else {}
              for n, p in schema["properties"].items()}
    short = {"type": "object", "properties": fields, "required": schema.get("required", [])}
    return short if len(json.dumps(short)) <= MAX_SCHEMA else {"type": "object", "properties": {}}


def as_text(result: dict) -> str:
    """A tool's result as text. Pictures and sound are only mentioned."""
    out, room = [], MAX_RESULT + 1
    content = result.get("content")
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict) or room <= 0:
            continue
        kind, inner = part.get("type"), part.get("resource")
        if kind == "text":
            text = str(part.get("text", ""))
        elif kind == "resource" and isinstance(inner, dict):
            text = str(inner["text"]) if "text" in inner else f"[a file was left out: {str(inner.get('uri', ''))[:300]}]"
        elif kind == "resource_link":
            text = f"{str(part.get('name', 'file'))[:200]}: {str(part.get('uri', ''))[:1000]}"
        else:
            text = f"[{'an image' if kind == 'image' else 'a sound' if kind == 'audio' else 'something'} was left out, only text can be used]"
        out.append(text[:room])
        room -= len(text)
    text = "\n".join(out)
    if not text and result.get("structuredContent") is not None:
        text = json.dumps(result["structuredContent"], ensure_ascii=False)
    if result.get("resultType") == "input_required" or "inputRequests" in result:
        return "The tool asked for more input in a way Swarmer doesn't support, so it did nothing more."
    if result.get("isError"):
        return "The tool reported a problem:\n" + (text or "(no details)")
    return text or "(The tool finished without any text.)"


class Tool:
    def __init__(self, raw: dict):
        self.name = raw["name"]
        self.about = " ".join(str(raw.get("description") or raw.get("title") or self.name).split())[:MAX_ABOUT]
        self.inputs = raw.get("inputSchema")
        self.schema = slim(self.inputs)
        hints = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
        self.repeatable = hints.get("readOnlyHint") is True or hints.get("idempotentHint") is True
        self.name_words, self.about_words = words(self.name), words(self.about)


# talking to a server -------------------------------------------------------------
class Link:
    """One conversation with a server. The two kinds below know how to carry the messages."""

    def __init__(self, server: Server):
        self.server, self.alive, self.version = server, True, None
        self.ids = itertools.count(1)
        self._closing = None

    def message(self, method: str, params: dict | None, **more) -> dict:
        params = dict(params or {})
        if self.version == MODERN:
            params["_meta"] = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientInfo": CLIENT,
                               "io.modelcontextprotocol/clientCapabilities": {}}
        return {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {}), **more}

    def reply_to(self, asked: dict) -> dict:
        """The server wants something from us. Only a ping is answered: no model, folder or question for the person."""
        if asked["method"] == "ping":
            return {"jsonrpc": "2.0", "id": asked["id"], "result": {}}
        return {"jsonrpc": "2.0", "id": asked["id"],
                "error": {"code": -32601, "message": f"Swarmer does not support {str(asked['method'])[:80]}"}}

    @staticmethod
    def answer(message: dict) -> dict:
        error = message.get("error")
        if error is not None:
            raise Refused(str(error.get("message") if isinstance(error, dict) else error)[:2000])
        return message["result"] if isinstance(message.get("result"), dict) else {}

    async def greet(self) -> None:
        try:
            hello = await self.request("initialize", {"protocolVersion": HANDSHAKE[0], "capabilities": {}, "clientInfo": CLIENT})
        except Refused as no:  # a server that only knows the newer way, without a handshake
            self.version = MODERN
            try:
                await self.request("server/discover")
            except (Refused, Trouble):
                raise Trouble(f"It refused to start a conversation: {no}"[:300]) from None
            return
        if hello.get("protocolVersion") not in HANDSHAKE:
            raise Trouble(f"It speaks a version of MCP that Swarmer doesn't know ({str(hello.get('protocolVersion'))[:20]}).")
        self.version = hello["protocolVersion"]
        await self.notify("notifications/initialized")

    async def tools(self) -> list[Tool]:
        found, cursor = {}, None
        for _ in range(50):
            page = await self.request("tools/list", {"cursor": cursor} if cursor else None)
            for raw in page.get("tools") if isinstance(page.get("tools"), list) else []:
                if isinstance(raw, dict) and isinstance(raw.get("name"), str) and raw["name"] and self.usable(raw):
                    found.setdefault(raw["name"], Tool(raw))
            cursor = page.get("nextCursor")
            if not cursor or len(found) >= MAX_TOOLS:
                break
        return list(found.values())[:MAX_TOOLS]

    def usable(self, raw: dict) -> bool:
        return True

    async def close(self) -> None:
        """Runs to the end even when the one who asked for it is stopped."""
        self.alive = False
        if not self._closing:
            self._closing = asyncio.create_task(self._close())
        await asyncio.shield(self._closing)


class Program(Link):
    """A program on this computer. One JSON message per line, in through stdin and out through stdout."""
    process, said, readers = None, b"", ()

    def __init__(self, server: Server):
        super().__init__(server)
        self.waiting: dict[int, asyncio.Future] = {}

    async def open(self) -> None:
        s = self.server
        where = s.cwd
        named = str(Path(where, Path(s.command).expanduser())) if os.path.dirname(s.command) else s.command
        env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV} | s.env
        program = shutil.which(named, path=env.get("PATH"))  # on Windows this finds npx.cmd
        if not program:
            needs = {"npx": " Install Node.js first.", "node": " Install Node.js first.", "uvx": " Install uv first.",
                     "docker": " Install Docker first."}.get(s.command, "")
            raise Trouble(f'The program "{s.command}" was not found.{needs}')
        own = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
               else {"start_new_session": True})  # its own group, so that everything it starts can be stopped with it
        birth = asyncio.create_task(asyncio.create_subprocess_exec(
            program, *s.args, cwd=where, env=env, limit=MAX_MESSAGE, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **own))
        try:
            try:
                self.process = await asyncio.shield(birth)
            except asyncio.CancelledError:  # stopped while it was being made: wait for it, or nobody could stop it later
                await asyncio.wait([birth])
                if not birth.cancelled() and not birth.exception():
                    self.process = birth.result()
                raise
        except (OSError, ValueError, NotImplementedError) as e:
            raise Trouble(f"It could not be started: {getattr(e, 'strerror', None) or e or type(e).__name__}") from None
        self.readers = [asyncio.create_task(self._listen()), asyncio.create_task(self._errors())]

    async def _errors(self) -> None:
        while piece := await self.process.stderr.read(4096):
            self.said = (self.said + piece)[-1500:]

    async def _listen(self) -> None:
        try:
            while True:
                try:
                    line = await self.process.stdout.readline()
                except ValueError:  # longer than the limit
                    self._fail(Trouble("The answer was too large."))
                    continue
                if not line:
                    break
                try:
                    got = json.loads(line)
                except (ValueError, RecursionError):
                    continue  # not a message. Some programs print other things too
                for m in got if isinstance(got, list) else [got]:
                    if isinstance(m, dict):
                        self._take(m)
        except OSError:
            pass
        self.alive = False
        self._fail(Gone("The server stopped unexpectedly."))
        self.server.home.spawn(self.close())

    def _take(self, m: dict) -> None:
        if "method" not in m:
            future = self.waiting.get(m["id"]) if isinstance(m.get("id"), int) else None
            if future and not future.done():
                future.set_result(m)
        elif m.get("id") is not None:
            with contextlib.suppress(Trouble):
                self._write(self.reply_to(m))
        elif m["method"] == "notifications/tools/list_changed":
            self.server.list_changed()

    def _fail(self, why: Exception) -> None:
        for future in self.waiting.values():
            if not future.done():
                future.set_exception(why)

    def _write(self, message: dict) -> None:
        pipe = self.process.stdin
        if not self.alive or pipe.is_closing() or pipe.transport.get_write_buffer_size() > MAX_MESSAGE:
            raise Gone("The server stopped unexpectedly.", sent=False)
        pipe.write(json.dumps(message).encode() + b"\n")

    async def notify(self, method: str, params: dict | None = None) -> None:
        self._write(self.message(method, params))

    async def request(self, method: str, params: dict | None = None, tool: Tool | None = None) -> dict:
        ident = next(self.ids)
        future = self.waiting[ident] = asyncio.get_running_loop().create_future()
        try:
            self._write(self.message(method, params, id=ident))
            return self.answer(await future)
        except asyncio.CancelledError:  # too slow, or the person pressed Stop
            with contextlib.suppress(Trouble):
                self._write(self.message("notifications/cancelled", {"requestId": ident}))
            raise
        finally:
            del self.waiting[ident]

    def _signal(self, how) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, how)

    async def _close(self) -> None:
        p = self.process
        if not p:
            return
        self._fail(Gone("The server was stopped."))
        try:
            if os.name == "nt":  # before its stdin closes: once the launcher is gone, its children can't be found
                if p.returncode is None:
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/T", "/F", "/PID", str(p.pid), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    await asyncio.wait_for(killer.wait(), 5)
            else:
                p.stdin.close()
                for how in (signal.SIGTERM, None):
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(p.wait(), 1.5)
                        break
                    if how:
                        self._signal(how)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            if os.name == "nt":
                with contextlib.suppress(OSError):
                    p.kill()
            else:
                self._signal(signal.SIGKILL)  # also whatever it left running in its group
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(p.wait(), 3)
        if self.readers:
            await asyncio.wait(self.readers, timeout=1)
        for reader in self.readers:
            reader.cancel()


def header_safe(value) -> str:
    text = ("true" if value else "false") if isinstance(value, bool) else str(value)
    if re.fullmatch(r"[!-~]([ -~\t]*[!-~])?|", text) and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode('utf-8', 'replace')).decode()}?="


def header_fields(schema, path=()) -> list[tuple]:
    """Inputs that a newer web server also wants in a header: (header, where the value is, type)."""
    found = []
    for name, part in (schema.get("properties") or {}).items() if isinstance(schema, dict) else ():
        if isinstance(part, dict):
            if "x-mcp-header" in part:
                found.append((part["x-mcp-header"], (*path, name), part.get("type")))
            found += header_fields(part, (*path, name))
    return found


class Web(Link):
    """A server at a web address. Each message is a POST, answered with JSON or a stream of events."""
    session = None

    async def open(self) -> None:
        self.url = self.server.url
        # Redirects are followed by hand, so that the headers, which may hold a key, never go to another address.
        self.http = httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(None, connect=15))

    def usable(self, raw: dict) -> bool:
        if self.version != MODERN:
            return True
        fields = header_fields(raw.get("inputSchema"))
        names = [str(f[0]).lower() for f in fields]
        return (len(set(names)) == len(names) == json.dumps(raw.get("inputSchema")).count('"x-mcp-header":')
                and all(re.fullmatch(r"[\w!#$%&'*+.^`|~-]+", n, re.A) for n in names)
                and all(f[2] in ("string", "integer", "boolean") for f in fields))

    def headers(self, message: dict, tool: Tool | None = None) -> dict:
        out = {**self.server.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.version:
            out["MCP-Protocol-Version"] = self.version
        if self.session:
            out["Mcp-Session-Id"] = self.session
        if self.version == MODERN:
            out["Mcp-Method"] = message["method"]
            if tool:
                out["Mcp-Name"] = header_safe(tool.name)
                for header, path, _ in header_fields(tool.inputs):
                    value = message["params"].get("arguments")
                    for step in path:
                        value = value.get(step) if isinstance(value, dict) else None
                    if value is not None:
                        out[f"Mcp-Param-{header}"] = header_safe(value)
        return out

    @contextlib.asynccontextmanager
    async def send(self, method: str, headers: dict, body: dict | None):
        for _ in range(4):
            async with self.http.stream(method, self.url, headers=headers, json=body) as r:
                if r.status_code not in (301, 302, 303, 307, 308):
                    yield r
                    return
                old, new = urlsplit(self.url), urlsplit(urljoin(self.url, r.headers.get("location", "")))
                same = (old.scheme, old.netloc) == (new.scheme, new.netloc)
                if not same and not (old.scheme == "http" and new.scheme == "https" and old.hostname == new.hostname):
                    raise Trouble("It sends visitors on to another address. Put the new address in mcp.json if you trust it.")
                self.url = new.geturl()
        raise Trouble("It keeps sending visitors in circles.")

    async def _post(self, message: dict, tool: Tool | None = None) -> dict | None:
        want, mark, pause = message.get("id") if "method" in message else None, None, 0.5
        headers, body, method, sent = self.headers(message, tool), message, "POST", False
        try:
            for _ in range(6):
                async with self.send(method, headers, body) as r:
                    sent = True
                    if r.status_code >= 400:
                        await self._explain(r)
                    self.session = self.session or r.headers.get("mcp-session-id")
                    if want is None or r.status_code in (202, 204):
                        return None
                    if "text/event-stream" not in r.headers.get("content-type", ""):
                        try:
                            got = json.loads(await self._all(r, MAX_MESSAGE))
                        except (ValueError, RecursionError):
                            raise Trouble("It didn't answer like an MCP server. Check the address.") from None
                        found = self._sort(got, want)
                        if found is None:
                            raise Trouble("It didn't answer the question it was asked.")
                        return found
                    async for data, ident, retry in self._events(r):
                        mark = ident or mark
                        pause = min(retry / 1000, 10) if retry is not None else pause
                        try:
                            found = self._sort(json.loads(data), want) if data else None
                        except (ValueError, RecursionError):
                            continue
                        if found is not None:
                            return found
                if not mark or self.version == MODERN:
                    break
                await asyncio.sleep(pause)  # the server hung up early on purpose; ask for the rest
                method, body, headers = "GET", None, {**headers, "Accept": "text/event-stream", "Last-Event-ID": mark}
            raise Gone("The server hung up before it answered.")
        except httpx.ConnectError:
            raise Gone("The server can't be reached. Check the address and that it is running.", sent=False) from None
        except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, UnicodeError) as e:
            raise Gone(f"The connection failed ({type(e).__name__}).", sent=sent or isinstance(e, httpx.TransportError)) from None

    async def _explain(self, r: httpx.Response) -> None:
        if r.status_code == 404 and self.session:
            raise Gone("The server forgot this conversation.", sent=False)
        try:
            self.answer(json.loads(await self._all(r, 65536)))
        except (ValueError, KeyError, AttributeError, RecursionError, Trouble):
            pass
        if r.status_code in (401, 403):
            raise Trouble('It wants a sign-in. Add a key under "headers" in mcp.json.')
        if r.status_code == 400:
            raise Refused("error 400")
        raise Trouble(f"It answered with error {r.status_code}.")

    @staticmethod
    async def _all(r: httpx.Response, most: int) -> bytes:
        got = bytearray()
        async for piece in r.aiter_bytes():
            got += piece
            if len(got) > most:
                raise Trouble("The answer was too large.")
        return bytes(got)

    @staticmethod
    async def _events(r: httpx.Response):
        """(data, id, retry) of every event in a stream."""
        rest, data, size, ident, retry = b"", [], 0, None, None
        async for piece in r.aiter_bytes():
            size += len(piece)
            if size > MAX_MESSAGE:
                raise Trouble("The answer was too large.")
            if b"\n" not in piece:
                rest += piece
                continue
            *lines, rest = (rest + piece).split(b"\n")
            for line in lines:
                name, _, value = line.rstrip(b"\r").decode("utf-8", "replace").partition(":")
                value = value.removeprefix(" ")
                if name == "data":
                    data.append(value)
                elif name == "id":
                    ident = value
                elif name == "retry" and value.isdecimal() and len(value) < 10:
                    retry = int(value)
                elif not name and not value:
                    yield "\n".join(data), ident, retry
                    data, size = [], len(rest)
        if data:
            yield "\n".join(data), ident, retry

    def _sort(self, got, want) -> dict | None:
        found = None
        for m in got if isinstance(got, list) else [got]:
            if not isinstance(m, dict):
                continue
            if "method" not in m:
                found = m if m.get("id") == want else found
            elif m.get("id") is not None:
                if self.version != MODERN:
                    self.server.home.spawn(self._reply(self.reply_to(m)))
            elif m["method"] == "notifications/tools/list_changed":
                self.server.list_changed()
        return found

    async def _reply(self, message: dict) -> None:
        with contextlib.suppress(Trouble, Refused):
            await asyncio.wait_for(self._post(message), 15)

    async def notify(self, method: str, params: dict | None = None) -> None:
        with contextlib.suppress(Refused):
            await self._post(self.message(method, params))

    async def request(self, method: str, params: dict | None = None, tool: Tool | None = None) -> dict:
        ident = next(self.ids)
        try:
            return self.answer(await self._post(self.message(method, params, id=ident), tool) or {})
        except asyncio.CancelledError:
            if self.version != MODERN and method == "tools/call" and not self.server.home.stopping:
                self.server.home.spawn(self._reply(self.message("notifications/cancelled", {"requestId": ident})))
            raise

    async def _close(self) -> None:
        if self.session:
            with contextlib.suppress(Trouble, httpx.HTTPError, httpx.InvalidURL, asyncio.TimeoutError):
                async def bye():
                    async with self.send("DELETE", self.headers({"method": ""}), None):
                        pass
                await asyncio.wait_for(bye(), 2)
        await self.http.aclose()


# one server and all of them --------------------------------------------------------
class Server:
    def __init__(self, home: Mcp, name: str, raw):
        self.home, self.name, self.raw = home, name, raw
        self.tools: list[Tool] = []
        self.link: Link | None = None
        self.starting: asyncio.Task | None = None
        self.idle: asyncio.TimerHandle | None = None
        self.busy, self.tried, self.retired, self.relisting = 0, 0.0, False, False
        self.problem = None  # what went wrong the last time it was started
        self.wrong = None    # what is wrong in the file; it can't be started at all
        self.off = self.everyone = self.private = False
        self.trust, self.kind, self.words = set(), "program", words(name)
        self.label = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
        try:
            self._read(raw)
        except Trouble as e:
            self.wrong = str(e)

    def _read(self, raw) -> None:
        if not isinstance(raw, dict):
            raise Trouble('It must look like {"command": "..."} or {"type": "http", "url": "..."}.')
        self.kind = "web" if raw.get("url") or str(raw.get("type", "stdio")) != "stdio" else "program"
        self.off = bool(raw.get("disabled"))
        # Only a plain true opens anything, so a slip like "false" in quotes keeps it closed.
        self.everyone, self.private = raw.get("everyone") is True, raw.get("private") is True
        trust = raw.get("trust") or []
        self.trust = {t for t in ([trust] if isinstance(trust, str) else trust if isinstance(trust, list) else []) if isinstance(t, str)}
        if self.off:
            return
        seconds = raw.get("timeout", CALL_SECONDS)
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not seconds > 0:
            raise Trouble('"timeout" must be a number of seconds.')
        self.timeout = min(seconds / 1000 if seconds >= 1000 else seconds, 600)  # Claude Code counts in thousandths
        if self.kind == "program":
            args = raw.get("args") or []
            if not isinstance(raw.get("command"), str) or not raw["command"].strip():
                raise Trouble('It needs a "command" or a "url".')
            if not isinstance(args, list):
                raise Trouble('"args" must be a list, like ["-y", "some-server"].')
            self.command, self.args, self.env = fill(raw["command"].strip()), [fill(str(a)) for a in args], texts(raw, "env")
            # Not Swarmer's own folder: many programs read the .env file where they are started.
            self.cwd = str(Path(fill(str(raw.get("cwd") or "~"))).expanduser())
            if not os.path.isdir(self.cwd):
                raise Trouble(f'The folder "{self.cwd}" does not exist.')
        elif raw.get("type") == "sse":
            raise Trouble('The old "sse" kind isn\'t supported. Most such servers also have an address for "type": "http".')
        else:
            self.url, self.headers = fill(str(raw.get("url") or "")), texts(raw, "headers")
            if not re.match(r"https?://[^/\s]", self.url):
                raise Trouble('"url" must start with https:// or http://.')

    @property
    def state(self) -> str:
        if self.off:
            return "off"
        if self.starting:
            return "starting"
        if self.wrong or self.problem:
            return "problem"
        return "ready" if self.link and self.link.alive else "resting"

    def asks(self, tool: Tool) -> bool:
        return not self.trust & {"*", tool.name}

    def open_to(self, user: dict, private: bool) -> bool:
        return not (self.off or self.wrong or self.retired) and bool(user["admin"] or self.everyone) and (self.private or not private)

    async def ready(self) -> Link:
        """The running server, started first when it isn't. Everyone who asks meanwhile waits for the same start."""
        if self.link and self.link.alive:
            return self.link
        if self.wrong or self.off or self.retired or self.home.stopping:
            raise Trouble(self.wrong or "This server is switched off.")
        if not self.starting:
            self.home.loop = asyncio.get_running_loop()
            self.starting = self.home.spawn(self._start())
        try:
            return await asyncio.shield(self.starting)
        except asyncio.CancelledError:
            if self.retired or self.home.stopping:
                raise Trouble("This server is being stopped.") from None
            raise

    async def _start(self) -> Link:
        self.tried = time.monotonic()
        link = (Web if self.kind == "web" else Program)(self)
        limit = max(START_SECONDS, self.timeout)
        try:
            async def begin():
                await link.open()
                await link.greet()
                return await link.tools()
            try:
                self.tools = await asyncio.wait_for(begin(), limit)
            except asyncio.TimeoutError:
                raise Trouble(f"It didn't get ready within {limit:g} seconds. The first start can take longer because it downloads "
                              'things: try again, or set "timeout": 120 for it in mcp.json.') from None
            except Refused as e:
                raise Trouble(f"It refused to list its tools: {e}"[:300]) from None
            except Exception as e:
                if isinstance(e, Trouble):
                    raise
                raise Trouble(f"It could not be used ({type(e).__name__}).") from None
            self.link, self.problem = link, None
            self._arm()
            return link
        except BaseException as e:
            with contextlib.suppress(Exception):
                await link.close()
            if isinstance(e, Trouble):
                last = getattr(link, "said", b"").decode("utf-8", "replace").strip()
                self.problem = str(e) + (f"\nIts last words: {last[-500:]}" if last else "")
            raise
        finally:
            self.starting = None
            self.home.rename()

    async def call(self, tool: Tool, args: dict) -> dict:
        self.busy += 1
        try:
            for again in (False, True):
                link = await self.ready()
                if tool.name not in {t.name for t in self.tools}:
                    raise Trouble("The server no longer has this tool.")
                try:
                    return await asyncio.wait_for(link.request("tools/call", {"name": tool.name, "arguments": args}, tool), self.timeout)
                except Gone as e:
                    await self.rest(link)
                    # Started again once. The action itself is repeated only when that can't do it twice.
                    if again or not (tool.repeatable or not e.sent):
                        raise Trouble(f"{e} The action may or may not have happened." if e.sent else str(e)) from None
                except asyncio.TimeoutError:
                    if self.busy == 1:  # it may hang for good, so the next call gets a fresh one
                        self.link = None if self.link is link else self.link
                        self.home.spawn(link.close())
                    raise Trouble("The tool took too long.") from None
        finally:
            self.busy -= 1
            self._arm()

    def _arm(self) -> None:
        """Stop it when nobody has used it for a while."""
        if self.idle:
            self.idle.cancel()
        self.idle = None
        if self.link and not self.busy and not self.home.stopping:
            self.idle = asyncio.get_running_loop().call_later(IDLE_SECONDS, lambda: self.home.spawn(self.rest_if_idle()))

    async def rest_if_idle(self) -> None:
        if not self.busy:
            await self.rest()

    async def rest(self, link: Link | None = None) -> None:
        link = link or self.link
        if link is self.link:
            self.link = None
            if self.idle:
                self.idle.cancel()
        if link:
            await link.close()

    async def retire(self) -> None:
        self.retired = True
        if self.starting:
            starting = self.starting
            starting.cancel()
            await asyncio.wait([starting])
        await self.rest()
        if self in self.home.leaving:
            self.home.leaving.remove(self)

    def list_changed(self) -> None:
        async def again():
            try:
                await asyncio.sleep(0.3)
                if self.link and self.link.alive:
                    self.tools = await asyncio.wait_for(self.link.tools(), START_SECONDS)
                    self.home.rename()
            except (Trouble, Refused, asyncio.TimeoutError):
                pass
            finally:
                self.relisting = False
        if self.link and not self.relisting:
            self.relisting = True
            self.home.spawn(again())


class Mcp:
    def __init__(self, path: Path | None):
        self.path = path
        if path:  # an empty list to begin with. It may get keys in it, so only the owner can read it
            with contextlib.suppress(OSError):
                with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                    f.write('{\n  "mcpServers": {}\n}\n')
        self.servers: dict[str, Server] = {}
        self.leaving: list[Server] = []  # no longer in the file, and still to be stopped
        self.names: dict[str, tuple[Server, Tool]] = {}
        self.error: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stopping = False
        self._stamp, self._tasks, self._lock = None, set(), threading.Lock()
        self.reread()

    def spawn(self, work) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda t: t.cancelled() or t.exception())  # nobody may be waiting for it any more
        return task

    def later(self, work) -> None:
        """Start work() from any thread. Pages are answered outside the main loop."""
        if self.loop and not self.loop.is_closed() and not self.stopping:
            with contextlib.suppress(RuntimeError):
                self.loop.call_soon_threadsafe(lambda: self.spawn(work()))

    def reread(self, force: bool = False) -> None:
        """Pick up edits. A broken edit keeps the last good list."""
        if not self.path:
            return
        with self._lock:
            try:
                stamp = self.path.stat().st_mtime_ns
            except OSError:
                stamp = 0  # no file, no servers
            if stamp == self._stamp and not force:
                return
            self._stamp = stamp
            try:
                wanted = read_file(self.path.read_text(encoding="utf-8-sig")) if stamp else {}
            except Trouble as e:
                self.error = str(e)
                return
            except (OSError, ValueError, RecursionError) as e:
                self.error = f"mcp.json could not be read ({type(e).__name__}). Save it as UTF-8 text."
                return
            old, self.error = self.servers, None
            fresh = {n: Server(self, n, raw) for n, raw in wanted.items()}
            for name, new in fresh.items():
                was = old.get(name)
                if was and was.raw == new.raw and not was.wrong and not new.wrong:
                    fresh[name] = was
            self.servers = fresh
            for name, was in old.items():
                if fresh.get(name) is not was:
                    was.retired = True
                    if was.link or was.starting:
                        self.leaving.append(was)
                        self.later(was.retire)
        self.rename()

    def rename(self) -> None:
        """Gives every tool a name that models accept: letters, digits, _ and -, at most 64, no two the same."""
        plain = [(re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp__{s.name}__{t.name}"), s, t) for s in self.servers.values() for t in s.tools]
        count: dict[str, int] = {}
        for name, _, _ in plain:
            count[name] = count.get(name, 0) + 1
        names = {}
        for name, s, t in plain:
            if len(name) > 64 or count[name] > 1:
                name = f"{name[:53]}_{hashlib.sha256(json.dumps([s.name, t.name]).encode()).hexdigest()[:10]}"
            names[name] = (s, t)
        self.names = names

    # when things run --------------------------------------------------------------
    def start(self) -> None:
        self.loop, self.stopping = asyncio.get_running_loop(), False
        self.loop.call_later(BACKGROUND_DELAY, self.look)

    def look(self) -> None:
        """Fetch the tools of servers nobody has asked yet, one after the other, and let each rest again."""
        now = time.monotonic()
        todo = [s for s in self.servers.values() if not (s.off or s.wrong or s.starting or s.link or s.tools)
                and (not s.tried or s.problem and now - s.tried > RETRY_SECONDS)]
        if not todo or not self.loop or self.stopping:
            return
        for s in todo:
            s.tried = now

        async def each():
            for s in todo:
                with contextlib.suppress(Trouble):
                    await s.ready()
                    await s.rest_if_idle()
        self.later(each)

    async def refresh(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.reread(force=True)
        few = asyncio.Semaphore(3)

        async def one(s: Server):
            async with few:
                with contextlib.suppress(Trouble):
                    await s.rest_if_idle()
                    await s.ready()
        await asyncio.gather(*(one(s) for s in self.servers.values() if not s.off and not s.wrong))

    async def stop(self) -> None:
        self.stopping = True
        servers = list(self.servers.values())
        await asyncio.gather(*(s.retire() for s in [*servers, *self.leaving]), return_exceptions=True)
        await asyncio.sleep(0)
        tasks = [t for t in self._tasks if t is not asyncio.current_task()]
        if tasks:
            _, slow = await asyncio.wait(tasks, timeout=6)
            for t in slow:
                t.cancel()
        for s in servers:
            s.retired = False  # so that start() can be used again

    def status(self) -> list[dict]:
        self.reread()
        self.look()
        sent = {id(t): name for name, (_, t) in list(self.names.items())}
        return [{"name": s.name, "kind": s.kind, "state": s.state, "problem": None if s.off else s.wrong or s.problem,
                 "everyone": s.everyone, "private": s.private,
                 "tools": [{"name": t.name, "about": t.about, "asks": s.asks(t), "id": sent.get(id(t))} for t in s.tools]}
                for s in self.servers.values()]

    # for the model ------------------------------------------------------------------
    def schemas(self, user: dict, private: bool, about: str) -> list[dict]:
        """Only the few tools that fit the question, because every description is paid for with every call."""
        self.reread()
        if not self.servers:
            return []
        self.look()
        open_ = [(name, s, t) for name, (s, t) in self.names.items() if s.open_to(user, private)]
        if not open_:
            return []
        about = about[-20000:]
        recent, whole = words(about[-1500:]), words(about)
        called = {m.lower().rstrip(".-") for m in re.findall(r"(?<![\w.@/])@([\w.-]+)", about)}
        scored = []
        for name, s, t in open_:
            named = s.words | t.name_words
            score = sum(3 * len(named & seen) + len((t.about_words - named) & seen) for seen in (recent, whole))
            scored.append((-score, name, s, t))
        scored.sort(key=lambda x: x[:2])
        chosen, taken = [], {}
        for _, name, s, t in scored:
            if called & {s.name.lower(), s.label.lower()} and taken.get(s.name, 0) < MAX_MENTIONED and len(chosen) < 2 * MAX_MENTIONED:
                taken[s.name] = taken.get(s.name, 0) + 1
                chosen.append((name, s, t))
        letters = [c for c in about if c.isalpha()]
        foreign = sum(not c.isascii() for c in letters) > 0.3 * len(letters)  # English descriptions can't match these words
        for score, name, s, t in scored:
            if len(chosen) >= MAX_OFFERED:
                break
            if s.name not in taken and (score <= -3 or foreign or not about):
                chosen.append((name, s, t))
        return [{"type": "function", "function": {"name": name, "description": f"[{s.name[:40]}] {t.about}", "parameters": t.schema}}
                for name, s, t in chosen]

    async def run(self, name: str, args: dict, ctx, approve) -> str:
        self.reread()

        def find():
            s, t = self.names.get(name, (None, None))
            return (s, t) if s and s.open_to(ctx.user, ctx.private) else (None, None)
        server, tool = find()
        if not server:
            return f"There is no tool called {name}."
        # In a shared chat someone else's message could have talked the model into it, so there trust doesn't count.
        if (server.asks(tool) or getattr(ctx, "shared", False)) and not await approve(name, args):
            return "The person said no to this action. Do not try it again."
        self.reread()
        now, _ = find()
        if now is not server:  # the file was changed while the question was open
            return f"There is no tool called {name} any more."
        try:
            return as_text(await server.call(tool, args))
        except Refused as e:
            return f"The tool reported a problem:\n{e}"
        except Trouble as e:
            return str(e) if str(e) == "The tool took too long." else f"The tool failed: {e}"
