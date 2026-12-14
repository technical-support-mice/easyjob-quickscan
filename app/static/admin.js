"use strict";
/* =========================================================================
 * Quickscan – Admin-Bereich (Seite "/admin", im Browser am PC aufrufen)
 * =========================================================================
 *
 * Bereiche der Seite (IDs in admin.html):
 *   #login     Anmeldung mit dem Admin-Passwort
 *   #disabled  Hinweis, wenn noch kein Admin-Passwort gesetzt ist
 *   #admin     eigentliche Verwaltung:
 *              - Liste (Webinterface): Barcode eintragen wie ein Scan, Notiz und
 *                Stückzahl (− Zahl +) je Artikel, Austragen, „Eintragen als“ (Name in der Spalte
 *                Benutzer), CSV herunterladen, Liste leeren. Die Tabelle kommt
 *                aus GET /api/state und aktualisiert sich alle 2 s.
 *              - easyjob-Zugang (URL, Benutzer, Passwort, TLS) + Verbindungstest
 *              - Titel der Anzeige, Mauszeiger, QR-Größe, Display-Standby
 *              - Benutzer: anlegen, löschen, Ausweise drucken (/admin/ausweise),
 *                Anmeldung Pflicht ja/nein, automatische Abmeldung
 *              - Scanner: Modus (evdev/browser), Tastaturlayout, erkannte
 *                Geräte und letzte Eingaben live (alle 2 s)
 *              - Admin-Passwort ändern
 *
 * Server-Endpunkte: /api/admin/*  (siehe Kommentarblock "HTTP-API" in
 * app/quickscan.py). Alle POSTs schicken JSON; die Anmeldung läuft über ein
 * HttpOnly-Cookie (qs_admin), das der Browser automatisch mitschickt.
 *
 * Passwörter werden NIE vom Server zurückgegeben – nur "ist gesetzt ja/nein".
 * Ein leeres Passwortfeld beim Speichern heißt: altes Passwort behalten.
 *
 * Neues Einstellungsfeld hinzufügen: siehe ENTWICKLER.md, Abschnitt
 * "Neue Einstellung" (admin.html Feld + formValues()/loadSettings() hier +
 * settings.EDITABLE im Server).
 */

// Kurzschreibweise für document.getElementById
const $ = (id) => document.getElementById(id);

/**
 * Einheitlicher Server-Aufruf.
 * Ohne body = GET, mit body = POST mit JSON.
 * Bei 401 (Sitzung abgelaufen) wird automatisch das Login gezeigt.
 * @returns {{ok:boolean, status:number, data:object}}
 */
async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, { cache: "no-store", credentials: "same-origin", ...opts });
  let data = {};
  try { data = await r.json(); } catch (_) { /* leere Antwort */ }
  if (r.status === 401 && path !== "/api/admin/login") { show("login"); }
  return { ok: r.ok, status: r.status, data };
}

/** Genau einen der Bereiche "login" | "disabled" | "admin" sichtbar machen. */
function show(which) {
  for (const id of ["login", "disabled", "admin"]) $(id).hidden = id !== which;
  $("logout").hidden = which !== "admin";
  if (which === "login") $("loginPw").focus();
}

/** Meldungstext setzen; ok=true grün, ok=false rot, undefined neutral. */
function msg(id, text, ok) {
  const el = $(id);
  el.textContent = text;
  el.className = "msg " + (ok === undefined ? "" : ok ? "ok" : "err");
}

