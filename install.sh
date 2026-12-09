#!/bin/bash
# Quickscan Installer für Raspberry Pi OS (Bookworm/Trixie, Desktop-Version)
# Aufruf im entpackten Ordner:   sudo ./install.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Bitte mit sudo starten: sudo ./install.sh"; exit 1; fi
SRC="$(cd "$(dirname "$0")" && pwd)"
KIOSK_USER="${SUDO_USER:-pi}"
KIOSK_HOME="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"
CONF=/etc/quickscan/config.env

echo "== Quickscan Installation (Kiosk-Benutzer: $KIOSK_USER) =="

# ---- Pakete ----------------------------------------------------------------
apt-get update
apt-get install -y python3 python3-evdev samba curl
if ! command -v chromium-browser >/dev/null && ! command -v chromium >/dev/null; then
  apt-get install -y chromium-browser || apt-get install -y chromium
fi

# ---- Benutzer & Verzeichnisse ---------------------------------------------
id quickscan >/dev/null 2>&1 || useradd --system --home /var/lib/quickscan --shell /usr/sbin/nologin quickscan
usermod -aG input quickscan
install -d -o quickscan -g quickscan -m 0750 /var/lib/quickscan
install -d -o quickscan -g quickscan -m 2775 /srv/quickscan /srv/quickscan/archiv
rm -rf /opt/quickscan
install -d /opt/quickscan
cp -r "$SRC/app" "$SRC/kiosk" "$SRC/tools" /opt/quickscan/
chmod +x /opt/quickscan/kiosk/quickscan-kiosk.sh

# ---- Konfiguration --------------------------------------------------------
install -d -m 0750 -g quickscan /etc/quickscan
if [ ! -f "$CONF" ]; then
  cp "$SRC/config.example.env" "$CONF"
  echo
  read -rp "easyjob WebApi-Adresse (z. B. http://easyjob-server:8008): " EJ_URL </dev/tty || true
  read -rp "easyjob Benutzer (nur Leserechte empfohlen): " EJ_USER </dev/tty || true
  read -rsp "easyjob Passwort: " EJ_PASS </dev/tty || true; echo
  [ -n "${EJ_URL:-}" ]  && sed -i "s|^EASYJOB_URL=.*|EASYJOB_URL=${EJ_URL}|" "$CONF"
  [ -n "${EJ_USER:-}" ] && sed -i "s|^EASYJOB_USER=.*|EASYJOB_USER=${EJ_USER}|" "$CONF"
  if [ -n "${EJ_PASS:-}" ]; then
    python3 - "$CONF" "$EJ_PASS" <<'PY'
import sys
p, pw = sys.argv[1], sys.argv[2]
lines = open(p).read().splitlines()
lines = [("EASYJOB_PASSWORD=" + pw) if l.startswith("EASYJOB_PASSWORD=") else l for l in lines]
open(p, "w").write("\n".join(lines) + "\n")
PY
  fi
else
  echo "Vorhandene Konfiguration $CONF wird beibehalten."
fi
chown root:quickscan "$CONF"
chmod 0640 "$CONF"

# ---- Dienst ---------------------------------------------------------------
cp "$SRC/systemd/quickscan.service" /etc/systemd/system/quickscan.service
systemctl daemon-reload
systemctl enable quickscan
systemctl restart quickscan

# ---- Samba-Freigabe -------------------------------------------------------
SMB=/etc/samba/smb.conf
if ! grep -q "^\[quickscan\]" "$SMB"; then
  echo
  read -rsp "Passwort für die Dateifreigabe (Benutzer 'quickscan'; leer = Gastzugriff ohne Passwort): " SMB_PASS </dev/tty || true; echo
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
systemctl enable smbd
systemctl restart smbd

# ---- Kiosk-Autostart ------------------------------------------------------
install -d -o "$KIOSK_USER" -g "$KIOSK_USER" "$KIOSK_HOME/.config/autostart"
cat > "$KIOSK_HOME/.config/autostart/quickscan-kiosk.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Quickscan Kiosk
Exec=/opt/quickscan/kiosk/quickscan-kiosk.sh
X-GNOME-Autostart-enabled=true
EOF
chown "$KIOSK_USER:$KIOSK_USER" "$KIOSK_HOME/.config/autostart/quickscan-kiosk.desktop"

if command -v raspi-config >/dev/null; then
  raspi-config nonint do_boot_behaviour B4 || true   # Desktop mit Auto-Login
  raspi-config nonint do_blanking 1 || true          # Bildschirm nicht abschalten
fi

IP=$(hostname -I | awk '{print $1}')
echo
echo "== Fertig =="
systemctl --no-pager --lines=0 status quickscan || true
echo "Dateifreigabe:  \\\\${IP}\\quickscan   (bzw. smb://${IP}/quickscan)"
echo "Konfiguration:  sudo nano $CONF   danach  sudo systemctl restart quickscan"
echo "Bitte jetzt neu starten:  sudo reboot"
