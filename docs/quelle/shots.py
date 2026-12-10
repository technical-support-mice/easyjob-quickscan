"""Screenshots für die Dokumentation erzeugen (Anzeige und Admin-Bereich).

Startet Test-easyjob (tools/mock_easyjob.py) und den Quickscan-Dienst mit
Temp-Daten, scannt ein paar Test-Barcodes und fotografiert die Seiten.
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
         SCANNER_READER="0", CONFIG_FILE=f"{tmp}/none.env", HEALTH_SECONDS="2", TITLE="Schnell-Entnahme Lager")
qs=subprocess.Popen([sys.executable, f"{ROOT}/app/quickscan.py"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(2.5)
def scan(c):
    r=urllib.request.Request(f"http://127.0.0.1:{QS}/api/scan", data=json.dumps({"barcode":c}).encode(), headers={"Content-Type":"application/json"})
    return json.loads(urllib.request.urlopen(r).read())
for c in ["12345678","4002","9999","@si1","BT@si658"]:
    scan(c); time.sleep(0.3)
time.sleep(1.5)

def fix_state(route):
    resp=route.fetch(); d=resp.json()
    d["ips"]=[{"iface":"eth0","ip":"192.168.1.50"}]; d["hostname"]="EJ-Quick"; d["port"]=8080
    n=len(d["items"])
    for i,it in enumerate(d["items"]):
        it["scanned_at"]=it["scanned_at"][:11]+"08:%02d:00" % (14-(i*2))
    route.fulfill(response=resp, json=d)

SCANNER={"devices":["Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA"],
 "recent":[
  {"time":"14:32:10","code":"BT@si658","device":"Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA","gap_ms":4.1,"used":True,"note":"(ohne Enter, nach Pause abgeschlossen)"},
  {"time":"14:31:52","code":"@si1","device":"Symbol Technologies, Inc, 2008 Symbol Bar Code Scanner::EA","gap_ms":4.0,"used":True,"note":"(ohne Enter, nach Pause abgeschlossen)"},
  {"time":"14:30:05","code":"test","device":"USB Keyboard","gap_ms":212.5,"used":False,"note":"zu langsam getippt – keine Scanner-Eingabe"}],
 "error":"","mode":"evdev","layout":"us","layout_note":"","browser_fallback":False}

with sync_playwright() as p:
    exe=os.environ.get("CHROMIUM_PATH")
    b=p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
    pg=b.new_page(viewport={"width":1280,"height":720}, device_scale_factor=2)
    pg.route("**/api/state", fix_state)
    pg.add_init_script("setInterval(()=>{const c=document.getElementById('clock'); if(c) c.textContent='08:15';},200)")
    pg.goto(f"http://127.0.0.1:{QS}/"); time.sleep(2)
    pg.evaluate("document.getElementById('clock').textContent='08:15'"); pg.screenshot(path="anzeige.png")
    # Banner REIN: neuen Artikel scannen
    scan("4001"); pg.wait_for_selector(".banner.added"); time.sleep(1.0)
    pg.evaluate("document.getElementById('clock').textContent='08:15'"); pg.screenshot(path="anzeige-rein.png")
    time.sleep(2.2)
    scan("4002"); pg.wait_for_selector(".banner.removed"); time.sleep(1.0)
    pg.evaluate("document.getElementById('clock').textContent='08:16'"); pg.screenshot(path="anzeige-raus.png")
    # Touchscreen: Artikel antippen -> QR-Code rechts im Feld "Barcode" der Zeile
    pg.click("tr[data-code='BT@si658'] td.name"); pg.wait_for_selector("tr.open img.rowqr"); pg.wait_for_timeout(800)
    pg.evaluate("document.getElementById('clock').textContent='08:16'"); pg.screenshot(path="anzeige-qr.png")
    pg.click("tr[data-code='BT@si658'] td.name"); pg.wait_for_timeout(300)
    # Admin
    a=b.new_page(viewport={"width":900,"height":1000}, device_scale_factor=2)
    a.route("**/api/admin/scanner", lambda r: r.fulfill(json=SCANNER))
    a.goto(f"http://127.0.0.1:{QS}/admin"); time.sleep(0.8)
    a.fill("#loginPw", PW); a.click("#loginForm button[type=submit]"); time.sleep(1.5)
    a.fill("#easyjob_url","http://easyjob-server:8008"); a.fill("#easyjob_user","quickscan")
    a.evaluate("document.getElementById('ejStatus').textContent='easyjob online';document.getElementById('ejStatus').className='pill online'")
    a.select_option("#scanner_layout","us")
    a.evaluate("document.activeElement.blur()")
    secs=a.query_selector_all("#admin > section")
    secs[0].screenshot(path="admin-easyjob.png")
    secs[1].screenshot(path="admin-scanner.png")
    b.close()
qs.terminate(); mock.terminate()
print("ok")
