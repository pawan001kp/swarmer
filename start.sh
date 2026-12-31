#!/usr/bin/env bash
# First run: installs everything and asks for your keys. After that it just starts.
set -e
cd "$(dirname "$0")"
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then echo "Python 3.10 or newer is needed."; exit 1; fi
if [ ! -x venv/bin/python ] || ! venv/bin/python -m pip --version >/dev/null 2>&1; then
  rm -rf venv
  python3 -m venv venv || { rm -rf venv; echo; echo "Run this first, then try again:  sudo apt install -y python3-venv"; exit 1; }
fi
if ! cmp -s requirements.txt venv/installed.txt; then
  echo "Installing. This takes a few minutes the first time."
  venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  cp requirements.txt venv/installed.txt
fi
if [ ! -f .env ]; then venv/bin/python manage.py keys; venv/bin/python manage.py check; fi
exec venv/bin/python manage.py run
