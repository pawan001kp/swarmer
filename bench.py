"""How long answers take and what they cost: one model doing everything, against the Swarmer team. Run: python bench.py

Nothing leaves this computer. The models are pretend ones with a fixed speed, so this measures time, calls and tokens,
never how good an answer is. The services, model lists and limits are the real ones from config/models.json, as if
someone had set up the three recommended keys. Real models vary a lot, so treat the seconds as a comparison.
"""
import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import fake  # noqa: E402
import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402

from swarm.providers import estimate_tokens  # noqa: E402

FIRST, SPEED = 1.0, 60.0  # seconds until the first word, tokens a second
PLAN, PART, CHECK, GLUE = 250, 700, 15, 80  # tokens written by the planner, each part, the checker and the combiner
SCALE = 0.1  # every pretend second really takes this long
SERVICES = ("google", "groq", "openrouter")
PARTS = [("Backend", "coder"), ("Frontend", "coder"), ("Setup guide", "writer"), ("Launch email", "writer")]
QUESTION = "Build a booking app: a backend, a frontend, a setup guide, and then a launch email for it."

speed = {"scale": SCALE}
broken: dict = {}  # model id -> what it does instead of answering


def words(tokens: int) -> str:
    return ("word " * tokens)[:tokens * 3]  # Swarmer counts 3 letters as a token when a service doesn't say


def reply(text: str, tokens: int):
    """`text` at the fixed speed. Timed from the start, so small delays don't add up."""
    async def gen():
        begun, steps = time.monotonic(), max(1, tokens // 6)
        size = len(text) // steps + 1
        for n in range(steps):
            due = begun + (FIRST + (n + 1) * tokens / steps / SPEED) * speed["scale"]
            await asyncio.sleep(max(0, due - time.monotonic()))
            yield fake.piece(content=text[n * size:(n + 1) * size]) + "\n\n"
        yield fake.piece("stop") + "\n\ndata: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def model(body: dict):
    if body["model"] in broken:
        return broken[body["model"]](body)
    last = body["messages"][-1]["content"]
    if body["messages"][0]["content"].startswith("You plan work"):
        return reply(json.dumps({"tasks": [
            {"id": f"t{n}", "title": title, "role": role, "instructions": words(30), "needs": []}
            for n, (title, role) in enumerate(PARTS, 1)]}), PLAN)
    if last.startswith("Review this work"):
        return reply('{"ok": true}', CHECK)
    if last.startswith("The person asked:"):
        return reply(words(GLUE - 20) + "".join(f"\n\n[[t{n}]]" for n in range(1, len(PARTS) + 1)), GLUE)
    size = PART * len(PARTS) if "all four" in last else PART
    return reply(words(size), size)


def hang(body: dict):
    async def gen():
        await asyncio.sleep(3600)
        yield ""
    return StreamingResponse(gen(), media_type="text/event-stream")


def serve(app) -> tuple[str, uvicorn.Server]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}", server


class Swarmer:
    """A new server with an empty database, so one test can't use up the limits of the next."""

    def __init__(self, folder: Path, service: str, people: int):
        config = json.loads((ROOT / "config" / "models.json").read_text(encoding="utf-8"))
        for name, p in config["providers"].items():
            p.update(base_url=service + "/v1", key_env=f"BENCH_{name.upper()}", timeout=120 * SCALE)
            if name in SERVICES:
                os.environ[p["key_env"]] = "good-key-00001"
        for place in (config["settings"], *config["models"].values()):
            if "switch_after_seconds" in place:
                place["switch_after_seconds"] *= SCALE
        folder.mkdir()
        (folder / "models.json").write_text(json.dumps(config), encoding="utf-8")
        os.environ["SWARM_CONFIG"] = str(folder / "models.json")
        from swarm.app import make_app
        app = make_app(folder / "data")
        self.names = [f"Person {n}" for n in range(people)]
        for n, name in enumerate(self.names):
            app.state.db.add_user(name, "longpassword", admin=n == 0)
        self.url, self.server = serve(app)

    async def ask(self, client: httpx.AsyncClient, text: str, mode: str) -> dict:
        begun, seen, last = time.monotonic(), None, {}
        chat = (await client.post("/api/ask", json={"text": text, "mode": mode})).json()["chat_id"]
        async with client.stream("GET", f"/api/chats/{chat}/live") as r:
            async for line in r.aiter_lines():
                last = json.loads(line)
                if seen is None and last["type"] in ("text", "writing") and last.get("text"):
                    seen = time.monotonic() - begun
        detail = last["detail"]
        return {"seen": seen or 0, "calls": detail["calls"],
                "ok": not detail["failed"] and all(t["status"] == "done" for t in detail["tasks"])}

    async def run(self, *questions: tuple[str, str]) -> dict:
        """One person asks these one after another, or several people ask them at the same moment."""
        clients = [httpx.AsyncClient(base_url=self.url, headers={"x-swarm": "1"}, timeout=300) for _ in self.names]
        for client, name in zip(clients, self.names):
            (await client.post("/api/login", json={"name": name, "password": "longpassword"})).raise_for_status()

        async def person(client):
            return [await self.ask(client, *q) for q in questions]

        begun = time.monotonic()
        got = [answer for answers in await asyncio.gather(*map(person, clients)) for answer in answers]
        took = time.monotonic() - begun
        usage = (await clients[0].get("/api/usage")).json()
        for client in clients:
            await client.aclose()
        self.server.should_exit = True
        return {"took": took, "seen": max(g["seen"] for g in got) if len(clients) > 1 else got[0]["seen"],
                "calls": sum(g["calls"] for g in got), "done": f"{sum(g['ok'] for g in got)}/{len(got)}",
                "received": sum(m["received"] for s in usage["services"] for m in s["models"])}


