"use strict";
/* =========================================================================
 * Quickscan – Anzeige (läuft im Vollbild-Chromium am Pi, Seite "/")
 * =========================================================================
 *
 * Aufgaben dieser Datei:
 *   1. Liste anzeigen: fragt alle 700 ms GET /api/state ab und zeichnet die
 *      Tabelle neu, wenn sich etwas geändert hat (render()).
 *   2. Rückmeldung geben: großes Banner + Piepton bei REIN / RAUS /
 *      UNBEKANNT / GELEERT / AN- und ABGEMELDET / NICHT ANGEMELDET (handleEvent()).
 *   3. Fußzeile: IP-Adressen, Admin-Adresse, Freigabe-Pfad (renderFooter()).
 *   4. Touchscreen oder Maus: Antippen/Anklicken eines Artikels zeigt dessen
 *      Barcode als QR-Code rechts im Feld "Barcode" derselben Zeile (openQr();
 *      Bild kommt als SVG von GET /api/qr.svg?code=…, Größe aus dem Admin-Bereich).
 *      Ist die Liste länger als der Bildschirm, lässt sie sich per Wischen
 *      scrollen (CSS touch-action: pan-y auf <main>); nach 60 s ohne
 *      Berührung und bei jedem neuen Scan springt sie wieder nach oben.
 *   5. Benutzer: Kopfzeile zeigt, wer angemeldet ist und wann er automatisch
 *      abgemeldet wird (renderUser()); "Abmelden" antippen meldet sofort ab.
 *      Die Anmeldung selbst (Ausweis scannen) macht der Server.
 *   6. Display-Standby: nach DISPLAY_STANDBY_MIN ohne Scan/Berührung wird der
 *      Bildschirm schwarz (#standby). Ein Scan oder eine Berührung weckt ihn;
 *      die weckende Berührung löst sonst nichts aus (kein QR-Code).
 *   7. Bildschirmtastatur (keyboard.js): Button oben rechts öffnet "Barcode
 *      von Hand eingeben" (openManual(), wird wie ein Scan behandelt). In der
 *      aufgeklappten Zeile steht darunter ein Notizfeld; Antippen öffnet die
 *      Tastatur, "Speichern" schickt die Notiz an POST /api/note. Die Notiz
 *      steht dann kleiner unter dem Artikelnamen und in der CSV.
 *      Links daneben die Stückzahl mit − und + (POST /api/qty, changeQty());
 *      Antippen der Zahl öffnet die Tastatur zum Eintippen (startQtyEdit()).
 *      Bei Anmeldepflicht nur für angemeldete Benutzer (qtyLocked()).
 *      Die Spalte "Stück" der Liste zeigt die Zahl immer an.
 *   8. Liste im Browser eines PCs (Webinterface): /api/state meldet "edit".
 *      "web" (PC mit Admin-Anmeldung) -> Barcode von Hand und Notizen gehen
 *      auch hier, die echte PC-Tastatur tippt mit, gespeichert wird unter dem
 *      im Admin-Bereich gewählten Namen ("Eintragen als", localStorage).
 *      "login" (PC ohne Anmeldung) -> statt der Tastatur ein Hinweis mit Link
 *      zum Admin-Bereich (showLoginHint()). "pi" = der Pi selbst.
 *   9. Nur im Scanner-Modus "browser": Tastatureingaben des Scanners auf der
 *      ganzen Seite einsammeln und an POST /api/scan schicken.
 *      Im Standardmodus "evdev" liest der Dienst den Scanner selbst; dann
 *      meldet /api/state browser_scanner=false und diese Datei ignoriert
 *      Tastendrücke komplett (sonst würde doppelt gebucht).
 *
 * Wichtig: Die Logik "1× rein, 2× raus" (und die Benutzer-Anmeldung) steckt NICHT hier, sondern im
 * Server (Quickscan.scan() in app/quickscan.py). Die Seite zeigt nur an.
 *
 * Kein Framework, kein Build-Schritt: Datei ändern, Seite neu laden, fertig.
 * Am Pi: sudo systemctl restart quickscan-kiosk (oder Strg+R im Browser).
 */

// Kurzschreibweise für document.getElementById
const $ = (id) => document.getElementById(id);

// version     : letzte vom Server gemeldete Listen-Version (-1 = noch nie geladen)
// knownCodes  : Barcodes der letzten Anzeige – neue Zeilen werden kurz hervorgehoben
// browserScanner : true = diese Seite liest den Scanner (Modus "browser")
let version = -1, knownCodes = new Set(), browserScanner = true;
// editMode : "pi" | "web" | "login" – darf dieser Browser eintragen? (aus /api/state)
let editMode = "pi";
// buf/bufTimer: Zeichenpuffer für den gerade getippten Barcode
// bannerTimer : setzt das Banner nach 4 s auf "Bereit" zurück
let buf = "", bufTimer = null, bannerTimer = null;

