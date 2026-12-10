"use strict";
/* =========================================================================
 * Quickscan – Anzeige (läuft im Vollbild-Chromium am Pi, Seite "/")
 * =========================================================================
 *
 * Aufgaben dieser Datei:
 *   1. Liste anzeigen: fragt alle 700 ms GET /api/state ab und zeichnet die
 *      Tabelle neu, wenn sich etwas geändert hat (render()).
 *   2. Rückmeldung geben: großes Banner + Piepton bei REIN / RAUS /
 *      UNBEKANNT / GELEERT (handleEvent()).
 *   3. Fußzeile: IP-Adressen, Admin-Adresse, Freigabe-Pfad (renderFooter()).
 *   4. Touchscreen oder Maus: Antippen/Anklicken eines Artikels zeigt dessen
 *      Barcode als QR-Code rechts im Feld "Barcode" derselben Zeile (openQr();
 *      Bild kommt als SVG von GET /api/qr.svg?code=…, Größe aus dem Admin-Bereich).
 *   5. Nur im Scanner-Modus "browser": Tastatureingaben des Scanners auf der
 *      ganzen Seite einsammeln und an POST /api/scan schicken.
 *      Im Standardmodus "evdev" liest der Dienst den Scanner selbst; dann
 *      meldet /api/state browser_scanner=false und diese Datei ignoriert
 *      Tastendrücke komplett (sonst würde doppelt gebucht).
 *
 * Wichtig: Die Logik "1× rein, 2× raus" steckt NICHT hier, sondern im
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
  if (e.key === "Escape") { closeQr(); return; }  // QR-Code per Tastatur schließen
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

/**
 * Barcode an den Server schicken (POST /api/scan). Der Server entscheidet,
 * ob er rein- oder rausgeht. 403 = Seite läuft nicht am Pi selbst (Scannen
 * von fremden Rechnern ist gesperrt, siehe ALLOW_REMOTE_SCAN).
 */
async function sendScan(code) {
  try {
    const r = await fetch("/api/scan", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ barcode: code }),
    });
    if (r.status === 403) {
      showBanner("unknown", "Scannen geht nur direkt am Pi – hier nur Anzeige");
      return;
    }
    await r.json();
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
  browserScanner = state.browser_scanner;
  if (state.scan_end_timeout_ms !== undefined) endTimeoutMs = state.scan_end_timeout_ms;
  if (state.scan_max_gap_ms !== undefined) maxGapMs = state.scan_max_gap_ms;

  // Tabelle: neueste Scans oben (Sortierung macht der Server)
  const tbody = $("list");
  const fresh = new Set(state.items.map((i) => i.barcode));
  if (openCode && !fresh.has(openCode)) closeQr(false);   // Artikel ist nicht mehr da
  tbody.innerHTML = state.items.map((it) => {
    const isNew = version >= 0 && !knownCodes.has(it.barcode);
    const name = it.name || (it.status === "unknown" ? "Unbekannter Barcode" : "Artikelname wird geladen …");
    const tag = TAGS[it.status] ? `<span class="tag ${it.status}">${TAGS[it.status]}</span>` : "";
    // aufgeklappte Zeile: QR-Code rechts im Barcode-Feld
    const open = it.barcode === openCode && qrUrl;
    const qrImg = open ? `<img class="rowqr" src="${qrUrl}" alt="QR-Code">` : "";
    // data-code: Barcode für das Antippen (openQr)
    return `<tr class="${isNew ? "new " : ""}${open ? "open " : ""}${it.status}" data-code="${esc(it.barcode)}">
      <td class="time">${esc(it.scanned_at.slice(11, 16))}</td>
      <td class="name">${esc(name)}${tag}</td>
      <td class="code"><div class="codecell"><span>${esc(it.barcode)}</span>${qrImg}</div></td></tr>`;
  }).join("");
  knownCodes = fresh;
  $("empty").style.display = state.items.length ? "none" : "block";
  trimToScreen(tbody, state.items.length);
}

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
 * Die Anzeige scrollt nicht (Kiosk). Passen nicht alle Zeilen auf den
 * Bildschirm, werden die ältesten entfernt und durch eine Zeile
 * "… und N weitere" ersetzt. Die vollständige Liste steht in der CSV.
 * Die aufgeklappte Zeile mit QR-Code bleibt dabei immer stehen.
 */
function trimToScreen(tbody, total) {
  const main = document.querySelector("main");
  let hidden = 0;
  const lastRemovable = () => {   // unterste Zeile, die nicht aufgeklappt ist
    for (let i = tbody.rows.length - 1; i >= 0; i--) {
      if (!tbody.rows[i].classList.contains("open")) return i;
    }
    return -1;
  };
  while (tbody.rows.length > 1 && main.scrollHeight > main.clientHeight) {
    const i = lastRemovable();
    if (i < 0) break;
    tbody.deleteRow(i); hidden++;
  }
  if (hidden) {
    const i = lastRemovable();   // Platz für die Zeile "… und N weitere"
    if (i >= 0) { tbody.deleteRow(i); hidden++; }
    const tr = tbody.insertRow(); tr.id = "more";
    tr.innerHTML = `<td colspan="3">… und ${hidden} weitere (vollständig in der Datei auf der Freigabe)</td>`;
  }
}

/**
 * Großes Banner unter der Kopfzeile setzen; nach 4 s zurück auf "Bereit".
 * cls: added | removed | unknown | cleared  (Farben in style.css)
 */
function showBanner(cls, text) {
  const b = $("banner");
  b.className = "banner " + cls;
  b.textContent = text;
  clearTimeout(bannerTimer);
  bannerTimer = setTimeout(() => {
    b.className = "banner idle";
    b.textContent = "Bereit – Artikel scannen (1× scannen = rein, 2× scannen = raus)";
  }, 4000);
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
  const label = ev.name || ev.barcode;
  const isNew = !prev || prev.id !== ev.id;

  if (isNew) closeQr(false);   // neuer Scan: QR-Code zuklappen (render() folgt direkt)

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
  qrTimer = setTimeout(() => closeQr(), QR_SECONDS * 1000);
  if (lastState) render(lastState);
}

/** QR-Code zuklappen. redraw=false, wenn ohnehin gleich render() folgt. */
function closeQr(redraw = true) {
  clearTimeout(qrTimer);
  if (qrUrl) URL.revokeObjectURL(qrUrl);
  const wasOpen = openCode !== null;
  openCode = null;
  qrUrl = null;
  if (redraw && wasOpen && lastState) render(lastState);
}

// Antippen am Touchscreen und Mausklick kommen beide als "click" an. Der
// Listener hängt an <tbody>, weil render() die Zeilen bei jeder Änderung neu erzeugt.
$("list").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-code]");
  if (!tr) return;
  if (tr.dataset.code === openCode) closeQr();
  else openQr(tr.dataset.code);
});
// Langes Drücken am Touchscreen soll kein Kontextmenü öffnen
document.addEventListener("contextmenu", (e) => e.preventDefault());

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
    const key = state.version + "|" + state.easyjob + "|" + JSON.stringify(state.ips) + "|" +
      (ev ? ev.id + "|" + ev.status + "|" + ev.name : "");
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

// Start: alle 700 ms abfragen, Uhr jede Sekunde aktualisieren.
setInterval(() => poll(false), 700);
setInterval(() => {
  $("clock").textContent = new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
}, 1000);
poll(true);