/** HTML-Sonderzeichen entschärfen (Gerätenamen, Codes usw. kommen von außen). */
function esc(v) {
  return String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

/**
 * Scanner-Bereich aktualisieren (GET /api/admin/scanner, alle 2 s):
 * erkannte Eingabegeräte, Fehler, automatische Layout-Erkennung und die
 * letzten Eingaben mit Zeichenabstand (gap_ms) und ob sie gebucht wurden.
 * Sehr hilfreich bei Scanner-Problemen: hier sieht man, was wirklich ankommt.
 */
async function loadScanner() {
  if ($("admin").hidden) return;
  const r = await api("/api/admin/scanner");
  if (!r.ok) return;
  const st = r.data;
  let dev = st.devices.length
    ? st.devices.map((d) => "• " + esc(d)).join("<br>")
    : '<span class="err">Kein Scanner bzw. keine Tastatur erkannt.</span>';
  if (st.error) dev += `<br><span class="err">${esc(st.error)}</span>`;
  // Server hat das Layout selbst umgestellt (z. B. de -> us erkannt)
  if (st.layout_note) {
    dev += `<br><span class="ok">${esc(st.layout_note)}</span>`;
    $("scanner_layout").value = st.layout;
  }
  if (st.browser_fallback) dev += '<br><span class="warn">Direktes Lesen geht gerade nicht – es wird ersatzweise das Browserfenster benutzt.</span>';
  $("scanDevices").innerHTML = dev;
  $("scanRecent").innerHTML = st.recent.length ? st.recent.map((e) => {
    const [text, cls] = scanResult(e);
    return `<tr>
      <td>${esc(e.time)}</td><td class="code">${esc(e.code)}</td><td>${esc(e.device)}</td>
      <td>${esc(e.gap_ms)}</td><td class="${cls}">${esc(text)}</td></tr>`;
  }).join("")
    : '<tr><td colspan="5">noch keine – jetzt etwas scannen</td></tr>';
}

// Ergebnis eines Scans im Klartext (Feld "result" kommt von Quickscan.scan())
const RESULTS = {
  added: ["rein (auf die Liste)", "ok"], removed: ["raus (von der Liste)", "ok"],
  login: ["Benutzer angemeldet", "ok"], logout: ["Benutzer abgemeldet", "ok"],
  rejected: ["abgelehnt: niemand angemeldet", "err"], ignored: ["doppelt gelesen – ignoriert", "warn"],
  cleared: ["Liste geleert", "ok"],
};
function scanResult(e) {
  if (!e.used) return [e.note, "warn"];
  const r = RESULTS[e.result];
  if (!r) return ["weitergegeben", "ok"];
  return [r[0] + (e.user ? " · " + e.user : ""), r[1]];
}

// ---------- Liste (Webinterface): Barcode eintragen, Notizen ----------
// "Eintragen als": Name, unter dem Eingaben von diesem Browser gespeichert werden.
// Liegt im localStorage (Schlüssel wie in app.js), damit auch die Liste unter
// "Zur Liste" auf diesem PC denselben Namen benutzt. id 0 = "Webinterface".
const WEB_USER_KEY = "quickscanWebUser";
function webUserId() { return Number($("entryUser").value) || 0; }

$("entryUser").addEventListener("change", () => {
  const sel = $("entryUser");
  localStorage.setItem(WEB_USER_KEY, JSON.stringify({
    id: webUserId(), name: sel.options[sel.selectedIndex].text }));
});

/** Auswahlfeld "Eintragen als" mit den angelegten Benutzern füllen. */
function fillUserSelect(users) {
  let saved = { id: 0 };
  try { saved = JSON.parse(localStorage.getItem(WEB_USER_KEY) || "null") || saved; } catch (_) { /* Standard */ }
  $("entryUser").innerHTML = '<option value="0">Webinterface</option>' +
    users.map((u) => `<option value="${u.id}">${esc(u.name)}</option>`).join("");
  const ok = users.some((u) => u.id === saved.id);
  $("entryUser").value = ok ? String(saved.id) : "0";
  if (!ok && saved.id) localStorage.removeItem(WEB_USER_KEY);   // Benutzer wurde gelöscht
}

// Zeitstempel "2026-12-11 14:03:22" -> "Do 11.12. 14:03"
const WD = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
function fmtWhen(ts) {
  const [d, t] = String(ts).split(" ");
  const [y, m, day] = (d || "").split("-").map(Number);
  if (!y || !t) return esc(ts);
  const two = (n) => String(n).padStart(2, "0");
  return `${WD[new Date(y, m - 1, day).getDay()]} ${two(day)}.${two(m)}. ${esc(t.slice(0, 5))}`;
}

/**
 * Tabelle der Liste aktualisieren (GET /api/state, alle 2 s). Neu gezeichnet
 * wird nur, wenn sich die Liste geändert hat. Ein Notiz- oder Stückzahlfeld,
 * in dem gerade getippt wird, behält Text, Fokus und Cursorposition.
 * Beide Feldarten haben die Klasse "cell"; data-kind = note | qty.
 */
let itemsVersion = null, rendering = false;
async function loadItems(force) {
  if ($("admin").hidden) return;
  let st;
  try { st = await (await fetch("/api/state", { cache: "no-store" })).json(); } catch (_) { return; }
  $("count").textContent = st.count;
  if (!force && st.version === itemsVersion) return;
  itemsVersion = st.version;
  // ungespeicherte Eingaben und Fokus merken (Schlüssel: Art + Barcode)
  const key = (i) => i.dataset.kind + "|" + i.dataset.code;
  const drafts = {};
  document.querySelectorAll("#itemList input.cell").forEach((i) => {
    if (i.value !== i.dataset.orig) drafts[key(i)] = i.value;
  });
  const act = document.activeElement;
  const focus = act && act.classList.contains("cell") ? { key: key(act), pos: act.selectionStart } : null;
  rendering = true;   // Entfernen des fokussierten Felds soll nicht "speichern" auslösen
  $("itemList").innerHTML = st.items.length ? st.items.map((it) => {
    const name = it.name || (it.status === "unknown" ? "Unbekannter Barcode" : "Name wird geladen …");
    const code = esc(it.barcode);
    return `<tr>
      <td class="nowrap">${fmtWhen(it.scanned_at)}</td>
      <td>${esc(name)}<div class="code sub">${code}</div></td>
      <td class="qtycell"><button type="button" class="secondary qb" data-qd="-1" data-code="${code}"${it.qty <= 1 ? " disabled" : ""}>−</button><input
        class="cell qtyinput" data-kind="qty" inputmode="numeric" maxlength="4" data-code="${code}"
        data-orig="${it.qty}" value="${it.qty}"><button type="button" class="secondary qb" data-qd="1" data-code="${code}">+</button></td>
      <td>${esc(it.user)}</td>
      <td><input class="cell noteinput" data-kind="note" maxlength="200" placeholder="Notiz …" data-code="${code}"
        data-orig="${esc(it.note)}" value="${esc(it.note)}"></td>
      <td class="actions"><button type="button" class="secondary" data-out="${code}">Austragen</button></td></tr>`;
  }).join("") : '<tr><td colspan="6">Liste ist leer</td></tr>';
  document.querySelectorAll("#itemList input.cell").forEach((i) => {
    if (key(i) in drafts) i.value = drafts[key(i)];
    if (focus && key(i) === focus.key) { i.focus(); i.setSelectionRange(focus.pos, focus.pos); }
  });
  rendering = false;
}

/** Barcode wie einen Scan verarbeiten (POST /api/admin/scan). */
async function webScan(code) {
  const r = await api("/api/admin/scan", { barcode: code, user_id: webUserId() });
  if (!r.ok) return msg("entryMsg", r.data.error || "Fehler", false);
  const d = r.data, who = d.user ? " – als " + d.user : "";
  const TEXT = {
    added: () => ["Rein: " + (d.name || d.barcode + " (Name wird in easyjob gesucht)") + who, true],
    removed: () => ["Raus: " + (d.name || d.barcode) + who, true],
    cleared: () => ["Liste geleert und archiviert.", true],
    badge: () => ["Das ist ein Benutzer-Ausweis. Hier ist keine Anmeldung nötig – den Namen oben unter „Eintragen als“ wählen.", false],
    empty: () => ["Bitte einen Barcode eingeben.", false],
  };
  const [text, ok] = (TEXT[d.result] || (() => ["Ergebnis: " + d.result, false]))();
  msg("entryMsg", text, ok);
  loadItems(true);
}

$("entryForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const code = $("entryCode").value.trim();
  if (!code) return msg("entryMsg", "Bitte einen Barcode eingeben.", false);
  $("entryCode").value = "";
  $("entryCode").focus();   // gleich den nächsten Code eintippen/scannen
  webScan(code);
});

