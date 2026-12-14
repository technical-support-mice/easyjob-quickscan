#!/usr/bin/env python3
"""Quickscan – Hauptprogramm (Webserver + Scan-Logik).

Schnell-Entnahme-Liste fürs Lager: Ein USB-Barcodescanner am Raspberry Pi
scannt Artikel; der Artikelname kommt aus easyjob (nur lesend).

    1× scannen  -> Artikel kommt auf die Liste
    2× scannen  -> Artikel geht wieder runter
    Keine Rückfragen, in easyjob wird NICHTS gebucht.
    Benutzer-Ausweis scannen -> Benutzer angemeldet; die folgenden Scans
    merken sich seinen Namen (Pflicht, sobald Benutzer angelegt sind und
    „Anmeldung erforderlich“ an ist). Abmeldung: Ausweis erneut scannen,
    „Abmelden“ antippen oder nach USER_TIMEOUT_MIN ohne Scan.

Aufbau (Details in ENTWICKLER.md):

    scanner_evdev.py  liest den Scanner direkt  ──┐
    Browser (app.js)  Tastatur-Fallback        ──┼─> Quickscan.scan()
                                                 │       │
                                                 │       ├─ store.py   Liste/Cache (SQLite) + CSV
                                                 │       └─ easyjob.py Artikelname (GET)
    Anzeige (index.html/app.js) ── fragt alle 0,7 s /api/state ab;
                                   Antippen eines Artikels -> /api/qr.svg (qr.py)
    Admin   (admin.html/admin.js) ─ /api/admin/*  (passwortgeschützt)
                                   Ausweise drucken -> /admin/ausweise (badges.py,
                                   code128.py, qr.py)

Start: systemd-Dienst ``quickscan`` (siehe systemd/quickscan.service).
Konfiguration: /etc/quickscan/config.env; Werte aus dem Admin-Bereich
(/var/lib/quickscan/settings.json) haben Vorrang.
"""
import json
import logging
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import badges
import qr
from easyjob import EasyjobClient, OK, UNKNOWN, check_connection
from settings import Settings
from store import NOTE_MAX, QTY_MAX, Store

log = logging.getLogger("quickscan")
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")        # Weboberfläche (HTML/JS/CSS)
SESSION_HOURS = 8                            # Gültigkeit einer Admin-Anmeldung
WEB_USER = "Webinterface"                    # Benutzername für PC-Eingaben ohne Auswahl


# =============================================================================
# Konfiguration lesen
# =============================================================================
def _read_config_file(path):
    """Liest KEY=WERT-Zeilen wörtlich ein.

    Bewusst nicht über systemd (EnvironmentFile), weil systemd Zeichen wie
    $, Anführungszeichen und Backslashes in Passwörtern verändern würde.
    """
    values = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if line and not line.lstrip().startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    values[k.strip()] = v
    except OSError:
        pass
    return values


# Einmal beim Start einlesen. CONFIG_FILE erlaubt eine andere Datei (Tests).
_FILE = _read_config_file(os.environ.get("CONFIG_FILE", "/etc/quickscan/config.env"))


def raw(name, default=""):
    """Wert aus config.env (Vorrang) oder Umgebungsvariable, unverändert."""
    return _FILE[name] if name in _FILE else os.environ.get(name, default)


def env(name, default=""):
    """Wie raw(), aber ohne Leerzeichen am Anfang/Ende."""
    return raw(name, default).strip()


def _num(v, lo, hi):
    """Zahl aus Formular/config.env ("5", "5,5", 7.0) auf lo–hi begrenzen; ungültig -> None."""
    try:
        return round(min(float(hi), max(float(lo), float(str(v).replace(",", ".")))), 2)
    except (TypeError, ValueError):
        return None


def _cm(v):
    """Zentimeter-Angabe für den QR-Code prüfen: auf 2–20 begrenzt, ungültig -> None."""
    n = _num(v, 2, 20)
    return None if n is None else round(n, 1)


def truthy(v):
    """'1', 'true', 'ja' … -> True;  '0', 'false', 'no', 'nein', '' -> False."""
    return str(v).strip().lower() not in ("0", "false", "no", "nein", "")


class Config:
    """Alle Einstellungen aus config.env (Beschreibung: config.example.env).

    Die Werte in ``env_settings`` sind im Admin-Bereich änderbar; dort
    gespeicherte Werte (settings.json) überschreiben diese Vorgaben.
    """

    def __init__(self):
        self.data_dir = env("DATA_DIR", "/var/lib/quickscan")      # SQLite + settings.json
        self.share_dir = env("SHARE_DIR", "/srv/quickscan")        # Samba-Freigabe (CSV)
        self.bind = env("BIND", "0.0.0.0")
        # Scannen/Leeren nur vom Pi selbst; andere PCs dürfen die Liste nur ansehen
        self.allow_remote_scan = env("ALLOW_REMOTE_SCAN", "0") in ("1", "true", "yes")
        self.port = int(env("PORT", "8080"))
        self.debounce_s = float(env("DEBOUNCE_SECONDS", "2"))          # Doppel-Lesung ignorieren
        self.cache_max_age_h = float(env("CACHE_MAX_AGE_HOURS", "24"))  # Namens-Cache gilt so lange
        self.retry_s = float(env("RETRY_SECONDS", "30"))               # fehlende Namen nachladen
        self.health_s = float(env("HEALTH_SECONDS", "60"))             # easyjob-Prüfung für die LED
        self.clear_codes = {c.strip() for c in env("CLEAR_BARCODES", "QUICKSCAN-LEEREN").split(",")
                            if c.strip()}                              # Barcodes zum Leeren
        self.scanner_device = env("SCANNER_DEVICE")                    # leer = automatisch
        self.scanner_max_gap_ms = float(env("SCANNER_MAX_GAP_MS", "60"))       # Handeingabe-Filter
        self.scanner_end_timeout_ms = float(env("SCANNER_END_TIMEOUT_MS", "150"))  # Code ohne Enter
        # Im Admin-Bereich änderbar (settings.json hat Vorrang vor diesen Werten)
        self.env_settings = {
            "easyjob_url": env("EASYJOB_URL"),
            "easyjob_user": env("EASYJOB_USER"),
            "easyjob_password": raw("EASYJOB_PASSWORD"),
            "easyjob_verify_tls": truthy(env("EASYJOB_VERIFY_TLS", "1")),
            "title": env("TITLE", "Schnell-Entnahme Lager"),
            "show_cursor": truthy(env("SHOW_CURSOR", "1")),    # Mauszeiger auf der Anzeige
            "qr_size_cm": env("QR_SIZE_CM", "5"),              # QR-Code in der Zeile, Kantenlänge
            "standby_min": env("DISPLAY_STANDBY_MIN", "10"),   # Bildschirm schwarz nach (0 = nie)
            "require_user": truthy(env("REQUIRE_USER", "1")),  # Benutzer-Ausweis Pflicht
            "user_timeout_min": env("USER_TIMEOUT_MIN", "2"),  # Abmeldung nach Minuten ohne Scan
            "scanner_mode": env("SCANNER_MODE", "evdev"),      # evdev | browser
            "scanner_layout": env("SCANNER_LAYOUT", "de"),     # de | us
        }
        self.admin_password = raw("ADMIN_PASSWORD")


