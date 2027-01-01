"""Starring chats, folders, searching inside messages and downloading a whole chat."""
import sqlite3

from swarm.db import DB


def chat(world, name, title="A chat", text="hello"):
    user = world.db.one("SELECT id FROM users WHERE name=?", name)["id"]
    chat_id = world.db.new_chat(user, title)
    world.db.add_message(chat_id, "user", name, text)
    return chat_id


def row(client, chat_id):
    return next(c for c in client.get("/api/chats").json() if c["id"] == chat_id)


def test_marks_belong_to_one_person(world):
    friend, other = world.person("Friend"), world.person("Other")
    c = chat(world, "Friend")
    friend.post(f"/api/chats/{c}/share", json={"name": "Other"})
    updated = row(friend, c)["updated"]
    assert (row(friend, c)["starred"], row(friend, c)["folder"]) == (False, "")
    assert friend.patch(f"/api/chats/{c}/mark", json={"starred": True}).json() == {"starred": True, "folder": ""}
    assert friend.patch(f"/api/chats/{c}/mark", json={"folder": "  College  work "}).json() == {"starred": True, "folder": "College work"}
    assert row(friend, c)["updated"] == updated
    assert (row(other, c)["starred"], row(other, c)["folder"]) == (False, "")
    assert other.patch(f"/api/chats/{c}/mark", json={"folder": "Shared"}).status_code == 200  # a member may, not only the owner
    assert row(friend, c)["folder"] == "College work" and row(other, c)["folder"] == "Shared"
    friend.patch(f"/api/chats/{c}/mark", json={"starred": False, "folder": ""})
    assert (row(friend, c)["starred"], row(friend, c)["folder"]) == (False, "")
    friend.post(f"/api/chats/{c}/share", json={"name": "Other", "on": False})
    assert world.db.all("SELECT * FROM marks") == []


def test_folder_limits(world):
    friend = world.person("Friend")
    ids = [chat(world, "Friend") for _ in range(32)]
    put = lambda c, name: friend.patch(f"/api/chats/{c}/mark", json={"folder": name})
    assert put(ids[0], "x" * 31).status_code == 400 and put(ids[0], "x" * 30).status_code == 200
    for n, c in enumerate(ids[:30]):
        assert put(c, f"Folder {n}").status_code == 200
    assert put(ids[30], "One more").status_code == 400
    assert put(ids[30], "folder 3").json()["folder"] == "Folder 3"  # an existing folder is fine, in its own spelling
    assert put(ids[0], "Renamed").status_code == 200  # its old folder was empty after this, so there are still 30


def test_other_peoples_chats_stay_closed(world):
    friend, other = world.person("Friend"), world.person("Other")
    c = chat(world, "Friend", text="the secret word")
    usual = other.get(f"/api/chats/{c}")
    for reply in (other.patch(f"/api/chats/{c}/mark", json={"starred": True}), other.get(f"/api/chats/{c}/download")):
        assert (reply.status_code, reply.json()) == (404, usual.json())
    assert other.get("/api/chats/search", params={"q": "secret"}).json() == []
    assert friend.patch(f"/api/chats/{c}/mark", json={"starred": True}, headers={"x-swarm": "0"}).status_code == 403
    friend.cookies.clear()
    assert friend.get("/api/chats/search", params={"q": "secret"}).status_code == 401


def test_search_looks_inside_messages(world):
    friend, other = world.person("Friend"), world.person("Other")
    find = lambda q, who=friend: who.get("/api/chats/search", params={"q": q}).json()
    a = chat(world, "Friend", "Threads", "x" * 300 + " It costs 50% of\nthe time " + "y" * 300)
    b = chat(world, "Friend", "snake_case", "costs 50 rupees, path C:\\temp")
    [hit] = find("50%")
    assert hit["id"] == a and hit["title"] == "Threads" and "costs 50% of the time" in hit["snippet"] and len(hit["snippet"]) < 200
    assert [c["id"] for c in find("e_c")] == [b] and find("e_s") == [] and find("%") == [hit | {"snippet": find("%")[0]["snippet"]}]
    assert [c["id"] for c in find("C:\\t")] == [b]
    assert find("SNAKE")[0]["snippet"] == "" and find("") == find("   ") == []
    assert find("50", other) == []
    friend.post(f"/api/chats/{a}/share", json={"name": "Other"})
    assert [c["id"] for c in find("50", other)] == [a]
    for _ in range(35):
        chat(world, "Friend", text="many")
    assert len(find("many")) == 30


def test_download_a_whole_chat(world):
    friend = world.person("Friend")
    c = chat(world, "Friend", 'Plan "../a"\r\nx: y', "What now?")
    world.db.add_message(c, "assistant", "Swarmer", "Do **this**. \u0c95")
    world.db.run("UPDATE chats SET private=1 WHERE id=?", c)
    reply = friend.get(f"/api/chats/{c}/download")
    assert reply.headers["content-disposition"] == 'attachment; filename="Plan ax y.md"'
    assert reply.headers["content-type"].startswith("text/markdown")
    assert "## Friend\n\nWhat now?\n\n## Swarmer\n\nDo **this**. \u0c95\n" in reply.content.decode()
    for title in ("\u0c95\u0ca8\u0ccd\u0ca8\u0ca1", "con"):
        assert 'filename="Chat.md"' in friend.get(f"/api/chats/{chat(world, 'Friend', title)}/download").headers["content-disposition"]


def test_deleting_a_chat_or_person_removes_the_marks(world):
    friend = world.person("Friend")
    a, b = chat(world, "Friend"), chat(world, "Friend")
    for c in (a, b):
        friend.patch(f"/api/chats/{c}/mark", json={"starred": True})
    friend.delete(f"/api/chats/{a}")
    assert [m["chat_id"] for m in world.db.all("SELECT chat_id FROM marks")] == [b]
    world.db.run("DELETE FROM users WHERE name='Friend'")
    assert world.db.all("SELECT * FROM marks") == []


def test_an_older_database_gets_the_table(tmp_path):
    db = DB(tmp_path)
    user = db.add_user("A", "longpassword")
    c = db.new_chat(user, "Old chat")
    db.con.close()
    con = sqlite3.connect(tmp_path / "swarm.db")
    con.executescript("DROP TABLE marks; PRAGMA user_version=3;")
    con.close()
    db = DB(tmp_path)
    assert db.chats(user)[0]["folder"] == "" and db.mark(c, user, True) == {"starred": True, "folder": ""}
