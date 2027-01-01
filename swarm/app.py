"""The web server: logins, chats, live answers, files, settings."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import onboarding, qr
from .apps import MODELS, Apps, BadRequest, problem
from .config import ROOT, Config, load_env
from .db import DB, MAX_FOLDERS, SESSION_DAYS
from .orchestrator import Orchestrator, wrote
from .providers import Pool, looks_like_key
from .server_info import ServerInfo
from .local import SERVICE as LOCAL, SUGGESTED, Local, LocalError
from .team import JOBS, STAFF, WORKERS, TeamError, check_address, one_line, slug
from .tools import Tools
from .tools import clean as clean_text

# Some Windows computers have .js registered as plain text, and browsers refuse to run that.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

COOKIE = "swarm_session"
MAX_FILE = 8_000_000
MAX_JSON = 1_000_000
MAX_APP = 4_000_000  # an editor sends the whole conversation with the code in it, every time
MAX_STRANGER = 20_000  # before signing in there are only names, passwords and codes to send
WRONG_KEY = "This key isn't right. Make one in Swarmer: Settings, then Apps."
RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10))}  # Windows devices
FILE_TYPES = {".txt", ".md", ".csv", ".json", ".pdf", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sql", ".java",
              ".c", ".cpp", ".h", ".go", ".rs", ".sh", ".yaml", ".yml", ".xml", ".toml", ".ini", ".log", ".kt", ".php", ".rb"}


FORWARDED = ("forwarded", "via", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "cf-connecting-ip")
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L, which look alike


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def on_this_computer(request: Request) -> bool:
    """True only for a browser on the server itself that opened a localhost address.

    The address alone isn't enough. A proxy on this computer also connects from 127.0.0.1, and another website can
    point its own name at 127.0.0.1, so the page's address and the proxy headers are checked too.
    """
    if any(h in request.headers for h in FORWARDED) or request.scope.get("http_version") == "1.0":
        return False
    try:
        pages = [request.url.hostname]
        if "origin" in request.headers:
            pages.append(urlsplit(request.headers["origin"]).hostname)
    except ValueError:  # a malformed address
        return False
    return is_loopback(request.client.host if request.client else None) and all(is_loopback(p) for p in pages)


def app_key(request: Request) -> str:
    """The key that another program sends along. Some programs use the second header."""
    sent = request.headers.get("authorization", "")
    return sent[7:].strip() if sent[:7].lower() == "bearer " else request.headers.get("api-key", "").strip()


class BodyLimit:
    """Refuses large requests before they are read into memory or written to disk."""

    def __init__(self, app, db: DB):
        self.app, self.db = app, db

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        if scope["path"].startswith("/v1/"):
            most = MAX_APP if self.db.app_user(app_key(request)) else MAX_STRANGER
        elif not self.db.session_user(request.cookies.get(COOKIE)):
            most = MAX_STRANGER
        else:
            most = MAX_FILE + 100_000 if scope["path"] == "/api/files" else MAX_JSON
        refusal = JSONResponse(problem(WRONG_KEY, "invalid_api_key", "invalid_request_error"), 401) if scope["path"].startswith("/v1/") and most == MAX_STRANGER else \
            JSONResponse(problem("That's too large to send.", "too_large", "invalid_request_error"), 413) if scope["path"].startswith("/v1/") else \
            JSONResponse({"detail": "Please sign in."}, 401) if most == MAX_STRANGER else \
            JSONResponse({"detail": "That's too large to send."}, 413)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > most:
            return await refusal(scope, receive, send)
        seen, started, refused = 0, False, False

        async def counted():
            nonlocal seen, refused
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > most:  # a body sent in chunks, without saying how long it is
                refused = True
                raise ValueError("request body too large")
            return message

        async def answer(message):
            nonlocal started
            if refused and not started:
                return  # replaced by the refusal below
            started = True
            await send(message)

        try:
            await self.app(scope, counted, answer)
        except ValueError:
            if not refused:
                raise
        if refused and not started:
            await refusal(scope, receive, send)


class Squeeze(GZipMiddleware):
    """Sends pages and lists compressed. Live answers go out as they are, or their words would wait in a buffer."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (scope["path"].endswith("/live") or scope["path"].startswith("/v1/")):
            return await self.app(scope, receive, send)
        await super().__call__(scope, receive, send)


class AppRefused(Exception):
    """An answer to another program, in the form that programs expect."""

    def __init__(self, status: int, text: str, code: str):
        super().__init__(text)
        self.status, self.text, self.code = status, text, code


def snippet(text: str, words: str) -> str:
    """The piece of a message around the words someone searched for, on one line."""
    found = re.search(re.escape(words), text, re.IGNORECASE)
    if not found:
        return ""
    start, end = max(0, found.start() - 50), found.end() + 90
    piece = " ".join(text[start:end].split())
    return ("..." if start else "") + piece + ("..." if end < len(text) else "")


