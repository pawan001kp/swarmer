import asyncio
import json
from types import SimpleNamespace

import fake
import pytest
from swarm.orchestrator import PlaceFilter, clean_plan, find_json, guess_role, looks_simple
from swarm.providers import ThinkFilter


def plan(*tasks):
    return json.dumps({"tasks": [dict(zip(("id", "title", "role", "instructions", "needs"), t)) for t in tasks]})


def planner(text, then=None):
    """Behaviour: this plan for the planner, `then` for everything else."""
    def f(body):
        return text if body["messages"][0]["content"].startswith("You plan work") else then(body) if then else None
    return f


TWO = plan(("t1", "Backend", "coder", "write backend", []), ("t2", "Explain", "writer", "explain it", []))


def end(events):
    assert events[-1]["type"] == "end"
    return events[-1]


# --- the main flow ---------------------------------------------------------
def test_simple_question_uses_one_call(world):
    chat, ev = world.ask(world.person("Owner"), "What is a pointer?")
    assert end(ev)["text"] == "answer from m-a" and len(fake.log) == 1
    assert "".join(e["text"] for e in ev if e["type"] == "text") == "answer from m-a"


def test_big_question_is_split_checked_and_combined(world):
    fake.behaviour["m-a"] = planner(TWO)
    _, ev = world.ask(world.person("Owner"), "Build a full login system and explain how each piece works")
    e = end(ev)
    assert e["text"] == "Here it is.\n\nanswer from m-a\n\nAnd the rest:\n\nanswer from m-a"
    assert [t["status"] for t in e["detail"]["tasks"]] == ["done", "done"]
    assert "found no problems" in e["detail"]["tasks"][0]["note"]
    assert e["detail"]["calls"] == 5  # plan, two parts, check, combine


def test_parts_really_run_at_the_same_time(world):
    fake.behaviour["m-a"] = planner(TWO)
    fake.delay["s"] = 0.3
    world.ask(world.person("Owner"), "go", "swarm")
    a, b = [x for x in fake.log if x["body"]["messages"][-1]["content"] in ("write backend", "explain it")]
    assert max(a["start"], b["start"]) < min(a["end"], b["end"])


def test_a_part_waits_for_what_it_needs(world):
    fake.behaviour["m-a"] = planner(plan(("x", "Plan", "writer", "first job", []), ("y", "Use", "writer", "second job", ["x"])))
    world.ask(world.person("Owner"), "go", "swarm")
    second = next(x for x in fake.log if x["body"]["messages"][-1]["content"].startswith("second job"))
    assert "answer from m-a" in second["body"]["messages"][-1]["content"]


def test_bad_code_is_fixed_by_a_stronger_model(world):
    fake.behaviour["m-a"] = planner(TWO)
    fake.behaviour["m-review"] = lambda b: 'Sure! {"ok": false, "problems": ["divides by zero"]}'
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    t = end(ev)["detail"]["tasks"][0]
    assert t["output"] == "answer from m-strong" and "fixed" in t["note"]
    asked = next(x for x in fake.log if x["model"] == "m-strong")
    assert "divides by zero" in asked["body"]["messages"][-1]["content"]


def test_the_checker_is_never_the_author(world):
    world.edit(lambda c: c["roles"].update(checker=["a", "review"]))
    fake.behaviour["m-a"] = planner(TWO)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    assert "REVIEW read it" in end(ev)["detail"]["tasks"][0]["note"]


def test_forgotten_code_is_still_included(world):
    fake.behaviour["m-a"] = planner(TWO, lambda b: "All done!" if b["messages"][-1]["content"].startswith("The person") else None)
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    assert "## Backend\n\nanswer from m-a" in end(ev)["text"]


def test_nonsense_plan_falls_back_to_one_answer(world):
    fake.behaviour["m-a"] = planner("I would love to help!")
    _, ev = world.ask(world.person("Owner"), "go", "swarm")
    assert end(ev)["text"] == "answer from m-a" and not end(ev)["detail"]["failed"]


# --- when things go wrong -----------------------------------------------------
@pytest.mark.parametrize("trouble", [(500, "oops", {}), (404, "no such model", {}), (429, "slow down", {"retry-after": "20"}),
                                     (400, "bad", {})])
def test_failing_model_is_replaced(world, trouble):
    fake.behaviour["m-a"] = lambda b: trouble
    _, ev = world.ask(world.person("Owner"), "hello")
    assert end(ev)["text"] == "answer from m-b"


