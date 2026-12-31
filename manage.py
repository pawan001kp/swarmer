"""Run the server and look after it. Most people only need start.bat or start.sh, which end up here.

  python manage.py run          start the server
  python manage.py check        test your API keys and model names
  python manage.py password     set a new password for someone who forgot theirs

These two can also be done in the browser:

  python manage.py setup        make the first (owner) account
  python manage.py keys         save API keys in the .env file

Use the Python inside the venv folder: venv/bin/python, or venv\\Scripts\\python on Windows.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import ipaddress
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

try:
    from swarm.config import ROOT, Config, ConfigError, load_env
    from swarm.db import DB
except ModuleNotFoundError as e:
    if (e.name or "").startswith("swarm"):
        raise
    sys.exit(f"{e.name} is not installed for this Python. Start Swarm with start.bat, start.sh or start.command, "
             "which install it, or use the Python inside the venv folder.")


def data_folder() -> Path:
    return Path(os.environ.get("SWARM_DATA") or ROOT / "data")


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
    print("You can also add keys in the browser, under Settings. This saves them in the .env file on this computer.")
    print("Paste each key and press Enter. Nothing shows as you paste, that's normal. Press Enter on its own to skip one.\n")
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
    print(f"\nDone. {sum(bool(v) for v in have.values())} saved. If Swarm is running, restart it to use them.")


def setup():
    db = DB(data_folder())
    if db.one("SELECT 1 AS x FROM users WHERE admin=1"):
        print("The owner login already exists.")
        return
    name = " ".join(input("Your name for signing in: ").split())
    while len(name) < 2:
        name = " ".join(input("Please type a name: ").split())
    if db.add_owner(name, ask_password()) is None:
        sys.exit("Someone just made the owner's account in the browser. Sign in there.")
    print(f"Done. Sign in as {name}.")


def password():
    db = DB(data_folder())
    user = db.one("SELECT * FROM users WHERE name=?", input("Whose password? ").strip())
    if not user:
        sys.exit("No one here has that name.")
    db.set_password(user["id"], ask_password())
    print("Changed. They need to sign in again.")


async def check():
    from swarm.providers import Pool
    cfg, db = Config(), DB(data_folder())
    cfg.saved_keys = db.shared_keys
    owner = db.one("SELECT id FROM users WHERE admin=1")
    own = db.get_keys(owner["id"]) if owner else {}
    pool = Pool(cfg, db)
    print("Checking your keys and model names. For some services this uses one free question.\n")
    for name, p in cfg.providers.items():
        key, label = own.get(name) or cfg.shared_key(name) or "", p.get("label", name)
        if cfg.needs_key(name) and not key:
            print(f"  -   {label}: no key yet, skipped")
            continue
        ok, message = await pool.try_key(name, key, owner["id"] if owner else 0)
        if not ok and not key:
            print(f"  -   {message} It's optional.")
            continue
        print(f"  {'OK' if ok else '!!'}  " + (message if label in message else f"{label}: {message}"))
        if ok:
            for wrong in await missing_ids(cfg, pool, name, key):
                print(f"        missing: {wrong}  (change or remove it in config/models.json)")
    await pool.http.aclose()
    print("\nMissing models are skipped while running, so one or two are fine.")


async def missing_ids(cfg: Config, pool, provider: str, key: str) -> list[str]:
    """Exact ids in models.json that the service doesn't list. Empty when it has no list."""
    import httpx
    try:
        r = await pool.http.get(cfg.base_url(provider) + "/models", timeout=20,
                                headers={"Authorization": f"Bearer {key}"} if key else {})
        have = {str(m["id"]).removeprefix("models/").removesuffix(":latest") for m in r.json()["data"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return []
    return [m["id"] for m in cfg.models.values()
            if m["provider"] == provider and m["id"].removesuffix(":latest") not in have]


# running the server ----------------------------------------------------------
def port_busy(port: int, host: str) -> bool:
    # Something may listen on only one of these, and then the browser would open that instead.
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(0.3)
                if s.connect_ex((address, port)) == 0:
                    return True
        except OSError:
            pass  # no IPv6 here
    try:
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name != "nt":  # on Windows this option would let two programs share a port
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
    except PermissionError:
        if port < 1024:
            sys.exit(f"Port {port} is reserved for the system. Use a number from 1024 to 65535, for example --port 8080")
        return True  # Windows keeps some higher ports for itself
    except socket.gaierror:
        sys.exit(f"SWARM_HOST is {host}, which is not an address of this computer. Remove it to use the normal setting.")
    except OSError:
        return True
    return False


def is_swarm(port: int) -> bool:
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(f"http://127.0.0.1:{port}/api/setup", timeout=2) as r:
            return "needed" in json.load(r)
    except (OSError, ValueError, TypeError):
        return False


def choose_port(wanted: str | None, host: str) -> int | None:
    """The port to use, or None when Swarm is already running on it."""
    try:
        port = int(wanted or 8080)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        sys.exit(f"{wanted} is not a port. Use a number from 1024 to 65535, for example 8080.")
    if not port_busy(port, host):
        return port
    if is_swarm(port):
        print(f"\n  Swarm is already running:  http://localhost:{port}")
        print("  To run a second copy as well, start it with --port and another number.\n")
        return None
    free = next((p for p in range(port + 1, min(port + 50, 65536)) if not port_busy(p, host)), None)
    if wanted or not free:  # this port was asked for, so don't quietly move
        sys.exit(f"Another program is using port {port}. Close it, or choose another port with --port"
                 + (f" {free}, which is free," if free else "") + " or SWARM_PORT in the .env file.")
    print(f"\n  Another program is using port {port}, so Swarm is using {free} this time.")
    print("  To always use the same one, put a line like SWARM_PORT=8090 in a file called .env in this folder.")
    return free


def address_towards(target: str) -> str | None:
    """This computer's own address on the way to `target`. Nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 9))
            address = s.getsockname()[0]
        return None if address.startswith(("127.", "0.")) else address
    except OSError:
        return None


def show_addresses(host: str, port: int, code: str | None) -> None:
    print("\n  Swarm is running. Open it here:\n")
    print(f"    On this computer:    http://localhost:{port}")
    if os.environ.get("SWARM_DOCKER"):  # in a container, the addresses seen here mean nothing outside
        print("    On another device:   http://<this computer's address>:<the port in compose.yaml>")
    elif host in ("127.0.0.1", "localhost", "::1"):
        print("    Other devices can't reach it, because SWARM_HOST is set to this computer only.")
    else:
        home = address_towards("192.0.2.1") if host in ("0.0.0.0", "::") else host
        tail = address_towards("100.100.100.100")
        if home:
            print(f"    On the same Wi-Fi:   http://{home}:{port}")
            if ipaddress.ip_address(home).is_global:
                print("\n  Careful: that address can be reached from the whole internet, and the connection is not encrypted.")
                print("  Set SWARM_HOST=127.0.0.1 in .env and read SECURITY.md first.")
        if tail and tail != home and ipaddress.ip_address(tail) in ipaddress.ip_network("100.64.0.0/10"):
            print(f"    Through Tailscale:   http://{tail}:{port}")
    if code:
        print("\n  Nobody has an account yet. The page asks you to make the first one, the owner's.")
        when = "It" if os.environ.get("SWARM_DOCKER") else "If you do that from another device, it"
        print(f"  {when} needs this setup code:  {code}")
    if sys.stdout.isatty():
        print("\n  Leave this running while you use Swarm. To stop it, press Ctrl + C.")
    print(flush=True)


def open_browser(url: str) -> None:
    # Over SSH or without a desktop, this could open a text browser on top of the server's messages.
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return
    try:
        webbrowser.open(url)
    except Exception:  # the address is on the screen anyway
        pass


def run(port: str | None = None, browser: bool = True) -> None:
    import uvicorn
    from swarm.app import make_app
    host = os.environ.get("SWARM_HOST") or "0.0.0.0"
    use = choose_port(port or os.environ.get("SWARM_PORT"), host)
    if use is None:
        if browser:
            open_browser(f"http://localhost:{port or os.environ.get('SWARM_PORT') or 8080}")
        return
    app = make_app(data_folder())

    class Server(uvicorn.Server):
        async def shutdown(self, sockets=None):
            # Stop unfinished answers first. They save what they have, and the pages following them let go,
            # which the server would otherwise wait for.
            tasks = [job.task for job in app.state.boss.jobs.values() if job.task and not job.task.done()]
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.wait(tasks, timeout=2)
            await super().shutdown(sockets)

    server = Server(uvicorn.Config(app, host=host, port=use, log_level="warning", server_header=False,
                                   timeout_graceful_shutdown=3))

    def when_ready():
        while not server.started:
            time.sleep(0.05)
        show_addresses(host, use, getattr(app.state, "setup_code", None))
        if browser:
            open_browser(f"http://localhost:{use}")

    threading.Thread(target=when_ready, daemon=True).start()
    server.run()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     usage="manage.py run | check | password | setup | keys")
    parser.add_argument("command", choices=("run", "check", "password", "setup", "keys"), nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--port", help="with run: the port to use, normally 8080")
    parser.add_argument("--no-browser", action="store_true", help="with run: don't open the browser")
    args = parser.parse_args()
    load_env(ROOT / ".env")
    if args.command == "run":
        run(args.port, not args.no_browser)
    elif args.command == "check":
        asyncio.run(check())
    elif args.command:
        globals()[args.command]()
    else:
        parser.print_help()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n  Stopped.")
    except ConfigError as e:
        sys.exit(f"{e}\n\nFix config/models.json, then start again.")
    except PermissionError as e:
        sys.exit(f"Swarm is not allowed to use {e.filename or data_folder()}. Move the Swarm folder somewhere you own, "
                 "such as your home folder.")
