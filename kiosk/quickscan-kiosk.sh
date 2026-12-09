#!/bin/bash
# Startet den Browser im Vollbild mit der Quickscan-Liste.
# Wird beim Desktop-Login automatisch gestartet (XDG-Autostart bzw. labwc/wayfire).
# Log: ~/.cache/quickscan-kiosk.log

LOG="$HOME/.cache/quickscan-kiosk.log"
mkdir -p "$HOME/.cache"
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') Kiosk-Start (Session: ${XDG_SESSION_TYPE:-?}, Desktop: ${XDG_CURRENT_DESKTOP:-?}, WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-}, DISPLAY=${DISPLAY:-})"

# Nur eine Instanz (falls mehrere Autostart-Wege greifen)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/quickscan-kiosk.lock"
if ! flock -n 9; then echo "läuft schon – Ende"; exit 0; fi

PORT=$(grep -s '^PORT=' /etc/quickscan/config.env | cut -d= -f2)
URL="http://127.0.0.1:${PORT:-8080}/"

# Warten bis der Dienst antwortet (max. 2 Minuten)
for i in $(seq 1 120); do
  curl -fs -o /dev/null "$URL" && break
  [ "$i" = 1 ] && echo "warte auf Dienst $URL ..."
  sleep 1
done
curl -fs -o /dev/null "$URL" || echo "WARNUNG: Dienst antwortet nicht (sudo systemctl status quickscan) – Browser startet trotzdem"

# Bildschirmschoner aus (nur X11; unter Wayland erledigt das raspi-config)
[ -n "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ] && xset s off -dpms s noblank 2>/dev/null

BROWSER=$(command -v chromium || command -v chromium-browser)
if [ -z "$BROWSER" ]; then echo "FEHLER: chromium nicht installiert (sudo apt install chromium)"; exit 1; fi

EXTRA=()
if [ -n "${WAYLAND_DISPLAY:-}" ]; then EXTRA+=(--ozone-platform=wayland); fi

PROFILE="$HOME/.config/quickscan-chromium"
# "Chromium wurde nicht korrekt beendet"-Leiste unterdrücken
sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' \
  "$PROFILE/Default/Preferences" 2>/dev/null

echo "starte $BROWSER ${EXTRA[*]} $URL"
# Browser neu starten, falls er abstürzt oder versehentlich geschlossen wird
while true; do
  "$BROWSER" "${EXTRA[@]}" --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --disable-translate \
    --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000 \
    --password-store=basic --user-data-dir="$PROFILE" "$URL"
  echo "$(date '+%T') Browser beendet (Code $?), Neustart in 5 s"
  sleep 5
done