def test_limited_model_is_left_alone_next_time(world):
    fake.behaviour["m-a"] = lambda b: (429, "quota per day", {})
    me = world.person("Owner")
    world.ask(me, "hello")
    world.ask(me, "hello again")
    assert [x["model"] for x in fake.log] == ["m-a", "m-b", "m-b"]


def test_half_an_answer_is_cleared_when_a_model_dies(world):
    from fastapi.responses import StreamingResponse

    async def cut():
        yield 'data: {"choices":[{"delta":{"content":"half an ans"}}]}\n\n'
    fake.behaviour["m-a"] = lambda b: StreamingResponse(cut(), media_type="text/event-stream")
    _, ev = world.ask(world.person("Owner"), "hello")
    kinds = [e["type"] for e in ev]
    assert "reset" in kinds and end(ev)["text"] == "answer from m-b"


def test_all_down_says_why_and_can_be_retried(world):
    fake.behaviour["m-a"] = fake.behaviour["m-b"] = lambda b: (404, "gone", {})
    me = world.person("Owner")
    chat, ev = world.ask(me, "hello")
    assert end(ev)["detail"]["failed"] and "A: this model no longer exists" in end(ev)["text"]
    fake.behaviour.clear()
    world.boss.pool.resting.clear()
    assert me.post(f"/api/chats/{chat}/retry", json={}).status_code == 200
    assert end(world.events(me, chat))["text"] == "answer from m-a"
    assert len(me.get(f"/api/chats/{chat}").json()["messages"]) == 2


def test_daily_limit_moves_to_the_next_model(world):
    world.edit(lambda c: c["models"]["a"].update(rpd=1))
    me = world.person("Owner")
    world.ask(me, "one"), world.ask(me, "two")
    assert [x["model"] for x in fake.log] == ["m-a", "m-b"]


def test_call_budget_stops_runaway_questions(world):
    world.edit(lambda c: c["settings"].update(max_calls_per_question=3))
    fake.behaviour["m-a"] = planner(plan(*[(f"t{i}", f"P{i}", "writer", "job", []) for i in range(1, 6)]))
    world.ask(world.person("Owner"), "go", "swarm")
    assert len(fake.log) <= 3


def test_broken_settings_edit_keeps_working(world):
    world.config_path.write_text("{ oops")
    me = world.person("Owner")
    assert end(world.ask(me, "hello")[1])["text"] == "answer from m-a"
    assert "not valid JSON" in me.get("/api/status").json()["config_error"]


def test_new_model_works_without_restart(world):
    world.edit(lambda c: (c["models"].update(new={"provider": "one", "id": "m-new"}), c["roles"].update(easy=["new"])))
    assert end(world.ask(world.person("Owner"), "hello")[1])["text"] == "answer from m-new"


# --- people and keys -------------------------------------------------------------
def test_friend_is_limited_on_shared_keys_then_uses_own(world):
    friend = world.person("Friend")
    for _ in range(5):
        world.ask(friend, "hello")
    chat, ev = world.ask(friend, "hello")
    assert "Add your own free key" in end(ev)["text"] and len(fake.log) == 5
    assert friend.put("/api/keys/one", json={"key": "friend-key-0002"}).status_code == 200
    world.ask(friend, "hello")
    assert fake.log[-1]["key"] == "friend-key-0002"
    world.ask(world.person("Owner"), "hello")
    assert fake.log[-1]["key"] == "good-key-00001"


def test_own_key_never_falls_back_to_the_shared_one_for_that_service(world):
    friend = world.person("Friend")
    friend.put("/api/keys/one", json={"key": "wrong-key-99999"})
    world.ask(friend, "hello")
    assert [(x["model"], x["key"]) for x in fake.log] == [("m-a", "wrong-key-99999"), ("m-b", "good-key-00001")]


def test_keys_are_stored_encrypted_and_never_sent_back(world, tmp_path):
    friend = world.person("Friend")
    friend.put("/api/keys/one", json={"key": "friend-key-0002"})
    assert "friend-key-0002" not in friend.get("/api/status").text
    world.db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"friend-key-0002" not in (tmp_path / "data" / "swarm.db").read_bytes()


