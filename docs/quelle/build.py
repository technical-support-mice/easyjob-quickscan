"""Gesamtdokumentation als PDF bauen: doc.html -> ../Quickscan-Dokumentation.pdf

Aufruf (im Ordner docs/quelle):  python3 build.py
Braucht: pip/apt-Paket playwright (mit Chromium) und pypdf.
Läuft in zwei Durchgängen: Im ersten werden die Seiten der Kapitel ermittelt,
im zweiten werden sie ins Inhaltsverzeichnis eingetragen ({{p:<id>}}).
Eigener Chromium-Pfad: Umgebungsvariable CHROMIUM_PATH.
Screenshots neu erzeugen: python3 shots.py
"""
import os, re, sys
from playwright.sync_api import sync_playwright
from pypdf import PdfReader

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
OUT = os.path.join(HERE, "..", "Quickscan-Dokumentation.pdf")
SRC = open("doc.html", encoding="utf-8").read()
IDS = re.findall(r"\{\{p:(\w+)\}\}", SRC)
FOOT = ('<div style="width:100%;font-family:Carlito,sans-serif;font-size:8pt;color:#8c96a3;'
        'padding:0 18mm;display:flex;justify-content:space-between">'
        '<span>Quickscan – Gesamtdokumentation</span>'
        '<span>Seite <span class="pageNumber"></span> von <span class="totalPages"></span></span></div>')

def render(html, out):
    open("render.html", "w", encoding="utf-8").write(html)
    with sync_playwright() as p:
        exe = os.environ.get("CHROMIUM_PATH")
        b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        pg = b.new_page()
        pg.goto("file://" + os.path.join(HERE, "render.html"))
        pg.wait_for_load_state("networkidle")
        pg.pdf(path=out, format="A4", print_background=True, display_header_footer=True,
               header_template="<span></span>", footer_template=FOOT,
               margin={"top": "18mm", "bottom": "18mm", "left": "18mm", "right": "18mm"},
               outline=True, tagged=True)
        b.close()

# Durchgang 1: unsichtbaren Marker an jeden Kapitelanfang setzen und Seiten suchen
marked = SRC
for i in IDS:
    marked = marked.replace(f'id="{i}">', f'id="{i}"><span style="font-size:1px;color:#fff">QSMARK{i}QS</span>', 1)
html1 = re.sub(r"\{\{p:\w+\}\}", "00", marked)
render(html1, "pass1.pdf")
pages = {}
for n, page in enumerate(PdfReader("pass1.pdf").pages, 1):
    t = page.extract_text() or ""
    for m in re.findall(r"QSMARK(\w+?)QS", t):
        pages.setdefault(m, n)
missing = [i for i in IDS if i not in pages]
print("Seiten:", pages, "fehlend:", missing)
if missing:
    sys.exit(1)
# Durchgang 2: echte Seitenzahlen eintragen, ohne Marker
html2 = SRC
for i in IDS:
    html2 = html2.replace("{{p:%s}}" % i, str(pages[i]))
render(html2, OUT)
for tmp in ("render.html", "pass1.pdf"):
    os.remove(tmp)
r = PdfReader(OUT)
print("Seiten gesamt:", len(r.pages))
