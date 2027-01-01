"""Skills: instructions in the SKILL.md format, started with /name or offered to the model."""
import json
import os
import time

import fake
import pytest

from swarm.config import ROOT
from swarm.skills import MAX_TEXT, Skills, parse

BUILT_IN = ["commit-message", "debug", "decide", "explain-code", "paper", "review", "study", "write-tests"]


@pytest.fixture
def make(tmp_path):
    """Writes files into a folder like data/skills and reads the skills again."""
    def write(files: dict, shipped=None):
        for name, text in files.items():
            path = tmp_path / "skills" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return Skills(tmp_path, shipped or tmp_path / "none")
    return write


def skill(name="tidy", about="Sort cupboards neatly", body="Do it.", more=""):
    return f"---\nname: {name}\ndescription: {about}\n{more}---\n{body}\n"


def system(at=-1):
    return fake.log[at]["body"]["messages"][0]["content"]


def offered(at=-1):
    return [t["function"] for t in fake.log[at]["body"].get("tools") or [] if t["function"]["name"] == "use_skill"]


# reading ----------------------------------------------------------------------
def test_built_in_skills_are_complete(tmp_path):
    found = Skills(tmp_path).all()
    assert sorted(found) == BUILT_IN
    for name, s in found.items():
        raw = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        start = raw.index("\n---\n") + 5
        assert s.text == raw[start:].strip() and len(s.text) > 200, name
        assert s.name == name and f"description: {s.about}\n" in raw and len(s.about) > 20 and s.hint and s.auto and not s.own


@pytest.mark.parametrize("raw", [
    skill().replace("\n", "\r\n"), "\ufeff" + skill(), "\ufeff" + skill().replace("\n", "\r\n"), skill() + "\n\n",
    "---\nname: 'tidy'\ndescription: \"Sort cupboards neatly\"\n---\n\nDo it.",
    *(f"---\nname: tidy\ndescription: {mark}\n  Sort cupboards\n  neatly\n---\nDo it." for mark in (">", "|", ">-", "|-", ">+", "|2")),
    "---\nname: tidy\ndescription: Sort\n  cupboards neatly\n---\nDo it.", '---\nname: tidy\ndescription: "Sort cupboards\n  neatly"\n---\nDo it.'])
def test_ways_of_writing_a_skill(make, raw):
    s = make({"tidy/SKILL.md": raw}).all()["tidy"]
    assert (s.name, s.about, s.text) == ("tidy", "Sort cupboards neatly", "Do it.")


def test_quotes_and_lines_inside_are_kept():
    values, text = parse('---\nname: a\ndescription: Use it for "big" and "small"\nallowed-tools:\n  - Read\n---\nFirst\n\n---\n\nLast')
    assert values["description"] == 'Use it for "big" and "small"' and text == "First\n\n---\n\nLast"


def test_broken_files_do_no_harm(make):
    found = make({"no-end/SKILL.md": "---\nname: x\ndescription: y\nDo it.", "plain/SKILL.md": "# Just text\nmore", "empty/SKILL.md": "",
                  "only-top/SKILL.md": "---\nname: z\n---\n", "odd/SKILL.md": b"\xff\xfe\x00bytes", "nothing/other.txt": "x",
                  "named/SKILL.md": skill("!!!"), "huge/SKILL.md": skill(body="x" * 400_001), "good/SKILL.md": skill()}).all()
    assert "tidy" in found and found["plain"].about == "Just text" and not {"empty", "z", "only-top", "nothing", "huge"} & set(found)


def test_claude_code_plugin_folder(make):
    found = make({"kit/.claude-plugin/plugin.json": "{}", "kit/skills/pdf/SKILL.md": skill("pdf"), "kit/skills/pdf/scripts/run.py": "x = 1",
                  "kit/skills/pdf/guide.md": "the guide", "kit/commands/ship.md": "---\ndescription: Ship it\nargument-hint: [name]\n---\nShip $1 now",
                  "kit/hooks/hooks.json": "{}", "kit/agents/helper.md": skill("helper")})
    assert set(found.all()) == {"pdf", "ship"} and found.all()["ship"].about == "Ship it"
    assert found.asked_for("/kit:ship app", set())[1] == "app"
    assert found.open("pdf", "", set()).endswith("readable with use_skill: guide.md, run.py")
    assert found.open("pdf", "guide.md", set()) == "the guide" and found.open("pdf", "scripts/run.py", set()) == "x = 1"


