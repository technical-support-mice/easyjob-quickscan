# Quickscan – Schnell-Entnahme-Liste mit easyjob

Ein Raspberry Pi mit USB-Barcodescanner und Bildschirm. Artikel scannen, und sie erscheinen mit ihrem easyjob-Namen auf einer Liste im Vollbild.

* **1× scannen = rein**, **2× scannen = raus**. Es gibt keine Rückfragen.
* **In easyjob wird nichts gebucht.** Der Pi fragt nur den Artikelnamen zum Barcode ab.
* Die Liste liegt als **CSV-Datei auf einer Netzwerkfreigabe**, damit die entnommenen Artikel später in easyjob nachgebucht werden können.
* Ist easyjob nicht erreichbar, läuft trotzdem alles weiter. Bekannte Namen kommen aus dem Cache, fehlende Namen werden automatisch nachgeladen.

## Was wird gebraucht

| Teil | Hinweis |
|---|---|
| Raspberry Pi 4 oder 5 (ab 2 GB) | mit **Raspberry Pi OS (Desktop)**, Bookworm oder neuer |
| USB-Barcodescanner | arbeitet als Tastatur (HID) und sendet nach jedem Code **Enter** (Werkseinstellung fast aller Scanner) |
| Bildschirm per HDMI | |
| Netzwerk zum easyjob-Server | WebApi-Port, Standard **8008** |
| easyjob-Benutzer für die WebApi | **eigenen Benutzer mit reinen Leserechten** anlegen, z. B. `quickscan` |

## easyjob vorbereiten

1. Prüfen, ob der **easyjob WebApi-Dienst** läuft. Im Browser `http://<easyjob-server>:8008/api.json/Common/GetGlobalWebSettings` öffnen. Kommt JSON zurück, ist die WebApi erreichbar.
2. In easyjob einen Benutzer anlegen, z. B. `quickscan`, der nur Artikel und Geräte **lesen** darf.

Der Pi macht ausschließlich diese zwei Aufrufe:

```
POST /token                                   (Anmeldung, liefert Bearer-Token)
GET  /api.json/Common/BarcodeSearch?id=<Code> (Name zum Barcode)
```

## Installation auf dem Pi

```bash
# Ordner auf den Pi kopieren (USB-Stick, scp, ...) und darin:
cd quickscan
chmod +x install.sh
sudo ./install.sh
sudo reboot
```

Das Skript fragt nach

* der easyjob-Adresse, z. B. `http://easyjob-server:8008`,
* dem easyjob-Benutzer und dem Passwort,
* einem Passwort für die Dateifreigabe. Leer lassen heißt Gastzugriff ohne Passwort.

Danach startet der Pi automatisch in die Vollbild-Liste.

**Wichtig – Tastaturlayout:** easyjob-Barcodes beginnen oft mit `@` (z. B. `@si1`). Scanner und Pi müssen dasselbe Layout nutzen. Den Pi stellt man unter *Einstellungen → Raspberry Pi Configuration → Localisation → Keyboard → Deutsch* ein, den Scanner per Programmier-Barcode aus seinem Handbuch auf *Deutsch*. Kommt statt `@` ein `"` an, passt das Layout nicht.

## Bedienung

| Aktion | Ergebnis |
|---|---|
| Artikel scannen, der nicht auf der Liste ist | grün **REIN** und kurzer hoher Ton |
| Artikel scannen, der schon auf der Liste ist | orange **RAUS** und Ton fallend |
| Barcode ist in easyjob unbekannt | kommt rot als **UNBEKANNT** auf die Liste, mit tiefem Ton. Noch mal scannen nimmt ihn wieder runter |
| easyjob offline | Name aus dem Cache (Hinweis „aus Cache“) oder „easyjob offline“. Der Name wird automatisch nachgeladen, sobald easyjob wieder da ist |
| Barcode **`QUICKSCAN-LEEREN`** scannen | Liste wird ins Archiv kopiert und geleert |

Liest der Scanner denselben Code innerhalb von 2 Sekunden zweimal direkt hintereinander, gilt das als versehentliche Doppel-Lesung und wird ignoriert. Wer einen Artikel sofort wieder rausnehmen will, wartet kurz. Die Zeit ist mit `DEBOUNCE_SECONDS` einstellbar.

Für das Leeren einfach einen Code-128-Barcode mit dem Inhalt `QUICKSCAN-LEEREN` ausdrucken, z. B. mit einem Online-Barcode-Generator, und am Arbeitsplatz aufhängen. Der Inhalt ist in der Konfiguration änderbar.

## Dateifreigabe

Im Windows-Explorer `\\<IP-des-Pi>\quickscan` öffnen, am Mac `smb://<IP-des-Pi>/quickscan`. Benutzer `quickscan`, oder Gast, wenn bei der Installation kein Passwort vergeben wurde. Die Freigabe ist nur lesbar.

