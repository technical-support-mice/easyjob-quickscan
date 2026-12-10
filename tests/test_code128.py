"""Tests für den Code-128-Erzeuger (app/code128.py).

Geprüft wird:
  * die Mustertabelle (Aufbau jedes Zeichens, Vergleich mit der unabhängigen
    Tabelle der Bibliothek reportlab, falls installiert – auf dem Pi meist nicht,
    dann wird dieser Teil übersprungen),
  * dass ein erzeugter Strichcode wieder genau den Text ergibt: Ein kleiner
    Decoder hier im Test liest die Balkenbreiten zurück, prüft Start, Prüfzeichen
    und Stopp und setzt die Zeichensätze B und C wieder zusammen.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import code128  # noqa: E402

SAMPLES = ["QSU-ABC234", "12345678", "1234567", "AB123456CD", "X1234", "Hallo Welt!",
           "~ {}|", "0", "00", "a1b2c3", "MA-1234", "QUICKSCAN-LEEREN", "BT@si658", "123456"]


def reference_table():
    """Mustertabelle aus reportlab (unabhängige Implementierung) oder None."""
    try:
        from reportlab.graphics.barcode.code128 import _patterns
    except Exception:
        return None
    # reportlab: Großbuchstabe = Balken, Kleinbuchstabe = Lücke; A/a = 1 Modul … D/d = 4
    return {k: "".join(str("abcd".index(c.lower()) + 1) for c in v) for k, v in _patterns.items()}


def decode(widths, table):
    """Balkenbreiten -> Text (Zeichensätze B und C), prüft Prüfzeichen und Stopp."""
    lookup = {v: k for k, v in table.items() if k < 106}
    stop = table[106]
    s = "".join(str(w) for w in widths)
    assert s.endswith(stop), "Stopp-Zeichen fehlt"
    body = s[:-len(stop)]
    assert len(body) % 6 == 0
    vals = [lookup[body[i:i + 6]] for i in range(0, len(body), 6)]
    *data, check = vals
    assert check == (data[0] + sum(i * v for i, v in enumerate(data[1:], 1))) % 103, "Prüfzeichen"
    mode = {104: "B", 105: "C"}[data[0]]
    out = ""
    for v in data[1:]:
        if mode == "B":
            if v == 99:
                mode = "C"
            else:
                assert v < 95
                out += chr(v + 32)
        else:
            if v == 100:
                mode = "B"
            else:
                assert v < 100
                out += "%02d" % v
    return out


class Code128Test(unittest.TestCase):
    def test_pattern_structure(self):
        """Jedes Zeichen: 6 Elemente (3 Balken, 3 Lücken), 11 Module, Balken zusammen gerade."""
        self.assertEqual(len(code128.PATTERNS), 106)
        self.assertEqual(len(set(code128.PATTERNS)), 106)
        for p in code128.PATTERNS:
            w = [int(c) for c in p]
            self.assertEqual(len(w), 6)
            self.assertEqual(sum(w), 11, p)
            self.assertEqual((w[0] + w[2] + w[4]) % 2, 0, p)
        self.assertEqual(sum(int(c) for c in code128.STOP), 13)

    def test_against_reportlab(self):
        ref = reference_table()
        if ref is None:
            self.skipTest("reportlab nicht installiert – Vergleich übersprungen")
        for i, p in enumerate(code128.PATTERNS):
            self.assertEqual(p, ref[i], f"Symbol {i}")
        self.assertEqual(code128.STOP, ref[106])

    def test_roundtrip(self):
        """Erzeugen und wieder lesen ergibt denselben Text (eigene und ggf. reportlab-Tabelle)."""
        tables = [{**dict(enumerate(code128.PATTERNS)), 106: code128.STOP}]
        if reference_table():
            tables.append(reference_table())
        for table in tables:
            for text in SAMPLES:
                self.assertEqual(decode(code128.widths(text), table), text)

    def test_code_c_is_shorter_for_digits(self):
        self.assertLess(code128.modules("12345678"), code128.modules("ABCDEFGH"))

    def test_invalid(self):
        for bad in ("", "Müller", "Tab\there"):
            with self.assertRaises(ValueError):
                code128.widths(bad)

    def test_svg(self):
        text = "QSU-ABC234"
        svg = code128.to_svg(text)
        self.assertTrue(svg.startswith("<svg"))
        bars = len(code128.widths(text)) // 2 + 1
        self.assertEqual(len(re.findall(r'<rect x=', svg)), bars)
        total = code128.modules(text) + 20
        self.assertIn(f'viewBox="0 0 {total} 40"', svg)


if __name__ == "__main__":
    unittest.main()
