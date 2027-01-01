#!/usr/bin/env bash
# Gets the newest Swarmer from GitHub on the server laptop and starts it again. Chats and keys stay.
#   bash setup/SERVER-LAPTOP-update.sh
# Works if Swarmer was downloaded with "git clone". After a ZIP download, replace the program files by hand instead.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
stop() { echo "$1"; exit 1; }

[ "$(id -u)" != 0 ] || stop "Run this as your normal user, without sudo."
[ -d .git ] || stop "This copy came from a ZIP, so it can't update itself. README.md explains how to update, under Look after it."
before=$(git rev-parse HEAD) || exit 1
if ! git diff --quiet HEAD; then
  echo "You changed these program files, so nothing was updated:"; git diff --name-only HEAD; exit 1
fi
git pull --ff-only || stop "The new version couldn't be downloaded. The reason is above. Swarmer keeps running as it was."
[ "$before" != "$(git rev-parse HEAD)" ] || stop "You already have the newest version."

running=
if systemctl --user is-active --quiet swarm 2>/dev/null; then running=yes; systemctl --user stop swarm; fi
if [ -d data ]; then  # copied while Swarmer is stopped, so the copy is complete. Only the last one is kept
  rm -rf data-before-update && cp -a data data-before-update && chmod 700 data-before-update && echo "Copied data to data-before-update." ||
    echo "Warning: your data couldn't be copied first. Is the disk full? The update goes on, and data itself isn't touched."
fi
if ! ./start.sh --install-only; then
  echo "The new version couldn't be installed, so the old one is put back."
  git reset -q --hard "$before"; ./start.sh --install-only
fi
if [ -n "$running" ]; then systemctl --user start swarm && echo "Swarmer is running again."
else echo "Start it with: ./start.sh"; fi
