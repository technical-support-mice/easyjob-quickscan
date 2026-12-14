# Quickscan – Entwickler-Handbuch

Dieses Dokument richtet sich an alle, die Quickscan ändern oder erweitern wollen. Es erklärt, wo was steckt, wie die Teile zusammenspielen und wie man typische Erweiterungen umsetzt. Bedienung und Installation stehen in der [README.md](README.md).

Grundsätze des Projekts:

* **Nur Python-Standardbibliothek** im Dienst (http.server, urllib, sqlite3, json). Einzige Ausnahme ist `python3-evdev` fürs direkte Scanner-Lesen, ein Debian-Paket. Kein pip, kein venv.
* **Kein Build-Schritt** in der Weboberfläche: reines HTML, CSS und JavaScript ohne Framework.
* **easyjob wird nur gelesen.** Es gibt keinen einzigen schreibenden Aufruf. Neue easyjob-Funktionen dürfen ausschließlich GET-Abfragen sein.
* **Keine Rückfragen beim Scannen.** Jeder Scan wird sofort verarbeitet, Fehler werden angezeigt, aber nie mit einem Dialog.
* **Passwörter tauchen nirgends im Klartext auf** (Log, Diagnose, API-Antworten, Doku).

---

## 1. Überblick

```
                      ┌─────────────────────────── Raspberry Pi ───────────────────────────┐
 USB-Scanner ──evdev──┤ scanner_evdev.py ─┐                                                │
                      │                   ├─► Quickscan.scan() ──► store.py ──► SQLite     │
 Chromium-Kiosk ──────┤ app.js (Fallback)─┘        │                  │                    │
   (index.html)  ◄────┤ GET /api/state (0,7 s)     │                  └──► CSV ──► Samba ──┼──► PC (\\pi\quickscan)
                      │                            ▼                                       │
 PC-Browser ──────────┤ /admin  ──► /api/admin/*   easyjob.py ──── GET ────────────────────┼──► easyjob WebApi
                      └────────────────────────────────────────────────────────────────────┘
```

Ablauf eines Scans:

1. Der Scanner tippt den Code wie eine Tastatur. `scanner_evdev.py` liest die Tasten direkt vom Kernel, setzt sie mit dem eingestellten Layout (de/us) zu einem Code zusammen und ruft `Quickscan.scan(code)` auf.
2. `scan()` entscheidet unter einer Sperre (`self.lock`):
   * gleicher Code innerhalb von `DEBOUNCE_SECONDS` noch mal: **ignoriert** (Doppel-Lesung),
   * Benutzer-Ausweis (Tabelle `users`): **anmelden**, Benutzer wechseln oder (eigener Ausweis erneut) **abmelden**,
   * Leeren-Barcode (`CLEAR_BARCODES`): Liste **archivieren und leeren**,
   * Anmeldung Pflicht, aber niemand angemeldet: **abgelehnt** (nichts gebucht),
   * schon auf der Liste: **raus**,
   * sonst: **rein**, mit Status `pending` bzw. `cached`.
   Jeder Eintrag bekommt den Namen des angemeldeten Benutzers (Spalte `user`), und jeder Scan verlängert dessen Anmeldung.
3. Für neue Einträge holt ein kurzer Hintergrund-Thread (`_resolve`) den Namen aus easyjob. Ist der Code unbekannt, probiert `_try_other_layout` das andere Tastaturlayout.
4. `store.py` schreibt nach jeder Änderung die CSV-Dateien neu.
5. Die Anzeige fragt alle 0,7 s `/api/state` ab und zeichnet neu, wenn sich etwas geändert hat.

---

## 2. Dateien

