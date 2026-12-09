#!/bin/bash
# Quickscan Installer für Raspberry Pi OS (Bookworm/Trixie, Desktop-Version)
# Aufruf im Repo-Ordner:   sudo ./install.sh
# Kann beliebig oft erneut ausgeführt werden (z. B. nach git pull).
set -uo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Bitte mit sudo starten: sudo ./install.sh"; exit 1; fi
SRC="$(cd "$(dirname "$0")" && pwd)"
KIOSK_USER="${SUDO_USER:-}"
if [ -z "$KIOSK_USER" ] || [ "$KIOSK_USER" = root ]; then
  KIOSK_USER=$(getent passwd 1000 | cut -d: -f1)
fi
KIOSK_HOME="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"
CONF=/etc/quickscan/config.env
ERRORS=()

step() { echo; echo "---- $* ----"; }
fail() { echo "FEHLER: $*"; ERRORS+=("$*"); }
die()  { echo "ABBRUCH: $*"; exit 1; }

# Wert in der Konfiguration lesen / sicher setzen (auch mit Sonderzeichen)
conf_get() { grep -s "^$1=" "$CONF" | head -1 | cut -d= -f2-; }
conf_set() {
  python3 - "$CONF" "$1" "$2" <<'PY'
import sys
path, key, val = sys.argv[1:4]
lines = open(path, encoding="utf-8").read().splitlines()
done = False
for i, l in enumerate(lines):
    if l.startswith(key + "="):
        lines[i] = key + "=" + val
        done = True
if not done:
    lines.append(key + "=" + val)
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
}
ask_required() {  # ask_required "Frage" [geheim]
  local answer=""
  while [ -z "$answer" ]; do
    if [ "${2:-}" = secret ]; then read -rsp "$1: " answer </dev/tty; echo >&2
    else read -rp "$1: " answer </dev/tty; fi
    [ -z "$answer" ] && echo "  Bitte einen Wert eingeben (Pflichtfeld)." >&2
  done
  printf '%s' "$answer"
}

echo "== Quickscan Installation (Kiosk-Benutzer: $KIOSK_USER) =="
[ -n "$KIOSK_USER" ] && [ -d "$KIOSK_HOME" ] || die "Desktop-Benutzer nicht gefunden. Bitte als normaler Benutzer mit sudo starten."

# ---- Pakete ----------------------------------------------------------------
step "Pakete installieren"
export DEBIAN_FRONTEND=noninteractive
apt-get update || fail "apt-get update"
apt-get install -y python3 python3-evdev samba curl || die "Pakete konnten nicht installiert werden (Internet?)"
if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  apt-get install -y chromium || apt-get install -y chromium-browser || fail "Chromium nicht installierbar"
fi

