"use strict";
const $ = (id) => document.getElementById(id);

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, { cache: "no-store", credentials: "same-origin", ...opts });
  let data = {};
  try { data = await r.json(); } catch (_) { /* empty */ }
  if (r.status === 401 && path !== "/api/admin/login") { show("login"); }
  return { ok: r.ok, status: r.status, data };
}

function show(which) {
  for (const id of ["login", "disabled", "admin"]) $(id).hidden = id !== which;
  $("logout").hidden = which !== "admin";
  if (which === "login") $("loginPw").focus();
}

function msg(id, text, ok) {
  const el = $(id);
  el.textContent = text;
  el.className = "msg " + (ok === undefined ? "" : ok ? "ok" : "err");
}

function formValues() {
  return {
    easyjob_url: $("easyjob_url").value.trim(),
    easyjob_user: $("easyjob_user").value.trim(),
    easyjob_password: $("easyjob_password").value,
    easyjob_verify_tls: $("easyjob_verify_tls").checked,
    title: $("title").value.trim(),
  };
}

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
  $("count").textContent = s.count;
  const st = $("ejStatus");
  st.textContent = "easyjob " + s.easyjob_status;
  st.className = "pill " + s.easyjob_status;
}

async function init() {
  const r = await api("/api/admin/session");
  if (!r.data.admin_enabled) return show("disabled");
  if (!r.data.logged_in) return show("login");
  show("admin");
  loadSettings();
}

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

async function busy(btn, fn) {
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}

$("testBtn").addEventListener("click", () => busy($("testBtn"), async () => {
  msg("settingsMsg", "Teste Verbindung …");
  const r = await api("/api/admin/test", { ...formValues(), barcode: $("barcode").value.trim() });
  if (r.ok) msg("settingsMsg", r.data.messages.join("\n"), r.data.ok);
  else msg("settingsMsg", r.data.error || "Fehler", false);
}));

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

$("pwForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await api("/api/admin/password", { old: $("pwOld").value, new: $("pwNew").value });
  $("pwOld").value = ""; $("pwNew").value = "";
  if (r.ok) msg("pwMsg", "Passwort geändert.", true);
  else msg("pwMsg", r.data.error || "Fehler", false);
});

init();
