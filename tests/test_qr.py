"""Tests für den QR-Code-Erzeuger app/qr.py (ohne Hardware, ohne Netz).

Gegenprobe: Wo Node.js mit npm installiert ist, wird jede Matrix (alle
Versionen 1–10, alle 8 Masken) mit einer unabhängigen QR-Implementierung
verglichen: dem QRCode-Modul von Kazuhiko Arase (MIT-Lizenz), das npm im
Paket qrcode-terminal mitbringt. Fehlt es, wird dieser Test übersprungen.
Aufruf: python3 -m unittest discover -s tests
"""
import glob
import json
import os
import random
import shutil
import string
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import qr  # noqa: E402

# Referenz-Encoder aus npm suchen (z. B. /usr/lib/node_modules/npm/node_modules/qrcode-terminal)
_REF = None
_node = shutil.which("node")
if _node:
    for pattern in ("/usr/lib/node_modules/npm/node_modules/qrcode-terminal/vendor/QRCode",
                    "/usr/local/lib/node_modules/npm/node_modules/qrcode-terminal/vendor/QRCode",
                    "/usr/share/nodejs/qrcode-terminal/vendor/QRCode",
                    "/opt/node*/lib/node_modules/npm/node_modules/qrcode-terminal/vendor/QRCode"):
        hits = glob.glob(pattern)
        if hits:
            _REF = hits[0]
            break

_REF_JS = """
const V = process.argv[2];
const QRCode = require(V + '/index.js');
const EC = require(V + '/QRErrorCorrectLevel.js');
const out = [];
for (const [text, ver, mask] of JSON.parse(process.argv[3])) {
  const q = new QRCode(ver, EC.M);
  q.addData(text);
  q.makeImpl(false, mask);
  out.push(q.modules.map(r => r.map(v => v ? 1 : 0)));
}
process.stdout.write(JSON.stringify(out));
"""


def _texts_for_all_versions():
    """Je Version 1–10 ein Zufallstext, der genau diese Version braucht, plus echte Beispiele."""
    random.seed(7)
    texts = ["BT@si658", "4001", "@si1", "QUICKSCAN-LEEREN", "12345678"]
    chars = string.ascii_letters + string.digits + "@#-_./"
    for ver in range(1, qr.MAX_VERSION + 1):
        n = 1
        while (len(qr.encode("x" * n)) - 17) // 4 < ver:
            n += 1
        texts.append("".join(random.choice(chars) for _ in range(n)))
    return texts


class QrTest(unittest.TestCase):
    def test_size_and_finder_patterns(self):
        """Version 1 = 21×21; die drei Suchmuster sitzen in den Ecken."""
        m = qr.encode("4001")
        self.assertEqual(len(m), 21)
        for x0, y0 in ((0, 0), (14, 0), (0, 14)):
            self.assertTrue(all(m[y0][x0 + i] for i in range(7)))       # obere Kante
            self.assertTrue(all(m[y0 + 2 + i][x0 + 2 + j] for i in range(3) for j in range(3)))
            self.assertFalse(m[y0 + 1][x0 + 1])

    def test_version_grows_with_length(self):
        """Längere Inhalte bekommen eine größere Version; zu lang -> TooLong."""
        self.assertEqual(len(qr.encode("A" * 14)), 21)      # 14 Bytes passen in Version 1-M
        self.assertEqual(len(qr.encode("A" * 15)), 25)      # 15 Bytes brauchen Version 2
        self.assertEqual(len(qr.encode("A" * 213)), 57)     # Maximum: Version 10
        with self.assertRaises(qr.TooLong):
            qr.encode("A" * 214)

    def test_svg(self):
        """SVG mit Ruhezone von 4 Modulen und weißem Hintergrund."""
        svg = qr.to_svg(qr.encode("BT@si658"))
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn('viewBox="0 0 29 29"', svg)          # 21 + 2×4
        self.assertIn('fill="#fff"', svg)

    @unittest.skipUnless(_REF, "Referenz-Encoder (node + npm/qrcode-terminal) nicht gefunden")
    def test_matches_independent_implementation(self):
        """Jede Matrix ist identisch mit der unabhängigen Referenz (Versionen 1–10, alle Masken)."""
        jobs, mine = [], []
        for text in _texts_for_all_versions():
            ver = (len(qr.encode(text)) - 17) // 4
            for mask in range(8):
                jobs.append([text, ver, mask])
                mine.append([[1 if v else 0 for v in row] for row in qr.encode(text, mask=mask)])
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(_REF_JS)
        try:
            ref = json.loads(subprocess.check_output([_node, f.name, _REF, json.dumps(jobs)], timeout=60))
        finally:
            os.unlink(f.name)
        self.assertEqual({j[1] for j in jobs}, set(range(1, 11)))
        for job, a, b in zip(jobs, mine, ref):
            self.assertEqual(a, b, f"Abweichung bei {job}")


if __name__ == "__main__":
    unittest.main()