def test_chats_are_private_until_shared(world):
    owner, friend, other = map(world.person, ("Owner", "Friend", "Other"))
    chat, _ = world.ask(friend, "hello")
    for snoop in (owner, other):
        assert snoop.get("/api/chats").json() == []
        for call in (snoop.get(f"/api/chats/{chat}"), snoop.get(f"/api/chats/{chat}/live"), snoop.delete(f"/api/chats/{chat}"),
                     snoop.post(f"/api/chats/{chat}/retry", json={}), snoop.post(f"/api/chats/{chat}/share", json={"name": "Other"}),
                     snoop.post("/api/ask", json={"text": "hi", "chat_id": chat})):
            assert call.status_code == 404
    assert friend.post(f"/api/chats/{chat}/share", json={"name": "other"}).json()["members"] == ["Other"]
    assert other.get(f"/api/chats/{chat}").status_code == 200
    assert other.delete(f"/api/chats/{chat}").status_code == 404
    friend.post(f"/api/chats/{chat}/share", json={"name": "Other", "on": False})
    assert other.get(f"/api/chats/{chat}").status_code == 404


def test_only_the_owner_manages_people(world):
    friend, owner = world.person("Friend"), world.person("Owner")
    assert friend.get("/api/people").status_code == friend.post("/api/people", json={"name": "x1", "password": "longpassword"}).status_code == 403
    assert owner.post("/api/people", json={"name": "New One", "password": "longpassword"}).status_code == 200
    assert owner.post("/api/people", json={"name": "new one", "password": "longpassword"}).status_code == 400
    ident = next(p["id"] for p in owner.get("/api/people").json() if p["name"] == "Friend")
    assert owner.delete(f"/api/people/{ident}").status_code == 200
    assert friend.get("/api/me").status_code == 401


def test_signing_in_is_protected(world):
    from fastapi.testclient import TestClient
    c = TestClient(world.app, headers={"x-swarm": "1"})
    assert c.get("/api/chats").status_code == 401
    codes = [c.post("/api/login", json={"name": "Owner", "password": "wrong"}).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]
    assert TestClient(world.app).post("/api/logout").status_code == 403  # another site can't act for you


def test_password_change_signs_out_other_devices(world):
    here, there = world.person("Friend"), world.person("Friend")
    assert here.post("/api/password", json={"old": "nope", "new": "brandnewpass"}).status_code == 400
    assert here.post("/api/password", json={"old": "longpassword", "new": "brandnewpass"}).status_code == 200
    assert here.get("/api/me").status_code == 200 and there.get("/api/me").status_code == 401


# --- memory ---------------------------------------------------------------------
def test_earlier_messages_are_sent_and_old_ones_summarised(world):
    world.edit(lambda c: c["settings"].update(history_messages=2, summarise_after=4))
    fake.behaviour["m-a"] = lambda b: "THE SUMMARY" if b["messages"][-1]["content"].startswith("Update the summary") else None
    me = world.person("Owner")
    chat, _ = world.ask(me, "my dog is Bruno")
    world.ask(me, "second", chat=chat)
    assert any("Bruno" in m["content"] for m in fake.log[-1]["body"]["messages"])
    world.ask(me, "third", chat=chat)
    for _ in range(100):
        if world.db.one("SELECT summary FROM chats WHERE id=?", chat)["summary"]:
            break
        __import__("time").sleep(0.02)
    world.ask(me, "fourth", chat=chat)
    sent = json.dumps(fake.log[-1]["body"]["messages"])
    assert "THE SUMMARY" in sent and "Bruno" not in sent and "third" in sent


def test_finished_answer_can_be_caught_up_after_a_disconnect(world):
    me = world.person("Owner")
    fake.delay["s"] = 0.3
    r = me.post("/api/ask", json={"text": "hello"})
    chat = r.json()["chat_id"]
    assert me.get(f"/api/chats/{chat}").json()["running"] is True
    full = world.events(me, chat)
    assert full[0]["n"] == 1 and end(full)["text"] == "answer from m-a"
    assert me.get(f"/api/chats/{chat}").json()["messages"][-1]["content"] == "answer from m-a"


def test_stop(world):
    me = world.person("Owner")
    fake.delay["s"] = 2
    chat = me.post("/api/ask", json={"text": "hello"}).json()["chat_id"]
    me.post(f"/api/chats/{chat}/stop")
    assert end(world.events(me, chat))["text"].endswith("*Stopped.*")
    assert me.get(f"/api/chats/{chat}").json()["running"] is False


