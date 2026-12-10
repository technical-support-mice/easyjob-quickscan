"""Druckseite für Benutzer-Ausweise (Admin-Bereich -> „Ausweise drucken“).

Erzeugt eine fertige HTML-Seite (GET /admin/ausweise) mit einer Karte pro
Benutzer im Scheckkartenformat (85,6 × 54 mm), 10 Karten pro A4-Seite:

    ┌──────────────────────────────────────┐
    │ Max Mustermann              ▓▓▓▓▓▓▓  │   QR-Code (für 2D-Scanner)
    │ Quickscan-Benutzer          ▓▓▓▓▓▓▓  │
    │ ║║│║║│║│║║║│║│║║│║║║│║               │   Code 128 (liest jeder Scanner)
    │ QSU-ABC234                           │
    └──────────────────────────────────────┘

Beide Codes enthalten denselben Text (den Benutzer-Barcode). Code 128 kann
jeder Scanner lesen, auch reine 1D-Laserscanner; der QR-Code nur 2D-Scanner.
Die Strichbreite ist auf 0,33 mm pro Modul ausgelegt; beim Drucken
„Tatsächliche Größe“ bzw. 100 % wählen.

Die SVGs werden direkt in die Seite geschrieben (keine weiteren Anfragen,
kein Internet nötig). Erzeugt von code128.py und qr.py.
"""
import html

import code128
import qr

MODULE_MM = 0.33          # Breite eines Code-128-Moduls auf Papier
MAX_BARCODE_MM = 77.0     # passt auf die Karte (85,6 mm minus Rand)

_CSS = """
@page { size: A4; margin: 8mm; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; color: #111;
  background: #e9ecef; }
.bar { padding: 14px 20px; background: #1b2028; color: #fff; display: flex; gap: 16px;
  align-items: center; }
.bar button { font-size: 16px; padding: 8px 18px; border: 0; border-radius: 6px;
  background: #1e6fd9; color: #fff; cursor: pointer; }
.bar span { font-size: 14px; color: #cfd6df; }
.sheet { display: grid; grid-template-columns: repeat(2, 85.6mm); gap: 2mm; padding: 8mm;
  justify-content: center; }
.card { width: 85.6mm; height: 54mm; padding: 4mm; background: #fff; border: 0.3mm dashed #9aa4b2;
  display: grid; grid-template-columns: 1fr 22mm; grid-template-rows: 22mm 1fr;
  column-gap: 3mm; row-gap: 2mm; break-inside: avoid; overflow: hidden; }
.name { font-size: 15pt; font-weight: 700; line-height: 1.15; overflow-wrap: anywhere; }
.sub { font-size: 7.5pt; color: #555; margin-top: 1.5mm; }
.qr svg { width: 22mm; height: 22mm; display: block; }
.code { grid-column: 1 / 3; align-self: end; }
.code svg { height: 12mm; display: block; }
.text { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; margin-top: 0.8mm;
  letter-spacing: 0.3mm; }
.empty { padding: 40px; font-size: 18px; text-align: center; }
@media print {
  body { background: #fff; }
  .bar { display: none; }
  .sheet { padding: 0; justify-content: start; }
}
"""


def card(name, barcode, note="Quickscan-Benutzer · Ausweis scannen = anmelden"):
    """HTML einer Karte. Code 128 nur, wenn der Text darstellbar ist (ASCII)."""
    try:
        mods = code128.modules(barcode) + 20          # + Ruhezonen links/rechts
        width = min(MAX_BARCODE_MM, mods * MODULE_MM)
        bars = (f'<div class="code"><div style="width:{width:.1f}mm">'
                f'{code128.to_svg(barcode).replace("<svg ", "<svg style=\"width:100%\" ", 1)}'
                f'</div><div class="text">{html.escape(barcode)}</div></div>')
    except ValueError:
        bars = f'<div class="code"><div class="text">{html.escape(barcode)}</div></div>'
    try:
        qr_svg = qr.to_svg(qr.encode(barcode))
    except qr.TooLong:
        qr_svg = ""
    return (f'<div class="card"><div><div class="name">{html.escape(name)}</div>'
            f'<div class="sub">{html.escape(note)}</div></div>'
            f'<div class="qr">{qr_svg}</div>{bars}</div>')


def page(users, title):
    """Komplette Druckseite. users: Liste von dicts mit name, barcode (optional note)."""
    if users:
        cards = "".join(card(u["name"], u["barcode"], u["note"]) if u.get("note")
                        else card(u["name"], u["barcode"]) for u in users)
        body = f'<div class="sheet">{cards}</div>'
    else:
        body = '<div class="empty">Noch keine Benutzer angelegt.</div>'
    return f"""<!DOCTYPE html>
<html lang="de" translate="no"><head><meta charset="utf-8">
<meta name="google" content="notranslate">
<title>{html.escape(title)}</title><link rel="icon" href="data:,">
<style>{_CSS}</style></head><body>
<div class="bar"><button onclick="window.print()">Drucken</button>
<span>Beim Drucken „Tatsächliche Größe“ bzw. 100 % wählen. Karten an der gestrichelten Linie
ausschneiden, am besten laminieren.</span></div>
{body}
</body></html>"""
