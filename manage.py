"""Run the server and look after it.

  python manage.py keys         enter your API keys, one at a time
  python manage.py setup        make the first (owner) login
  python manage.py run          start the server
  python manage.py check        test your API keys and model names
  python manage.py password     set a new password for someone
"""
from __future__ import annotations

import asyncio
import getpass
import os
import sys
from pathlib import Path

from swarm.config import ROOT, Config, load_env
from swarm.db import DB

DATA = Path(os.environ.get("SWARM_DATA") or ROOT / "data")


def ask_password() -> str:
    while True:
        first = getpass.getpass("Choose a password (8+ characters, nothing shows as you type): ")
        if len(first) < 8:
            print("Too short.")
        elif first != getpass.getpass("Type it again: "):
            print("Those didn't match.")
        else:
            return first


KEYS = [  # (name in .env, what to call it, where to get it, how it usually starts)
    ("GOOGLE_API_KEY", "Google", "aistudio.google.com", ("AIza", "AQ.")),
    ("GROQ_API_KEY", "Groq", "console.groq.com", ("gsk_",)),
    ("OPENROUTER_API_KEY", "OpenRouter", "openrouter.ai", ("sk-or-",)),
    ("NVIDIA_API_KEY", "NVIDIA", "build.nvidia.com", ("nvapi-",)),
    ("CLOUDFLARE_API_KEY", "Cloudflare token", "dash.cloudflare.com, Workers AI", ()),
    ("CLOUDFLARE_ACCOUNT_ID", "Cloudflare Account ID (not a key)", "the same Cloudflare page", ()),
    ("ZAI_API_KEY", "Z.ai", "z.ai", ()),
    ("COHERE_API_KEY", "Cohere", "dashboard.cohere.com", ()),
    ("TAVILY_API_KEY", "Tavily, for full web search", "tavily.com", ("tvly-",)),
]


def keys():
    path = ROOT / ".env"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    have = {l.split("=", 1)[0].strip(): l.split("=", 1)[1].strip() for l in lines if "=" in l and not l.lstrip().startswith("#")}
    print("Paste each key and press Enter. Nothing shows as you paste, that's normal.")
    print("Press Enter on its own to skip one. They are saved only on this computer.\n")
    for name, label, where, starts in KEYS:
        while True:
            state = "already saved, Enter keeps it" if have.get(name) else f"from {where}"
            value = "".join(getpass.getpass(f"{label} ({state}): ").split()).strip("\"'")
            value = value.removeprefix(name + "=")
            if not value:
                break
            if starts and not value.startswith(starts):
                owner = next((l for _, l, _, s in KEYS if s and value.startswith(s)), None)
                print(f"   That looks like a {owner} key. Try again." if owner else
                      f"   {label} keys usually start with {starts[0]}, and this one doesn't.")
                if owner or input("   Use it anyway? (y/n) ").strip().lower() != "y":
                    continue
            have[name] = value
            print(f"   Saved, {len(value)} characters ending in ...{value[-4:]}")
            break
    done, out = set(), []
    for l in lines:
        name = l.split("=", 1)[0].strip()
        if "=" in l and not l.lstrip().startswith("#") and name in have:
            out.append(f"{name}={have[name]}")
            done.add(name)
        else:
            out.append(l)
    out += [f"{k}={v}" for k, v in have.items() if k not in done]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    if os.name != "nt":
        path.chmod(0o600)
    print(f"\nDone. {sum(bool(v) for v in have.values())} saved.")


def setup():
    db = DB(DATA)
    if db.one("SELECT 1 AS x FROM users WHERE admin=1"):
        print("The owner login already exists.")
        return
    name = input("Your name for signing in: ").strip()
    while len(name) < 2:
        name = input("Please type a name: ").strip()
    db.add_user(name, ask_password(), admin=True)
    print(f"Done. Sign in as {name}.")


def password():
    db = DB(DATA)
    user = db.one("SELECT * FROM users WHERE name=?", input("Whose password? ").strip())
    if not user:
        sys.exit("No one here has that name.")
    db.set_password(user["id"], ask_password())
    print("Changed. They need to sign in again.")


async def check():
    import httpx
    cfg = Config()
    print("Checking your keys and model names. This doesn't use up your free questions.\n")
    async with httpx.AsyncClient(timeout=20) as http:
        for name, p in cfg.providers.items():
            base, key = cfg.base_url(name), cfg.shared_key(name)
            label = p.get("label", name)
            if base is None or (cfg.needs_key(name) and not key):
                print(f"  -   {label}: no key in .env, skipped")
                continue
            try:
                r = await http.get(base + "/models", headers={"Authorization": f"Bearer {key}"} if key else {})
            except httpx.HTTPError:
                print(f"  !!  {label}: could not be reached" if key else f"  -   {label}: not running. It's optional")
                continue
            if r.status_code in (401, 403) or (r.status_code == 400 and "key" in r.text.lower()):
                print(f"  !!  {label}: the key was refused")
                continue
            try:
                have = {str(m.get("id", "")).removeprefix("models/") for m in r.json()["data"]}
            except (ValueError, KeyError, TypeError, AttributeError):
                print(f"  ??  {label}: reached, but it doesn't list its models, so names weren't checked")
                continue
            print(f"  OK  {label}")
            for m in cfg.models.values():
                if m["provider"] == name and m["id"] not in have and m["id"] + ":latest" not in have:
                    print(f"        missing: {m['id']}  (change or remove it in config/models.json)")
    print("\nMissing models are skipped while running, so one or two are fine.")


def run():
    import uvicorn
    from swarm.app import make_app
    db = DB(DATA)
    if not db.one("SELECT 1 AS x FROM users WHERE admin=1"):
        setup()
    host, port = os.environ.get("SWARM_HOST", "0.0.0.0"), int(os.environ.get("SWARM_PORT", "8080"))
    print(f"\n  On this computer:   http://localhost:{port}")
    print(f"  From your phone:    http://<this computer's address>:{port}\n")
    try:
        uvicorn.run(make_app(DATA), host=host, port=port, log_level="warning", server_header=False)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    load_env(ROOT / ".env")
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "check":
        asyncio.run(check())
    elif command in ("keys", "setup", "run", "password"):
        globals()[command]()
    else:
        print(__doc__)