| Datei | Inhalt | Wann anfassen? |
|---|---|---|
| `app/quickscan.py` | Hauptprogramm: Konfiguration (`Config`), Logik (`Quickscan`), HTTP-Server (`make_handler`), Start (`main`) | neue Endpunkte, Ablauf beim Scannen, neue Einstellungen |
| `app/easyjob.py` | lesender easyjob-Client: Anmeldung, Barcode-Suche, Namensermittlung, Verbindungstest | andere easyjob-Felder, neue Ersatzwege für Namen |
| `app/store.py` | SQLite (Liste, Cache, Protokoll) und CSV-Dateien | neue CSV-Spalten, neue Statuswerte |
| `app/settings.py` | Admin-Einstellungen (`settings.json`), Admin-Passwort (PBKDF2) | neue Einstellung im Admin-Bereich |
| `app/scanner_evdev.py` | Scanner direkt lesen: Tastaturlayouts, Decoder, Geräteerkennung | neues Layout, anderes Scannerverhalten |
| `app/qr.py` | QR-Code-Erzeuger (Byte-Modus, Stufe M, Versionen 1–10) und SVG-Ausgabe | größere Inhalte (Tabelle `_EC_M` erweitern), anderes Aussehen |
| `app/code128.py` | Code-128-Erzeuger (Zeichensätze B und C) und SVG-Ausgabe | – |
| `app/badges.py` | Druckseite für Benutzer-Ausweise und den Barcode „Liste leeren“ (Scheckkartenformat, 10 pro A4-Seite) | Aussehen der Ausweise |
| `app/static/index.html`, `app.js`, `style.css` | Vollbild-Anzeige | Aussehen, Töne, Banner |
| `app/static/keyboard.js` | Bildschirmtastatur (`OSK.open/close/isOpen`), deutsches Layout | weitere Tasten, anderes Layout |
| `app/static/admin.html`, `admin.js`, `admin.css` | Admin-Bereich | neue Formularfelder |
| `install.sh` | Installation und Update (Pakete, Dienst, Samba, Kiosk) | neue Pakete, neue Dateien auf dem Pi |
| `config.example.env` | Vorlage und Beschreibung aller Optionen | jede neue Option hier eintragen |
| `systemd/quickscan.service` | Hauptdienst | Rechte, Startparameter |
| `systemd/quickscan-kiosk.service`, `.pam` | Vollbild ohne Desktop (cage auf tty1) | Kiosk-Verhalten unter Pi OS Lite |
| `kiosk/quickscan-kiosk.sh` | startet Chromium im Vollbild, mit Neustart-Schleife und Log | Browser-Parameter |
| `tools/diagnose.sh` | sammelt alle Infos zur Fehlersuche (Passwörter ausgeblendet) | neue Prüfpunkte |
| `tools/easyjob_lookup.py` | zeigt rohe easyjob-Antworten zu einem Barcode | – |
| `tools/scantest.py` | zeigt rohe Tasten des Scanners | – |
| `tools/mock_easyjob.py` | nachgebauter easyjob-Server für Tests | neue easyjob-Antwortformate nachbilden |
| `tests/` | Ende-zu-Ende-Tests und Decoder-Tests | bei jeder Änderung erweitern |

---

## 3. Laufzeit auf dem Pi

| Pfad | Inhalt | Besitzer/Rechte |
|---|---|---|
| `/opt/quickscan/` | Programm (Kopie aus dem Repo, wird bei jeder Installation ersetzt) | root |
| `/etc/quickscan/config.env` | Konfiguration | root:quickscan 0640 |
| `/var/lib/quickscan/quickscan.db` | SQLite-Datenbank | quickscan |
| `/var/lib/quickscan/settings.json` | Einstellungen aus dem Admin-Bereich | quickscan 0600 |
| `/srv/quickscan/` | Samba-Freigabe mit den CSV-Dateien | quickscan, 2775 |
| `~/.cache/quickscan-kiosk.log` | Log des Kiosk-Skripts | Pi-Benutzer |
| `~/.config/quickscan-chromium/` | Chromium-Profil des Kiosks | Pi-Benutzer |
| `/etc/chromium/policies/managed/quickscan.json` | Chromium-Richtlinie `TranslateEnabled=false` (keine Übersetzungsleiste) | root 0644 |

Dienste:

* `quickscan.service` läuft als Systembenutzer `quickscan` (Gruppe `input` für den Scanner). Log: `journalctl -u quickscan -f`.
* `quickscan-kiosk.service` gibt es nur ohne Desktop. Er startet `cage` mit Chromium auf tty1 als Pi-Benutzer.
* Mit Desktop startet stattdessen `~/.config/autostart/quickscan-kiosk.desktop` das Kiosk-Skript.

Ein Update ist immer `git pull && sudo bash install.sh`. Der Installer ist idempotent und lässt Konfiguration, Einstellungen und Liste in Ruhe.

---

## 4. Threads im Dienst

| Thread | Aufgabe | Takt |
|---|---|---|
| HTTP-Server (`ThreadingHTTPServer`) | ein Thread pro Anfrage | – |
| `_retry_loop` | beim Start alle Einträge ohne sicheren Namen neu nachschlagen, danach fehlende Namen (`pending`, `offline`, `cached`) nachladen | `RETRY_SECONDS`, sofort bei `wake` |
| `_health_loop` | easyjob anpingen (für die LED), bei „wieder online“ `_retry_loop` wecken | `HEALTH_SECONDS` |
| `ScannerReader._run` | Eingabegeräte lesen, alle 3 s nach neuen Geräten suchen | laufend |
| `_resolve` (kurzlebig) | Namen für einen frisch gescannten Code holen | pro Scan |

Gemeinsame Daten schützen: `Quickscan.lock` (Reihenfolge der Scans), `Store.lock` (RLock, Datenbank), `EasyjobClient._lock` (Token und Anfragen), `Settings.lock`.

---

## 5. HTTP-Schnittstelle

