"""QR-Code-Erzeugung – nur Python-Standardbibliothek, kein Internet nötig.

Wofür: Tippt man am Touchscreen auf einen Artikel der Liste, zeigt die Anzeige
den Barcode dieses Artikels groß als QR-Code (GET /api/qr.svg?code=...).
So kann man ihn z. B. mit einem Handscanner oder Handy abscannen.

Umfang (bewusst klein gehalten, reicht für Barcodes locker aus):
  * Byte-Modus (UTF-8), Fehlerkorrektur-Stufe M (ca. 15 % dürfen fehlen)
  * Versionen 1–10, also bis 213 Bytes Inhalt
  * automatische Wahl der kleinsten Version und der besten Maske

Ablauf nach ISO/IEC 18004:
  Daten -> Bitstrom (Modus, Länge, Bytes, Auffüllen) -> in Blöcke teilen ->
  Reed-Solomon-Fehlerkorrektur je Block -> verschränken -> in die Matrix
  setzen (Zickzack) -> Maske wählen (geringste Strafpunkte) -> Format- und
  Versionsinformation eintragen.

Benutzung:
    matrix = qr.encode("BT@si658")      # Liste von Zeilen mit True = dunkel
    svg = qr.to_svg(matrix)             # fertiges SVG (mit Ruhezone)

Getestet in tests/test_qr.py gegen eine unabhängige QR-Implementierung.
"""

# Fehlerkorrektur Stufe M je Version: (EC-Codewörter pro Block, Anzahl Blöcke).
# Werte aus der Norm (Tabelle 9). Weitere Versionen: Tabelle hier erweitern.
_EC_M = {1: (10, 1), 2: (16, 1), 3: (26, 1), 4: (18, 2), 5: (24, 2),
         6: (16, 4), 7: (18, 4), 8: (22, 4), 9: (22, 5), 10: (26, 5)}
MAX_VERSION = max(_EC_M)
_FORMAT_EC_M = 0b00   # Kennung der Stufe M in der Formatinformation


class TooLong(ValueError):
    """Inhalt passt nicht in Version 1–10 (mehr als 213 Bytes)."""


# ---------------------------------------------------------------------------
# Galois-Feld GF(256) und Reed-Solomon
# ---------------------------------------------------------------------------
def _gf_mul(x, y):
    """Multiplikation in GF(2^8) mit dem QR-Polynom x^8+x^4+x^3+x^2+1 (0x11D)."""
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree):
    """Generatorpolynom (ohne führende 1), höchster Koeffizient zuerst."""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    """Reed-Solomon-Prüfwörter = Rest der Polynomdivision."""
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---------------------------------------------------------------------------
# Größen und Positionen
# ---------------------------------------------------------------------------
def _raw_modules(ver):
    """Anzahl der Module, die für Daten + Fehlerkorrektur frei sind."""
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        numalign = ver // 7 + 2
        result -= (25 * numalign - 10) * numalign - 55
        if ver >= 7:
            result -= 36
    return result


def _data_codewords(ver):
    ecc, blocks = _EC_M[ver]
    return _raw_modules(ver) // 8 - ecc * blocks


def _alignment_positions(ver, size):
    """Mittelpunkte der Ausrichtungsmuster (Zeilen/Spalten)."""
    if ver == 1:
        return []
    numalign = ver // 7 + 2
    step = (ver * 8 + numalign * 3 + 5) // (numalign * 4 - 4) * 2
    return [6] + sorted(size - 7 - i * step for i in range(numalign - 1))


