# Quickscan – Schnell-Entnahme-Liste mit easyjob

Ein Raspberry Pi mit USB-Barcodescanner und Bildschirm. Artikel scannen, und sie erscheinen mit ihrem easyjob-Namen auf einer Liste im Vollbild.

* **1× scannen = rein**, **2× scannen = raus**. Es gibt keine Rückfragen.
* Optional mit **Benutzer-Anmeldung**: zuerst den eigenen Benutzer-Ausweis scannen, dann die Artikel. Jeder Eintrag zeigt, wer ihn zuletzt gescannt oder geändert hat.
* **In easyjob wird nichts gebucht.** Der Pi fragt nur den Artikelnamen zum Barcode ab.
* Die Liste liegt als **CSV-Datei auf einer Netzwerkfreigabe**, damit die entnommenen Artikel später in easyjob nachgebucht werden können.
* Ist easyjob nicht erreichbar, läuft trotzdem alles weiter. Bekannte Namen kommen aus dem Cache, fehlende Namen werden automatisch nachgeladen.

## Was wird gebraucht

| Teil | Hinweis |
|---|---|
| Raspberry Pi 4 oder 5 (ab 2 GB) | mit **Raspberry Pi OS** (mit Desktop oder Lite), Bookworm oder neuer |
| USB-Barcodescanner | arbeitet als Tastatur (HID). Ein Enter nach dem Code ist nicht nötig: Ohne Enter gilt der Code nach einer kurzen Pause als vollständig |
| Bildschirm per HDMI | optional als **Touchscreen** (USB-Touch): Antippen eines Artikels zeigt seinen QR-Code und ein Notizfeld, Barcodes lassen sich von Hand eintippen (Bildschirmtastatur), lange Listen per Wischen scrollen |
| Netzwerk zum easyjob-Server | WebApi-Port, Standard **8008** |
| easyjob-Benutzer für die WebApi | **eigenen Benutzer mit reinen Leserechten** anlegen, z. B. `quickscan` |

## easyjob vorbereiten

1. Prüfen, ob der **easyjob WebApi-Dienst** läuft. Im Browser `http://<easyjob-server>:8008/api.json/Common/GetGlobalWebSettings` öffnen. Kommt JSON zurück, ist die WebApi erreichbar.
2. In easyjob einen Benutzer anlegen, z. B. `quickscan`, der nur Artikel und Geräte **lesen** darf.

Der Pi macht ausschließlich Lese-Aufrufe:

```
POST /token                                   (Anmeldung, liefert Bearer-Token)
GET  /api.json/Common/BarcodeSearch?id=<Code> (was ist dieser Barcode?)
GET  /api.json/Items/Details/?id=<IdStockType> (Artikelname bei Geräten)
GET  /api.json/devices/details?id=<Id>        (nur falls IdStockType fehlt)
GET  /api.json/Items/List/?searchtext=<Code>   (Ersatzsuche nach Artikelnummer)
GET  /api.json/Common/GetWebSettings          (Verbindungsprüfung für die LED)
```

Hinweis zu den Antworten: Bei „nicht gefunden“ antwortet easyjob mit `Id 0` und wiederholt den Code als Caption. Bei einem Gerät (`eTable 10`) enthält die Caption Inventar- und Seriennummer. Den Artikelnamen holt Quickscan deshalb über `Additional.IdStockType` aus den Artikeldetails.

## Installation auf dem Pi

Funktioniert mit **Raspberry Pi OS mit Desktop** und mit **Raspberry Pi OS Lite** (ohne Desktop). Der Installer erkennt die Variante selbst:

* **Lite / ohne Desktop:** Die Liste läuft über `cage` + Chromium als eigener Dienst direkt auf dem Bildschirm (`quickscan-kiosk.service`). Ein Desktop ist nicht nötig.
* **Mit Desktop:** Chromium startet beim automatischen Desktop-Login im Vollbild.

```bash
git clone https://github.com/technical-support-mice/easyjob-quickscan
cd easyjob-quickscan
sudo bash install.sh
sudo reboot
```

Das Skript fragt nach

* einem **Admin-Passwort** für den Admin-Bereich (Pflicht, mindestens 6 Zeichen),
* optional nach dem easyjob-Zugang. Mit Enter überspringen und später bequem im Admin-Bereich eintragen,
* einem Passwort für die Dateifreigabe. Leer lassen heißt Gastzugriff ohne Passwort.

