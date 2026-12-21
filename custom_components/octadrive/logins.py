"""Optional MG sign-in and owner-scoped Android device management."""

import json
import secrets
from pathlib import Path
from time import time

from cryptography.fernet import Fernet
from homeassistant.auth.models import TOKEN_TYPE_NORMAL
from homeassistant.util.file import write_utf8_file_atomic

ANDROID_CLIENT = (
    "https://raw.githubusercontent.com/unlisted64-jpg/OctaDrive/"
    "4d7f2bd753c9100287c867e36302e3e3f1633b68/octadrive-android.html"
)


def active_login(hass, owner, browser):
    if not browser:
        return None
    login = hass.auth.async_get_refresh_token(browser)
    if (
        login is None
        or login.user.id != owner
        or not login.user.is_active
        or login.user.system_generated
        or login.token_type != TOKEN_TYPE_NORMAL
        or (login.expire_at is not None and login.expire_at <= time())
    ):
        return None
    return login


class SavedLogin:
    """Run file operations in the executor. Both files are private to HA.

    Separate files protect a copied login record, not a full config backup.
    """

    def __init__(self, hass, entry):
        self.folder = Path(hass.config.path(".storage", "octadrive"))
        self.key = self.folder / (entry.entry_id + ".key")
        self.record = self.folder / (entry.entry_id + ".login")
        self.identity = [entry.entry_id, entry.data["owner"], entry.data["model"]]

    def save(self, email, password, vin, browser):
        data = json.dumps([self.identity, email, password, vin, browser]).encode()
        key = Fernet.generate_key()
        encrypted = Fernet(key).encrypt(data)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_utf8_file_atomic(str(self.key), key, private=True, mode="wb")
        write_utf8_file_atomic(str(self.record), encrypted, private=True, mode="wb")

    def load(self):
        if not self.record.exists():
            return None
        cipher = Fernet(self.key.read_bytes())
        identity, email, password, vin, browser = json.loads(
            cipher.decrypt(self.record.read_bytes())
        )
        if identity != self.identity:
            raise ValueError("Saved profile changed")
        return email, password, vin, browser

    def remove(self):
        try:
            self.key.unlink(missing_ok=True)
        finally:
            self.record.unlink(missing_ok=True)


def android_devices(hass, user, browser, session, payload):
    """Never return HA token IDs, credentials, addresses or other apps' logins."""
    denied = {"status": "denied"}
    if not active_login(hass, user.id, browser):
        return denied
    devices = {
        login.id: login
        for login in user.refresh_tokens.values()
        if login.client_id == ANDROID_CLIENT and active_login(hass, user.id, login.id)
    }
    if payload["action"] == "devices":
        # Handles are short lived and scoped to this list and requesting session.
        session.device_list = {
            secrets.token_urlsafe(): (browser, token_id, time() + 120)
            for token_id in devices
        }
        return {
            "status": "ok",
            "devices": [
                {
                    "id": handle,
                    "created": devices[key].created_at.isoformat(),
                    "last": last.isoformat()
                    if (last := devices[key].last_used_at)
                    else None,
                    "current": key == browser,
                    "primary": key == session.browser,
                }
                for handle, (_, key, _) in session.device_list.items()
            ],
        }

    handle = payload.get("device")
    if payload["action"] != "sign_out_device" or not isinstance(handle, str):
        return denied
    selected = session.device_list.get(handle)
    if not selected:
        return denied
    caller, key, expires = selected
    if (
        caller != browser
        or key == browser
        or key not in devices
        or expires <= time()
        or payload.get("confirm") is not True
    ):
        return denied
    session.device_list.clear()
    if session.companion and session.companion[0] == key:
        session.companion = session.challenge = None
    hass.auth.async_remove_refresh_token(devices[key])
    return {"status": "signed_out"}