| Methode | Pfad | Zweck | Schutz |
|---|---|---|---|
| GET | `/` | Vollbild-Anzeige | – |
| GET | `/admin` | Admin-Bereich | – |
| GET | `/api/state` | Liste und Status für die Anzeige, dazu `edit` für diesen Browser | – |
| GET | `/quickscan_liste.csv` | aktuelle Liste als CSV | – |
| GET | `/api/qr.svg?code=…` | QR-Code des Barcodes als SVG (Antippen am Touchscreen), 400 bei fehlendem oder zu langem Code | – |
| POST | `/api/scan` | `{"barcode": "…"}`, Ergebnis `added`, `removed`, `ignored`, `cleared`, `login`, `logout` oder `rejected` | nur vom Pi selbst* ** |
| POST | `/api/clear` | Liste leeren | nur vom Pi selbst* |
| POST | `/api/user/logout` | angemeldeten Benutzer abmelden („Abmelden“ auf der Anzeige) | nur vom Pi selbst* |
| POST | `/api/note` | `{"barcode": "…", "note": "…"}` Notiz setzen, leer = löschen; 404, wenn nicht auf der Liste | nur vom Pi selbst* ** |
| POST | `/api/qty` | `{"barcode": "…", "delta": ±1}` oder `{"barcode": "…", "qty": n}` Stückzahl ändern, Ergebnis `{"qty": n}` (1…9999); 400 bei beidem/keinem/keiner Zahl, 404, wenn nicht auf der Liste | nur vom Pi selbst* ** |
| GET | `/api/admin/session` | angemeldet? Admin eingerichtet? | – |
| POST | `/api/admin/login` | `{"password": "…"}`, setzt Cookie `qs_admin` | – |
| POST | `/api/admin/logout` | abmelden | Sitzung |
| GET/POST | `/api/admin/settings` | Einstellungen lesen/speichern (Teil-Updates erlaubt) | Sitzung |
| POST | `/api/admin/test` | Verbindungstest mit Formularwerten, optional mit Barcode | Sitzung |
| GET | `/api/admin/scanner` | erkannte Geräte, letzte Eingaben, Layout-Hinweis | Sitzung |
| POST | `/api/admin/password` | `{"old": "…", "new": "…"}` | Sitzung |
| POST | `/api/admin/clear` | Liste leeren (mit Archiv) | Sitzung |
| GET | `/api/admin/users` | Benutzerliste und wer gerade angemeldet ist | Sitzung |
| POST | `/api/admin/users` | `{"name": "…", "barcode": "…"}` anlegen; leerer Barcode = automatisch `QSU-XXXXXX` | Sitzung |
| POST | `/api/admin/users/delete` | `{"id": …}` löschen (meldet ihn ab, falls angemeldet) | Sitzung |
| GET | `/admin/ausweise?ids=1,2` | Druckseite (HTML) für Ausweise, ohne `ids` alle; `?clear=1` = Barcode „Liste leeren“ | Sitzung, sonst Weiterleitung zu `/admin` |
| POST | `/api/admin/scan` | `{"barcode": "…", "user_id": …}` Barcode wie ein Scan eintragen (Webinterface); zusätzliches Ergebnis `badge` (Ausweis-Code), 400 bei unbekannter `user_id` | Sitzung |
| POST | `/api/admin/note` | `{"barcode": "…", "note": "…", "user_id": …}` Notiz setzen (Webinterface) | Sitzung |
| POST | `/api/admin/qty` | wie `/api/qty`, dazu `user_id` (Webinterface) | Sitzung |

\* außer `ALLOW_REMOTE_SCAN=1`. \*\* Von einem anderen Rechner auch mit Sitzung: dann genau wie `/api/admin/scan`, `/api/admin/note` bzw. `/api/admin/qty`; ohne Sitzung 403 mit `"login": true`. Alle POSTs müssen `Content-Type: application/json` haben (Schutz gegen CSRF). Das Cookie ist `HttpOnly` und `SameSite=Strict` und gilt 8 Stunden (`SESSION_HOURS`).

Felder von `/api/state`: `version`, `title`, `show_cursor`, `qr_size_cm`, `standby_min`, `activity` (zählt jeden Scan, weckt die Anzeige), `user` (`name`, `remaining_s`, `timeout_s` oder `null`), `require_user`, `users_active`, `items[]` (`barcode`, `name`, `status`, `scanned_at`, `user`, `note`, `qty`), `count`, `easyjob` (`online`, `offline`, `unbekannt` oder `nicht konfiguriert`), `last_event` (`type` = `added`, `removed`, `cleared`, `login`, `logout`, `timeout` oder `need_user`; `barcode`, `name`, `user`, `id`, `status`), `browser_scanner`, `scan_end_timeout_ms`, `scan_max_gap_ms`, `ips[]`, `hostname`, `port`, `edit` (`pi` = der Pi selbst oder `ALLOW_REMOTE_SCAN=1`, `web` = anderer Rechner mit Admin-Sitzung, `login` = anderer Rechner ohne Sitzung).

---

