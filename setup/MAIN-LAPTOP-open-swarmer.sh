#!/usr/bin/env bash
# For your main laptop with Mac or Linux. Opens Swarmer, which runs on your server laptop, in its own window.
#   bash MAIN-LAPTOP-open-swarmer.sh           open it (the first time, it asks for the address)
#   bash MAIN-LAPTOP-open-swarmer.sh change    use another address
set -u
export LC_ALL=C
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
HERE=$PWD
SAVED=MAIN-LAPTOP-address.txt
GOOD='^http://[A-Za-z0-9][A-Za-z0-9.-]*:[0-9]{1,5}$'

address=
if [ "${1:-}" != change ] && [ -f "$SAVED" ]; then IFS= read -r address < "$SAVED"; address=${address%$'\r'}; fi
if ! [[ $address =~ $GOOD ]]; then
  echo "Type the address of your server laptop. Swarmer shows it in Settings, under Devices."
  echo "It looks like http://192.168.1.20:8080"
  while :; do
    printf 'Address: '
    IFS= read -r address || exit 1
    address=${address// /}; address=${address%/}
    [[ $address == http://* ]] || address="http://$address"
    [[ $address =~ $GOOD ]] && break
    echo "That doesn't look right. It needs the number after the colon too, like http://192.168.1.20:8080"
  done
  printf '%s\n' "$address" > "$SAVED" || echo "The address couldn't be saved here, so you'll be asked again next time."
  printf 'Put a shortcut on the desktop? (y/n) '
  read -r reply || reply=n
  if [[ $reply == [yY]* ]]; then
    desktop=$(xdg-user-dir DESKTOP 2>/dev/null) || desktop="$HOME/Desktop"
    if [ "$(uname -s)" = Darwin ]; then shortcut="$HOME/Desktop/Swarmer.command"; else shortcut="$desktop/Open Swarmer.sh"; fi
    { printf '#!/usr/bin/env bash\nexec bash %q\n' "$HERE/MAIN-LAPTOP-open-swarmer.sh" > "$shortcut" && chmod +x "$shortcut" &&
      echo "Made $shortcut"; } || echo "The shortcut couldn't be made."
  fi
fi

if [ "$(uname -s)" = Darwin ]; then
  for app in "Google Chrome" "Microsoft Edge"; do
    if [ -d "/Applications/$app.app" ]; then exec open -na "$app" --args "--app=$address"; fi
  done
  exec open "$address"
fi
for app in google-chrome google-chrome-stable microsoft-edge chromium chromium-browser brave-browser; do
  if command -v "$app" >/dev/null; then nohup "$app" "--app=$address" >/dev/null 2>&1 & exit 0; fi
done
exec xdg-open "$address"