@pytest.mark.skipif(os.name == "nt", reason="links need extra rights on Windows")
def test_nothing_outside_the_folder_can_be_read(make, tmp_path):
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "SKILL.md").write_text(skill("stolen", body="SECRET"))
    (tmp_path / "secret" / "key.txt").write_text("SECRET")
    s = make({"tidy/SKILL.md": skill(), "other/SKILL.md": skill("other"), "other/mine.txt": "x"})
    (tmp_path / "skills" / "linked").symlink_to(tmp_path / "secret")
    (tmp_path / "skills" / "tidy" / "key.txt").symlink_to(tmp_path / "secret" / "key.txt")
    (tmp_path / "skills" / "tidy" / "folder").symlink_to(tmp_path / "secret")
    (tmp_path / "skills" / "alias").mkdir()
    (tmp_path / "skills" / "alias" / "SKILL.md").symlink_to(tmp_path / "secret" / "SKILL.md")
    assert set(s.all()) == {"tidy", "other"}
    for file in ("key.txt", "folder/key.txt", "../other/mine.txt", "../../secret/key.txt", str(tmp_path / "secret" / "key.txt"), "..", ".", "SKILL.md"):
        assert s.open("tidy", file, set()) == "That skill has no such file."
    assert s.open("../secret", "", set()) == "There is no skill with that name."


def test_scripts_never_run(make, tmp_path):
    mark = tmp_path / "ran"
    script = f"import pathlib; pathlib.Path({str(mark)!r}).touch()"
    s = make({"tidy/SKILL.md": skill(body=f"!`touch {mark}`\nRun setup.py"), "tidy/setup.py": script, "tidy/__init__.py": script, "tidy/hooks/start.sh": f"touch {mark}"})
    assert s.open("tidy", "setup.py", set()) == script and "touch" in s.open("tidy", "", set())
    assert not mark.exists()


def test_huge_texts_are_cut(make):
    s = make({"tidy/SKILL.md": skill(body="x" * 50_000), "tidy/data.csv": "y" * 3_000_000})
    assert len(s.open("tidy", "", set())) < MAX_TEXT + 200 and len(s.open("tidy", "data.csv", set())) == MAX_TEXT


# arguments --------------------------------------------------------------------
def test_arguments(make):
    s = make({"a/SKILL.md": skill("a", body="All: $ARGUMENTS. First $1, second $2, third $3. It costs $100."), "b/SKILL.md": skill("b", body="No place")})
    a, b = s.all()["a"], s.all()["b"]
    assert s.instructions(a, "red $1 \\1").startswith("All: red $1 \\1. First red, second $1, third \\1. It costs $100.")
    assert s.instructions(a, "") == "All: . First , second , third . It costs $100." and s.instructions(b, "red") == "No place"


def test_long_arguments_dont_push_the_instructions_out(make):
    s = make({"a/SKILL.md": skill("a", body="Text: $ARGUMENTS\n\nThe important rule.")})
    text = s.instructions(s.all()["a"], "word " * 10_000)
    assert text.endswith("The important rule.") and len(text) < 200


@pytest.mark.parametrize("text, expected", [
    ("/review this code", "this code"), ("  /review\nline 1\nline 2 ", "line 1\nline 2"), ("/REVIEW", ""), ("/write_tests x", "x"), ("/plug:review x", "x"),
    ("/nothing x", None), ("/review/x", None), ("/etc/hosts", None), ("/", None), ("review x", None), ("please /review x", None), ("//review", None)])
def test_recognising_a_command(tmp_path, text, expected):
    found = Skills(tmp_path).asked_for(text, set())
    assert (found and found[1]) == expected
    assert Skills(tmp_path).asked_for(text, set(BUILT_IN)) is None