// ---------- Scanner-Eingabe (nur Modus "browser") ----------
// Ein Code endet mit Enter/Tab – oder, bei Scannern ohne Enter-Suffix, nach
// einer kurzen Pause, sofern die Zeichen in Scanner-Tempo kamen.
// endTimeoutMs : Pause (ms), nach der ein Code als fertig gilt (SCAN_END_TIMEOUT_MS)
// maxGapMs     : max. mittlerer Abstand zwischen Zeichen (SCANNER_MAX_GAP_MS);
//                langsamer = Mensch tippt -> verwerfen. 0 = Prüfung aus.
// Beide Werte überschreibt der Server bei jedem Abruf von /api/state.
let keyTimes = [], endTimeoutMs = 150, maxGapMs = 60;

/**
 * Puffer abschließen und als Scan an den Server schicken.
 * @param {boolean} byPause true = durch Pause beendet (kein Enter) -> erst
 *                          prüfen, ob es Scanner-Tempo war.
 */
function submitBuffer(byPause) {
  const code = buf.trim();
  const times = keyTimes;
  buf = ""; keyTimes = [];
  if (!code) return;
  if (byPause) {
    const gaps = times.slice(1).map((t, i) => t - times[i]);
    const avg = gaps.length ? gaps.reduce((a, b) => a + b, 0) / gaps.length : 0;
    if (code.length < 2 || (maxGapMs && avg > maxGapMs)) return; // human typing, no Enter
  }
  sendScan(code);
}

// Tastendrücke auf der ganzen Seite abfangen (kein Eingabefeld nötig).
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeManual(); closeQr(); return; }  // Fenster/QR per Tastatur schließen
  if (!browserScanner) return;
  if (e.key === "Enter" || e.key === "Tab") {
    e.preventDefault();
    clearTimeout(bufTimer);
    submitBuffer(false);
    return;
  }
  if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
    e.preventDefault();
    buf += e.key;
    keyTimes.push(performance.now());
    clearTimeout(bufTimer);
    bufTimer = setTimeout(() => submitBuffer(true), endTimeoutMs || 3000);
  }
});

// ---------- Webinterface (Liste im Browser eines PCs) ----------
// Name für Eingaben vom PC: im Admin-Bereich unter "Eintragen als" gewählt und
// im Browser gespeichert (gleicher Schlüssel wie in admin.js). id 0 = "Webinterface".
const WEB_USER_KEY = "quickscanWebUser";
function webUser() {
  try {
    const u = JSON.parse(localStorage.getItem(WEB_USER_KEY) || "null");
    if (u && typeof u.id === "number") return u;
  } catch (_) { /* kaputter Eintrag -> Standard */ }
  return { id: 0, name: "Webinterface" };
}

/** Fehlermeldungen bei Eingaben vom PC (403 = nicht angemeldet, 400 = Benutzer weg). */
function webError(r, data, text) {
  if (r.status === 403) {
    if (data.login) { poll(true); showLoginHint(); }
    else showBanner("unknown", text);
    return true;
  }
  if (r.status === 400 && data.error) { showBanner("unknown", data.error); return true; }
  return false;
}

/**
 * Barcode an den Server schicken (POST /api/scan). Der Server entscheidet,
 * ob er rein- oder rausgeht. 403 = Seite läuft nicht am Pi selbst und dieser
 * Browser ist nicht im Admin-Bereich angemeldet (siehe ALLOW_REMOTE_SCAN).
 */
async function sendScan(code) {
  try {
    const body = { barcode: code };
    if (editMode === "web") body.user_id = webUser().id;
    const r = await fetch("/api/scan", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (webError(r, data, "Scannen geht nur direkt am Pi – hier nur Anzeige")) return;
    if (data.result === "badge") {
      showBanner("unknown", "Benutzer-Ausweise braucht man am PC nicht – Name im Admin-Bereich unter „Eintragen als“ wählen");
    }
    poll(true);
  } catch (err) {
    showBanner("unknown", "Server nicht erreichbar – Scan nicht gespeichert: " + code);
    beep([220, 180], 0.25);
  }
}

// ---------- Ton ----------
// Rechteck-Pieptöne über WebAudio, keine Audiodateien nötig.
// freqs: Liste von Frequenzen (Hz), nacheinander gespielt; dur: Dauer je Ton (s).
// Hinweis: Chromium erlaubt Ton erst nach einer Nutzeraktion – im Kiosk wird
// das per Startparameter --autoplay-policy=no-user-gesture-required erlaubt.
let audio = null;
function beep(freqs, dur) {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    let t = audio.currentTime;
    for (const f of freqs) {
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = f; o.type = "square"; g.gain.value = 0.08;
      o.connect(g); g.connect(audio.destination);
      o.start(t); o.stop(t + dur); t += dur + 0.03;
    }
  } catch (_) { /* kein Audio vorhanden – kein Problem */ }
}

