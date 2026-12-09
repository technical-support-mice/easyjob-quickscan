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
        self.base = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self._token = None
        self._lock = threading.Lock()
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
        url = self.base + path + "?" + urllib.parse.urlencode(params)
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
                    try:
                        if not self._token:
                            self._login()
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