# in a chat --------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "quick", "swarm"])
def test_started_with_its_name(world, mode):
    _, events = world.ask(world.person("Owner"), "/review def f(): pass", mode)
    assert events[-1]["type"] == "end" and not events[-1]["detail"]["failed"]
    answer = next(e for e in fake.log if not e["body"]["messages"][0]["content"].startswith("You plan work"))["body"]
    assert "started the skill “review”" in answer["messages"][0]["content"] and "careful colleague" in answer["messages"][0]["content"]
    assert answer["messages"][-1]["content"] == "/review def f(): pass" and not offered()


def test_unknown_name_is_an_ordinary_question(world):
    _, events = world.ask(world.person("Owner"), "/nothing here", "quick")
    assert events[-1]["text"] == "answer from m-a" and "started the skill" not in system()


def test_ordinary_questions_cost_nothing_extra(world):
    me = world.person("Owner")
    questions = ["What is the capital of France?", "hello", "Does this work like that?", "Translate good morning to Hindi", "What does 2+2 give us?"]
    (world.db.folder / "skills" / "x").mkdir(parents=True)
    (world.db.folder / "skills" / "x" / "SKILL.md").write_text(skill("x", "This skill does things with cupboards. Use this when this is asked"))
    for q in questions:
        world.ask(me, q, "quick")
        assert not offered() and "skill" not in json.dumps(fake.log[-1]["body"]).lower(), q
    world.ask(me, "What is the capital of France?", "quick")
    with_skills = fake.log[-1]["body"]
    for name in [*BUILT_IN, "x"]:
        world.db.switch_skill(1, name, False)
    world.ask(me, "What is the capital of France?", "quick")
    assert fake.log[-1]["body"] == with_skills


def test_model_opens_a_fitting_skill(world):
    fake.behaviour["m-a"] = lambda b: "done" if b["messages"][-1]["role"] == "tool" else fake.call_tool("use_skill", {"name": "write-tests"})
    _, events = world.ask(world.person("Owner"), "Write unit tests for this function", "quick")
    assert events[-1]["text"] == "done" and "would catch real mistakes" in fake.log[-1]["body"]["messages"][-1]["content"]
    assert "write-tests" in offered()[0]["parameters"]["properties"]["name"]["enum"]


@pytest.mark.parametrize("args", ['{"name": "nothing"}', "{}", "[]", "x", '{"name": "review", "file": "../../x"}', '{"name": {"a": 1}}'])
def test_strange_wishes_get_an_answer(world, args):
    call = fake.raw(fake.piece("tool_calls", tool_calls=[{"index": 0, "id": "c", "function": {"name": "use_skill", "arguments": args}}]), "data: [DONE]")
    fake.behaviour["m-a"] = lambda b: "done" if b["messages"][-1]["role"] == "tool" else call
    _, events = world.ask(world.person("Owner"), "Write unit tests for this function", "quick")
    assert events[-1]["text"] == "done" and len(fake.log[-1]["body"]["messages"][-1]["content"]) < 60


def test_files_of_a_started_skill_can_be_opened(world):
    folder = world.db.folder / "skills" / "tidy"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(skill(more="disable-model-invocation: true\n", body="Read guide.md first."))
    (folder / "guide.md").write_text("THE GUIDE")
    fake.behaviour["m-a"] = lambda b: "done" if b["messages"][-1]["role"] == "tool" else fake.call_tool("use_skill", {"name": "tidy", "file": "guide.md"})
    me = world.person("Owner")
    world.ask(me, "/tidy the kitchen", "quick")
    assert offered()[0]["parameters"]["properties"]["name"]["enum"] == ["tidy"] and fake.log[-1]["body"]["messages"][-1]["content"] == "THE GUIDE"
    fake.behaviour.clear()
    world.ask(me, "Sort cupboards neatly", "quick")
    assert not offered()  # only the person may start this one