# --- private and question me -------------------------------------------------------
def test_private_chat_only_uses_private_services_forever(world):
    world.edit(lambda c: c["providers"]["two"].update(private=True))
    fake.behaviour["m-b"] = lambda b: planner(TWO)(b)
    me = world.person("Owner")
    chat, ev = world.ask(me, "build a full site and explain my secret", "swarm", private=True)
    assert not end(ev)["detail"]["failed"] and end(ev)["detail"]["private"]
    world.ask(me, "and now?", chat=chat, private=False)
    assert {x["model"] for x in fake.log} <= {"m-b", "m-review"}
    offered = {t["function"]["name"] for x in fake.log for t in x["body"].get("tools", [])}
    online = {n for n, p in world.boss.tools.plugins.items() if getattr(p, "GOES_ONLINE", True)}
    assert "calculator" in offered and "web_search" in online and not offered & online


def test_private_never_leaks_when_private_models_are_down(world):
    world.edit(lambda c: c["providers"]["two"].update(private=True))
    fake.behaviour["m-b"] = fake.behaviour["m-review"] = lambda b: (500, "down", {})
    _, ev = world.ask(world.person("Owner"), "secret", private=True)
    assert "nothing was sent anywhere else" in end(ev)["text"] and "m-a" not in [x["model"] for x in fake.log]


def test_question_me_asks_first_then_judges(world):
    me = world.person("Owner")
    chat, ev = world.ask(me, "I will build three apps tonight", challenge=True)
    assert "Do not answer or make a plan yet" in fake.log[-1]["body"]["messages"][0]["content"] and end(ev)["detail"]["asked"]
    _, ev = world.ask(me, "because I want to", chat=chat, challenge=True)
    assert "honest verdict" in fake.log[-1]["body"]["messages"][0]["content"] and not end(ev)["detail"]["asked"]


# --- Word and PDF -------------------------------------------------------------------
SAMPLE = """# Sales report
Total is **₹1,416** for *June*, see `total()`.

1. First
2. Second
   - inner point

| Item | Price |
|---|---|
| Pen | ₹10 |

> A quote

```python
def total():
    return 1416
```
---
[Link](https://example.com)"""


def test_downloads(world):
    import io
    from docx import Document
    from pypdf import PdfReader
    fake.behaviour["m-a"] = lambda b: SAMPLE
    me, friend = world.person("Owner"), world.person("Friend")
    _, ev = world.ask(me, "hello")
    url = f"/api/messages/{end(ev)['id']}/download?kind="
    word, pdf = me.get(url + "docx"), me.get(url + "pdf")
    assert 'filename="Sales report.docx"' in word.headers["content-disposition"]
    doc = Document(io.BytesIO(word.content))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Total is ₹1,416 for June, see total()." in text and "    return 1416" in text and "2.\tSecond" in text
    assert doc.tables[0].cell(1, 1).text == "₹10"
    page = PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text()
    assert "₹1,416" in page and "return 1416" in page and "Pen" in page
    assert friend.get(url + "docx").status_code == 404


def test_pdf_says_so_when_it_cannot_show_a_language():
    from swarm.export import CantShow, to_docx, to_pdf
    with pytest.raises(CantShow):
        to_pdf("ನಮಸ್ಕಾರ ಬೆಂಗಳೂರು")
    assert to_docx("ನಮಸ್ಕಾರ")


# --- plugins ----------------------------------------------------------------------
def test_tool_is_run_and_its_extra_fields_are_sent_back(world):
    fake.behaviour["m-a"] = lambda b: None if b["messages"][-1]["role"] == "tool" else fake.call_tool(
        "calculator", {"expression": "1200*1.18"}, {"extra_content": {"google": {"thought_signature": "abc"}}})
    _, ev = world.ask(world.person("Owner"), "hello")
    sent = fake.log[-1]["body"]["messages"]
    assert sent[-1]["content"] == "1416.0"
    call = sent[-2]["tool_calls"][0]
    assert call["extra_content"]["google"]["thought_signature"] == "abc" and "index" not in call
    assert end(ev)["text"] == "answer from m-a"


def test_model_that_rejects_tools_is_asked_without_them(world):
    fake.behaviour["m-a"] = lambda b: (400, "tools not supported", {}) if b.get("tools") else None
    assert end(world.ask(world.person("Owner"), "hello")[1])["text"] == "answer from m-a"


