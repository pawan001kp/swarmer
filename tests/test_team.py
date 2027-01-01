"""The team: services, models and agents the owner adds in Settings."""
import json

import fake
import pytest

from swarm.config import Config
from swarm.team import TeamError, check_address, overlay


def add(client, model, **more):
    return client.post("/api/team/models", json={"provider": "one", "model": model, **more})


def test_everyone_sees_the_team_and_only_the_owner_changes_it(world):
    owner, friend = world.person("Owner"), world.person("Friend")
    for c in (owner, friend):
        team = c.get("/api/team").json()
        assert {"planner", "coder", "checker"} <= {p["id"] for p in team["staff"]} and team["parts"] == 5
        assert "good-key" not in json.dumps(team)
    calls = [("post", "/services", {"label": "X", "address": "https://x.example/v1"}), ("get", "/services/one/models", None),
             ("post", "/models", {"provider": "one", "model": "m-new"}), ("put", "/models/x", {"jobs": []}), ("delete", "/models/x", None),
             ("put", "/agents/x", {"about": "x"}), ("delete", "/agents/x", None), ("put", "/parts", {"parts": 3}),
             ("delete", "/services/x", None)]
    for way, path, body in calls:
        assert friend.request(way, "/api/team" + path, json=body).status_code == 403, path


def test_a_new_model_goes_first_in_its_job_and_answers(world):
    owner = world.person("Owner")
    assert "m-strong" in owner.get("/api/team/services/one/models").json()["models"]
    r = add(owner, "m-new", name="Brand New", jobs=["easy"], first=True)
    assert r.status_code == 200, r.text
    assert world.boss.cfg.roles["easy"][0] == r.json()["id"] and r.json()["tools"]
    _, events = world.ask(owner, "hello there", mode="quick")
    assert [e["name"] for e in events if e["type"] == "model"] == ["Brand New"]
    assert add(owner, "m-new").status_code == 400  # twice
    assert owner.put(f"/api/team/models/{r.json()['id']}", json={"jobs": ["coder"], "first": False}).status_code == 200
    assert r.json()["id"] not in world.boss.cfg.roles["easy"] and world.boss.cfg.roles["coder"][-1] == r.json()["id"]
    assert owner.delete(f"/api/team/models/{r.json()['id']}").status_code == 200
    assert r.json()["id"] not in world.boss.cfg.models and owner.delete("/api/team/models/a").status_code == 400


def test_a_model_that_does_not_exist_is_not_added(world):
    fake.behaviour["m-typo"] = lambda body: (404, "no such model", {})
    owner = world.person("Owner")
    r = add(owner, "m-typo", jobs=["easy"])
    assert r.status_code == 400 and "m-typo" in r.json()["detail"] and not (world.db.folder / "team.json").exists()
    assert add(owner, "two words").status_code == 400 and add(owner, "m-x", jobs=["private"]).status_code == 400


def test_a_model_without_plugins_is_noticed(world):
    fake.behaviour["m-plain"] = lambda body: (400, "no tools here", {}) if body.get("tools") else "ok"
    r = add(world.person("Owner"), "m-plain", jobs=["easy"])
    assert r.json()["tools"] is False and world.boss.cfg.models[r.json()["id"]]["tools"] is False


def test_a_new_agent_is_offered_to_the_planner_and_follows_its_instructions(world):
    owner = world.person("Owner")
    r = owner.put("/api/team/agents/Tax Helper", json={"about": "Indian income tax questions", "instructions": "Always name the SECTION.",
                                                     "like": "thinker", "model": "b", "new": True})
    assert r.json() == {"ok": True, "id": "tax-helper"}
    assert world.boss.cfg.roles["tax-helper"] == ["b", "strong"]
    fake.log.clear()
    _, events = world.ask(owner, "@tax-helper what can I claim?")
    assert [e["name"] for e in events if e["type"] == "model"] == ["B"]
    assert "Always name the SECTION." in json.dumps(fake.log[-1])
    world.ask(owner, "Build a full plan for my taxes and then compare the options", mode="swarm")
    assert any("- tax-helper: Indian income tax questions" in json.dumps(call) for call in fake.log)
    friend = world.person("Friend").get("/api/team").json()
    assert "SECTION" not in json.dumps(friend) and "tax-helper" in json.dumps(friend)
    for taken in ("coder", "private", "tax-helper"):
        assert owner.put(f"/api/team/agents/{taken}", json={"about": "x", "new": True}).status_code == 400
    assert owner.put("/api/team/agents/tax-helper", json={"about": "Tax"}).status_code == 200  # changing it is fine
    assert owner.delete("/api/team/agents/tax-helper").status_code == 200 and "tax-helper" not in world.boss.cfg.roles