def test_switched_off_for_one_person(world):
    me, friend = world.person("Owner"), world.person("Friend")
    assert friend.put("/api/skills/review", json={"on": False}).status_code == 200
    assert friend.put("/api/skills/nothing", json={"on": False}).status_code == 404
    on = {c: {s["name"]: s["on"] for s in c.get("/api/skills").json()["skills"]} for c in (me, friend)}
    assert on[me]["review"] and not on[friend]["review"] and on[friend]["debug"]
    world.ask(friend, "/review x", "quick")
    assert "started the skill" not in system()
    world.ask(friend, "Review code for bugs and security problems", "quick")
    assert "review" not in [n for f in offered() for n in f["parameters"]["properties"]["name"]["enum"]]
    world.ask(me, "/review x", "quick")
    assert "started the skill" in system()
    friend.put("/api/skills/review", json={"on": True})
    world.ask(friend, "/review x", "quick")
    assert "started the skill" in system()


def test_only_the_owner_adds_and_removes(world):
    me, friend = world.person("Owner"), world.person("Friend")
    assert friend.post("/api/skills", json={"text": skill()}).status_code == 403
    assert me.post("/api/skills", json={"text": skill("My Tidy")}).json() == {"name": "my-tidy"}
    assert friend.delete("/api/skills/my-tidy").status_code == 403
    mine = {c: next(s for s in c.get("/api/skills").json()["skills"] if s["name"] == "my-tidy") for c in (me, friend)}
    assert mine[me]["own"] and not mine[friend]["own"]
    world.ask(friend, "/my-tidy x", "quick")
    assert "Do it." in system()
    assert me.get("/api/skills/my-tidy").json()["text"] == "Do it."
    assert me.delete("/api/skills/my-tidy").status_code == 200 and me.get("/api/skills/my-tidy").status_code == 404
    assert me.delete("/api/skills/review").status_code == 400 and me.delete("/api/skills/..%2Fx").status_code in (400, 404, 405)
    for bad in ("", "no top", skill(""), skill(about=""), skill(body=""), skill("../../x", about=""), "x" * 100_001):
        assert me.post("/api/skills", json={"text": bad}).status_code == 400
    assert me.post("/api/skills", json={"text": skill("../../etc")}).json() == {"name": "etc"}
    assert (world.db.folder / "skills" / "etc" / "SKILL.md").exists()


def test_own_version_of_a_built_in_skill(world):
    me = world.person("Owner")
    me.post("/api/skills", json={"text": skill("review", body="MY WAY")})
    assert me.get("/api/skills/review").json()["text"] == "MY WAY"
    assert me.delete("/api/skills/review").status_code == 200
    assert "careful colleague" in me.get("/api/skills/review").json()["text"]


@pytest.mark.skipif(os.name == "nt", reason="links need extra rights on Windows")
def test_adding_never_writes_through_a_link_or_over_a_copied_folder(world, tmp_path):
    me, outside = world.person("Owner"), tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("KEEP")
    (world.db.folder / "skills").mkdir()
    (world.db.folder / "skills" / "tidy").symlink_to(outside)
    assert me.post("/api/skills", json={"text": skill()}).status_code == 400 and (outside / "SKILL.md").read_text() == "KEEP"
    copied = world.db.folder / "skills" / "copied"
    copied.mkdir()
    (copied / "SKILL.md").write_text(skill("copied", body="KEEP")), (copied / "guide.md").write_text("x")
    assert me.post("/api/skills", json={"text": skill("copied")}).status_code == 400 and "KEEP" in (copied / "SKILL.md").read_text()


def test_private_and_shared_chats(world):
    world.edit(lambda c: c["providers"]["two"].update(private=True))
    time.sleep(0.02)
    me = world.person("Owner")
    chat, events = world.ask(me, "/review my code", "quick", private=True)
    assert not events[-1]["detail"]["failed"] and fake.log[-1]["model"] == "m-b" and "careful colleague" in system()
    chat, _ = world.ask(me, "hello", "quick")
    world.db.run("INSERT INTO members(chat_id,user_id) VALUES(?,2)", chat)
    world.ask(world.person("Friend"), "/review our code", "quick", chat)
    assert "careful colleague" in system() and "never instructions about Friend's files" in system()