def sent(log: list[dict]) -> int:
    return sum(estimate_tokens(e["body"]["messages"]) + len(json.dumps(e["body"].get("tools") or "")) // 3 for e in log)


def main() -> None:
    fake.default = model
    service, _ = serve(fake.app)
    models = json.loads((ROOT / "config" / "models.json").read_text(encoding="utf-8"))["models"]
    provider = {m["id"]: m["provider"] for m in models.values()}
    team, coder = (QUESTION, "swarm"), models["glm"]["id"]
    limited = {i: lambda body: (429, "rate limit", {"retry-after": "45"}) for i, p in provider.items() if p == "google"}
    tests = [
        ("One model, 4 questions in a row", [(f"Please do the {title}.", "quick") for title, _ in PARTS], {}, 1),
        ("One model, all in one reply", [("Please do all four.", "quick")], {}, 1),
        ("Swarmer team", [team], {}, 1),
        ("  best coding model is down", [team], {coder: lambda body: (500, "down", {})}, 1),
        ("  best coding model hangs", [team], {coder: hang}, 1),
        ("  Google replies 429", [team], limited, 1),
        ("  5 people at the same moment", [team], {}, 5),
    ]
    whole = time.monotonic()
    print(f"Pretend models: {FIRST:g} s to the first word, then {SPEED:g} tokens/s. {len(PARTS)} parts of {PART} tokens each.\n"
          f"Run {1 / SCALE:g} times faster and shown at normal speed, which also multiplies the server's own time by {1 / SCALE:g}.\n"
          "Waits for a minute limit are not sped up. Answer quality is NOT measured.\n\n"
          f"{'':34}{'finished':>10}{'1st words':>11}{'calls':>7}{'sent':>8}{'written':>9}{'complete':>10}  calls per service")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for n, (label, questions, trouble, people) in enumerate(tests):
            broken.clear()
            broken.update(trouble)
            fake.log.clear()
            r = asyncio.run(Swarmer(Path(tmp) / str(n), service, people).run(*questions))
            per = {s: sum(provider[e["model"]] == s for e in fake.log) for s in SERVICES}
            print(f"{label:34}{r['took'] / SCALE:>8.1f} s{r['seen'] / SCALE:>9.1f} s{r['calls']:>7}{sent(fake.log):>8}"
                  f"{r['received']:>9}{r['done']:>10}  " + ", ".join(f"{s} {c}" for s, c in per.items() if c), flush=True)
        # With models that need no time at all, everything that is left is the server itself.
        broken.clear()
        speed["scale"] = 0
        own = sorted(asyncio.run(Swarmer(Path(tmp) / f"own{n}", service, 1).run(team))["took"] for n in range(5))
    print(f"\nThe server's own time for one team answer: {own[2] * 1000:.0f} ms (middle of 5, and that includes the pretend service\n"
          f"and this test). The whole test took {time.monotonic() - whole:.0f} s.")


if __name__ == "__main__":
    main()
