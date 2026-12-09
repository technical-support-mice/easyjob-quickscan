"""Settings changed in the admin area.

Stored in DATA_DIR/settings.json (mode 0600, owned by the service user).
Values in this file win over /etc/quickscan/config.env.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading

EDITABLE = ("easyjob_url", "easyjob_user", "easyjob_password", "easyjob_verify_tls", "title",
            "scanner_mode", "scanner_layout")


class Settings:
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
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---- admin password ----------------------------------------------------
    @property
    def admin_enabled(self):
        return bool(self.data.get("admin_password_hash") or self.env_admin_password)

    def check_admin(self, password):
        h = self.data.get("admin_password_hash")
        if h:
            salt, digest = h.split("$", 1)
            return hmac.compare_digest(_hash(password, salt), digest)
        if self.env_admin_password:
            return hmac.compare_digest(password.encode(), self.env_admin_password.encode())
        return False

    def set_admin_password(self, password):
        salt = secrets.token_hex(16)
        self.update({"admin_password_hash": salt + "$" + _hash(password, salt)})


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