## 6. Datenbank und Statuswerte

`/var/lib/quickscan/quickscan.db` (SQLite im WAL-Modus):

| Tabelle | Spalten | Zweck |
|---|---|---|
| `items` | `barcode` (PK), `name`, `status`, `scanned_at`, `user`, `note`, `qty` | aktuelle Liste; `user` = wer zuletzt geändert hat (Scan, Stückzahl, Notiz; `COALESCE`: ohne bekannten Benutzer bleibt der alte Name), `note` = Notiz, `qty` = Stückzahl (leer = 1) |
| `cache` | `barcode` (PK), `name`, `updated_at` | Artikelnamen, damit es auch offline Namen gibt |
| `log` | `id`, `ts`, `action`, `barcode`, `name`, `user`, `note`, `qty` | jede Aktion (rein, raus, geleert, korrigiert, angemeldet, abgemeldet, abgelehnt, notiz, anzahl, Benutzer angelegt/gelöscht); bei „raus“ stehen die letzte Notiz und die Stückzahl mit drin, bei „rein“ 1, bei „anzahl“ die neue Zahl |
| `users` | `id` (PK), `name`, `barcode` (eindeutig, Groß-/Kleinschreibung egal), `created` | Benutzer mit Ausweis-Barcode |
| `meta` | `key` (PK), `value` | interne Versionen, z. B. `cache_version` |

Statuswerte eines Listeneintrags:

| Status | Bedeutung | Anzeige | wird nachgeladen? |
|---|---|---|---|
| `pending` | Name wird gerade geladen | „lädt …“ | ja |
| `ok` | Name aus easyjob | nur der Name | nein |
| `cached` | easyjob offline, Name aus dem Cache | „aus Cache“ | ja |
| `offline` | easyjob offline, kein Name bekannt | „easyjob offline“ | ja |
| `unknown` | easyjob kennt den Barcode nicht | rot „UNBEKANNT“ | nur beim Neustart oder nach geänderten Einstellungen |

Wird das Format der Cache-Namen ungültig (wie beim Umstieg auf echte Artikelnamen), erhöht man `Store.CACHE_VERSION`. Beim nächsten Start wird der Cache dann geleert.

CSV-Dateien in `/srv/quickscan`: Semikolon als Trenner, UTF-8 mit BOM (Excel), atomar geschrieben über eine `.tmp`-Datei. Die `.tmp`-Dateien blendet Samba per `veto files` aus.

---

## 7. Einstellungen und ihr Vorrang

