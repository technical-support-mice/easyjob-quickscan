#!/bin/bash
# =============================================================================
# Quickscan – Kiosk-Start: Chromium im Vollbild mit der Liste
# =============================================================================
# Wird aufgerufen
#  - ohne Desktop (Pi OS Lite): von cage, gestartet durch quickscan-kiosk.service
#  - mit Desktop:  über den Autostart beim Login
#                  (~/.config/autostart/quickscan-kiosk.desktop, vom Installer)
# Läuft als normaler Benutzer (z. B. "ej"), NICHT als root.
#
# Ablauf:  Log einrichten -> nur eine Instanz -> auf den Dienst warten ->
#          Umgebung prüfen -> Chromium starten und bei Absturz neu starten
#          (nach 2 schnellen Abstürzen automatisch ohne GPU).
#
# Log: ~/.cache/quickscan-kiosk.log   (ansehen: tail -50 ~/.cache/quickscan-kiosk.log)
# Installiert nach: /opt/quickscan/kiosk/quickscan-kiosk.sh

LOG="$HOME/.cache/quickscan-kiosk.log"
mkdir -p "$HOME/.cache"
# Log klein halten
[ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 2000000 ] && mv -f "$LOG" "$LOG.alt"
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') Kiosk-Start (Session: ${XDG_SESSION_TYPE:-?}, Desktop: ${XDG_CURRENT_DESKTOP:-?}, WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-}, DISPLAY=${DISPLAY:-}, XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-})"

# Nur eine Instanz (falls mehrere Autostart-Wege greifen)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/quickscan-kiosk-$(id -u).lock"
if ! flock -n 9; then echo "läuft schon – Ende"; exit 0; fi

URL="http://127.0.0.1:${QUICKSCAN_PORT:-8080}/"

# Warten bis der Dienst antwortet (max. 2 Minuten)
for i in $(seq 1 120); do
  curl -fs -o /dev/null "$URL" && break
  [ "$i" = 1 ] && echo "warte auf Dienst $URL ..."
  sleep 1
done
curl -fs -o /dev/null "$URL" || echo "WARNUNG: Dienst antwortet nicht (sudo systemctl status quickscan) – Browser startet trotzdem"

# Bildschirmschoner aus (nur X11)
[ -n "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ] && xset s off -dpms s noblank 2>/dev/null

# Umgebung absichern (falls der Start sie nicht setzt)
export HOME="${HOME:-$(getent passwd "$(id -un)" | cut -d: -f6)}"
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}"
[ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "/run/user/$(id -u)" ] && export XDG_RUNTIME_DIR="/run/user/$(id -u)"

# Eigenes Chromium-Profil. Typischer Fehler früher: ~/.config gehörte root
# (Chromium bricht dann mit "Failed to get the path for 1001" ab) – deshalb
# hier prüfen und klar melden, wie man es behebt.
PROFILE="$XDG_CONFIG_HOME/quickscan-chromium"
if ! mkdir -p "$PROFILE" 2>/dev/null || [ ! -w "$PROFILE" ]; then
  echo "FEHLER: $PROFILE kann nicht angelegt/beschrieben werden (Besitzer von $XDG_CONFIG_HOME: $(stat -c %U "$XDG_CONFIG_HOME" 2>/dev/null))."
  echo "        Lösung: sudo chown -R $(id -un): $XDG_CONFIG_HOME  und  sudo systemctl restart quickscan-kiosk"
  PROFILE=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/quickscan-chromium.XXXX")
  echo "        Notlösung: verwende vorübergehend $PROFILE"
fi

BROWSER=$(command -v chromium || command -v chromium-browser)
if [ -z "$BROWSER" ]; then echo "FEHLER: chromium nicht installiert (sudo apt install chromium)"; sleep 30; exit 1; fi
echo "Browser: $BROWSER ($("$BROWSER" --version 2>/dev/null | head -1))"

# Startparameter:
#  --kiosk ...                 Vollbild ohne Leisten/Dialoge
#  --disable-features=Translate,TranslateUI, --lang=de, --accept-lang=de-DE,de
#                              keine Übersetzungsleiste "German / English" (die Seite
#                              ist deutsch, Chromium lief auf Englisch und bot deshalb
#                              eine Übersetzung an);
#                              zusätzlich Richtlinie TranslateEnabled=false (install.sh)
#                              und notranslate in index.html
#  --disable-pinch, --overscroll-history-navigation=0
#                              Touchscreen: kein Zoomen mit zwei Fingern, kein
#                              "Zurück" durch seitliches Wischen
#  --autoplay-policy=...       Pieptöne ohne vorherigen Klick erlauben
#  --check-for-update-interval Update-Hinweise praktisch abschalten
#  --password-store=basic      kein Schlüsselbund-Dialog
#  --user-data-dir             eigenes Profil (siehe oben)
BASE=(--kiosk --noerrdialogs --disable-infobars --no-first-run --no-default-browser-check
      --disable-session-crashed-bubble --disable-features=Translate,TranslateUI
      --lang=de --accept-lang=de-DE,de --disable-pinch --overscroll-history-navigation=0
      --autoplay-policy=no-user-gesture-required --check-for-update-interval=31536000
      --password-store=basic --disable-breakpad --user-data-dir="$PROFILE")
# Unter cage (Wayland) Chromium direkt als Wayland-Programm starten
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
  BASE+=(--ozone-platform=wayland --enable-features=UseOzonePlatform)
fi

# Grafik: Standard mit GPU. Stürzt der Browser gleich nach dem Start ab, wird
# auf Software-Rendering umgeschaltet. Dauerhaft erzwingen: ~/.config/quickscan-kiosk-nogpu anlegen
# (touch ~/.config/quickscan-kiosk-nogpu) und neu starten.
NOGPU_FLAG="$HOME/.config/quickscan-kiosk-nogpu"
fast_fails=0

# Endlosschleife: beendet sich der Browser, wird er nach 5 s neu gestartet.
while true; do
  # "Chromium wurde nicht korrekt beendet"-Leiste unterdrücken
  sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' \
    "$PROFILE/Default/Preferences" 2>/dev/null
  EXTRA=()
  if [ -f "$NOGPU_FLAG" ] || [ $fast_fails -ge 2 ]; then
    EXTRA+=(--disable-gpu --disable-gpu-compositing)
    echo "$(date '+%T') Software-Rendering (ohne GPU)"
  fi
  echo "$(date '+%T') starte: $BROWSER ${BASE[*]} ${EXTRA[*]} $URL"
  start=$(date +%s)
  "$BROWSER" "${BASE[@]}" "${EXTRA[@]}" "$URL"
  code=$?
  runtime=$(( $(date +%s) - start ))
  echo "$(date '+%T') Browser beendet (Code $code nach ${runtime}s), Neustart in 5 s"
  if [ $runtime -lt 20 ]; then fast_fails=$((fast_fails + 1)); else fast_fails=0; fi
  sleep 5
done
