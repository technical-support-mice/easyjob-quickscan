#!/usr/bin/env python3
"""Nachgebauter easyjob-WebApi-Server zum Testen ohne echtes easyjob.

Aufruf: python3 tools/mock_easyjob.py [port]   (Standard 8008, Benutzer/Passwort: test/test)
Dann im Dienst EASYJOB_URL=http://127.0.0.1:8008 setzen. Wird von den Tests
in tests/test_quickscan.py automatisch gestartet.

Nachgebildet sind nur die Endpunkte, die Quickscan benutzt – mit den
Antwortformaten, die der echte Server geliefert hat:
  POST /token                          Anmeldung (grant_type=password)
  GET  /api.json/Common/GetWebSettings Verbindungsprüfung (Status-LED)
  GET  /api.json/Common/BarcodeSearch  Barcode suchen
         4001, 4002, @si1, 12345678 -> Artikel mit Caption
         BT@si658  -> echtes Geräte-Format (eTable 10, IdStockType 117)
         5005      -> Gerät ohne Caption/IdStockType (-> devices/details)
         alles andere -> "nicht gefunden" = Id 0, Caption = Code (wie echt!)
  GET  /api.json/devices/details?id=7  Gerätedetails
  GET  /api.json/Items/Details/?id=    Artikeldetails (117, 9)
  GET  /api.json/Items/List?searchtext= Artikelsuche (ART-77, ART-778)
Neue Fälle einfach in do_GET ergänzen.
"""
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARTICLES = {
    "4001": "Shure SM58 Mikrofon",
    "4002": "XLR-Kabel 10 m",
    "@si1": "Barco UDM-4K15 Projektor",
    "12345678": "Truss F34 Länge 2 m",
}
TOKEN = "mock-token-123"  # fester Test-Token (kein echtes Geheimnis)


class H(BaseHTTPRequestHandler):
    """Anfrage-Handler des Mock-Servers."""

    def _send(self, code, obj):
        """JSON-Antwort mit HTTP-Status senden."""
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Nur /token: Anmeldung mit test/test liefert den festen Token."""
        if self.path != "/token":
            return self._send(404, {})
        n = int(self.headers.get("Content-Length") or 0)
        f = urllib.parse.parse_qs(self.rfile.read(n).decode())
        if f.get("grant_type") == ["password"] and f.get("username") == ["test"] \
                and f.get("password") == ["test"]:
            return self._send(200, {"access_token": TOKEN, "token_type": "bearer",
                                    "expires_in": 172799, "userName": "test"})
        self._send(400, {"error": "invalid_grant"})

    def do_GET(self):
        """Alle Lese-Endpunkte; ohne gültigen Bearer-Token -> 401 wie beim echten Server."""
        u = urllib.parse.urlparse(self.path)
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(401, {"Message": "Authorization has been denied"})
        if u.path == "/api.json/Common/GetWebSettings":
            return self._send(200, {"Rights": []})
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api.json/Common/BarcodeSearch":
            code = q.get("id", [""])[0]
            if code == "5005":  # Gerät ohne IdStockType -> Gerätedetails nötig
                return self._send(200, {"Id": 7, "eTable": 10, "Caption": "", "Additional": {}})
            if code == "BT@si658":  # echte Geräte-Antwort (eTable 10 + IdStockType)
                return self._send(200, {"Id": 658, "eTable": 10,
                                        "Caption": "1000113.00 #38 - 2150B1291 (@si658)",
                                        "Additional": {"IdStockType": 117}})
            if code in ARTICLES:
                return self._send(200, {"Id": 1, "eTable": 2, "Caption": ARTICLES[code],
                                        "Additional": {}})
            # echtes easyjob: "nicht gefunden" = Id 0 / eTable 0, Caption wiederholt den Code
            return self._send(200, {"Id": 0, "eTable": 0, "Caption": code, "Additional": {}})
        if u.path == "/api.json/devices/details" and q.get("id") == ["7"]:
            return self._send(200, {"ID": 7, "IdStockItem": 7, "StockType": {"ID": 9, "IdStockType": 9},
                                    "Barcode": "5005", "Owner": {"Name": "Firma"}})
        if u.path.rstrip("/") == "/api.json/Items/Details" and q.get("id") == ["117"]:
            return self._send(200, {"ID": 117, "IdStockType": 117, "Number": "1000113.00",
                                    "Caption": "Shure ULXD4 Funkempfänger"})
        if u.path.rstrip("/") == "/api.json/Items/Details" and q.get("id") == ["9"]:
            return self._send(200, {"ID": 9, "IdStockType": 9, "Number": "1009", "Caption": "LED-Par 64"})
        if u.path.rstrip("/") == "/api.json/Items/List":
            text = q.get("searchtext", [""])[0]
            items = [{"IdStockType": 12, "Number": "ART-77", "Caption": "Kabeltrommel 50 m"},
                     {"IdStockType": 13, "Number": "ART-778", "Caption": "Kabeltrommel 25 m"}]
            return self._send(200, [i for i in items if text.lower() in i["Number"].lower()])
        self._send(404, {})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8008
    print(f"Mock-easyjob läuft auf http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