**Update:** `cd ~/easyjob-quickscan && git pull && sudo bash install.sh`. Einstellungen bleiben erhalten. Blockiert `git pull` wegen „lokaler Änderungen“, hilft `git checkout -- . && git pull`.

**Wichtig – Tastaturlayout:** easyjob-Barcodes beginnen oft mit `@` (z. B. `@si1`). Im Admin-Bereich muss unter *Scanner* das Layout eingestellt sein, auf das der Scanner programmiert ist. Viele Scanner sind ab Werk auf US eingestellt. Unter „Letzte Eingaben“ sieht man sofort, ob es passt: Kommt statt `@si1` ein `"si1` an, oder sind y und z vertauscht, das andere Layout wählen.

## Admin-Bereich

Im Browser eines PCs im selben Netz `http://<IP-des-Pi>:8080/admin` öffnen und mit dem Admin-Passwort anmelden. Dort kann man:

* unter **Liste** vom PC aus **Barcodes eintragen** und **Notizen schreiben** (siehe „Liste am PC bearbeiten“ unten),
* **easyjob-Zugang** (Adresse, Benutzer, Passwort) eintragen und ändern. Die Änderung gilt sofort, ohne Neustart.
* **Verbindung testen**, optional mit einem Test-Barcode. Die Meldung sagt klar, ob die Adresse falsch ist, easyjob nicht erreichbar ist oder Benutzer/Passwort nicht stimmen.
* die **Überschrift** auf dem Bildschirm ändern und den **Mauszeiger** auf dem Bildschirm ein- oder ausblenden (Standard: sichtbar; wirkt sofort),
* die **Größe des QR-Codes** in cm einstellen, der beim Antippen eines Artikels erscheint (Standard 5 cm; am Bildschirm mit dem Lineal nachmessen und bei Bedarf anpassen),
* den **Display-Standby** einstellen: Bildschirm schwarz nach so vielen Minuten ohne Scan oder Berührung (Standard 10, 0 = nie),
* **Benutzer** anlegen und löschen, **Ausweise drucken**, festlegen, ob die **Anmeldung Pflicht** ist, und nach wie vielen Minuten ohne Scan automatisch **abgemeldet** wird (Standard 2),
* den **Scanner** einstellen (direkt lesen oder über den Browser, Tastaturlayout Deutsch/US) und **live sehen, was der Scanner sendet**: Gerät, Code, Tippgeschwindigkeit, und ob der Scan auf die Liste kam,
* die **Liste als CSV herunterladen** oder **leeren** (sie wird vorher archiviert) und den **Barcode „Liste leeren“ drucken**,
* das **Admin-Passwort ändern**.

Das easyjob-Passwort wird nie angezeigt, nur „gespeichert“. Abgelegt ist es in `/var/lib/quickscan/settings.json`, nur für den Dienst lesbar. Die Verbindung zum Admin-Bereich ist unverschlüsseltes HTTP, deshalb nur im internen Netz nutzen.

### Liste am PC bearbeiten (Webinterface)

Ganz oben im Admin-Bereich steht die aktuelle **Liste**:

* **Barcode eingeben** und Enter (oder „Übernehmen“) wirkt wie ein Scan am Pi: Steht der Code noch nicht auf der Liste, kommt er dazu (rein), sonst wird er ausgetragen (raus). Das Feld bleibt aktiv, man kann also mehrere Codes nacheinander tippen. Ein USB-Scanner am PC funktioniert hier auch.
* **Eintragen als:** Name, der in der Spalte „Benutzer“ (Anzeige, CSV, Protokoll) steht, z. B. der eigene. Ohne Auswahl steht dort „Webinterface“. Die Auswahl merkt sich der Browser. Eine Anmeldung per Ausweis ist am PC nicht nötig; die Anmeldung am Pi bleibt davon unberührt.
* **Stück:** − und + ändern die Menge um 1; man kann die Zahl auch direkt ins Feld tippen (Enter oder Klick daneben speichert).
* **Notiz:** In jeder Zeile steht ein Notizfeld. Enter oder Klick daneben speichert (das Feld leuchtet kurz grün), Esc verwirft die Änderung, leeres Feld = Notiz löschen. Die Tabelle aktualisiert sich alle 2 Sekunden; was man gerade tippt, bleibt dabei erhalten.
* **Austragen** nimmt einen Artikel von der Liste (wie ein zweiter Scan).

