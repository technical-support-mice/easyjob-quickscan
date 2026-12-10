#!/bin/bash
# =============================================================================
# Quickscan Installer für Raspberry Pi OS (Bookworm/Trixie; mit Desktop ODER Lite ohne Desktop)
# =============================================================================
# Aufruf im Repo-Ordner:   sudo bash install.sh
# Kann beliebig oft erneut ausgeführt werden (z. B. nach git pull = Update).
# Vorhandene Einstellungen (config.env, settings.json, Liste) bleiben erhalten.
#
# Schritte:
#   1. Pakete installieren (python3-evdev, samba, chromium, cage, curl …)
#   2. Programm nach /opt/quickscan kopieren, Systembenutzer "quickscan" anlegen
#   3. Konfiguration /etc/quickscan/config.env anlegen bzw. ergänzen
#      (fragt beim ersten Mal das Admin-Passwort ab; migriert alte Werte:
#       SCANNER_MODE browser -> evdev, BIND 127.0.0.1 -> 0.0.0.0)
#   4. Dienst quickscan.service einrichten und starten
#   5. Samba-Freigabe [quickscan] -> /srv/quickscan (nur lesen; Benutzer
#      "quickscan" mit Passwort oder Gastzugriff, wird beim ersten Mal gefragt)
#   6. Vollbild-Anzeige (inkl. Chromium-Richtlinie gegen die Übersetzungsleiste):
#        mit Desktop  (lightdm vorhanden) -> Autostart-Eintrag für den Benutzer
#        ohne Desktop (Pi OS Lite)        -> quickscan-kiosk.service (cage auf tty1)
#   Am Ende: Zusammenfassung mit Adressen und ggf. Fehlerliste.
#
# Wichtig: Verzeichnisse im Home des Benutzers (~/.config, ~/.cache,
# ~/.local) müssen dem Benutzer gehören, nicht root – sonst startet Chromium
# nicht ("Failed to get the path for 1001"). Der Installer korrigiert das.
set -uo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Bitte mit sudo starten: sudo bash install.sh"; exit 1; fi
SRC="$(cd "$(dirname "$0")" && pwd)"
KIOSK_USER="${SUDO_USER:-}"
if [ -z "$KIOSK_USER" ] || [ "$KIOSK_USER" = root ]; then
  KIOSK_USER=$(getent passwd 1000 | cut -d: -f1)
fi
KIOSK_HOME="$(getent passwd "$KIOSK_USER" | cut -d: -f6)"
CONF=/etc/quickscan/config.env
SETTINGS=/var/lib/quickscan/settings.json
ERRORS=()

step() { echo; echo "---- $* ----"; }
fail() { echo "FEHLER: $*"; ERRORS+=("$*"); }
die()  { echo "ABBRUCH: $*"; exit 1; }
as_user() { sudo -u "$KIOSK_USER" "$@"; }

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
ask_secret() {  # Pflichtfeld, verdeckte Eingabe; Ausgabe auf stdout
  local a=""
  while [ -z "$a" ]; do
    read -rsp "$1: " a </dev/tty; echo >&2
    [ -z "$a" ] && echo "  Bitte einen Wert eingeben (Pflichtfeld)." >&2
  done
  printf '%s' "$a"
}

