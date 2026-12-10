"""Code-128-Strichcodes erzeugen (nur Python-Standardbibliothek).

Wofür: Benutzer-Ausweise und der Barcode „Liste leeren“ werden im
Admin-Bereich zum Ausdrucken erzeugt (app/badges.py). Code 128 kann jeder
Barcode-Scanner lesen, auch reine 1D-Laserscanner, die keinen QR-Code können.

Umfang:
  * Zeichen: ASCII 32–126 (Buchstaben, Ziffern, übliche Sonderzeichen).
    Umlaute gehen in Code 128 nicht -> ValueError.
  * Zeichensatz B für Text, Zeichensatz C für Ziffernfolgen (zwei Ziffern je
    Zeichen, ergibt kürzere Strichcodes, z. B. bei Personalnummern).
  * Prüfzeichen: (Startwert + Summe Position × Wert) mod 103.

Öffentliche Funktionen:
    widths(text)  -> Liste der Balken-/Lückenbreiten in Modulen
                     (beginnt mit einem Balken, endet mit dem Stopp-Balken)
    to_svg(text, height=40, quiet=10) -> SVG-Text (1 Modul = 1 Einheit)

Geprüft in tests/test_code128.py, u. a. gegen die unabhängige Tabelle der
Bibliothek reportlab (falls installiert).
"""

# Muster je Symbolwert 0–105: Breiten von Balken, Lücke, Balken, Lücke,
# Balken, Lücke (je 1–4 Module, zusammen immer 11 Module).
PATTERNS = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232",
)
STOP = "2331112"          # Stopp-Zeichen inkl. Abschlussbalken (13 Module)

START_B, START_C = 104, 105
CODE_B, CODE_C = 100, 99   # Umschalten: in C "nach B" = 100, in B "nach C" = 99


def _digits_run(text, i):
    """Anzahl aufeinanderfolgender Ziffern ab Position i."""
    n = 0
    while i + n < len(text) and text[i + n].isdigit():
        n += 1
    return n


def values(text):
    """Symbolwerte (Start, Daten, Prüfzeichen) ohne Stopp-Zeichen."""
    if not text:
        raise ValueError("Leerer Text")
    for ch in text:
        if not 32 <= ord(ch) <= 126:
            raise ValueError(f"Zeichen {ch!r} ist in Code 128 nicht darstellbar")
    out = []
    i = 0
    # Zeichensatz C lohnt sich ab 4 Ziffern am Anfang/Ende bzw. 6 in der Mitte
    run = _digits_run(text, 0)
    mode = "C" if run >= 4 else "B"
    out.append(START_C if mode == "C" else START_B)
    while i < len(text):
        run = _digits_run(text, i)
        if mode == "C":
            if run >= 2:
                out.append(int(text[i:i + 2]))
                i += 2
                continue
            out.append(CODE_B)
            mode = "B"
            continue
        # Zeichensatz B
        if run >= 6 or (run >= 4 and i + run == len(text)):
            if run % 2:             # ungerade: erste Ziffer noch in B
                out.append(ord(text[i]) - 32)
                i += 1
            out.append(CODE_C)
            mode = "C"
            continue
        out.append(ord(text[i]) - 32)
        i += 1
    check = (out[0] + sum(pos * v for pos, v in enumerate(out[1:], start=1))) % 103
    out.append(check)
    return out


def widths(text):
    """Balken-/Lückenbreiten (Module) des ganzen Strichcodes ohne Ruhezone."""
    pattern = "".join(PATTERNS[v] for v in values(text)) + STOP
    return [int(c) for c in pattern]


def modules(text):
    """Gesamtbreite in Modulen (ohne Ruhezone)."""
    return sum(widths(text))


def to_svg(text, height=40, quiet=10):
    """Strichcode als SVG. Breite = Module + 2 × Ruhezone, 1 Modul = 1 Einheit.

    Die Größe auf Papier bestimmt das umgebende HTML/CSS (z. B. width in mm);
    ``shape-rendering: crispEdges`` hält die Balkenkanten scharf.
    """
    w = widths(text)
    total = sum(w) + 2 * quiet
    x = quiet
    rects = []
    for idx, width in enumerate(w):
        if idx % 2 == 0:            # gerade Positionen = Balken, ungerade = Lücken
            rects.append(f'<rect x="{x}" y="0" width="{width}" height="{height}"/>')
        x += width
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {height}" '
            f'preserveAspectRatio="none" shape-rendering="crispEdges">'
            f'<rect width="{total}" height="{height}" fill="#fff"/>'
            f'<g fill="#000">{"".join(rects)}</g></svg>')
