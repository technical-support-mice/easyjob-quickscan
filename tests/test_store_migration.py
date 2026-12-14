"""Update von einer älteren Version: Datenbank ohne Spalte „user“ und
protokoll.csv mit alter Kopfzeile müssen beim Start übernommen werden."""
import csv
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from store import Store  # noqa: E402


class MigrationTest(unittest.TestCase):
    def test_old_database_and_log(self):
        tmp = tempfile.mkdtemp()
        data, share = os.path.join(tmp, "data"), os.path.join(tmp, "share")
        os.makedirs(data)
        os.makedirs(share)
        db = sqlite3.connect(os.path.join(data, "quickscan.db"))
        db.executescript("""
            CREATE TABLE items(barcode TEXT PRIMARY KEY, name TEXT, status TEXT, scanned_at TEXT);
            CREATE TABLE log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, action TEXT,
                             barcode TEXT, name TEXT);
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO meta VALUES('cache_version', '2');
            INSERT INTO items VALUES('4001', 'Mikrofon', 'ok', '2026-12-08 09:00:00');
        """)
        db.commit()
        db.close()
        with open(os.path.join(share, "protokoll.csv"), "w", encoding="utf-8-sig", newline="") as f:
            f.write("Zeitpunkt;Aktion;Barcode;Artikel\r\n2026-12-08 09:00:00;rein;4001;Mikrofon\r\n")

        st = Store(data, share)
        self.assertEqual(st.items(), [dict(barcode="4001", name="Mikrofon", status="ok",
                                           scanned_at="2026-12-08 09:00:00", user="", note="", qty=1)])
        st.add("4002", "Kabel", "ok", "Eva")
        with open(os.path.join(share, "protokoll.csv"), encoding="utf-8-sig") as f:
            rows = list(csv.reader(f, delimiter=";"))
        self.assertEqual(rows[0], ["Zeitpunkt", "Aktion", "Barcode", "Artikel", "Benutzer", "Notiz", "Anzahl"])
        self.assertEqual(rows[1][1:], ["rein", "4001", "Mikrofon"])     # alte Zeile bleibt
        self.assertEqual(rows[2][1:], ["rein", "4002", "Kabel", "Eva", "", "1"])
        self.assertTrue(st.set_note("4002", "Regal 3", "Eva"))
        self.assertEqual([i["note"] for i in st.items() if i["barcode"] == "4002"], ["Regal 3"])
        self.assertEqual(st.set_qty("4001", 3, "Eva"), ("Mikrofon", 1))    # alte Zeile: Stückzahl 1
        self.assertEqual(st.qty_of("4001"), 3)
        # zweiter Start: nichts doppelt
        Store(data, share)
        with open(os.path.join(share, "protokoll.csv"), encoding="utf-8-sig") as f:
            self.assertEqual(sum(1 for line in f if line.startswith("Zeitpunkt")), 1)


if __name__ == "__main__":
    unittest.main()