Auch die normale Liste `http://<IP-des-Pi>:8080/` funktioniert am PC, sobald dieser Browser im Admin-Bereich angemeldet ist: Tastatur-Button oben rechts, Stückzahl und Notizfeld gehen dann genauso wie am Touchscreen, nur dass die PC-Tastatur mittippt. Ohne Anmeldung erscheint dort stattdessen ein Hinweis mit Link zum Admin-Bereich. So kann niemand im Netz ohne Passwort etwas auf die Liste setzen.

## Bedienung

| Aktion | Ergebnis |
|---|---|
| Artikel scannen, der nicht auf der Liste ist | grün **REIN** und kurzer hoher Ton |
| Artikel scannen, der schon auf der Liste ist | orange **RAUS** und Ton fallend |
| Barcode ist in easyjob unbekannt | kommt rot als **UNBEKANNT** auf die Liste, mit tiefem Ton. Noch mal scannen nimmt ihn wieder runter |
| easyjob offline | Name aus dem Cache (Hinweis „aus Cache“) oder „easyjob offline“. Der Name wird automatisch nachgeladen, sobald easyjob wieder da ist |
| Barcode **`QUICKSCAN-LEEREN`** scannen | Liste wird ins Archiv kopiert und geleert |
| **Benutzer-Ausweis** scannen | Benutzer ist angemeldet (oben rechts mit Restzeit), die folgenden Artikel bekommen seinen Namen |
| eigenen Ausweis erneut scannen oder oben „Abmelden“ antippen | Benutzer ist abgemeldet |
| Artikel scannen, ohne angemeldet zu sein (wenn Anmeldung Pflicht) | rot „Nicht angemeldet“, tiefer Ton, **nichts wird gebucht** |
| Tastatur-Button oben rechts antippen | **Barcode von Hand eingeben**, „Übernehmen“ wirkt wie ein Scan |
| Artikel antippen, dann ins Feld „Notiz“ tippen | **Notiz** schreiben, „Speichern“ – sie steht danach unter dem Artikel |
| Artikel antippen, dann **−** / **+** | **Stückzahl** um 1 ändern; die Zahl antippen = Stückzahl eintippen |

**Bildschirmtastatur:** Für die Eingabe von Hand und die Notizen bringt die Anzeige eine eigene Tastatur mit (deutsches Layout mit Umlauten). ⇧ schreibt den nächsten Buchstaben groß, zweimal schnell ⇧ ist die Feststelltaste, „?123“ schaltet auf Ziffern und Sonderzeichen. „Leeren“ löscht den ganzen Text, „Abbrechen“ schließt ohne zu speichern. Eine angeschlossene echte Tastatur tippt bewusst nicht in diese Felder, weil der Barcode-Scanner auch eine Tastatur ist und sonst in die Notiz schreiben würde.

**Notizen:** Tippt man einen Artikel an, erscheint unter der Zeile neben dem QR-Code ein Feld „Notiz“ (z. B. „an Halle 3 verliehen“). Antippen öffnet die Tastatur, „Speichern“ speichert, „Notiz löschen“ entfernt sie. Die Notiz steht kleiner unter dem Artikelnamen, in der CSV-Liste (Spalte „Notiz“), im Archiv und im Protokoll. Wird der Artikel ausgetragen, steht die Notiz noch in der Zeile „raus“ des Protokolls. Höchstens 200 Zeichen.

**Stückzahl:** Die Spalte „Stück“ zeigt bei jedem Eintrag die Menge, beim Scannen ist sie 1 (mehr als 1 steht gelb und fett da). Für Artikel, die mehrfach mitgehen (z. B. Kabel, Truss), den Artikel antippen: Unter der Zeile steht links „Stück − 1 +“. **+** und **−** ändern die Zahl sofort um 1; tippt man auf die Zahl selbst, öffnet sich die Bildschirmtastatur, dort die Menge eintippen und „Übernehmen“. Erlaubt sind 1 bis 9999, Minus bei 1 tut nichts. Ist die Anmeldung Pflicht, darf nur ein **angemeldeter Benutzer** die Stückzahl ändern: Ohne Anmeldung sind − und + blass, Antippen zeigt „bitte zuerst Benutzer-Ausweis scannen“. Jede Änderung setzt die Zeit bis zur Abmeldung neu, und der Name steht danach in der Spalte „Benutzer“. Ausgetragen wird ein Artikel weiterhin durch einen zweiten Scan, und zwar mit der ganzen Menge. Die Stückzahl steht in der CSV-Liste (Spalte „Anzahl“) und im Protokoll (Zeile „anzahl“ bei jeder Änderung, bei „raus“ die Menge beim Austragen).

