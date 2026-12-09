"""easyjob-Anbindung – NUR LESEND (Protonic easyjob WebApi).

In easyjob wird nichts geschrieben oder gebucht. Benutzte Aufrufe:

    POST /token                                    Anmeldung (OAuth2 "password grant")
    GET  /api.json/Common/BarcodeSearch?id=<Code>  Was ist dieser Barcode?
    GET  /api.json/Items/Details/?id=<IdStockType> Artikelname (bei Geräten)
    GET  /api.json/devices/details?id=<Id>         Gerätedetails (falls IdStockType fehlt)
    GET  /api.json/Items/List/?searchtext=<Code>   Ersatzsuche nach Artikelnummer
    GET  /api.json/Common/GetWebSettings           Verbindungsprüfung (Status-LED)

Jede Anfrage trägt den Header ``ej-webapi-client: ThirdParty`` und nach der
Anmeldung ``Authorization: Bearer <Token>``. Das Token wird wiederverwendet;
bei HTTP 401 (abgelaufen) wird einmal neu angemeldet.

Wichtig – so antwortet der echte easyjob-Server auf BarcodeSearch:
    nicht gefunden : {"Id": 0, "eTable": 0, "Caption": "<der gesuchte Code>", ...}
    Gerät          : {"Id": 658, "eTable": 10,
                      "Caption": "1000113.00 #38 - 2150B1291 (@si658)",   (Nr./Serien-Nr.!)
                      "Additional": {"IdStockType": 117}}
                     -> Artikelname = Caption aus Items/Details?id=117
    Artikel        : {"Id": 1, "eTable": 2, "Caption": "..."}
Doku der WebApi: https://documenter.getpostman.com/view/17814395/UVR8onMz
"""
import json
import logging
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("easyjob")

# Ergebnis einer Namenssuche
OK, UNKNOWN, OFFLINE = "ok", "unknown", "offline"


class EasyjobClient:
    """Lesender easyjob-Client. Thread-sicher über ``self._lock``.

    ``online``: True = zuletzt erreichbar, False = nicht erreichbar,
    None = noch nicht geprüft. Daraus entsteht die Status-LED.
    """

    def __init__(self, base_url, username, password, verify_tls=True, timeout=4.0):
        self._lock = threading.Lock()
        self.timeout = timeout
        self.configure(base_url, username, password, verify_tls)

    def configure(self, base_url, username, password, verify_tls=True):
        """(Neu) einrichten, z. B. nachdem im Admin-Bereich gespeichert wurde."""
        with self._lock:
            self.base = (base_url or "").strip().rstrip("/")
            if self.base and not self.base.startswith(("http://", "https://")):
                self.base = "http://" + self.base  # z. B. "server:8008" aus config.env
            self.username = (username or "").strip()
            self.password = password or ""
            self._token = None
            self._ctx = None
            if self.base.startswith("https") and not verify_tls:
                # selbstsigniertes Zertifikat erlauben (EASYJOB_VERIFY_TLS=0)
                self._ctx = ssl.create_default_context()
                self._ctx.check_hostname = False
                self._ctx.verify_mode = ssl.CERT_NONE
            self.online = None  # None = noch nicht geprüft

    @property
    def configured(self):
        return bool(self.base and self.username)

    # ---- HTTP-Grundfunktionen ----------------------------------------------------
    def _open(self, req):
        return urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx)

    def _login(self):
        """POST /token – holt ein Bearer-Token. Fehler werden an den Aufrufer weitergegeben."""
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
        """Einfacher GET mit Token; liefert das geparste JSON (oder None bei leerer Antwort)."""
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method="GET", headers={
            "Authorization": "Bearer " + (self._token or ""),
            "ej-webapi-client": "ThirdParty",
            "Accept": "application/json",
        })
        with self._open(req) as r:
            raw = r.read().decode("utf-8").strip()
        return json.loads(raw) if raw else None

    def _authed_get(self, path, params):
        """GET mit automatischer (Neu-)Anmeldung. JSON zurück, None bei 400/404.
        Der Aufrufer hält self._lock."""
        for attempt in (1, 2):
            if not self._token:
                self._login()  # Fehler hier = keine Verbindung, nie "unbekannt"
            try:
                return self._get(path, params)
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 1:
                    self._token = None  # Token abgelaufen -> neu anmelden
                    continue
                if e.code in (400, 404):
                    return None
                raise
        return None

    def _get_quiet(self, path, params):
        """Wie _authed_get, aber HTTP-Fehler ergeben None (für optionale Detailabfragen)."""
        try:
            return self._authed_get(path, params)
        except urllib.error.HTTPError:
            return None

    # ---- Namenssuche ---------------------------------------------------------------
    def lookup(self, barcode):
        """Artikelname zu einem Barcode. Rückgabe (status, name), status = OK/UNKNOWN/OFFLINE.

        Reihenfolge: BarcodeSearch (+ Details) -> Artikelsuche mit exakter Nummer.
        Netzwerk-/Server-/Anmeldefehler ergeben OFFLINE (wird später erneut versucht).
        """
        if not self.configured:
            return OFFLINE, None
        with self._lock:
            try:
                data = self._authed_get("/api.json/Common/BarcodeSearch", {"id": barcode})
                name = self._name_from_search(data, barcode)
                if not name:
                    name = self._name_from_item_search(barcode)
                self.online = True
                if name:
                    return OK, name
                log.info("easyjob: kein Artikel zu Barcode %r. BarcodeSearch-Antwort: %s",
                         barcode, short_json(data))
                return UNKNOWN, None
            except Exception as e:  # Netzwerk weg, 5xx, Anmeldung falsch, ...
                if self.online is not False:
                    log.warning("easyjob nicht erreichbar: %s", e)
                self.online = False
                return OFFLINE, None

    def _name_from_search(self, data, barcode):
        """Artikelname aus einer BarcodeSearch-Antwort ermitteln (Formate: siehe Modulkopf).

        1. Treffer mit Additional.IdStockType  -> Items/Details(IdStockType).Caption
        2. Gerät (eTable 10) ohne IdStockType  -> devices/details -> StockType -> Items/Details
        3. sonst die Caption des Treffers (wenn sie nicht nur den Code wiederholt)
        4. Notlösung: Caption eines Geräts (Inventar-/Seriennummer) statt gar nichts
        """
        for hit in real_hits(data, barcode):
            add = hit.get("Additional") if isinstance(hit.get("Additional"), dict) else {}
            id_st = add.get("IdStockType") or add.get("IdStocktype")
            etable = hit.get("eTable")
            hid = hit.get("Id", hit.get("ID"))
            if not id_st and etable == 10:  # Gerät ohne IdStockType -> Gerätedetails
                dev = self._get_quiet("/api.json/devices/details", {"id": hid})
                st = (dev or {}).get("StockType") if isinstance(dev, dict) else None
                if isinstance(st, dict):
                    id_st = st.get("IdStockType") or st.get("ID")
            if id_st:
                item = self._get_quiet("/api.json/Items/Details/", {"id": id_st})
                name = _extract_caption(item)
                if name:
                    return name
            if etable == 10 and not id_st:
                continue
            cap = _extract_caption(hit)
            if cap and cap != barcode:
                return cap
            if id_st is None and etable in (None, 2):  # Artikel ohne Caption im Treffer
                name = _extract_caption(self._get_quiet("/api.json/Items/Details/", {"id": hid}))
                if name:
                    return name
        # Notlösung für Geräte: deren Caption (Nummer/Serien-Nr.) ist besser als nichts
        for hit in real_hits(data, barcode):
            cap = _extract_caption(hit)
            if cap and cap != barcode:
                return cap
        return None

    def _name_from_item_search(self, barcode):
        """Ersatzsuche über die Artikelliste; zählt nur bei exakt gleicher Nummer/Barcode."""
        try:
            res = self._authed_get("/api.json/Items/List/",
                                   {"searchtext": barcode, "type": "view", "style": "List"})
        except urllib.error.HTTPError:
            return None
        want = barcode.strip().lower()
        for item in _hits(res):
            for key in ("Number", "CustomNumber", "Barcode", "InventoryNumber", "Inventorynumber"):
                v = item.get(key)
                if v is not None and str(v).strip().lower() == want:
                    c = item.get("Caption") or item.get("caption")
                    if isinstance(c, str) and c.strip():
                        return c.strip()
        return None

    # ---- Verbindungsprüfung ---------------------------------------------------------
    def ping(self):
        """Online-Status für die LED aktualisieren. Nutzt das vorhandene Token
        (keine neue Anmeldung bei jeder Prüfung) und liest nur die Web-Einstellungen."""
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
    """Verbindungstest für den Admin-Bereich. Rückgabe (ok, [deutsche Meldungen])."""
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


