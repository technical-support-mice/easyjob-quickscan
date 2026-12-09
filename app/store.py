"""Local state: the current quick list, a name cache and a scan log (SQLite),
plus CSV files in the SMB share directory."""
import csv
import io
import os
import sqlite3
import threading
from datetime import datetime

CSV_HEADER = ["Barcode", "Artikel", "Gescannt_am", "Status"]
LOG_HEADER = ["Zeitpunkt", "Aktion", "Barcode", "Artikel"]

STATUS_TEXT = {
    "ok": "easyjob",
    "cached": "Cache (easyjob offline)",
    "unknown": "UNBEKANNT",
    "offline": "Name fehlt (easyjob offline)",
    "pending": "wird geladen",
}


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Store:
    def __init__(self, data_dir, share_dir):
        self.share_dir = share_dir
        os.makedirs(data_dir, exist_ok=True)
        os.makedirs(os.path.join(share_dir, "archiv"), exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(os.path.join(data_dir, "quickscan.db"),
                                  check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS items(
                barcode TEXT PRIMARY KEY, name TEXT, status TEXT, scanned_at TEXT);
            CREATE TABLE IF NOT EXISTS cache(
                barcode TEXT PRIMARY KEY, name TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, action TEXT,
                barcode TEXT, name TEXT);
        """)
        self.db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        self._migrate_cache()
        self.db.commit()
        self.version = 1
        self.write_csv()

    CACHE_VERSION = "2"

    def _migrate_cache(self):
        """Cache format 2: earlier versions stored easyjob's 'not found' echo (the
        code itself) as article name. Drop the old cache once and look names up again."""
        row = self.db.execute("SELECT value FROM meta WHERE key='cache_version'").fetchone()
        if row and row[0] == self.CACHE_VERSION:
            return
        self.db.execute("DELETE FROM cache")
        self.db.execute("UPDATE items SET status='pending' WHERE status IN ('ok','cached')")
        self.db.execute("UPDATE items SET name=NULL WHERE name=barcode")
        self.db.execute("INSERT OR REPLACE INTO meta VALUES('cache_version', ?)", (self.CACHE_VERSION,))

    # ---- list -------------------------------------------------------------
    def items(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT barcode, name, status, scanned_at FROM items "
                "ORDER BY scanned_at DESC, rowid DESC").fetchall()
        return [dict(barcode=b, name=n, status=s, scanned_at=t) for b, n, s, t in rows]

    def has(self, barcode):
        with self.lock:
            return self.db.execute("SELECT 1 FROM items WHERE barcode=?",
                                   (barcode,)).fetchone() is not None

    def add(self, barcode, name, status):
        with self.lock:
            ts = now_str()
            self.db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?)",
                            (barcode, name, status, ts))
            self._log("rein", barcode, name)
            self._changed()

    def remove(self, barcode):
        with self.lock:
            row = self.db.execute("SELECT name FROM items WHERE barcode=?",
                                  (barcode,)).fetchone()
            self.db.execute("DELETE FROM items WHERE barcode=?", (barcode,))
            self._log("raus", barcode, row[0] if row else None)
            self._changed()
            return row[0] if row else None

    def update_name(self, barcode, name, status):
        with self.lock:
            cur = self.db.execute(
                "UPDATE items SET name=?, status=? WHERE barcode=?",
                (name, status, barcode))
            if cur.rowcount:
                self._changed()

    def rename(self, old, new):
        """Correct a barcode on the list (e.g. after a keyboard-layout fix)."""
        with self.lock:
            if old == new:
                return
            if self.has(new):
                self.db.execute("DELETE FROM items WHERE barcode=?", (old,))
            else:
                self.db.execute("UPDATE items SET barcode=? WHERE barcode=?", (new, old))
            self._log("korrigiert", new, f"vorher {old}")
            self._changed()

    def by_status(self, *statuses):
        with self.lock:
            q = "SELECT barcode FROM items WHERE status IN (%s)" % ",".join("?" * len(statuses))
            return [r[0] for r in self.db.execute(q, statuses)]

    def pending(self):
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT barcode FROM items WHERE status IN ('offline','pending','cached')")]

    def clear(self):
        """Archive the current list as CSV and empty it."""
        with self.lock:
            items = self.items()
            archive = None
            if items:
                stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
                archive = os.path.join(self.share_dir, "archiv", f"liste_{stamp}.csv")
                self._write_atomic(archive, self._csv_text(items))
            self.db.execute("DELETE FROM items")
            self._log("liste geleert", "", f"{len(items)} Artikel archiviert")
            self._changed()
            return archive

    # ---- cache ------------------------------------------------------------
    def cached_name(self, barcode):
        with self.lock:
            r = self.db.execute("SELECT name, updated_at FROM cache WHERE barcode=?",
                                (barcode,)).fetchone()
        return (r[0], r[1]) if r else (None, None)

    def cache_put(self, barcode, name):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                            (barcode, name, now_str()))
            self.db.commit()

    # ---- internals --------------------------------------------------------
    def _log(self, action, barcode, name):
        ts = now_str()
        self.db.execute("INSERT INTO log(ts, action, barcode, name) VALUES(?,?,?,?)",
                        (ts, action, barcode, name))
        path = os.path.join(self.share_dir, "protokoll.csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            if new:
                w.writerow(LOG_HEADER)
            w.writerow([ts, action, barcode, name or ""])

    def _changed(self):
        self.db.commit()
        self.version += 1
        self.write_csv()

    def _csv_text(self, items):
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(CSV_HEADER)
        for it in sorted(items, key=lambda i: i["scanned_at"]):
            w.writerow([it["barcode"], it["name"] or "",
                        it["scanned_at"], STATUS_TEXT.get(it["status"], it["status"])])
        return buf.getvalue()

    def write_csv(self):
        with self.lock:
            text = self._csv_text(self.items())
            self._write_atomic(os.path.join(self.share_dir, "quickscan_liste.csv"), text)

    @staticmethod
    def _write_atomic(path, text):
        tmp = path + ".tmp"
        # utf-8-sig: BOM so that Excel opens umlauts correctly
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