/**
 * Feld einer Zeile speichern: Notiz (POST /api/admin/note, leer = löschen) oder
 * Stückzahl (POST /api/admin/qty mit qty; ungültig = alter Wert zurück).
 */
async function saveCell(input) {
  // nichts geändert oder genau dieser Text wird gerade gespeichert (Enter + Klick daneben)
  if (input.value === input.dataset.orig || input.value === input.dataset.saving) return;
  const isQty = input.dataset.kind === "qty";
  if (isQty && !/^\d+$/.test(input.value.trim())) { input.value = input.dataset.orig; return; }
  input.dataset.saving = input.value;
  const r = isQty
    ? await api("/api/admin/qty", { barcode: input.dataset.code, qty: Number(input.value), user_id: webUserId() })
    : await api("/api/admin/note", { barcode: input.dataset.code, note: input.value, user_id: webUserId() });
  delete input.dataset.saving;
  if (r.ok) {
    const val = String(isQty ? r.data.qty : r.data.note);
    input.dataset.orig = val;
    input.value = val;
    input.classList.add("saved");
    setTimeout(() => input.classList.remove("saved"), 1500);
  } else msg("entryMsg", r.data.error || "Nicht gespeichert", false);
  loadItems(true);
}

/** − / + neben der Stückzahl: um 1 ändern (POST /api/admin/qty mit delta). */
async function stepQty(code, delta) {
  const r = await api("/api/admin/qty", { barcode: code, delta, user_id: webUserId() });
  if (!r.ok) msg("entryMsg", r.data.error || "Stückzahl nicht gespeichert", false);
  await loadItems(true);
}

