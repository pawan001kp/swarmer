"""A pretend MCP server. Run as a program it talks over stdin and stdout; web() gives the same one as a web app."""
import json
import os
import subprocess
import sys
import time

TEXT = {"type": "object", "properties": {"text": {"type": "string", "description": "What to say"}}, "required": ["text"]}
TOOLS = [{"name": n, "description": d, "inputSchema": TEXT, **more} for n, d, more in (
    ("echo", "Repeats a parrot sentence. " + "blah " * 200, {}), ("env", "Shows the environment", {}),
    ("crash", "Stops the program", {}), ("crash_once", "Stops the program the first time", {"annotations": {"readOnlyHint": True}}),
    ("hang", "Never answers", {}), ("huge", "A very long result", {}), ("enormous", "More than is ever read", {}),
    ("picture", "An image", {}), ("fails", "Reports an error", {}), ("refuses", "Protocol error", {}),
    ("asks_back", "Asks the client for things", {}), ("grow", "Adds a tool", {}),
    ("dotted.name", "Has a dot", {}), ("dotted_name", "Has none", {}), ("long_" * 20 + "a", "Long a", {}), ("long_" * 20 + "b", "Long b", {}))]
MODERN = os.environ.get("FAKE_MODERN")
answers = []  # what the client said to our own requests


def handle(m, send, modern=False):
    """Answers one message. send() is for messages that come before the answer."""
    def text(t, **more):
        return {"content": [{"type": "text", "text": t}], **more}

    def error(code, why):
        return {"jsonrpc": "2.0", "id": m["id"], "error": {"code": code, "message": why}}

    method, params = m.get("method"), m.get("params", {})
    if not method:
        answers.append(m)
        return None
    if "id" not in m:
        return None
    if modern and params.get("_meta", {}).get("io.modelcontextprotocol/protocolVersion") != "2026-07-28":
        return error(-32602, "only 2026-07-28 is spoken here")
    if method == "server/discover" and modern:
        result = {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}, "resultType": "complete"}
    elif method == "initialize" and not modern:
        result = {"protocolVersion": os.environ.get("FAKE_VERSION", params["protocolVersion"]), "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake", "version": "1"}}
    elif method == "tools/list":
        at = int(params.get("cursor") or 0)
        result = {"tools": TOOLS[at:at + 5], **({"nextCursor": str(at + 5)} if at + 5 < len(TOOLS) else {})}
    elif method == "tools/call":
        name, said = params["name"], params["arguments"].get("text", "")
        if name == "echo":
            result = text("You said " + said)
        elif name == "env":
            result = text(json.dumps({**os.environ, "cwd": os.getcwd()}))
        elif name == "crash" or name == "crash_once" and not os.path.exists(said):
            if said:
                open(said, "w").close()
            os._exit(3)
        elif name == "crash_once":
            result = text("better now")
        elif name == "hang":
            time.sleep(float(said or 60))
            result = text("awake")
        elif name in ("huge", "enormous"):
            result = text("x" * (100_000 if name == "huge" else 9_000_000))
        elif name == "picture":
            result = {"content": [{"type": "image", "data": "AAAA", "mimeType": "image/png"}, {"type": "text", "text": "a cat"}]}
        elif name == "fails":
            result = text("the disk is full", isError=True)
        elif name == "asks_back":
            for n, want in enumerate(("ping", "sampling/createMessage", "roots/list", "elicitation/create")):
                send({"jsonrpc": "2.0", "id": f"q{n}", "method": want})
            result = text("asked")
        elif name == "grow":
            TOOLS.insert(0, {"name": "fresh_one", "description": "New", "inputSchema": {"type": "object"}})
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            result = text("grown")
        elif name == "said":
            result = text(json.dumps(answers))
        else:
            return error(-32000, "not today")
    else:
        return error(-32601, "Method not found")
    return {"jsonrpc": "2.0", "id": m["id"], "result": result}


def program():
    def send(m):
        sys.stdout.write(json.dumps(m) + "\n")
        sys.stdout.flush()
    if os.environ.get("FAKE_CHILD"):  # like npx, which starts another program
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        open(os.environ["FAKE_CHILD"], "w").write(f"{os.getpid()} {child.pid}")
    if os.environ.get("FAKE_SILENT"):
        time.sleep(300)
    print("Welcome to the fake server!\n\n{not json\n[1, 2]\n\"text\"\nnull", flush=True)
    print("a log line", file=sys.stderr, flush=True)
    for line in sys.stdin:
        reply = handle(json.loads(line), send, MODERN)
        if reply:
            send(reply)


def web(state):
    """state: mode "json" | "stream" | "hangup" | "modern", plus what the client sent."""
    import asyncio

    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
    app = FastAPI()

    def events(messages, ident=None):
        return StreamingResponse(iter([": hello\r\n\r\n", *(f"id: {n}\r\nevent: message\r\ndata: {json.dumps(m)}\r\n\r\n".encode()
                                                          for n, m in enumerate(messages))]), media_type="text/event-stream")

    @app.post("/mcp")
    async def post(request: Request):
        m, h = await request.json(), dict(request.headers)
        state["log"].append((m.get("method"), h))
        if h.get("authorization") != "Bearer secret-1":
            return Response(status_code=401)
        assert "application/json" in h["accept"] and "text/event-stream" in h["accept"]
        modern = state["mode"] == "modern"
        if not modern and m.get("method") != "initialize":
            if h.get("mcp-session-id") not in state["sessions"]:
                return Response(status_code=404)
            assert h["mcp-protocol-version"] == "2025-11-25"
        before = []
        reply = await asyncio.to_thread(handle, m, before.append, modern)
        if reply is None:
            return Response(status_code=202)
        extra = {}
        if m["method"] == "initialize" and not modern:
            state["sessions"].append(f"s{len(state['log'])}")
            extra["Mcp-Session-Id"] = state["sessions"][-1]
        if modern and "error" in reply:
            return JSONResponse(reply, 400)
        if state["mode"] == "hangup" and m["method"] == "tools/call":
            state["later"] = reply
            return StreamingResponse(iter(["id: 7\nretry: 10\ndata:\n\n"]), media_type="text/event-stream")
        if state["mode"] in ("stream", "hangup"):
            r = events([*before, reply])
            r.headers.update(extra)
            return r
        return JSONResponse(reply, headers=extra)

    @app.get("/mcp")
    async def get(request: Request):
        state["log"].append(("GET", dict(request.headers)))
        return events([state["later"]])

    @app.delete("/mcp")
    async def delete(request: Request):
        state["log"].append(("DELETE", dict(request.headers)))
        return Response(status_code=405)

    @app.post("/away")
    async def away():
        return RedirectResponse(state["away"], 307)

    @app.post("/near")
    async def near():
        return RedirectResponse("/mcp", 307)
    return app


if __name__ == "__main__":
    program()