**Barcode von Hand eingeben:** Der kleine Tastatur-Button ganz rechts oben öffnet ein Eingabefeld, z. B. für ein unlesbares Etikett. „Übernehmen“ verarbeitet den Code genau wie einen Scan: 1× rein, 2× raus, und mit Benutzer-Anmeldung nur, wenn jemand angemeldet ist.

**Benutzer-Anmeldung:** Sobald im Admin-Bereich Benutzer angelegt sind, meldet man sich vor dem Scannen mit seinem **Benutzer-Ausweis** an. Oben rechts steht dann der Name und die Zeit bis zur automatischen Abmeldung („noch 1:45“). Jeder Scan setzt diese Zeit neu; nach der eingestellten Zeit ohne Scan (Standard 2 Minuten) ist man abgemeldet und muss den Ausweis erneut scannen. Ein anderer Ausweis wechselt direkt den Benutzer. In der Spalte „Benutzer“ (Liste, Admin-Bereich und CSV-Datei) steht bei jedem Eintrag, wer ihn **zuletzt geändert** hat: gescannt, Stückzahl geändert oder Notiz geschrieben. Ändert jemand ohne Anmeldung eine Notiz, bleibt der bisherige Name stehen. Im Protokoll steht jede einzelne Änderung mit Namen.

**Benutzer-Ausweise erzeugen und drucken:** Admin-Bereich → *Benutzer* → Namen eintragen → **Benutzer anlegen**. Der Pi erzeugt einen eindeutigen Barcode (z. B. `QSU-7KMP3R`). Mit **Ausweis drucken** bzw. **Alle Ausweise drucken** öffnet sich eine Druckseite mit Karten im Scheckkartenformat (10 pro A4-Seite): Name, Strichcode (Code 128) und QR-Code mit demselben Inhalt. Beim Drucken „Tatsächliche Größe“ bzw. 100 % wählen, ausschneiden, am besten laminieren. Den Strichcode liest jeder Scanner, den QR-Code nur 2D-Scanner. Hat jemand schon einen Mitarbeiterausweis mit Barcode, kann man beim Anlegen dessen Code eintragen, dann funktioniert dieser Ausweis direkt. Vor dem ersten Einsatz einen gedruckten Ausweis testen: Im Admin-Bereich unter *Scanner* → „Letzte Eingaben“ muss „Benutzer angemeldet“ erscheinen.

**Datum:** Links in jeder Zeile stehen Wochentag, Datum und Uhrzeit des Scans (z. B. „Do 10.12. 08:14“), damit man sieht, seit wann ein Artikel draußen ist.

**Touchscreen oder Maus:** Tippt oder klickt man in der Liste auf einen Artikel, wird die Zeile etwas höher und rechts im Feld „Barcode“ erscheint sein **QR-Code**, etwa 5 × 5 cm groß, z. B. zum Abscannen mit einem Handscanner oder Handy. Er verschwindet durch erneutes Antippen der Zeile, nach 30 Sekunden oder beim nächsten Scan. Die Größe lässt sich im Admin-Bereich einstellen. Der QR-Code wird auf dem Pi erzeugt, dafür ist kein Internet nötig. Ist die Liste länger als der Bildschirm, lässt sie sich mit dem Finger nach oben und unten **scrollen** (oder mit dem Mausrad). Bei jedem neuen Scan und nach einer Minute ohne Berührung springt sie wieder nach oben zu den neuesten Einträgen. Zoomen, seitliches Wischen und Kontextmenü sind im Vollbild abgeschaltet.

