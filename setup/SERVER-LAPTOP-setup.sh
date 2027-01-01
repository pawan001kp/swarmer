#!/usr/bin/env bash
# For the laptop that stays on and runs Swarmer (Linux Mint or Ubuntu). It asks before every change.
#   bash setup/SERVER-LAPTOP-setup.sh         set it up (safe to run again)
#   bash setup/SERVER-LAPTOP-setup.sh undo    put everything back (your chats stay)
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

LID=/etc/systemd/logind.conf.d/swarm-lid.conf
POWER=/etc/systemd/system/swarm-power-saving.service
SAVED="$HOME/.config/swarm-setup"   # what the screen settings were before
CPU=/sys/devices/system/cpu/cpu0/cpufreq
XFCE=xfce4-power-manager

ask() {  # yes only when the person types y
  local reply
  printf '\n%s (y/n) ' "$1"
  read -r reply || return 1
  [[ $reply == [yY]* ]]
}
failed() { echo "That didn't work, so this step was skipped. The reason is above."; }
reload_lid() { sudo systemctl kill -s HUP systemd-logind; }  # reads the setting again without signing you out
xfce() { command -v xfconf-query >/dev/null && xfconf-query -c "$XFCE" -l >/dev/null 2>&1; }

set_xfce() {  # name, type, value. Remembers the old value the first time
  local old
  mkdir -p "$SAVED"
  if [ ! -e "$SAVED/$1" ]; then
    old=$(xfconf-query -c "$XFCE" -p "/$XFCE/$1" 2>/dev/null) || old="unset"
    echo "$old" > "$SAVED/$1"
  fi
  xfconf-query -c "$XFCE" -p "/$XFCE/$1" -n -t "$2" -s "$3"
}
put_back_xfce() {
  local file name old worked=0
  for file in "$SAVED"/*; do
    [ -e "$file" ] || continue
    name=$(basename "$file"); old=$(cat "$file")
    if [ "$old" = "unset" ]; then xfconf-query -c "$XFCE" -p "/$XFCE/$name" -r
    else xfconf-query -c "$XFCE" -p "/$XFCE/$name" -s "$old"; fi && rm -f "$file" || worked=1
  done
  rmdir "$SAVED" 2>/dev/null
  return $worked
}

if [ "$(uname -s)" != Linux ]; then
  echo "This file is for the Linux laptop that runs Swarmer. On your main laptop, use MAIN-LAPTOP-open-swarmer."; exit 1
fi
if [ "$(id -u)" = 0 ]; then
  echo "Run this as your normal user, without sudo. It asks for your password if it needs it."; exit 1
fi

case "${1:-}" in
undo)
  if ask "Stop Swarmer from starting with this computer?"; then bash install-service.sh remove || failed; fi
  if [ -e "$LID" ] && ask "Go back to this laptop's usual lid setting? Needs your password."; then
    { sudo rm -f "$LID" && reload_lid; } || failed
  fi
  if [ -e "$POWER" ] && ask "Remove the processor setting? Needs your password. The old one is back after a restart."; then
    { sudo systemctl disable swarm-power-saving.service && sudo rm -f "$POWER" && sudo systemctl daemon-reload; } || failed
  fi
  if [ -d "$SAVED" ] && xfce && ask "Put the screen and lid settings of the desktop back?"; then put_back_xfce || failed; fi
  echo; echo "Done. Your chats are still in the data folder."
  exit 0 ;;
"") ;;
*) echo "Use it without anything after the name, or with: undo"; exit 1 ;;
esac

echo "This sets up this laptop as your Swarmer server. Each step is a question, and n skips it."

# Mint and Ubuntu leave out a small part of Python that Swarmer needs for its own folder of packages.
if ! venv/bin/python -m pip --version >/dev/null 2>&1 && ! python3 -c 'import ensurepip' 2>/dev/null; then
  if ask "First: install the missing Python part (python3-venv)? Needs your password and internet."; then
    { sudo apt-get update -q && sudo apt-get install -y python3-venv; } || failed
  fi
fi

if ask "1 of 5. Start Swarmer with this computer, and again if it ever stops?"; then bash install-service.sh || failed; fi

if [ -e "$LID" ]; then
  echo; echo "2 of 5. It already stays on with the lid closed."
  if xfce; then set_xfce logind-handle-lid-switch bool true || failed; fi
elif ask "2 of 5. Keep running with the lid closed? Needs your password. Keep it somewhere air can reach it."; then
  if sudo mkdir -p "$(dirname "$LID")" && sudo tee "$LID" >/dev/null <<'CONF'
# Made by Swarmer's SERVER-LAPTOP-setup.sh. Delete this file to go back to the usual lid setting.
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
CONF
  then
    sudo chmod 644 "$LID"; reload_lid || echo "Restart the laptop to make this work."
    # Xfce has its own lid setting, which would win. This hands the lid to the setting above.
    if xfce; then set_xfce logind-handle-lid-switch bool true || failed; fi
  else failed; fi
fi

best=
if [ -r "$CPU/scaling_available_governors" ]; then
  choices=" $(cat "$CPU/scaling_available_governors") "
  if [[ $choices == *" schedutil "* ]]; then best=schedutil
  # With Intel's own driver, powersave still speeds up when there's work. With others it stays at the slowest speed.
  elif [[ $choices == *" powersave "* && $(cat "$CPU/scaling_driver" 2>/dev/null) == intel_pstate ]]; then best=powersave
  fi
fi
if [ -z "$best" ]; then
  echo; echo "3 of 5. This processor offers no better power setting, so there's nothing to change."
elif [ -e "$POWER" ] || [ "$(cat "$CPU/scaling_governor")" = "$best" ]; then
  echo; echo "3 of 5. The processor already saves power ($best)."
elif ask "3 of 5. Let the processor slow down when there's nothing to do ($best)? Needs your password."; then
  if sudo tee "$POWER" >/dev/null <<UNIT
[Unit]
Description=Save power while Swarmer waits

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo $best > "\$\$f"; done'

[Install]
WantedBy=multi-user.target
UNIT
  then
    { sudo systemctl daemon-reload && sudo systemctl enable --now swarm-power-saving.service; } || failed
  else failed; fi
fi

if ! xfce; then
  echo; echo "4 of 5. To turn the screen off by itself, use Power settings on this laptop."
elif [ -e "$SAVED/dpms-on-ac-off" ]; then
  echo; echo "4 of 5. The screen already turns off by itself."
elif ask "4 of 5. Turn the screen off after 5 minutes without use?"; then
  { set_xfce dpms-enabled bool true && set_xfce dpms-on-ac-sleep uint 5 && set_xfce dpms-on-ac-off uint 6; } || failed
fi

# The backup model. Ollama's own installer adds a system service, so it starts with the laptop.
if command -v ollama >/dev/null; then
  echo; echo "5 of 5. Ollama is already installed. Download a backup model in Swarmer: Settings, Team."
elif ask "5 of 5. Install Ollama, for a backup model that works without internet? It downloads ollama.com/install.sh and runs it, and needs your password."; then
  installer=$(mktemp)
  if { command -v curl >/dev/null || sudo apt-get install -y curl; } && curl -fsSL https://ollama.com/install.sh -o "$installer" && sh "$installer"; then
    echo "Now download a model in Swarmer: Settings, Team, A backup on this computer."
  else failed; fi
  rm -f "$installer"
fi

echo
if [ -x venv/bin/python ] && venv/bin/python -c 'import fastapi, cryptography' 2>/dev/null; then
  venv/bin/python - <<'PY'
import os
import time
import manage
from swarm.server_info import addresses
manage.load_env(manage.ROOT / ".env")
host, port = os.environ.get("SWARM_HOST") or "0.0.0.0", int(os.environ.get("SWARM_PORT") or 8080)
for _ in range(20):  # it may have been started a moment ago
    running = manage.is_swarm(port)
    if running:
        break
    time.sleep(0.5)
if not running:
    print(f"Swarmer isn't answering on port {port}. To see why:  journalctl --user -u swarm -n 30")
else:
    print("Swarmer is running. Open it here:")
    print(f"  On this laptop:     http://localhost:{port}")
    names = {"wifi": "On the same Wi-Fi:", "tailscale": "Through Tailscale:"}
    for found in addresses(host, port):
        print(f"  {names[found['kind']]}  {found['url']}")
PY
else
  echo "Swarmer isn't installed yet. Run this again and answer y to the first question."
fi
echo "To undo everything:  bash setup/SERVER-LAPTOP-setup.sh undo"