1. **`settings.json`** (im Admin-Bereich gespeichert) – gewinnt immer.
2. **`/etc/quickscan/config.env`** – wird von `quickscan.py` wörtlich gelesen (nicht über systemd, damit `$`, `"` und `\` in Passwörtern erhalten bleiben).
3. **Standardwerte** im Code (`Config.__init__`).

Nur die Schlüssel in `settings.EDITABLE` sind im Admin-Bereich änderbar. Das Admin-Passwort steht beim ersten Mal als `ADMIN_PASSWORD` in `config.env`. Sobald es im Admin-Bereich geändert wird, steht nur noch ein PBKDF2-Hash (`admin_password_hash`) in `settings.json`, und der Wert aus `config.env` wird ignoriert.

---

## 8. easyjob: so antwortet der echte Server

Alle Aufrufe tragen den Header `ej-webapi-client: ThirdParty`. Anmeldung mit `POST /token` (`grant_type=password`, `username`, `password`). Das Bearer-Token wird wiederverwendet. Bei HTTP 401 meldet sich der Client einmal neu an.

`GET /api.json/Common/BarcodeSearch?id=<Code>`:

| Fall | Antwort | Bedeutung für Quickscan |
|---|---|---|
| nicht gefunden | `{"Id": 0, "eTable": 0, "Caption": "<der Code>"}` | **kein Treffer!** Die Caption ist nur ein Echo. `real_hits()` filtert das heraus |
| Gerät | `{"Id": 658, "eTable": 10, "Caption": "1000113.00 #38 - 2150B1291 (@si658)", "Additional": {"IdStockType": 117}}` | Caption enthält Nummer und Seriennummer, **nicht** den Namen |
| Artikel | `{"Id": …, "eTable": 2, "Caption": "Name"}` | Caption ist der Name |

Reihenfolge der Namensermittlung (`EasyjobClient.lookup`):

1. Treffer mit `Additional.IdStockType`: `GET /api.json/Items/Details/?id=<IdStockType>` liefert die `Caption` als Artikelname.
2. Gerät (eTable 10) ohne IdStockType: `GET /api.json/devices/details?id=<Id>`, daraus `StockType`, dann wie 1.
3. sonst die Caption des Treffers, wenn sie nicht nur den Code wiederholt.
4. Notlösung: die Geräte-Caption (besser als gar nichts).
5. kein Treffer: `GET /api.json/Items/List/?searchtext=<Code>`, nur bei **exakt** gleicher Artikelnummer.

Fehlerbehandlung: Netzwerkfehler, 5xx und **fehlgeschlagene Anmeldung** ergeben `offline` (wird nachgeladen), nicht `unknown`. Sonst würde ein falsches Passwort alle Artikel als unbekannt markieren.

Verbindungstest für die LED: `GET /api.json/Common/GetWebSettings`.

Werkzeug zum Nachsehen: `sudo python3 /opt/quickscan/tools/easyjob_lookup.py '<barcode>'`.

---

## 9. Scanner direkt lesen (evdev)

* `ScannerReader` überwacht alle Eingabegeräte mit Enter-Taste (Scanner und Tastaturen), ohne sie exklusiv zu belegen.
* `KeyDecoder` setzt Tasten zu Zeichen zusammen (Umschalt, AltGr, Ziffernblock). Ein Code ist fertig bei Enter/Tab oder nach `SCANNER_END_TIMEOUT_MS` Pause (Scanner ohne Enter, z. B. Symbol ab Werk).
* `is_scanner_speed` verwirft langsame Eingaben (`SCANNER_MAX_GAP_MS`), damit jemand an einer angesteckten Tastatur nichts auf die Liste tippt.
* `translate(code, von, nach)` rechnet einen Code von einem Layout ins andere um. Das nutzt `_try_other_layout`. Findet easyjob den umgerechneten Code, wird der Eintrag umbenannt und das Layout dauerhaft umgestellt.
* Im Modus `browser` läuft der Leser trotzdem mit (für die Live-Anzeige im Admin-Bereich), bucht aber nichts.

---

## 10. Typische Erweiterungen

### Neue Einstellung im Admin-Bereich

1. `app/settings.py`: Schlüssel in `EDITABLE` aufnehmen.
2. `app/quickscan.py`: Standardwert in `Config.env_settings` (aus `config.env` gelesen), Speichern in `Quickscan.admin_save()` (Wert prüfen!), Ausgabe in `admin_settings()`.
3. `app/static/admin.html`: Feld mit passender `id`.
4. `app/static/admin.js`: in `formValues()` und `loadSettings()` ergänzen.
5. `config.example.env`: Option mit Kommentar eintragen. Der Installer ergänzt neue Zeilen automatisch in bestehenden Installationen.
6. Test in `tests/test_quickscan.py`.

### Neue Option nur in config.env

`Config.__init__` um `env("NAME", "Standard")` ergänzen und in `config.example.env` beschreiben. Kommentare immer in eine eigene Zeile schreiben, nie hinter den Wert.

### Neuer HTTP-Endpunkt

In `make_handler()` in `do_GET` oder `do_POST` bzw. `_admin_post` einen Zweig ergänzen. Admin-Endpunkte unter `/api/admin/` bekommen die Sitzungsprüfung automatisch. Endpunkt in die Liste im Kommentarblock „HTTP-Schnittstelle“ und in dieses Handbuch eintragen.

### Neue CSV-Spalte

`store.py`: `CSV_HEADER` und `_csv_text()` anpassen. Falls ein neues Feld gespeichert werden muss: Spalte in `_migrate_columns()` per `ALTER TABLE` nachrüsten (bestehende Datenbanken!) und neue Spalten in der CSV hinten anhängen.

### Neues Tastaturlayout

`scanner_evdev.py`: Eintrag in `_LAYOUTS` (Taste auf normal/Umschalt), ggf. AltGr-Tabelle. `scanner_layout` in `admin_save()` erlauben, Option in `admin.html` ergänzen, Test in `tests/test_scanner_decoder.py`.

### Anderes easyjob-Antwortformat

Antwort mit `tools/easyjob_lookup.py` ansehen, in `tools/mock_easyjob.py` nachbilden, Test schreiben, dann `_name_from_search()` in `easyjob.py` erweitern. Nie schreibende Endpunkte benutzen.

### Touchscreen und QR-Code

Antippen am Touchscreen und Mausklick kommen im Browser beide als `click` an. Der Mauszeiger ist sichtbar; die Admin-Einstellung `show_cursor` (bzw. `SHOW_CURSOR` in config.env) blendet ihn über die CSS-Klasse `body.hide-cursor` aus, ohne Neustart. `app.js` hängt den Listener an `<tbody id="list">` (die Zeilen werden bei jedem Neuzeichnen ersetzt) und liest den Barcode aus `data-code`. Der QR-Code erscheint nicht als eigenes Fenster, sondern in der angetippten Zeile rechts im Feld „Barcode“: `openQr(code)` lädt `/api/qr.svg?code=…` einmal per `fetch`, merkt sich das Bild als `blob:`-URL (`qrUrl`) und den Barcode (`openCode`) und zeichnet die Liste neu. `render()` gibt der offenen Zeile die Klasse `open` und setzt in die Barcode-Zelle `<div class="codecell">` mit Text und `<img class="rowqr">`; weil das Bild aus der `blob:`-URL kommt, flackert beim Neuzeichnen (alle 2 s und bei jedem Scan) nichts. `closeQr()` gibt die URL frei. Geschlossen wird durch erneutes Antippen derselben Zeile, nach `QR_SECONDS` (30 s), mit Escape, bei jedem neuen Scan (`handleEvent`) oder wenn der Artikel von der Liste verschwindet. Nach dem Aufklappen scrollt `openQr()` die Zeile ganz ins Bild (`scrollIntoView`). Die Kantenlänge kommt aus der Einstellung `qr_size_cm` (Admin-Bereich bzw. `QR_SIZE_CM`, Standard 5, auf 2–20 begrenzt durch `_cm()` in `quickscan.py`); `/api/state` liefert sie mit, `render()` setzt daraus die CSS-Variable `--qr-size`. CSS-Zentimeter sind nicht auf jedem Bildschirm echte Zentimeter (der Browser rechnet mit 96 dpi), deshalb ist der Wert einstellbar und soll mit dem Lineal nachgemessen werden. Der Server erzeugt den QR-Code in `app/qr.py`. `tests/test_qr.py` vergleicht jede erzeugte Matrix mit einer unabhängigen QR-Implementierung, sofern Node.js mit npm vorhanden ist (npm bringt im Paket `qrcode-terminal` den QR-Encoder von Kazuhiko Arase mit). Gesten außer dem senkrechten Scrollen der Liste sind gesperrt über CSS (`touch-action: none`, in `<main>` `pan-y`) und die Kiosk-Parameter `--disable-pinch` und `--overscroll-history-navigation=0`. Der Scanner-Leser ignoriert Touchscreens, weil sie keine Enter-, 1- und 0-Tasten haben.

### Benutzer-Anmeldung

Benutzer stehen in der Tabelle `users` (nicht in `settings.json`). Angelegt werden sie im Admin-Bereich; ohne eingegebenen Barcode erzeugt `Store.user_add()` einen Code `QSU-` + 6 Zeichen aus `USER_ALPHABET` (ohne Y/Z, weil sie auf deutschem und US-Layout vertauscht sind, und ohne 0/O/1/I). `Quickscan._find_user()` sucht den gescannten Code ohne Rücksicht auf Groß-/Kleinschreibung und versucht zusätzlich die Übersetzung ins andere Tastaturlayout (aus `-` wird bei falschem Layout `ß`). Der angemeldete Benutzer steht nur im Speicher (`Quickscan.user`, mit Ablaufzeit `expires`); nach einem Neustart des Dienstes ist niemand angemeldet. Die Anmeldung läuft nach `user_timeout_min` (Admin-Bereich bzw. `USER_TIMEOUT_MIN`, Standard 2) ohne Scan ab; jeder Artikel-Scan setzt die Zeit neu. Geprüft wird bei jedem Scan und bei jedem Abruf von `/api/state` (`_expire_user()`), daher erscheint die Abmeldung auf der Anzeige innerhalb einer Sekunde. Pflicht ist die Anmeldung nur, wenn `require_user` an ist (Standard) **und** mindestens ein Benutzer existiert (`require_user()`); so kann eine falsche Einstellung das Scannen nie ganz sperren. Ausweise druckt `/admin/ausweise` (`badges.py`): Code 128 (`code128.py`, liest jeder Scanner) und QR-Code (`qr.py`, nur 2D-Scanner) mit demselben Inhalt. `tests/test_code128.py` liest die erzeugten Balken zurück und vergleicht die Mustertabelle mit der unabhängigen Tabelle der Bibliothek reportlab, falls diese installiert ist. CSV und Protokoll bekommen die Spalte „Benutzer“ hinten angehängt; eine alte `protokoll.csv` bekommt beim Start nur eine neue Kopfzeile (`_migrate_log_header()`), alte Datenbanken die Spalte `user` (`_migrate_columns()`).

### Scrollen und Display-Standby

Die Liste (`<main id="main">`) scrollt senkrecht (`overflow-y: auto`, `touch-action: pan-y`); überall sonst bleiben Gesten gesperrt. Ein Wisch löst keinen Klick aus, öffnet also keinen QR-Code. Bei jedem neuen Ereignis (`handleEvent`) und nach 60 s ohne Berührung (`SCROLL_BACK_S`) springt die Liste nach oben, wo die neuesten Einträge stehen. Die Spaltenüberschriften sind `position: sticky`.

Standby: `tickIdle()` blendet nach `standby_min` Minuten (Admin-Bereich bzw. `DISPLAY_STANDBY_MIN`, Standard 10, 0 = nie) ohne Aktivität die schwarze Fläche `#standby` über alles. Aktivität sind Berührung/Klick (`pointerdown`), Taste, Mausrad, Mausbewegung über 12 px und jeder Scan: Der Server zählt in `scan()` `activity` hoch (auch bei Doppel-Lesungen und abgelehnten Scans), die Anzeige vergleicht den Wert bei jedem Abruf. Die weckende Berührung wird in der Capture-Phase abgefangen, und Klicks der nächsten 700 ms (`swallowUntil`) werden verworfen, damit sie keinen QR-Code öffnet und nicht „Abmelden“ drückt. Der Bildschirm wird dabei nur schwarz, die Hintergrundbeleuchtung des Monitors bleibt an (kein echtes Abschalten über HDMI).

### Bildschirmtastatur, Notizen, Eingabe von Hand

`keyboard.js` stellt das Objekt `OSK` bereit (eigene Datei, vor `app.js` geladen). Die Tastatur hält den Text selbst und meldet jede Änderung über `onChange`; das sichtbare Feld zeichnet `app.js` (`fieldHtml()`, mit blinkendem Strich). Es gibt keinen Cursor zum Verschieben, getippt wird immer am Ende. Tasten einer echten Tastatur werden absichtlich nicht übernommen, weil der Scanner ebenfalls eine Tastatur ist (im Modus `browser` laufen Scans während der Eingabe normal weiter). Solange die Tastatur offen ist, hat `body` die Klasse `osk-open`: Die Liste wird um die Tastaturhöhe (40vh) kürzer, damit das Notizfeld sichtbar bleibt, und ein neuer Scan klappt die Zeile nicht zu (`handleEvent`).

Notiz: `render()` hängt unter die aufgeklappte Zeile eine Zeile `tr.detail` mit `noteEditor()`. Antippen von `#noteField` startet `startNoteEdit()` (der 30-s-Timer des QR-Codes pausiert), „Speichern“ ruft `saveNote()` → `POST /api/note` → `Quickscan.set_note()` (Leerraum zusammengefasst, Steuerzeichen entfernt, höchstens `NOTE_MAX` = 200 Zeichen) → `Store.set_note()`. Der Entwurf steht in `noteDraft`, deshalb übersteht er jedes Neuzeichnen. Display-Standby, Zuklappen und das Antippen einer anderen Zeile verwerfen einen nicht gespeicherten Entwurf.

Eingabe von Hand: Button `#manualBtn` → `openManual()` zeigt `#manual` und die Tastatur; „Übernehmen“ ruft `sendScan()` auf, also denselben Weg wie ein Scan im Browser-Modus (`POST /api/scan`). Tippen auf den abgedunkelten Hintergrund oder Escape bricht ab.

### Stückzahl

Spalte `items.qty` (beim Scannen 1). `Quickscan.set_qty(barcode, delta, qty)` nimmt entweder `delta` (Knöpfe − / +) oder `qty` (eingetippt), begrenzt auf 1…`QTY_MAX` (9999, `store.py`) und ruft `Store.set_qty()`; das schreibt nur bei einer echten Änderung eine Protokollzeile „anzahl“. Am Pi gilt wie beim Scannen die Anmeldepflicht (`require_user()`): ohne angemeldeten Benutzer 403 mit `need_user` und Protokollzeile „anzahl abgelehnt (nicht angemeldet)“; eine Änderung verlängert die Anmeldung. Vom PC zählt die Admin-Sitzung. Die Anzeige sperrt die Knöpfe schon vorher (`qtyLocked()`, Klasse `locked`). Gerechnet wird unter `self.lock`, schnelle Doppeltipper gehen also nicht verloren. Ein zweiter Scan trägt den Eintrag mit der ganzen Menge aus (Zeile „raus“ mit Anzahl). Anzeige (`app.js`): Spalte `td.qty` (Klasse `many` ab 2), in der aufgeklappten Zeile `qtyEditor()` mit `#qtyMinus`, `#qtyVal`, `#qtyPlus` → `changeQty({delta})`; `#qtyVal` antippen → `startQtyEdit()` (Bildschirmtastatur, nur Ziffern zählen, `qtyDraft`) → `changeQty({qty})`. Notiz- und Stückzahl-Eingabe schließen sich gegenseitig. Admin (`admin.js`): Feld `input.cell.qtyinput` (`data-kind="qty"`) mit Knöpfen `button.qb[data-qd]` → `stepQty()` bzw. `saveCell()`. CSV und Protokoll haben die Spalte „Anzahl“ ganz hinten.

### Webinterface: Barcode und Notiz vom PC

Zwei Wege, beide nur mit Admin-Sitzung (Cookie `qs_admin`):

* **Admin-Bereich, Abschnitt „Liste“** (`admin.js`: `loadItems()`, `webScan()`, `saveCell()`, `stepQty()`): Tabelle aus `GET /api/state`, alle 2 s neu, aber nur bei geänderter `version`. Beim Neuzeichnen bleiben ungespeicherte Eingaben in Notiz- und Stückzahlfeldern (`input.cell`, `value` ≠ `data-orig`), Fokus und Cursorposition erhalten; `rendering` verhindert, dass das Entfernen des fokussierten Felds ein `focusout`-Speichern auslöst. Speichern über `/api/admin/scan`, `/api/admin/note` und `/api/admin/qty`.
* **Liste `/` im PC-Browser**: `/api/state` liefert `edit`. Bei `web` öffnet `app.js` Tastatur und Fenster wie am Pi, aber mit `OSK.open({physical: true})`: Dann übernimmt `keyboard.js` die echte Tastatur (Capture-Listener auf `window`, Enter/Esc/⌫, AltGr-Zeichen) und stoppt die Weitergabe, damit `app.js` nichts doppelt verarbeitet. Bei `login` zeigt `showLoginHint()` statt der Tastatur einen Hinweis mit Link zu `/admin`. Auf einem PC wird die Tastatur nie als Scanner gelesen (`browserScanner` nur bei `edit == "pi"`).

Gemeinsam im Server: `Handler._web_entry()` → `Quickscan.web_user(data)` (Name aus `user_id`, 0/leer = `WEB_USER` „Webinterface“, unbekannt = 400) → `Quickscan.scan(code, web_user=…)` bzw. `set_note(…, web_user=…)`. Mit `web_user` entfällt der Doppel-Lesungs-Schutz, die Anmeldepflicht gilt nicht, die Anmeldung am Pi wird weder verlängert noch geändert, und ein Ausweis-Code ergibt `{"result": "badge"}` statt einer Anmeldung. „Eintragen als“ liegt im `localStorage` des Browsers (`quickscanWebUser`, `{id, name}`), den `admin.js` schreibt und `app.js` liest.

### Aussehen der Anzeige

`style.css` (Größen in vh/vw), Texte und Töne in `app.js` (`TAGS`, `showBanner`, `beep`). Kein Build nötig. Am Pi reicht `sudo bash install.sh` und `sudo systemctl restart quickscan-kiosk`.

---

## 11. Testen

```bash
python3 -m unittest discover -s tests          # alle Tests (ca. 30 s); test_web_entry
                                               # spielt "anderer Rechner" über Absender 127.0.0.2

# von Hand, ohne Pi und ohne easyjob:
python3 tools/mock_easyjob.py 8008 &
EASYJOB_URL=http://127.0.0.1:8008 EASYJOB_USER=test EASYJOB_PASSWORD=test \
ADMIN_PASSWORD=test123 DATA_DIR=/tmp/qs SHARE_DIR=/tmp/qs/share SCANNER_READER=0 \
python3 app/quickscan.py
# Browser: http://127.0.0.1:8080, Barcodes eintippen (4001, 4002, @si1, BT@si658) + Enter.
# Mit SCANNER_READER=0 nimmt die Seite die Tastatur automatisch als Scanner an.
```

Testfälle im Mock: `4001`, `4002`, `@si1`, `12345678` (Artikel), `BT@si658` (echtes Geräteformat), `5005` (Gerät ohne IdStockType), `ART-77` (nur Artikelnummer), alles andere ist „nicht gefunden“ (Id 0).

Vor jedem Commit: Tests grün, `python3 -m py_compile app/*.py`, `node --check app/static/*.js` (falls Node da ist), `bash -n install.sh kiosk/*.sh tools/*.sh`.

### Dokumentation aktualisieren

Die PDF-Gesamtdokumentation entsteht aus `docs/quelle/doc.html`. Im Ordner `docs/quelle` baut `python3 build.py` die Datei `docs/Quickscan-Dokumentation.pdf` neu (zwei Durchgänge, damit die Seitenzahlen im Inhaltsverzeichnis stimmen). `python3 shots.py` erzeugt die Screenshots mit dem Test-easyjob neu. Benötigt werden `playwright` mit Chromium und `pypdf`, ein anderer Chromium-Pfad geht über `CHROMIUM_PATH`. Bei neuen Funktionen bitte README, dieses Handbuch und `doc.html` mitpflegen.

---

## 12. Sicherheit

* Admin-Passwort als PBKDF2-SHA256-Hash (200 000 Runden), Vergleich mit `hmac.compare_digest`.
* easyjob-Passwort liegt in `settings.json` (0600) bzw. `config.env` (0640) und wird nie über die API ausgegeben.
* `diagnose.sh` und `easyjob_lookup.py` blenden Passwörter aus. Bitte so lassen.
* Scannen und Leeren nur vom Pi selbst (`127.0.0.1`). Andere PCs dürfen ohne Admin-Sitzung nur ansehen; mit Sitzung Barcodes und Notizen eintragen (Webinterface), Leeren nur über den Admin-Bereich.
* Der Admin-Bereich läuft über unverschlüsseltes HTTP, deshalb nur im internen Netz betreiben.
* Für easyjob einen eigenen Benutzer mit reinen Leserechten verwenden.
