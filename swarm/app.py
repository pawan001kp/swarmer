"""The web server: logins, chats, live answers, files, settings."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import ROOT, Config, load_env
from .db import DB, SESSION_DAYS
from .export import MAKERS, TYPES, CantShow, title_of
from .orchestrator import Orchestrator
from .providers import Pool
from .tools import Tools

COOKIE = "swarm_session"
MAX_FILE = 8_000_000
FILE_TYPES = {".txt", ".md", ".csv", ".json", ".pdf", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sql", ".java",
              ".c", ".cpp", ".h", ".go", ".rs", ".sh", ".yaml", ".yml", ".xml", ".toml", ".ini", ".log", ".kt", ".php", ".rb"}


def make_app(data: Path | None = None, http=None) -> FastAPI:
    load_env(ROOT / ".env")
    cfg = Config()
    db = DB(Path(data or os.environ.get("SWARM_DATA") or ROOT / "data"))
    pool = Pool(cfg, db, http)
    tools = Tools()
    boss = Orchestrator(cfg, db, pool, tools)
    tries: dict = defaultdict(deque)

    @asynccontextmanager
    async def life(_):
        yield
        for job in list(boss.jobs.values()):
            if job.task:
                job.task.cancel()
        await pool.http.aclose()

    app = FastAPI(title="Swarm", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.boss, app.state.db = boss, db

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
        r.headers.setdefault("Cache-Control", "no-cache" if not request.url.path.startswith("/api") else "no-store")
        return r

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
        return password

    # signing in -------------------------------------------------------------
    @app.post("/api/login")
    def login(request: Request, response: Response, name: str = Body(), password: str = Body()):
        now = time.monotonic()
        spots = [("ip", request.client.host if request.client else "?"), ("name", name.lower()[:60])]
        for spot in spots:
            while tries[spot] and tries[spot][0] < now - 600:
                tries[spot].popleft()
        if len(tries[spots[0]]) >= 20 or len(tries[spots[1]]) >= 8:
            raise HTTPException(429, "Too many tries. Wait 10 minutes.")
        token = db.login(name.strip(), password[:200])
        if not token:
            for spot in spots:
                tries[spot].append(now)
            raise HTTPException(401, "That name or password isn't right.")
        tries.pop(spots[1], None)
        response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        db.logout(request.cookies.get(COOKIE) or "")
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    def whoami(user: dict = Depends(me)):
        return {"name": user["name"], "admin": bool(user["admin"])}

    @app.post("/api/password")
    def password(request: Request, old: str = Body(), new: str = Body(), user: dict = Depends(me)):
        if not db.login(user["name"], old[:200]):
            raise HTTPException(400, "Your current password isn't right.")
        db.set_password(user["id"], check_new_password(new), keep=request.cookies.get(COOKIE))
        return {"ok": True}

    # chats --------------------------------------------------------------------
    @app.get("/api/chats")
    def chats(user: dict = Depends(me)):
        return [{**c, "running": bool(boss.running(c["id"]))} for c in db.chats(user["id"])]

    @app.get("/api/chats/{chat_id}")
    def chat(chat_id: str, user: dict = Depends(me)):
        c = my_chat(chat_id, user)
        return {"id": c["id"], "title": c["title"], "mine": c["owner"] == user["id"],
                "private": bool(c["private"]), "members": db.members(chat_id),
                "messages": db.messages(chat_id), "running": bool(boss.running(chat_id))}

    @app.post("/api/ask")
    async def ask(text: str = Body(), mode: str = Body("auto"), chat_id: str | None = Body(None),
                  private: bool = Body(False), challenge: bool = Body(False), user: dict = Depends(me)):
        text = text.strip()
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
        if private:  # once private, always private: the earlier messages are sent along with each new one
            db.run("UPDATE chats SET private=1 WHERE id=?", chat_id)
        db.add_message(chat_id, "user", user["name"], text, {"mode": mode, "challenge": challenge})
        boss.start(chat_id, user, text, mode, challenge)
        return {"chat_id": chat_id}

    @app.post("/api/chats/{chat_id}/retry")
    async def retry(chat_id: str, user: dict = Depends(me)):
        my_chat(chat_id, user)
        if boss.running(chat_id):
            raise HTTPException(409, "This chat is still answering.")
        rows = db.messages(chat_id)
        if rows and rows[-1]["role"] == "assistant" and rows[-1]["detail"].get("failed"):
            db.run("DELETE FROM messages WHERE id=?", rows.pop()["id"])
        if not rows or rows[-1]["role"] != "user":
            raise HTTPException(400, "There's nothing to try again.")
        was = rows[-1]["detail"]
        boss.start(chat_id, user, rows[-1]["content"], was.get("mode", "auto"), bool(was.get("challenge")))
        return {"chat_id": chat_id}

    @app.get("/api/chats/{chat_id}/live")
    async def live(chat_id: str, start: int = 0, user: dict = Depends(me)):
        my_chat(chat_id, user)
        job = boss.jobs.get(chat_id)

        async def lines():
            if not job:
                yield json.dumps({"type": "gone"}) + "\n"
                return
            async for event in job.follow(start):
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
        title = " ".join(title.split())[:80]
        if not title:
            raise HTTPException(400, "Give the chat a name.")
        db.run("UPDATE chats SET title=? WHERE id=?", title, chat_id)
        return {"ok": True}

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
        return {"members": db.members(chat_id)}

    @app.get("/api/messages/{message_id}/download")
    def download(message_id: int, kind: str = "docx", user: dict = Depends(me)):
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
        name = re.sub(r"[^\w. ()-]", "_", Path((file.filename or "").replace("\\", "/")).name).strip(". ")[-100:]
        if not name or Path(name).suffix.lower() not in FILE_TYPES:
            raise HTTPException(400, "That file type can't be read. Use text, code, CSV or PDF.")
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
    @app.get("/api/status")
    def status(user: dict = Depends(me)):
        cfg.refresh()
        own = db.get_keys(user["id"])
        providers, models = [], []
        for name, p in cfg.providers.items():
            shared = bool(cfg.shared_key(name)) and cfg.base_url(name) is not None
            providers.append({"id": name, "label": p.get("label", name), "needs_key": cfg.needs_key(name),
                              "private": bool(p.get("private")), "owner_only": "${" in p["base_url"],
                              "mine": name in own, "shared": shared, "rpd": p.get("rpd")})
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

    @app.put("/api/keys/{provider}")
    def set_key(provider: str, key: str = Body(embed=True), user: dict = Depends(me)):
        if provider not in cfg.providers or not cfg.needs_key(provider):
            raise HTTPException(404, "Unknown service.")
        if "${" in cfg.providers[provider]["base_url"]:
            raise HTTPException(400, "This service can only be set up by the owner, in the .env file.")
        key = key.strip()
        if key and not re.fullmatch(r"[\x21-\x7e]{10,400}", key):
            raise HTTPException(400, "That doesn't look like an API key.")
        db.set_key(user["id"], provider, key)
        return {"ok": True}

    @app.get("/api/people")
    def people(user: dict = Depends(admin)):
        return db.all("SELECT id,name,admin FROM users ORDER BY name")

    @app.post("/api/people")
    def add_person(name: str = Body(), password: str = Body(), user: dict = Depends(admin)):
        name = " ".join(name.split())
        if not re.fullmatch(r"[\w .-]{2,30}", name):
            raise HTTPException(400, "Use a name of 2 to 30 letters or numbers.")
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
        db.run("DELETE FROM users WHERE id=?", person_id)
        gone = db.folder / "files" / str(person_id)
        if gone.exists():
            for p in gone.iterdir():
                p.unlink()
            gone.rmdir()
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/{path:path}")
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        return FileResponse(ROOT / "static" / "index.html")

    return app
