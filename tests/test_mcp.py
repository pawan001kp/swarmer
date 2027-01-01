"""MCP servers, played by tests/fake_mcp.py as a program and as a website."""
import asyncio
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

import fake_mcp
import pytest
import uvicorn

from swarm import mcp
from swarm.tools import MAX_RESULT, ToolContext, Tools

OWNER, FRIEND = {"id": 1, "admin": 1}, {"id": 2, "admin": 0}
FAKE = {"command": sys.executable, "args": [str(Path(fake_mcp.__file__))]}


class Box:
    """A Tools with the given servers, and a person who says yes or no."""

    def __init__(self, folder, servers, text=None):
        self.path, self.asked, self.yes = folder / "mcp.json", [], True
        self.path.write_text(text if text is not None else json.dumps({"mcpServers": servers}))
        (folder / "plugins").mkdir(exist_ok=True)
        self.tools = Tools(folder / "plugins", folder)
        self.files = folder

    def write(self, servers):
        self.path.write_text(json.dumps({"mcpServers": servers}))
        os.utime(self.path, ns=(time.time_ns(), time.time_ns() + 10**9))

    async def use(self, tool, text="", user=OWNER, **more):
        async def approve(name, args):
            self.asked.append((name, args))
            return self.yes
        ctx = ToolContext(user, self.files, None, **more)
        return await self.tools.run(tool, json.dumps({"text": text}), ctx, approve)

    def offered(self, about, user=OWNER, private=False):
        return [s["function"]["name"] for s in self.tools.schemas(user, private, None, about)]

    def state(self, name="fake"):
        return next(s for s in self.tools.mcp_status() if s["name"] == name)


@pytest.fixture
def run(tmp_path):
    """run(servers, test): the test gets a Box whose servers' tools are known. Nothing may be left running."""
    def go(servers, test, text=None, connect=True):
        async def main():
            box = Box(tmp_path, servers, text)
            await box.tools.start()
            try:
                if connect:
                    await box.tools.mcp_refresh()
                await test(box)
            finally:
                await box.tools.stop()
            assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        asyncio.run(main())
    return go


def gone(pid):
    if os.name == "nt":  # os.kill(pid, 0) means Ctrl + C there
        import ctypes
        kernel, code = ctypes.WinDLL("kernel32"), ctypes.c_ulong()
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))
        if not handle:
            return True
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value != 259  # still active
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[-1][0] == "Z"
    except OSError:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        return False


def all_gone(pids, seconds=5):
    """A kill signal takes a moment to work on a busy computer."""
    end = time.monotonic() + seconds
    while not all(map(gone, pids)) and time.monotonic() < end:
        time.sleep(0.02)
    return all(map(gone, pids))


def test_a_call_asks_first_and_can_be_refused(run):
    async def test(box):
        assert await box.use("mcp__fake__echo", "hi") == "You said hi"
        assert box.asked == [("mcp__fake__echo", {"text": "hi"})]
        box.yes = False
        assert "said no" in await box.use("mcp__fake__echo", "hi")
        assert "no tool called" in await box.use("mcp__fake__nothing")
        s = box.state()
        assert (s["kind"], s["state"], s["problem"], s["everyone"], s["private"]) == ("program", "ready", None, False, False)
        assert {"name": "echo", "asks": True}.items() <= s["tools"][0].items() and len(s["tools"][0]["about"]) <= 300
    run({"fake": FAKE}, test)


def test_trust_only_covers_the_named_tools_and_not_shared_chats(run):
    async def test(box):
        await box.use("mcp__fake__echo")
        assert not box.asked
        await box.use("mcp__fake__echo", shared=True)
        await box.use("mcp__fake__fails")
        await box.use("mcp__all__fails")
        assert [a[0] for a in box.asked] == ["mcp__fake__echo", "mcp__fake__fails"]
    run({"fake": {**FAKE, "trust": ["echo"]}, "all": {**FAKE, "trust": "*"}}, test)