**Display-Standby:** Nach 10 Minuten ohne Scan oder Berührung wird der Bildschirm schwarz (im Admin-Bereich einstellbar, 0 = nie). Ein Scan, eine Berührung, ein Mausklick oder eine Mausbewegung schaltet ihn wieder ein. Die erste Berührung weckt nur auf und löst sonst nichts aus. Ob der Touchscreen erkannt wird, zeigt `sudo /opt/quickscan/tools/diagnose.sh` unter „Scanner / Eingabegeräte“.

Oben rechts zeigt eine **Status-LED** die easyjob-Verbindung: **grün** heißt verbunden, **rot blinkend** heißt offline, **gelb** heißt Prüfung läuft, **grau** heißt noch nicht eingerichtet. Der Pi prüft das jede Minute (`HEALTH_SECONDS`). In der Fußzeile stehen die **aktuellen IP-Adressen** des Pi, die Adresse des Admin-Bereichs und der Freigabe sowie der Gerätename.

Liest der Scanner denselben Code innerhalb von 2 Sekunden zweimal direkt hintereinander, gilt das als versehentliche Doppel-Lesung und wird ignoriert. Wer einen Artikel sofort wieder rausnehmen will, wartet kurz. Die Zeit ist mit `DEBOUNCE_SECONDS` einstellbar.

Den Barcode zum Leeren druckt man im Admin-Bereich unter *Liste* → **Barcode „Liste leeren“ drucken** und hängt ihn am Arbeitsplatz auf. Der Inhalt (`QUICKSCAN-LEEREN`) ist in der Konfiguration änderbar.

## Dateifreigabe

Im Windows-Explorer `\\<IP-des-Pi>\quickscan` öffnen, am Mac `smb://<IP-des-Pi>/quickscan`. Benutzer `quickscan`, oder Gast, wenn bei der Installation kein Passwort vergeben wurde. Die Freigabe ist nur lesbar.

| Datei | Inhalt |
|---|---|
| `quickscan_liste.csv` | **aktuelle Liste**: `Barcode;Artikel;Gescannt_am;Status;Benutzer;Notiz;Anzahl` |
| `protokoll.csv` | jeder Scan mit Zeit, Aktion, Benutzer, Notiz und Anzahl (rein/raus/geleert/angemeldet/abgemeldet/abgelehnt/notiz/anzahl) |
| `archiv/liste_JJJJ-MM-TT_HHMMSS.csv` | Stand der Liste bei jedem Leeren |

Die CSV-Dateien sind mit Semikolon getrennt und UTF-8 kodiert, sie öffnen sich in Excel direkt richtig.

**Ablauf zum Nachbuchen:** `quickscan_liste.csv` öffnen und die Artikel in easyjob buchen, bei Mengenartikeln mit der Zahl aus der Spalte „Anzahl“. Danach `QUICKSCAN-LEEREN` scannen.

## Konfiguration

Die easyjob-Zugangsdaten und die Überschrift stellt man am einfachsten im Admin-Bereich ein. Alles andere steht in `sudo nano /etc/quickscan/config.env`, danach `sudo systemctl restart quickscan` ausführen. Alle Optionen sind in der Datei erklärt, unter anderem:

* `TITLE` – Überschrift auf dem Bildschirm
* `QR_SIZE_CM` – Kantenlänge des QR-Codes beim Antippen eines Artikels in cm (Standard 5, erlaubt 2–20, auch im Admin-Bereich einstellbar)
* `DISPLAY_STANDBY_MIN` – Bildschirm schwarz nach so vielen Minuten ohne Aktivität (Standard 10, 0 = nie)
* `REQUIRE_USER` – `1` (Standard): Anmeldung per Benutzer-Ausweis ist Pflicht, sobald Benutzer angelegt sind; `0` = freiwillig
* `USER_TIMEOUT_MIN` – automatische Abmeldung nach so vielen Minuten ohne Scan (Standard 2)
* `BIND` – Standard `0.0.0.0`: die Liste ist auch von anderen PCs unter `http://<IP-des-Pi>:8080` sichtbar. Barcodes eintragen und Notizen schreiben geht dort nur mit Admin-Anmeldung (siehe „Liste am PC bearbeiten“), Leeren nur im Admin-Bereich oder am Pi. `ALLOW_REMOTE_SCAN=1` erlaubt alles ohne Anmeldung (nicht empfohlen). `127.0.0.1` heißt: nur am Pi.
* `SCANNER_MODE` – Standard `evdev`: der Dienst liest den Scanner direkt, egal welches Fenster aktiv ist. `browser` lässt den Scanner ins Browserfenster tippen. Beides lässt sich auch im Admin-Bereich umstellen.
* `EASYJOB_VERIFY_TLS=0` – bei `https` mit selbstsigniertem Zertifikat

