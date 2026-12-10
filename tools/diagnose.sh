#!/bin/bash
# Quickscan Diagnose – Ausgabe komplett kopieren und an den Support schicken.
#   sudo /opt/quickscan/tools/diagnose.sh
#
# Sammelt: System, Konfiguration (alle *PASSWORD-Werte werden ausgeblendet!),
# Dienst-Status + Log, Webserver, Scanner/Eingabegeräte inkl. Touchscreen, easyjob-Erreichbarkeit,
# Kiosk (cage oder Desktop), Besitzer von ~/.config und das Kiosk-Log.
# Verändert nichts am System.
CONF=/etc/quickscan/config.env
U=${SUDO_USER:-$(getent passwd 1000 | cut -d: -f1)}
H=$(getent passwd "$U" | cut -d: -f6)
PORT=$(grep -s '^PORT=' "$CONF" | cut -d= -f2); PORT=${PORT:-8080}
hr() { echo; echo "===== $* ====="; }

hr "System"
grep PRETTY_NAME /etc/os-release; uname -m; hostname -I
hr "Konfiguration (Passwort ausgeblendet)"
sed -E 's/^([A-Z_]*PASSWORD=).+/\1***gesetzt***/' "$CONF" 2>/dev/null | grep -v '^#' | grep -v '^$' || echo "FEHLT: $CONF"
if [ -s /var/lib/quickscan/settings.json ]; then
  echo "-- Einstellungen aus dem Admin-Bereich (haben Vorrang):"
  python3 -c 'import json;d=json.load(open("/var/lib/quickscan/settings.json"));print("\n".join(f"{k}={chr(42)*3+"gesetzt"+chr(42)*3 if "password" in k else v}" for k,v in d.items()))'
fi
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
echo "Tastentest: sudo python3 /opt/quickscan/tools/scantest.py"
# Touchscreen = Gerät mit Mehrfinger-Koordinaten (ABS_MT_POSITION_X) oder ABS X/Y + BTN_TOUCH
python3 - <<'PYEOF' 2>/dev/null
import struct
hexw = struct.calcsize("l") * 2          # Bitmasken-Wortbreite des Kernels (64/32 Bit)
def bits(line):
    return int("".join(w.zfill(hexw) for w in line.split("=", 1)[1].split()), 16)
found = []
for block in open("/proc/bus/input/devices").read().split("\n\n"):
    name, absb, keyb = "", 0, 0
    for l in block.splitlines():
        if l.startswith("N: Name="):
            name = l[8:].strip('"')
        elif l.startswith("B: ABS="):
            absb = bits(l)
        elif l.startswith("B: KEY="):
            keyb = bits(l)
    if (absb >> 53) & 1 or ((absb & 3) == 3 and (keyb >> 330) & 1):
        found.append(name)
print("Touchscreen/Touch-Geräte: " + (", ".join(sorted(set(found))) or "keins erkannt"))
PYEOF
journalctl -u quickscan --no-pager -n 400 2>/dev/null | grep -E 'Eingabeger|Scan |ignoriert|Scanner' | tail -n 12
hr "easyjob"
# tatsächlich genutzte Adresse: Admin-Bereich vor config.env
EJ=$(python3 -c 'import json;print(json.load(open("/var/lib/quickscan/settings.json")).get("easyjob_url",""))' 2>/dev/null)
[ -z "$EJ" ] && EJ=$(grep -s '^EASYJOB_URL=' "$CONF" | cut -d= -f2-)
[ -n "$EJ" ] && [[ "$EJ" != http* ]] && EJ="http://$EJ"
echo "genutzte Adresse: ${EJ:-keine}"
# Erreichbarkeit prüfen: jeder HTTP-Code (auch 401) heißt "Server antwortet"; 000 = nicht erreichbar
[ -n "$EJ" ] && curl -sS -m 5 -o /dev/null -w "GetGlobalWebSettings: HTTP %{http_code}\n" "$EJ/api.json/Common/GetGlobalWebSettings"
journalctl -u quickscan --no-pager -n 600 2>/dev/null | grep -E 'kein Artikel zu Barcode|Scanner-Layout|unbekannt, aber' | tail -n 8
echo "Einzelnen Barcode prüfen: sudo python3 /opt/quickscan/tools/easyjob_lookup.py <barcode>"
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