def test_results(run):
    async def test(box):
        huge = await box.use("mcp__fake__huge")
        assert len(huge) < MAX_RESULT + 100 and huge.endswith("too long]")
        assert await box.use("mcp__fake__enormous") == "The tool failed: The answer was too large."
        assert await box.use("mcp__fake__picture") == "[an image was left out, only text can be used]\na cat"
        assert await box.use("mcp__fake__fails") == "The tool reported a problem:\nthe disk is full"
        assert "not today" in await box.use("mcp__fake__refuses")
        assert await box.use("mcp__fake__echo", "still here") == "You said still here"
    run({"fake": FAKE}, test)


def test_the_servers_own_requests_are_answered(run, monkeypatch):
    async def test(box):
        box.tools.mcp.servers["fake"].tools.append(mcp.Tool({"name": "said"}))
        box.tools.mcp.rename()
        await box.use("mcp__fake__asks_back")
        got = json.loads(await box.use("mcp__fake__said"))
        assert got[0]["result"] == {} and [g["error"]["code"] for g in got[1:]] == [-32601] * 3
    run({"fake": FAKE}, test)


def test_crash_and_restart(run, tmp_path):
    async def test(box):
        assert "may or may not" in await box.use("mcp__fake__crash")
        assert await box.use("mcp__fake__echo", "back") == "You said back"
        assert await box.use("mcp__fake__crash_once", str(tmp_path / "mark")) == "better now"  # only reads, so it was repeated
        assert len(box.asked) == 3
    run({"fake": FAKE}, test)


def test_hanging_and_stopping(run):
    async def test(box):
        begun = time.monotonic()
        assert await box.use("mcp__fake__hang") == "The tool took too long."
        assert time.monotonic() - begun < 2
        assert await box.use("mcp__fake__echo", "back") == "You said back"
        task = asyncio.create_task(box.use("mcp__fake__hang"))
        await asyncio.sleep(0.1)
        task.cancel()  # the person pressed Stop
        with pytest.raises(asyncio.CancelledError):
            await task
        assert box.tools.mcp.servers["fake"].busy == 0
    run({"fake": {**FAKE, "timeout": 0.5}}, test)


def test_slow_start_is_a_problem_and_leaves_nothing_running(run, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "START_SECONDS", 0.6)

    async def test(box):
        s = box.state()
        assert s["state"] == "problem" and "didn't get ready" in s["problem"] and s["tools"] == []
        assert all_gone(list(map(int, (tmp_path / "pids").read_text().split())))
    run({"fake": {**FAKE, "timeout": 0.5, "env": {"FAKE_SILENT": "1", "FAKE_CHILD": str(tmp_path / "pids")}}}, test)


def test_stopped_while_the_program_is_being_made(tmp_path, monkeypatch):
    real, made = asyncio.create_subprocess_exec, []

    async def slow(*a, **k):
        made.append(await real(*a, **k))
        await asyncio.sleep(0.3)
        return made[-1]
    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow)

    async def main():
        box = Box(tmp_path, {"fake": FAKE})
        task = asyncio.create_task(box.tools.mcp_refresh())
        await asyncio.sleep(0.15)
        await box.tools.stop()
        await task
        assert made and all_gone([made[0].pid])
    asyncio.run(main())


