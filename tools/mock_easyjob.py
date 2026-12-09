#!/usr/bin/env python3
"""Tiny fake easyjob WebApi for testing without a real server.
Usage: python3 mock_easyjob.py [port]   (default 8008, user/pass: test/test)
Known barcodes: 4001, 4002, @si1, 12345678."""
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
TOKEN = "mock-token-123"


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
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
        u = urllib.parse.urlparse(self.path)
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(401, {"Message": "Authorization has been denied"})
        if u.path == "/api.json/Common/GetWebSettings":
            return self._send(200, {"Rights": []})
        if u.path == "/api.json/Common/BarcodeSearch":
            code = urllib.parse.parse_qs(u.query).get("id", [""])[0]
            if code in ARTICLES:
                return self._send(200, {"Id": 1, "eTable": 2, "Caption": ARTICLES[code],
                                        "Additional": {}})
            return self._send(200, None)
        self._send(404, {})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8008
    print(f"mock easyjob on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
