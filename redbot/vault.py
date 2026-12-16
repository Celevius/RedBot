"""Encrypts game server passwords before they go into the database.

The key comes from SERVER_SECRET_KEY in .env, or (if that's empty) from a key file created next to the database.
Honest limits: whoever can read both the database and the key (= has access to the host) can read the passwords.
What it does protect: copies and backups of the database file alone, and the passwords never show up in logs.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)

KEY_FILENAME = "redbot-secret.key"


def _fernet_key(secret: str) -> bytes:
    """Any text works as SERVER_SECRET_KEY: it is stretched into a Fernet key."""
    try:
        raw = base64.urlsafe_b64decode(secret.encode())
        if len(raw) == 32:
            return secret.encode()
    except (ValueError, TypeError):
        pass
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())


def key_file_path(database_path: str) -> str | None:
    if database_path == ":memory:":
        return None
    return os.path.join(os.path.dirname(os.path.abspath(database_path)), KEY_FILENAME)


def load_key(secret: str | None, database_path: str) -> bytes:
    if secret:
        return _fernet_key(secret)
    path = key_file_path(database_path)
    if path is None:
        return Fernet.generate_key()
    if os.path.exists(path):
        with open(path, "rb") as fh:
            return fh.read().strip()
    key = Fernet.generate_key()
    with open(path, "wb") as fh:
        fh.write(key)
    log.info("Created %s for encrypting game server passwords. Keep it with the database "
             "(without it, saved passwords can't be read).", path)
    return key


class Vault:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    def encrypt(self, text: str | None) -> bytes | None:
        return self._fernet.encrypt(text.encode()) if text else None

    def decrypt(self, token: bytes | None) -> str | None:
        """None if empty, or if it was encrypted with another key (key file lost or SERVER_SECRET_KEY changed)."""
        if not token:
            return None
        try:
            return self._fernet.decrypt(token).decode()
        except InvalidToken:
            return None
