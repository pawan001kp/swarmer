"""Does what a new person does: copies Swarmer to a folder with a space in its name, starts it with the real start
script, opens the page, makes the owner account, stops and starts again. Runs on Windows, Mac and Linux.

  python .github/start_check.py

Needs only Python and an internet connection for the install. It uses port 8080 and a few after it.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))


def fresh_copy(where: Path) -> Path:
    shutil.copytree(REPO, where, ignore=shutil.ignore_patterns("venv", "data", ".env", ".git", "__pycache__", ".pytest_cache"))
    return where


class Start:
    """One run of the start script, with everything it prints kept in a file."""

    def __init__(self, folder: Path, *args, **env):
        script = ["cmd", "/c", "start.bat"] if WINDOWS else [str(folder / "start.sh")]
        self.out = folder.parent / f"output-{time.monotonic_ns()}.txt"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("SWARM_") and not k.endswith("_API_KEY")}
        # Off Windows, start from another folder, to prove the script finds its own.
        self.process = subprocess.Popen(script + ["--no-browser", *args], cwd=folder if WINDOWS else folder.parent,
                                        stdin=subprocess.DEVNULL, stdout=open(self.out, "wb"), stderr=subprocess.STDOUT,
                                        env={**clean, "PYTHONUNBUFFERED": "1", **env})

    def said(self) -> str:
        return self.out.read_text(encoding="utf-8", errors="replace")

    def wait_for(self, text: str, seconds: float) -> None:
        end = time.monotonic() + seconds
        while text not in self.said():
            if self.process.poll() is not None or time.monotonic() > end:
                self.stop()
                sys.exit(f"FAILED: never said {text!r}. It said:\n{self.said()}")
            time.sleep(0.1)

    def stop(self) -> None:
        if self.process.poll() is None:
            if WINDOWS:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True)
            else:
                self.process.send_signal(signal.SIGINT)
            self.process.wait(20)


def call(url: str, data: dict | None = None):
    body = json.dumps(data).encode() if data else None
    with web.open(urllib.request.Request(url, body, {"x-swarm": "1", "content-type": "application/json"}), timeout=10) as r:
        text = r.read().decode()
    return json.loads(text) if "json" in r.headers["content-type"] else text


def check(what: str, ok) -> None:
    print(("ok      " if ok else "FAILED  ") + what, flush=True)
    if not ok:
        sys.exit(1)


def main(top: Path) -> None:
    folder = fresh_copy(top / "My Swarmer (new) & co")
    home = "http://localhost:8080"

    offline = Start(folder, PIP_INDEX_URL="http://127.0.0.1:9/simple", PIP_CONFIG_FILE=os.devnull)
    offline.process.wait(300)
    check("without internet it says so and stops", offline.process.returncode and "internet connection" in offline.said())

    began = time.monotonic()
    first = Start(folder)
    first.wait_for("Swarmer is running", 600)
    try:
        check(f"first start, in {time.monotonic() - began:.0f} seconds", "http://localhost:8080" in first.said())
        check("the page opens", "<!doctype html>" in call(home).lower())
        check("it asks for an owner", call(home + "/api/setup") == {"needed": True, "code_required": False})
        check("the setup code is on the screen", "setup code:" in first.said())
        call(home + "/api/setup", {"name": "Owner", "password": "only-for-this-test"})
        check("the owner is signed in", call(home + "/api/me")["admin"])
        python = folder / "venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
        with open(REPO / ".github" / "pdf_check.py", "rb") as script:
            pdf = subprocess.run([str(python), "-"], cwd=folder, stdin=script, capture_output=True, text=True)
        check("a PDF is read in its own process" + (pdf.stderr and "\n" + pdf.stderr), pdf.returncode == 0)
        again = Start(folder)
        check("starting twice is noticed", again.process.wait(60) == 0 and "already running" in again.said())
    finally:
        first.stop()

    began = time.monotonic()
    second = Start(folder)
    second.wait_for("Swarmer is running", 60)
    try:
        check(f"second start, in {time.monotonic() - began:.1f} seconds", "Installing" not in second.said())
        check("the owner is still there", not call(home + "/api/setup")["needed"] and "setup code" not in second.said())
    finally:
        second.stop()

    with socket.socket() as other:
        if not WINDOWS:  # the port was used a moment ago
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", 8080))
        other.listen()
        moved = Start(folder)
        try:
            moved.wait_for("Swarmer is running", 60)
            check("a busy port is noticed and the next one used", "http://localhost:8081" in moved.said())
            check("the page opens there", "<!doctype html>" in call("http://localhost:8081").lower())
        finally:
            moved.stop()
        asked = Start(folder, "--port", "8080")
        check("a busy port that was asked for stops with advice",
              asked.process.wait(60) and "choose another port" in asked.said())
    print("Everything works.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        main(Path(t))