# ---- Benutzer & Dateien ----------------------------------------------------
step "Programm nach /opt/quickscan kopieren"
id quickscan >/dev/null 2>&1 || useradd --system --home /var/lib/quickscan --shell /usr/sbin/nologin quickscan
usermod -aG input quickscan
install -d -o quickscan -g quickscan -m 0750 /var/lib/quickscan
install -d -o quickscan -g quickscan -m 2775 /srv/quickscan /srv/quickscan/archiv
rm -rf /opt/quickscan
install -d /opt/quickscan
cp -r "$SRC/app" "$SRC/kiosk" "$SRC/tools" /opt/quickscan/ || die "Kopieren fehlgeschlagen"
chmod +x /opt/quickscan/kiosk/*.sh /opt/quickscan/tools/*.sh 2>/dev/null

# ---- Konfiguration ---------------------------------------------------------
step "Konfiguration ($CONF)"
install -d -m 0750 -g quickscan /etc/quickscan
[ -f "$CONF" ] || cp "$SRC/config.example.env" "$CONF"
# neue Optionen aus der Vorlage ergänzen, ohne vorhandene Werte zu ändern
while IFS= read -r line; do
  key="${line%%=*}"
  [[ "$line" =~ ^[A-Z_]+= ]] && ! grep -q "^$key=" "$CONF" && echo "$line" >> "$CONF"
done < "$SRC/config.example.env"
# frühere Vorgabe 127.0.0.1 -> Liste im Netzwerk ansehbar (Scannen bleibt nur am Pi)
[ "$(conf_get BIND)" = "127.0.0.1" ] && conf_set BIND 0.0.0.0

URL=$(conf_get EASYJOB_URL)
if [ -z "$URL" ] || [ "$URL" = "http://easyjob-server:8008" ]; then
  echo "Adresse der easyjob WebApi, z. B. http://192.168.1.10:8008 oder http://easyjob-server:8008"
  URL=$(ask_required "easyjob WebApi-Adresse")
  [[ "$URL" =~ ^https?:// ]] || URL="http://$URL"
  conf_set EASYJOB_URL "${URL%/}"
fi
USER_EJ=$(conf_get EASYJOB_USER)
if [ -z "$USER_EJ" ] || { [ "$USER_EJ" = "quickscan" ] && [ -z "$(conf_get EASYJOB_PASSWORD)" ]; }; then
  conf_set EASYJOB_USER "$(ask_required "easyjob Benutzer (nur Leserechte empfohlen)")"
fi
if [ -z "$(conf_get EASYJOB_PASSWORD)" ]; then
  conf_set EASYJOB_PASSWORD "$(ask_required "easyjob Passwort" secret)"
fi
chown root:quickscan "$CONF"
chmod 0640 "$CONF"
echo "easyjob: $(conf_get EASYJOB_URL)  Benutzer: $(conf_get EASYJOB_USER)"

# easyjob-Erreichbarkeit nur prüfen (nichts wird geschrieben)
if curl -fsS -m 5 "$(conf_get EASYJOB_URL)/api.json/Common/GetGlobalWebSettings" -o /dev/null; then
  echo "easyjob WebApi erreichbar."
else
  fail "easyjob WebApi unter $(conf_get EASYJOB_URL) nicht erreichbar (Adresse/Port/Firewall prüfen). Quickscan läuft trotzdem, Namen fehlen dann."
fi

# ---- Dienst ----------------------------------------------------------------
step "Dienst einrichten und starten"
cp "$SRC/systemd/quickscan.service" /etc/systemd/system/quickscan.service
systemctl daemon-reload
systemctl enable quickscan || fail "systemctl enable quickscan"
systemctl restart quickscan || fail "systemctl restart quickscan"
PORT=$(conf_get PORT); PORT=${PORT:-8080}
ok=0
for i in $(seq 1 15); do
  if curl -fs -o /dev/null "http://127.0.0.1:$PORT/api/state"; then ok=1; break; fi
  sleep 1
done
if [ $ok = 1 ]; then echo "Dienst läuft und antwortet auf Port $PORT."
else fail "Dienst antwortet nicht. Log: sudo journalctl -u quickscan -n 50"; journalctl -u quickscan -n 20 --no-pager; fi

# ---- Samba-Freigabe --------------------------------------------------------
step "Dateifreigabe (Samba)"
SMB=/etc/samba/smb.conf
if ! grep -q "^\[quickscan\]" "$SMB"; then
  read -rsp "Passwort für die Dateifreigabe (Benutzer 'quickscan'; leer = Gastzugriff ohne Passwort): " SMB_PASS </dev/tty; echo
  if [ -n "${SMB_PASS:-}" ]; then
    printf '%s\n%s\n' "$SMB_PASS" "$SMB_PASS" | smbpasswd -s -a quickscan
    ACCESS="valid users = quickscan
   guest ok = no"
  else
    grep -qi "map to guest" "$SMB" || sed -i '/^\[global\]/a \   map to guest = bad user' "$SMB"
    ACCESS="guest ok = yes
   force user = quickscan"
  fi
  cat >> "$SMB" <<EOF

[quickscan]
   comment = Quickscan Schnell-Entnahme (nur lesen)
   path = /srv/quickscan
   browseable = yes
   read only = yes
   $ACCESS
   veto files = /*.tmp/
   delete veto files = no
EOF
fi
systemctl enable smbd >/dev/null 2>&1
systemctl restart smbd || fail "Samba startet nicht"

# ---- Kiosk-Autostart -------------------------------------------------------
step "Vollbild-Autostart für $KIOSK_USER"
KIOSK=/opt/quickscan/kiosk/quickscan-kiosk.sh
as_user() { sudo -u "$KIOSK_USER" "$@"; }
# 1) XDG-Autostart: wirkt unter X11 (LXDE) und labwc/wayfire von Raspberry Pi OS
as_user mkdir -p "$KIOSK_HOME/.config/autostart"
as_user tee "$KIOSK_HOME/.config/autostart/quickscan-kiosk.desktop" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Quickscan Kiosk
Exec=$KIOSK
X-GNOME-Autostart-enabled=true
EOF
# 2) labwc: nur wenn der Benutzer schon eine eigene autostart-Datei hat
#    (eine neue Datei würde die System-Autostart-Datei samt Taskleiste ersetzen)
LABWC="$KIOSK_HOME/.config/labwc/autostart"
if [ -f "$LABWC" ] && ! grep -q quickscan-kiosk "$LABWC"; then
  echo "$KIOSK &" | as_user tee -a "$LABWC" >/dev/null
fi
# 3) wayfire (Bookworm bis Ende 2024)
WAYFIRE="$KIOSK_HOME/.config/wayfire.ini"
if [ -f "$WAYFIRE" ] && ! grep -q quickscan-kiosk "$WAYFIRE"; then
  if grep -q '^\[autostart\]' "$WAYFIRE"; then
    sed -i "/^\[autostart\]/a quickscan = $KIOSK" "$WAYFIRE"
  else
    printf '\n[autostart]\nquickscan = %s\n' "$KIOSK" >> "$WAYFIRE"
  fi
fi
# Die Sperre im Kiosk-Skript verhindert, dass der Browser doppelt startet.

if command -v raspi-config >/dev/null; then
  raspi-config nonint do_boot_behaviour B4 || fail "Auto-Login für den Desktop nicht gesetzt (sudo raspi-config → System → Boot/Auto Login)"
  raspi-config nonint do_blanking 1 || true   # Bildschirm nicht abschalten
fi

# ---- Ergebnis --------------------------------------------------------------
IP=$(hostname -I | awk '{print $1}')
echo
echo "================ Ergebnis ================"
echo "Liste im Browser:  http://127.0.0.1:$PORT  (am Pi)   |   http://$IP:$PORT  (von anderen PCs, nur ansehen)"
echo "Dateifreigabe:     \\\\$IP\\quickscan   bzw.  smb://$IP/quickscan"
echo "Konfiguration:     sudo nano $CONF   danach  sudo systemctl restart quickscan"
echo "Diagnose:          sudo /opt/quickscan/tools/diagnose.sh"
if [ ${#ERRORS[@]} -gt 0 ]; then
  echo
  echo "Es gab Probleme:"
  for e in "${ERRORS[@]}"; do echo "  - $e"; done
fi
echo
echo "Jetzt neu starten:  sudo reboot"