// ---------- Darstellung ----------
// HTML-Sonderzeichen entschärfen (Artikelnamen kommen von außen!)
function esc(s) {
  return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
// Kleine Etiketten hinter dem Namen je Status (Status "ok" hat keins).
// Statuswerte siehe app/store.py.
const TAGS = { unknown: "UNBEKANNT", offline: "easyjob offline", pending: "lädt …", cached: "aus Cache" };

/**
 * Komplette Anzeige aus dem Server-Zustand (/api/state) neu aufbauen:
 * Titel, Zähler, Status-LED, Fußzeile und die Tabelle.
 */
function render(state) {
  $("title").textContent = state.title;
  document.title = state.title;
  $("count").textContent = state.count;
  lastState = state;
  // Mauszeiger je nach Admin-Einstellung zeigen/ausblenden (CSS-Klasse, wirkt sofort)
  document.body.classList.toggle("hide-cursor", state.show_cursor === false);
  // Kantenlänge des QR-Codes in der Zeile (Admin-Einstellung, in cm)
  if (state.qr_size_cm) document.documentElement.style.setProperty("--qr-size", state.qr_size_cm + "cm");
  // Status-LED oben rechts: CSS-Klasse "ej online|offline|unbekannt|nicht-konfiguriert"
  // bestimmt die Farbe (siehe style.css).
  const ej = $("ej");
  const EJ_TEXT = { online: "easyjob verbunden", offline: "easyjob offline",
                    unbekannt: "easyjob wird geprüft …", "nicht konfiguriert": "easyjob nicht eingerichtet" };
  $("ejText").textContent = EJ_TEXT[state.easyjob] || "easyjob " + state.easyjob;
  ej.className = "ej " + state.easyjob.replace(/ /g, "-");
  renderFooter(state);
  // Scanner-Einstellungen vom Server übernehmen
  // Auf einem PC (edit "web"/"login") sitzt der Scanner nicht – Tastatur dort nie als Scanner lesen
  editMode = state.edit || "pi";
  browserScanner = state.browser_scanner && editMode === "pi";
  if (state.scan_end_timeout_ms !== undefined) endTimeoutMs = state.scan_end_timeout_ms;
  if (state.scan_max_gap_ms !== undefined) maxGapMs = state.scan_max_gap_ms;

  // Benutzer-Funktion: Spalte "Benutzer" und Anmeldefeld nur, wenn in Gebrauch
  $("tbl").classList.toggle("with-user", !!state.users_active);
  renderUser(state);
  if (bannerIdle) setIdleBanner();

  // Tabelle: neueste Scans oben (Sortierung macht der Server)
  const tbody = $("list");
  const fresh = new Set(state.items.map((i) => i.barcode));
  if (openCode && !fresh.has(openCode)) closeQr(false);   // Artikel ist nicht mehr da
  tbody.innerHTML = state.items.map((it) => {
    const isNew = version >= 0 && !knownCodes.has(it.barcode);
    const name = it.name || (it.status === "unknown" ? "Unbekannter Barcode" : "Artikelname wird geladen …");
    const tag = TAGS[it.status] ? `<span class="tag ${it.status}">${TAGS[it.status]}</span>` : "";
    const note = it.note ? `<div class="note">${esc(it.note)}</div>` : "";   // Notiz unter dem Namen
    // aufgeklappte Zeile: QR-Code rechts im Barcode-Feld, darunter eine Zeile mit dem Notizfeld
    const open = it.barcode === openCode && qrUrl;
    const qrImg = open ? `<img class="rowqr" src="${qrUrl}" alt="QR-Code">` : "";
    const detail = open ? `<tr class="detail"><td colspan="5">${noteEditor(it)}</td></tr>` : "";
    // data-code: Barcode für das Antippen (openQr)
    return `<tr class="${isNew ? "new " : ""}${open ? "open " : ""}${it.status}" data-code="${esc(it.barcode)}">
      <td class="time">${fmtWhen(it.scanned_at)}</td>
      <td class="name">${esc(name)}${tag}${note}</td>
      <td class="qty${it.qty > 1 ? " many" : ""}">${it.qty}</td>
      <td class="user">${esc(it.user)}</td>
      <td class="code"><div class="codecell"><span>${esc(it.barcode)}</span>${qrImg}</div></td></tr>${detail}`;
  }).join("");
  knownCodes = fresh;
  $("empty").style.display = state.items.length ? "none" : "block";
}

// Wochentage für die Datumsanzeige
const WD = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
const two = (n) => String(n).padStart(2, "0");

/** "2026-12-10 08:14:33" -> "Do 10.12. 08:14" (Datum etwas kleiner). */
function fmtWhen(ts) {
  const [d, t] = String(ts).split(" ");
  const [y, m, day] = (d || "").split("-").map(Number);
  if (!y || !t) return esc(ts);
  const wd = WD[new Date(y, m - 1, day).getDay()];
  return `<span class="date">${wd} ${two(day)}.${two(m)}.</span> ${esc(t.slice(0, 5))}`;
}

// ---------- Benutzer (Anzeige oben rechts) ----------
// userDeadline: Zeitpunkt (Date.now()) der automatischen Abmeldung, aus
// state.user.remaining_s bei jedem Abruf neu gesetzt; tickUser() zählt herunter.
let userDeadline = 0;

/** Kopfzeilen-Feld: Name + "noch m:ss" bis zur Abmeldung / "Nicht angemeldet" / ausgeblendet. */
function renderUser(state) {
  const el = $("user");
  if (!state.users_active) { el.hidden = true; return; }
  el.hidden = false;
  if (state.user) {
    el.className = "userbox";
    $("userName").textContent = state.user.name;
    userDeadline = Date.now() + state.user.remaining_s * 1000;
    tickUser();
  } else {
    userDeadline = 0;
    el.className = "userbox " + (state.require_user ? "none" : "optional");
    $("userName").textContent = state.require_user ? "Nicht angemeldet" : "Kein Benutzer angemeldet";
  }
}

/** Restzeit bis zur automatischen Abmeldung jede Sekunde aktualisieren. */
function tickUser() {
  if (!userDeadline) return;
  const left = Math.max(0, Math.round((userDeadline - Date.now()) / 1000));
  $("userLeft").textContent = `noch ${Math.floor(left / 60)}:${two(left % 60)}`;
}

// "Abmelden" antippen: Benutzer sofort abmelden (nur am Pi selbst erlaubt)
$("userLogout").addEventListener("click", async () => {
  try {
    const r = await fetch("/api/user/logout", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (r.status === 403) showBanner("unknown", "Abmelden geht nur direkt am Pi – hier nur Anzeige");
    poll(true);
  } catch (_) { /* Dienst nicht erreichbar, nächster Abruf zeigt es */ }
});

/** Fußzeile: aktuelle IP-Adressen des Pi, Admin-Link, Freigabe, Hostname. */
function renderFooter(state) {
  const ips = state.ips || [];
  const port = state.port && state.port !== 80 ? ":" + state.port : "";
  const ipText = ips.length
    ? ips.map((i) => `<b>${esc(i.ip)}</b>${i.iface ? " (" + esc(i.iface) + ")" : ""}`).join(" · ")
    : "<b>keine Netzwerkverbindung</b>";
  const main = ips.length ? ips[0].ip : state.hostname;
  $("footer").innerHTML =
    `<span>IP: ${ipText}</span>` +
    `<span>Admin: <b>http://${esc(main)}${port}/admin</b></span>` +
    `<span>Freigabe: <b>\\\\${esc(main)}\\quickscan</b></span>` +
    `<span>Name: <b>${esc(state.hostname)}</b></span>`;
}

/**
 * Großes Banner unter der Kopfzeile setzen; nach 4 s zurück in den Ruhezustand.
 * cls: added | removed | unknown | cleared | login | logout  (Farben in style.css)
 */
let bannerIdle = true;   // true = Banner zeigt den Ruhetext (setIdleBanner)
function showBanner(cls, text) {
  const b = $("banner");
  b.className = "banner " + cls;
  b.textContent = text;
  bannerIdle = false;
  clearTimeout(bannerTimer);
  bannerTimer = setTimeout(() => { bannerIdle = true; setIdleBanner(); }, 4000);
}

/**
 * Ruhetext des Banners, abhängig von der Benutzer-Anmeldung:
 * keine Benutzer angelegt -> "Bereit …"; Anmeldung Pflicht und niemand
 * angemeldet -> gelb "Bitte zuerst Benutzer-Ausweis scannen".
 */
function setIdleBanner() {
  const st = lastState || {};
  let cls = "idle", text = "Bereit – Artikel scannen (1× scannen = rein, 2× scannen = raus)";
  if (st.users_active && st.user) {
    text = `${st.user.name}: Artikel scannen (1× = rein, 2× = raus) · Ausweis erneut scannen = abmelden`;
  } else if (st.users_active && st.require_user) {
    cls = "need"; text = "Bitte zuerst Benutzer-Ausweis scannen, dann die Artikel";
  } else if (st.users_active) {
    text = "Bereit – Artikel scannen (vorher optional Benutzer-Ausweis scannen)";
  }
  const b = $("banner");
  if (b.textContent !== text) b.textContent = text;
  b.className = "banner " + cls;
}

let lastEv = null; // {id, status, name} des zuletzt angezeigten Ereignisses

/**
 * Letztes Ereignis des Servers (state.last_event) als Banner + Ton melden.
 * Jedes Ereignis hat eine fortlaufende id; gemeldet wird nur, was neu ist.
 * Sonderfall: Kommt der Artikelname erst nach dem Scan aus easyjob
 * (gleiche id, Name neu), wird nur der Banner-Text aktualisiert – ohne
 * zweiten Piepton.
 * @param {boolean} firstLoad beim allerersten Laden nichts melden
 */
function handleEvent(ev, firstLoad) {
  if (!ev) return;
  const prev = lastEv;
  lastEv = { id: ev.id, status: ev.status, name: ev.name };
  if (firstLoad) return;
  const label = (ev.name || ev.barcode) + (ev.user ? "  ·  " + ev.user : "");
  const isNew = !prev || prev.id !== ev.id;

  if (isNew && !OSK.isOpen()) {   // (während auf der Tastatur getippt wird, bleibt alles stehen)
    closeQr(false);            // neuer Scan: QR-Code zuklappen (render() folgt direkt)
    $("main").scrollTop = 0;   // und nach oben, dort steht der neue Eintrag
  }

  if (ev.type === "added") {
    if (ev.status === "unknown" && (isNew || prev.status !== "unknown")) {
      showBanner("unknown", "＋ Unbekannter Barcode: " + ev.barcode);
      beep([330, 260], 0.18);
    } else if (isNew) {
      showBanner("added", "＋ REIN: " + label);
      beep([880], 0.12);
    } else if (ev.name && ev.name !== prev.name && $("banner").classList.contains("added")) {
      $("banner").textContent = "＋ REIN: " + label; // Name kam nachträglich aus easyjob
    }
  } else if (isNew && ev.type === "removed") {
    showBanner("removed", "－ RAUS: " + label);
    beep([660, 440], 0.1);
  } else if (isNew && ev.type === "cleared") {
    showBanner("cleared", "Liste geleert und archiviert" + (ev.name ? " (" + ev.name + ")" : ""));
    beep([523, 659, 784], 0.1);
  } else if (isNew && ev.type === "login") {
    showBanner("login", "Angemeldet: " + ev.user);
    beep([660, 880], 0.08);
  } else if (isNew && ev.type === "logout") {
    showBanner("logout", "Abgemeldet: " + ev.user);
    beep([880, 660], 0.08);
  } else if (isNew && ev.type === "timeout") {
    showBanner("logout", ev.user + " wurde automatisch abgemeldet");
    beep([440], 0.12);
  } else if (isNew && ev.type === "need_user") {
    showBanner("unknown", "Nicht angemeldet – bitte zuerst Benutzer-Ausweis scannen (" + ev.barcode + " nicht gebucht)");
    beep([330, 260, 200], 0.15);
  }
}

// ---------- QR-Code in der Zeile (Touchscreen oder Maus) ----------
// Antippen einer Zeile -> QR-Code mit dem Barcode erscheint rechts im Feld
// "Barcode" dieser Zeile (Kantenlänge: Admin-Einstellung, Standard 5 cm), z. B.
// um ihn mit einem Handscanner oder Handy abzuscannen. Der QR-Code wird auf dem
// Pi erzeugt (app/qr.py), es wird kein Internet gebraucht.
// Zuklappen: dieselbe Zeile erneut antippen, Escape, nach QR_SECONDS oder beim
// nächsten Scan. Es ist immer höchstens eine Zeile aufgeklappt.
const QR_SECONDS = 30;
let openCode = null;    // Barcode der aufgeklappten Zeile
let qrUrl = null;       // geladenes SVG als blob:-Adresse (kein Neuladen bei jedem render())
let qrTimer = null;
let lastState = null;   // letzter Zustand, um nach Auf-/Zuklappen neu zu zeichnen

async function openQr(code) {
  closeQr(false);
  openCode = code;
  try {
    const r = await fetch("/api/qr.svg?code=" + encodeURIComponent(code), { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const blob = await r.blob();
    if (openCode !== code) return;   // inzwischen etwas anderes angetippt
    qrUrl = URL.createObjectURL(blob);
  } catch (_) {
    openCode = null;
    return;
  }
  restartQrTimer();
  if (lastState) render(lastState);
  const row = document.querySelector("#list tr.detail");   // aufgeklappte Zeile + Notizfeld ganz sichtbar
  if (row) row.scrollIntoView({ block: "nearest" });
}

function restartQrTimer() {
  clearTimeout(qrTimer);
  qrTimer = setTimeout(() => closeQr(), QR_SECONDS * 1000);
}

/** QR-Code zuklappen. redraw=false, wenn ohnehin gleich render() folgt. */
function closeQr(redraw = true) {
  clearTimeout(qrTimer);
  if (noteEditing || qtyEditing) { noteEditing = qtyEditing = false; OSK.close(); }   // Entwurf verwerfen
  if (qrUrl) URL.revokeObjectURL(qrUrl);
  const wasOpen = openCode !== null;
  openCode = null;
  qrUrl = null;
  if (redraw && wasOpen && lastState) render(lastState);
}

// Antippen am Touchscreen und Mausklick kommen beide als "click" an. Der
// Listener hängt an <tbody>, weil render() die Zeilen bei jeder Änderung neu erzeugt.
$("list").addEventListener("click", (e) => {
  if (e.target.closest("#noteField")) { startNoteEdit(); return; }
  if (e.target.closest("#noteDel")) { saveNote(""); return; }
  if (e.target.closest("#qtyMinus")) { changeQty({ delta: -1 }); return; }
  if (e.target.closest("#qtyPlus")) { changeQty({ delta: 1 }); return; }
  if (e.target.closest("#qtyVal")) { startQtyEdit(); return; }
  const tr = e.target.closest("tr[data-code]");
  if (!tr) return;               // z. B. Klick in die Notiz-Zeile neben das Feld
  if (tr.dataset.code === openCode) closeQr();
  else openQr(tr.dataset.code);
});

// ---------- Notiz zu einem Artikel (Bildschirmtastatur) ----------
// Die Notiz gehört zum Listeneintrag (Server: items.note, CSV-Spalte "Notiz").
// noteEditing: Tastatur bearbeitet gerade die Notiz der aufgeklappten Zeile;
// noteDraft: der getippte, noch nicht gespeicherte Text. render() baut das
// Feld aus noteDraft neu auf, deshalb geht beim Neuzeichnen nichts verloren.
let noteEditing = false, noteDraft = "";

/** Text für ein Eingabefeld der Anzeige: Inhalt + blinkender Strich oder Platzhalter. */
function fieldHtml(text, editing, placeholder) {
  if (!text && !editing) return `<span class="ph">${esc(placeholder)}</span>`;
  return esc(text) + (editing ? '<span class="caret"></span>' : "");
}

/** Zeile unter dem aufgeklappten Artikel: Stückzahl mit − / + und Notizfeld. */
function noteEditor(it) {
  const val = noteEditing ? noteDraft : it.note;
  const del = !noteEditing && it.note ? '<button type="button" class="notedel" id="noteDel">Notiz löschen</button>' : "";
  return `<div class="notebox${noteEditing ? " editing" : ""}">${qtyEditor(it)}<span class="notelbl">Notiz</span>
    <div class="notefield" id="noteField">${fieldHtml(val, noteEditing, "Hier tippen, um eine Notiz zu schreiben")}</div>${del}</div>`;
}

/** Stückzahl der aufgeklappten Zeile: − Zahl +  (Zahl antippen = eintippen).
 *  Gesperrt (blass) bei Anmeldepflicht ohne Anmeldung – Antippen zeigt den Hinweis. */
function qtyEditor(it) {
  const val = qtyEditing ? fieldHtml(qtyDraft, true, "") : String(it.qty);
  return `<span class="notelbl">Stück</span><div class="qtyctl${qtyEditing ? " editing" : ""}${qtyLocked() ? " locked" : ""}">
    <button type="button" class="qbtn" id="qtyMinus" aria-label="weniger"${it.qty <= 1 && !qtyEditing ? " disabled" : ""}>−</button>
    <div class="qtyval" id="qtyVal">${val}</div>
    <button type="button" class="qbtn" id="qtyPlus" aria-label="mehr">+</button></div>`;
}

function currentItem() {
  return lastState && lastState.items.find((i) => i.barcode === openCode);
}

/** Notizfeld angetippt: Tastatur öffnen (Zeile bleibt offen, solange getippt wird). */
function startNoteEdit() {
  const it = currentItem();
  if (!it || noteEditing) return;
  if (editMode === "login") { showLoginHint(); return; }
  qtyEditing = false;
  noteEditing = true;
  noteDraft = it.note || "";
  clearTimeout(qrTimer);
  OSK.open({
    value: noteDraft, maxLength: 200, enterLabel: "Speichern", physical: editMode === "web",
    onChange: (t) => {
      noteDraft = t;
      const f = $("noteField");
      if (f) f.innerHTML = fieldHtml(t, true, "");
    },
    onEnter: (t) => saveNote(t),
    onCancel: () => { noteEditing = false; restartQrTimer(); render(lastState); },
  });
  render(lastState);
  // Feld über der Tastatur sichtbar machen (die Liste wird dafür kürzer, siehe style.css)
  requestAnimationFrame(() => {
    const row = document.querySelector("#list tr.detail");
    if (row) row.scrollIntoView({ block: "nearest" });
  });
}

/** Notiz speichern (leer = löschen) – POST /api/note (am Pi oder PC mit Admin-Anmeldung). */
async function saveNote(text) {
  const code = openCode;
  noteEditing = false;
  OSK.close();
  if (!code) return;
  try {
    const body = { barcode: code, note: text };
    if (editMode === "web") body.user_id = webUser().id;
    const r = await fetch("/api/note", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (webError(r, data, "Notizen gehen nur direkt am Pi – hier nur Anzeige")) { /* Meldung kommt aus webError */ }
    else if (!r.ok) showBanner("unknown", "Notiz nicht gespeichert: Artikel ist nicht mehr auf der Liste");
  } catch (_) {
    showBanner("unknown", "Server nicht erreichbar – Notiz nicht gespeichert");
  }
  restartQrTimer();
  poll(true);
}

// ---------- Stückzahl (− / + in der aufgeklappten Zeile) ----------
// − und + ändern sofort um 1 (Server begrenzt auf 1 … 9999, Minus bei 1 tut
// nichts – ausgetragen wird per Scan). Zahl antippen: Tastatur zum Eintippen,
// qtyDraft hält die getippten Ziffern (andere Zeichen werden ignoriert).
let qtyEditing = false, qtyDraft = "";

/** Stückzahl ändern nur angemeldet: am Pi bei Anmeldepflicht ohne angemeldeten
 *  Benutzer gesperrt (vom PC zählt die Admin-Anmeldung, das prüft der Server). */
function qtyLocked() {
  return editMode === "pi" && !!lastState && lastState.require_user && !lastState.user;
}
function qtyNeedLogin() {
  showBanner("unknown", "Stückzahl ändern: bitte zuerst Benutzer-Ausweis scannen");
  beep([330, 260, 200], 0.15);
}

/** POST /api/qty mit {delta} oder {qty}; danach Liste neu laden. */
async function changeQty(change) {
  const code = openCode;
  if (!code) return;
  if (editMode === "login") { showLoginHint(); return; }
  if (qtyLocked()) { qtyNeedLogin(); restartQrTimer(); return; }
  if (qtyEditing) { qtyEditing = false; OSK.close(); }
  restartQrTimer();
  try {
    const body = { barcode: code, ...change };
    if (editMode === "web") body.user_id = webUser().id;
    const r = await fetch("/api/qty", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (r.status === 403 && data.need_user) qtyNeedLogin();   // inzwischen abgemeldet
    else if (webError(r, data, "Stückzahl ändern geht nur direkt am Pi – hier nur Anzeige")) { /* Meldung steht */ }
    else if (r.status === 404) showBanner("unknown", "Stückzahl nicht gespeichert: Artikel ist nicht mehr auf der Liste");
  } catch (_) {
    showBanner("unknown", "Server nicht erreichbar – Stückzahl nicht gespeichert");
  }
  poll(true);
}

/** Zahl angetippt: Bildschirmtastatur öffnen und die Stückzahl eintippen lassen. */
function startQtyEdit() {
  const it = currentItem();
  if (!it || qtyEditing) return;
  if (editMode === "login") { showLoginHint(); return; }
  if (qtyLocked()) { qtyNeedLogin(); restartQrTimer(); return; }
  noteEditing = false;
  qtyEditing = true;
  qtyDraft = "";
  clearTimeout(qrTimer);
  OSK.open({
    value: "", maxLength: 6, enterLabel: "Übernehmen", physical: editMode === "web",
    onChange: (t) => {
      qtyDraft = t.replace(/\D/g, "").slice(0, 4);
      const f = $("qtyVal");
      if (f) f.innerHTML = fieldHtml(qtyDraft, true, "");
    },
    onEnter: () => {
      qtyEditing = false;
      const n = parseInt(qtyDraft, 10);
      if (n > 0) changeQty({ qty: n });
      else { restartQrTimer(); render(lastState); }
    },
    onCancel: () => { qtyEditing = false; restartQrTimer(); render(lastState); },
  });
  render(lastState);
  requestAnimationFrame(() => {
    const row = document.querySelector("#list tr.detail");
    if (row) row.scrollIntoView({ block: "nearest" });
  });
}

// ---------- Barcode von Hand eingeben (Button oben rechts) ----------
// Öffnet ein Feld mit der Bildschirmtastatur. "Übernehmen" schickt den Code
// über sendScan() – also genau wie ein Scan (rein/raus, Benutzer-Anmeldung).
// Im Webinterface (PC) tippt die echte Tastatur mit; gespeichert wird unter webUser().
function openManual() {
  if (editMode === "login") { showLoginHint(); return; }
  closeQr();
  setManualMode(false);
  $("manualHint").textContent = "„Übernehmen“ verarbeitet den Code wie einen Scan (1× = rein, 2× = raus)." +
    (editMode === "web" ? ` Eingetragen als „${webUser().name}“ (Auswahl im Admin-Bereich unter „Liste“).` : "");
  $("manual").hidden = false;
  OSK.open({
    value: "", maxLength: 100, enterLabel: "Übernehmen", physical: editMode === "web",
    onChange: (t) => { $("manualField").innerHTML = fieldHtml(t, true, ""); },
    onEnter: (t) => { closeManual(); const code = t.trim(); if (code) sendScan(code); },
    onCancel: () => closeManual(),
  });
}

/**
 * Liste läuft auf einem PC ohne Admin-Anmeldung: statt der Tastatur erklärt
 * das Fenster, dass Eingaben vom PC eine Anmeldung im Admin-Bereich brauchen.
 */
function showLoginHint() {
  if (noteEditing || qtyEditing) { noteEditing = qtyEditing = false; OSK.close(); }
  closeQr();
  setManualMode(true);
  $("manualHint").textContent = "Barcode von Hand und Notizen gehen von einem anderen Rechner aus nur, " +
    "wenn dieser Browser im Admin-Bereich angemeldet ist. Danach funktionieren sie hier in der Liste " +
    "und im Admin-Bereich unter „Liste“.";
  $("manual").hidden = false;
}

/** Fenster umschalten: Eingabefeld (false) oder Anmelde-Hinweis mit Knöpfen (true). */
function setManualMode(login) {
  $("manualTitle").textContent = login ? "Eingabe am PC nur mit Admin-Anmeldung" : "Barcode von Hand eingeben";
  $("manualField").hidden = login;
  $("manualField").innerHTML = "";
  $("manualBtns").hidden = !login;
}

function closeManual() {
  if ($("manual").hidden) return;
  $("manual").hidden = true;
  OSK.close();
}

$("manualBtn").addEventListener("click", openManual);
$("manualClose").addEventListener("click", closeManual);
// Tippen neben das Fenster (auf den abgedunkelten Hintergrund) = Abbrechen
$("manual").addEventListener("click", (e) => { if (e.target.id === "manual") closeManual(); });
// Langes Drücken am Touchscreen soll kein Kontextmenü öffnen
document.addEventListener("contextmenu", (e) => e.preventDefault());

// ---------- Display-Standby und Zurückscrollen ----------
// Nach standbyMin Minuten ohne Aktivität wird #standby (schwarze Fläche über
// allem) eingeblendet. Aktivität = Scan (state.activity ändert sich), Berührung,
// Mausklick/-bewegung, Taste, Mausrad. Die weckende Berührung wird verschluckt,
// damit sie nicht gleichzeitig einen QR-Code öffnet oder "Abmelden" drückt.
let standbyMin = 10;          // aus state.standby_min (Admin-Bereich), 0 = nie
let lastActive = Date.now();  // letzte Aktivität (ms)
let lastActivity = null;      // letzter Scan-Zähler des Servers
let inStandby = false;
let swallowUntil = 0;         // Klicks bis zu diesem Zeitpunkt ignorieren (nach dem Aufwecken)
let mouseX = -1, mouseY = -1;
const SCROLL_BACK_S = 60;     // so lange nach der letzten Berührung zurück nach oben scrollen

function wake() {
  lastActive = Date.now();
  if (!inStandby) return;
  inStandby = false;
  $("standby").hidden = true;
  swallowUntil = Date.now() + 700;
}

function enterStandby() {
  inStandby = true;
  closeManual();
  closeQr();
  $("main").scrollTop = 0;
  $("standby").hidden = false;
}

// Berührung/Klick: im Standby nur aufwecken (capture = vor allen anderen Listenern)
window.addEventListener("pointerdown", (e) => {
  if (inStandby) { e.preventDefault(); e.stopPropagation(); wake(); return; }
  lastActive = Date.now();
}, true);
window.addEventListener("click", (e) => {
  if (Date.now() < swallowUntil) { e.preventDefault(); e.stopPropagation(); }
}, true);
window.addEventListener("keydown", wake, true);      // Tastatur / Scanner im Browser-Modus
window.addEventListener("wheel", wake, { capture: true, passive: true });
window.addEventListener("mousemove", (e) => {        // kleine Zitterbewegungen zählen nicht
  if (Math.abs(e.screenX - mouseX) + Math.abs(e.screenY - mouseY) > 12) {
    if (mouseX >= 0) wake();
    mouseX = e.screenX; mouseY = e.screenY;
  }
}, true);

/** Jede Sekunde: Standby prüfen, nach Inaktivität wieder nach oben scrollen. */
function tickIdle() {
  const idle = Date.now() - lastActive;
  if (!inStandby && standbyMin > 0 && idle > standbyMin * 60000) enterStandby();
  const main = $("main");
  if (idle > SCROLL_BACK_S * 1000 && main.scrollTop > 0 && !openCode) {
    main.scrollTo({ top: 0, behavior: "smooth" });
  }
}

/**
 * Zustand vom Server holen und nur bei Änderungen neu zeichnen.
 * Der Vergleichsschlüssel enthält Listen-Version, easyjob-Status, IPs und
 * das letzte Ereignis – so wird auch neu gezeichnet, wenn sich nur die LED
 * oder eine IP ändert (früher ein Fehler: LED blieb stehen).
 * @param {boolean} force immer neu zeichnen (z. B. direkt nach einem Scan)
 */
let lastKey = null;
async function poll(force) {
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    const state = await r.json();
    const ev = state.last_event;
    // Gescannt (auch wenn nichts gebucht wurde)? -> Display aufwecken
    if (lastActivity !== null && state.activity !== lastActivity) wake();
    lastActivity = state.activity;
    if (state.standby_min !== undefined) standbyMin = state.standby_min;
    const key = state.version + "|" + state.easyjob + "|" + JSON.stringify(state.ips) + "|" +
      (ev ? ev.id + "|" + ev.status + "|" + ev.name : "") + "|" +
      (state.user ? state.user.name : "") + "|" + state.require_user + "|" + state.users_active;
    if (!force && key === lastKey && state.user) {
      renderUser(state);         // nur Restzeit nachführen (Scan verlängert die Anmeldung)
    }
    if (force || key !== lastKey) {
      handleEvent(ev, version < 0);
      render(state);
      version = state.version;
      lastKey = key;
    }
  } catch (_) {
    // Dienst selbst nicht erreichbar (z. B. Neustart nach Update)
    $("ejText").textContent = "Quickscan-Dienst offline";
    $("ej").className = "ej server-offline";
  }
}

// Start: alle 700 ms abfragen; jede Sekunde Datum/Uhr, Restzeit und Standby.
setInterval(() => poll(false), 700);
setInterval(() => {
  const d = new Date();
  $("clockDate").textContent = `${WD[d.getDay()]} ${two(d.getDate())}.${two(d.getMonth() + 1)}.${d.getFullYear()}`;
  $("clockTime").textContent = `${two(d.getHours())}:${two(d.getMinutes())}`;
  tickUser();
  tickIdle();
}, 1000);
poll(true);