$("itemList").addEventListener("keydown", (e) => {
  const i = e.target.closest("input.cell");
  if (!i) return;
  if (e.key === "Enter") { e.preventDefault(); saveCell(i); }
  if (e.key === "Escape") { i.value = i.dataset.orig; i.blur(); }   // Änderung verwerfen
});
// Feld verlassen (Klick daneben, Tab) speichert ebenfalls
$("itemList").addEventListener("focusout", (e) => {
  const i = e.target.closest("input.cell");
  if (i && !rendering) saveCell(i);
});
$("itemList").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-out]");
  if (b) busy(b, () => webScan(b.dataset.out));
  const q = e.target.closest("button[data-qd]");
  if (q) busy(q, () => stepQty(q.dataset.code, Number(q.dataset.qd)));
});

// ---------- Benutzer ----------
/** Benutzerliste laden (GET /api/admin/users) und als Tabelle zeigen. */
async function loadUsers() {
  const r = await api("/api/admin/users");
  if (!r.ok) return;
  const users = r.data.users;
  fillUserSelect(users);
  $("userLoggedIn").textContent = r.data.logged_in ? "– gerade angemeldet: " + r.data.logged_in : "";
  $("userList").innerHTML = users.length ? users.map((u) => `<tr>
      <td>${esc(u.name)}</td><td class="code">${esc(u.barcode)}</td>
      <td class="actions"><button type="button" class="secondary" data-print="${u.id}">Ausweis drucken</button>
        <button type="button" class="danger" data-del="${u.id}" data-name="${esc(u.name)}">Löschen</button></td></tr>`).join("")
    : '<tr><td colspan="3">noch keine – unten anlegen</td></tr>';
}

$("userList").addEventListener("click", async (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  if (btn.dataset.print) window.open("/admin/ausweise?ids=" + btn.dataset.print, "_blank");
  if (btn.dataset.del) {
    if (!confirm(`Benutzer „${btn.dataset.name}“ löschen? Sein Ausweis funktioniert danach nicht mehr.`)) return;
    const r = await api("/api/admin/users/delete", { id: Number(btn.dataset.del) });
    msg("userMsg", r.ok ? "Gelöscht." : (r.data.error || "Fehler"), r.ok);
    loadUsers();
  }
});

$("userAddForm").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter || $("userAddForm").querySelector("button[type=submit]"), async () => {
    const r = await api("/api/admin/users", {
      name: $("newUserName").value.trim(), barcode: $("newUserCode").value.trim() });
    if (r.ok) {
      msg("userMsg", `Angelegt: ${r.data.user.name} – Barcode ${r.data.user.barcode}. Jetzt „Ausweis drucken“.`, true);
      $("newUserName").value = ""; $("newUserCode").value = "";
      loadUsers();
    } else msg("userMsg", r.data.error || "Fehler", false);
  });
});

$("printAll").addEventListener("click", () => window.open("/admin/ausweise", "_blank"));
$("printClear").addEventListener("click", () => window.open("/admin/ausweise?clear=1", "_blank"));

$("userSettingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/admin/settings", {
    require_user: $("require_user").checked, user_timeout_min: $("user_timeout_min").value });
  msg("userSettingsMsg", r.ok ? "Gespeichert – gilt sofort." : (r.data.error || "Fehler"), r.ok);
  loadSettings();
});

/** Werte des easyjob-Formulars einsammeln (für Speichern und Test). */
function formValues() {
  return {
    easyjob_url: $("easyjob_url").value.trim(),
    easyjob_user: $("easyjob_user").value.trim(),
    easyjob_password: $("easyjob_password").value,
    easyjob_verify_tls: $("easyjob_verify_tls").checked,
    title: $("title").value.trim(),
    show_cursor: $("show_cursor").checked,
    qr_size_cm: $("qr_size_cm").value,
    standby_min: $("standby_min").value,
  };
}

