"""SQLite storage: people, their keys, chats, messages and usage counts."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .tools import clean as clean_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL,
  password TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS keys(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, provider TEXT NOT NULL, secret BLOB NOT NULL,
  PRIMARY KEY(user_id, provider));
CREATE TABLE IF NOT EXISTS chats(
  id TEXT PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', summarised_to INTEGER NOT NULL DEFAULT 0,
  private INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS members(
  chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY(chat_id, user_id));
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL, author TEXT NOT NULL, content TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id, id);
CREATE TABLE IF NOT EXISTS usage(
  day TEXT NOT NULL, key_tag TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  user_id INTEGER NOT NULL, shared INTEGER NOT NULL, calls INTEGER NOT NULL,
  PRIMARY KEY(day, key_tag, provider, model, user_id, shared));
-- Added in version 2. Version 1 databases get these tables when the server starts; nothing old is changed.
CREATE TABLE IF NOT EXISTS profiles(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, answers TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shared_keys(provider TEXT PRIMARY KEY, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS health(
  key_tag TEXT NOT NULL, model TEXT NOT NULL, success REAL NOT NULL, seconds REAL NOT NULL, updated REAL NOT NULL,
  PRIMARY KEY(key_tag, model));
-- Added in version 3: words sent and received, for the usage table. Counted here, so it costs no extra calls.
CREATE TABLE IF NOT EXISTS tokens(
  day TEXT NOT NULL, key_tag TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, user_id INTEGER NOT NULL,
  sent INTEGER NOT NULL, received INTEGER NOT NULL, PRIMARY KEY(day, key_tag, provider, model, user_id));
-- Which chats a person starred and which folder they keep them in. Everyone has their own, also for a shared chat.
CREATE TABLE IF NOT EXISTS marks(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  starred INTEGER NOT NULL DEFAULT 0, folder TEXT NOT NULL DEFAULT '', PRIMARY KEY(user_id, chat_id));
CREATE INDEX IF NOT EXISTS marks_chat ON marks(chat_id);
-- Added in version 4: keys for other programs, such as VS Code. Only a fingerprint of each is kept, like a password.
CREATE TABLE IF NOT EXISTS app_keys(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL,
  fingerprint TEXT UNIQUE NOT NULL, ending TEXT NOT NULL, created REAL NOT NULL, used REAL);
-- Skills that a person switched off.
CREATE TABLE IF NOT EXISTS skills_off(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, PRIMARY KEY(user_id, name));
-- The number of a removed person is never given to someone new, who would inherit their files and usage.
CREATE TABLE IF NOT EXISTS removed(user_id INTEGER PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS remember_removed AFTER DELETE ON users BEGIN INSERT OR IGNORE INTO removed VALUES(old.id); END;
"""
NEXT_ID = ("(SELECT 1 + MAX((SELECT COALESCE(MAX(id),0) FROM users), (SELECT COALESCE(MAX(user_id),0) FROM removed), "
           "(SELECT COALESCE(MAX(user_id),0) FROM usage)))")
VERSION = 4
SESSION_DAYS = 30
MAX_FOLDERS = 30


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def check_password(password: str, stored: str) -> bool:
    salt, digest = (base64.b64decode(x) for x in stored.split("$"))
    return hmac.compare_digest(digest, hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1))


_DUMMY = hash_password("no such person")


