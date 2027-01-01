"""Problems found while reviewing the team, app keys, skills and MCP servers. Each test failed before its fix."""
import asyncio
import json
import sys
import time

import pytest
from test_apps import Program

from swarm.mcp import Web
from swarm.orchestrator import Job, Question, guess_role, links_in
from swarm.team import TeamError, check_address


def test_a_trusted_mcp_tool_still_asks_in_a_shared_chat(world):
    owner = world.person("Owner")
    chat, _ = world.ask(owner, "hello", mode="quick")
    user = {"id": 1, "name": "Owner", "admin": True}
    assert Question(world.boss, Job(chat, user, "hello", "quick")).ctx.shared is False
    world.db.add_message(chat, "user", "Friend", "use the tool", {"by": 2})
    assert Question(world.boss, Job(chat, user, "hello", "quick")).ctx.shared is True


def test_only_the_owner_sees_why_a_server_failed(world):
    code = "import sys; sys.exit('secret-path and key')"
    (world.db.folder / "mcp.json").write_text(json.dumps({"mcpServers": {"bad": {
        "command": sys.executable, "args": ["-c", code], "everyone": True}}}))
    owner, friend = world.person("Owner"), world.person("Friend")
    assert "secret-path" in owner.post("/api/plugins/refresh").text
    seen = friend.get("/api/plugins")
    assert seen.json()["mcp"][0]["state"] == "problem" and "secret-path" not in seen.text
    assert seen.json()["mcp"][0]["problem"] is None


def test_someone_who_chose_private_services_gets_only_those_in_their_editor_too(world):
    program = Program(world)
    assert program.send().status_code == 200
    world.db.set_profile(1, {"privacy": "private"})
    assert program.send().status_code == 503  # no service here is marked private
    world.edit(lambda c: c["providers"]["two"].update(private=True))
    for model in ("swarmer", "swarmer-code"):
        assert program.send(model=model).status_code == 200


@pytest.mark.parametrize("tail", [")", ".", "]}"])
def test_a_very_long_link_does_not_stop_the_server(tail):
    begun = time.monotonic()
    assert links_in("http://a.b/c" + tail * 1_000_000) == {"http://a.b/c"}
    assert time.monotonic() - begun < 3
    assert links_in("see (http://a.b/x_(y)).") == {"http://a.b/x_(y)"}


@pytest.mark.parametrize("bad", ["https://x.com\x00/v1", "https://exa\u200bmple.com/v1", "https://xn--/v1"])
def test_an_address_that_cannot_be_called_is_refused(world, bad):
    with pytest.raises(TeamError):
        check_address(bad)


def test_a_very_long_text_is_sorted_quickly():
    begun = time.monotonic()
    guess_role("write a " * 480_000)
    assert time.monotonic() - begun < 0.5


def test_a_strange_waiting_time_from_an_mcp_server_is_ignored():
    class Reply:
        async def aiter_bytes(self):
            yield b"retry: " + b"9" * 5000 + b"\ndata: x\n\n"

    async def read():
        return [e async for e in Web._events(Reply())]
    assert asyncio.run(read()) == [("x", None, None)]