/** Gespeicherte Einstellungen laden und ins Formular schreiben (ohne Passwort). */
async function loadSettings() {
  const r = await api("/api/admin/settings");
  if (!r.ok) return;
  const s = r.data;
  $("easyjob_url").value = s.easyjob_url;
  $("easyjob_user").value = s.easyjob_user;
  $("easyjob_password").value = "";
  $("pwHint").textContent = s.easyjob_password_set
    ? "Ein Passwort ist gespeichert. Leer lassen, um es zu behalten."
    : "Noch kein Passwort gespeichert.";
  $("easyjob_verify_tls").checked = s.easyjob_verify_tls;
  $("title").value = s.title;
  $("show_cursor").checked = s.show_cursor;
  $("qr_size_cm").value = s.qr_size_cm;
  $("standby_min").value = s.standby_min;
  $("require_user").checked = s.require_user;
  $("user_timeout_min").value = s.user_timeout_min;
  $("scanner_mode").value = s.scanner_mode;
  $("scanner_layout").value = s.scanner_layout;
  $("count").textContent = s.count;
  const st = $("ejStatus");
  st.textContent = "easyjob " + s.easyjob_status;
  st.className = "pill " + s.easyjob_status;
}

/** Start: Sitzung prüfen und passenden Bereich anzeigen. */
async function init() {
  const r = await api("/api/admin/session");
  if (!r.data.admin_enabled) return show("disabled");
  if (!r.data.logged_in) return show("login");
  show("admin");
  loadSettings();
  loadUsers();
  loadScanner();
  loadItems(true);
}

// ---------- Anmelden / Abmelden ----------
$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  msg("loginMsg", "Prüfe …");
  const r = await api("/api/admin/login", { password: $("loginPw").value });
  $("loginPw").value = "";
  if (r.ok) { msg("loginMsg", ""); init(); }
  else msg("loginMsg", r.data.error || "Anmeldung fehlgeschlagen", false);
});

$("logout").addEventListener("click", async () => {
  await api("/api/admin/logout", {});
  show("login");
});

/** Knopf sperren, solange eine Aktion läuft (gegen Doppelklicks). */
async function busy(btn, fn) {
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}

// ---------- easyjob-Zugang ----------
// "Verbindung testen": prüft die eingegebenen (noch nicht gespeicherten) Daten,
// optional mit einem Test-Barcode. Bucht nichts, speichert nichts.
$("testBtn").addEventListener("click", () => busy($("testBtn"), async () => {
  msg("settingsMsg", "Teste Verbindung …");
  const r = await api("/api/admin/test", { ...formValues(), barcode: $("barcode").value.trim() });
  if (r.ok) msg("settingsMsg", r.data.messages.join("\n"), r.data.ok);
  else msg("settingsMsg", r.data.error || "Fehler", false);
}));

// "Speichern": schreibt settings.json und testet danach die Verbindung.
$("settingsForm").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter || $("settingsForm").querySelector("button[type=submit]"), async () => {
    msg("settingsMsg", "Speichere …");
    const r = await api("/api/admin/settings", formValues());
    if (r.ok) {
      const lines = r.data.messages.slice();
      if (!r.data.ok) lines.push("Achtung: Die Verbindung funktioniert mit diesen Daten noch nicht.");
      msg("settingsMsg", lines.join("\n"), r.data.ok);
      loadSettings();
    } else msg("settingsMsg", r.data.error || "Fehler beim Speichern", false);
  });
});

// Liste leeren: ein Klick genügt (die Liste wird vorher archiviert)
$("clearBtn").addEventListener("click", () => busy($("clearBtn"), async () => {
  const r = await api("/api/admin/clear", {});
  if (r.ok) {
    msg("clearMsg", r.data.archive ? "Geleert, archiviert als " + r.data.archive : "Liste war schon leer.", true);
    loadSettings();
    loadItems(true);
  } else msg("clearMsg", r.data.error || "Fehler", false);
}));

// ---------- Scanner-Einstellungen (gelten sofort, ohne Neustart) ----------
$("scannerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/admin/settings", {
    scanner_mode: $("scanner_mode").value, scanner_layout: $("scanner_layout").value });
  msg("scannerMsg", r.ok ? "Gespeichert – gilt sofort." : (r.data.error || "Fehler"), r.ok);
  loadScanner();
});

// Scanner-Anzeige und Liste live halten (tut nichts, solange nicht angemeldet)
setInterval(() => { loadScanner(); loadItems(false); }, 2000);

// ---------- Admin-Passwort ändern ----------
$("pwForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/admin/password", { old: $("pwOld").value, new: $("pwNew").value });
  $("pwOld").value = ""; $("pwNew").value = "";
  if (r.ok) msg("pwMsg", "Passwort geändert.", true);
  else msg("pwMsg", r.data.error || "Fehler", false);
});

init();