def test_risky_plugin_asks_first(world):
    ran = []

    async def run(ctx, to):
        ran.append(to)
        return "sent"
    world.boss.tools.plugins["send"] = SimpleNamespace(NAME="send", DESCRIPTION="", PARAMETERS={"type": "object"}, ASK_FIRST=True, run=run)
    fake.behaviour["m-a"] = lambda b: None if b["messages"][-1]["role"] == "tool" else fake.call_tool("send", {"to": "mom"})
    me, other = world.person("Owner"), world.person("Friend")
    for yes in (False, True):
        chat = me.post("/api/ask", json={"text": "hello"}).json()["chat_id"]
        while not (job := world.boss.jobs.get(chat)) or not job.approvals:
            __import__("time").sleep(0.01)
        assert ran == [] and other.post(f"/api/chats/{chat}/approve", json={"id": "a1", "yes": True}).status_code == 404
        me.post(f"/api/chats/{chat}/approve", json={"id": "a1", "yes": yes})
        world.events(me, chat)
    assert ran == ["mom"]


def run_plugin(world, plugin, tmp_path, links=(), **args):
    ctx = SimpleNamespace(private=False, files=tmp_path, links=set(links), http=world.boss.pool.http, user={"id": 1, "admin": 1})

    async def approve(*_):
        return True
    return asyncio.run(world.boss.tools.run(plugin, json.dumps(args), ctx, approve))


@pytest.mark.parametrize("sum_,result", [("2+3*4", "14"), ("sqrt(16)", "4.0"), ("9**9**9", "Could not"), ("__import__('os')", "Could not"),
                                         ("1/0", "Could not")])
def test_calculator(world, tmp_path, sum_, result):
    assert run_plugin(world, "calculator", tmp_path, expression=sum_).startswith(result)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/", "http://192.168.1.1/", "http://localhost/", "http://[::1]/",
                                 "http://169.254.169.254/latest", "file:///etc/passwd"])
def test_pages_inside_the_home_network_are_refused(world, tmp_path, url):
    out = run_plugin(world, "read_page", tmp_path, links=[url], url=url)
    assert "not on the public internet" in out or "Only http" in out


def test_links_the_model_made_up_are_refused(world, tmp_path):
    assert "was not opened" in run_plugin(world, "read_page", tmp_path, url="https://evil.example/?secret=1")


def test_files(world, tmp_path):
    me, friend = world.person("Owner"), world.person("Friend")
    assert me.post("/api/files", files={"file": ("../../notes.txt", b"hello")}).json() == {"name": "notes.txt"}
    assert me.post("/api/files", files={"file": ("a.exe", b"x")}).status_code == 400
    assert friend.get("/api/files").json() == []
    mine = world.db.folder / "files" / "1"
    assert "part 1 of 1]\nhello" in run_plugin(world, "read_file", mine, name="notes.txt")
    assert "No file has that name" in run_plugin(world, "read_file", mine, name="../../swarm.db")


# --- small parts --------------------------------------------------------------------
def test_filters_survive_any_split():
    for size in range(1, 12):
        f, p, text = ThinkFilter(), PlaceFilter({"t1": "CODE"}), "<think>secret [[t1]]</think>Hi [[t1]] a[0] [[x]] [[t1]] [[t9]] end["
        out = "".join(p.feed(f.feed(text[i:i + size])) for i in range(0, len(text), size)) + p.feed(f.feed("", end=True), end=True)
        assert out == "Hi CODE a[0] [[x]]  [[t9]] end[", size


def test_plans_cannot_wait_in_a_circle():
    got = clean_plan({"tasks": [{"id": "a", "instructions": "x", "needs": ["b", "a"]}, {"id": "b", "instructions": "y", "needs": "a", "role": "hacker"},
                                "junk", {"id": "c"}]}, 5)
    assert [(t["id"], t["needs"], t["role"]) for t in got] == [("t1", [], "easy"), ("t2", ["t1"], "easy")]


def test_sorting():
    assert guess_role("fix this python bug") == "coder" and guess_role("latest cricket news") == "research"
    assert guess_role("design the architecture") == "thinker" and guess_role("hi there") == "easy"
    assert looks_simple("What is RAM?") and not looks_simple("Build me a full shop website and explain it")
    assert find_json('ok: {"a": {"b": 1}} bye') == {"a": {"b": 1}}


def test_the_real_settings_file_is_valid(monkeypatch):
    monkeypatch.delenv("SWARM_CONFIG", raising=False)
    from swarm.config import Config
    Config()