# =============================================================================
# Anwendungslogik
# =============================================================================
class Quickscan:
    """Zentrale Logik: Scans verarbeiten, Namen nachschlagen, Status liefern.

    Threads:
      * HTTP-Server (ein Thread pro Anfrage)
      * _retry_loop   – lädt fehlende Namen nach (alle RETRY_SECONDS)
      * _health_loop  – prüft easyjob für die Status-LED (alle HEALTH_SECONDS)
      * ScannerReader – liest den USB-Scanner (scanner_evdev.py)
      * kurzlebige Threads für _resolve() nach jedem neuen Scan
    ``self.lock`` schützt die Scan-Reihenfolge (rein/raus/Doppel-Lesung).
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.store = Store(cfg.data_dir, cfg.share_dir)
        self.settings = Settings(cfg.data_dir, cfg.env_settings, cfg.admin_password)
        self.ej = EasyjobClient("", "", "")
        self.apply_settings()
        self.lock = threading.Lock()
        self.last_code, self.last_time = None, 0.0   # für den Doppel-Lesungs-Schutz
        self.last_event = None                       # letzte Aktion -> Banner in der Anzeige
        self.wake = threading.Event()                # weckt _retry_loop sofort auf
        self.sessions = {}                           # Admin-Token -> Ablaufzeit (Epoch)
        self._ips, self._ips_time = [], 0.0          # IP-Cache für die Fußzeile
        self.reader = None                           # ScannerReader, falls gestartet
        self.layout_note = ""                        # Hinweis nach automatischer Layout-Umstellung
        self.user = None                             # angemeldeter Benutzer {id,name,barcode,expires}
        self.activity = 0                            # zählt jeden Scan hoch -> weckt die Anzeige auf
        threading.Thread(target=self._retry_loop, daemon=True).start()
        threading.Thread(target=self._health_loop, daemon=True).start()

    def apply_settings(self):
        """easyjob-Client mit den aktuellen Einstellungen (neu) konfigurieren."""
        s = self.settings
        self.ej.configure(s.get("easyjob_url"), s.get("easyjob_user"),
                          s.get("easyjob_password"), truthy(s.get("easyjob_verify_tls")))

    # ---- Scannen --------------------------------------------------------------
    def scan(self, raw, web_user=None):
        """Einen gescannten Code verarbeiten (Einstiegspunkt für alle Scan-Quellen).

        Ablauf: Doppel-Lesung? -> ignorieren. Benutzer-Ausweis? -> an-/abmelden.
        Lösch-Barcode? -> Liste archivieren und leeren. Anmeldung Pflicht, aber
        niemand angemeldet? -> ablehnen. Schon auf der Liste? -> entfernen. Sonst
        hinzufügen und den Namen im Hintergrund aus easyjob holen (oder frisch
        aus dem Cache nehmen). Jeder Eintrag merkt sich den angemeldeten Benutzer.

        web_user: Eingabe über das Webinterface (PC-Browser mit Admin-Anmeldung).
        Dann gilt der dort gewählte Name statt der Anmeldung am Pi; der
        Doppel-Lesungs-Schutz entfällt, Ausweise werden abgelehnt ("badge") und
        die Anmeldung am Pi bleibt unberührt (weder nötig noch verlängert).

        Rückgabe: {"result": "added"|"removed"|"ignored"|"cleared"|"empty"|
                   "login"|"logout"|"rejected"|"badge", ...}
        """
        code = "".join(ch for ch in (raw or "") if ch.isprintable()).strip()
        if not code:
            return {"result": "empty"}
        web = web_user is not None
        with self.lock:
            self.activity += 1   # auch ignorierte Scans wecken die Anzeige aus dem Standby
            if web:
                if self._find_user(code):   # Ausweis am PC eingetippt: niemanden am Pi anmelden
                    return {"result": "badge", "barcode": code}
                user = web_user or WEB_USER
            else:
                now = time.monotonic()
                if code == self.last_code and now - self.last_time < self.cfg.debounce_s:
                    return {"result": "ignored", "barcode": code}  # versehentliche Doppel-Lesung
                self.last_code, self.last_time = code, now
                self._expire_user()

                badge = self._find_user(code)
                if badge:
                    return self._user_scan(badge)
                user = self.user["name"] if self.user else None

            if code in self.cfg.clear_codes:
                self.clear_list(code, user)
                return {"result": "cleared"}

            if not web and not self.user and self.require_user():
                self.store.log_action("abgelehnt (nicht angemeldet)", code)
                self._event("need_user", code, None)
                return {"result": "rejected", "barcode": code}
            if not web and self.user:   # jeder Scan verlängert die Anmeldung
                self.user["expires"] = time.time() + self.user_timeout_s()

            if self.store.has(code):
                name = self.store.remove(code, user)
                self._event("removed", code, name, user)
                return {"result": "removed", "barcode": code, "name": name, "user": user}

            name, updated = self.store.cached_name(code)
            status = "cached" if name else "pending"
            self.store.add(code, name, status, user)
            self._event("added", code, name, user)

        # Cache-Name frisch genug? Dann sofort fertig, sonst bei easyjob nachfragen.
        fresh = name and updated and \
            datetime.now() - datetime.fromisoformat(updated) < timedelta(hours=self.cfg.cache_max_age_h)
        if fresh:
            self.store.update_name(code, name, "ok")
        else:
            threading.Thread(target=self._resolve, args=(code,), daemon=True).start()
        return {"result": "added", "barcode": code, "name": name, "user": user}

    def clear_list(self, code="", user=None):
        """Liste ins Archiv der Freigabe kopieren und leeren. Aufrufer hält self.lock."""
        archive = self.store.clear(user)
        self._event("cleared", code, os.path.basename(archive) if archive else "", user)
        return archive

    # ---- Benutzer (Ausweis scannen = anmelden) --------------------------------
    def require_user(self):
        """Muss vor dem Scannen ein Benutzer angemeldet sein? Nur wenn eingeschaltet
        UND mindestens ein Benutzer existiert (sonst könnte niemand mehr scannen)."""
        return truthy(self.settings.get("require_user")) and self.store.user_count() > 0

    def user_timeout_s(self):
        """Abmeldung nach so vielen Sekunden ohne Scan (USER_TIMEOUT_MIN, Standard 2 min).
        Untergrenze 0,05 min (3 s) nur für Tests; im Admin-Bereich ab 1 min."""
        n = _num(self.settings.get("user_timeout_min"), 0.05, 480)
        return (2.0 if n is None else n) * 60

    def standby_min(self):
        """Bildschirm schwarz nach so vielen Minuten ohne Scan/Berührung (0 = nie)."""
        n = _num(self.settings.get("standby_min"), 0, 240)
        return 10.0 if n is None else n

    def _find_user(self, code):
        """Benutzer zum Code suchen – auch, wenn der Scanner auf dem anderen
        Tastaturlayout steht (z. B. „QSUßABC234“ statt „QSU-ABC234“)."""
        user = self.store.user_find(code)
        if user or not self.store.user_count():
            return user
        try:
            from scanner_evdev import translate
        except Exception:
            return None
        for src, dst in (("de", "us"), ("us", "de")):
            alt = translate(code, src, dst)
            if alt != code:
                user = self.store.user_find(alt)
                if user:
                    return user
        return None

    def _user_scan(self, badge):
        """Ausweis gescannt: anmelden, Benutzer wechseln oder (eigener Ausweis
        erneut) abmelden. Aufrufer hält self.lock."""
        if self.user and self.user["id"] == badge["id"]:
            self._logout("abgemeldet", "logout")
            return {"result": "logout", "user": badge["name"]}
        if self.user:
            self._logout("abgemeldet (Benutzerwechsel)", None)
        self.user = dict(badge, expires=time.time() + self.user_timeout_s())
        self.store.log_action("angemeldet", "", None, badge["name"])
        self._event("login", "", None, badge["name"])
        log.info("Benutzer angemeldet: %s", badge["name"])
        return {"result": "login", "user": badge["name"]}

    def _logout(self, action, event):
        """Angemeldeten Benutzer abmelden. Aufrufer hält self.lock."""
        if not self.user:
            return False
        name = self.user["name"]
        self.user = None
        self.store.log_action(action, "", None, name)
        if event:
            self._event(event, "", None, name)
        log.info("Benutzer %s: %s", action, name)
        return True

    def _expire_user(self):
        """Anmeldung abgelaufen? Dann abmelden. Aufrufer hält self.lock."""
        if self.user and time.time() >= self.user["expires"]:
            self._logout("abgemeldet (Zeit abgelaufen)", "timeout")

    def set_note(self, barcode, note, web_user=None):
        """Notiz zu einem Listeneintrag (POST /api/note, /api/admin/note).
        Zeilenumbrüche und Steuerzeichen werden zu Leerzeichen, Länge höchstens
        NOTE_MAX. Im Protokoll und als „zuletzt geändert von“ in der Zeile steht
        der am Pi angemeldete Benutzer bzw. bei Eingabe über das Webinterface
        web_user (niemand angemeldet = Name bleibt). Rückgabe (HTTP-Status, Antwort)."""
        text = " ".join("".join(c if c.isprintable() else " " for c in str(note or "")).split())
        text = text[:NOTE_MAX]
        with self.lock:
            if web_user is not None:
                user = web_user or WEB_USER
            else:
                self.activity += 1
                self._expire_user()
                user = self.user["name"] if self.user else None
                if self.user:   # Tippen dauert: Anmeldung verlängern
                    self.user["expires"] = time.time() + self.user_timeout_s()
            if not self.store.set_note(str(barcode or ""), text, user):
                return 404, {"error": "Artikel ist nicht (mehr) auf der Liste"}
        return 200, {"ok": True, "note": text}

    def set_qty(self, barcode, delta=None, qty=None, web_user=None):
        """Stückzahl eines Listeneintrags ändern (POST /api/qty, /api/admin/qty):
        delta = +1/-1 von den Plus-/Minus-Knöpfen oder qty = eingetippte Zahl.
        Das Ergebnis bleibt zwischen 1 und QTY_MAX – Minus bei 1 tut nichts,
        ausgetragen wird weiter per Scan. Am Pi braucht es wie beim Scannen eine
        Anmeldung (sofern require_user()): sonst 403 mit "need_user"; jede Änderung
        verlängert die Anmeldung. Über das Webinterface zählt die Admin-Anmeldung.
        Der Benutzer steht danach in der Zeile („zuletzt geändert von“) und im
        Protokoll. Rückgabe (HTTP-Status, Antwort)."""
        try:
            delta = None if delta in (None, "") else int(delta)
            qty = None if qty in (None, "") else int(qty)
        except (TypeError, ValueError):
            return 400, {"error": "Stückzahl muss eine ganze Zahl sein"}
        if (delta is None) == (qty is None):
            return 400, {"error": "delta oder qty angeben"}
        code = str(barcode or "")
        with self.lock:
            cur = self.store.qty_of(code)
            if cur is None:
                return 404, {"error": "Artikel ist nicht (mehr) auf der Liste"}
            if web_user is not None:
                user = web_user or WEB_USER
            else:
                self.activity += 1
                self._expire_user()
                if not self.user and self.require_user():
                    self.store.log_action("anzahl abgelehnt (nicht angemeldet)", code)
                    return 403, {"error": "Nicht angemeldet – bitte zuerst Benutzer-Ausweis scannen",
                                 "need_user": True}
                user = self.user["name"] if self.user else None
                if self.user:   # wie ein Scan: Anmeldung verlängern
                    self.user["expires"] = time.time() + self.user_timeout_s()
            new = max(1, min(QTY_MAX, cur + delta if delta is not None else qty))
            self.store.set_qty(code, new, user)
        return 200, {"ok": True, "qty": new}

    def web_user(self, data):
        """Name, unter dem eine Eingabe über das Webinterface gespeichert wird:
        der im Admin-Bereich unter „Eintragen als“ gewählte Benutzer (user_id)
        oder – ohne Auswahl – WEB_USER. Rückgabe Name oder None (unbekannte id)."""
        try:
            uid = int(data.get("user_id") or 0)
        except (TypeError, ValueError):
            return None
        if not uid:
            return WEB_USER
        u = self.store.user_get(uid)
        return u["name"] if u else None

    def user_logout(self):
        """„Abmelden“ auf der Anzeige angetippt (POST /api/user/logout)."""
        with self.lock:
            self.activity += 1
            return self._logout("abgemeldet", "logout")

    def user_info(self):
        """Angemeldeter Benutzer für die Anzeige: Name + Restzeit, oder None."""
        with self.lock:
            self._expire_user()
            u = self.user
            if not u:
                return None
            return {"name": u["name"], "remaining_s": max(0, round(u["expires"] - time.time())),
                    "timeout_s": round(self.user_timeout_s())}

    def _resolve(self, code):
        """Artikelname für einen Listeneintrag holen und speichern.

        Status danach: ok (Name aus easyjob), unknown (easyjob kennt ihn nicht),
        cached (easyjob offline, Name aus Cache) oder offline (kein Name).
        cached/offline werden von _retry_loop später erneut versucht.
        """
        status, name = self.ej.lookup(code)
        if status == UNKNOWN:
            fixed = self._try_other_layout(code)
            if fixed:
                code, status, name = fixed
        if status == OK:
            self.store.cache_put(code, name)
            self.store.update_name(code, name, "ok")
        elif status == UNKNOWN:
            self.store.update_name(code, None, "unknown")
        else:  # OFFLINE: vorhandenen Cache-Namen behalten, später erneut versuchen
            cached, _ = self.store.cached_name(code)
            self.store.update_name(code, cached, "cached" if cached else "offline")
        ev = self.last_event
        if ev and ev["barcode"] == code and ev["type"] == "added":
            ev["name"] = name or ev["name"]   # Banner in der Anzeige mit Namen aktualisieren
            ev["status"] = status

    def _try_other_layout(self, code):
        """Unbekannter Code: Vielleicht steht der Scanner auf einem anderen
        Tastaturlayout als eingestellt (z. B. ``"si1`` statt ``@si1``).

        Probiert die Übersetzung ins andere Layout (de <-> us). Kennt easyjob
        diesen Code, wird der Listeneintrag korrigiert und – im evdev-Modus –
        das Scanner-Layout dauerhaft umgestellt. Rückgabe (code, status, name)
        oder None.
        """
        try:
            from scanner_evdev import translate
        except Exception:
            return None
        current = self.settings.get("scanner_layout") or "de"
        other = "us" if current == "de" else "de"
        for src, dst in ((current, other), (other, current)):
            alt = translate(code, src, dst)
            if alt == code:
                continue
            status, name = self.ej.lookup(alt)
            if status == OK:
                log.warning("Barcode %r unbekannt, aber %r gefunden -> Scanner-Layout ist %s", code, alt, dst)
                with self.lock:
                    self.store.rename(code, alt)
                    ev = self.last_event
                    if ev and ev["barcode"] == code:
                        ev["barcode"] = alt
                    if self.last_code == code:
                        self.last_code = alt
                if self.scanner_mode() == "evdev" and src == current and dst != current:
                    self.settings.update({"scanner_layout": dst})
                    self.layout_note = (f"Scanner-Layout automatisch auf „{dst.upper()}“ umgestellt "
                                        f"({code} → {alt}).")
                    log.warning(self.layout_note)
                return alt, status, name
        return None

    def resolve_all(self):
        """Alle Einträge neu nachschlagen (nach neuen Zugangsdaten oder Layout)."""
        for it in self.store.items():
            self._resolve(it["barcode"])

    def _retry_loop(self):
        """Hintergrund: fehlende Namen nachladen, sobald easyjob erreichbar ist."""
        # Nach Neustart/Update: alles ohne Namen einmal neu nachschlagen
        time.sleep(2)
        for code in self.store.by_status("unknown", "offline", "pending", "cached"):
            self._resolve(code)
        while True:
            self.wake.wait(self.cfg.retry_s)
            self.wake.clear()
            for code in self.store.pending():
                self._resolve(code)

    # ---- Scanner ---------------------------------------------------------------
    def scanner_mode(self):
        """'evdev' (Dienst liest den Scanner direkt) oder 'browser' (Tastatur im Browser)."""
        return "browser" if self.settings.get("scanner_mode") == "browser" else "evdev"

    def browser_scanner(self):
        """Soll die Anzeige (app.js) Tastendrücke als Scans annehmen?

        Ja im Modus 'browser' – und als Notlösung, wenn der direkte Leser
        nicht läuft oder kein Gerät findet.
        """
        if self.scanner_mode() == "browser":
            return True
        return self.reader is None or bool(self.reader.status()["error"]) and not self.reader.devices

    def start_scanner_reader(self):
        """Direkten Scanner-Leser starten (läuft immer mit, auch im Browser-Modus,
        damit der Admin-Bereich die Rohdaten anzeigen kann)."""
        try:
            from scanner_evdev import ScannerReader
        except Exception as e:  # pragma: no cover
            log.error("Scanner-Leser nicht verfügbar: %s", e)
            return
        self.reader = ScannerReader(
            on_scan=self.scan,
            get_layout=lambda: self.settings.get("scanner_layout") or "de",
            is_active=lambda: self.scanner_mode() == "evdev",
            device_path=self.cfg.scanner_device,
            max_gap_ms=self.cfg.scanner_max_gap_ms,
            end_timeout_ms=self.cfg.scanner_end_timeout_ms)
        self.reader.start()

    def scanner_status(self):
        """Daten für den Abschnitt „Scanner“ im Admin-Bereich."""
        st = self.reader.status() if self.reader else {"devices": [], "recent": [],
                                                        "error": "Scanner-Leser nicht gestartet"}
        st.update(mode=self.scanner_mode(), layout=self.settings.get("scanner_layout") or "de",
                  layout_note=self.layout_note,
                  browser_fallback=self.scanner_mode() == "evdev" and self.browser_scanner())
        return st

    def qr_size_cm(self):
        """Kantenlänge des QR-Codes in der Zeile (cm), Standard 5, erlaubt 2–20."""
        size = _cm(self.settings.get("qr_size_cm"))
        return 5.0 if size is None else size

    # ---- Status für die Anzeige -------------------------------------------------
    def _health_loop(self):
        """easyjob regelmäßig prüfen, damit die LED auch ohne Scans stimmt."""
        while True:
            was = self.ej.online
            self.ej.ping()
            if self.ej.online and was is False:
                self.wake.set()  # wieder online -> fehlende Namen sofort nachladen
            time.sleep(self.cfg.health_s)

    def ip_addresses(self):
        """Aktuelle IPv4-Adressen des Pi für die Fußzeile (15 s zwischengespeichert)."""
        if time.monotonic() - self._ips_time < 15:
            return self._ips
        ips = []
        try:
            out = subprocess.run(["ip", "-o", "-4", "addr", "show", "scope", "global"],
                                 capture_output=True, text=True, timeout=2).stdout
            for line in out.splitlines():
                parts = line.split()
                if "inet" in parts:
                    ips.append({"iface": parts[1],
                                "ip": parts[parts.index("inet") + 1].split("/")[0]})
        except Exception:
            pass
        if not ips:  # Notlösung: Adresse der Standardroute
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
                    sk.connect(("10.255.255.255", 1))
                    ips.append({"iface": "", "ip": sk.getsockname()[0]})
            except OSError:
                pass
        self._ips, self._ips_time = ips, time.monotonic()
        return ips

    def _event(self, typ, code, name, user=None):
        """Letzte Aktion merken – die Anzeige zeigt daraus das Banner.
        typ: added | removed | cleared | login | logout | timeout | need_user"""
        self.last_event = {"type": typ, "barcode": code, "name": name, "user": user,
                           "id": time.time(), "status": None}

    def state(self):
        """Antwort für GET /api/state – alles, was die Vollbild-Anzeige braucht."""
        items = self.store.items()
        user = self.user_info()                      # prüft auch den Timeout
        return {
            "version": self.store.version,           # ändert sich bei jeder Listenänderung
            "title": self.settings.get("title"),
            "show_cursor": truthy(self.settings.get("show_cursor")),
            "qr_size_cm": self.qr_size_cm(),
            "standby_min": self.standby_min(),
            "activity": self.activity,               # neuer Wert = gescannt -> Anzeige aufwecken
            "user": user,                            # angemeldeter Benutzer oder None
            "require_user": self.require_user(),
            # Benutzer-Funktion in Gebrauch? (Spalte "Benutzer" und Anmeldefeld anzeigen)
            "users_active": self.store.user_count() > 0 or any(i["user"] for i in items),
            "items": items,
            "count": len(items),
            "easyjob": {True: "online", False: "offline", None: "unbekannt"}[self.ej.online]
                       if self.ej.configured else "nicht konfiguriert",
            "last_event": self.last_event,
            "browser_scanner": self.browser_scanner(),
            "scan_end_timeout_ms": self.cfg.scanner_end_timeout_ms,
            "scan_max_gap_ms": self.cfg.scanner_max_gap_ms,
            "ips": self.ip_addresses(),
            "hostname": socket.gethostname(),
            "port": self.cfg.port,
        }

    # ---- Admin-Bereich ------------------------------------------------------------
    def new_session(self):
        """Neue Admin-Sitzung (zufälliges Token, gültig SESSION_HOURS)."""
        now = time.time()
        self.sessions = {t: e for t, e in self.sessions.items() if e > now}
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + SESSION_HOURS * 3600
        return token

    def valid_session(self, token):
        return bool(token) and self.sessions.get(token, 0) > time.time()

    def admin_settings(self):
        """Einstellungen für das Admin-Formular. Das easyjob-Passwort wird nie
        herausgegeben, nur ob eines gespeichert ist."""
        s = self.settings
        return {
            "easyjob_url": s.get("easyjob_url") or "",
            "easyjob_user": s.get("easyjob_user") or "",
            "easyjob_password_set": bool(s.get("easyjob_password")),
            "easyjob_verify_tls": truthy(s.get("easyjob_verify_tls")),
            "title": s.get("title") or "",
            "show_cursor": truthy(s.get("show_cursor")),
            "qr_size_cm": self.qr_size_cm(),
            "standby_min": self.standby_min(),
            "require_user": truthy(s.get("require_user")),
            "user_timeout_min": self.user_timeout_s() / 60,
            "scanner_mode": self.scanner_mode(),
            "scanner_layout": s.get("scanner_layout") or "de",
            "easyjob_status": self.state()["easyjob"],
            "count": len(self.store.items()),
        }

    def _client_from(self, data):
        """Test-Client aus Formularwerten; leeres Passwort = gespeichertes verwenden."""
        s = self.settings
        pw = data.get("easyjob_password") or s.get("easyjob_password") or ""
        return EasyjobClient(str(data.get("easyjob_url", s.get("easyjob_url") or "")),
                             str(data.get("easyjob_user", s.get("easyjob_user") or "")),
                             pw, truthy(data.get("easyjob_verify_tls", True)))

    def admin_save(self, data):
        """Gesendete Felder speichern (Teil-Updates erlaubt) und sofort anwenden."""
        values = {}
        if "easyjob_url" in data:
            url = str(data["easyjob_url"]).strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                url = "http://" + url
            values["easyjob_url"] = url
        if "easyjob_user" in data:
            values["easyjob_user"] = str(data["easyjob_user"]).strip()
        if data.get("easyjob_password"):  # leer = Passwort behalten
            values["easyjob_password"] = str(data["easyjob_password"])
        if "easyjob_verify_tls" in data:
            values["easyjob_verify_tls"] = truthy(data["easyjob_verify_tls"])
        if "title" in data:
            values["title"] = str(data["title"]).strip() or "Schnell-Entnahme Lager"
        if "show_cursor" in data:
            values["show_cursor"] = truthy(data["show_cursor"])
        if "qr_size_cm" in data:
            size = _cm(data["qr_size_cm"])
            if size is not None:
                values["qr_size_cm"] = size
        if "standby_min" in data:
            n = _num(data["standby_min"], 0, 240)
            if n is not None:
                values["standby_min"] = n
        if "require_user" in data:
            values["require_user"] = truthy(data["require_user"])
        if "user_timeout_min" in data:
            n = _num(data["user_timeout_min"], 0.05, 480)
            if n is not None:
                values["user_timeout_min"] = n
        if data.get("scanner_mode") in ("evdev", "browser"):
            values["scanner_mode"] = data["scanner_mode"]
        if data.get("scanner_layout") in ("de", "us"):
            values["scanner_layout"] = data["scanner_layout"]
        self.settings.update(values)
        msgs = ["Gespeichert."]
        ok = True
        if any(k.startswith("easyjob") for k in values):
            self.apply_settings()
            log.info("easyjob-Zugang im Admin-Bereich geändert (%s, Benutzer %s)",
                     self.settings.get("easyjob_url"), self.settings.get("easyjob_user"))
            ok, more = check_connection(self.ej)
            msgs += more
            threading.Thread(target=self.resolve_all, daemon=True).start()
        if "scanner_mode" in values or "scanner_layout" in values:
            self.layout_note = ""
            threading.Thread(target=self.resolve_all, daemon=True).start()
            log.info("Scanner-Einstellung: Modus %s, Layout %s",
                     self.scanner_mode(), self.settings.get("scanner_layout"))
        return {"saved": True, "ok": ok, "messages": msgs}

    def admin_test(self, data):
        """Verbindungstest mit (noch nicht gespeicherten) Formularwerten."""
        ok, msgs = check_connection(self._client_from(data), str(data.get("barcode", "")).strip())
        return {"ok": ok, "messages": msgs}

    def admin_users(self):
        """Benutzerliste für den Admin-Bereich (GET /api/admin/users)."""
        info = self.user_info()
        return {"users": self.store.users(), "logged_in": info["name"] if info else None}

    def admin_user_add(self, data):
        """Benutzer anlegen (POST /api/admin/users {name, barcode}).
        Rückgabe (HTTP-Status, Antwort)."""
        name = " ".join(str(data.get("name", "")).split())
        code = str(data.get("barcode", "")).strip()
        if not name or len(name) > 40:
            return 400, {"error": "Bitte einen Namen eingeben (höchstens 40 Zeichen)."}
        if code:
            if len(code) < 3 or len(code) > 40 or any(not 32 <= ord(c) <= 126 for c in code):
                return 400, {"error": "Barcode: 3–40 Zeichen, nur Buchstaben, Ziffern und "
                                      "einfache Sonderzeichen (keine Umlaute)."}
            if code in self.cfg.clear_codes:
                return 400, {"error": "Dieser Barcode ist zum Leeren der Liste reserviert."}
        try:
            user = self.store.user_add(name, code)
        except ValueError as e:
            return 400, {"error": str(e)}
        self.store.log_action("benutzer angelegt", "", None, name)
        log.info("Benutzer angelegt: %s", name)
        return 200, {"ok": True, "user": user}

    def admin_user_delete(self, data):
        """Benutzer löschen (POST /api/admin/users/delete {id}). Ist er gerade
        angemeldet, wird er abgemeldet."""
        try:
            user = self.store.user_get(int(data.get("id")))
        except (TypeError, ValueError):
            user = None
        if not user:
            return 404, {"error": "Benutzer nicht gefunden"}
        with self.lock:
            if self.user and self.user["id"] == user["id"]:
                self._logout("abgemeldet (Benutzer gelöscht)", "logout")
            self.store.user_delete(user["id"])
        self.store.log_action("benutzer gelöscht", "", None, user["name"])
        return 200, {"ok": True}

    def badge_page(self, query):
        """Druckseite /admin/ausweise: ?ids=1,2 (Standard alle) bzw. ?clear=1
        für den Barcode „Liste leeren“."""
        if (query.get("clear") or [""])[0] == "1":
            code = sorted(self.cfg.clear_codes)[0] if self.cfg.clear_codes else "QUICKSCAN-LEEREN"
            return badges.page([{"name": "Liste leeren", "barcode": code,
                                 "note": "Scannen = Liste archivieren und leeren"}],
                               "Barcode „Liste leeren“")
        ids = {int(x) for x in ",".join(query.get("ids") or []).split(",") if x.strip().isdigit()}
        users = [u for u in self.store.users() if not ids or u["id"] in ids]
        return badges.page(users, "Quickscan – Benutzer-Ausweise")


# =============================================================================
# HTTP-Schnittstelle
# =============================================================================
#   GET  /                      Vollbild-Anzeige (static/index.html)
#   GET  /admin                 Admin-Bereich (static/admin.html)
#   GET  /api/state             Liste + Status für die Anzeige (+ "edit": pi|web|login)
#   GET  /quickscan_liste.csv   aktuelle Liste als CSV
#   GET  /api/qr.svg?code=...   QR-Code eines Barcodes als SVG (Touch-Anzeige)
#   POST /api/scan              {"barcode": "..."}  – nur vom Pi selbst* **
#   POST /api/clear             Liste leeren        – nur vom Pi selbst*
#   POST /api/user/logout       Benutzer abmelden   – nur vom Pi selbst*
#   POST /api/note              {"barcode","note"} Notiz setzen – nur vom Pi selbst* **
#   POST /api/qty               {"barcode","delta"|"qty"} Stückzahl – nur vom Pi selbst* **
#   GET  /api/admin/session     angemeldet?
#   POST /api/admin/login       {"password": "..."} -> Cookie qs_admin
#   POST /api/admin/logout
#   GET  /api/admin/settings    Formularwerte          (Anmeldung nötig)
#   POST /api/admin/settings    speichern              (Anmeldung nötig)
#   POST /api/admin/test        Verbindungstest        (Anmeldung nötig)
#   GET  /api/admin/scanner     Scanner-Status/Rohdaten (Anmeldung nötig)
#   POST /api/admin/password    {"old","new"}          (Anmeldung nötig)
#   POST /api/admin/clear       Liste leeren           (Anmeldung nötig)
#   GET  /api/admin/users       Benutzerliste          (Anmeldung nötig)
#   POST /api/admin/users       {"name","barcode"} anlegen (Anmeldung nötig)
#   POST /api/admin/users/delete {"id"}                (Anmeldung nötig)
#   GET  /admin/ausweise?ids=…  Druckseite Ausweise    (Anmeldung nötig)
#   POST /api/admin/scan        {"barcode","user_id"} Barcode eintragen (Anmeldung nötig)
#   POST /api/admin/note        {"barcode","note","user_id"} Notiz   (Anmeldung nötig)
#   POST /api/admin/qty         {"barcode","delta"|"qty","user_id"} Stückzahl (Anmeldung nötig)
#   * außer ALLOW_REMOTE_SCAN=1
#   ** von einem anderen Rechner auch mit Admin-Anmeldung (Cookie): dann wie
#      /api/admin/scan, /api/admin/note bzw. /api/admin/qty (Webinterface, Name aus user_id)
# POST-Anfragen müssen JSON sein (Schutz gegen CSRF über fremde Webseiten).
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def make_handler(app):
    """Erzeugt die Request-Handler-Klasse, die auf die Quickscan-Instanz ``app`` zugreift."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("%s " + fmt, self.address_string(), *args)

        def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
            """Antwort senden; dict/list wird als JSON verschickt."""
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _session(self):
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return c["qs_admin"].value if "qs_admin" in c else ""

        def _is_admin(self):
            return app.valid_session(self._session())

        def _edit_mode(self):
            """Was darf dieser Browser in der Liste eintragen (Barcode von Hand, Notiz)?
            "pi" = alles wie am Pi (der Pi selbst oder ALLOW_REMOTE_SCAN=1),
            "web" = anderer Rechner mit Admin-Anmeldung (Webinterface),
            "login" = anderer Rechner ohne Anmeldung (nur Anzeige)."""
            if app.cfg.allow_remote_scan or self.client_address[0] in LOCAL:
                return "pi"
            return "web" if self._is_admin() else "login"

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/state":
                st = app.state()
                st["edit"] = self._edit_mode()   # darf dieser Browser eintragen? (app.js)
                return self._send(200, st)
            if path == "/api/admin/session":
                return self._send(200, {"logged_in": self._is_admin(),
                                        "admin_enabled": app.settings.admin_enabled})
            if path in ("/api/admin/settings", "/api/admin/scanner", "/api/admin/users"):
                if not self._is_admin():
                    return self._send(401, {"error": "nicht angemeldet"})
                if path.endswith("users"):
                    return self._send(200, app.admin_users())
                return self._send(200, app.admin_settings() if path.endswith("settings")
                                  else app.scanner_status())
            if path == "/admin/ausweise":
                # Druckseite für Benutzer-Ausweise (Code 128 + QR), nur mit Admin-Anmeldung
                if not self._is_admin():
                    return self._send(302, b"", headers={"Location": "/admin"})
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                return self._send(200, app.badge_page(query).encode("utf-8"),
                                  "text/html; charset=utf-8")
            if path == "/api/qr.svg":
                # QR-Code für das Antippen eines Artikels in der Anzeige (app.js showQr)
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                code = (query.get("code") or [""])[0]
                if not code:
                    return self._send(400, {"error": "code fehlt"})
                try:
                    svg = qr.to_svg(qr.encode(code))
                except qr.TooLong as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, svg.encode("utf-8"), "image/svg+xml")
            if path == "/quickscan_liste.csv":
                with open(os.path.join(app.cfg.share_dir, "quickscan_liste.csv"), "rb") as f:
                    return self._send(200, f.read(), "text/csv; charset=utf-8")
            if path in ("/admin", "/admin/"):
                path = "/admin.html"
            # statische Dateien – realpath verhindert Zugriffe außerhalb von static/
            name = "index.html" if path == "/" else path.lstrip("/")
            full = os.path.realpath(os.path.join(STATIC, name))
            if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            with open(full, "rb") as f:
                self._send(200, f.read(), CONTENT_TYPES.get(os.path.splitext(full)[1],
                                                            "application/octet-stream"))

        def do_POST(self):
            path = self.path.split("?")[0]
            # Nur JSON: ein HTML-Formular einer fremden Seite kann das nicht senden (CSRF)
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self._send(415, {"error": "JSON erwartet"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if not isinstance(data, dict):
                return self._send(400, {"error": "bad json"})

            if path.startswith("/api/admin/"):
                return self._admin_post(path, data)

            if not app.cfg.allow_remote_scan and self.client_address[0] not in LOCAL:
                # Liste im PC-Browser: Barcode und Notiz gehen mit Admin-Anmeldung
                web_paths = ("/api/scan", "/api/note", "/api/qty")
                if path in web_paths and self._is_admin():
                    return self._web_entry(path, data)
                return self._send(403, {"error": "nur vom Pi selbst erlaubt",
                                        "login": path in web_paths})
            if path == "/api/scan":
                return self._send(200, app.scan(str(data.get("barcode", ""))))
            if path == "/api/clear":
                with app.lock:
                    app.clear_list()
                return self._send(200, {"result": "cleared"})
            if path == "/api/user/logout":
                return self._send(200, {"ok": app.user_logout()})
            if path == "/api/note":
                return self._send(*app.set_note(data.get("barcode"), data.get("note")))
            if path == "/api/qty":
                return self._send(*app.set_qty(data.get("barcode"), data.get("delta"), data.get("qty")))
            self._send(404, {"error": "not found"})

        def _web_entry(self, path, data):
            """Barcode, Notiz oder Stückzahl über das Webinterface (PC-Browser,
            Admin-Anmeldung geprüft). Gespeichert unter dem gewählten Benutzer
            (user_id) oder WEB_USER."""
            user = app.web_user(data)
            if user is None:
                return self._send(400, {"error": "Benutzer gibt es nicht (mehr) – Seite neu laden"})
            if path.endswith("scan"):
                res = app.scan(str(data.get("barcode", "")), web_user=user)
                log.info("Webinterface (%s, %s): %s %s", self.client_address[0], user,
                         res.get("result"), res.get("barcode", ""))
                return self._send(200, res)
            if path.endswith("qty"):
                return self._send(*app.set_qty(data.get("barcode"), data.get("delta"),
                                               data.get("qty"), web_user=user))
            return self._send(*app.set_note(data.get("barcode"), data.get("note"), web_user=user))

        def _admin_post(self, path, data):
            """Alle POST-Aufrufe unter /api/admin/ (außer login: nur mit gültiger Sitzung)."""
            if path == "/api/admin/login":
                if not app.settings.admin_enabled:
                    return self._send(403, {"error": "Kein Admin-Passwort gesetzt. "
                                            "Bitte sudo bash install.sh erneut ausführen."})
                if app.settings.check_admin(str(data.get("password", ""))):
                    token = app.new_session()
                    log.info("Admin-Anmeldung von %s", self.client_address[0])
                    return self._send(200, {"ok": True}, headers={
                        "Set-Cookie": f"qs_admin={token}; Path=/; HttpOnly; SameSite=Strict; "
                                      f"Max-Age={SESSION_HOURS * 3600}"})
                log.warning("Falsches Admin-Passwort von %s", self.client_address[0])
                time.sleep(1.5)  # Raten bremsen
                return self._send(401, {"error": "Passwort falsch"})

            if not self._is_admin():
                return self._send(401, {"error": "nicht angemeldet"})
            if path == "/api/admin/logout":
                app.sessions.pop(self._session(), None)
                return self._send(200, {"ok": True}, headers={
                    "Set-Cookie": "qs_admin=; Path=/; Max-Age=0"})
            if path == "/api/admin/settings":
                return self._send(200, app.admin_save(data))
            if path == "/api/admin/test":
                return self._send(200, app.admin_test(data))
            if path == "/api/admin/password":
                if not app.settings.check_admin(str(data.get("old", ""))):
                    time.sleep(1.5)
                    return self._send(400, {"error": "Altes Passwort falsch"})
                new = str(data.get("new", ""))
                if len(new) < 6:
                    return self._send(400, {"error": "Neues Passwort: mindestens 6 Zeichen"})
                app.settings.set_admin_password(new)
                return self._send(200, {"ok": True})
            if path == "/api/admin/clear":
                with app.lock:
                    archive = app.clear_list("admin")
                return self._send(200, {"ok": True, "archive": os.path.basename(archive or "")})
            if path == "/api/admin/users":
                return self._send(*app.admin_user_add(data))
            if path == "/api/admin/users/delete":
                return self._send(*app.admin_user_delete(data))
            if path in ("/api/admin/scan", "/api/admin/note", "/api/admin/qty"):
                return self._web_entry(path, data)
            self._send(404, {"error": "not found"})

    return Handler


# =============================================================================
# Start
# =============================================================================
def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config()
    app = Quickscan(cfg)
    if env("SCANNER_READER", "1") != "0":
        app.start_scanner_reader()  # immer an: zeigt Rohdaten auch im Admin-Bereich
    if not app.ej.configured:
        log.warning("easyjob nicht eingerichtet - Zugangsdaten im Admin-Bereich /admin eintragen")
    if not app.settings.admin_enabled:
        log.warning("Kein Admin-Passwort gesetzt (ADMIN_PASSWORD in config.env)")
    srv = ThreadingHTTPServer((cfg.bind, cfg.port), make_handler(app))
    log.info("Quickscan läuft auf http://%s:%d (Admin: /admin, Freigabe: %s)",
             cfg.bind, cfg.port, cfg.share_dir)
    srv.serve_forever()


if __name__ == "__main__":
    main()
