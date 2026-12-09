#!/usr/bin/env python3
"""Quickscan: barcode quick list with article names from easyjob (read-only).

Scan once -> article goes onto the list. Scan again -> it comes off.
No dialogs, nothing is booked in easyjob.
"""
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from easyjob import EasyjobClient, OK, UNKNOWN, OFFLINE
from store import Store

log = logging.getLogger("quickscan")
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")


def env(name, default=""):
    return os.environ.get(name, default).strip()


class Config:
    easyjob_url = env("EASYJOB_URL")
    easyjob_user = env("EASYJOB_USER")
    easyjob_password = os.environ.get("EASYJOB_PASSWORD", "")
    verify_tls = env("EASYJOB_VERIFY_TLS", "1") not in ("0", "false", "no")
    data_dir = env("DATA_DIR", "/var/lib/quickscan")
    share_dir = env("SHARE_DIR", "/srv/quickscan")
    bind = env("BIND", "0.0.0.0")
    # Scannen/Leeren nur vom Pi selbst; andere PCs dürfen die Liste nur ansehen
    allow_remote_scan = env("ALLOW_REMOTE_SCAN", "0") in ("1", "true", "yes")
    port = int(env("PORT", "8080"))
    debounce_s = float(env("DEBOUNCE_SECONDS", "2"))
    cache_max_age_h = float(env("CACHE_MAX_AGE_HOURS", "24"))
    retry_s = float(env("RETRY_SECONDS", "30"))
    clear_codes = {c.strip() for c in env("CLEAR_BARCODES", "QUICKSCAN-LEEREN").split(",") if c.strip()}
    scanner_mode = env("SCANNER_MODE", "browser")  # browser | evdev
    title = env("TITLE", "Schnell-Entnahme Lager")


class Quickscan:
    def __init__(self, cfg):
        self.cfg = cfg
        self.store = Store(cfg.data_dir, cfg.share_dir)
        self.ej = EasyjobClient(cfg.easyjob_url, cfg.easyjob_user,
                                cfg.easyjob_password, cfg.verify_tls)
        self.lock = threading.Lock()
        self.last_code, self.last_time = None, 0.0
        self.last_event = None
        self.wake = threading.Event()
        threading.Thread(target=self._retry_loop, daemon=True).start()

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
                archive = self.store.clear()
                self._event("cleared", code, os.path.basename(archive) if archive else "")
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
        if self.last_event and self.last_event["barcode"] == code \
                and self.last_event["type"] == "added":
            self.last_event["name"] = name or self.last_event["name"]
            self.last_event["status"] = status

    def _retry_loop(self):
        while True:
            self.wake.wait(self.cfg.retry_s)
            self.wake.clear()
            for code in self.store.pending():
                self._resolve(code)

    def _event(self, typ, code, name):
        self.last_event = {"type": typ, "barcode": code, "name": name,
                           "id": time.time(), "status": None}

    def state(self):
        items = self.store.items()
        return {
            "version": self.store.version,
            "title": self.cfg.title,
            "items": items,
            "count": len(items),
            "easyjob": {True: "online", False: "offline", None: "unbekannt"}[self.ej.online]
                       if self.ej.configured else "nicht konfiguriert",
            "last_event": self.last_event,
            "browser_scanner": self.cfg.scanner_mode == "browser",
        }


# ---- HTTP -------------------------------------------------------------------
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("%s " + fmt, self.address_string(), *args)

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/state":
                return self._send(200, app.state())
            if path == "/quickscan_liste.csv":
                with open(os.path.join(app.cfg.share_dir, "quickscan_liste.csv"), "rb") as f:
                    return self._send(200, f.read(), "text/csv; charset=utf-8")
            name = "index.html" if path == "/" else path.lstrip("/")
            full = os.path.realpath(os.path.join(STATIC, name))
            if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            with open(full, "rb") as f:
                self._send(200, f.read(), CONTENT_TYPES.get(os.path.splitext(full)[1],
                                                            "application/octet-stream"))

        def do_POST(self):
            if not app.cfg.allow_remote_scan and \
                    self.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                return self._send(403, {"error": "nur vom Pi selbst erlaubt"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if self.path == "/api/scan":
                return self._send(200, app.scan(str(data.get("barcode", ""))))
            if self.path == "/api/clear":
                with app.lock:
                    archive = app.store.clear()
                    app._event("cleared", "", os.path.basename(archive) if archive else "")
                return self._send(200, {"result": "cleared"})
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
        log.warning("EASYJOB_URL/EASYJOB_USER fehlen - es werden nur Barcodes angezeigt")
    srv = ThreadingHTTPServer((cfg.bind, cfg.port), make_handler(app))
    log.info("Quickscan läuft auf http://%s:%d (Freigabe: %s)", cfg.bind, cfg.port, cfg.share_dir)
    srv.serve_forever()


if __name__ == "__main__":
    main()
