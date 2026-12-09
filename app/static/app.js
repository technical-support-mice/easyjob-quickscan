"use strict";
// Quickscan display. The USB scanner types like a keyboard and ends each
// code with Enter. We collect keystrokes on the whole page (no input field
// needed) and send the code to the server, which toggles it on the list.

const $ = (id) => document.getElementById(id);
let version = -1, knownCodes = new Set(), browserScanner = true;
let buf = "", bufTimer = null, bannerTimer = null;

// ---------- scanner input ----------
// Codes end with Enter/Tab, or (scanners without Enter suffix) after a short
// pause if they were typed at scanner speed.
let keyTimes = [], endTimeoutMs = 150, maxGapMs = 60;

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

document.addEventListener("keydown", (e) => {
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

// ---------- sound ----------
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
  } catch (_) { /* no audio – fine */ }
}

// ---------- rendering ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
const TAGS = { unknown: "UNBEKANNT", offline: "easyjob offline", pending: "lädt …", cached: "aus Cache" };

function render(state) {
  $("title").textContent = state.title;
  document.title = state.title;
  $("count").textContent = state.count;
  const ej = $("ej");
  const EJ_TEXT = { online: "easyjob verbunden", offline: "easyjob offline",
                    unbekannt: "easyjob wird geprüft …", "nicht konfiguriert": "easyjob nicht eingerichtet" };
  $("ejText").textContent = EJ_TEXT[state.easyjob] || "easyjob " + state.easyjob;
  ej.className = "ej " + state.easyjob.replace(/ /g, "-");
  renderFooter(state);
  browserScanner = state.browser_scanner;
  if (state.scan_end_timeout_ms !== undefined) endTimeoutMs = state.scan_end_timeout_ms;
  if (state.scan_max_gap_ms !== undefined) maxGapMs = state.scan_max_gap_ms;

  const tbody = $("list");
  const fresh = new Set(state.items.map((i) => i.barcode));
  tbody.innerHTML = state.items.map((it) => {
    const isNew = version >= 0 && !knownCodes.has(it.barcode);
    const name = it.name || (it.status === "unknown" ? "Unbekannter Barcode" : "Artikelname wird geladen …");
    const tag = TAGS[it.status] ? `<span class="tag ${it.status}">${TAGS[it.status]}</span>` : "";
    return `<tr class="${isNew ? "new " : ""}${it.status}">
      <td class="time">${esc(it.scanned_at.slice(11, 16))}</td>
      <td class="name">${esc(name)}${tag}</td>
      <td class="code">${esc(it.barcode)}</td></tr>`;
  }).join("");
  knownCodes = fresh;
  $("empty").style.display = state.items.length ? "none" : "block";
  trimToScreen(tbody, state.items.length);
}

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

function trimToScreen(tbody, total) {
  const main = document.querySelector("main");
  let hidden = 0;
  while (tbody.rows.length > 1 && main.scrollHeight > main.clientHeight) {
    tbody.deleteRow(-1); hidden++;
  }
  if (hidden) {
    tbody.deleteRow(-1); hidden++;
    const tr = tbody.insertRow(); tr.id = "more";
    tr.innerHTML = `<td colspan="3">… und ${hidden} weitere (vollständig in der Datei auf der Freigabe)</td>`;
  }
}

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

let lastEv = null; // {id, status, name} of the last event we showed

function handleEvent(ev, firstLoad) {
  if (!ev) return;
  const prev = lastEv;
  lastEv = { id: ev.id, status: ev.status, name: ev.name };
  if (firstLoad) return;
  const label = ev.name || ev.barcode;
  const isNew = !prev || prev.id !== ev.id;

  if (ev.type === "added") {
    if (ev.status === "unknown" && (isNew || prev.status !== "unknown")) {
      showBanner("unknown", "＋ Unbekannter Barcode: " + ev.barcode);
      beep([330, 260], 0.18);
    } else if (isNew) {
      showBanner("added", "＋ REIN: " + label);
      beep([880], 0.12);
    } else if (ev.name && ev.name !== prev.name && $("banner").classList.contains("added")) {
      $("banner").textContent = "＋ REIN: " + label; // name arrived from easyjob
    }
  } else if (isNew && ev.type === "removed") {
    showBanner("removed", "－ RAUS: " + label);
    beep([660, 440], 0.1);
  } else if (isNew && ev.type === "cleared") {
    showBanner("cleared", "Liste geleert und archiviert" + (ev.name ? " (" + ev.name + ")" : ""));
    beep([523, 659, 784], 0.1);
  }
}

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
    $("ejText").textContent = "Quickscan-Dienst offline";
    $("ej").className = "ej server-offline";
  }
}

setInterval(() => poll(false), 700);
setInterval(() => {
  $("clock").textContent = new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
}, 1000);
poll(true);