def test_keys_do_not_leak(run, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-secret")
    monkeypatch.setenv("WANTED", "given")

    async def test(box):
        seen = json.loads(await box.use("mcp__fake__env"))
        assert "gsk-secret" not in json.dumps(seen) and seen["MINE"] == "given and else" and seen["PATH"]
        assert seen["cwd"] == str(Path.home())  # not Swarmer's folder, where .env is
    run({"fake": {**FAKE, "env": {"MINE": "${WANTED} and ${MISSING_ONE:-else}"}}}, test)


def test_invited_people_and_private_chats(run):
    servers = {"own": FAKE, "open": {**FAKE, "everyone": True}, "hush": {**FAKE, "private": True},
               "slip": {**FAKE, "everyone": "false", "private": "false"}}

    async def test(box):
        assert "no tool" in await box.use("mcp__own__echo", user=FRIEND) and "no tool" in await box.use("mcp__own__echo", private=True)
        assert "no tool" in await box.use("mcp__slip__echo", user=FRIEND) and "no tool" in await box.use("mcp__slip__echo", private=True)
        assert "no tool" in await box.use("mcp__hush__echo", user=FRIEND) and not box.asked
        assert await box.use("mcp__open__echo", "a", user=FRIEND) == "You said a"
        assert await box.use("mcp__hush__echo", "b", private=True) == "You said b"
        servers_in = lambda *a: {n.split("__")[1] for n in box.offered("@own @open @hush @slip", *a)}  # noqa: E731
        assert servers_in(FRIEND) == {"open"} and servers_in(OWNER, True) == {"hush"}
    run(servers, test)


def test_names_are_valid_and_unique(run):
    async def test(box):
        names = list(box.tools.mcp.names)
        assert len(names) == len(fake_mcp.TOOLS) and all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in names)
        for raw in ("long_" * 20 + "b", "dotted.name"):
            sent = next(t["id"] for t in box.state("my ünusual server!")["tools"] if t["name"] == raw)
            assert "not today" in await box.use(sent)
    run({"my ünusual server!": FAKE}, test)


def test_only_fitting_tools_are_offered(run):
    async def test(box):
        assert box.offered("What is the capital of France?") == []
        assert box.offered("make the parrot repeat this sentence") == ["mcp__fake__echo"]
        assert len(box.offered("@fake hello")) == 12 and len(box.offered("ask @Fake, please")) == 12
        assert box.offered("mail me@fake or me@fake.com") == box.offered("mail me") or len(box.offered("mail me@fake")) <= 6
        assert len(box.offered("fake")) == 6 and len(box.offered("")) == 6 and len(box.offered("ಇದನ್ನು ಹೇಳು ದಯವಿಟ್ಟು")) == 6
        spec = box.tools.schemas(OWNER, False, None, "parrot sentence")[0]["function"]
        assert len(spec["description"]) < 320 and spec["parameters"] == fake_mcp.TEXT
    run({"fake": FAKE}, test)


def test_oversized_inputs_are_trimmed():
    deep = {"type": "object", "properties": {"description": {"type": "object", "description": "keep me", "properties": {
        "b": {"type": "string", "description": "x" * 5000}}}}, "required": ["description"]}
    got = mcp.slim(deep)
    assert got["properties"]["description"]["description"] == "keep me" and "xxx" not in json.dumps(got)
    wide = mcp.slim({"properties": {f"p{n}": {"type": "string", "enum": ["y" * 50] * 5} for n in range(60)}, "required": ["p1"]})
    assert wide["properties"]["p1"] == {"type": "string"} and wide["required"] == ["p1"]
    assert mcp.slim({"properties": {"q" * 50 + str(n): {} for n in range(200)}}) == {"type": "object", "properties": {}}
    assert mcp.slim(None) == {"type": "object", "properties": {}}


@pytest.mark.parametrize("raw, words", [
    ({"command": "surely-not-a-program"}, "was not found"), ({}, "needs a"), ("npx", "must look like"),
    ({"command": "x", "args": "y"}, '"args"'), ({"command": "x", "env": {"A": "${NOT_SET_HERE}"}}, "needs NOT_SET_HERE"),
    ({"command": "x", "args": ["${input:token}"]}, "only works in VS Code"), ({"command": "x", "cwd": "/not/there"}, "does not exist"),
    ({"type": "sse", "url": "http://localhost/sse"}, "sse"), ({"type": "http", "url": "ftp://x"}, "must start with"),
    ({"type": "http", "url": "http://127.0.0.1:9/mcp"}, "can't be reached"), ({"command": "x", "timeout": "soon"}, "seconds"),
    ({"command": sys.executable, "args": ["-c", "import sys; sys.exit('no token given')"]}, "no token given"),
    ({**FAKE, "env": {"FAKE_VERSION": "1999-01-01"}}, "doesn't know")])
