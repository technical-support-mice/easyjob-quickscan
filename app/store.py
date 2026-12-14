"""Lokale Datenhaltung: aktuelle Liste, Namens-Cache, Protokoll (SQLite) und
die CSV-Dateien auf der Samba-Freigabe.

Datenbank: DATA_DIR/quickscan.db (Standard /var/lib/quickscan/quickscan.db)

    items  – aktuelle Liste         barcode (PK), name, status, scanned_at, user, note, qty
    cache  – Artikelnamen-Cache     barcode (PK), name, updated_at
    log    – jede Aktion            id, ts, action, barcode, name, user, note, qty
    users  – Benutzer (Ausweise)    id (PK), name, barcode (eindeutig), created
    meta   – interne Versionen      key (PK), value   (z. B. cache_version)
Die Spalte ``user`` enthält den Namen des Benutzers, der den Eintrag zuletzt
geändert hat – Scan, Stückzahl oder Notiz (leer = niemand angemeldet; eine
Änderung ohne bekannten Benutzer lässt den Namen stehen), ``note`` die Notiz, die man am
Touchscreen zu einem Eintrag schreiben kann (höchstens NOTE_MAX Zeichen),
``qty`` die Stückzahl (1 bis QTY_MAX, per Plus/Minus änderbar; leer = 1).
Ältere Datenbanken bekommen die Spalten beim Start automatisch (_migrate_columns).

Status eines Listeneintrags (Spalte items.status):
    pending  Name wird gerade geladen
    ok       Name aus easyjob
    cached   easyjob offline, Name aus dem Cache
    offline  easyjob offline, kein Name bekannt
    unknown  easyjob kennt den Barcode nicht

Dateien in SHARE_DIR (Standard /srv/quickscan, per Samba freigegeben):
    quickscan_liste.csv          aktuelle Liste (nach jeder Änderung neu geschrieben)
    protokoll.csv                jede Aktion (rein/raus/geleert/korrigiert/an- und abgemeldet/
                                 abgelehnt/notiz/anzahl), wird fortgeschrieben
    archiv/liste_<Zeit>.csv      Stand der Liste bei jedem Leeren
Alle CSV: Trennzeichen Semikolon, UTF-8 mit BOM (Excel zeigt Umlaute richtig).
"""
import csv
import io
import os
import secrets
import sqlite3
import threading
from datetime import datetime

# Neue Spalten immer hinten anhängen, damit vorhandene Auswertungen passen
CSV_HEADER = ["Barcode", "Artikel", "Gescannt_am", "Status", "Benutzer", "Notiz", "Anzahl"]
LOG_HEADER = ["Zeitpunkt", "Aktion", "Barcode", "Artikel", "Benutzer", "Notiz", "Anzahl"]
NOTE_MAX = 200   # maximale Länge einer Notiz (Zeichen)
QTY_MAX = 9999   # größte Stückzahl eines Eintrags