## Fehlersuche

**Zuerst immer:** `sudo /opt/quickscan/tools/diagnose.sh` ausführen. Das Skript zeigt Dienst, Webserver, easyjob-Verbindung, Desktop und Kiosk-Log auf einen Blick, das Passwort wird ausgeblendet.

```bash
sudo bash install.sh                   # nach git pull einfach erneut ausführen, ist gefahrlos
systemctl status quickscan          # läuft der Dienst?
journalctl -u quickscan -f          # Log live (Login-Fehler, easyjob offline ...)
curl -s http://127.0.0.1:8080/api/state | head -c 400
```

* **Webseite geht nicht:** Am Pi `http://127.0.0.1:8080` öffnen. Von einem anderen PC `http://<IP-des-Pi>:8080` öffnen, dafür muss `BIND=0.0.0.0` gesetzt sein.
* **„easyjob offline“ oben rechts:** Adresse und Port in der Konfiguration prüfen, z. B. mit `curl http://easyjob-server:8008/api.json/Common/GetGlobalWebSettings`. Steht im Log `invalid_grant`, stimmen Benutzer oder Passwort nicht.
* **Was sendet der Scanner?** `sudo python3 /opt/quickscan/tools/scantest.py` zeigt 15 Sekunden lang jede Taste, die ankommt, mit dem Abstand zwischen den Tasten.
* **Scannen tut nichts:** Admin-Bereich öffnen und im Abschnitt *Scanner* unter „Letzte Eingaben“ nachsehen. Erscheint dort nichts, wird der Scanner nicht erkannt (anderen USB-Port probieren, `sudo /opt/quickscan/tools/diagnose.sh`). Steht dort „zu langsam getippt“, `SCANNER_MAX_GAP_MS` erhöhen. Probe ohne Scanner: `curl -X POST -H 'Content-Type: application/json' -d '{"barcode":"TEST123"}' http://127.0.0.1:8080/api/scan` am Pi muss TEST123 auf die Liste setzen.
* **Barcode wird angezeigt, aber kein Artikelname:** `sudo python3 /opt/quickscan/tools/easyjob_lookup.py <barcode>` zeigt die rohe Antwort von easyjob für diesen Barcode, auch mit dem anderen Tastaturlayout und als Artikelnummer gesucht. Es werden nur Lese-Abfragen gemacht, und Passwörter erscheinen nicht. Quickscan versucht von sich aus: BarcodeSearch, dann Geräte- und Artikeldetails, dann die Artikelsuche (nur bei exakt passender Nummer). Passt der Code nur im anderen Layout (z. B. `"si1` statt `@si1`), korrigiert Quickscan den Eintrag und stellt das Scanner-Layout automatisch um.
* **Alles „UNBEKANNT“:** prüfen, ob der Barcode in easyjob genau so hinterlegt ist und ob das Tastaturlayout passt (siehe oben). Hat der easyjob-Benutzer zu wenig Rechte, findet er die Artikel ebenfalls nicht.
* **Kein Vollbild nach dem Neustart (Lite):** `systemctl status quickscan-kiosk` und `journalctl -u quickscan-kiosk -n 50` ansehen, außerdem das Kiosk-Log `~/.cache/quickscan-kiosk.log`. Von Hand starten: `sudo systemctl restart quickscan-kiosk`.
* **Kein Vollbild nach dem Neustart (Desktop):** Kiosk-Log `~/.cache/quickscan-kiosk.log` ansehen. Fehlt es, wurde der Autostart nie ausgeführt. Dann prüfen, ob der Pi automatisch in den Desktop startet (`sudo raspi-config` → System Options → Boot / Auto Login → Desktop Autologin).
* **Kiosk-Log zeigt `Failed to get the path for 1001`:** Der Ordner `~/.config` gehört nicht dem Benutzer, deshalb kann Chromium sein Profil nicht anlegen. `sudo chown -R $USER: ~/.config && sudo systemctl restart quickscan-kiosk` behebt das. Der Installer korrigiert das inzwischen selbst.
* **Bildschirm schwarz, nur Mauszeiger (Lite):** cage läuft, aber der Browser zeigt nichts. Mit `tail -n 40 ~/.cache/quickscan-kiosk.log` nachsehen, ob Chromium startet oder abstürzt. Stürzt er gleich nach dem Start ab, schaltet das Skript nach zwei Versuchen automatisch auf Software-Rendering um. Bleibt das Bild trotzdem schwarz, Software-Rendering fest einschalten: `touch ~/.config/quickscan-kiosk-nogpu && sudo systemctl restart quickscan-kiosk`.
* **Google-Übersetzungsleiste („German / English“) oben rechts:** Seit dem Update vom 10.12.2026 unterdrückt Quickscan sie dreifach: die Seite ist als „nicht übersetzen“ markiert, Chromium startet auf Deutsch, und der Installer setzt die Chromium-Richtlinie `TranslateEnabled=false` (`/etc/chromium/policies/managed/quickscan.json`). Erscheint sie noch, `git pull && sudo bash install.sh` ausführen. Der Installer startet die Anzeige dabei neu.
* **Konsole am Pi trotz Kiosk:** `Strg+Alt+F2` wechselt auf eine Text-Konsole, `Strg+Alt+F1` zurück zur Liste. SSH geht sowieso.
* **Kiosk vorübergehend beenden:** Lite: `sudo systemctl stop quickscan-kiosk`. Desktop: `pkill -f quickscan-kiosk; pkill chromium`. Der Browser startet sonst nach dem Schließen automatisch neu.