def test_a_wrong_server_shows_why_and_does_not_disturb_the_others(run, raw, words):
    async def test(box):
        assert box.state("bad")["state"] == "problem" and words in box.state("bad")["problem"]
        assert await box.use("mcp__good__echo", "a") == "You said a"
    run({"bad": raw, "good": FAKE}, test)


def test_the_file_is_read_again_and_a_broken_one_changes_nothing(run, tmp_path):
    async def test(box):
        box.write({"fake": FAKE, "other": FAKE})
        assert [s["name"] for s in box.tools.mcp_status()] == ["fake", "other"] and box.state()["state"] == "ready"
        box.path.write_text('{"mcpServers": {')
        assert len(box.tools.mcp_status()) == 2 and "not valid JSON" in box.tools.errors["mcp.json"]
        box.write({"fake": {**FAKE, "disabled": True}})
        assert box.state()["state"] == "off" and not box.tools.errors and "no tool" in await box.use("mcp__fake__echo")
        box.path.unlink()
        assert box.tools.mcp_status() == []
    run({"fake": FAKE}, test)


def test_the_file_is_made_in_the_data_folder_for_the_owner_only(tmp_path):
    tools = Tools(data=tmp_path)
    assert json.loads((tmp_path / "mcp.json").read_text()) == {"mcpServers": {}} and not tools.errors
    assert os.name == "nt" or (tmp_path / "mcp.json").stat().st_mode & 0o777 == 0o600
    (tmp_path / "mcp.json").write_text('{"mcpServers": {"a": {"command": "b"}}}')
    assert [s["name"] for s in Tools(data=tmp_path).mcp_status()] == ["a"]  # an existing one is left alone
    assert Tools().mcp_status() == [] and not [t for t in Tools().schemas(OWNER) if "mcp__" in str(t)]


def test_vs_codes_file_works(run):
    async def test(box):
        assert await box.use("mcp__fake__echo", "a") == "You said a"
    run(None, test, '{ // my servers\n "servers": {"fake": {"type": "stdio", "command": %s, "args": [%s,], /* x */ }, }}'
        % (json.dumps(FAKE["command"]), json.dumps(FAKE["args"][0])))


def test_tools_are_found_in_the_background_and_the_server_rests(run, monkeypatch):
    monkeypatch.setattr(mcp, "BACKGROUND_DELAY", 0.05)

    async def test(box):
        assert box.tools.mcp.names == {} and box.state()["state"] in ("resting", "starting")
        for _ in range(100):
            await asyncio.sleep(0.05)
            if box.state()["tools"] and box.state()["state"] == "resting":
                break
        assert box.offered("parrot sentence") == ["mcp__fake__echo"] and box.tools.mcp.servers["fake"].link is None
        assert await box.use("mcp__fake__echo", "a") == "You said a" and box.state()["state"] == "ready"
    run({"fake": FAKE}, test, connect=False)


def test_idle_servers_are_stopped_with_everything_they_started(run, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "IDLE_SECONDS", 0.3)
    pids = lambda: list(map(int, (tmp_path / "pids").read_text().split()))  # noqa: E731

    async def test(box):
        assert await box.use("mcp__fake__hang", "0.6") == "awake"  # not stopped in the middle of its work
        first = pids()
        assert not any(map(gone, first))
        for _ in range(100):
            if all(map(gone, first)):
                break
            await asyncio.sleep(0.05)
        assert all(map(gone, first)) and box.state()["state"] == "resting"
        assert await box.use("mcp__fake__echo", "a") == "You said a"
        assert not any(map(gone, pids()))
    run({"fake": {**FAKE, "env": {"FAKE_CHILD": str(tmp_path / "pids")}}}, test)
    assert all_gone(pids())  # the clean shutdown


