import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
import fake  # noqa: E402

from swarm.config import REQUIRED_ROLES as ROLES  # noqa: E402


@pytest.fixture(scope="session")
def service():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(fake.app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}/v1"


@pytest.fixture
def world(service, tmp_path, monkeypatch):
    """A fresh server with two fake services, an owner and a friend."""
    from fastapi.testclient import TestClient
    fake.log.clear(), fake.behaviour.clear()
    fake.delay["s"] = 0
    fake.seen.clear(), fake.listed.update(status=200, models=["m-a", "m-b", "m-strong", "m-review"], open=False)
    monkeypatch.setenv("KEY_ONE", "good-key-00001")
    monkeypatch.setenv("KEY_TWO", "good-key-00001")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    config = {
        "settings": {"guest_daily_calls": 5},
        "providers": {"one": {"base_url": service, "key_env": "KEY_ONE", "parallel": 4},
                      "two": {"base_url": service, "key_env": "KEY_TWO", "parallel": 4}},
        "models": {n: {"provider": p, "id": "m-" + n, "name": n.upper()} for n, p in
                   (("a", "one"), ("b", "two"), ("strong", "one"), ("review", "two"))},
        "roles": {**{r: ["a", "b"] for r in ROLES}, "thinker": ["strong"], "checker": ["review"]}}
    path = tmp_path / "models.json"
    path.write_text(json.dumps(config))
    monkeypatch.setenv("SWARM_CONFIG", str(path))
    from swarm.app import make_app
    app = make_app(tmp_path / "data")

    class World:
        db, boss, config_path = app.state.db, app.state.boss, path

        def person(self, name, password="longpassword"):
            c = TestClient(app, headers={"x-swarm": "1"})
            c.portal = portal
            assert c.post("/api/login", json={"name": name, "password": password}).status_code == 200
            return c

        def edit(self, change):
            change(config)
            path.write_text(json.dumps(config))

        def ask(self, client, text, mode="auto", chat=None, **more):
            r = client.post("/api/ask", json={"text": text, "mode": mode, "chat_id": chat, **more})
            assert r.status_code == 200, r.text
            chat = r.json()["chat_id"]
            return chat, self.events(client, chat)

        def events(self, client, chat, start=0):
            r = client.get(f"/api/chats/{chat}/live?start={start}")
            return [e for e in map(json.loads, r.text.splitlines()) if e["type"] != "ping"]

    with TestClient(app) as base:
        portal = base.portal
        w = World()
        w.app = app
        w.db.add_user("Owner", "longpassword", admin=True)
        w.db.add_user("Friend", "longpassword")
        w.db.add_user("Other", "longpassword")
        yield w