# =============================================================================
# Hilfsfunktionen zum Lesen der Antworten
# =============================================================================
_CAPTION_KEYS = ("Caption", "caption", "Name", "name", "DisplayName", "displayName")
_WRAPPERS = ("Data", "data", "Result", "result", "Items", "items", "Value", "value",
             "List", "list", "Rows", "rows")


def _hits(data, depth=0):
    """Die Ergebnis-Objekte einer Antwort: das Objekt selbst, Listeneinträge oder der
    Inhalt eines Wrappers wie {"Data": [...]} – nie beliebige Unterobjekte
    (sonst würde z. B. der Name des Besitzers als Artikelname gelten)."""
    if depth > 3 or data is None:
        return []
    if isinstance(data, list):
        out = []
        for x in data:
            out.extend(_hits(x, depth + 1))
        return out
    if isinstance(data, dict):
        for w in _WRAPPERS:
            if w in data and isinstance(data[w], (list, dict)):
                return _hits(data[w], depth + 1)
        return [data]
    return []


def _extract_caption(data):
    """Erste nicht-leere Caption/Name aus den Ergebnis-Objekten, sonst None."""
    for d in _hits(data):
        for key in _CAPTION_KEYS:
            v = d.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def real_hits(data, barcode=""):
    """Nur echte Treffer. easyjob meldet „nicht gefunden“ mit Id 0 / eTable 0
    und wiederholt dabei einfach den gesuchten Code als Caption."""
    out = []
    for h in _hits(data):
        hid = h.get("Id", h.get("ID", h.get("id")))
        if hid in (0, "0") and h.get("eTable") in (0, "0", None):
            continue
        out.append(h)
    return out


def short_json(data, limit=400):
    """Gekürzte JSON-Darstellung fürs Log."""
    try:
        txt = json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):
        txt = repr(data)
    return txt if len(txt) <= limit else txt[:limit] + " …"