echo "== Quickscan Installation (Anzeige-Benutzer: $KIOSK_USER) =="
[ -n "$KIOSK_USER" ] && [ -d "$KIOSK_HOME" ] || die "Benutzer nicht gefunden. Bitte als normaler Benutzer mit sudo starten."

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
chmod +x /opt/quickscan/kiosk/*.sh /opt/quickscan/tools/*.sh /opt/quickscan/tools/*.py 2>/dev/null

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
PORT=$(conf_get PORT); PORT=${PORT:-8080}
# Scanner direkt lesen (robuster als Tastatureingabe im Browser)
if [ "$(conf_get SCANNER_MODE)" = "browser" ] && ! grep -qs scanner_mode "$SETTINGS"; then
  conf_set SCANNER_MODE evdev
  echo "Scanner-Eingabe auf „direkt“ (evdev) umgestellt. Zurückstellen im Admin-Bereich möglich."
fi

# Admin-Passwort (Pflicht, solange keins im Admin-Bereich gesetzt wurde)
if [ -z "$(conf_get ADMIN_PASSWORD)" ] && ! grep -qs admin_password_hash "$SETTINGS"; then
  echo "Passwort für den Admin-Bereich festlegen (dort trägt man z. B. die easyjob-Zugangsdaten ein)."
  while :; do
    AP=$(ask_secret "Admin-Passwort (mind. 6 Zeichen)")
    [ ${#AP} -ge 6 ] && break
    echo "  Zu kurz." >&2
  done
  conf_set ADMIN_PASSWORD "$AP"
fi

# easyjob-Zugang: optional hier, sonst im Admin-Bereich
URL=$(conf_get EASYJOB_URL)
if ! grep -qs easyjob_url "$SETTINGS" && { [ -z "$URL" ] || [ "$URL" = "http://easyjob-server:8008" ]; }; then
  echo
  echo "easyjob-Zugang jetzt eintragen, oder Enter drücken und später im Admin-Bereich eintragen."
  read -rp "easyjob WebApi-Adresse (z. B. http://192.168.1.10:8008): " URL </dev/tty
  if [ -n "$URL" ]; then
    [[ "$URL" =~ ^https?:// ]] || URL="http://$URL"
    conf_set EASYJOB_URL "${URL%/}"
    read -rp "easyjob Benutzer (nur Leserechte empfohlen): " EJU </dev/tty
    [ -n "$EJU" ] && conf_set EASYJOB_USER "$EJU"
    read -rsp "easyjob Passwort: " EJP </dev/tty; echo
    [ -n "$EJP" ] && conf_set EASYJOB_PASSWORD "$EJP"
  else
    conf_set EASYJOB_URL ""
  fi
fi
chown root:quickscan "$CONF"
chmod 0640 "$CONF"

# ---- Dienst ----------------------------------------------------------------
step "Dienst einrichten und starten"
cp "$SRC/systemd/quickscan.service" /etc/systemd/system/quickscan.service
systemctl daemon-reload
systemctl enable quickscan || fail "systemctl enable quickscan"
systemctl restart quickscan || fail "systemctl restart quickscan"
ok=0
for i in $(seq 1 15); do
  if curl -fs -o /dev/null "http://127.0.0.1:$PORT/api/state"; then ok=1; break; fi
  sleep 1
done
if [ $ok = 1 ]; then
  echo "Dienst läuft. easyjob-Status: $(curl -s "http://127.0.0.1:$PORT/api/state" | python3 -c 'import sys,json;print(json.load(sys.stdin)["easyjob"])' 2>/dev/null)"
else
  fail "Dienst antwortet nicht. Log: sudo journalctl -u quickscan -n 50"
  journalctl -u quickscan -n 20 --no-pager
fi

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
  cat >> "$SMB" <<SMBEOF

[quickscan]
   comment = Quickscan Schnell-Entnahme (nur lesen)
   path = /srv/quickscan
   browseable = yes
   read only = yes
   $ACCESS
   veto files = /*.tmp/
   delete veto files = no
SMBEOF
fi
systemctl enable smbd >/dev/null 2>&1
systemctl restart smbd || fail "Samba startet nicht"

# ---- Vollbild-Anzeige ------------------------------------------------------
KIOSK=/opt/quickscan/kiosk/quickscan-kiosk.sh
usermod -aG video,render,input "$KIOSK_USER" 2>/dev/null
# Benutzerordner müssen dem Benutzer gehören (ältere Installer-Versionen haben
# ~/.config als root angelegt -> Chromium startet nicht: "Failed to get the path for 1001")
for d in .config .cache .local; do
  [ -e "$KIOSK_HOME/$d" ] && chown -R "$KIOSK_USER:$(id -gn "$KIOSK_USER")" "$KIOSK_HOME/$d"
done
as_user mkdir -p "$KIOSK_HOME/.config" "$KIOSK_HOME/.cache"

# Chromium-Richtlinie: keine Google-Übersetzungsleiste (verdeckte sonst oben
# rechts Uhr und LED). Gilt für das ganze System, also auch für Chromium am Desktop.
for pol in /etc/chromium/policies/managed /etc/chromium-browser/policies/managed; do
  [ "$pol" = /etc/chromium-browser/policies/managed ] && [ ! -d /etc/chromium-browser ] && continue
  install -d -m 0755 "$pol"
  printf '{\n  "TranslateEnabled": false\n}\n' > "$pol/quickscan.json"
  chmod 0644 "$pol/quickscan.json"
done

if [ -x /usr/sbin/lightdm ]; then
  # ===== Variante A: Raspberry Pi OS mit Desktop -> Autostart beim Desktop-Login
  KIOSK_MODE="Desktop-Autostart"
  step "Vollbild über den Desktop (Benutzer $KIOSK_USER)"
  systemctl disable quickscan-kiosk.service >/dev/null 2>&1
  as_user mkdir -p "$KIOSK_HOME/.config/autostart"
  printf '[Desktop Entry]\nType=Application\nName=Quickscan Kiosk\nExec=%s\nX-GNOME-Autostart-enabled=true\n' "$KIOSK" \
    | as_user tee "$KIOSK_HOME/.config/autostart/quickscan-kiosk.desktop" >/dev/null
  # labwc: nur ergänzen, wenn schon eine eigene autostart-Datei existiert
  # (eine neue Datei würde die System-Autostart-Datei samt Taskleiste ersetzen)
  LABWC="$KIOSK_HOME/.config/labwc/autostart"
  if [ -f "$LABWC" ] && ! grep -q quickscan-kiosk "$LABWC"; then
    echo "$KIOSK &" | as_user tee -a "$LABWC" >/dev/null
  fi
  WAYFIRE="$KIOSK_HOME/.config/wayfire.ini"
  if [ -f "$WAYFIRE" ] && ! grep -q quickscan-kiosk "$WAYFIRE"; then
    if grep -q '^\[autostart\]' "$WAYFIRE"; then
      sed -i "/^\[autostart\]/a quickscan = $KIOSK" "$WAYFIRE"
    else
      printf '\n[autostart]\nquickscan = %s\n' "$KIOSK" >> "$WAYFIRE"
    fi
  fi
  if command -v raspi-config >/dev/null; then
    raspi-config nonint do_boot_behaviour B4 || fail "Desktop-Autologin nicht gesetzt (sudo raspi-config → System Options → Boot / Auto Login)"
    raspi-config nonint do_blanking 1 || true
  fi
else
  # ===== Variante B: ohne Desktop (Raspberry Pi OS Lite) -> cage + Chromium als Dienst auf tty1
  KIOSK_MODE="cage-Kiosk ohne Desktop"
  step "Vollbild ohne Desktop (cage + Chromium direkt auf dem Bildschirm, Benutzer $KIOSK_USER)"
  apt-get install -y cage fonts-dejavu-core || fail "cage konnte nicht installiert werden"
  apt-get install -y xwayland >/dev/null 2>&1 || true   # Fallback für X11-Programme
  python3 /opt/quickscan/tools/make_hidden_cursor.py /opt/quickscan/kiosk/icons || true
  rm -f "$KIOSK_HOME/.config/autostart/quickscan-kiosk.desktop"
  cp "$SRC/systemd/quickscan-kiosk.pam" /etc/pam.d/quickscan-kiosk
  sed "s/@KIOSK_USER@/$KIOSK_USER/" "$SRC/systemd/quickscan-kiosk.service" \
    > /etc/systemd/system/quickscan-kiosk.service
  systemctl daemon-reload
  systemctl set-default graphical.target
  systemctl enable quickscan-kiosk.service || fail "Kiosk-Dienst konnte nicht aktiviert werden"
  # sofort (neu) starten – außer der Installer läuft selbst auf tty1
  if [ "$(tty 2>/dev/null)" != /dev/tty1 ]; then
    systemctl restart quickscan-kiosk.service || fail "Kiosk-Dienst startet nicht (journalctl -u quickscan-kiosk)"
  fi
fi

# Git soll Dateirechte (chmod +x) nicht als Änderung werten, sonst blockiert git pull
if [ -d "$SRC/.git" ]; then
  sudo -u "$(stat -c %U "$SRC")" git -C "$SRC" config core.fileMode false 2>/dev/null
fi

# ---- Ergebnis --------------------------------------------------------------
IP=$(hostname -I | awk '{print $1}')
echo
echo "================ Ergebnis ================"
echo "Vollbild:          $KIOSK_MODE (startet nach dem Neustart)"
echo "Liste im Browser:  http://$IP:$PORT        (von anderen PCs nur ansehen)"
echo "Admin-Bereich:     http://$IP:$PORT/admin  (easyjob-Zugang, Verbindungstest, Liste leeren)"
echo "Dateifreigabe:     \\\\$IP\\quickscan   bzw.  smb://$IP/quickscan"
echo "Diagnose:          sudo /opt/quickscan/tools/diagnose.sh"
if [ ${#ERRORS[@]} -gt 0 ]; then
  echo
  echo "Es gab Probleme:"
  for e in "${ERRORS[@]}"; do echo "  - $e"; done
fi
echo
echo "Jetzt neu starten:  sudo reboot"
