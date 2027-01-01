"""The usage table, the live writing of each part, and the fixes that came out of bench.py."""
import json
import sqlite3
import time

import fake
import pytest
from swarm.db import DB
from swarm.orchestrator import glance, looks_simple
from swarm.providers import estimate_tokens
from test_swarm import TWO, end, plan, planner

WRITERS = plan(("t1", "One", "writer", "first job", []), ("t2", "Two", "writer", "second job", []))


def service(client, name):
    return next(s for s in client.get("/api/usage").json()["services"] if s["id"] == name)


def row(client, name):
    return next(m for s in client.get("/api/usage").json()["services"] for m in s["models"] if m["name"] == name)


def canvas(events, ident):
    """What the page shows for a part, drawn the way the page does it."""
    text = ""
    for e in events:
        if e.get("id") != ident:
            continue
        if e["type"] == "writing":
            text = e["text"] if e.get("fresh") else text + e["text"]
        elif e["type"] == "task" and "output" in e:
            text = e["output"]
    return text


def pieces(events, ident):
    return [e for e in events if e["type"] == "writing" and e["id"] == ident]


def system(entry):
    return entry["body"]["messages"][0]["content"]


# --- the usage table ------------------------------------------------------------------
def test_usage_after_a_team_run(world):
    world.edit(lambda c: (c["models"]["a"].update(rpd=20), c["providers"]["two"].update(rpd=50)))
    fake.behaviour["m-a"] = planner(TWO)
    me = world.person("Owner")
    world.ask(me, "go", "swarm")
    a, review, two = row(me, "A"), row(me, "REVIEW"), service(me, "two")
    assert (a["used"], a["limit"], a["left"]) == (4, 20, 16)  # plan, two parts, combine
    assert review["used"] == 1 and review["limit"] is None and review["left"] is None
    assert (two["used"], two["limit"], two["left"]) == (1, 50, 49)
    assert service(me, "one")["limit"] is None and 0 < two["resets_in"] <= 86400
    sent = sum(estimate_tokens(x["body"]["messages"]) + (len(json.dumps(x["body"]["tools"])) // 3 if "tools" in x["body"] else 0)
               for x in fake.log if x["model"] == "m-a")
    assert a["sent"] == sent and a["received"] > 0
    week = me.get("/api/usage").json()["week"]
    assert len(week) == 7 and week[-1]["calls"] == 5
    assert week[-1]["tokens"] == a["sent"] + a["received"] + review["sent"] + review["received"]


def test_looking_at_usage_makes_no_calls(world):
    world.person("Owner").get("/api/usage")
    assert not fake.log and not fake.seen


def test_left_never_goes_below_zero(world):
    world.edit(lambda c: c["models"]["a"].update(rpd=3))
    me = world.person("Owner")
    for _ in range(3):
        world.ask(me, "hello")
    world.edit(lambda c: c["models"]["a"].update(rpd=2))
    assert row(me, "A")["left"] == 0 and row(me, "A")["blocked"] == "daily limit reached"


def test_usage_shows_no_keys_and_needs_a_login(world):
    from fastapi.testclient import TestClient
    owner, friend = world.person("Owner"), world.person("Friend")
    assert friend.put("/api/keys/two", json={"key": "friend-key-0002"}).status_code == 200
    world.ask(owner, "hello")
    world.ask(friend, "hello")
    tags = [world.boss.pool.key_tag(k) for k in fake.KEYS]
    for person in (owner, friend):
        text = person.get("/api/usage").text
        assert not any(secret in text for secret in (*fake.KEYS, *tags)) and "key_tag" not in text
    assert TestClient(world.app).get("/api/usage").status_code == 401


def test_a_guest_sees_their_own_week_and_share(world):
    owner, friend = world.person("Owner"), world.person("Friend")
    world.ask(owner, "hello")
    world.ask(owner, "hello")
    world.ask(friend, "hello")
    mine = friend.get("/api/usage").json()
    assert mine["week"][-1]["calls"] == 1 and mine["guest"] == {"limit": 5, "used": 1}
    assert owner.get("/api/usage").json()["guest"] is None
    # With a key of their own, they see only what that key did.
    friend.put("/api/keys/one", json={"key": "friend-key-0002"})
    assert service(friend, "one")["used"] == 0 and service(friend, "one")["mine"]
    assert service(owner, "one")["used"] == 3 and not service(owner, "one")["mine"]


@pytest.mark.parametrize("listens", [True, False])
def test_calls_left_as_the_service_reports_them(world, listens):
    world.edit(lambda c: c["providers"]["one"].update(daily_headers=listens))

    def with_headers(body):
        r = fake.say("hi")
        r.headers.update({"x-ratelimit-remaining-requests": "988", "x-ratelimit-limit-requests": "1000"})
        return r
    fake.behaviour["m-a"] = with_headers
    me = world.person("Owner")
    world.ask(me, "hello")
    a = row(me, "A")
    assert (a["service_left"], a["service_limit"]) == ((988, 1000) if listens else (None, None))


def test_exact_token_counts_are_used_when_sent(world):
    used = json.dumps({"choices": [], "usage": {"prompt_tokens": 123, "completion_tokens": 45}})
    fake.behaviour["m-a"] = lambda b: fake.raw(fake.piece(content="hi"), fake.piece("stop"), "data: " + used, "data: [DONE]")
    me = world.person("Owner")
    world.ask(me, "hello")
    assert (row(me, "A")["sent"], row(me, "A")["received"]) == (123, 45)


def test_a_database_without_the_tokens_table_is_upgraded(tmp_path):
    db = DB(tmp_path)
    db.add_user("Owner", "longpassword", admin=True)
    file = next(p for p in tmp_path.iterdir() if p.suffix in (".db", ".sqlite", ".sqlite3"))
    with sqlite3.connect(file) as old:
        old.execute("DROP TABLE tokens")
        old.execute("PRAGMA user_version=2")
    old.close()
    db = DB(tmp_path)
    db.count_tokens("2027-01-01", "tag", "one", "a", 1, 10, 5)
    db.count_tokens("2027-01-01", "tag", "one", "a", 1, 1, 1)
    assert db.token_count("2027-01-01", "tag", "one", "a") == (11, 6) and db.login("Owner", "longpassword")


# --- parts while they are being written ---------------------------------------------------
def slowly(text):
    return planner(WRITERS, lambda b: fake.say(text, slow=0.03) if b["messages"][-1]["content"].endswith("job") else None)


def test_the_pieces_of_a_part_add_up_to_its_output(world):
    text = "".join(f"word{n} " for n in range(30)) + "the end"
    fake.behaviour["m-a"] = slowly(text)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    for ident in ("t1", "t2"):
        got = pieces(ev, ident)
        assert got[0]["fresh"] and "".join(e["text"] for e in got) == text
        assert 3 < len(got) < 15  # a few times a second, not once per word
    assert end(ev)["detail"]["tasks"][0]["output"] == text


def test_a_part_starts_afresh_when_another_model_takes_over(world):
    fake.behaviour["m-a"] = planner(WRITERS, lambda b: fake.raw(fake.piece(content="half an ans"))
                                    if b["messages"][-1]["content"] == "first job" else None)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    got = pieces(ev, "t1")
    assert got[1]["text"] == "half an ans" and sum(bool(e.get("fresh")) for e in got) >= 2
    drawn = [e for e in ev if not (e["type"] == "task" and "output" in e)]  # from the pieces alone
    assert canvas(drawn, "t1") == canvas(ev, "t1") == "answer from m-b"


def test_a_phone_that_reconnects_midway_gets_the_right_picture(world):
    text = "".join(f"word{n} " for n in range(30)) + "the end"
    fake.behaviour["m-a"] = slowly(text)
    me = world.person("Owner")
    chat, ev = world.ask(me, "go", "swarm")
    for n in range(len(ev)):
        both = ev[:n] + world.events(me, chat, n)
        assert both == ev
    assert canvas(ev, "t1") == canvas(ev, "t2") == text
    begin = ev.index(pieces(ev, "t1")[2])
    assert canvas(ev[:begin], "t1") == text[:len(canvas(ev[:begin], "t1"))]


# --- a silent model ------------------------------------------------------------------------
def test_a_silent_model_is_left_when_another_can_take_over(world):
    world.edit(lambda c: c["settings"].update(switch_after_seconds=0.4))
    fake.behaviour["m-a"] = lambda b: fake.raw(forever=": wait")
    begun = time.monotonic()
    _, ev = world.ask(world.person("Owner"), "hello")
    assert end(ev)["text"] == "answer from m-b" and time.monotonic() - begun < 3


def test_the_only_model_gets_all_the_time_it_needs(world):
    world.edit(lambda c: (c["settings"].update(switch_after_seconds=0.2), c["roles"].update(easy=["a"])))
    fake.delay["s"] = 0.8
    assert end(world.ask(world.person("Owner"), "hello")[1])["text"] == "answer from m-a"


def test_a_model_may_have_its_own_patience(world):
    world.edit(lambda c: (c["settings"].update(switch_after_seconds=0.2), c["models"]["a"].update(switch_after_seconds=5)))
    fake.delay["s"] = 0.8
    assert end(world.ask(world.person("Owner"), "hello")[1])["text"] == "answer from m-a"


# --- fewer tokens ------------------------------------------------------------------------------
def test_the_combiner_sees_only_the_ends_of_a_long_part(world):
    text = "START " + "x" * 6000 + " MIDDLE " + "y" * 6000 + " FINISH"
    fake.behaviour["m-a"] = planner(WRITERS, lambda b: text if b["messages"][-1]["content"] == "first job" else None)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    asked = next(x for x in fake.log if x["body"]["messages"][-1]["content"].startswith("The person asked:"))
    seen = asked["body"]["messages"][-1]["content"]
    assert "START" in seen and "FINISH" in seen and "MIDDLE" not in seen and len(seen) < 4000
    assert end(ev)["text"].count(text) == 1  # the marker still puts in every letter
    assert glance("short part") == "short part"


def test_a_long_part_the_combiner_forgot_is_added_whole(world):
    text = "START " + "x" * 6000 + " FINISH"

    def work(b):
        last = b["messages"][-1]["content"]
        return text if last == "first job" else "All done!" if last.startswith("The person asked:") else None
    fake.behaviour["m-a"] = planner(WRITERS, work)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    assert end(ev)["text"] == f"All done!\n\n## One\n\n{text}"


def test_the_file_tool_is_described_only_to_people_with_files(world):
    me = world.person("Owner")

    def tools():
        fake.log.clear()
        world.ask(me, "hello")
        return {t["function"]["name"] for t in fake.log[0]["body"].get("tools", [])}
    before = tools()
    assert "read_file" not in before and "calculator" in before
    me.post("/api/files", files={"file": ("notes.txt", b"hi")})
    assert before | {"read_file"} <= tools()


def test_one_long_writing_job_is_not_planned(world):
    text = "Rewrite this email so it sounds kinder. " + "I waited for your reply all week. " * 20
    assert looks_simple(text) and not looks_simple("Build a shop and then write an email. " + text)
    world.ask(world.person("Owner"), text)
    assert len(fake.log) == 1


def test_special_tools_are_described_only_when_they_could_help(world):
    world.boss.tools.plugins["weather"] = world.boss.tools.plugins["current_time"]  # any plugin will do
    about = lambda text: {t["function"]["name"] for t in world.boss.tools.schemas({"admin": 1}, False, None, text)}  # noqa: E731
    assert "weather" in about("Do I need an umbrella in Pune?") and "weather" not in about("Write a login page")
    assert {"calculator", "web_search"} <= about("Write a login page")
    assert "weather" in about("कल बारिश होगी?")  # the words to look for are English, so nothing is left out here
    assert "weather" in about("user: weather in Delhi?\nassistant: 31 degrees\nuser: and in Pune?")


def test_a_failure_does_not_send_a_part_to_a_full_service(world):
    """Two parts start on service one. It fails, and by then service two is full, while service three is free."""
    def change(c):
        c["providers"]["two"].update(parallel=1)
        c["providers"]["three"] = {**c["providers"]["two"], "parallel": 4}
        c["models"]["c"] = {"provider": "three", "id": "m-c", "name": "C"}
        c["roles"].update(planner=["strong"], writer=["a", "b", "c"], combiner=["strong"])
    world.edit(change)
    fake.behaviour["m-strong"] = planner(WRITERS)
    fake.behaviour["m-a"] = lambda b: (500, "down", {})
    fake.behaviour["m-b"] = lambda b: fake.say("x" * 140, slow=0.05)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    assert {t["model"] for t in end(ev)["detail"]["tasks"]} == {"B", "C"}


def test_room_is_left_for_however_many_tools_there_are(world):
    world.edit(lambda c: [m.update(tpm=8000, max_tokens=4000) for m in c["models"].values()])
    world.boss.tools.plugins["calculator"].DESCRIPTION = "x" * 6000
    me = world.person("Owner")
    chat, _ = world.ask(me, "hello")
    for n in range(4):
        world.db.add_message(chat, "assistant" if n % 2 else "user", "Owner", "long " * 1500, {"by": 1})
    world.boss.pool.tokens.clear()
    _, ev = world.ask(me, "and now?", chat=chat)
    assert not end(ev)["detail"]["failed"], end(ev)["text"]
    body = fake.log[-1]["body"]
    assert estimate_tokens(body["messages"]) + len(json.dumps(body["tools"])) // 3 + body["max_tokens"] <= 8000