# ---------------------------------------------------------------------------
# Matrix aufbauen
# ---------------------------------------------------------------------------
class _Matrix:
    def __init__(self, ver):
        self.ver = ver
        self.size = ver * 4 + 17
        self.mod = [[False] * self.size for _ in range(self.size)]
        self.func = [[False] * self.size for _ in range(self.size)]   # feste Muster

    def set_func(self, x, y, dark):
        self.mod[y][x] = dark
        self.func[y][x] = True

    def draw_function_patterns(self):
        s = self.size
        for i in range(s):                       # Taktlinien
            self.set_func(6, i, i % 2 == 0)
            self.set_func(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (s - 4, 3), (3, s - 4)):   # Suchmuster + Trennzone
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < s and 0 <= y < s:
                        self.set_func(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _alignment_positions(self.ver, s)  # Ausrichtungsmuster
        last = len(pos) - 1
        for i, cx in enumerate(pos):
            for j, cy in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue                     # dort liegen die Suchmuster
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_func(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)                      # Platz reservieren, echte Maske später
        self.draw_version()

    def draw_format(self, mask):
        """15 Bit Formatinformation (Stufe + Maske, BCH-geschützt), zweimal."""
        data = _FORMAT_EC_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 != 0     # noqa: E731
        s = self.size
        for i in range(6):
            self.set_func(8, i, bit(i))
        self.set_func(8, 7, bit(6))
        self.set_func(8, 8, bit(7))
        self.set_func(7, 8, bit(8))
        for i in range(9, 15):
            self.set_func(14 - i, 8, bit(i))
        for i in range(8):
            self.set_func(s - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_func(8, s - 15 + i, bit(i))
        self.set_func(8, s - 8, True)            # immer dunkles Modul

    def draw_version(self):
        """Versionsinformation (nur ab Version 7), 18 Bit, zweimal."""
        if self.ver < 7:
            return
        rem = self.ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = self.ver << 12 | rem
        for i in range(18):
            dark = (bits >> i) & 1 != 0
            a, b = self.size - 11 + i % 3, i // 3
            self.set_func(a, b, dark)
            self.set_func(b, a, dark)

    def draw_codewords(self, codewords):
        """Daten im Zickzack von rechts unten nach oben/unten eintragen."""
        s, i, total = self.size, 0, len(codewords) * 8
        right = s - 1
        while right >= 1:
            if right == 6:
                right = 5                        # senkrechte Taktlinie überspringen
            for vert in range(s):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = s - 1 - vert if upward else vert
                    if not self.func[y][x] and i < total:
                        self.mod[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 != 0
                        i += 1
            right -= 2

    def apply_mask(self, mask):
        """Maske per XOR anwenden (zweimal anwenden = rückgängig)."""
        cond = _MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.func[y][x] and cond(x, y):
                    self.mod[y][x] = not self.mod[y][x]

    def penalty(self):
        """Strafpunkte nach Norm: lange Reihen, 2×2-Blöcke, Suchmuster-Imitate,
        ungleiches Hell/Dunkel-Verhältnis. Kleinster Wert = beste Maske."""
        s, m, score = self.size, self.mod, 0
        lines = [row for row in m] + [[m[y][x] for y in range(s)] for x in range(s)]
        pattern_a = [True, False, True, True, True, False, True, False, False, False, False]
        pattern_b = pattern_a[::-1]
        for line in lines:
            run, prev = 0, None
            for v in line:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run, prev = 1, v
            if run >= 5:
                score += run - 2
            for k in range(s - 10):
                seg = line[k:k + 11]
                if seg == pattern_a or seg == pattern_b:
                    score += 40
        for y in range(s - 1):
            for x in range(s - 1):
                c = m[y][x]
                if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(v for row in m for v in row)
        total = s * s
        # je volle 5 % Abweichung von 50 % dunkel: 10 Punkte (total ist ungerade, nie genau 50 %)
        score += ((abs(dark * 20 - total * 10) + total - 1) // total - 1) * 10
        return score


_MASKS = [
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]


# ---------------------------------------------------------------------------
# Öffentliche Funktionen
# ---------------------------------------------------------------------------
def _codewords(data, ver):
    """Bitstrom bauen, auffüllen, in Blöcke teilen, Fehlerkorrektur, verschränken."""
    bits = []
    put = lambda val, n: bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))  # noqa: E731
    put(0b0100, 4)                               # Modus: Byte
    put(len(data), 8 if ver <= 9 else 16)        # Länge
    for b in data:
        put(b, 8)
    capacity = _data_codewords(ver) * 8
    put(0, min(4, capacity - len(bits)))         # Endekennung
    put(0, (8 - len(bits) % 8) % 8)              # auf ganze Bytes
    pad = 0xEC
    while len(bits) < capacity:                  # Füllbytes 0xEC / 0x11
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]

    ecc_len, nblocks = _EC_M[ver]
    raw = _raw_modules(ver) // 8
    nshort = nblocks - raw % nblocks
    short_len = raw // nblocks                   # Länge eines kurzen Blocks inkl. EC
    divisor = _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(nblocks):
        n = short_len - ecc_len + (0 if i < nshort else 1)
        dat = words[k:k + n]
        k += n
        blocks.append((dat, _rs_remainder(dat, divisor)))
    out = []
    for i in range(max(len(d) for d, _ in blocks)):   # Daten spaltenweise
        out.extend(d[i] for d, _ in blocks if i < len(d))
    for i in range(ecc_len):                     # dann Fehlerkorrektur spaltenweise
        out.extend(e[i] for _, e in blocks)
    return out


def encode(text, mask=None):
    """Text als QR-Code (Stufe M). Rückgabe: Matrix (Liste von Zeilen, True = dunkel).

    ``mask`` erzwingt eine bestimmte Maske 0–7 (nur für Tests), sonst wird die
    beste gewählt. Wirft ``TooLong``, wenn der Text nicht passt.
    """
    data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    for ver in range(1, MAX_VERSION + 1):
        header = 4 + (8 if ver <= 9 else 16)
        if header + len(data) * 8 <= _data_codewords(ver) * 8:
            break
    else:
        raise TooLong(f"zu lang für einen QR-Code ({len(data)} Bytes, max. 213)")
    m = _Matrix(ver)
    m.draw_function_patterns()
    m.draw_codewords(_codewords(data, ver))
    if mask is None:
        best = None
        for candidate in range(8):
            m.apply_mask(candidate)
            m.draw_format(candidate)
            p = m.penalty()
            if best is None or p < best[0]:
                best = (p, candidate)
            m.apply_mask(candidate)              # rückgängig
        mask = best[1]
    m.apply_mask(mask)
    m.draw_format(mask)
    return m.mod


def to_svg(matrix, quiet=4):
    """Matrix als SVG. ``quiet`` = Ruhezone in Modulen (Norm: mindestens 4).

    Das SVG skaliert beliebig (viewBox), Größe bestimmt die Webseite.
    """
    n = len(matrix) + 2 * quiet
    path = "".join(f"M{x + quiet},{y + quiet}h1v1h-1z"
                   for y, row in enumerate(matrix) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" '
            f'shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')