def make_app(data: Path | None = None, http=None) -> FastAPI:
    load_env(ROOT / ".env")
    cfg = Config()
    db = DB(Path(data or os.environ.get("SWARM_DATA") or ROOT / "data"))
    cfg.saved_keys = db.shared_keys
    cfg.use_team(db.folder)
    pool = Pool(cfg, db, http)
    tools = Tools(data=db.folder)
    boss = Orchestrator(cfg, db, pool, tools)
    local = Local(cfg, pool.http)
    tries: dict = defaultdict(deque)
    counting = threading.Lock()

    @asynccontextmanager
    async def life(_):
        await tools.start()
        yield
        tasks = [job.task for job in boss.jobs.values() if job.task and not job.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=5)  # so they can save what they have
        await local.stop()
        await tools.stop()
        await pool.http.aclose()

    app = FastAPI(title="Swarmer", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.boss, app.state.db = boss, db
    apps = app.state.apps = Apps(boss)
    info = app.state.info = ServerInfo(db.folder)
    # Printed in the terminal by manage.py. Another device needs it to create the owner. None once an owner exists.
    app.state.setup_code = None if db.has_owner() else "-".join(
        "".join(secrets.choice(CODE_LETTERS) for _ in range(4)) for _ in range(2))

    @app.exception_handler(RequestValidationError)
    async def misunderstood(request: Request, error: RequestValidationError):
        # The standard reply repeats what was sent, which could be a password or a key.
        return JSONResponse({"detail": "The server didn't understand that. Reload the page and try again."}, 422)

    @app.exception_handler(UnicodeEncodeError)
    @app.exception_handler(OverflowError)
    async def impossible(request: Request, error: Exception):
        return JSONResponse({"detail": "That contains something that can't be used here."}, 400)

    app.add_middleware(BodyLimit, db=db)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Another website must not be able to act with this person's login.
        # Programs at /v1 send a key instead, which a browser never adds by itself. The login cookie isn't accepted there.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-swarm") != "1" and not request.url.path.startswith("/v1/"):
            return JSONResponse({"detail": "Request refused."}, 403)
        r = await call_next(request)
        r.headers["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                                "connect-src 'self'; font-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; "
                                                "frame-ancestors 'none'")
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/static/fonts/") and r.status_code in (200, 206, 304):
            r.headers["Cache-Control"] = "public, max-age=2592000"  # 30 days: a font never changes under the same name
        r.headers.setdefault("Cache-Control", "no-cache" if not request.url.path.startswith(("/api", "/v1")) else "no-store")
        return r

    app.add_middleware(Squeeze, minimum_size=1000, compresslevel=5)

    def me(request: Request) -> dict:
        user = db.session_user(request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401, "Please sign in.")
        return user

    def admin(user: dict = Depends(me)) -> dict:
        if not user["admin"]:
            raise HTTPException(403, "Only the owner can do this.")
        return user

    def my_chat(chat_id: str, user: dict, owner: bool = False) -> dict:
        chat = db.chat(chat_id, user["id"])
        if not chat or (owner and chat["owner"] != user["id"]):
            raise HTTPException(404, "Chat not found.")
        return chat

    def check_new_password(password: str) -> str:
        if not isinstance(password, str) or not 8 <= len(password) <= 200:
            raise HTTPException(400, "Use a password of at least 8 characters.")
        return clean_text(password)

    def check_name(name: str) -> str:
        name = " ".join(name.split())
        if not re.fullmatch(r"[\w .-]{2,30}", name):
            raise HTTPException(400, "Use a name of 2 to 30 letters or numbers.")
        return name

    def too_many(spot: tuple, limit: int, seconds: int = 600) -> bool:
        now, times = time.monotonic(), tries.get(spot)
        while times and times[0] < now - seconds:
            times.popleft()
        if times is not None and not times:
            del tries[spot]
        if len(tries) > 1000:  # made-up names must not pile up
            for old in [s for s, t in list(tries.items()) if not t or t[-1] < now - 600]:
                tries.pop(old, None)
        return len(times or ()) >= limit

    def address(request: Request) -> str:
        return request.client.host if request.client else "?"

    def sign_in(request: Request, response: Response, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")

    # first start --------------------------------------------------------------
    @app.get("/api/setup")
    def setup_state(request: Request):
        needed = not db.has_owner()
        return {"needed": needed, "code_required": needed and not on_this_computer(request)}

    @app.post("/api/setup")
    def setup(request: Request, response: Response, name: str = Body(), password: str = Body(), code: str | None = Body(None)):
        taken = HTTPException(409, "This server already has an owner. Sign in instead.")
        if db.has_owner():
            app.state.setup_code = None  # it may have been made with manage.py while the server was running
            raise taken
        if not on_this_computer(request):
            spot = ("setup", address(request))
            if too_many(spot, 10):
                raise HTTPException(429, "Too many tries. Wait 10 minutes.")
            given = "".join(c for c in (code or "").upper() if c.isalnum())
            if not given:
                raise HTTPException(403, "Type the setup code shown in the window where Swarmer is running.")
            if not hmac.compare_digest(given.encode(), (app.state.setup_code or "").replace("-", "").encode()):
                tries[spot].append(time.monotonic())
                raise HTTPException(403, "That setup code isn't right. It's shown in the window where Swarmer is running.")
        name, password = check_name(name), check_new_password(password)
        try:
            owner = db.add_owner(name, password)
        except sqlite3.IntegrityError:
            raise HTTPException(400, "That name is taken.")
        if owner is None:
            raise taken
        app.state.setup_code = None
        sign_in(request, response, db.new_session(owner))
        return {"ok": True}

    # other programs, such as VS Code ------------------------------------------
    def program(request: Request) -> dict:
        user = db.app_user(app_key(request))
        if not user:
            raise AppRefused(401, WRONG_KEY, "invalid_api_key")
        return user

    @app.exception_handler(AppRefused)
    async def refused(request: Request, error: AppRefused):
        return JSONResponse(problem(error.text, error.code, "invalid_request_error"), error.status)

    @app.get("/v1/models")
    def app_models(user: dict = Depends(program)):
        return {"object": "list", "data": [{"id": n, "object": "model", "created": 1798761600, "owned_by": "swarmer"} for n in MODELS]}

    @app.get("/v1/models/{name}")
    def app_model(name: str, user: dict = Depends(program)):
        if name not in MODELS:
            raise AppRefused(404, f"There is no model called {name[:60]}.", "model_not_found")
        return {"id": name, "object": "model", "created": 1798761600, "owned_by": "swarmer"}

    @app.post("/v1/chat/completions")
    async def app_chat(request: Request, user: dict = Depends(program)):
        try:
            body = json.loads(await request.body())
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            raise AppRefused(400, "The request isn't valid JSON.", "bad_json")
        if sum(1 for j in boss.jobs.values() if j.user["id"] == user["id"] and not j.finished) >= 6:
            raise AppRefused(429, "6 questions are already running. Wait for one to finish.", "too_many")
        try:
            job, name = apps.start(user, body)
        except BadRequest as e:
            raise AppRefused(400, str(e), "bad_request")
        if body.get("stream"):
            count = isinstance(body.get("stream_options"), dict) and bool(body["stream_options"].get("include_usage"))
            return StreamingResponse(apps.pieces(job, name, count), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

        async def gone():  # nothing else notices that the program hung up before the answer is ready
            while (await request.receive())["type"] != "http.disconnect":
                pass
            apps.stop(job)

        watch = asyncio.create_task(gone())
        try:
            status, answer = await apps.whole(job, name)
        finally:
            watch.cancel()
        return JSONResponse(answer, status)

    @app.api_route("/v1/{path:path}", methods=["GET", "POST"])
    def app_unknown(path: str, user: dict = Depends(program)):
        raise AppRefused(404, "Swarmer only offers /v1/models and /v1/chat/completions.", "not_found")

    @app.get("/api/app-keys")
    def list_app_keys(user: dict = Depends(me)):
        about = {"swarmer": "Chooses by itself: one model or a team", "swarmer-code": "One strong coding model. Best for editors",
                 "swarmer-quick": "One model, answers fast", "swarmer-team": "Always a team. Slower, for big questions",
                 "swarmer-private": "Only services marked private"}
        return {"keys": db.app_keys(user["id"]), "models": [{"id": n, "about": about[n]} for n in MODELS]}

    @app.post("/api/app-keys")
    def new_app_key(name: str = Body(embed=True), user: dict = Depends(me)):
        name = " ".join(clean_text(name).split())[:40]
        if not name:
            raise HTTPException(400, "Give the key a name, so you know later what uses it.")
        if len(db.app_keys(user["id"])) >= 20:
            raise HTTPException(400, "You have 20 keys already. Delete one first.")
        key = db.new_app_key(user["id"], name)
        return {"id": db.app_keys(user["id"])[-1]["id"], "key": key}

    @app.delete("/api/app-keys/{key_id}")
    def delete_app_key(key_id: int, user: dict = Depends(me)):
        if not db.remove_app_key(user["id"], key_id):
            raise HTTPException(404, "That key doesn't exist any more.")
        return {"ok": True}

    # skills and plugins ---------------------------------------------------------
    def removable(s) -> bool:
        return s.own and s.folder is not None and s.folder.parent == boss.skills.added

    @app.get("/api/skills")
    def list_skills(user: dict = Depends(me)):
        off = db.skills_off(user["id"])
        return {"can_add": user["admin"], "skills": [{"name": s.name, "about": s.about, "hint": s.hint, "on": s.name not in off, "auto": s.auto,
                                                      "own": removable(s) and user["admin"]} for s in sorted(boss.skills.all().values(), key=lambda s: s.name)]}

    @app.get("/api/skills/{name}")
    def read_skill(name: str, user: dict = Depends(me)):
        s = boss.skills.all().get(name)
        if not s:
            raise HTTPException(404, "There is no skill with that name.")
        return {"name": s.name, "text": s.text}

    @app.put("/api/skills/{name}")
    def switch_skill(name: str, on: bool = Body(embed=True), user: dict = Depends(me)):
        if name not in boss.skills.all():
            raise HTTPException(404, "There is no skill with that name.")
        db.switch_skill(user["id"], name, on)
        return {"ok": True}

    @app.post("/api/skills")
    def add_skill(text: str = Body(embed=True), user: dict = Depends(admin)):
        if len(text) > 100_000:
            raise HTTPException(400, "That's too long for a skill. The limit is 100,000 letters.")
        try:
            return {"name": boss.skills.add(clean_text(text)).name}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/skills/{name}")
    def remove_skill(name: str, user: dict = Depends(admin)):
        if not boss.skills.remove(name):
            raise HTTPException(400, "Only skills added here can be removed here. Delete the others from their folder.")
        return {"ok": True}

    def plugin_list(user: dict) -> dict:
        return {"tools": [{"name": n, "about": p.DESCRIPTION, "ask": bool(getattr(p, "ASK_FIRST", False))} for n, p in tools.allowed(user).items()],
                "errors": tools.errors if user["admin"] else {}, "mcp_file": "data/mcp.json" if user["admin"] else None,
                # What a failed server said can hold paths and keys, so only the owner sees it.
                "mcp": [m if user["admin"] else {**m, "problem": None} for m in getattr(tools, "mcp_status", list)()
                        if user["admin"] or m.get("everyone")]}

    @app.get("/api/plugins")
    def list_plugins(user: dict = Depends(me)):
        return plugin_list(user)

    @app.post("/api/plugins/refresh")
    async def refresh_plugins(user: dict = Depends(admin)):
        await tools.mcp_refresh()
        return plugin_list(user)

    # signing in -------------------------------------------------------------
    @app.post("/api/login")
    def login(request: Request, response: Response, name: str = Body(), password: str = Body()):
        typed, password = clean_text(name.strip()[:200]), clean_text(password[:200])
        name = " ".join(typed.split())
        spots = [("ip", address(request)), ("name", name.lower()[:60])]
        now = time.monotonic()
        with counting:  # counted before the password is checked, so a burst of tries can't slip through together
            if too_many(spots[0], 20) or too_many(spots[1], 8):
                raise HTTPException(429, "Too many tries. Wait 10 minutes.")
            for spot in spots:
                tries[spot].append(now)
        token = db.login(name, password)
        if not token and typed != name:  # accounts made in the terminal by version 1.0 may contain double spaces
            token = db.login(typed, password)
        if not token:
            raise HTTPException(401, "That name or password isn't right.")
        with counting:
            tries.pop(spots[1], None)
            if now in tries[spots[0]]:
                tries[spots[0]].remove(now)
        sign_in(request, response, token)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        db.logout(request.cookies.get(COOKIE) or "")
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    def whoami(user: dict = Depends(me)):
        return {"name": user["name"], "admin": bool(user["admin"]), "onboarded": db.profile(user["id"]) is not None}

    @app.post("/api/password")
    def password(request: Request, old: str = Body(), new: str = Body(), user: dict = Depends(me)):
        if not db.login(user["name"], clean_text(old[:200])):
            raise HTTPException(400, "Your current password isn't right.")
        db.set_password(user["id"], check_new_password(new), keep=request.cookies.get(COOKIE))
        return {"ok": True}

    # the welcome questions ----------------------------------------------------
    def answers_of(user: dict) -> dict:
        return onboarding.clean(db.profile(user["id"]))

    def describe(answers: dict) -> dict:
        return {"answers": answers, "summary": onboarding.summary(answers),
                "defaults": onboarding.defaults(onboarding.setup(answers))}

    @app.post("/api/onboarding/next")
    def onboarding_next(answers: dict = Body(embed=True), user: dict = Depends(me)):
        return onboarding.step(answers)

    @app.post("/api/onboarding/finish")
    def onboarding_finish(answers: dict = Body({}), skip: bool = Body(False), user: dict = Depends(me)):
        answers = {} if skip else onboarding.clean(answers)
        db.set_profile(user["id"], answers)
        return {"summary": onboarding.summary(answers)}

    @app.get("/api/profile")
    def profile(user: dict = Depends(me)):
        return describe(answers_of(user))

    @app.delete("/api/profile")
    def clear_profile(user: dict = Depends(me)):
        if db.profile(user["id"]) is not None:  # cleared, but the questions don't pop up again by themselves
            db.set_profile(user["id"], {})
        return {"ok": True}

    @app.get("/api/home")
    def home(user: dict = Depends(me)):
        setup = onboarding.setup(answers_of(user))
        return {"suggestions": onboarding.suggestions(setup), "defaults": onboarding.defaults(setup)}

    # chats --------------------------------------------------------------------
    @app.get("/api/chats")
    def chats(user: dict = Depends(me)):
        return [{**c, "starred": bool(c["starred"]), "running": bool(boss.running(c["id"]))} for c in db.chats(user["id"])]

    @app.get("/api/sync")
    def sync(chat: str | None = None, user: dict = Depends(me)):
        """A few bytes that change when something changed on another device, so a phone and a laptop stay the same."""
        rows = [(c["id"], c["title"], c["updated"], c["starred"], c["folder"], bool(boss.running(c["id"]))) for c in db.chats(user["id"])]
        answer = {"list": hashlib.sha256(repr(rows).encode()).hexdigest()[:16]}
        if chat and any(r[0] == chat for r in rows):
            last = db.one("SELECT MAX(id) AS id FROM messages WHERE chat_id=?", chat)
            answer.update(last=last["id"], running=bool(boss.running(chat)))
        return answer

    @app.get("/api/chats/search")  # has to stand before /api/chats/{chat_id}
    def search_chats(q: str = "", user: dict = Depends(me)):
        words = " ".join(clean_text(q).split())[:200]
        return [{"id": c["id"], "title": c["title"], "snippet": snippet(c["found"] or "", words)}
                for c in db.search(user["id"], words)] if words else []

    @app.get("/api/chats/{chat_id}")
    def chat(chat_id: str, user: dict = Depends(me)):
        c = my_chat(chat_id, user)
        return {"id": c["id"], "title": c["title"], "mine": c["owner"] == user["id"],
                "private": bool(c["private"]), "members": db.members(chat_id),
                "messages": db.messages(chat_id), "running": bool(boss.running(chat_id))}

    @app.post("/api/ask")
    async def ask(text: str = Body(), mode: str | None = Body(None), chat_id: str | None = Body(None),
                  private: bool = Body(False), challenge: bool | None = Body(None), user: dict = Depends(me)):
        """mode and challenge may be left out: then the person's own defaults decide."""
        text = clean_text(text).strip()
        usual = onboarding.defaults(onboarding.setup(answers_of(user)))
        mode = mode or usual["mode"]
        if not text:
            raise HTTPException(400, "Type a question first.")
        if len(text) > 60000:
            raise HTTPException(400, "That's too long. Upload it as a file instead.")
        if mode not in ("auto", "quick", "swarm"):
            raise HTTPException(400, "Unknown mode.")
        if sum(1 for j in boss.jobs.values() if j.user["id"] == user["id"] and not j.finished) >= 3:
            raise HTTPException(429, "You already have 3 questions running. Wait for one to finish.")
        if chat_id:
            my_chat(chat_id, user)
            if boss.running(chat_id):
                raise HTTPException(409, "This chat is still answering.")
        else:
            title = " ".join(text.split())
            chat_id = db.new_chat(user["id"], title[:57] + "..." if len(title) > 60 else title)
        if challenge is None:
            challenge = usual["challenge"] and boss.worth_challenging(chat_id, text)
        if private or usual["private"]:  # someone who chose "only the private ones" gets that in every chat they write in
            # Once private, always private: the earlier messages are sent along with each new one.
            db.run("UPDATE chats SET private=1 WHERE id=?", chat_id)
        db.add_message(chat_id, "user", user["name"], text, {"mode": mode, "challenge": challenge, "by": user["id"]})
        boss.start(chat_id, user, text, mode, challenge)
        return {"chat_id": chat_id}

    @app.post("/api/chats/{chat_id}/retry")
    async def retry(chat_id: str, user: dict = Depends(me)):
        my_chat(chat_id, user)
        if boss.running(chat_id):
            raise HTTPException(409, "This chat is still answering.")
        rows = db.messages(chat_id)
        failed = rows.pop() if rows and rows[-1]["role"] == "assistant" and rows[-1]["detail"].get("failed") else None
        if not rows or rows[-1]["role"] != "user":
            raise HTTPException(400, "There's nothing to try again.")
        if answers_of(user).get("privacy") == "private":
            db.run("UPDATE chats SET private=1 WHERE id=?", chat_id)
        if not wrote(user, rows[-1]):  # it would run with this person's files, tools and keys
            raise HTTPException(403, f"Only {rows[-1]['author']} can try this again, because it's their question.")
        was = rows[-1]["detail"]
        if failed:
            db.run("DELETE FROM messages WHERE id=?", failed["id"])
        boss.start(chat_id, user, rows[-1]["content"], was.get("mode", "auto"), bool(was.get("challenge")))
        return {"chat_id": chat_id}

    @app.get("/api/chats/{chat_id}/live")
    async def live(request: Request, chat_id: str, start: int = 0, user: dict = Depends(me)):
        my_chat(chat_id, user)
        job = boss.jobs.get(chat_id)

        async def lines():
            if not job:
                yield json.dumps({"type": "gone"}) + "\n"
                return
            checked = time.monotonic()
            async for event in job.follow(start):
                if time.monotonic() - checked > 1:  # someone may have been removed from the chat meanwhile
                    checked = time.monotonic()
                    if not db.session_user(request.cookies.get(COOKIE)) or not db.chat(chat_id, user["id"]):
                        yield json.dumps({"type": "gone"}) + "\n"
                        return
                yield json.dumps(event) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/chats/{chat_id}/stop")
    async def stop(chat_id: str, user: dict = Depends(me)):
        my_chat(chat_id, user)
        job = boss.running(chat_id)
        if job and job.task:
            job.task.cancel()
        return {"ok": True}

    @app.post("/api/chats/{chat_id}/approve")
    async def approve(chat_id: str, id: str = Body(), yes: bool = Body(), user: dict = Depends(me)):
        my_chat(chat_id, user)
        job = boss.running(chat_id)
        if not job or job.user["id"] != user["id"]:
            raise HTTPException(403, "Only the person who asked can decide this.")
        future = job.approvals.get(id)
        if future and not future.done():
            future.set_result(yes)
        return {"ok": True}

    @app.patch("/api/chats/{chat_id}")
    def rename(chat_id: str, title: str = Body(embed=True), user: dict = Depends(me)):
        my_chat(chat_id, user, owner=True)
        title = " ".join(clean_text(title).split())[:80]
        if not title:
            raise HTTPException(400, "Give the chat a name.")
        db.run("UPDATE chats SET title=? WHERE id=?", title, chat_id)
        return {"ok": True}

    @app.patch("/api/chats/{chat_id}/mark")
    def mark(chat_id: str, starred: bool | None = Body(None), folder: str | None = Body(None), user: dict = Depends(me)):
        """Anyone who can read a chat may star it or file it, because only they see that. An empty folder takes it out."""
        my_chat(chat_id, user)
        if folder is not None:
            folder = " ".join(clean_text(folder).split())
            if len(folder) > 30:
                raise HTTPException(400, "Use at most 30 letters for a folder name.")
        marked = db.mark(chat_id, user["id"], starred, folder)
        if not marked:
            raise HTTPException(400, f"You have {MAX_FOLDERS} folders already. Use one of those, or empty one first.")
        return marked

    @app.get("/api/chats/{chat_id}/download")
    def download_chat(chat_id: str, user: dict = Depends(me)):
        c = my_chat(chat_id, user)
        parts = [f"# {c['title']}"] + [f"## {m['author'] if m['role'] == 'user' else 'Swarmer'}\n\n{m['content'].strip()}" for m in db.messages(chat_id)]
        name = re.sub(r"[^A-Za-z0-9 _-]", "", c["title"]).strip()[:60].strip()
        if not name or name.lower() in RESERVED:
            name = "Chat"
        return Response("\n\n".join(parts) + "\n", media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})

    @app.delete("/api/chats/{chat_id}")
    async def delete(chat_id: str, user: dict = Depends(me)):
        my_chat(chat_id, user, owner=True)
        job = boss.running(chat_id)
        db.run("DELETE FROM chats WHERE id=?", chat_id)
        if job and job.task:
            job.task.cancel()
        return {"ok": True}

    @app.post("/api/chats/{chat_id}/share")
    def share(chat_id: str, name: str = Body(), on: bool = Body(True), user: dict = Depends(me)):
        chat = my_chat(chat_id, user, owner=True)
        other = db.one("SELECT id FROM users WHERE name=?", name.strip())
        if not other or other["id"] == chat["owner"]:
            raise HTTPException(404, "No other person here has that name.")
        if on:
            db.run("INSERT OR IGNORE INTO members VALUES(?,?)", chat_id, other["id"])
        else:
            db.run("DELETE FROM members WHERE chat_id=? AND user_id=?", chat_id, other["id"])
            db.run("DELETE FROM marks WHERE chat_id=? AND user_id=?", chat_id, other["id"])
        return {"members": db.members(chat_id)}

    @app.get("/api/messages/{message_id}/download")
    def download(message_id: int, kind: str = "docx", user: dict = Depends(me)):
        from .export import MAKERS, TYPES, CantShow, title_of  # big, so it's only loaded when someone wants a file
        row = db.one("SELECT * FROM messages WHERE id=? AND role='assistant'", message_id)
        chat = my_chat(row["chat_id"], user) if row else None
        if not chat or kind not in MAKERS:
            raise HTTPException(404, "Message not found.")
        try:
            data = MAKERS[kind](row["content"])
        except CantShow as e:
            raise HTTPException(400, str(e))
        name = re.sub(r"[^A-Za-z0-9 _-]", "", title_of(row["content"]) or chat["title"]).strip()[:60] or "Document"
        return Response(data, media_type=TYPES[kind], headers={"Content-Disposition": f'attachment; filename="{name}.{kind}"'})

    # files ----------------------------------------------------------------------
    def folder(user: dict) -> Path:
        return db.folder / "files" / str(user["id"])

    @app.get("/api/files")
    def files(user: dict = Depends(me)):
        f = folder(user)
        return [{"name": p.name, "size": p.stat().st_size} for p in sorted(f.iterdir())] if f.exists() else []

    @app.post("/api/files")
    async def upload(file: UploadFile, user: dict = Depends(me)):
        # Letters of every language stay, with their vowel signs. Only what a file system can't store is replaced.
        plain = unicodedata.normalize("NFC", Path((file.filename or "").replace("\\", "/")).name)
        name = "".join("_" if c in '<>:"/|?*' or unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") and c not in "\u200c\u200d" else c for c in plain)
        while len(name.encode()) > 200:  # most systems allow 255 bytes, and a Kannada letter takes three
            name = name[1:]
        name = name.strip(". ")
        if not name or Path(name).suffix.lower() not in FILE_TYPES:
            raise HTTPException(400, "That file type can't be read. Use text, code, CSV or PDF.")
        if name.split(".")[0].strip().lower() in RESERVED:
            raise HTTPException(400, "Windows can't store a file with that name. Rename it first.")
        data = await file.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise HTTPException(400, "Files can be up to 8 MB.")
        f = folder(user)
        f.mkdir(parents=True, exist_ok=True)
        if len(list(f.iterdir())) >= 60 and not (f / name).exists():
            raise HTTPException(400, "You have 60 files already. Delete some first.")
        (f / name).write_bytes(data)
        return {"name": name}

    @app.delete("/api/files/{name}")
    def remove_file(name: str, user: dict = Depends(me)):
        for p in folder(user).iterdir() if folder(user).exists() else []:
            if p.name == name:
                p.unlink()
        return {"ok": True}

    # settings ---------------------------------------------------------------------
    @app.get("/api/usage")
    def usage(user: dict = Depends(me)):
        """Used and left today. Everything comes from this server's own count, so looking costs no calls."""
        cfg.refresh()
        own, services = db.get_keys(user["id"]), []
        for prov, p in cfg.providers.items():
            key = own.get(prov) if prov in own else cfg.shared_key(prov)
            if cfg.base_url(prov) is None or (cfg.needs_key(prov) and not key):
                continue
            tag, day = pool.key_tag(key or ""), pool.day(prov)
            rows = []
            for name, m in cfg.models.items():
                if m["provider"] != prov:
                    continue
                used, limit = db.calls(day, tag, prov, name), m.get("rpd")
                told = pool.told.get((tag, name))
                told = told if told and told[0] == day else None
                left = max(0, limit - used) if limit else None
                sent, received = db.token_count(day, tag, prov, name)
                block = pool.blocked(tag, name)
                rows.append({"name": m.get("name", name), "used": used, "limit": limit, "left": left, "sent": sent,
                             "received": received, "blocked": block[1] if block else None,
                             "service_left": told[1] if told else None, "service_limit": told[2] if told else None})
            used, limit = db.calls(day, tag, prov), p.get("rpd")
            services.append({"id": prov, "label": p.get("label", prov), "used": used, "limit": limit,
                             "left": max(0, limit - used) if limit else None, "resets_in": pool.resets_in(prov),
                             "mine": prov in own, "offline": not cfg.needs_key(prov), "models": rows})
        today = datetime.now(timezone.utc).date()
        days = [str(today - timedelta(days=n)) for n in range(6, -1, -1)]
        guest = None
        if not user["admin"]:
            guest = {"limit": cfg.setting("guest_daily_calls"),
                     "used": sum(db.shared_calls(pool.day(p), user["id"], p) for p in cfg.providers)}
        return {"services": services, "week": db.week(user["id"], days), "guest": guest}

    @app.get("/api/status")
    def status(user: dict = Depends(me)):
        cfg.refresh()
        own, saved = db.get_keys(user["id"]), db.shared_keys()
        providers, models = [], []
        for name, p in cfg.providers.items():
            shared = bool(cfg.shared_key(name)) and cfg.base_url(name) is not None
            providers.append({"id": name, "label": p.get("label", name), "needs_key": cfg.needs_key(name),
                              "private": bool(p.get("private")), "owner_only": "${" in p["base_url"],
                              "mine": name in own, "shared": shared, "rpd": p.get("rpd"),
                              "saved": bool(user["admin"]) and name in saved,  # a shared key that can be removed in Settings
                              "signup": p.get("signup"), "why": p.get("why"), "recommended": bool(p.get("recommended"))})
        for name, m in cfg.models.items():
            prov = m["provider"]
            key = own.get(prov) if prov in own else cfg.shared_key(prov)
            ready = cfg.base_url(prov) is not None and (not cfg.needs_key(prov) or bool(key))
            tag = pool.key_tag(key or "")
            day = pool.day(prov)
            block = pool.blocked(tag, name) if ready else None
            limit = m.get("rpd") or cfg.providers[prov].get("rpd")
            used = db.calls(day, tag, prov, name if m.get("rpd") or not limit else None) if ready else 0
            models.append({"id": name, "name": m.get("name", name), "provider": prov, "ready": ready, "used": used,
                           "limit": limit, "blocked": block[1] if block else None,
                           "roles": [r for r, names in cfg.roles.items() if name in names]})
        guest = None
        if not user["admin"]:
            guest = {"limit": cfg.setting("guest_daily_calls"),
                     "used": sum(db.shared_calls(pool.day(p), user["id"], p) for p in cfg.providers)}
        return {"providers": providers, "models": models, "guest": guest, "config_error": cfg.error if user["admin"] else None,
                "plugins": [{"name": n, "about": p.DESCRIPTION, "ask": bool(getattr(p, "ASK_FIRST", False))}
                            for n, p in tools.allowed(user).items()],
                "plugin_errors": tools.errors if user["admin"] else {}}

    @app.get("/api/server")
    def server(user: dict = Depends(me)):
        """The computer Swarmer runs on. Only the owner sees its addresses and free space."""
        cfg.refresh()
        own = db.get_keys(user["id"])
        connected = sum(bool(cfg.needs_key(p) and cfg.base_url(p) and (own.get(p) if p in own else cfg.shared_key(p)))
                        for p in cfg.providers)  # a model on this computer needs no key and isn't a service
        return info.describe(connected, bool(user["admin"]))

    @app.get("/api/server/qr")
    def server_qr(i: int = 0, user: dict = Depends(admin)):
        known = info.addresses()
        if not 0 <= i < len(known):
            raise HTTPException(404, "There's no address to show.")
        return Response(qr.svg(known[i]["url"]), media_type="image/svg+xml")

    def key_service(provider: str, user: dict) -> None:
        cfg.refresh()
        if provider not in cfg.providers:
            raise HTTPException(404, "Unknown service.")
        if "${" in cfg.providers[provider]["base_url"] and not user["admin"]:
            raise HTTPException(400, "Only the owner can set up this service.")

    # The team: who works here, and what the owner added --------------------------------
    def key_of(provider: str, user: dict) -> str | None:
        """The key this person's questions would use. None when the service isn't connected."""
        if cfg.base_url(provider) is None:
            return None
        return "" if not cfg.needs_key(provider) else db.get_keys(user["id"]).get(provider) or cfg.shared_key(provider) or None

    def change_team(edit) -> dict:
        try:
            cfg.team.change(edit)
        except TeamError as e:
            raise HTTPException(400, str(e))
        cfg.refresh()
        return {"ok": True}

    def free_name(wish: str, taken) -> str:
        name, n = wish, 2
        while name in taken:
            name, n = f"{wish}-{n}", n + 1
        return name

    @app.get("/api/team")
    def team(user: dict = Depends(me)):
        cfg.refresh()
        ready = {name: key_of(name, user) is not None for name in cfg.providers}
        staff = [{"id": role, "title": title, "about": about, "added": False} for role, (title, about) in STAFF.items()]
        staff += [{"id": name, "title": name, "about": a["about"], "added": True, "like": a["like"], "model": a["model"],
                   **({"instructions": a["instructions"]} if user["admin"] else {})} for name, a in cfg.agents.items()]
        for person in staff:
            person["models"] = [{"id": n, "name": cfg.models[n].get("name", n), "ready": ready[cfg.models[n]["provider"]]}
                                for n in cfg.roles[person["id"]]]
        models = [{"id": n, "name": m.get("name", n), "model": m["id"], "provider": m["provider"], "ready": ready[m["provider"]],
                   "added": bool(m.get("added")), "jobs": [j for j in JOBS if n in cfg.roles[j]],
                   "tools": m.get("tools", True)} for n, m in cfg.models.items()]
        services = [{"id": n, "label": p.get("label", n), "ready": ready[n], "added": bool(p.get("added")), "private": bool(p.get("private")),
                     "needs_key": cfg.needs_key(n), **({"address": p["base_url"]} if p.get("added") and user["admin"] else {})}
                    for n, p in cfg.providers.items()]
        return {"staff": staff, "models": models, "services": services, "parts": int(cfg.setting("max_tasks")),
                "notes": cfg.team_notes if user["admin"] else []}

    @app.get("/api/team/now")
    async def team_now(user: dict = Depends(me)):
        """Every connected model as an employee: its jobs, and what it's doing. Other people's parts stay private."""
        out, here = [], {m["id"] for m in await local.installed() or []}
        for name, m in cfg.models.items():
            key = key_of(m["provider"], user)
            if key is None:
                continue
            tag = pool.key_tag(key)
            doing = [{"role": w["role"], "part": w["part"] if w["user"] == user["id"] else "", "mine": w["user"] == user["id"],
                      "seconds": int(time.time() - w["since"])} for w in boss.working if w["model"] == name]
            stop, left = pool.blocked(tag, name), pool.calls_left(tag, name)
            lines = {j: cfg.roles[j].index(name) for j in JOBS if name in cfg.roles[j]}
            out.append({"id": name, "name": m.get("name", name), "service": cfg.providers[m["provider"]].get("label", m["provider"]),
                        "good_for": m.get("good_for"), "backup": bool(m.get("backup")), "jobs": sorted(lines, key=lines.get),
                        "agents": [a for a, about in cfg.agents.items() if about["model"] == name],
                        "doing": doing, "resting": "not on this computer yet" if m["provider"] == LOCAL and m["id"] not in here else stop[1] if stop else None,
                        "today": db.calls(pool.day(m["provider"]), tag, m["provider"], name), "left": None if left == float("inf") else max(0, left)})
        return out

    @app.post("/api/team/services")
    def add_service(label: str = Body(), address: str = Body(), private: bool = Body(False), needs_key: bool = Body(True),
                    user: dict = Depends(admin)):
        label = one_line(label, 40)
        if not slug(label):
            raise HTTPException(400, "Give the service a name with letters or numbers.")
        try:
            address = check_address(address)
        except TeamError as e:
            raise HTTPException(400, str(e))
        cfg.refresh()
        name = free_name("my-" + slug(label).removeprefix("my-"), cfg.providers)
        forget_keys(name)  # a service gets its own new key, never one left over from an older service with this name
        change_team(lambda t: t["providers"].update({name: {"label": label, "base_url": address, "private": private, "needs_key": needs_key}}))
        return {"ok": True, "id": name}

    def forget_keys(provider: str) -> None:
        db.set_shared_key(provider, "")
        db.run("DELETE FROM keys WHERE provider=?", provider)

    @app.delete("/api/team/services/{name}")
    def remove_service(name: str, user: dict = Depends(admin)):
        def edit(t):
            if t["providers"].pop(name, None) is None:
                raise TeamError("Only services you added can be removed.")
            gone = [n for n, m in t["models"].items() if m.get("provider") == name]
            for n in gone:
                del t["models"][n]
            for a in t["agents"].values():
                if a.get("model") in gone:
                    a["model"] = None
        change_team(edit)
        forget_keys(name)
        return {"ok": True}

    @app.get("/api/team/services/{name}/models")
    async def offered(name: str, user: dict = Depends(admin)):
        """The models a service says it has, to pick from."""
        key_service(name, user)
        key = key_of(name, user)
        if key is None:
            raise HTTPException(400, "Connect this service first, under AI services.")
        return {"models": await pool.offered(name, key), "have": [m["id"] for m in cfg.models.values() if m["provider"] == name]}

    @app.post("/api/team/models")
    async def add_model(provider: str = Body(), model: str = Body(), name: str = Body(""), jobs: list[str] = Body([]),
                        first: bool = Body(True), good_for: str | None = Body(None), user: dict = Depends(admin)):
        """Asks the model for one word before adding it, so a wrong name is noticed now and not in the middle of a question."""
        key_service(provider, user)
        model = model.strip()
        if not model or len(model) > 200 or re.search(r"\s", model):
            raise HTTPException(400, "Write the model's id the way the service does, such as qwen/qwen3.8-27b.")
        if any(m["provider"] == provider and m["id"] == model for m in cfg.models.values()):
            raise HTTPException(400, "Swarmer already has this model.")
        if good_for not in (None, "speed", "care") or any(j not in JOBS for j in jobs):
            raise HTTPException(400, "Choose the jobs from the list.")
        key = key_of(provider, user)
        if key is None:
            raise HTTPException(400, "Connect this service first, under AI services.")
        spot = ("test", user["id"])
        if too_many(spot, 20, 300):
            raise HTTPException(429, "Too many tests. Wait 5 minutes.")
        tries[spot].append(time.monotonic())
        works, tools_work, message = await pool.try_model(provider, key, model)
        if not works:
            raise HTTPException(400, message)
        new = free_name(slug(name or model.split("/")[-1]) or "model", cfg.models)
        change_team(lambda t: t["models"].update({new: {
            "provider": provider, "id": model, "name": one_line(name, 60) or model.split("/")[-1], "jobs": list(dict.fromkeys(jobs)),
            "first": first, "good_for": good_for, "tools": tools_work}}))
        return {"ok": True, "id": new, "tools": tools_work, "message": message}

    @app.put("/api/team/models/{name}")
    def change_model(name: str, jobs: list[str] = Body(), first: bool = Body(True), user: dict = Depends(admin)):
        if any(j not in JOBS for j in jobs):
            raise HTTPException(400, "Choose the jobs from the list.")

        def edit(t):
            if name not in t["models"]:
                raise TeamError("Only models you added can be changed here.")
            t["models"][name].update(jobs=list(dict.fromkeys(jobs)), first=first)
        return change_team(edit)

    @app.delete("/api/team/models/{name}")
    def remove_model(name: str, user: dict = Depends(admin)):
        def edit(t):
            if t["models"].pop(name, None) is None:
                raise TeamError("Only models you added can be removed.")
            for a in t["agents"].values():
                if a.get("model") == name:
                    a["model"] = None
        return change_team(edit)

    @app.put("/api/team/agents/{name}")
    def save_agent(name: str, about: str = Body(), instructions: str = Body(""), like: str = Body("thinker"),
                   model: str | None = Body(None), new: bool = Body(False), user: dict = Depends(admin)):
        cfg.refresh()
        name, about = slug(name), one_line(about, 200)
        if not name or not about:
            raise HTTPException(400, "Give the agent a name, and say what it's for.")
        if name in cfg.roles and (new or name not in cfg.agents):
            raise HTTPException(400, f"Someone here is already called {name}. Choose another name.")
        if like not in WORKERS or (model and model not in cfg.models):
            raise HTTPException(400, "Choose from the list.")
        if len(instructions) > 4000:
            raise HTTPException(400, "Keep the instructions under 4,000 characters.")
        change_team(lambda t: t["agents"].update({name: {"about": about, "instructions": instructions.strip(), "like": like, "model": model or None}}))
        return {"ok": True, "id": name}

    @app.delete("/api/team/agents/{name}")
    def remove_agent(name: str, user: dict = Depends(admin)):
        def edit(t):
            if t["agents"].pop(name, None) is None:
                raise TeamError("Only agents you added can be removed.")
        return change_team(edit)

    @app.put("/api/team/parts")
    def set_parts(parts: int = Body(embed=True), user: dict = Depends(admin)):
        if not 2 <= parts <= 8:
            raise HTTPException(400, "Choose a number from 2 to 8.")
        return change_team(lambda t: t.update(parts=parts))

    # Models on this computer, the backup for when online services fail ------------------
    def local_entries(t: dict, model: str) -> list[str]:
        return [n for n, m in t["models"].items() if m.get("provider") == LOCAL and m.get("id") == model]

    def set_backup(model: str, on: bool) -> None:
        def edit(t):
            have = local_entries(t, model)
            if on and not have:
                have = [free_name(slug(model) or "local", cfg.models)]
                t["models"][have[0]] = {"provider": LOCAL, "id": model, "name": f"{model[:40]} (this computer)", "jobs": [], "tools": False}
            for n in have:
                t["models"][n]["backup"] = on
        change_team(edit)

    @app.get("/api/local")
    async def local_models(user: dict = Depends(admin)):
        cfg.refresh()
        found = await local.installed()
        backups = {m["id"] for m in cfg.models.values() if m.get("backup")}
        return {"running": found is not None, "models": [{**m, "backup": m["id"] in backups} for m in found or []],
                "suggested": SUGGESTED, "free": local.free_space(), "pull": local.pull}

    @app.post("/api/local/pull")
    async def local_pull(model: str = Body(embed=True), user: dict = Depends(admin)):
        model = model.strip()
        if model and ":" not in model:
            model += ":latest"  # the name Ollama lists it under
        cfg.refresh()
        try:
            local.start(model, lambda done: set_backup(done, True))
        except LocalError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/local/stop")
    async def local_stop(user: dict = Depends(admin)):
        await local.stop()
        return {"ok": True}

    @app.post("/api/local/backup")
    async def local_backup(model: str = Body(), on: bool = Body(), user: dict = Depends(admin)):
        if on and model not in [m["id"] for m in await local.installed() or []]:
            raise HTTPException(400, "This model isn't on this computer. Download it first.")
        set_backup(model, on)
        return {"ok": True}

    @app.post("/api/local/remove")
    async def local_remove(model: str = Body(embed=True), user: dict = Depends(admin)):
        try:
            await local.remove(model)
        except LocalError as e:
            raise HTTPException(400, str(e))

        def edit(t):
            gone = local_entries(t, model)
            for n in gone:
                del t["models"][n]
            for a in t["agents"].values():
                if a.get("model") in gone:
                    a["model"] = None
        change_team(edit)
        return {"ok": True}

    def tidy_key(key: str) -> str:
        key = key.strip()
        if key and not looks_like_key(key):
            raise HTTPException(400, "That doesn't look like an API key. Copy the whole key, without spaces.")
        return key

    @app.put("/api/keys/{provider}")
    def set_key(provider: str, key: str = Body(), shared: bool = Body(False), user: dict = Depends(me)):
        """An empty key removes the saved one. The owner has one key per service, shared with everyone or not."""
        key_service(provider, user)
        if not cfg.needs_key(provider):
            raise HTTPException(404, "This service doesn't use a key.")
        if shared and not user["admin"]:
            raise HTTPException(403, "Only the owner can share a key.")
        key = tidy_key(key)
        if key and cfg.base_url(provider) is None:
            raise HTTPException(400, "This service also needs its account ID in the .env file. Add it there and restart Swarmer first.")
        db.set_key(user["id"], provider, "" if shared else key)
        if user["admin"]:
            db.set_shared_key(provider, key if shared else "")
        return {"ok": True}

    @app.post("/api/keys/{provider}/test")
    async def test_key(provider: str, key: str = Body("", embed=True), user: dict = Depends(me)):
        """Tests the given key. An empty one tests the key this person has saved."""
        key_service(provider, user)
        key = tidy_key(key)
        if not cfg.needs_key(provider):
            key = ""
        else:
            key = key or db.get_keys(user["id"]).get(provider) or (cfg.shared_key(provider) if user["admin"] else "") or ""
            if not key:
                return {"ok": False, "message": "Paste a key first."}
        spot = ("test", user["id"])
        if too_many(spot, 20, 300):
            raise HTTPException(429, "Too many tests. Wait 5 minutes.")
        tries[spot].append(time.monotonic())
        ok, message = await pool.try_key(provider, key, user["id"])
        if ok:
            pool.resting.pop((pool.key_tag(key), provider), None)
        return {"ok": ok, "message": message}

    @app.get("/api/people")
    def people(user: dict = Depends(admin)):
        return db.all("SELECT id,name,admin FROM users ORDER BY name")

    @app.post("/api/people")
    def add_person(name: str = Body(), password: str = Body(), user: dict = Depends(admin)):
        name = check_name(name)
        try:
            db.add_user(name, check_new_password(password))
        except sqlite3.IntegrityError:
            raise HTTPException(400, "That name is taken.")
        return {"ok": True}

    @app.delete("/api/people/{person_id}")
    async def remove_person(person_id: int, user: dict = Depends(admin)):
        if person_id == user["id"]:
            raise HTTPException(400, "You can't remove yourself.")
        for job in list(boss.jobs.values()):
            if job.user["id"] == person_id and job.task:
                job.task.cancel()
        left = 0
        gone = db.folder / "files" / str(person_id)
        for p in list(gone.iterdir()) if gone.exists() else []:
            try:
                p.unlink()
            except OSError:  # open in another program, on Windows
                left += 1
        if gone.exists() and not left:
            gone.rmdir()
        db.run("DELETE FROM users WHERE id=?", person_id)
        return {"ok": True, "note": f"{left} of their files couldn't be deleted. They are in {gone}." if left else None}

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/{path:path}")
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        return FileResponse(ROOT / "static" / "index.html")

    return app
