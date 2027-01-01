"""Two devices of one person stay the same, and nobody learns anything about other people's chats."""


def test_sync_notices_every_change(world):
    laptop, friend = world.person("Owner"), world.person("Friend")
    empty = laptop.get("/api/sync").json()["list"]
    chat = world.db.new_chat(1, "First")
    first = laptop.get("/api/sync").json()
    assert first["list"] != empty and "last" not in first
    assert laptop.get("/api/sync").json() == first  # nothing changed, so the same answer
    number = world.db.add_message(chat, "user", "Owner", "Hello")
    assert laptop.get(f"/api/sync?chat={chat}").json()["last"] == number
    laptop.patch(f"/api/chats/{chat}/mark", json={"starred": True})
    assert laptop.get("/api/sync").json()["list"] != first["list"]
    theirs = friend.get(f"/api/sync?chat={chat}").json()
    assert set(theirs) == {"list"} and theirs["list"] == empty


def test_sync_needs_a_sign_in(world):
    world.person("Owner")
    from fastapi.testclient import TestClient
    assert TestClient(world.app).get("/api/sync").status_code == 401


def test_uploaded_names_keep_every_language(world):
    me = world.person("Owner")
    for given, kept in (("ನೋಟ್ notes.txt", "ನೋಟ್ notes.txt"), ("हिन्दी.csv", "हिन्दी.csv"), ("a<b>:c?.txt", "a_b__c_.txt"),
                        ("..\\..\\x.txt", "x.txt"), ("../../etc/y.txt", "y.txt"), ("a\u202eb.txt", "a_b.txt")):
        r = me.post("/api/files", files={"file": (given, b"hello")})
        assert r.status_code == 200 and r.json()["name"] == kept, (given, r.text)
    long = me.post("/api/files", files={"file": ("ನ" * 300 + ".txt", b"x")}).json()["name"]
    assert len(long.encode()) <= 200 and long.endswith(".txt")