| Datei | Inhalt |
|---|---|
| `quickscan_liste.csv` | **aktuelle Liste**: `Barcode;Artikel;Gescannt_am;Status` |
| `protokoll.csv` | jeder Scan mit Zeit und Aktion (rein/raus/geleert) |
| `archiv/liste_JJJJ-MM-TT_HHMMSS.csv` | Stand der Liste bei jedem Leeren |

Die CSV-Dateien sind mit Semikolon getrennt und UTF-8 kodiert, sie öffnen sich in Excel direkt richtig.

**Ablauf zum Nachbuchen:** `quickscan_liste.csv` öffnen und die Artikel in easyjob buchen. Danach `QUICKSCAN-LEEREN` scannen.

## Konfiguration

`sudo nano /etc/quickscan/config.env`, danach `sudo systemctl restart quickscan`. Alle Optionen sind in der Datei erklärt, unter anderem:

* `TITLE` – Überschrift auf dem Bildschirm
* `BIND` – Standard `0.0.0.0`: die Liste ist auch von anderen PCs unter `http://<IP-des-Pi>:8080` sichtbar, aber nur zum Ansehen. Scannen und Leeren geht nur am Pi selbst, außer man setzt `ALLOW_REMOTE_SCAN=1`. `127.0.0.1` heißt: nur am Pi.
* `SCANNER_MODE=evdev` – der Dienst liest den Scanner direkt. Scans gehen dann auch nicht verloren, wenn das Browserfenster einmal den Fokus verliert. `SCANNER_LAYOUT` muss zum Layout des Scanners passen (`de`/`us`).
* `EASYJOB_VERIFY_TLS=0` – bei `https` mit selbstsigniertem Zertifikat

## Fehlersuche

**Zuerst immer:** `sudo /opt/quickscan/tools/diagnose.sh` ausführen. Das Skript zeigt Dienst, Webserver, easyjob-Verbindung, Desktop und Kiosk-Log auf einen Blick, das Passwort wird ausgeblendet.

```bash
sudo ./install.sh                   # nach git pull einfach erneut ausführen, ist gefahrlos
systemctl status quickscan          # läuft der Dienst?
journalctl -u quickscan -f          # Log live (Login-Fehler, easyjob offline ...)
curl -s http://127.0.0.1:8080/api/state | head -c 400
```

* **Webseite geht nicht:** Am Pi `http://127.0.0.1:8080` öffnen. Von einem anderen PC `http://<IP-des-Pi>:8080` öffnen, dafür muss `BIND=0.0.0.0` gesetzt sein.
* **„easyjob offline“ oben rechts:** Adresse und Port in der Konfiguration prüfen, z. B. mit `curl http://easyjob-server:8008/api.json/Common/GetGlobalWebSettings`. Steht im Log `invalid_grant`, stimmen Benutzer oder Passwort nicht.
* **Alles „UNBEKANNT“:** prüfen, ob der Barcode in easyjob genau so hinterlegt ist und ob das Tastaturlayout passt (siehe oben). Hat der easyjob-Benutzer zu wenig Rechte, findet er die Artikel ebenfalls nicht.
* **Kein Vollbild nach dem Neustart:** Das Kiosk-Log `~/.cache/quickscan-kiosk.log` ansehen. Fehlt es, wurde der Autostart nie ausgeführt. Dann prüfen, ob der Pi automatisch in den Desktop startet (`sudo raspi-config` → System Options → Boot / Auto Login → Desktop Autologin). Zum Test lässt sich der Kiosk mit `/opt/quickscan/kiosk/quickscan-kiosk.sh &` im Terminal des Desktops starten.
* **Kiosk beenden:** Der Browser startet nach dem Schließen automatisch neu. Zum Beenden mit `Strg+Alt+T` ein Terminal öffnen, oder per SSH: `pkill -f quickscan-kiosk; pkill chromium`.

## Ohne Pi testen

```bash
python3 tools/mock_easyjob.py 8008 &          # Test-easyjob (Benutzer test/test)
EASYJOB_URL=http://127.0.0.1:8008 EASYJOB_USER=test EASYJOB_PASSWORD=test \
DATA_DIR=/tmp/qs SHARE_DIR=/tmp/qs/share python3 app/quickscan.py
# Browser: http://127.0.0.1:8080  – Barcodes 4001, 4002, @si1 eintippen + Enter
python3 -m unittest discover -s tests          # automatische Tests
```

## Aufbau

```
app/quickscan.py       Webserver, Scan-Logik (rein/raus), Nachlade-Schleife
app/easyjob.py         easyjob-Client (nur Login + BarcodeSearch)
app/store.py           SQLite (Liste, Namens-Cache), CSV-Dateien für die Freigabe
app/scanner_evdev.py   optional: Scanner direkt lesen
app/static/            Vollbild-Anzeige
install.sh             Installation inkl. Dienst, Samba, Kiosk-Autostart
```

Benötigt nur Python 3 aus Raspberry Pi OS, es wird nichts per pip installiert.
