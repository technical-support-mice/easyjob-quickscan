"""Lokale Datenhaltung: aktuelle Liste, Namens-Cache, Protokoll (SQLite) und
die CSV-Dateien auf der Samba-Freigabe.

Datenbank: DATA_DIR/quickscan.db (Standard /var/lib/quickscan/quickscan.db)

    items  – aktuelle Liste         barcode (PK), name, status, scanned_at
    cache  – Artikelnamen-Cache     barcode (PK), name, updated_at
    log    – jede Aktion            id, ts, action, barcode, name
    meta   – interne Versionen      key (PK), value   (z. B. cache_version)

Status eines Listeneintrags (Spalte items.status):
    pending  Name wird gerade geladen
    ok       Name aus easyjob
    cached   easyjob offline, Name aus dem Cache
    offline  easyjob offline, kein Name bekannt
    unknown  easyjob kennt den Barcode nicht

Dateien in SHARE_DIR (Standard /srv/quickscan, per Samba freigegeben):
    quickscan_liste.csv          aktuelle Liste (nach jeder Änderung neu geschrieben)
    protokoll.csv                jede Aktion (rein/raus/geleert/korrigiert), wird fortgeschrieben
    archiv/liste_<Zeit>.csv      Stand der Liste bei jedem Leeren
Alle CSV: Trennzeichen Semikolon, UTF-8 mit BOM (Excel zeigt Umlaute richtig).
"""
import csv
import io
import os
import sqlite3
import threading
from datetime import datetime

CSV_HEADER = ["Barcode", "Artikel", "Gescannt_am", "Status"]
LOG_HEADER = ["Zeitpunkt", "Aktion", "Barcode", "Artikel"]

# Klartext der Status-Werte für die Spalte "Status" in der CSV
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
    """Zugriff auf Liste, Cache und Protokoll. Alle Methoden sind thread-sicher (RLock).

    ``version`` wird bei jeder Listenänderung erhöht; die Anzeige erkennt daran,
    dass sie neu zeichnen muss.
    """

    # Erhöhen, wenn alte Cache-Einträge ungültig werden (siehe _migrate_cache)
    CACHE_VERSION = "2"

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

    def _migrate_cache(self):
        """Cache-Version 2: Frühere Versionen haben easyjobs „nicht gefunden“-Antwort
        (die den Code nur wiederholt) als Artikelnamen gespeichert. Den alten Cache
        einmal verwerfen und alle Listeneinträge neu nachschlagen lassen."""
        row = self.db.execute("SELECT value FROM meta WHERE key='cache_version'").fetchone()
        if row and row[0] == self.CACHE_VERSION:
            return
        self.db.execute("DELETE FROM cache")
        self.db.execute("UPDATE items SET status='pending' WHERE status IN ('ok','cached')")
        self.db.execute("UPDATE items SET name=NULL WHERE name=barcode")
        self.db.execute("INSERT OR REPLACE INTO meta VALUES('cache_version', ?)", (self.CACHE_VERSION,))

    # ---- Liste -------------------------------------------------------------------
    def items(self):
        """Alle Einträge, neueste zuerst."""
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
        """Eintrag hinzufügen (Aktion „rein“)."""
        with self.lock:
            ts = now_str()
            self.db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?)",
                            (barcode, name, status, ts))
            self._log("rein", barcode, name)
            self._changed()

    def remove(self, barcode):
        """Eintrag entfernen (Aktion „raus“). Gibt den bisherigen Namen zurück."""
        with self.lock:
            row = self.db.execute("SELECT name FROM items WHERE barcode=?",
                                  (barcode,)).fetchone()
            self.db.execute("DELETE FROM items WHERE barcode=?", (barcode,))
            self._log("raus", barcode, row[0] if row else None)
            self._changed()
            return row[0] if row else None

    def update_name(self, barcode, name, status):
        """Name/Status eines Eintrags setzen (nach der easyjob-Abfrage)."""
        with self.lock:
            cur = self.db.execute(
                "UPDATE items SET name=?, status=? WHERE barcode=?",
                (name, status, barcode))
            if cur.rowcount:
                self._changed()

    def rename(self, old, new):
        """Barcode eines Eintrags korrigieren (z. B. nach Erkennung des falschen Layouts)."""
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
        """Barcodes aller Einträge mit einem der angegebenen Status."""
        with self.lock:
            q = "SELECT barcode FROM items WHERE status IN (%s)" % ",".join("?" * len(statuses))
            return [r[0] for r in self.db.execute(q, statuses)]

    def pending(self):
        """Einträge, deren Name später erneut bei easyjob versucht werden soll."""
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT barcode FROM items WHERE status IN ('offline','pending','cached')")]

    def clear(self):
        """Aktuelle Liste als CSV ins Archiv schreiben und leeren. Gibt den Archivpfad zurück."""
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

    # ---- Namens-Cache ------------------------------------------------------------
    def cached_name(self, barcode):
        """(name, updated_at) aus dem Cache oder (None, None)."""
        with self.lock:
            r = self.db.execute("SELECT name, updated_at FROM cache WHERE barcode=?",
                                (barcode,)).fetchone()
        return (r[0], r[1]) if r else (None, None)

    def cache_put(self, barcode, name):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                            (barcode, name, now_str()))
            self.db.commit()

    # ---- intern ----------------------------------------------------------------
    def _log(self, action, barcode, name):
        """Aktion in die Tabelle log und an protokoll.csv anhängen."""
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
        """Nach jeder Listenänderung: speichern, Version erhöhen, CSV neu schreiben."""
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
        """quickscan_liste.csv auf der Freigabe neu schreiben."""
        with self.lock:
            text = self._csv_text(self.items())
            self._write_atomic(os.path.join(self.share_dir, "quickscan_liste.csv"), text)

    @staticmethod
    def _write_atomic(path, text):
        """Erst in .tmp schreiben, dann umbenennen – so liest niemand eine halbe Datei.
        (.tmp-Dateien sind in Samba per „veto files“ ausgeblendet.)"""
        tmp = path + ".tmp"
        # utf-8-sig: mit BOM, damit Excel Umlaute richtig anzeigt
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
