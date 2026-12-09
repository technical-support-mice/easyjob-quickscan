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
                   CACHE_MAX_AGE_HOURS="0")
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


if __name__ == "__main__":
    unittest.main()
