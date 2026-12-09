#!/usr/bin/env python3
"""Quickscan: barcode quick list with article names from easyjob (read-only).

Scan once -> article goes onto the list. Scan again -> it comes off.
No dialogs, nothing is booked in easyjob.
"""
import json
import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from easyjob import EasyjobClient, OK, UNKNOWN, check_connection
from settings import Settings
from store import Store

log = logging.getLogger("quickscan")
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
SESSION_HOURS = 8


def _read_config_file(path):
    """Read KEY=VALUE lines literally (systemd would mangle $, quotes, backslashes)."""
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


_FILE = _read_config_file(os.environ.get("CONFIG_FILE", "/etc/quickscan/config.env"))


def raw(name, default=""):
    return _FILE[name] if name in _FILE else os.environ.get(name, default)


def env(name, default=""):
    return raw(name, default).strip()


def truthy(v):
    return str(v).strip().lower() not in ("0", "false", "no", "nein", "")


class Config:
    def __init__(self):
        self.data_dir = env("DATA_DIR", "/var/lib/quickscan")
        self.share_dir = env("SHARE_DIR", "/srv/quickscan")
        self.bind = env("BIND", "0.0.0.0")
        # Scannen/Leeren nur vom Pi selbst; andere PCs dürfen die Liste nur ansehen
        self.allow_remote_scan = env("ALLOW_REMOTE_SCAN", "0") in ("1", "true", "yes")
        self.port = int(env("PORT", "8080"))
        self.debounce_s = float(env("DEBOUNCE_SECONDS", "2"))
        self.cache_max_age_h = float(env("CACHE_MAX_AGE_HOURS", "24"))
        self.retry_s = float(env("RETRY_SECONDS", "30"))
        self.health_s = float(env("HEALTH_SECONDS", "60"))
        self.clear_codes = {c.strip() for c in env("CLEAR_BARCODES", "QUICKSCAN-LEEREN").split(",")
                            if c.strip()}
        self.scanner_mode = env("SCANNER_MODE", "browser")  # browser | evdev
        # editable in the admin area (settings.json wins over these)
        self.env_settings = {
            "easyjob_url": env("EASYJOB_URL"),
            "easyjob_user": env("EASYJOB_USER"),
            "easyjob_password": raw("EASYJOB_PASSWORD"),
            "easyjob_verify_tls": truthy(env("EASYJOB_VERIFY_TLS", "1")),
            "title": env("TITLE", "Schnell-Entnahme Lager"),
        }
        self.admin_password = raw("ADMIN_PASSWORD")


