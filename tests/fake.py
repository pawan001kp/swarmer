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
def models():
    return {"data": [{"id": "m-a"}]}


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
