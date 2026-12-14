"""Screenshots für die Dokumentation erzeugen (Anzeige und Admin-Bereich).

Startet Test-easyjob (tools/mock_easyjob.py) und den Quickscan-Dienst mit
Temp-Daten, legt zwei Beispiel-Benutzer an, scannt ein paar Test-Barcodes
und fotografiert die Seiten (Anzeige, Admin-Bereich, Druckseite Ausweise).
IP-Adresse und Hostname werden durch Beispielwerte ersetzt, die Scanner-
Anzeige im Admin-Bereich zeigt Beispieldaten. Keine echten Zugangsdaten.
Aufruf (im Ordner docs/quelle):  python3 shots.py   danach  python3 build.py
"""
import json, os, secrets, subprocess, sys, time, urllib.request, tempfile
from playwright.sync_api import sync_playwright
HERE=os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
ROOT=os.path.dirname(os.path.dirname(HERE))
tmp=tempfile.mkdtemp()
EJ, QS = 18008, 18080
PW = secrets.token_urlsafe(12)  # Wegwerf-Passwort nur für diesen Testlauf
mock=subprocess.Popen([sys.executable, f"{ROOT}/tools/mock_easyjob.py", str(EJ)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
env=dict(os.environ, EASYJOB_URL=f"http://127.0.0.1:{EJ}", EASYJOB_USER="test", EASYJOB_PASSWORD="test",
         DATA_DIR=f"{tmp}/data", SHARE_DIR=f"{tmp}/share", PORT=str(QS), ADMIN_PASSWORD=PW,
         SCANNER_READER="0", CONFIG_FILE=f"{tmp}/none.env", HEALTH_SECONDS="2", TITLE="Schnell-Entnahme Lager",
         USER_TIMEOUT_MIN="30", DEBOUNCE_SECONDS="0.5")
qs=subprocess.Popen([sys.executable, f"{ROOT}/app/quickscan.py"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(2.5)
def post(path, body, cookie=None):
    h={"Content-Type":"application/json", **({"Cookie":cookie} if cookie else {})}
    r=urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{QS}{path}", data=json.dumps(body).encode(), headers=h))
    return r, json.loads(r.read() or b"{}")
def scan(c):
    return post("/api/scan", {"barcode": c})[1]
# Beispiel-Benutzer mit festen Barcodes (damit die Bilder bei jedem Lauf gleich aussehen)
r,_=post("/api/admin/login", {"password": PW}); ck=r.headers["Set-Cookie"].split(";")[0]
MAX, ERIKA = "QSU-7KMP3R", "QSU-4HXA2W"
post("/api/admin/users", {"name":"Max Mustermann","barcode":MAX}, ck)
post("/api/admin/users", {"name":"Erika Musterfrau","barcode":ERIKA}, ck)
scan(ERIKA); time.sleep(0.3)
for c in ["12345678","4002"]:
    scan(c); time.sleep(0.3)
post("/api/qty", {"barcode": "12345678", "qty": 4})   # Mengenartikel: 4 Stück
scan(MAX); time.sleep(0.3)
for c in ["9999","@si1","BT@si658"]:
    scan(c); time.sleep(0.3)
time.sleep(1.5)

DAYS=["2026-12-10 08:14","2026-12-10 08:12","2026-12-09 16:45","2026-12-09 09:30","2026-12-08 15:20","2026-12-08 10:05"]
def fix_state(route):
    resp=route.fetch(); d=resp.json()
    d["ips"]=[{"iface":"eth0","ip":"192.168.1.50"}]; d["hostname"]="EJ-Quick"; d["port"]=8080
    if d.get("user"): d["user"]["remaining_s"]=105
    for i,it in enumerate(d["items"]):
        it["scanned_at"]=DAYS[min(i,len(DAYS)-1)]+":00"
    route.fulfill(response=resp, json=d)

SCANNER={"devices":["Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA"],
 "recent":[
  {"time":"14:32:10","code":"BT@si658","device":"Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA","gap_ms":4.1,"used":True,"note":"(ohne Enter, nach Pause abgeschlossen)","result":"added","user":"Max Mustermann"},
  {"time":"14:31:52","code":"QSU-7KMP3R","device":"Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA","gap_ms":4.0,"used":True,"note":"(ohne Enter, nach Pause abgeschlossen)","result":"login","user":"Max Mustermann"},
  {"time":"14:31:40","code":"@si1","device":"Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA","gap_ms":4.0,"used":True,"note":"(ohne Enter, nach Pause abgeschlossen)","result":"rejected","user":""},
  {"time":"14:30:05","code":"test","device":"USB Keyboard","gap_ms":212.5,"used":False,"note":"zu langsam getippt – keine Scanner-Eingabe"}],
 "error":"","mode":"evdev","layout":"us","layout_note":"","browser_fallback":False}

CLOCK="(()=>{const d=document.getElementById('clockDate'),t=document.getElementById('clockTime'); if(d){d.textContent='Do 10.12.2026'; t.textContent='%s';}})()"
with sync_playwright() as p:
    exe=os.environ.get("CHROMIUM_PATH")
    b=p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
    pg=b.new_page(viewport={"width":1280,"height":720}, device_scale_factor=2)
    pg.route("**/api/state", fix_state)
    pg.add_init_script("setInterval(()=>{" + CLOCK.replace("%s", "08:15")[6:-4] + "},200)")
    pg.goto(f"http://127.0.0.1:{QS}/"); time.sleep(2)
    pg.evaluate(CLOCK % "08:15"); pg.screenshot(path="anzeige.png")
    # Banner REIN: neuen Artikel scannen
    scan("4001"); pg.wait_for_selector(".banner.added"); time.sleep(1.0)
    pg.evaluate(CLOCK % "08:15"); pg.screenshot(path="anzeige-rein.png")
    time.sleep(2.2)
    scan("4002"); pg.wait_for_selector(".banner.removed"); time.sleep(1.0)
    pg.evaluate(CLOCK % "08:16"); pg.screenshot(path="anzeige-raus.png")
    # Touchscreen: Artikel antippen -> QR-Code rechts im Feld "Barcode" der Zeile
    pg.click("tr[data-code='BT@si658'] td.name"); pg.wait_for_selector("tr.open img.rowqr"); pg.wait_for_timeout(800)
    pg.evaluate(CLOCK % "08:16"); pg.screenshot(path="anzeige-qr.png")
    # Notiz: Feld antippen, auf der Bildschirmtastatur tippen, fotografieren, speichern
    def keys(seq):
        for k in seq:
            pg.click(f'#osk button[data-k="{k}"]'); pg.wait_for_timeout(30)
    pg.click("#noteField"); pg.wait_for_timeout(300)
    keys(["a","n","space","⇧","h","a","l","l","e","space","3","space","v","e","r","l","i","e","h","e","n"])
    pg.wait_for_timeout(300); pg.evaluate(CLOCK % "08:16"); pg.screenshot(path="anzeige-notiz.png")
    keys(["enter"]); pg.wait_for_timeout(1200)
    pg.click("tr[data-code='BT@si658'] td.name"); pg.wait_for_timeout(300)
    # Barcode von Hand eingeben (nur fotografieren, dann abbrechen)
    pg.click("#manualBtn"); pg.wait_for_timeout(300)
    keys(["⇧","a","⇧","r","⇧","t","-","7","7"])
    pg.wait_for_timeout(300); pg.evaluate(CLOCK % "08:16"); pg.screenshot(path="anzeige-eingabe.png")
    keys(["cancel"]); pg.wait_for_timeout(300)
    # Benutzer abmelden -> Anzeige fordert zur Anmeldung auf (nur oberer Teil)
    post("/api/user/logout", {}); pg.wait_for_timeout(5500)   # Banner "Abgemeldet" läuft nach 4 s ab
    pg.evaluate(CLOCK % "08:17")
    pg.screenshot(path="anzeige-anmelden.png", clip={"x":0,"y":0,"width":1280,"height":250})
    # Admin
    a=b.new_page(viewport={"width":1000,"height":1000}, device_scale_factor=2)
    a.route("**/api/admin/scanner", lambda r: r.fulfill(json=SCANNER))
    a.route("**/api/state", fix_state)
    a.goto(f"http://127.0.0.1:{QS}/admin"); time.sleep(0.8)
    a.fill("#loginPw", PW); a.click("#loginForm button[type=submit]"); time.sleep(1.5)
    a.fill("#easyjob_url","http://easyjob-server:8008"); a.fill("#easyjob_user","quickscan")
    a.evaluate("document.getElementById('ejStatus').textContent='easyjob online';document.getElementById('ejStatus').className='pill online'")
    a.select_option("#scanner_layout","us")
    a.fill("#user_timeout_min","2")
    a.evaluate("document.activeElement.blur()")
    # Liste im Webinterface: "Eintragen als" Max, Barcode eintippen, Notiz am PC schreiben
    a.select_option("#entryUser", label="Max Mustermann")
    a.fill("#entryCode", "4002"); a.press("#entryCode", "Enter"); a.wait_for_timeout(2600)
    a.fill("input.noteinput[data-code='4002']", "für Saal 2, zurück Freitag")
    a.press("input.noteinput[data-code='4002']", "Enter"); a.wait_for_timeout(2600)
    a.evaluate("document.activeElement.blur()")
    a.query_selector("#listSection").screenshot(path="admin-liste.png")
    secs=a.query_selector_all("#admin > section")
    secs[1].screenshot(path="admin-easyjob.png")
    secs[2].screenshot(path="admin-benutzer.png")
    secs[3].screenshot(path="admin-scanner.png")
    # Druckseite der Ausweise (Bildschirmansicht der Karten)
    a.goto(f"http://127.0.0.1:{QS}/admin/ausweise"); time.sleep(0.5)
    a.query_selector(".sheet").screenshot(path="ausweise.png")
    b.close()
qs.terminate(); mock.terminate()
print("ok")
