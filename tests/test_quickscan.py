"""Ende-zu-Ende-Tests (ohne Pi, ohne echtes easyjob).

Jeder Test startet zwei echte Prozesse auf freien Ports:
  * tools/mock_easyjob.py  – nachgebauter easyjob-Server (Benutzer/Passwort test/test)
  * app/quickscan.py       – der Quickscan-Dienst mit Daten in einem Temp-Ordner
und spricht dann über HTTP mit dem Dienst, genau wie Anzeige und Admin-Seite.
Das direkte Scanner-Lesen (evdev) ist hier nicht beteiligt; Scans gehen über
POST /api/scan.

Aufruf im Repo-Ordner:   python3 -m unittest discover -s tests
Neuen easyjob-Fall testen: Antwort in tools/mock_easyjob.py ergänzen und hier
einen test_…-Fall schreiben.
"""
import csv
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    """Freien TCP-Port vom Betriebssystem holen."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_port(port, t=10):
    """Warten, bis auf dem Port ein Server lauscht (max. t Sekunden)."""
    end = time.time() + t
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("port %d not up" % port)


class QuickscanTest(unittest.TestCase):
    """Startet pro Test einen frischen Dienst + Mock-easyjob."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ej_port, self.qs_port = free_port(), free_port()
        self.procs = []
        self.start_mock()
        env = dict(os.environ, EASYJOB_URL=f"http://127.0.0.1:{self.ej_port}",
                   EASYJOB_USER="test", EASYJOB_PASSWORD="test",
                   DATA_DIR=os.path.join(self.tmp, "data"),
                   SHARE_DIR=os.path.join(self.tmp, "share"),
                   PORT=str(self.qs_port), DEBOUNCE_SECONDS="0.5", RETRY_SECONDS="1",
                   CACHE_MAX_AGE_HOURS="0", ADMIN_PASSWORD="geheim1",
                   CONFIG_FILE=os.path.join(self.tmp, "none.env"))
        self.qs = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "quickscan.py")],
                                   env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(self.qs)
        wait_port(self.qs_port)

    def start_mock(self):
        """Mock-easyjob (neu) starten – auch um "easyjob wieder da" zu simulieren."""
        self.mock = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "mock_easyjob.py"),
                                      str(self.ej_port)], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        self.procs.append(self.mock)
        wait_port(self.ej_port)

    def tearDown(self):
        for p in self.procs:
            p.terminate()
            p.wait()

    def scan(self, code):
        """Barcode scannen wie die Anzeige: POST /api/scan -> {"result": added|removed|ignored|cleared}."""
        req = urllib.request.Request(f"http://127.0.0.1:{self.qs_port}/api/scan",
                                     data=json.dumps({"barcode": code}).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())

    def state(self):
        """Aktueller Zustand wie ihn die Anzeige abfragt (GET /api/state)."""
        return json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{self.qs_port}/api/state").read())

    def items_settled(self, t=5):
        """Warten, bis kein Eintrag mehr "pending" ist; Rückgabe {barcode: eintrag}."""
        end = time.time() + t
        while time.time() < end:
            items = self.state()["items"]
            if all(i["status"] not in ("pending",) for i in items):
                return {i["barcode"]: i for i in items}
            time.sleep(0.1)
        return {i["barcode"]: i for i in self.state()["items"]}

    def csv_rows(self, name="quickscan_liste.csv"):
        """CSV-Datei aus der (Test-)Freigabe als Zeilenliste lesen."""
        with open(os.path.join(self.tmp, "share", name), encoding="utf-8-sig") as f:
            return list(csv.reader(f, delimiter=";"))

    def test_toggle_names_csv(self):
        """Grundfunktion: 1× rein, 2× raus, Doppel-Lesung ignoriert, Namen + CSV + Protokoll."""
        self.assertEqual(self.scan("4001")["result"], "added")
        self.assertEqual(self.scan("@si1")["result"], "added")
        self.assertEqual(self.scan("9999")["result"], "added")
        items = self.items_settled()
        self.assertEqual(items["4001"]["name"], "Shure SM58 Mikrofon")
        self.assertEqual(items["@si1"]["status"], "ok")
        self.assertEqual(items["9999"]["status"], "unknown")
        # zweiter Scan (nicht direkt hintereinander) nimmt ihn wieder raus
        self.assertEqual(self.scan("4001")["result"], "removed")
        # Doppel-Lesung: derselbe Code direkt nochmal innerhalb DEBOUNCE_SECONDS wird ignoriert
        self.assertEqual(self.scan("4001")["result"], "ignored")
        rows = self.csv_rows()
        self.assertEqual(rows[0], ["Barcode", "Artikel", "Gescannt_am", "Status", "Benutzer", "Notiz", "Anzahl"])
        self.assertEqual({r[0] for r in rows[1:]}, {"@si1", "9999"})
        log = self.csv_rows("protokoll.csv")
        self.assertEqual([r[1] for r in log[1:]], ["rein", "rein", "rein", "raus"])

    def test_name_fallbacks(self):
        """Ersatzwege zum Namen: Geräte-Details, exakte Artikelnummer, keine Teiltreffer."""
        # Gerät ohne Bezeichnung gefunden -> Name über Geräte- und Artikeldetails
        self.scan("5005")
        # kein Barcode in easyjob, aber eine Artikelnummer -> exakter Treffer in der Artikelsuche
        self.scan("ART-77")
        # Teil einer Nummer darf NICHT passen
        self.scan("ART-7")
        items = self.items_settled()
        self.assertEqual(items["5005"]["name"], "LED-Par 64")
        self.assertEqual(items["ART-77"]["name"], "Kabeltrommel 50 m")
        self.assertEqual(items["ART-7"]["status"], "unknown")

    def test_real_device_answer_and_layout(self):
        """Originalfall vom echten Pi: US-Scanner, Gerät eTable 10 -> Name über IdStockType."""
        # genau das, was echter Scanner/easyjob geliefert haben: Scanner auf US, Pi auf de
        self.scan('BT"si658')
        end = time.time() + 5
        while time.time() < end and "BT@si658" not in self.items_settled():
            time.sleep(0.2)
        items = self.items_settled()
        self.assertEqual(items["BT@si658"]["name"], "Shure ULXD4 Funkempfänger")
        self.assertEqual(items["BT@si658"]["status"], "ok")
        # unbekannter Code (Id 0, Code als Echo) bleibt UNBEKANNT – nie den Code als Namen zeigen
        self.scan("NOPE-1")
        self.assertEqual(self.items_settled()["NOPE-1"]["status"], "unknown")

    def test_layout_mismatch_corrected(self):
        """Falsches Tastaturlayout wird erkannt und der Code automatisch korrigiert."""
        # Scanner auf US, Pi dekodiert deutsch: '@si1' kommt als '"si1' an
        self.scan('"si1')
        end = time.time() + 5
        while time.time() < end and "@si1" not in self.items_settled():
            time.sleep(0.2)
        items = self.items_settled()
        self.assertIn("@si1", items)
        self.assertNotIn('"si1', items)
        self.assertEqual(items["@si1"]["name"], "Barco UDM-4K15 Projektor")
        rows = self.csv_rows()
        self.assertEqual(rows[1][0], "@si1")
        # erneuter Scan mit dem (jetzt korrigierten) Code nimmt ihn raus
        time.sleep(0.6)
        self.assertEqual(self.scan("@si1")["result"], "removed")

    def test_clear_archives(self):
        """Leeren-Barcode: Liste wird archiviert und geleert."""
        self.scan("4002")
        self.items_settled()
        self.assertEqual(self.scan("QUICKSCAN-LEEREN")["result"], "cleared")
        self.assertEqual(self.state()["count"], 0)
        arch = os.listdir(os.path.join(self.tmp, "share", "archiv"))
        self.assertEqual(len(arch), 1)
        self.assertEqual(len(self.csv_rows()), 1)

    def test_offline_cache_and_retry(self):
        """easyjob weg: Namen aus dem Cache bzw. "offline"; easyjob zurück: Namen werden nachgeladen."""
        self.scan("4001")
        self.items_settled()
        time.sleep(0.6)
        self.scan("4001")  # wieder raus; Name ist jetzt im Cache
        self.mock.terminate()
        self.mock.wait()
        time.sleep(0.6)
        self.scan("4001")
        self.scan("4002")  # nie gesehen -> offline kein Name
        items = self.items_settled()
        self.assertEqual(items["4001"]["name"], "Shure SM58 Mikrofon")
        self.assertEqual(items["4001"]["status"], "cached")
        self.assertEqual(items["4002"]["status"], "offline")
        self.assertEqual(self.state()["easyjob"], "offline")
        self.start_mock()  # easyjob wieder da -> _retry_loop trägt die Namen nach
        end = time.time() + 6
        while time.time() < end and self.items_settled()["4002"]["status"] != "ok":
            time.sleep(0.3)
        items = self.items_settled()
        self.assertEqual(items["4002"]["name"], "XLR-Kabel 10 m")
        self.assertEqual(items["4001"]["status"], "ok")

    def test_static_and_paths(self):
        """Statische Dateien werden ausgeliefert, Pfad-Tricks (../) nicht."""
        html = urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/").read().decode()
        self.assertIn("Quickscan", html)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/../store.py")

    def test_qr_svg(self):
        """QR-Code für das Antippen am Touchscreen: SVG; ohne Code oder zu lang -> 400."""
        base = f"http://127.0.0.1:{self.qs_port}/api/qr.svg"
        r = urllib.request.urlopen(base + "?code=" + urllib.parse.quote("BT@si658"))
        self.assertEqual(r.headers["Content-Type"], "image/svg+xml")
        self.assertTrue(r.read().startswith(b"<svg"))
        for query in ("", "?code=", "?code=" + "A" * 300):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(base + query)
            self.assertEqual(cm.exception.code, 400)

    # ---- Admin-Bereich ----
    def post(self, path, body, cookie=None, ctype="application/json"):
        """POST mit JSON (optional mit Sitzungs-Cookie); liefert (Status, Antwort, Cookie)."""
        req = urllib.request.Request(f"http://127.0.0.1:{self.qs_port}{path}",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": ctype, **({"Cookie": cookie} if cookie else {})})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def login(self, pw="geheim1"):
        """Am Admin-Bereich anmelden (Test-Passwort aus setUp) und Cookie zurückgeben."""
        code, data, headers = self.post("/api/admin/login", {"password": pw})
        cookie = headers.get("Set-Cookie", "").split(";")[0] if code == 200 else None
        return code, cookie

    def test_admin_requires_login(self):
        """Admin-Endpunkte ohne Anmeldung gesperrt; nur JSON-POSTs erlaubt."""
        self.assertEqual(self.post("/api/admin/settings", {"easyjob_url": "x"})[0], 401)
        self.assertEqual(self.login("falsch")[0], 401)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/api/admin/settings")
        self.assertEqual(cm.exception.code, 401)
        # POSTs ohne JSON werden abgelehnt (Schutz gegen CSRF)
        self.assertEqual(self.post("/api/scan", {"barcode": "1"}, ctype="text/plain")[0], 415)

    def test_admin_change_credentials_live(self):
        """easyjob-Zugang im Admin ändern: Test, Speichern, falsche/richtige Daten, keine Passwort-Ausgabe."""
        code, cookie = self.login()
        self.assertEqual(code, 200)
        # falsches Passwort -> Test schlägt mit klarer Meldung fehl, nichts gespeichert
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": f"http://127.0.0.1:{self.ej_port}",
                                  "easyjob_user": "test", "easyjob_password": "nope"}, cookie)
        self.assertFalse(data["ok"])
        self.assertIn("Passwort", data["messages"][0])
        # nicht erreichbare Adresse
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": "http://127.0.0.1:1",
                                  "easyjob_user": "test"}, cookie)
        self.assertFalse(data["ok"])
        self.assertIn("nicht erreichbar", data["messages"][0])
        # falsche Daten speichern -> Scans werden "offline" (nicht UNBEKANNT!)
        self.post("/api/admin/settings", {"easyjob_url": f"127.0.0.1:{self.ej_port}",
                  "easyjob_user": "test", "easyjob_password": "nope", "title": "Lager B"}, cookie)
        self.scan("4001")
        self.assertEqual(self.items_settled()["4001"]["status"], "offline")
        self.assertEqual(self.state()["title"], "Lager B")
        # Passwort korrigieren -> Einträge der Liste bekommen ihre Namen
        code, data, _ = self.post("/api/admin/settings", {"easyjob_url": f"http://127.0.0.1:{self.ej_port}",
                                  "easyjob_user": "test", "easyjob_password": "test",
                                  "title": "Lager B"}, cookie)
        self.assertTrue(data["ok"], data)
        end = time.time() + 5
        while time.time() < end and self.items_settled()["4001"]["status"] != "ok":
            time.sleep(0.2)
        self.assertEqual(self.items_settled()["4001"]["name"], "Shure SM58 Mikrofon")
        # Einstellungen geben nie das Passwort zurück; leeres Passwortfeld behält das gespeicherte
        s = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.qs_port}/api/admin/settings", headers={"Cookie": cookie})).read())
        self.assertNotIn("easyjob_password", s)
        self.assertTrue(s["easyjob_password_set"])
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": s["easyjob_url"],
                                  "easyjob_user": "test", "easyjob_password": "", "barcode": "@si1"}, cookie)
        self.assertTrue(data["ok"])
        self.assertIn("Barco", data["messages"][-1])
        # settings.json darf nur der Dienst lesen (0600)
        mode = os.stat(os.path.join(self.tmp, "data", "settings.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_admin_scanner_settings(self):
        """Scanner-Modus/-Layout im Admin umstellen, ohne den easyjob-Zugang zu verändern."""
        _, cookie = self.login()
        def get(path):
            return json.loads(urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{self.qs_port}{path}", headers={"Cookie": cookie})).read())
        st = get("/api/admin/scanner")
        self.assertEqual(st["mode"], "evdev")
        self.assertIn("recent", st)
        # Teil-Speichern: nur Scanner-Felder, easyjob-Einstellungen bleiben unverändert
        before = get("/api/admin/settings")
        code, data, _ = self.post("/api/admin/settings", {"scanner_mode": "browser",
                                                          "scanner_layout": "us"}, cookie)
        self.assertEqual(code, 200)
        after = get("/api/admin/settings")
        self.assertEqual(after["scanner_mode"], "browser")
        self.assertEqual(after["scanner_layout"], "us")
        self.assertEqual(after["easyjob_url"], before["easyjob_url"])
        self.assertTrue(self.state()["browser_scanner"])

    def test_show_cursor_setting(self):
        """Mauszeiger: Standard sichtbar, im Admin ausschaltbar, Anzeige erfährt es über /api/state."""
        self.assertTrue(self.state()["show_cursor"])
        _, cookie = self.login()
        code, _, _ = self.post("/api/admin/settings", {"show_cursor": False}, cookie)
        self.assertEqual(code, 200)
        self.assertFalse(self.state()["show_cursor"])
        settings = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.qs_port}/api/admin/settings", headers={"Cookie": cookie})).read())
        self.assertFalse(settings["show_cursor"])
        self.post("/api/admin/settings", {"show_cursor": True}, cookie)
        self.assertTrue(self.state()["show_cursor"])

    def test_qr_size_setting(self):
        """QR-Code-Größe: Standard 5 cm, speicherbar (auch "6,5"), auf 2–20 begrenzt, Unsinn ignoriert."""
        self.assertEqual(self.state()["qr_size_cm"], 5.0)
        _, cookie = self.login()
        for sent, expected in (("6,5", 6.5), (7, 7.0), (100, 20.0), (0, 2.0), ("abc", 2.0)):
            code, _, _ = self.post("/api/admin/settings", {"qr_size_cm": sent}, cookie)
            self.assertEqual(code, 200)
            self.assertEqual(self.state()["qr_size_cm"], expected, sent)

    def admin_get(self, path, cookie):
        """GET mit Sitzungs-Cookie, JSON-Antwort."""
        return json.loads(urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.qs_port}{path}", headers={"Cookie": cookie})).read())

    def raw_get(self, path, cookie=None):
        """GET ohne Weiterleitung zu folgen; liefert (Status, Header, Text)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.qs_port, timeout=5)
        conn.request("GET", path, headers={"Cookie": cookie} if cookie else {})
        r = conn.getresponse()
        body = r.read().decode("utf-8", "replace")
        conn.close()
        return r.status, r.headers, body

    def test_users_login_flow(self):
        """Benutzer: anlegen, Pflicht-Anmeldung, Ausweis scannen = anmelden/wechseln/abmelden,
        Einträge merken sich den Benutzer (Anzeige, CSV, Protokoll)."""
        st = self.state()
        self.assertFalse(st["users_active"])
        self.assertFalse(st["require_user"])      # ohne Benutzer keine Pflicht
        self.assertEqual(self.scan("4001")["result"], "added")
        self.assertEqual(self.state()["items"][0]["user"], "")

        _, cookie = self.login()
        code, data, _ = self.post("/api/admin/users", {"name": "  Max   Muster "}, cookie)
        self.assertEqual(code, 200)
        max_code = data["user"]["barcode"]
        self.assertEqual(data["user"]["name"], "Max Muster")
        self.assertRegex(max_code, r"^QSU-[A-HJ-NP-X2-9]{6}$")   # ohne Y/Z, 0/O, 1/I
        self.assertEqual(self.post("/api/admin/users", {"name": "Eva", "barcode": "MA-1234"}, cookie)[0], 200)
        self.assertEqual(self.post("/api/admin/users", {"name": "X", "barcode": "ma-1234"}, cookie)[0], 400)
        self.assertEqual(self.post("/api/admin/users", {"name": "X", "barcode": "QUICKSCAN-LEEREN"}, cookie)[0], 400)
        self.assertEqual(self.post("/api/admin/users", {"name": "X", "barcode": "Müller"}, cookie)[0], 400)
        self.assertEqual(self.post("/api/admin/users", {"name": " "}, cookie)[0], 400)
        self.assertEqual([u["name"] for u in self.admin_get("/api/admin/users", cookie)["users"]],
                         ["Eva", "Max Muster"])

        st = self.state()
        self.assertTrue(st["users_active"] and st["require_user"])
        self.assertIsNone(st["user"])
        # ohne Anmeldung: abgelehnt, nichts gebucht
        self.assertEqual(self.scan("4002")["result"], "rejected")
        self.assertEqual(self.state()["last_event"]["type"], "need_user")
        self.assertNotIn("4002", self.items_settled())

        self.assertEqual(self.scan(max_code), {"result": "login", "user": "Max Muster"})
        st = self.state()
        self.assertEqual(st["user"]["name"], "Max Muster")
        self.assertTrue(0 < st["user"]["remaining_s"] <= 120)
        self.assertEqual(self.scan("4002")["result"], "added")
        self.assertEqual(self.items_settled()["4002"]["user"], "Max Muster")
        rows = {r[0]: r for r in self.csv_rows()[1:]}
        self.assertEqual(rows["4002"][4], "Max Muster")
        self.assertEqual(rows["4001"][4], "")

        # anderer Ausweis (Groß-/Kleinschreibung egal) = Benutzerwechsel
        self.assertEqual(self.scan("ma-1234")["result"], "login")
        res = self.scan("4002")
        self.assertEqual((res["result"], res["user"]), ("removed", "Eva"))
        time.sleep(0.6)
        self.assertEqual(self.scan("ma-1234")["result"], "logout")   # eigener Ausweis erneut
        self.assertIsNone(self.state()["user"])
        self.assertEqual(self.scan("4003")["result"], "rejected")

        # Scanner auf US-Layout, Pi nimmt Deutsch an: aus "-" wird "ß" – trotzdem erkannt
        self.assertEqual(self.scan(max_code.replace("-", "ß"))["result"], "login")
        self.assertEqual(self.post("/api/user/logout", {})[1], {"ok": True})
        self.assertIsNone(self.state()["user"])

        log = [(r[1], r[4]) for r in self.csv_rows("protokoll.csv")[1:]]
        for entry in (("abgelehnt (nicht angemeldet)", ""), ("angemeldet", "Max Muster"),
                      ("rein", "Max Muster"), ("abgemeldet (Benutzerwechsel)", "Max Muster"),
                      ("raus", "Eva"), ("abgemeldet", "Eva")):
            self.assertIn(entry, log)

        # Pflicht ausgeschaltet: Scannen ohne Anmeldung geht wieder
        self.post("/api/admin/settings", {"require_user": False}, cookie)
        self.assertFalse(self.state()["require_user"])
        self.assertEqual(self.scan("4003")["result"], "added")

    def test_user_timeout(self):
        """Automatische Abmeldung nach USER_TIMEOUT_MIN ohne Scan; jeder Scan verlängert."""
        _, cookie = self.login()
        code, data, _ = self.post("/api/admin/users", {"name": "Tom"}, cookie)
        self.post("/api/admin/settings", {"user_timeout_min": 0.05}, cookie)   # 3 Sekunden
        self.assertEqual(self.scan(data["user"]["barcode"])["result"], "login")
        time.sleep(2)
        self.assertEqual(self.scan("4001")["result"], "added")   # verlängert auf 3 s
        time.sleep(2)
        self.assertEqual(self.state()["user"]["name"], "Tom")
        time.sleep(1.5)
        st = self.state()
        self.assertIsNone(st["user"])
        self.assertEqual(st["last_event"]["type"], "timeout")
        self.assertEqual(self.scan("4002")["result"], "rejected")
        self.assertIn("abgemeldet (Zeit abgelaufen)", [r[1] for r in self.csv_rows("protokoll.csv")])

    def test_badge_page_and_delete(self):
        """Druckseite: nur mit Anmeldung, Namen sicher eingesetzt, Code 128 + QR als SVG;
        gelöschter Benutzer ist kein Ausweis mehr."""
        self.assertEqual(self.raw_get("/admin/ausweise")[0], 302)
        _, cookie = self.login()
        code, data, _ = self.post("/api/admin/users", {"name": "<Anna & Co>"}, cookie)
        badge = data["user"]["barcode"]
        status, headers, page = self.raw_get("/admin/ausweise", cookie)
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("&lt;Anna &amp; Co&gt;", page)
        self.assertNotIn("<Anna", page)
        self.assertIn(badge, page)
        self.assertGreaterEqual(page.count("<svg"), 2)
        status, _, page = self.raw_get("/admin/ausweise?clear=1", cookie)
        self.assertIn("QUICKSCAN-LEEREN", page)
        self.assertEqual(self.scan(badge)["result"], "login")
        uid = data["user"]["id"]
        self.assertEqual(self.post("/api/admin/users/delete", {"id": uid}, cookie)[0], 200)
        self.assertIsNone(self.state()["user"])                 # war angemeldet -> abgemeldet
        self.assertEqual(self.post("/api/admin/users/delete", {"id": uid}, cookie)[0], 404)
        time.sleep(0.6)
        self.assertEqual(self.scan(badge)["result"], "added")   # jetzt ein normaler Barcode

    def test_notes(self):
        """Notiz am Touchscreen: wird bereinigt und gekürzt, steht in /api/state, CSV und
        Protokoll; beim Austragen geht sie ins Protokoll; leere Notiz = löschen."""
        self.scan("4001")
        code, data, _ = self.post("/api/note", {"barcode": "4001", "note": "  Halle 3\n\tRegal 7 "})
        self.assertEqual((code, data["note"]), (200, "Halle 3 Regal 7"))
        self.assertEqual(self.items_settled()["4001"]["note"], "Halle 3 Regal 7")
        rows = {r[0]: r for r in self.csv_rows()[1:]}
        self.assertEqual(rows["4001"][5], "Halle 3 Regal 7")
        self.assertEqual(self.post("/api/note", {"barcode": "4001", "note": "x" * 300})[1]["note"], "x" * 200)
        self.assertEqual(self.post("/api/note", {"barcode": "nicht-da", "note": "a"})[0], 404)
        self.assertEqual(self.post("/api/note", {"barcode": "4001", "note": ""})[0], 200)
        self.assertEqual(self.state()["items"][0]["note"], "")
        self.post("/api/note", {"barcode": "4001", "note": "an Halle 5 verliehen"})
        time.sleep(0.6)
        self.assertEqual(self.scan("4001")["result"], "removed")
        log = self.csv_rows("protokoll.csv")
        self.assertEqual(log[0][5], "Notiz")
        actions = [(r[1], r[5]) for r in log[1:]]
        self.assertIn(("notiz", "Halle 3 Regal 7"), actions)
        self.assertIn(("notiz gelöscht", ""), actions)
        self.assertEqual(actions[-1], ("raus", "an Halle 5 verliehen"))
        # Bildschirmtastatur wird ausgeliefert
        status, headers, body = self.raw_get("/keyboard.js")
        self.assertEqual(status, 200)
        self.assertIn("const OSK", body)

    def remote(self, method, path, body=None, cookie=None):
        """Anfrage wie von einem anderen Rechner (Absender 127.0.0.2 statt 127.0.0.1);
        liefert (Status, JSON-Antwort)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.qs_port, timeout=5,
                                          source_address=("127.0.0.2", 0))
        headers = {"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})}
        conn.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
        r = conn.getresponse()
        data = json.loads(r.read() or b"{}")
        conn.close()
        return r.status, data

    def test_web_entry(self):
        """Webinterface: Barcode und Notiz vom PC nur mit Admin-Anmeldung; Name aus
        „Eintragen als“ (sonst „Webinterface“), kein Doppel-Lesungs-Schutz, Ausweise
        abgelehnt, Anmeldung am Pi weder nötig noch verändert."""
        self.assertEqual(self.state()["edit"], "pi")                     # der Pi selbst
        self.assertEqual(self.remote("GET", "/api/state")[1]["edit"], "login")
        for path in ("/api/scan", "/api/note"):
            code, data = self.remote("POST", path, {"barcode": "4001", "note": "x"})
            self.assertEqual((code, data["login"]), (403, True))
        self.assertEqual(self.remote("POST", "/api/clear", {})[0], 403)
        self.assertEqual(self.post("/api/admin/scan", {"barcode": "4001"})[0], 401)
        self.assertEqual(self.post("/api/admin/note", {"barcode": "4001", "note": "x"})[0], 401)

        _, cookie = self.login()
        self.assertEqual(self.remote("GET", "/api/state", cookie=cookie)[1]["edit"], "web")
        self.assertEqual(self.remote("POST", "/api/clear", {}, cookie)[0], 403)  # bleibt am Pi
        _, data, _ = self.post("/api/admin/users", {"name": "Eva", "barcode": "MA-1234"}, cookie)
        eva = data["user"]["id"]
        self.assertTrue(self.state()["require_user"])
        self.assertIsNone(self.state()["user"])

        # ohne Auswahl: "Webinterface"; trotz Pflicht-Anmeldung nicht abgelehnt
        code, res, _ = self.post("/api/admin/scan", {"barcode": " 4001 "}, cookie)
        self.assertEqual((code, res["result"], res["user"]), (200, "added", "Webinterface"))
        self.assertEqual(self.state()["last_event"]["user"], "Webinterface")
        res = self.post("/api/admin/scan", {"barcode": "4002", "user_id": eva}, cookie)[1]
        self.assertEqual((res["result"], res["user"]), ("added", "Eva"))
        res = self.post("/api/admin/scan", {"barcode": "4002", "user_id": eva}, cookie)[1]
        self.assertEqual(res["result"], "removed")                       # sofort, ohne Sperrzeit
        self.assertEqual(self.post("/api/admin/scan", {"barcode": "ma-1234"}, cookie)[1]["result"], "badge")
        self.assertIsNone(self.state()["user"])                          # niemand am Pi angemeldet
        self.assertEqual(self.post("/api/admin/scan", {"barcode": "4005", "user_id": 999}, cookie)[0], 400)
        self.assertEqual(self.post("/api/admin/scan", {"barcode": "  "}, cookie)[1]["result"], "empty")

        code, data, _ = self.post("/api/admin/note", {"barcode": "4001", "note": "Halle 2 ", "user_id": eva}, cookie)
        self.assertEqual((code, data["note"]), (200, "Halle 2"))
        self.assertEqual(self.post("/api/admin/note", {"barcode": "weg", "note": "a"}, cookie)[0], 404)

        # Liste im PC-Browser mit Admin-Cookie: dieselben Regeln
        code, res = self.remote("POST", "/api/scan", {"barcode": "4003"}, cookie)
        self.assertEqual((code, res["result"], res["user"]), (200, "added", "Webinterface"))
        code, res = self.remote("POST", "/api/note", {"barcode": "4003", "note": "PC", "user_id": eva}, cookie)
        self.assertEqual(code, 200)

        items = self.items_settled()
        # Benutzer der Zeile = wer zuletzt geändert hat (Notiz von Eva)
        self.assertEqual((items["4001"]["user"], items["4001"]["note"]), ("Eva", "Halle 2"))
        self.assertEqual(items["4003"]["note"], "PC")
        self.assertNotIn("4002", items)
        rows = {r[0]: r for r in self.csv_rows()[1:]}
        self.assertEqual((rows["4001"][4], rows["4001"][5]), ("Eva", "Halle 2"))
        log = [(r[1], r[2], r[4]) for r in self.csv_rows("protokoll.csv")[1:]]
        for entry in (("rein", "4001", "Webinterface"), ("rein", "4002", "Eva"), ("raus", "4002", "Eva"),
                      ("notiz", "4001", "Eva"), ("notiz", "4003", "Eva")):
            self.assertIn(entry, log)

        # am Pi selbst gilt weiter die Ausweis-Pflicht
        self.assertEqual(self.scan("4004")["result"], "rejected")

    def test_quantity(self):
        """Stückzahl: Plus/Minus (delta) und eingetippte Zahl (qty), begrenzt auf 1..9999;
        steht in /api/state, CSV (Spalte Anzahl) und Protokoll (anzahl, raus)."""
        self.scan("4001")
        self.assertEqual(self.items_settled()["4001"]["qty"], 1)
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "delta": 1})[1], {"ok": True, "qty": 2})
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "delta": -1})[1]["qty"], 1)
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "delta": -1})[1]["qty"], 1)  # nie unter 1
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "qty": "12"})[1]["qty"], 12)
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "qty": 0})[1]["qty"], 1)
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "qty": 123456})[1]["qty"], 9999)
        self.assertEqual(self.post("/api/qty", {"barcode": "4001", "qty": 25})[1]["qty"], 25)
        for bad in ({"qty": "zwei"}, {}, {"qty": 2, "delta": 1}):
            self.assertEqual(self.post("/api/qty", {"barcode": "4001", **bad})[0], 400)
        self.assertEqual(self.post("/api/qty", {"barcode": "weg", "delta": 1})[0], 404)
        self.assertEqual(self.state()["items"][0]["qty"], 25)
        rows = self.csv_rows()
        self.assertEqual(rows[0][-1], "Anzahl")
        self.assertEqual({r[0]: r for r in rows[1:]}["4001"][6], "25")

        # vom PC: nur mit Admin-Anmeldung
        self.assertEqual(self.remote("POST", "/api/qty", {"barcode": "4001", "delta": 1})[1]["login"], True)
        _, cookie = self.login()
        self.assertEqual(self.remote("POST", "/api/qty", {"barcode": "4001", "delta": 1}, cookie)[1]["qty"], 26)
        self.assertEqual(self.post("/api/admin/qty", {"barcode": "4001", "delta": 1})[0], 401)
        code, data, _ = self.post("/api/admin/qty", {"barcode": "4001", "qty": 30}, cookie)
        self.assertEqual((code, data["qty"]), (200, 30))

        time.sleep(0.6)
        self.assertEqual(self.scan("4001")["result"], "removed")
        log = self.csv_rows("protokoll.csv")
        self.assertEqual(log[0][-1], "Anzahl")
        entries = [(r[1], r[4], r[6]) for r in log[1:]]
        self.assertEqual(entries[0], ("rein", "", "1"))
        self.assertEqual([e[2] for e in entries if e[0] == "anzahl"], ["2", "1", "12", "1", "9999", "25", "26", "30"])
        self.assertIn(("anzahl", "Webinterface", "30"), entries)
        self.assertEqual(entries[-1], ("raus", "", "30"))

    def test_quantity_needs_login_and_last_user(self):
        """Mit Anmeldepflicht: Stückzahl nur angemeldet (sonst 403 need_user, nichts
        geändert, Protokoll „abgelehnt“); die Spalte Benutzer zeigt immer, wer den
        Eintrag zuletzt geändert hat (Scan, Stückzahl, Notiz) – auch in der CSV."""
        _, cookie = self.login()
        max_code = self.post("/api/admin/users", {"name": "Max"}, cookie)[1]["user"]["barcode"]
        self.post("/api/admin/users", {"name": "Eva", "barcode": "MA-1234"}, cookie)
        self.assertEqual(self.scan(max_code)["result"], "login")
        self.assertEqual(self.scan("4001")["result"], "added")
        self.assertEqual(self.scan("ma-1234")["result"], "login")          # Eva übernimmt
        code, data, _ = self.post("/api/qty", {"barcode": "4001", "delta": 1})
        self.assertEqual((code, data["qty"]), (200, 2))
        self.assertEqual(self.items_settled()["4001"]["user"], "Eva")
        self.assertEqual({r[0]: r for r in self.csv_rows()[1:]}["4001"][4], "Eva")
        self.post("/api/qty", {"barcode": "4001", "qty": 1})               # Eva: 2 -> 1
        # Minus bei 1 ändert nichts -> auch der Benutzer bleibt
        time.sleep(0.6)
        self.assertEqual(self.scan(max_code)["result"], "login")           # Max
        self.post("/api/qty", {"barcode": "4001", "delta": -1})
        self.assertEqual(self.state()["items"][0]["user"], "Eva")
        self.post("/api/note", {"barcode": "4001", "note": "Saal 1"})
        self.assertEqual(self.state()["items"][0]["user"], "Max")
        # abgemeldet: Stückzahl gesperrt, Notiz ohne Anmeldung lässt den Namen stehen
        self.post("/api/user/logout", {})
        code, data, _ = self.post("/api/qty", {"barcode": "4001", "delta": 1})
        self.assertEqual((code, data.get("need_user")), (403, True))
        self.assertEqual(self.state()["items"][0]["qty"], 1)
        self.post("/api/note", {"barcode": "4001", "note": "Saal 2"})
        self.assertEqual(self.state()["items"][0]["user"], "Max")
        # Webinterface: Admin-Anmeldung genügt, Name aus „Eintragen als“ bzw. „Webinterface“
        self.assertEqual(self.post("/api/admin/qty", {"barcode": "4001", "qty": 5}, cookie)[1]["qty"], 5)
        self.assertEqual(self.state()["items"][0]["user"], "Webinterface")
        log = [(r[1], r[4], r[6]) for r in self.csv_rows("protokoll.csv")[1:]]
        self.assertIn(("anzahl", "Eva", "2"), log)
        self.assertIn(("anzahl", "Eva", "1"), log)
        self.assertNotIn("Max", [u for a, u, q in log if a == "anzahl"])   # Minus bei 1: keine Zeile
        self.assertIn(("anzahl abgelehnt (nicht angemeldet)", "", ""), log)
        self.assertIn(("anzahl", "Webinterface", "5"), log)

    def test_standby_setting_and_activity(self):
        """Display-Standby: Standard 10 min, 0 = nie, auf 240 begrenzt; jeder Scan zählt
        state.activity hoch (auch eine ignorierte Doppel-Lesung), damit die Anzeige aufwacht."""
        self.assertEqual(self.state()["standby_min"], 10.0)
        _, cookie = self.login()
        for sent, expected in ((0, 0.0), ("5", 5.0), (999, 240.0)):
            self.post("/api/admin/settings", {"standby_min": sent}, cookie)
            self.assertEqual(self.state()["standby_min"], expected)
        a = self.state()["activity"]
        self.scan("4001")
        self.assertEqual(self.scan("4001")["result"], "ignored")
        self.assertEqual(self.state()["activity"], a + 2)

    def test_admin_password_change_and_clear(self):
        """Admin-Passwort ändern (altes gilt nicht mehr) und Liste über den Admin leeren."""
        _, cookie = self.login()
        self.assertEqual(self.post("/api/admin/password", {"old": "x", "new": "neues123"}, cookie)[0], 400)
        self.assertEqual(self.post("/api/admin/password", {"old": "geheim1", "new": "neues123"}, cookie)[0], 200)
        self.assertEqual(self.login("geheim1")[0], 401)
        self.assertEqual(self.login("neues123")[0], 200)
        self.scan("4002")
        code, data, _ = self.post("/api/admin/clear", {}, cookie)
        self.assertEqual(code, 200)
        self.assertEqual(self.state()["count"], 0)
        self.assertEqual(self.post("/api/admin/logout", {}, cookie)[0], 200)
        self.assertEqual(self.post("/api/admin/clear", {}, cookie)[0], 401)


if __name__ == "__main__":
    unittest.main()
