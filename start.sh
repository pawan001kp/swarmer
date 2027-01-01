#!/usr/bin/env bash
# Starts Swarmer on Linux and Mac. The first time, it also installs what it needs.
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
if [ "$(uname)" = Darwin ]; then
  PATH="/Library/Frameworks/Python.framework/Versions/Current/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
fi
for name in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python; do
  python=$(command -v "$name") || continue
  # Apple's own python3 is too old, and running it can open an unrelated install window.
  if [ "$(uname)" = Darwin ] && [ "$python" = /usr/bin/python3 ]; then continue; fi
  if "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    exec "$python" start.py "$@"
  fi
done
echo "Swarmer needs Python 3.10 or newer, and it wasn't found on this computer."
if [ "$(uname)" = Darwin ]; then
  echo "Download it from https://www.python.org/downloads/ and install it, then start Swarmer again."
elif command -v apt >/dev/null; then
  echo "Install it with:  sudo apt install python3 python3-venv"
else
  echo "Install python3 with your system's package manager, then start Swarmer again."
fi
exit 1
