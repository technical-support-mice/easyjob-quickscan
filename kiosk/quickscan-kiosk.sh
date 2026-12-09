#!/bin/bash
# Startet den Browser im Vollbild mit der Quickscan-Liste.
URL="http://127.0.0.1:${QUICKSCAN_PORT:-8080}/"

# warten bis der Dienst antwortet
for i in $(seq 1 60); do
  curl -fs "$URL" >/dev/null && break
  sleep 1
done

# Bildschirmschoner / Energiesparen aus (X11; unter Wayland wirkungslos, aber harmlos)
xset s off -dpms s noblank 2>/dev/null || true

BROWSER=$(command -v chromium-browser || command -v chromium)
PROFILE="$HOME/.config/quickscan-chromium"
# "Chromium wurde nicht korrekt beendet"-Leiste unterdrücken
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null || true

exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
  --disable-session-crashed-bubble --disable-translate --incognito \
  --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000 \
  --password-store=basic --user-data-dir="$PROFILE" "$URL"