class DB:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            self.folder.chmod(0o700)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(self.folder / "swarm.db", check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")  # fewer disk writes; a power cut can lose the last moment, not the file
        self.con.executescript(SCHEMA)
        self.con.execute(f"PRAGMA user_version={VERSION}")
        self.fernet = Fernet(self._secret())

    def _secret(self) -> bytes:
        path = self.folder / "secret.key"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        return path.read_bytes()

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        with self.lock, self.con:
            return self.con.execute(sql, args)

    def all(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args)]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    # people -------------------------------------------------------------
    def add_user(self, name: str, password: str, admin: bool = False) -> int:
        return self.run(f"INSERT INTO users(id,name,password,admin,created) VALUES({NEXT_ID},?,?,?,?)",
                        name, hash_password(password), int(admin), time.time()).lastrowid

    def has_owner(self) -> bool:
        return bool(self.one("SELECT 1 AS x FROM users WHERE admin=1"))

    def add_owner(self, name: str, password: str) -> int | None:
        """The first owner, or None if there is one already. A single statement, so two requests can't both win."""
        cur = self.run(f"INSERT INTO users(id,name,password,admin,created) SELECT {NEXT_ID},?,?,1,? "
                       "WHERE NOT EXISTS (SELECT 1 FROM users WHERE admin=1)", name, hash_password(password), time.time())
        return cur.lastrowid if cur.rowcount == 1 else None

    def set_password(self, user_id: int, password: str, keep: str | None = None) -> None:
        self.run("UPDATE users SET password=? WHERE id=?", hash_password(password), user_id)
        self.run("DELETE FROM sessions WHERE user_id=? AND token IS NOT ?", user_id, self._tag(keep) if keep else None)

    def login(self, name: str, password: str) -> str | None:
        user = self.one("SELECT * FROM users WHERE name=?", name)
        # Always do the hashing work, so timing doesn't reveal which names exist.
        good = check_password(password, user["password"] if user else _DUMMY)
        if not user or not good:
            return None
        return self.new_session(user["id"])

    def new_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        self.run("DELETE FROM sessions WHERE expires<?", time.time())
        self.run("INSERT INTO sessions VALUES(?,?,?)", self._tag(token), user_id, time.time() + SESSION_DAYS * 86400)
        return token

    @staticmethod
    def _tag(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def session_user(self, token: str | None) -> dict | None:
        if not token:
            return None
        return self.one("SELECT u.id,u.name,u.admin FROM sessions s JOIN users u ON u.id=s.user_id "
                        "WHERE s.token=? AND s.expires>?", self._tag(token), time.time())

    def logout(self, token: str) -> None:
        self.run("DELETE FROM sessions WHERE token=?", self._tag(token))

    # what each person answered in the welcome questions ---------------------
    def profile(self, user_id: int) -> dict | None:
        """Their answers, or None if they haven't finished or skipped the questions yet."""
        row = self.one("SELECT answers FROM profiles WHERE user_id=?", user_id)
        return json.loads(row["answers"]) if row else None

    def set_profile(self, user_id: int, answers: dict) -> None:
        self.run("INSERT OR REPLACE INTO profiles VALUES(?,?,?)", user_id, json.dumps(answers), time.time())

    # API keys, encrypted -----------------------------------------------------
    def set_key(self, user_id: int, provider: str, secret: str) -> None:
        if secret:
            self.run("INSERT OR REPLACE INTO keys VALUES(?,?,?)", user_id, provider, self.fernet.encrypt(secret.encode()))
        else:
            self.run("DELETE FROM keys WHERE user_id=? AND provider=?", user_id, provider)

    def get_keys(self, user_id: int) -> dict[str, str]:
        return self._open(self.all("SELECT provider,secret FROM keys WHERE user_id=?", user_id))

    def set_shared_key(self, provider: str, secret: str) -> None:
        if secret:
            self.run("INSERT OR REPLACE INTO shared_keys VALUES(?,?)", provider, self.fernet.encrypt(secret.encode()))
        else:
            self.run("DELETE FROM shared_keys WHERE provider=?", provider)

    def shared_keys(self) -> dict[str, str]:
        """Keys the owner saved for everyone. They work like the ones in .env."""
        return self._open(self.all("SELECT provider,secret FROM shared_keys"))

    def _open(self, rows: list[dict]) -> dict[str, str]:
        found = {}
        for row in rows:
            try:
                found[row["provider"]] = self.fernet.decrypt(row["secret"]).decode()
            except InvalidToken:
                pass  # secret.key was replaced; the key has to be entered again
        return found

    # chats ----------------------------------------------------------------
    def new_chat(self, owner: int, title: str) -> str:
        chat_id = secrets.token_urlsafe(12)
        self.run("INSERT INTO chats(id,owner,title,updated) VALUES(?,?,?,?)", chat_id, owner, title, time.time())
        return chat_id

    def chats(self, user_id: int) -> list[dict]:
        return self.all(
            "SELECT c.id,c.title,c.updated,c.private,c.owner=? AS mine,u.name AS owner_name,"
            "(SELECT COUNT(*) FROM members m WHERE m.chat_id=c.id) AS shared,"
            "COALESCE(k.starred,0) AS starred,COALESCE(k.folder,'') AS folder "
            "FROM chats c JOIN users u ON u.id=c.owner LEFT JOIN marks k ON k.chat_id=c.id AND k.user_id=? "
            "WHERE c.owner=? OR c.id IN (SELECT chat_id FROM members WHERE user_id=?) ORDER BY c.updated DESC",
            user_id, user_id, user_id, user_id)

    def mark(self, chat_id: str, user_id: int, starred: bool | None = None, folder: str | None = None) -> dict | None:
        """Star a chat or put it in a folder, for this person only. None when they have too many folders already."""
        with self.lock:
            now = self.one("SELECT starred,folder FROM marks WHERE user_id=? AND chat_id=?", user_id, chat_id) or {"starred": 0, "folder": ""}
            if starred is not None:
                now["starred"] = int(starred)
            if folder is not None:
                others = {c["folder"] for c in self.chats(user_id) if c["folder"] and c["id"] != chat_id}
                # "college" goes into the folder "College" instead of beside it.
                folder = next((name for name in others if name.casefold() == folder.casefold()), folder)
                if folder and folder not in others and len(others) >= MAX_FOLDERS:
                    return None
                now["folder"] = folder
            if now["starred"] or now["folder"]:
                self.run("INSERT OR REPLACE INTO marks(user_id,chat_id,starred,folder) VALUES(?,?,?,?)",
                         user_id, chat_id, now["starred"], now["folder"])
            else:
                self.run("DELETE FROM marks WHERE user_id=? AND chat_id=?", user_id, chat_id)
        return {"starred": bool(now["starred"]), "folder": now["folder"]}

    def search(self, user_id: int, words: str, limit: int = 30) -> list[dict]:
        """Chats this person may read with these words in the name or in a message. `found` is the latest such message."""
        like = "%" + re.sub(r"([\\%_])", r"\\\1", words) + "%"
        return self.all(
            "SELECT c.id,c.title,(SELECT m.content FROM messages m WHERE m.chat_id=c.id AND m.content LIKE ? ESCAPE '\\' "
            "ORDER BY m.id DESC LIMIT 1) AS found FROM chats c "
            "WHERE (c.owner=? OR c.id IN (SELECT chat_id FROM members WHERE user_id=?)) "
            "AND (c.title LIKE ? ESCAPE '\\' OR found IS NOT NULL) ORDER BY c.updated DESC LIMIT ?",
            like, user_id, user_id, like, limit)

    def chat(self, chat_id: str, user_id: int) -> dict | None:
        """The chat, only if this person owns it or it is shared with them."""
        return self.one("SELECT * FROM chats WHERE id=? AND (owner=? OR id IN "
                        "(SELECT chat_id FROM members WHERE user_id=?))", chat_id, user_id, user_id)

    def members(self, chat_id: str) -> list[str]:
        return [r["name"] for r in self.all("SELECT u.name FROM members m JOIN users u ON u.id=m.user_id "
                                            "WHERE m.chat_id=? ORDER BY u.name", chat_id)]

    def add_message(self, chat_id: str, role: str, author: str, content: str, detail: dict | None = None) -> int:
        now = time.time()
        cur = self.run("INSERT INTO messages(chat_id,role,author,content,detail,created) VALUES(?,?,?,?,?,?)",
                       chat_id, role, author, clean_text(content), json.dumps(detail or {}), now)
        self.run("UPDATE chats SET updated=? WHERE id=?", now, chat_id)
        return cur.lastrowid

    def messages(self, chat_id: str, after: int = 0) -> list[dict]:
        rows = self.all("SELECT id,role,author,content,detail,created FROM messages WHERE chat_id=? AND id>? ORDER BY id",
                        chat_id, after)
        for r in rows:
            r["detail"] = json.loads(r["detail"])
        return rows

    # usage ----------------------------------------------------------------
    def count_call(self, day: str, key_tag: str, provider: str, model: str, user_id: int, shared: bool) -> None:
        self.run("INSERT INTO usage VALUES(?,?,?,?,?,?,1) ON CONFLICT DO UPDATE SET calls=calls+1",
                 day, key_tag, provider, model, user_id, int(shared))

    # keys for other programs ------------------------------------------------
    def new_app_key(self, user_id: int, name: str) -> str:
        """The key itself is returned this one time and not stored."""
        key = "swk-" + secrets.token_urlsafe(32)
        self.run("INSERT INTO app_keys(user_id,name,fingerprint,ending,created) VALUES(?,?,?,?,?)", user_id, name,
                 hashlib.sha256(key.encode()).hexdigest(), key[-4:], time.time())
        return key

    def app_keys(self, user_id: int) -> list[dict]:
        return [dict(r) for r in self.all("SELECT id,name,ending,created,used FROM app_keys WHERE user_id=? ORDER BY id", user_id)]

    def app_user(self, key: str) -> dict | None:
        row = self.one("SELECT u.id,u.name,u.admin,k.id AS key_id,k.used FROM app_keys k JOIN users u ON u.id=k.user_id "
                       "WHERE k.fingerprint=?", hashlib.sha256(key.encode("utf-8", "replace")).hexdigest())
        if not row:
            return None
        if not row["used"] or row["used"] < time.time() - 60:  # once a minute is enough, and spares the disk
            self.run("UPDATE app_keys SET used=? WHERE id=?", time.time(), row["key_id"])
        return {"id": row["id"], "name": row["name"], "admin": bool(row["admin"])}

    def remove_app_key(self, user_id: int, key_id: int) -> bool:
        known = self.one("SELECT 1 AS x FROM app_keys WHERE id=? AND user_id=?", key_id, user_id)
        self.run("DELETE FROM app_keys WHERE id=? AND user_id=?", key_id, user_id)
        return bool(known)

    def skills_off(self, user_id: int) -> set[str]:
        return {r["name"] for r in self.all("SELECT name FROM skills_off WHERE user_id=?", user_id)}

    def switch_skill(self, user_id: int, name: str, on: bool) -> None:
        self.run("DELETE FROM skills_off WHERE user_id=? AND name=?" if on else "INSERT OR IGNORE INTO skills_off VALUES(?,?)", user_id, name)

    def count_tokens(self, day: str, key_tag: str, provider: str, model: str, user_id: int, sent: int, received: int) -> None:
        self.run("INSERT INTO tokens VALUES(?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET sent=sent+excluded.sent, "
                 "received=received+excluded.received", day, key_tag, provider, model, user_id, sent, received)

    def token_count(self, day: str, key_tag: str, provider: str, model: str) -> tuple[int, int]:
        row = self.one("SELECT COALESCE(SUM(sent),0) AS s, COALESCE(SUM(received),0) AS r FROM tokens "
                       "WHERE day=? AND key_tag=? AND provider=? AND model=?", day, key_tag, provider, model)
        return row["s"], row["r"]

    def week(self, user_id: int, days: list[str]) -> list[dict]:
        """What this person used on each of these days, over all services."""
        marks = ",".join("?" * len(days))
        calls = {r["day"]: r["n"] for r in self.all(f"SELECT day, SUM(calls) AS n FROM usage WHERE user_id=? AND day IN ({marks}) GROUP BY day", user_id, *days)}
        words = {r["day"]: r["n"] for r in self.all(f"SELECT day, SUM(sent+received) AS n FROM tokens WHERE user_id=? AND day IN ({marks}) GROUP BY day", user_id, *days)}
        return [{"day": d, "calls": calls.get(d, 0), "tokens": words.get(d, 0)} for d in days]

    def calls(self, day: str, key_tag: str, provider: str, model: str | None = None) -> int:
        sql = "SELECT COALESCE(SUM(calls),0) AS n FROM usage WHERE day=? AND key_tag=? AND provider=?"
        args = [day, key_tag, provider]
        if model:
            sql, args = sql + " AND model=?", args + [model]
        return self.one(sql, *args)["n"]

    def shared_calls(self, day: str, user_id: int, provider: str) -> int:
        """Calls this person made today with the server owner's key for one provider."""
        return self.one("SELECT COALESCE(SUM(calls),0) AS n FROM usage WHERE day=? AND user_id=? AND provider=? "
                        "AND shared=1", day, user_id, provider)["n"]

    # how well each model has worked lately -----------------------------------
    def set_health(self, key_tag: str, model: str, success: float, seconds: float) -> None:
        self.run("INSERT OR REPLACE INTO health VALUES(?,?,?,?,?)", key_tag, model, success, seconds, time.time())

    def health(self) -> list[dict]:
        self.run("DELETE FROM health WHERE updated<?", time.time() - 86400)
        return self.all("SELECT * FROM health")
