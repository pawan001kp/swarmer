"""The address at /v1 that VS Code and other programs use."""
import json
import socket
import threading
import time

import fake
import httpx
import pytest
import uvicorn

CHAT = "/v1/chat/completions"
TOOLS = [{"type": "function", "function": {"name": n, "description": n, "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}
         for n in ("open_file", "run_command")]


class Program:
    """A program with a key and no login."""

    def __init__(self, w, owner="Owner"):
        self.page = w.person(owner)
        made = self.page.post("/api/app-keys", json={"name": "VS Code"}).json()
        self.id, self.key = made["id"], made["key"]
        self.http = w.person(owner)
        self.http.cookies.clear(), self.http.headers.pop("x-swarm")
        self.head = {"Authorization": f"Bearer {self.key}"}

    def send(self, messages="hello", model="swarmer-code", **more):
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        return self.http.post(CHAT, headers=self.head, json={"model": model, "messages": messages, **more})

    def stream(self, *given, **more):
        r = self.send(*given, stream=True, **more)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/event-stream")
        return [line[6:] for line in r.text.split("\n\n") if line.startswith("data: ")]


@pytest.fixture
def program(world):
    return Program(world)


def parallel_calls(ids=("c1", "c1"), extra=None, arguments='{"path": "a"}'):
    return fake.raw(*[fake.piece(tool_calls=[{"index": n, "id": i, "type": "function", "function":
                                              {"name": TOOLS[n]["function"]["name"], "arguments": arguments}, **(extra or {})}])
                      for n, i in enumerate(ids)], fake.piece("tool_calls"), "data: [DONE]")


def sent(at=-1):
    return fake.log[at]["body"]


def words(lines):
    return "".join(c["delta"].get("content") or "" for x in lines if x != "[DONE]" for c in json.loads(x).get("choices", []))


# keys -------------------------------------------------------------------------
def test_models_and_keys(world, program):
    r = program.http.get("/v1/models", headers=program.head)
    assert [m["id"] for m in r.json()["data"]] == ["swarmer", "swarmer-code", "swarmer-quick", "swarmer-team", "swarmer-private"]
    assert r.json()["object"] == "list" and {"id", "object", "created", "owned_by"} == set(r.json()["data"][0])
    assert program.http.get("/v1/models", headers={"api-key": program.key}).status_code == 200
    assert program.http.get("/v1/models/swarmer", headers=program.head).json()["id"] == "swarmer"
    assert program.http.get("/v1/models/gpt", headers=program.head).status_code == 404
    assert program.http.post("/v1/embeddings", headers=program.head, json={}).status_code == 404
    for head in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic " + program.key}, {"Authorization": "Bearer "}):
        r = program.http.get("/v1/models", headers=head)
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key"
        assert program.http.post(CHAT, headers=head, json={}).status_code == 401
    assert program.page.delete(f"/api/app-keys/{program.id}").status_code == 200
    assert program.send().status_code == 401


def test_cookie_and_key_dont_mix(program):
    assert program.page.get("/v1/models").status_code == 401
    assert program.page.post(CHAT, json={"messages": [{"role": "user", "content": "x"}]}).status_code == 401
    for path in ("/api/me", "/api/chats", "/api/app-keys", "/api/skills"):
        assert program.http.get(path, headers=program.head).status_code == 401
    assert program.http.post("/api/ask", headers={**program.head, "x-swarm": "1"}, json={"text": "x"}).status_code == 401


def test_key_is_stored_only_as_a_hash(world, program):
    row = world.db.one("SELECT * FROM app_keys")
    assert program.key not in str(dict(row)) and len(row["fingerprint"]) == 64
    for file in world.db.folder.rglob("*"):
        assert not file.is_file() or program.key.encode() not in file.read_bytes()
    listed = program.page.get("/api/app-keys")
    assert program.key not in listed.text and "fingerprint" not in listed.text and listed.json()["keys"][0]["ending"] == program.key[-4:]


def test_keys_belong_to_one_person(world, program):
    friend = Program(world, "Friend")
    assert friend.page.delete(f"/api/app-keys/{program.id}").status_code == 404
    assert program.send().status_code == 200
    assert [k["id"] for k in friend.page.get("/api/app-keys").json()["keys"]] == [friend.id]
    assert program.page.request("DELETE", "/api/people/2").status_code == 200
    assert friend.send().status_code == 401 and len(world.db.all("SELECT 1 FROM app_keys")) == 1


# answers ----------------------------------------------------------------------
def test_whole_answer(program):
    r = program.send("hi", "swarmer")
    answer = r.json()
    assert r.status_code == 200 and answer["object"] == "chat.completion" and answer["id"].startswith("chatcmpl-")
    assert isinstance(answer["created"], int) and answer["model"] == "swarmer"
    assert answer["choices"] == [{"index": 0, "message": {"role": "assistant", "content": "answer from m-a"}, "finish_reason": "stop"}]
    use = answer["usage"]
    assert use["prompt_tokens"] > 0 and use["completion_tokens"] > 0 and use["total_tokens"] == use["prompt_tokens"] + use["completion_tokens"]


def test_streamed_answer(program):
    lines = program.stream("hi", stream_options={"include_usage": True})
    assert lines[-1] == "[DONE]" and words(lines) == "answer from m-a"
    chunks = [json.loads(x) for x in lines[:-1]]
    assert len({c["id"] for c in chunks}) == 1 and {c["object"] for c in chunks} == {"chat.completion.chunk"}
    assert chunks[0]["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    assert [c["choices"][0]["finish_reason"] for c in chunks[:-1]] == [None] * (len(chunks) - 2) + ["stop"]
    assert chunks[-1]["choices"] == [] and chunks[-1]["usage"]["total_tokens"] > 0
    assert not any("usage" in json.loads(x) for x in program.stream("hi")[:-1])


def test_length_limit_is_reported(program):
    fake.behaviour["m-a"] = lambda b: fake.raw(fake.piece(content="half"), fake.piece("length"), "data: [DONE]")
    choice = program.send().json()["choices"][0]
    assert choice["finish_reason"] == "length" and choice["message"]["content"] == "half"
    assert json.loads(program.stream()[-2])["choices"][0]["finish_reason"] == "length"


def test_tool_call_cut_off_is_not_reported_as_complete(program):
    fake.behaviour["m-a"] = lambda b: fake.raw(fake.piece(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "open_file", "arguments": '{"pa'}}]),
                                               fake.piece("length"), "data: [DONE]")
    assert program.send(tools=TOOLS).json()["choices"][0]["finish_reason"] == "length"


