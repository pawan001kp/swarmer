"""The backup model on this computer, with a pretend Ollama."""
import json
import time

import fake
import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

from swarm.team import overlay

disk: list[str] = []
broken = {"error": None}


@fake.app.get("/api/tags")
def tags():
    return {"models": [{"name": n, "size": 10**9} for n in disk]}


@fake.app.post("/api/pull")
async def pull(request: Request):
    model = (await request.json())["model"]

    async def gen():
        yield json.dumps({"status": "pulling manifest"}) + "\n"
        if broken["error"]:
            yield json.dumps({"error": broken["error"]}) + "\n"
            return
        for done in (10, 100):
            yield json.dumps({"status": "pulling", "digest": "x", "total": 100, "completed": done}) + "\n"
        disk.append(model)
        yield json.dumps({"status": "success"}) + "\n"
    return StreamingResponse(gen())


@fake.app.delete("/api/delete")
async def delete(request: Request):
    disk.remove((await request.json())["model"])
    return {}


@pytest.fixture
def home(world, service):
    disk.clear()
    broken["error"] = None
    world.edit(lambda c: c["providers"].update(offline={"base_url": service, "key_env": None, "private": True}))
    fake.KEYS.add("")  # Ollama needs no key
    yield world
    fake.KEYS.discard("")


def download(client, model):
    r = client.post("/api/local/pull", json={"model": model})
    assert r.status_code == 200, r.text
    for _ in range(200):
        now = client.get("/api/local").json()
        if now["pull"]["state"] != "working":
            return now
        time.sleep(0.02)
    raise AssertionError("the download never ended")


def models(events):
    return [e["name"] for e in events if e["type"] == "model"]


def test_a_download_becomes_the_backup_and_answers_only_when_nothing_else_can(home):
    owner = home.person("Owner")
    now = download(owner, "tiny:1b")
    assert now["pull"]["state"] == "done" and now["models"] == [{"id": "tiny:1b", "size": 1.0, "backup": True}]
    _, events = home.ask(owner, "hello there", mode="quick")
    assert models(events) == ["A"]
    for m in ("m-a", "m-b", "m-strong", "m-review"):
        fake.behaviour[m] = lambda body: (500, "down", {})
    chat, events = home.ask(owner, "Compare two database designs and write code for both", mode="swarm")
    assert models(events)[-1] == "tiny:1b (this computer)"
    assert "answer from tiny:1b" in home.db.messages(chat)[-1]["content"]


def test_backup_can_be_switched_off_and_deleted(home):
    owner = home.person("Owner")
    download(owner, "tiny:1b")
    assert owner.post("/api/local/backup", json={"model": "tiny:1b", "on": False}).status_code == 200
    assert not home.boss.cfg.backups("easy")
    assert owner.post("/api/local/backup", json={"model": "nope:1b", "on": True}).status_code == 400
    assert owner.post("/api/local/remove", json={"model": "tiny:1b"}).status_code == 200
    assert not disk and not any(m["id"] == "tiny:1b" for m in home.boss.cfg.models.values())


def test_a_failed_download_says_why_and_adds_nothing(home):
    owner = home.person("Owner")
    broken["error"] = "no such model"
    now = download(owner, "typo:1b")
    assert now["pull"]["state"] == "failed" and "no such model" in now["pull"]["message"]
    assert not home.boss.cfg.backups("easy")
    for bad in ("", "two words", "../x", "http://x/y"):
        assert owner.post("/api/local/pull", json={"model": bad}).status_code == 400, bad


def test_only_the_owner(home):
    friend = home.person("Friend")
    assert friend.get("/api/local").status_code == 403
    for path in ("pull", "stop", "backup", "remove"):
        assert friend.post("/api/local/" + path, json={"model": "x:1b", "on": True}).status_code == 403


def test_backup_is_last_but_a_chosen_agent_model_is_first():
    from swarm.config import Config
    team = {"providers": {"gpt": {"label": "OpenAI", "base_url": "https://api.openai.com/v1"}}, "parts": None,
            "models": {"tiny": {"provider": "offline", "id": "tiny:1b", "backup": True}},
            "agents": {"helper": {"about": "x", "like": "writer", "model": "tiny"}}}
    made, notes = overlay(Config()._shipped, team)
    assert not notes and made["roles"]["writer"][-1] == "tiny" and made["roles"]["helper"][0] == "tiny"
    assert "helper" not in made["backups"] and "tiny" not in made["roles"]["planner"] + made["roles"]["checker"]
    assert made["providers"]["gpt"]["limit_field"] == "max_completion_tokens"


def test_an_unreachable_service_is_tried_once(home):
    """Without internet, waiting for every model of a dead service in turn would take minutes."""
    owner = home.person("Owner")
    download(owner, "tiny:1b")
    home.edit(lambda c: [c["providers"][p].update(base_url="http://127.0.0.1:9/v1") for p in ("one", "two")])
    home.edit(lambda c: c["roles"].update(easy=["a", "strong", "b", "review"]))
    tried, real = [], home.boss.pool.http.stream

    def stream(way, url, **more):
        tried.append(more["json"]["model"])
        return real(way, url, **more)
    home.boss.pool.http.stream = stream
    _, events = home.ask(owner, "hello there", mode="quick")
    assert tried == ["m-a", "m-b", "tiny:1b"] and models(events)[-1] == "tiny:1b (this computer)"


def test_the_team_page_shows_who_works_on_what(home):
    owner, friend = home.person("Owner"), home.person("Friend")
    seen = {}

    def busy(body):
        for who, client in (("owner", owner), ("friend", friend)):
            user = home.db.one("SELECT id FROM users WHERE name=?", who.title())["id"]
            seen[who] = [(w["model"], w["role"], w["user"] == user) for w in home.boss.working]
    fake.behaviour["m-a"] = busy
    home.ask(owner, "hello there", mode="quick")
    assert seen["owner"] == [("a", "easy", True)] and seen["friend"] == [("a", "easy", False)]
    assert not home.boss.working
    home.boss.working.append({"model": "a", "role": "coder", "part": "Secret plan", "user": 1, "since": time.time()})
    mine = {m["id"]: m for m in owner.get("/api/team/now").json()}
    assert mine["a"]["doing"][0]["part"] == "Secret plan" and mine["a"]["jobs"] and mine["a"]["today"] == 1
    assert "Secret plan" not in friend.get("/api/team/now").text