## Ohne Pi testen

```bash
python3 tools/mock_easyjob.py 8008 &          # Test-easyjob (Benutzer test/test)
EASYJOB_URL=http://127.0.0.1:8008 EASYJOB_USER=test EASYJOB_PASSWORD=test \
ADMIN_PASSWORD=test123 DATA_DIR=/tmp/qs SHARE_DIR=/tmp/qs/share python3 app/quickscan.py
# Browser: http://127.0.0.1:8080  – Barcodes 4001, 4002, @si1 eintippen + Enter
python3 -m unittest discover -s tests          # automatische Tests
```

## Aufbau

```
app/quickscan.py       Webserver, Scan-Logik (rein/raus), Nachlade-Schleife
app/easyjob.py         easyjob-Client (nur lesend: Login, BarcodeSearch, Artikel-/Gerätedetails)
app/store.py           SQLite (Liste, Namens-Cache), CSV-Dateien für die Freigabe
app/settings.py        Einstellungen aus dem Admin-Bereich
app/static/admin.*     Admin-Bereich
app/scanner_evdev.py   Scanner direkt lesen (alle Tastatur-Geräte, Handeingabe-Filter)
app/qr.py              QR-Code-Erzeugung (nur Standardbibliothek) für das Antippen am Touchscreen
app/code128.py         Strichcode-Erzeugung (Code 128) für die Benutzer-Ausweise
app/badges.py          Druckseite für Benutzer-Ausweise und den Barcode „Liste leeren“
app/static/keyboard.js Bildschirmtastatur (Eingabe von Hand, Notizen)
app/static/            Vollbild-Anzeige
install.sh             Installation inkl. Dienst, Samba, Kiosk (cage oder Desktop)
systemd/               Dienste (quickscan, quickscan-kiosk für Lite)
tools/diagnose.sh      Diagnose für die Fehlersuche
tools/easyjob_lookup.py  rohe easyjob-Antwort zu einem Barcode anzeigen
tools/scantest.py      rohe Tasten des Scanners anzeigen
tools/mock_easyjob.py  Test-easyjob für Entwicklung und Tests
docs/                  Gesamtdokumentation als PDF
```

**Wer etwas ändern oder erweitern will:** Alles Technische (Datenfluss, Threads, HTTP-API, Datenbank, easyjob-Antwortformate, Schritt-für-Schritt-Anleitungen für typische Erweiterungen, Tests) steht im [Entwickler-Handbuch](ENTWICKLER.md). Jede Datei hat außerdem oben einen deutschen Kommentarblock, der erklärt, wofür sie da ist.

Benötigt nur Python 3 aus Raspberry Pi OS, es wird nichts per pip installiert.
