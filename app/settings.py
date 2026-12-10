"""Einstellungen aus dem Admin-Bereich.

Gespeichert in DATA_DIR/settings.json (Standard /var/lib/quickscan/settings.json,
Rechte 0600, gehört dem Dienst-Benutzer ``quickscan``). Werte in dieser Datei
haben Vorrang vor /etc/quickscan/config.env.

Gespeicherte Schlüssel (EDITABLE):
    easyjob_url, easyjob_user, easyjob_password, easyjob_verify_tls,
    title, show_cursor (Mauszeiger auf der Anzeige), qr_size_cm (QR-Code in der
    Zeile), standby_min (Bildschirm schwarz nach Minuten, 0 = nie),
    require_user (Benutzer-Ausweis Pflicht), user_timeout_min (automatische
    Abmeldung), scanner_mode (evdev|browser), scanner_layout (de|us)
    Die Benutzer selbst stehen nicht hier, sondern in der Datenbank (store.py).
    admin_password_hash  – "salt$pbkdf2-sha256" des Admin-Passworts, sobald es
                           im Admin-Bereich geändert wurde (sonst gilt
                           ADMIN_PASSWORD aus config.env)

Neue Einstellung hinzufügen: Schlüssel in EDITABLE eintragen, Vorgabewert in
quickscan.Config.env_settings, Speichern in Quickscan.admin_save(), Feld in
static/admin.html + admin.js.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading

EDITABLE = ("easyjob_url", "easyjob_user", "easyjob_password", "easyjob_verify_tls", "title",
            "show_cursor", "qr_size_cm", "standby_min", "require_user", "user_timeout_min",
            "scanner_mode", "scanner_layout")


class Settings:
    """Lesen: ``get(key)`` – settings.json, sonst Vorgabe aus config.env.
    Schreiben: ``update({...})`` – speichert sofort (atomar)."""

    def __init__(self, data_dir, env_defaults, env_admin_password=""):
        self.path = os.path.join(data_dir, "settings.json")
        self.env = env_defaults
        self.env_admin_password = env_admin_password
        self.lock = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def get(self, key):
        return self.data[key] if key in self.data else self.env.get(key)

    def update(self, values):
        with self.lock:
            for k, v in values.items():
                if k in EDITABLE or k == "admin_password_hash":
                    self.data[k] = v
            self._save()

    def _save(self):
        """Atomar schreiben, Datei nur für den Dienst lesbar (enthält das easyjob-Passwort)."""
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---- Admin-Passwort -----------------------------------------------------------
    @property
    def admin_enabled(self):
        """Admin-Bereich nur nutzbar, wenn ein Passwort gesetzt ist."""
        return bool(self.data.get("admin_password_hash") or self.env_admin_password)

    def check_admin(self, password):
        """Passwort prüfen: zuerst gegen den Hash aus dem Admin-Bereich, sonst ADMIN_PASSWORD."""
        h = self.data.get("admin_password_hash")
        if h:
            salt, digest = h.split("$", 1)
            return hmac.compare_digest(_hash(password, salt), digest)
        if self.env_admin_password:
            return hmac.compare_digest(password.encode(), self.env_admin_password.encode())
        return False

    def set_admin_password(self, password):
        """Neues Admin-Passwort als gesalzenen PBKDF2-Hash speichern."""
        salt = secrets.token_hex(16)
        self.update({"admin_password_hash": salt + "$" + _hash(password, salt)})


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