class Quickscan:
    def __init__(self, cfg):
        self.cfg = cfg
        self.store = Store(cfg.data_dir, cfg.share_dir)
        self.settings = Settings(cfg.data_dir, cfg.env_settings, cfg.admin_password)
        self.ej = EasyjobClient("", "", "")
        self.apply_settings()
        self.lock = threading.Lock()
        self.last_code, self.last_time = None, 0.0
        self.last_event = None
        self.wake = threading.Event()
        self.sessions = {}  # admin session token -> expiry (epoch)
        self._ips, self._ips_time = [], 0.0
        threading.Thread(target=self._retry_loop, daemon=True).start()
        threading.Thread(target=self._health_loop, daemon=True).start()

    def apply_settings(self):
        s = self.settings
        self.ej.configure(s.get("easyjob_url"), s.get("easyjob_user"),
                          s.get("easyjob_password"), truthy(s.get("easyjob_verify_tls")))

    # ---- scanning ---------------------------------------------------------
    def scan(self, raw):
        code = "".join(ch for ch in (raw or "") if ch.isprintable()).strip()
        if not code:
            return {"result": "empty"}
        with self.lock:
            now = time.monotonic()
            if code == self.last_code and now - self.last_time < self.cfg.debounce_s:
                return {"result": "ignored", "barcode": code}  # accidental double scan
            self.last_code, self.last_time = code, now

            if code in self.cfg.clear_codes:
                self.clear_list(code)
                return {"result": "cleared"}

            if self.store.has(code):
                name = self.store.remove(code)
                self._event("removed", code, name)
                return {"result": "removed", "barcode": code, "name": name}

            name, updated = self.store.cached_name(code)
            status = "cached" if name else "pending"
            self.store.add(code, name, status)
            self._event("added", code, name)

        fresh = name and updated and \
            datetime.now() - datetime.fromisoformat(updated) < timedelta(hours=self.cfg.cache_max_age_h)
        if fresh:
            self.store.update_name(code, name, "ok")
        else:
            threading.Thread(target=self._resolve, args=(code,), daemon=True).start()
        return {"result": "added", "barcode": code, "name": name}

    def clear_list(self, code=""):
        archive = self.store.clear()
        self._event("cleared", code, os.path.basename(archive) if archive else "")
        return archive

    def _resolve(self, code):
        status, name = self.ej.lookup(code)
        if status == OK:
            self.store.cache_put(code, name)
            self.store.update_name(code, name, "ok")
        elif status == UNKNOWN:
            self.store.update_name(code, None, "unknown")
        else:  # OFFLINE: keep cached name if there is one, retry later
            cached, _ = self.store.cached_name(code)
            self.store.update_name(code, cached, "cached" if cached else "offline")
        ev = self.last_event
        if ev and ev["barcode"] == code and ev["type"] == "added":
            ev["name"] = name or ev["name"]
            ev["status"] = status

    def resolve_all(self):
        """After new credentials: look up every item on the list again."""
        for it in self.store.items():
            self._resolve(it["barcode"])

    def _retry_loop(self):
        while True:
            self.wake.wait(self.cfg.retry_s)
            self.wake.clear()
            for code in self.store.pending():
                self._resolve(code)

    def _health_loop(self):
        """Check easyjob regularly so the status LED is right even without scans."""
        while True:
            was = self.ej.online
            self.ej.ping()
            if self.ej.online and was is False:
                self.wake.set()  # back online -> fill in missing names now
            time.sleep(self.cfg.health_s)

    def ip_addresses(self):
        """Current IPv4 addresses of the Pi (cached for 15 s)."""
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
        if not ips:  # fallback: address used for the default route
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
                    sk.connect(("10.255.255.255", 1))
                    ips.append({"iface": "", "ip": sk.getsockname()[0]})
            except OSError:
                pass
        self._ips, self._ips_time = ips, time.monotonic()
        return ips

    def _event(self, typ, code, name):
        self.last_event = {"type": typ, "barcode": code, "name": name,
                           "id": time.time(), "status": None}

    def state(self):
        items = self.store.items()
        return {
            "version": self.store.version,
            "title": self.settings.get("title"),
            "items": items,
            "count": len(items),
            "easyjob": {True: "online", False: "offline", None: "unbekannt"}[self.ej.online]
                       if self.ej.configured else "nicht konfiguriert",
            "last_event": self.last_event,
            "browser_scanner": self.cfg.scanner_mode == "browser",
            "ips": self.ip_addresses(),
            "hostname": socket.gethostname(),
            "port": self.cfg.port,
        }

    # ---- admin ------------------------------------------------------------
    def new_session(self):
        now = time.time()
        self.sessions = {t: e for t, e in self.sessions.items() if e > now}
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + SESSION_HOURS * 3600
        return token

    def valid_session(self, token):
        return bool(token) and self.sessions.get(token, 0) > time.time()

    def admin_settings(self):
        s = self.settings
        return {
            "easyjob_url": s.get("easyjob_url") or "",
            "easyjob_user": s.get("easyjob_user") or "",
            "easyjob_password_set": bool(s.get("easyjob_password")),
            "easyjob_verify_tls": truthy(s.get("easyjob_verify_tls")),
            "title": s.get("title") or "",
            "easyjob_status": self.state()["easyjob"],
            "count": len(self.store.items()),
        }

    def _client_from(self, data):
        """Client from form values; empty password = keep the stored one."""
        s = self.settings
        pw = data.get("easyjob_password") or s.get("easyjob_password") or ""
        return EasyjobClient(str(data.get("easyjob_url", s.get("easyjob_url") or "")),
                             str(data.get("easyjob_user", s.get("easyjob_user") or "")),
                             pw, truthy(data.get("easyjob_verify_tls", True)))

    def admin_save(self, data):
        values = {
            "easyjob_url": str(data.get("easyjob_url", "")).strip().rstrip("/"),
            "easyjob_user": str(data.get("easyjob_user", "")).strip(),
            "easyjob_verify_tls": truthy(data.get("easyjob_verify_tls", True)),
            "title": str(data.get("title", "")).strip() or "Schnell-Entnahme Lager",
        }
        if values["easyjob_url"] and not values["easyjob_url"].startswith(("http://", "https://")):
            values["easyjob_url"] = "http://" + values["easyjob_url"]
        if data.get("easyjob_password"):
            values["easyjob_password"] = str(data["easyjob_password"])
        self.settings.update(values)
        self.apply_settings()
        log.info("Einstellungen im Admin-Bereich gespeichert (easyjob: %s, Benutzer: %s)",
                 values["easyjob_url"], values["easyjob_user"])
        ok, msgs = check_connection(self.ej)
        threading.Thread(target=self.resolve_all, daemon=True).start()
        return {"saved": True, "ok": ok, "messages": ["Gespeichert."] + msgs}

    def admin_test(self, data):
        ok, msgs = check_connection(self._client_from(data), str(data.get("barcode", "")).strip())
        return {"ok": ok, "messages": msgs}


# ---- HTTP -------------------------------------------------------------------
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("%s " + fmt, self.address_string(), *args)

        def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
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

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/state":
                return self._send(200, app.state())
            if path == "/api/admin/session":
                return self._send(200, {"logged_in": self._is_admin(),
                                        "admin_enabled": app.settings.admin_enabled})
            if path == "/api/admin/settings":
                if not self._is_admin():
                    return self._send(401, {"error": "nicht angemeldet"})
                return self._send(200, app.admin_settings())
            if path == "/quickscan_liste.csv":
                with open(os.path.join(app.cfg.share_dir, "quickscan_liste.csv"), "rb") as f:
                    return self._send(200, f.read(), "text/csv; charset=utf-8")
            if path in ("/admin", "/admin/"):
                path = "/admin.html"
            name = "index.html" if path == "/" else path.lstrip("/")
            full = os.path.realpath(os.path.join(STATIC, name))
            if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            with open(full, "rb") as f:
                self._send(200, f.read(), CONTENT_TYPES.get(os.path.splitext(full)[1],
                                                            "application/octet-stream"))

        def do_POST(self):
            path = self.path.split("?")[0]
            # only JSON bodies: a plain HTML form on another site cannot send these (CSRF)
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
                return self._send(403, {"error": "nur vom Pi selbst erlaubt"})
            if path == "/api/scan":
                return self._send(200, app.scan(str(data.get("barcode", ""))))
            if path == "/api/clear":
                with app.lock:
                    app.clear_list()
                return self._send(200, {"result": "cleared"})
            self._send(404, {"error": "not found"})

        def _admin_post(self, path, data):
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
                time.sleep(1.5)  # slow down guessing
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
            self._send(404, {"error": "not found"})

    return Handler


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config()
    app = Quickscan(cfg)
    if cfg.scanner_mode == "evdev":
        from scanner_evdev import start_reader
        start_reader(app.scan, env("SCANNER_DEVICE"), env("SCANNER_LAYOUT", "de"))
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
