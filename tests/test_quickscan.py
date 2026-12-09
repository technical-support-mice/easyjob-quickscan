"""End-to-end tests: start mock easyjob + quickscan, scan via HTTP, check list & CSV.
Run: python3 -m unittest discover -s tests"""
import csv
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_port(port, t=10):
    end = time.time() + t
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("port %d not up" % port)


class QuickscanTest(unittest.TestCase):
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
        req = urllib.request.Request(f"http://127.0.0.1:{self.qs_port}/api/scan",
                                     data=json.dumps({"barcode": code}).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())

    def state(self):
        return json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{self.qs_port}/api/state").read())

    def items_settled(self, t=5):
        end = time.time() + t
        while time.time() < end:
            items = self.state()["items"]
            if all(i["status"] not in ("pending",) for i in items):
                return {i["barcode"]: i for i in items}
            time.sleep(0.1)
        return {i["barcode"]: i for i in self.state()["items"]}

    def csv_rows(self, name="quickscan_liste.csv"):
        with open(os.path.join(self.tmp, "share", name), encoding="utf-8-sig") as f:
            return list(csv.reader(f, delimiter=";"))

    def test_toggle_names_csv(self):
        self.assertEqual(self.scan("4001")["result"], "added")
        self.assertEqual(self.scan("@si1")["result"], "added")
        self.assertEqual(self.scan("9999")["result"], "added")
        items = self.items_settled()
        self.assertEqual(items["4001"]["name"], "Shure SM58 Mikrofon")
        self.assertEqual(items["@si1"]["status"], "ok")
        self.assertEqual(items["9999"]["status"], "unknown")
        # second scan (not immediately repeated) removes it
        self.assertEqual(self.scan("4001")["result"], "removed")
        # debounce: the same code twice in a row within DEBOUNCE_SECONDS is ignored
        self.assertEqual(self.scan("4001")["result"], "ignored")
        rows = self.csv_rows()
        self.assertEqual(rows[0], ["Barcode", "Artikel", "Gescannt_am", "Status"])
        self.assertEqual({r[0] for r in rows[1:]}, {"@si1", "9999"})
        log = self.csv_rows("protokoll.csv")
        self.assertEqual([r[1] for r in log[1:]], ["rein", "rein", "rein", "raus"])

    def test_name_fallbacks(self):
        # device found without caption -> name via device + item details
        self.scan("5005")
        # not a barcode in easyjob but an article number -> exact match in item search
        self.scan("ART-77")
        # partial number must NOT match
        self.scan("ART-7")
        items = self.items_settled()
        self.assertEqual(items["5005"]["name"], "LED-Par 64")
        self.assertEqual(items["ART-77"]["name"], "Kabeltrommel 50 m")
        self.assertEqual(items["ART-7"]["status"], "unknown")

    def test_real_device_answer_and_layout(self):
        # exactly what the real scanner/easyjob produced: US scanner, Pi on de
        self.scan('BT"si658')
        end = time.time() + 5
        while time.time() < end and "BT@si658" not in self.items_settled():
            time.sleep(0.2)
        items = self.items_settled()
        self.assertEqual(items["BT@si658"]["name"], "Shure ULXD4 Funkempfänger")
        self.assertEqual(items["BT@si658"]["status"], "ok")
        # an unknown code (Id 0 echo) must stay unknown, never show the code as name
        self.scan("NOPE-1")
        self.assertEqual(self.items_settled()["NOPE-1"]["status"], "unknown")

    def test_layout_mismatch_corrected(self):
        # scanner on US layout, Pi decodes German: '@si1' arrives as '"si1'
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
        # toggling with the now-correct code removes it
        time.sleep(0.6)
        self.assertEqual(self.scan("@si1")["result"], "removed")

    def test_clear_archives(self):
        self.scan("4002")
        self.items_settled()
        self.assertEqual(self.scan("QUICKSCAN-LEEREN")["result"], "cleared")
        self.assertEqual(self.state()["count"], 0)
        arch = os.listdir(os.path.join(self.tmp, "share", "archiv"))
        self.assertEqual(len(arch), 1)
        self.assertEqual(len(self.csv_rows()), 1)

    def test_offline_cache_and_retry(self):
        self.scan("4001")
        self.items_settled()
        time.sleep(0.6)
        self.scan("4001")  # remove again; name now cached
        self.mock.terminate()
        self.mock.wait()
        time.sleep(0.6)
        self.scan("4001")
        self.scan("4002")  # never seen -> no name while offline
        items = self.items_settled()
        self.assertEqual(items["4001"]["name"], "Shure SM58 Mikrofon")
        self.assertEqual(items["4001"]["status"], "cached")
        self.assertEqual(items["4002"]["status"], "offline")
        self.assertEqual(self.state()["easyjob"], "offline")
        self.start_mock()  # easyjob back -> retry loop fills in names
        end = time.time() + 6
        while time.time() < end and self.items_settled()["4002"]["status"] != "ok":
            time.sleep(0.3)
        items = self.items_settled()
        self.assertEqual(items["4002"]["name"], "XLR-Kabel 10 m")
        self.assertEqual(items["4001"]["status"], "ok")

    def test_static_and_paths(self):
        html = urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/").read().decode()
        self.assertIn("Quickscan", html)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/../store.py")


    # ---- admin area ----
    def post(self, path, body, cookie=None, ctype="application/json"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.qs_port}{path}",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": ctype, **({"Cookie": cookie} if cookie else {})})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def login(self, pw="geheim1"):
        code, data, headers = self.post("/api/admin/login", {"password": pw})
        cookie = headers.get("Set-Cookie", "").split(";")[0] if code == 200 else None
        return code, cookie

    def test_admin_requires_login(self):
        self.assertEqual(self.post("/api/admin/settings", {"easyjob_url": "x"})[0], 401)
        self.assertEqual(self.login("falsch")[0], 401)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(f"http://127.0.0.1:{self.qs_port}/api/admin/settings")
        self.assertEqual(cm.exception.code, 401)
        # non-JSON posts are refused (CSRF protection)
        self.assertEqual(self.post("/api/scan", {"barcode": "1"}, ctype="text/plain")[0], 415)

    def test_admin_change_credentials_live(self):
        code, cookie = self.login()
        self.assertEqual(code, 200)
        # wrong password -> test fails with a clear message, nothing saved
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": f"http://127.0.0.1:{self.ej_port}",
                                  "easyjob_user": "test", "easyjob_password": "nope"}, cookie)
        self.assertFalse(data["ok"])
        self.assertIn("Passwort", data["messages"][0])
        # unreachable address
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": "http://127.0.0.1:1",
                                  "easyjob_user": "test"}, cookie)
        self.assertFalse(data["ok"])
        self.assertIn("nicht erreichbar", data["messages"][0])
        # save broken creds -> scans resolve offline
        self.post("/api/admin/settings", {"easyjob_url": f"127.0.0.1:{self.ej_port}",
                  "easyjob_user": "test", "easyjob_password": "nope", "title": "Lager B"}, cookie)
        self.scan("4001")
        self.assertEqual(self.items_settled()["4001"]["status"], "offline")
        self.assertEqual(self.state()["title"], "Lager B")
        # fix password (empty fields keep nothing else broken) -> list items resolved again
        code, data, _ = self.post("/api/admin/settings", {"easyjob_url": f"http://127.0.0.1:{self.ej_port}",
                                  "easyjob_user": "test", "easyjob_password": "test",
                                  "title": "Lager B"}, cookie)
        self.assertTrue(data["ok"], data)
        end = time.time() + 5
        while time.time() < end and self.items_settled()["4001"]["status"] != "ok":
            time.sleep(0.2)
        self.assertEqual(self.items_settled()["4001"]["name"], "Shure SM58 Mikrofon")
        # settings never return the password; empty password keeps the stored one
        s = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.qs_port}/api/admin/settings", headers={"Cookie": cookie})).read())
        self.assertNotIn("easyjob_password", s)
        self.assertTrue(s["easyjob_password_set"])
        code, data, _ = self.post("/api/admin/test", {"easyjob_url": s["easyjob_url"],
                                  "easyjob_user": "test", "easyjob_password": "", "barcode": "@si1"}, cookie)
        self.assertTrue(data["ok"])
        self.assertIn("Barco", data["messages"][-1])
        # settings.json is private
        mode = os.stat(os.path.join(self.tmp, "data", "settings.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_admin_scanner_settings(self):
        _, cookie = self.login()
        def get(path):
            return json.loads(urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{self.qs_port}{path}", headers={"Cookie": cookie})).read())
        st = get("/api/admin/scanner")
        self.assertEqual(st["mode"], "evdev")
        self.assertIn("recent", st)
        # partial save: only scanner fields, easyjob settings stay untouched
        before = get("/api/admin/settings")
        code, data, _ = self.post("/api/admin/settings", {"scanner_mode": "browser",
                                                          "scanner_layout": "us"}, cookie)
        self.assertEqual(code, 200)
        after = get("/api/admin/settings")
        self.assertEqual(after["scanner_mode"], "browser")
        self.assertEqual(after["scanner_layout"], "us")
        self.assertEqual(after["easyjob_url"], before["easyjob_url"])
        self.assertTrue(self.state()["browser_scanner"])

    def test_admin_password_change_and_clear(self):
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
