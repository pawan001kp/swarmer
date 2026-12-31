"""Small faults the second test round found, each with the case that showed it."""
from concurrent.futures import ThreadPoolExecutor

import fake
from fastapi.testclient import TestClient


def end(events):
    assert events[-1]["type"] == "end"
    return events[-1]


def upload(client, name):
    assert client.post("/api/files", files={"file": (name, b"text")}).status_code == 200


def test_file_names_never_go_into_a_shared_chat(world):
    owner = world.person("Owner")
    upload(owner, "divorce papers.txt")
    chat, _ = world.ask(owner, "what is a pdf file?")
    assert "divorce papers" in str(fake.log[-1]["body"]["messages"])  # fine while the chat is only theirs
    assert owner.post(f"/api/chats/{chat}/share", json={"name": "Friend"}).status_code == 200
    world.ask(owner, "and a word file?", chat=chat)
    assert "divorce papers" not in str(fake.log[-1]["body"]["messages"][0])


def test_a_burst_of_sign_ins_cannot_beat_the_limit(world, monkeypatch):
    checked = []
    real = world.db.login
    monkeypatch.setattr(world.db, "login", lambda n, p: checked.append(p) or real(n, p))
    client = TestClient(world.app, headers={"x-swarm": "1"})
    client.portal = world.person("Other").portal
    checked.clear()
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda n: client.post("/api/login", json={"name": "Owner", "password": f"wrong-{n}"}).status_code,
                              range(20)))
    assert len(checked) <= 8 and codes.count(429) >= 12


def test_signing_in_correctly_never_uses_up_the_tries(world):
    for _ in range(25):
        world.person("Friend")


def test_an_old_account_with_two_spaces_in_its_name_can_sign_in(world):
    world.db.add_user("Pawan  Kumar", "longpassword")
    world.person("Pawan  Kumar")


def test_a_new_person_with_an_old_name_is_someone_else(world):
    owner, friend = world.person("Owner"), world.person("Friend")
    chat, _ = world.ask(owner, "hello")
    owner.post(f"/api/chats/{chat}/share", json={"name": "Friend"})
    world.ask(friend, "my question", chat=chat)
    world.db.run("DELETE FROM messages WHERE id=(SELECT MAX(id) FROM messages)")  # as if the server had stopped
    ident = next(p["id"] for p in owner.get("/api/people").json() if p["name"] == "Friend")
    assert owner.delete(f"/api/people/{ident}").status_code == 200
    owner.post("/api/people", json={"name": "Friend", "password": "longpassword"})
    owner.post(f"/api/chats/{chat}/share", json={"name": "Friend"})
    assert world.person("Friend").post(f"/api/chats/{chat}/retry", json={}).status_code == 403


def test_impossible_input_gets_a_clear_refusal(world):
    owner = world.person("Owner")
    chat, _ = world.ask(owner, "hello")
    odd = owner.post(f"/api/chats/{chat}/share", content=b'{"name": "\\ud83d"}', headers={"content-type": "application/json"})
    assert odd.status_code in (400, 404)
    assert owner.get("/api/messages/99999999999999999999/download").status_code in (400, 404)
    assert end(world.ask(owner, "still working?")[1])["text"]
