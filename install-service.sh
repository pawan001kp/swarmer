#!/usr/bin/env bash
# For the Dell: starts Swarm when the laptop turns on, and again if it ever stops. Run ./start.sh once before this.
set -e
cd "$(dirname "$0")"
[ -f data/swarm.db ] && [ -x venv/bin/python ] || { echo "Run ./start.sh once first."; exit 1; }
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/swarm.service <<UNIT
[Unit]
Description=Swarm AI server
After=network-online.target

[Service]
WorkingDirectory=$PWD
ExecStart="$PWD/venv/bin/python" manage.py run
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now swarm
sudo loginctl enable-linger "$USER"
echo "Swarm is running and will start by itself. See its log with:  journalctl --user -u swarm -f"
