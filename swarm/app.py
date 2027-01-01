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
from .config import ROOT, Config, load_env
from .db import DB, MAX_FOLDERS, SESSION_DAYS
from .orchestrator import Orchestrator, wrote
from .providers import Pool, looks_like_key
from .server_info import ServerInfo
from .tools import Tools
from .tools import clean as clean_text

# Some Windows computers have .js registered as plain text, and browsers refuse to run that.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

COOKIE = "swarm_session"
MAX_FILE = 8_000_000
MAX_JSON = 1_000_000
MAX_STRANGER = 20_000  # before signing in there are only names, passwords and codes to send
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


class BodyLimit:
    """Refuses large requests before they are read into memory or written to disk."""

    def __init__(self, app, db: DB):
        self.app, self.db = app, db

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        if not self.db.session_user(request.cookies.get(COOKIE)):
            most = MAX_STRANGER
        else:
            most = MAX_FILE + 100_000 if scope["path"] == "/api/files" else MAX_JSON
        refusal = JSONResponse({"detail": "Please sign in."}, 401) if most == MAX_STRANGER else \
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
        if scope["type"] == "http" and scope["path"].endswith("/live"):
            return await self.app(scope, receive, send)
        await super().__call__(scope, receive, send)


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
    pool = Pool(cfg, db, http)
    tools = Tools()
    boss = Orchestrator(cfg, db, pool, tools)
    tries: dict = defaultdict(deque)
    counting = threading.Lock()

    @asynccontextmanager
    async def life(_):
        yield
        tasks = [job.task for job in boss.jobs.values() if job.task and not job.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=5)  # so they can save what they have
        await pool.http.aclose()

    app = FastAPI(title="Swarmer", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.boss, app.state.db = boss, db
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
        if request.method not in ("GET", "HEAD") and request.headers.get("x-swarm") != "1":
            return JSONResponse({"detail": "Request refused."}, 403)
        r = await call_next(request)
        r.headers["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                                "connect-src 'self'; font-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; "
                                                "frame-ancestors 'none'")
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/static/fonts/") and r.status_code in (200, 206, 304):
            r.headers["Cache-Control"] = "public, max-age=2592000"  # 30 days: a font never changes under the same name
        r.headers.setdefault("Cache-Control", "no-cache" if not request.url.path.startswith("/api") else "no-store")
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
