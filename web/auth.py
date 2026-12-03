"""Пароли (scrypt), сессии (случайный токен в cookie, в базе — только его хэш) и защита от перебора."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

SESSION_DAYS = 30
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


# для несуществующего e-mail тоже считаем scrypt: время ответа не выдаёт, есть ли такой аккаунт
DUMMY_HASH = hash_password(secrets.token_hex(8))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn: sqlite3.Connection, agency_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=SESSION_DAYS)
    conn.execute(
        "INSERT INTO sessions (token_hash, agency_id, expires_at) VALUES (?, ?, ?)",
        (_token_hash(token), agency_id, expires.isoformat(timespec="seconds")),
    )
    return token


def agency_for_token(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    return conn.execute(
        """SELECT a.id, a.name, a.email, a.plan, a.subscription_status, a.stripe_customer_id,
                  a.stripe_subscription_id, a.current_period_end
           FROM sessions s JOIN agencies a ON a.id = s.agency_id
           WHERE s.token_hash = ? AND s.expires_at > ?""",
        (_token_hash(token), datetime.now(UTC).isoformat(timespec="seconds")),
    ).fetchone()


def delete_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


class LoginThrottle:
    """Не больше `limit` неудачных входов на e-mail за `window` секунд."""

    def __init__(self, limit: int = 8, window: float = 15 * 60) -> None:
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, at: float) -> list[float]:
        return [t for t in self._fails.get(key, []) if at - t < self.window]

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key, time.monotonic())) >= self.limit

    def fail(self, key: str) -> None:
        with self._lock:
            at = time.monotonic()
            self._fails[key] = [*self._recent(key, at), at]

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)