def test_a_new_service_needs_its_own_key_and_leaves_nothing_behind(world, service):
    owner = world.person("Owner")
    name = owner.post("/api/team/services", json={"label": "My Lab", "address": service + "/"}).json()["id"]
    assert name == "my-lab"
    assert owner.post("/api/team/models", json={"provider": name, "model": "m-new"}).status_code == 400  # not connected yet
    assert owner.put(f"/api/keys/{name}", json={"key": "good-key-00001", "shared": True}).status_code == 200
    model = owner.post("/api/team/models", json={"provider": name, "model": "m-new", "jobs": ["easy"]})
    assert model.status_code == 200, model.text
    owner.put("/api/team/agents/helper", json={"about": "helps", "model": model.json()["id"]})
    assert owner.delete(f"/api/team/services/{name}").status_code == 200
    assert name not in world.db.shared_keys() and model.json()["id"] not in world.boss.cfg.models
    assert world.boss.cfg.agents["helper"]["model"] is None
    assert owner.delete("/api/team/services/one").status_code == 400


def test_private_chats_only_reach_an_added_service_marked_private(world, service):
    owner, cfg = world.person("Owner"), world.boss.cfg
    for label, private in (("Open", False), ("Trusted", True)):
        name = owner.post("/api/team/services", json={"label": label, "address": service, "private": private}).json()["id"]
        owner.put(f"/api/keys/{name}", json={"key": "good-key-00001", "shared": True})
        assert owner.post("/api/team/models", json={"provider": name, "model": "m-" + label.lower(), "jobs": ["easy"]}).status_code == 200
    _, events = world.ask(owner, "a secret", mode="quick", private=True)
    assert [e["name"] for e in events if e["type"] == "model"] == ["m-trusted"]
    assert not cfg.providers["my-open"].get("private")


@pytest.mark.parametrize("bad", ["", "ftp://x/v1", "http://example.com/v1", "https://user:pw@x.com/v1", "https://x.com/v1?key=1",
                                 "https://x.com/${HOME}", "https://[x/v1", "javascript:alert(1)", "http://8.8.8.8/v1"])
def test_bad_addresses_are_refused(bad):
    with pytest.raises(TeamError):
        check_address(bad)


def test_good_addresses():
    assert check_address(" https://api.x.com/v1/chat/completions ") == "https://api.x.com/v1"
    for fine in ("http://localhost:1234/v1", "http://192.168.1.9:11434/v1", "http://100.100.1.2:1/v1", "http://pc.local/v1"):
        assert check_address(fine) == fine


def test_a_broken_team_file_or_an_update_never_stops_the_server(world):
    cfg = world.boss.cfg
    path = world.db.folder / "team.json"
    for text in ("{", "[]", '{"models": {"x": 5}}', '{"models": {"x": {"provider": "gone", "id": "y"}}, "agents": {"coder": {"about": "z"}}}'):
        path.write_text(text)
        cfg.refresh()
        assert cfg.team_notes and "a" in cfg.models and "x" not in cfg.models and not cfg.error
    path.unlink()
    cfg.refresh()
    assert cfg.team_notes == []


def test_more_agents_at_once(world):
    owner = world.person("Owner")
    assert owner.put("/api/team/parts", json={"parts": 8}).status_code == 200
    assert world.boss.cfg.setting("max_tasks") == 8 and world.boss.cfg.setting("max_calls_per_question") == 20
    assert owner.put("/api/team/parts", json={"parts": 9}).status_code == 400


def test_the_shipped_list_is_never_changed(tmp_path):
    cfg = Config()
    before = json.dumps(cfg._shipped)
    team = {"providers": {}, "models": {"n": {"provider": "groq", "id": "x", "jobs": ["coder"], "first": True}}, "agents": {}, "parts": None}
    new, _ = overlay(cfg._shipped, team)
    assert new["roles"]["coder"][0] == "n" and "n" in new["roles"]["private"] and json.dumps(cfg._shipped) == before
