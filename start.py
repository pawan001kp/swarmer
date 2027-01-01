"""Installs what Swarmer needs the first time, then starts it. start.bat, start.sh and start.command all run this file.

  python start.py                   install if needed, start, open the browser
  python start.py --port 9000       use another port
  python start.py --no-browser      don't open the browser
  python start.py --install-only    install and stop there

It uses only what comes with Python, because nothing else is installed yet.
Everything goes into the venv folder next to this file. Delete that folder to undo it.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / "venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
WANTED = HERE / "requirements.txt"
INSTALLED = VENV / "installed.txt"  # a copy of requirements.txt, written after a complete install
LOG = VENV / "install.log"
OFFLINE = ("Failed to establish a new connection", "NameResolutionError", "Temporary failure in name resolution",
           "getaddrinfo failed", "nodename nor servname", "Network is unreachable", "ConnectTimeout", "ReadTimeout",
           "Connection refused", "ProxyError", "Read timed out")


def works():
    """False when the venv is missing, half made, or points at a Python that was removed or upgraded."""
    try:
        return subprocess.run([str(PYTHON), "-c", "import pip"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


def make_venv():
    if VENV.exists():
        try:
            shutil.rmtree(VENV)
        except OSError as e:
            sys.exit(f"The old venv folder could not be removed ({e}).\nStop Swarmer if it is running, then try again.")
    print("Setting up Python for Swarmer...", flush=True)
    made = subprocess.run([sys.executable, "-m", "venv", str(VENV)], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, universal_newlines=True, errors="replace")
    if made.returncode == 0:
        return
    shutil.rmtree(VENV, ignore_errors=True)
    if "ensurepip" in made.stdout and shutil.which("apt"):
        sys.exit("One part of Python is missing. Run this, then start Swarmer again:\n\n"
                 f"  sudo apt install python{sys.version_info[0]}.{sys.version_info[1]}-venv\n")
    sys.exit(f"{made.stdout.strip()}\n\nPython could not make the folder {VENV}. The reason is above.")


def install():
    print("Installing. This takes a minute or two and is only needed once.", flush=True)
    with open(LOG, "w", encoding="utf-8") as log:
        pip = subprocess.Popen([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                                "--retries", "2", "--timeout", "20", "-r", str(WANTED)],
                               stdout=log, stderr=subprocess.STDOUT)
        try:
            while pip.poll() is None:  # dots, so it doesn't look stuck
                print(".", end="", flush=True)
                time.sleep(1)
        except KeyboardInterrupt:
            pip.wait()
            raise
    print(flush=True)
    if pip.returncode == 0:
        shutil.copyfile(WANTED, INSTALLED)
        return
    said = LOG.read_text(encoding="utf-8", errors="replace")
    if any(sign in said for sign in OFFLINE):
        sys.exit("Swarmer could not download what it needs. Check your internet connection, then start it again.\n"
                 f"If a proxy or firewall is in the way, the details are in {LOG}")
    if "CERTIFICATE_VERIFY_FAILED" in said:
        sys.exit("The download was refused because the connection isn't trusted. A work or school network, an antivirus "
                 f"program or a wrong clock can cause this. Try another network. The details are in {LOG}")
    if "No space left" in said:
        sys.exit("The disk is full. Free about 300 MB, then start Swarmer again.")
    print("\n".join(said.splitlines()[-15:]))
    sys.exit(f"\nThe install didn't finish. The last lines are above and the rest is in {LOG}\n"
             f"This is Python {sys.version.split()[0]}. If it is very new, some packages may not support it yet: "
             "install the version before it from python.org, delete the venv folder and start Swarmer again.")


def run(command):
    if os.name != "nt":
        os.execv(command[0], command)
    child = subprocess.Popen(command)
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:  # Ctrl+C reaches the server too, so let it finish closing
            pass


def main():
    if sys.version_info < (3, 10):
        sys.exit(f"Swarmer needs Python 3.10 or newer, and this is {sys.version.split()[0]}. Get it from python.org/downloads")
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    os.chdir(HERE)
    if not works():
        make_venv()
    if not INSTALLED.exists() or INSTALLED.read_bytes() != WANTED.read_bytes():
        install()
    if "--install-only" in args:
        print("Installed.")
        return 0
    return run([str(PYTHON), "manage.py", "run"] + args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Start it again to carry on.")
