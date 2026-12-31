"""A pretend AI service. What it does depends on the model name and the prompt."""
import asyncio
import json
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
log: list[dict] = []
behaviour: dict = {}   # model id -> function(body) -> str | dict | int | Exception-like tuple
delay = {"s": 0.0}
KEYS = {"good-key-00001", "friend-key-0002"}
listed = {"status": 200, "models": ["m-a", "m-b", "m-strong", "m-review"], "open": False}  # what GET /models answers
seen: list[str] = []  # keys that reached GET /models or GET /key


def raw(*lines, forever=None):
    """Exactly these lines, then the same line again and again, or the end."""
    async def gen():
        for line in lines:
            yield line + "\n\n"
        while forever:
            await asyncio.sleep(0.05)
            yield forever + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def piece(finish=None, **delta):
    return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})


def say(text, slow=0.0):
    async def gen():
        for i in range(0, len(text), 7):
            if slow:
                await asyncio.sleep(slow)
            yield "data: " + json.dumps({"choices": [{"delta": {"content": text[i:i + 7]}}]}) + "\n\n"
        yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def call_tool(name, args, extra=None):
    async def gen():
        a = json.dumps(args)
        first = {"index": 0, "id": "c1", "type": "function", "function": {"name": name, "arguments": a[:3]}, **(extra or {})}
        yield "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [first]}}]}) + "\n\n"
        yield "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": a[3:]}}]},
                                                  "finish_reason": "tool_calls"}]}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def default(body):
    last = body["messages"][-1]["content"]
    if body["messages"][0]["content"].startswith("You plan work"):
        return '{"direct": "easy"}'
    if last.startswith("Review this work"):
        return '{"ok": true}'
    if last.startswith("The person asked:"):
        return "Here it is.\n\n[[t1]]\n\nAnd the rest:\n\n[[t2]]"
    return f"answer from {body['model']}"


@app.get("/v1/models")
def models(request: Request):
    key = request.headers.get("authorization", "").removeprefix("Bearer ")
    seen.append(key)
    if listed["status"] in (301, 302, 307):
        return JSONResponse({}, listed["status"], headers={"location": f"http://127.0.0.1:{request.url.port}/v1/elsewhere"})
    if key not in KEYS and not listed["open"]:
        return JSONResponse({"error": f"bad key {key}"}, 401)
    if listed["status"] != 200:
        return JSONResponse({"error": "trouble"}, listed["status"])
    return {"data": [{"id": m} for m in listed["models"]]}


@app.get("/v1/key")
def about_key(request: Request):
    key = request.headers.get("authorization", "").removeprefix("Bearer ")
    seen.append(key)
    return {"data": {}} if key in KEYS else JSONResponse({"error": "bad key"}, 401)


@app.get("/v1/elsewhere")
def elsewhere():
    seen.append("followed a redirect")
    return {"data": []}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    key = request.headers.get("authorization", "").removeprefix("Bearer ")
    entry = {"model": body["model"], "key": key, "body": body, "start": time.monotonic()}
    log.append(entry)
    if key not in KEYS:
        return JSONResponse({"error": "bad key"}, 401)
    if delay["s"]:
        await asyncio.sleep(delay["s"])
    result = behaviour.get(body["model"], default)(body)
    if result is None:
        result = default(body)
    entry["end"] = time.monotonic()
    if isinstance(result, tuple):
        status, text, headers = result
        return JSONResponse({"error": text}, status, headers=headers)
    return say(result) if isinstance(result, str) else result
