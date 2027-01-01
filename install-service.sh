#!/usr/bin/env bash
# For a Linux computer that stays on: starts Swarmer with the computer, and again if it ever stops.
#   bash install-service.sh           set it up
#   bash install-service.sh remove    undo it (your chats stay)
set -e
cd "$(dirname "${BASH_SOURCE[0]}")"
unit="$HOME/.config/systemd/user/swarm.service"

if [ "$(id -u)" = 0 ]; then
  echo "Run this as your normal user, without sudo. It asks for your password if it needs it."; exit 1
fi
if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo "This needs systemd and a normal login on this computer. Without them, use: ./start.sh"; exit 1
fi
if [ "$1" = remove ]; then
  systemctl --user disable --now swarm 2>/dev/null || true
  rm -f "$unit"
  systemctl --user daemon-reload
  echo "Swarmer no longer starts by itself. To start it by hand: ./start.sh"; exit 0
fi

./start.sh --install-only
systemctl --user stop swarm 2>/dev/null || true
if venv/bin/python -c 'import manage, os; manage.load_env(manage.ROOT / ".env"); raise SystemExit(not manage.is_swarm(int(os.environ.get("SWARM_PORT") or 8080)))'; then
  echo "Swarmer is already running in another window. Stop it there with Ctrl + C, then run this again."; exit 1
fi

folder=${PWD//%/%%}  # systemd gives % a special meaning
mkdir -p "$(dirname "$unit")"
cat > "$unit" <<UNIT
[Unit]
Description=Swarmer

[Service]
WorkingDirectory=$folder
ExecStart="$folder/venv/bin/python" manage.py run --no-browser
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=5
TimeoutStopSec=10

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now swarm
loginctl enable-linger "$USER" 2>/dev/null || sudo loginctl enable-linger "$USER"  # start before anyone signs in
echo "Swarmer is running and starts with this computer."
echo "Its address, messages and the setup code:  journalctl --user -u swarm -n 30"
echo "To undo this:  bash install-service.sh remove"
