"use strict";
/* =========================================================================
 * Quickscan – Admin-Bereich (Seite "/admin", im Browser am PC aufrufen)
 * =========================================================================
 *
 * Bereiche der Seite (IDs in admin.html):
 *   #login     Anmeldung mit dem Admin-Passwort
 *   #disabled  Hinweis, wenn noch kein Admin-Passwort gesetzt ist
 *   #admin     eigentliche Verwaltung:
 *              - easyjob-Zugang (URL, Benutzer, Passwort, TLS) + Verbindungstest
 *              - Titel der Anzeige, Mauszeiger, QR-Größe, Display-Standby
 *              - Benutzer: anlegen, löschen, Ausweise drucken (/admin/ausweise),
 *                Anmeldung Pflicht ja/nein, automatische Abmeldung
 *              - Scanner: Modus (evdev/browser), Tastaturlayout, erkannte
 *                Geräte und letzte Eingaben live (alle 2 s)
 *              - Liste leeren (wird vorher archiviert)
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

// ---------- Benutzer ----------
/** Benutzerliste laden (GET /api/admin/users) und als Tabelle zeigen. */
async function loadUsers() {
  const r = await api("/api/admin/users");
  if (!r.ok) return;
  const users = r.data.users;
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

// Scanner-Anzeige live halten (tut nichts, solange nicht angemeldet)
setInterval(loadScanner, 2000);

// ---------- Admin-Passwort ändern ----------
$("pwForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/admin/password", { old: $("pwOld").value, new: $("pwNew").value });
  $("pwOld").value = ""; $("pwNew").value = "";
  if (r.ok) msg("pwMsg", "Passwort geändert.", true);
  else msg("pwMsg", r.data.error || "Fehler", false);
});

init();
