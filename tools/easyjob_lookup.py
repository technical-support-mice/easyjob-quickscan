#!/usr/bin/env python3
"""easyjob-Abfrage testen: zeigt die rohe Antwort für einen oder mehrere Barcodes.
Nur Lese-Abfragen (GET), Passwörter und Token werden nicht ausgegeben.

  sudo python3 /opt/quickscan/tools/easyjob_lookup.py <barcode> [weitere ...]

Nimmt denselben Zugang wie der Dienst (settings.json vor config.env) und
zeigt Schritt für Schritt: BarcodeSearch -> ggf. Geräte-/Artikeldetails ->
dasselbe mit dem anderen Tastaturlayout -> Artikelsuche -> Endergebnis von
EasyjobClient.lookup(). Ideal, wenn ein Artikel ohne Namen auf der Liste
landet: Barcode genau so eingeben, wie er in der Liste steht.
Barcodes mit Sonderzeichen in einfache Anführungszeichen setzen, z. B. 'BT"si658'.
"""
import json
import os
import sys
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
from easyjob import EasyjobClient, real_hits  # noqa: E402

CONF = "/etc/quickscan/config.env"
SETTINGS = "/var/lib/quickscan/settings.json"


def load():
    """Zugangsdaten wie der Dienst ermitteln: config.env, überschrieben von settings.json."""
    vals = {}
    try:
        for line in open(CONF, encoding="utf-8"):
            line = line.rstrip("\r\n")
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v
    except OSError as e:
        sys.exit(f"{CONF} nicht lesbar ({e}) – bitte mit sudo starten.")
    cfg = {"url": vals.get("EASYJOB_URL", ""), "user": vals.get("EASYJOB_USER", ""),
           "password": vals.get("EASYJOB_PASSWORD", ""),
           "verify": vals.get("EASYJOB_VERIFY_TLS", "1") not in ("0", "false", "no")}
    try:
        s = json.load(open(SETTINGS, encoding="utf-8"))
        cfg["url"] = s.get("easyjob_url", cfg["url"])
        cfg["user"] = s.get("easyjob_user", cfg["user"])
        cfg["password"] = s.get("easyjob_password") or cfg["password"]
        if "easyjob_verify_tls" in s:
            cfg["verify"] = bool(s["easyjob_verify_tls"])
        cfg["layout"] = s.get("scanner_layout", vals.get("SCANNER_LAYOUT", "de"))
    except (OSError, ValueError):
        cfg["layout"] = vals.get("SCANNER_LAYOUT", "de")
    return cfg


def show(client, title, path, params):
    """Eine GET-Abfrage ausführen und die Antwort (gekürzt) ausgeben."""
    print(f"\n--- {title}\nGET {path}?{'&'.join(f'{k}={v}' for k, v in params.items())}")
    try:
        data = client._get(path, params)
        txt = json.dumps(data, ensure_ascii=False, indent=1)
        print("HTTP 200")
        print(txt if len(txt) < 2500 else txt[:2500] + "\n… (gekürzt)")
        return data
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        print(f"HTTP {e.code}: {body}")
    except Exception as e:
        print(f"Fehler: {e}")
    return None


def details(client, data, code):
    """Die Detail-Abfragen zeigen, über die Quickscan den Artikelnamen ermittelt
    (Gerät eTable 10 -> devices/details; IdStockType -> Items/Details)."""
    hits = real_hits(data, code)
    if not hits:
        print("(kein echter Treffer: Id 0 bedeutet bei easyjob „nicht gefunden“)")
    for h in hits[:2]:
        add = h.get("Additional") if isinstance(h.get("Additional"), dict) else {}
        hid, etable, id_st = h.get("Id", h.get("ID")), h.get("eTable"), add.get("IdStockType")
        if etable == 10:
            dev = show(client, f"Gerätedetails (eTable 10, Id {hid})", "/api.json/devices/details", {"id": hid})
            if not id_st and isinstance(dev, dict) and isinstance(dev.get("StockType"), dict):
                id_st = dev["StockType"].get("IdStockType") or dev["StockType"].get("ID")
        if id_st:
            show(client, f"Artikeldetails (IdStockType {id_st})", "/api.json/Items/Details/", {"id": id_st})


def main(codes):
    """Anmelden und jeden Barcode komplett durchprüfen."""
    cfg = load()
    c = EasyjobClient(cfg["url"], cfg["user"], cfg["password"], cfg["verify"], timeout=8)
    print(f"easyjob: {c.base}   Benutzer: {c.username}   Passwort: {'gesetzt' if c.password else 'FEHLT'}")
    try:
        c._login()
        print("Anmeldung: OK")
    except Exception as e:
        sys.exit(f"Anmeldung fehlgeschlagen: {e}")
    try:
        from scanner_evdev import translate
    except Exception:
        translate = None
    for code in codes:
        print(f"\n================ Barcode {code!r} ================")
        data = show(c, "BarcodeSearch", "/api.json/Common/BarcodeSearch", {"id": code})
        details(c, data, code)
        if translate:
            other = "us" if cfg["layout"] == "de" else "de"
            alt = translate(code, cfg["layout"], other)
            if alt != code:
                data = show(c, f"BarcodeSearch mit anderem Tastaturlayout ({other}): {alt!r}",
                            "/api.json/Common/BarcodeSearch", {"id": alt})
                details(c, data, alt)
                st2, name2 = c.lookup(alt)
                print(f"\n=> mit Layout {other}: {st2}  {name2 or ''}")
        show(c, "Artikelsuche", "/api.json/Items/List/", {"searchtext": code, "type": "view", "style": "List"})
        status, name = c.lookup(code)
        print(f"\n=> Ergebnis für {code!r}: {status}  {name or ''}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