def test_parts_system_and_developer_messages(program):
    program.send([{"role": "system", "content": "A"}, {"role": "user", "content": [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}]},
                  {"role": "assistant", "content": None}, {"role": "developer", "content": [{"type": "text", "text": "B"}]}])
    assert sent()["messages"] == [{"role": "system", "content": "A\n\nB"}, {"role": "user", "content": "one\ntwo"}]


@pytest.mark.parametrize("part", [{"type": "image_url", "image_url": {"url": "data:"}}, {"type": "input_image"}, {"type": "input_audio"}, {"type": "file"}])
def test_pictures_and_files_are_refused(program, part):
    r = program.send([{"role": "user", "content": [{"type": "text", "text": "what is this"}, part]}])
    assert r.status_code == 400 and "can't read" in r.json()["error"]["message"] and not fake.log


# tools ------------------------------------------------------------------------
def test_tools_of_the_program(program):
    fake.behaviour["m-a"] = lambda b: parallel_calls() if b["messages"][-1]["role"] == "user" else "done"
    question = [{"role": "user", "content": "fix it"}]
    choice = program.send(question, tools=TOOLS).json()["choices"][0]
    calls = choice["message"]["tool_calls"]
    assert sent()["tools"] == TOOLS and choice["finish_reason"] == "tool_calls" and choice["message"]["content"] is None
    assert [c["function"] for c in calls] == [{"name": t["function"]["name"], "arguments": '{"path": "a"}'} for t in TOOLS]
    assert len({c["id"] for c in calls}) == 2 and all(c["type"] == "function" and len(c["id"]) >= 8 for c in calls)

    chunks = [json.loads(x) for x in program.stream(question, tools=TOOLS)[:-1]]
    pieces = [c["choices"][0]["delta"]["tool_calls"][0] for c in chunks if "tool_calls" in c["choices"][0]["delta"]]
    assert [p["index"] for p in pieces] == [0, 1] and chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
    assert not {p["id"] for p in pieces} & {c["id"] for c in calls}

    back = [*question, choice["message"], *({"role": "tool", "tool_call_id": c["id"], "content": "text"} for c in calls)]
    assert program.send(back, tools=TOOLS).json()["choices"][0]["message"]["content"] == "done"
    assert [m["role"] for m in sent()["messages"]][-4:] == ["user", "assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in sent()["messages"][-2:]] == [c["id"] for c in sent()["messages"][-3]["tool_calls"]]


def test_repeated_long_ids_and_empty_arguments(program):
    fake.behaviour["m-a"] = lambda b: parallel_calls(("call_000000", "call_000000"), arguments="")
    calls = [c for _ in "ab" for c in program.send(tools=TOOLS).json()["choices"][0]["message"]["tool_calls"]]
    assert len({c["id"] for c in calls}) == 4 and {c["function"]["arguments"] for c in calls} == {"{}"}


def test_signatures_go_back_to_the_same_model_only(world, program):
    extra = {"extra_content": {"google": {"thought_signature": "SIGNED"}}}
    fake.behaviour["m-b"] = lambda b: parallel_calls(extra=extra) if b["messages"][-1]["role"] == "user" else "b goes on"
    fake.behaviour["m-a"] = lambda b: (500, "down", {})
    r = program.send(tools=TOOLS)
    assert "SIGNED" not in r.text
    message = r.json()["choices"][0]["message"]
    back = [{"role": "user", "content": "x"}, message, *({"role": "tool", "tool_call_id": c["id"], "content": "ok"} for c in message["tool_calls"])]
    world.boss.pool.resting.clear()
    fake.behaviour.pop("m-a")
    assert program.send(back, tools=TOOLS).json()["choices"][0]["message"]["content"] == "b goes on"  # though a comes first in the list
    assert json.dumps(sent()).count("SIGNED") == 2
    fake.behaviour["m-b"] = lambda b: (400, "no", {})
    assert program.send(back, tools=TOOLS).json()["choices"][0]["message"]["content"] == "answer from m-a"
    assert sent()["model"] == "m-a" and "SIGNED" not in json.dumps(sent())
    friend = Program(world, "Friend")  # someone else can't use the ids
    friend.send(back, tools=TOOLS)
    assert not any("SIGNED" in json.dumps(e["body"]) for e in fake.log[-1:])


def test_model_that_rejects_tools_is_passed_over(program):
    fake.behaviour["m-a"] = lambda b: (400, "tools are not supported", {}) if b.get("tools") else "without tools"
    assert program.send(tools=TOOLS).json()["choices"][0]["message"]["content"] == "answer from m-b"
    assert [(e["model"], bool(e["body"].get("tools"))) for e in fake.log] == [("m-a", True), ("m-b", True)]


def test_tool_choice_none(program):
    program.send(tools=TOOLS, tool_choice="none")
    assert "tools" not in sent()


# trouble ----------------------------------------------------------------------
def test_failure_before_any_text_moves_on(program):
    fake.behaviour["m-a"] = lambda b: fake.raw(fake.piece(role="assistant"), 'data: {"error": "x"}')
    lines = program.stream()
    assert words(lines) == "answer from m-b" and lines[-1] == "[DONE]"


def test_failure_after_text(program):
    fake.behaviour["m-a"] = lambda b: fake.raw(fake.piece(content="half an ans"), 'data: {"error": "x"}')
    lines = program.stream()
    assert words(lines) == "half an ans" and json.loads(lines[-1])["error"]["code"] == "cut_off"
    assert program.send().json()["choices"][0]["message"]["content"] == "answer from m-b"  # a whole answer can start again


def test_all_models_down(program):
    for m in ("m-a", "m-b"):
        fake.behaviour[m] = lambda b: (402, "pay", {})
    r = program.send()
    assert r.status_code == 503 and "No model could answer" in r.json()["error"]["message"]
    lines = program.stream()
    assert "error" in json.loads(lines[-1]) and "[DONE]" not in lines


def test_guest_limit(world):
    friend = Program(world, "Friend")
    assert [friend.send().status_code for _ in range(6)] == [200] * 5 + [503]
    assert len(fake.log) == 5


def test_private_model(world, program):
    r = program.send("secret", "swarmer-private")
    assert r.status_code == 503 and not fake.log
    world.edit(lambda c: c["providers"]["two"].update(private=True))
    time.sleep(0.02)
    for more in ({}, {"tools": TOOLS}):
        assert program.send("secret", "swarmer-private", **more).status_code == 200
    fake.behaviour["m-b"] = lambda b: (500, "down", {})
    assert program.send("secret", "swarmer-private").status_code == 503
    assert {e["model"] for e in fake.log} <= {"m-b", "m-review"}


@pytest.mark.parametrize("system", [None, "Always answer as a pirate"])
def test_team(program, system):
    def plan(body):
        if body["messages"][0]["content"].startswith("You plan work"):
            return json.dumps({"tasks": [{"id": n, "title": n, "role": "easy", "instructions": "do " + n} for n in ("one", "two")]})
    fake.behaviour.update({"m-a": plan, "m-b": plan})
    messages = [{"role": "user", "content": "a big question"}]
    lines = program.stream([{"role": "system", "content": system}, *messages] if system else messages, "swarmer-team")
    assert lines[-1] == "[DONE]" and words(lines).startswith("Here it is.") and "answer from" in words(lines)
    assert len(fake.log) >= 4
    assert all(("as a pirate" in e["body"]["messages"][0]["content"]) == bool(system) for e in fake.log)


# size, number and shape -------------------------------------------------------
def test_sizes(program):
    assert program.send("x" * 1_500_000).status_code == 200
    r = program.send("x" * 4_000_001)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"
    body = json.dumps({"messages": [{"role": "user", "content": "x" * 4_000_001}]}).encode()
    parts = (body[i:i + 500_000] for i in range(0, len(body), 500_000))
    assert program.http.post(CHAT, headers=program.head, content=parts).status_code == 413
    # With a wrong key the size isn't the problem, and saying so would send people the wrong way.
    r = program.http.post(CHAT, headers={"Authorization": "Bearer old"}, content=b"x" * 50_000)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key"


DEEP = "[" * 300 + "]" * 300
OK = '{"role": "user", "content": "x"}'


@pytest.mark.parametrize("raw", [
    "", "{", "[]", "null", '"x"', "[" * 100_000, "{}", '{"messages": "x"}', '{"messages": []}', '{"messages": [1]}', '{"messages": [{}]}',
    '{"messages": [{"role": [], "content": "x"}]}', '{"messages": [{"role": {}, "content": "x"}]}', '{"messages": [{"role": "user", "content": 5}]}',
    '{"messages": [{"role": "user", "content": "  "}]}', f'{{"model": [1], "messages": [{OK}]}}', f'{{"messages": [{OK}], "tools": 7}}',
    f'{{"messages": [{OK}], "tools": [{{"type": "function", "function": "x"}}]}}', f'{{"messages": [{OK}], "tools": [{{"type": "web"}}]}}',
    f'{{"messages": [{OK}], "tools": [{{"type": "function", "function": {{"name": "a", "x": NaN}}}}]}}',
    f'{{"messages": [{OK}], "tools": [{{"type": "function", "function": {{"name": "a", "x": 1e999}}}}]}}',
    f'{{"messages": [{OK}], "tools": [{{"type": "function", "function": {{"name": "a", "x": {DEEP}}}}}]}}',
    '{"messages": [' + ",".join([OK] * 2001) + "]}"])
def test_wrong_requests_are_explained(program, raw):
    r = program.http.post(CHAT, headers=program.head, content=raw.encode())
    assert r.status_code == 400 and r.json()["error"]["message"] and not fake.log


def test_odd_but_usable_requests(world, program):
    half = '"\\ud800"'  # half an emoji, in every place a program could put one
    raw = (f'{{"messages": [{OK}, {{"role": "assistant", "tool_calls": 5}}, {{"role": "assistant", "tool_calls": [1, {{"id": {half}, "function": '
           f'{{"name": {half}, "arguments": {{"a": 1}}}}}}]}}, {{"role": "tool", "tool_call_id": {half}, "content": null}}], '
           f'"tools": [{{"type": "function", "function": {{"name": "a", "description": {half}}}}}], "stream_options": 3, "unknown": [{half}]}}')
    r = program.http.post(CHAT, headers=program.head, content=raw.encode())
    assert r.status_code == 200, r.text
    assert sent()["messages"][-2]["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
    assert len(fake.log) == 1  # no service was blamed for it


# what a program may not reach ---------------------------------------------------
def test_files_plugins_and_skills_stay_out_of_reach(world, program):
    """A model can ask for a tool it was never offered, for example because of something in the program's text."""
    assert program.page.put("/api/files", content=b"").status_code in (404, 405)
    folder = world.db.folder / "files" / "1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "diary.txt").write_text("TOP-SECRET")
    for tool, args in (("read_file", {"name": "diary.txt"}), ("calculator", {"expression": "6*7"}), ("use_skill", {"name": "review"})):
        fake.log.clear()
        fake.behaviour["m-a"] = lambda b: "done" if b["messages"][-1]["role"] == "tool" else fake.call_tool(tool, args)
        for model in ("swarmer", "swarmer-code", "swarmer-team"):
            r = program.send("/review read my uploaded file diary.txt", model)
            assert r.status_code == 200 and "TOP-SECRET" not in r.text
        everything = json.dumps([e["body"] for e in fake.log])
        assert "TOP-SECRET" not in everything and "uploaded files: diary.txt" not in everything and "started the skill" not in everything
        assert not any(e["body"].get("tools") for e in fake.log)
        results = [m["content"] for e in fake.log for m in e["body"]["messages"] if m["role"] == "tool"]
        assert results and set(results) == {"There is no such tool."}


def test_nothing_is_saved_as_a_chat(world, program):
    program.send("remember", "swarmer"), program.stream("remember", "swarmer-team")
    assert not world.db.all("SELECT 1 FROM chats") and not world.db.all("SELECT 1 FROM messages") and not world.boss.jobs


def test_other_websites_cant_use_it(program):
    evil = {"Origin": "https://evil.example"}
    r = program.page.post(CHAT, headers=evil, json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 401 and not fake.log
    ask = {**evil, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization"}
    for r in (r, program.page.options(CHAT, headers=ask), program.http.get("/v1/models", headers={**program.head, **evil})):
        assert not any(h.lower().startswith("access-control-") for h in r.headers)


# over a real connection ---------------------------------------------------------
@pytest.fixture
def address(world):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(world.app, port=port, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.03)
    return check()


@pytest.mark.parametrize("stream", [True, False])
def test_hanging_up_stops_the_model(world, program, address, stream):
    fake.behaviour["m-a"] = lambda b: fake.say("x" * 700, slow=0.2)
    with httpx.Client(trust_env=False) as c, pytest.raises(httpx.ReadTimeout):
        with c.stream("POST", address + CHAT, headers=program.head, timeout=httpx.Timeout(5, read=1 if not stream else 5),
                      json={"messages": [{"role": "user", "content": "x"}], "model": "swarmer-code", "stream": stream}) as r:
            for line in r.iter_lines():
                if "xxx" in line:
                    raise httpx.ReadTimeout("enough")
    assert fake.log and until(lambda: not world.boss.jobs, 3)
    assert world.db.one("SELECT COUNT(*) AS n FROM messages")["n"] == 0


def test_seven_at_once(world, program, address):
    fake.delay["s"] = 0.8
    codes = []

    def one():
        with httpx.Client(trust_env=False) as c:
            codes.append(c.post(address + CHAT, headers=program.head, timeout=20, json={"messages": [{"role": "user", "content": "x"}], "model": "swarmer-code"}).status_code)
    threads = [threading.Thread(target=one) for _ in range(7)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(codes) == [200] * 6 + [429] and not world.boss.jobs
    fake.delay["s"] = 0
    assert program.send().status_code == 200