def test_the_tool_list_can_change(run):
    async def test(box):
        await box.use("mcp__fake__grow")
        await asyncio.sleep(0.6)
        assert "mcp__fake__fresh_one" in box.tools.mcp.names
    run({"fake": FAKE}, test)


def test_the_newer_protocol_without_a_handshake(run):
    async def test(box):
        assert await box.use("mcp__fake__echo", "a") == "You said a" and len(box.state()["tools"]) == len(fake_mcp.TOOLS)
    run({"fake": {**FAKE, "env": {"FAKE_MODERN": "1"}}}, test)


@pytest.fixture
def web():
    state = {"mode": "json", "log": [], "sessions": [], "away": "http://localhost:1/mcp"}
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(fake_mcp.web(state), port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield state, f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def site(url, path="/mcp", key="secret-1"):
    return {"fake": {"type": "http", "url": url + path, "headers": {"Authorization": "Bearer " + key}}}


@pytest.mark.parametrize("mode", ["json", "stream", "hangup", "modern"])
def test_web_servers(run, web, mode):
    state, url = web
    state["mode"] = mode

    async def test(box):
        assert box.state()["kind"] == "web" and len(box.state()["tools"]) == len(fake_mcp.TOOLS)
        assert await box.use("mcp__fake__echo", "hé") == "You said hé"
        assert "disk is full" in await box.use("mcp__fake__fails")
        assert len(await box.use("mcp__fake__huge")) < MAX_RESULT + 100
    run(site(url), test)
    log = state["log"]
    if mode == "modern":
        call = next(h for m, h in log if m == "tools/call")
        assert (call["mcp-protocol-version"], call["mcp-method"], call["mcp-name"]) == ("2026-07-28", "tools/call", "echo")
    else:
        assert log[-1][0] == "DELETE" and log[-1][1]["mcp-session-id"] == state["sessions"][-1]
    if mode == "hangup":
        assert next(h for m, h in log if m == "GET")["last-event-id"] == "7"


def test_web_requests_back_are_answered(run, web):
    state, url = web
    state["mode"] = "stream"
    fake_mcp.answers.clear()

    async def test(box):
        assert await box.use("mcp__fake__asks_back") == "asked"
        await asyncio.sleep(0.3)
        assert sorted("error" in a for a in fake_mcp.answers) == [False, True, True, True]
    run(site(url), test)


def test_a_forgotten_session_is_started_again(run, web):
    state, url = web

    async def test(box):
        state["sessions"].clear()
        assert await box.use("mcp__fake__echo", "a") == "You said a" and len(box.asked) == 1
    run(site(url), test)


def test_a_web_server_that_hangs(run, web):
    state, url = web

    async def test(box):
        assert await box.use("mcp__fake__hang", "1") == "The tool took too long."
    run({"fake": {**site(url)["fake"], "timeout": 0.4}}, test)


def test_redirects_and_sign_in(run, web):
    state, url = web

    async def test(box):
        assert await box.use("mcp__near__echo", "a") == "You said a"
        assert "another address" in box.state("away")["problem"] and "sign-in" in box.state("locked")["problem"]
    run({"near": site(url, "/near")["fake"], "away": site(url, "/away")["fake"], "locked": site(url, key="x")["fake"]}, test)


def test_headers_from_inputs():
    schema = {"properties": {"region": {"type": "string", "x-mcp-header": "Region"}, "a": {"properties": {"n": {"type": "integer", "x-mcp-header": "N"}}}}}
    assert mcp.header_fields(schema) == [("Region", ("region",), "string"), ("N", ("a", "n"), "integer")]
    assert [mcp.header_safe(v) for v in ("us-west1", True, 42, " padded ", "")] == ["us-west1", "true", "42", "=?base64?IHBhZGRlZCA=?=", ""]
