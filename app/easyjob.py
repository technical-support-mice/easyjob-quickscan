"""Read-only client for the Protonic easyjob WebApi.

Only two calls are ever made:
  POST {base}/token                                  (login, OAuth2 password grant)
  GET  {base}/api.json/Common/BarcodeSearch?id=...   (look up a barcode)

Nothing is written or booked in easyjob.
"""
import json
import logging
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("easyjob")

OK, UNKNOWN, OFFLINE = "ok", "unknown", "offline"


class EasyjobClient:
    def __init__(self, base_url, username, password, verify_tls=True, timeout=4.0):
        self._lock = threading.Lock()
        self.timeout = timeout
        self.configure(base_url, username, password, verify_tls)

    def configure(self, base_url, username, password, verify_tls=True):
        """(Re)configure, e.g. after the admin area saved new credentials."""
        with self._lock:
            self.base = (base_url or "").strip().rstrip("/")
            if self.base and not self.base.startswith(("http://", "https://")):
                self.base = "http://" + self.base  # e.g. "server:8008" from config.env
            self.username = (username or "").strip()
            self.password = password or ""
            self._token = None
            self._ctx = None
            if self.base.startswith("https") and not verify_tls:
                self._ctx = ssl.create_default_context()
                self._ctx.check_hostname = False
                self._ctx.verify_mode = ssl.CERT_NONE
            self.online = None  # None = not tried yet

    @property
    def configured(self):
        return bool(self.base and self.username)

    def _open(self, req):
        return urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx)

    def _login(self):
        body = urllib.parse.urlencode({
            "grant_type": "password",
            "username": self.username,
            "password": self.password,
        }).encode()
        req = urllib.request.Request(
            self.base + "/token", data=body, method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "ej-webapi-client": "ThirdParty",
            })
        with self._open(req) as r:
            data = json.loads(r.read().decode("utf-8"))
        token = data.get("access_token")
        if not token:
            raise RuntimeError("easyjob login: kein access_token in der Antwort")
        self._token = token
        log.info("easyjob login ok (user %s)", self.username)

    def _get(self, path, params):
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method="GET", headers={
            "Authorization": "Bearer " + (self._token or ""),
            "ej-webapi-client": "ThirdParty",
            "Accept": "application/json",
        })
        with self._open(req) as r:
            raw = r.read().decode("utf-8").strip()
        return json.loads(raw) if raw else None

    def lookup(self, barcode):
        """Return (status, name). status is OK, UNKNOWN or OFFLINE."""
        if not self.configured:
            return OFFLINE, None
        with self._lock:
            try:
                for attempt in (1, 2):
                    if not self._token:
                        self._login()  # errors here = no connection, never "unknown"
                    try:
                        data = self._get("/api.json/Common/BarcodeSearch", {"id": barcode})
                        break
                    except urllib.error.HTTPError as e:
                        if e.code == 401 and attempt == 1:
                            self._token = None  # expired -> log in again
                            continue
                        if e.code in (400, 404):
                            self.online = True
                            return UNKNOWN, None
                        raise
                self.online = True
                name = _extract_caption(data)
                return (OK, name) if name else (UNKNOWN, None)
            except Exception as e:  # network down, 5xx, bad login, ...
                if self.online is not False:
                    log.warning("easyjob nicht erreichbar: %s", e)
                self.online = False
                return OFFLINE, None


    def ping(self):
        """Keep the online status fresh (status LED). Reuses the token, so no new
        easyjob login every time. Read-only GET of the user's web settings."""
        if not self.configured:
            return
        with self._lock:
            try:
                for attempt in (1, 2):
                    if not self._token:
                        self._login()
                    try:
                        self._get("/api.json/Common/GetWebSettings", {})
                        break
                    except urllib.error.HTTPError as e:
                        if e.code == 401 and attempt == 1:
                            self._token = None
                            continue
                        raise
                if self.online is False:
                    log.info("easyjob wieder erreichbar")
                self.online = True
            except Exception as e:
                if self.online is not False:
                    log.warning("easyjob nicht erreichbar: %s", e)
                self.online = False


def check_connection(client, barcode=""):
    """Connection test for the admin area. Returns (ok, list of German messages)."""
    msgs = []
    if not client.base:
        return False, ["Keine easyjob-Adresse eingetragen."]
    if not client.base.startswith(("http://", "https://")):
        return False, ["Die Adresse muss mit http:// oder https:// beginnen."]
    try:
        client._login()
        msgs.append(f"Anmeldung als „{client.username}“ erfolgreich.")
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            return False, ["easyjob ist erreichbar, aber Benutzer oder Passwort sind falsch."]
        return False, [f"easyjob antwortet mit Fehler HTTP {e.code}. Stimmt die Adresse "
                       "(WebApi, meist Port 8008)?"]
    except urllib.error.URLError as e:
        return False, [f"easyjob nicht erreichbar ({e.reason}). Adresse, Port und Netzwerk prüfen."]
    except Exception as e:
        return False, [f"Fehler bei der Anmeldung: {e}"]
    if barcode:
        status, name = client.lookup(barcode)
        if status == OK:
            msgs.append(f"Barcode {barcode}: {name}")
        elif status == UNKNOWN:
            msgs.append(f"Barcode {barcode}: in easyjob nicht gefunden.")
        else:
            return False, msgs + [f"Abfrage von Barcode {barcode} fehlgeschlagen."]
    client.online = True
    return True, msgs


def _extract_caption(data):
    """BarcodeSearch answers e.g. {"Id":1,"eTable":2,"Caption":"...","Additional":{}}.
    Be tolerant: accept a list, or a wrapper object."""
    if data is None:
        return None
    if isinstance(data, list):
        for entry in data:
            c = _extract_caption(entry)
            if c:
                return c
        return None
    if isinstance(data, dict):
        for key in ("Caption", "caption", "Name", "name"):
            v = data.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for key in ("Data", "data", "Result", "result", "Items", "items"):
            if key in data:
                return _extract_caption(data[key])
    return None
