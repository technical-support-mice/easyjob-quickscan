#!/bin/bash
# Quickscan Diagnose – Ausgabe komplett kopieren und an den Support schicken.
#   sudo /opt/quickscan/tools/diagnose.sh
CONF=/etc/quickscan/config.env
U=${SUDO_USER:-$(getent passwd 1000 | cut -d: -f1)}
H=$(getent passwd "$U" | cut -d: -f6)
PORT=$(grep -s '^PORT=' "$CONF" | cut -d= -f2); PORT=${PORT:-8080}
hr() { echo; echo "===== $* ====="; }

hr "System"
grep PRETTY_NAME /etc/os-release; uname -m; hostname -I
hr "Konfiguration (Passwort ausgeblendet)"
sed 's/^\(EASYJOB_PASSWORD=\).\+/\1***gesetzt***/' "$CONF" 2>/dev/null | grep -v '^#' | grep -v '^$' || echo "FEHLT: $CONF"
hr "Dienst"
systemctl is-enabled quickscan; systemctl is-active quickscan
journalctl -u quickscan -n 25 --no-pager
hr "Webserver"
ss -ltnp 2>/dev/null | grep ":$PORT " || echo "Niemand lauscht auf Port $PORT"
curl -s -m 3 "http://127.0.0.1:$PORT/api/state" | head -c 300; echo
hr "Scanner / Eingabegeräte"
ls -l /dev/input/by-id/ 2>/dev/null || echo "keine /dev/input/by-id"
grep -h -A1 -i 'keyboard\|kbw\|scan\|barcode' /proc/bus/input/devices 2>/dev/null | grep '^N:' | sort -u
id quickscan 2>/dev/null
python3 -c "import evdev; print('python3-evdev ok')" 2>&1 | tail -1
journalctl -u quickscan --no-pager -n 400 2>/dev/null | grep -E 'Eingabeger|Scan |ignoriert|Scanner' | tail -n 12
hr "easyjob"
EJ=$(grep -s '^EASYJOB_URL=' "$CONF" | cut -d= -f2-)
curl -sS -m 5 -o /dev/null -w "GetGlobalWebSettings: HTTP %{http_code}\n" "$EJ/api.json/Common/GetGlobalWebSettings"
hr "Kiosk ohne Desktop (cage)"
systemctl is-enabled quickscan-kiosk 2>/dev/null; systemctl is-active quickscan-kiosk 2>/dev/null; echo "Standard-Ziel: $(systemctl get-default)"; command -v cage || echo "cage nicht installiert"
journalctl -u quickscan-kiosk -n 15 --no-pager 2>/dev/null
hr "Desktop / Kiosk (Benutzer $U)"
echo "Autologin: $(grep -hs '^autologin-user' /etc/lightdm/lightdm.conf /etc/lightdm/lightdm.conf.d/* 2>/dev/null)"
echo "Sitzung:   $(grep -hs '^autologin-session\|^user-session' /etc/lightdm/lightdm.conf | tr '\n' ' ')"
loginctl list-sessions --no-legend 2>/dev/null
ps -eo comm | grep -E '^(labwc|wayfire|Xorg|lxsession|chromium)' | sort | uniq -c
echo "Besitzer ~/.config: $(stat -c %U "$H/.config" 2>/dev/null)  ~/.cache: $(stat -c %U "$H/.cache" 2>/dev/null)"
echo "Browser:   $(command -v chromium || command -v chromium-browser || echo FEHLT)"
ls -l "$H/.config/autostart/quickscan-kiosk.desktop" 2>&1
[ -f "$H/.config/labwc/autostart" ] && { echo "labwc autostart (Benutzer):"; cat "$H/.config/labwc/autostart"; }
grep -s lxsession-xdg-autostart /etc/xdg/labwc/autostart >/dev/null && echo "labwc startet XDG-Autostart: ja"
hr "Kiosk-Log (letzte 20 Zeilen)"
tail -n 20 "$H/.cache/quickscan-kiosk.log" 2>/dev/null || echo "kein Kiosk-Log – Autostart wurde nie ausgeführt"