# Automatisch erzeugte Benutzer-Barcodes: Präfix + 6 Zeichen. Ohne Y/Z (auf
# deutschem und US-Layout vertauscht) und ohne 0/O/1/I (leicht verwechselt).
USER_PREFIX = "QSU-"
USER_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWX23456789"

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
        self.db.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            barcode TEXT NOT NULL UNIQUE COLLATE NOCASE, created TEXT)""")
        self._migrate_columns()
        self._migrate_cache()
        self.db.commit()
        self._migrate_log_header()
        self.version = 1
        self.write_csv()

    def _migrate_columns(self):
        """Spalten ``user``, ``note`` und ``qty`` in items und log nachrüsten (ältere Datenbanken)."""
        for table in ("items", "log"):
            cols = [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]
            for col, typ in (("user", "TEXT"), ("note", "TEXT"), ("qty", "INTEGER")):
                if col not in cols:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")

    def _migrate_log_header(self):
        """protokoll.csv einer älteren Version: Kopfzeile auf LOG_HEADER bringen
        (neue Spalten stehen immer hinten). Die alten Zeilen bleiben, wie sie sind."""
        path = os.path.join(self.share_dir, "protokoll.csv")
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                text = f.read()
        except OSError:
            return
        first, _, rest = text.partition("\n")
        if first.strip() == ";".join(LOG_HEADER):
            return
        buf = io.StringIO()
        csv.writer(buf, delimiter=";").writerow(LOG_HEADER)
        self._write_atomic(path, buf.getvalue() + rest)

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
                "SELECT barcode, name, status, scanned_at, user, note, qty FROM items "
                "ORDER BY scanned_at DESC, rowid DESC").fetchall()
        return [dict(barcode=b, name=n, status=s, scanned_at=t, user=u or "", note=no or "",
                     qty=q or 1)
                for b, n, s, t, u, no, q in rows]

    def has(self, barcode):
        with self.lock:
            return self.db.execute("SELECT 1 FROM items WHERE barcode=?",
                                   (barcode,)).fetchone() is not None

    def add(self, barcode, name, status, user=None):
        """Eintrag hinzufügen (Aktion „rein“). user = angemeldeter Benutzer (Name) oder None."""
        with self.lock:
            ts = now_str()
            self.db.execute("INSERT OR REPLACE INTO items(barcode, name, status, scanned_at, user, qty) "
                            "VALUES(?,?,?,?,?,1)", (barcode, name, status, ts, user))
            self._log("rein", barcode, name, user, qty=1)
            self._changed()

    def remove(self, barcode, user=None):
        """Eintrag entfernen (Aktion „raus“). Gibt den bisherigen Namen zurück."""
        with self.lock:
            row = self.db.execute("SELECT name, note, qty FROM items WHERE barcode=?",
                                  (barcode,)).fetchone()
            self.db.execute("DELETE FROM items WHERE barcode=?", (barcode,))
            # Notiz und Stückzahl gehen mit ins Protokoll, damit sie nach dem Austragen
            # nicht verloren sind
            self._log("raus", barcode, row[0] if row else None, user, row[1] if row else None,
                      (row[2] or 1) if row else None)
            self._changed()
            return row[0] if row else None

    def set_note(self, barcode, note, user=None):
        """Notiz eines Listeneintrags setzen ("" = löschen). False, wenn der Eintrag fehlt."""
        with self.lock:
            row = self.db.execute("SELECT name FROM items WHERE barcode=?", (barcode,)).fetchone()
            if not row:
                return False
            # user: wer zuletzt geändert hat (ohne bekannten Benutzer bleibt der alte Name)
            self.db.execute("UPDATE items SET note=?, user=COALESCE(?, user) WHERE barcode=?",
                            (note or None, user or None, barcode))
            self._log("notiz" if note else "notiz gelöscht", barcode, row[0], user, note)
            self._changed()
            return True

    def qty_of(self, barcode):
        """Stückzahl eines Listeneintrags oder None, wenn er nicht auf der Liste steht."""
        with self.lock:
            row = self.db.execute("SELECT qty FROM items WHERE barcode=?", (barcode,)).fetchone()
        return (row[0] or 1) if row else None

    def set_qty(self, barcode, qty, user=None):
        """Stückzahl eines Listeneintrags setzen (1..QTY_MAX, Aufrufer prüft).
        Rückgabe (Name, bisherige Stückzahl) oder None, wenn der Eintrag fehlt.
        Ins Protokoll kommt eine Zeile „anzahl“ mit der neuen Stückzahl – nur wenn
        sie sich wirklich ändert; dann steht user auch als „zuletzt geändert von“
        in der Zeile."""
        with self.lock:
            row = self.db.execute("SELECT name, qty FROM items WHERE barcode=?", (barcode,)).fetchone()
            if not row:
                return None
            old = row[1] or 1
            if qty != old:
                self.db.execute("UPDATE items SET qty=?, user=COALESCE(?, user) WHERE barcode=?",
                                (qty, user or None, barcode))
                self._log("anzahl", barcode, row[0], user, qty=qty)
                self._changed()
            return row[0], old

    def log_action(self, action, barcode="", name=None, user=None):
        """Sonstige Aktion ins Protokoll schreiben (z. B. angemeldet, abgelehnt)."""
        with self.lock:
            self._log(action, barcode, name, user)
            self.db.commit()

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

    def clear(self, user=None):
        """Aktuelle Liste als CSV ins Archiv schreiben und leeren. Gibt den Archivpfad zurück."""
        with self.lock:
            items = self.items()
            archive = None
            if items:
                stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
                archive = os.path.join(self.share_dir, "archiv", f"liste_{stamp}.csv")
                self._write_atomic(archive, self._csv_text(items))
            self.db.execute("DELETE FROM items")
            self._log("liste geleert", "", f"{len(items)} Artikel archiviert", user)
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

    # ---- Benutzer (Ausweise) -----------------------------------------------------
    def users(self):
        """Alle Benutzer, alphabetisch."""
        with self.lock:
            rows = self.db.execute("SELECT id, name, barcode, created FROM users "
                                   "ORDER BY name COLLATE NOCASE, id").fetchall()
        return [dict(id=i, name=n, barcode=b, created=c) for i, n, b, c in rows]

    def user_count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def user_find(self, barcode):
        """Benutzer zu einem gescannten Code (Groß-/Kleinschreibung egal) oder None."""
        with self.lock:
            r = self.db.execute("SELECT id, name, barcode FROM users WHERE barcode=?",
                                (barcode,)).fetchone()
        return dict(id=r[0], name=r[1], barcode=r[2]) if r else None

    def user_add(self, name, barcode=""):
        """Benutzer anlegen. Leerer Barcode = automatisch erzeugen (QSU-XXXXXX).
        Gibt den neuen Benutzer zurück; ValueError, wenn der Barcode schon vergeben ist."""
        with self.lock:
            if not barcode:
                while True:
                    barcode = USER_PREFIX + "".join(secrets.choice(USER_ALPHABET) for _ in range(6))
                    if not self.user_find(barcode):
                        break
            elif self.user_find(barcode):
                raise ValueError(f"Der Barcode {barcode} gehört schon einem anderen Benutzer.")
            cur = self.db.execute("INSERT INTO users(name, barcode, created) VALUES(?,?,?)",
                                  (name, barcode, now_str()))
            self.db.commit()
            return dict(id=cur.lastrowid, name=name, barcode=barcode)

    def user_get(self, user_id):
        with self.lock:
            r = self.db.execute("SELECT id, name, barcode FROM users WHERE id=?",
                                (user_id,)).fetchone()
        return dict(id=r[0], name=r[1], barcode=r[2]) if r else None

    def user_delete(self, user_id):
        """Benutzer löschen. Seine bisherigen Listeneinträge behalten den Namen."""
        with self.lock:
            cur = self.db.execute("DELETE FROM users WHERE id=?", (user_id,))
            self.db.commit()
            return cur.rowcount > 0

    # ---- intern ----------------------------------------------------------------
    def _log(self, action, barcode, name, user=None, note=None, qty=None):
        """Aktion in die Tabelle log und an protokoll.csv anhängen."""
        ts = now_str()
        self.db.execute("INSERT INTO log(ts, action, barcode, name, user, note, qty) "
                        "VALUES(?,?,?,?,?,?,?)", (ts, action, barcode, name, user, note, qty))
        path = os.path.join(self.share_dir, "protokoll.csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            if new:
                w.writerow(LOG_HEADER)
            w.writerow([ts, action, barcode, name or "", user or "", note or "",
                        "" if qty is None else qty])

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
            w.writerow([it["barcode"], it["name"] or "", it["scanned_at"],
                        STATUS_TEXT.get(it["status"], it["status"]), it.get("user") or "",
                        it.get("note") or "", it.get("qty") or 1])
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
