"""
What protects the dashboard's login (modules/web/dashboard_login.py): sessions that end on the server, and a
limit on wrong passwords.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from aiohttp import web

MAXIMUM_SESSIONS = 100

# This many wrong passwords from one client within the window lead to a pause, which doubles with every
# further one.
FAILURE_WINDOW_SECONDS = 15 * 60
CLIENT_FAILURES = 5
FIRST_PAUSE_SECONDS = 30
LONGEST_PAUSE_SECONDS = 15 * 60
# The same for all clients together, for someone who has many addresses. This pause stays short, because it
# also keeps out everyone who knows the password (but nobody who is logged in.)
TOTAL_FAILURES = 50
TOTAL_PAUSE_SECONDS = 30
MAXIMUM_CLIENTS = 1000

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class SessionStore:
    """
    Who is logged in. Only a hash of each cookie is kept, so the file lets nobody in.

    The file is for restarts of the dashboard, such as after switching the profile. It belongs into a folder
    that only this user can open. Without one, everybody has to log in again after a restart.
    """

    def __init__(self, path: Path | None, lifetime_seconds: float, clock: Callable[[], float] = time.time):
        self._path = path
        self._lifetime = lifetime_seconds
        self._clock = clock
        # Hash of the cookie -> [when the session ends, fingerprint of the password it was opened with]
        self._sessions: dict[str, tuple[float, str]] = self._load()

    def _load(self) -> dict[str, tuple[float, str]]:
        if self._path is None:
            return {}
        try:
            stored = json.loads(self._path.read_text(encoding="utf-8"))
            return {str(key): (float(end), str(fingerprint)) for key, (end, fingerprint) in stored.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _save(self) -> None:
        if self._path is None:
            return
        temporary = self._path.with_name(f"{self._path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(descriptor, "w", encoding="utf-8") as file:
                json.dump(self._sessions, file)
            os.replace(temporary, self._path)
        except OSError as error:
            temporary.unlink(missing_ok=True)
            # An old file could bring back a session that has just ended.
            self._path.unlink(missing_ok=True)
            print(f"Logins will not last beyond a restart of the dashboard: {error}")

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", errors="replace")).hexdigest()

    @staticmethod
    def _fingerprint(password: str) -> str:
        return hmac.new(password.encode("utf-8"), b"pokebot-dashboard-session", hashlib.sha256).hexdigest()

    def open(self, password: str) -> str:
        """:return: The value for the new session's cookie."""
        now = self._clock()
        fingerprint = self._fingerprint(password)
        valid = [(key, session) for key, session in self._sessions.items() if session[0] > now]
        # With too many, the ones that would end first have to go.
        valid = sorted(valid, key=lambda entry: entry[1][0])[-(MAXIMUM_SESSIONS - 1) :]
        token = secrets.token_urlsafe(32)
        self._sessions = {**dict(valid), self._key(token): (now + self._lifetime, fingerprint)}
        self._save()
        return token

    def is_valid(self, token: str, password: str) -> bool:
        end, fingerprint = self._sessions.get(self._key(token), (0, ""))
        # Also not if it would last longer than it may: the lifetime was made shorter, or the clock was set back.
        if not 0 < end - self._clock() <= self._lifetime:
            return False
        return hmac.compare_digest(fingerprint, self._fingerprint(password))

    def close(self, token: str) -> None:
        key = self._key(token)
        if key in self._sessions:
            self._sessions = {other: session for other, session in self._sessions.items() if other != key}
            self._save()


@dataclass
class _Attempts:
    failures: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0

    def forget_before(self, moment: float) -> None:
        while self.failures and self.failures[0] <= moment:
            self.failures.popleft()


class AttemptLimiter:
    """Counts wrong passwords, for each client and for all of them together."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._clients: dict[str, _Attempts] = {}
        self._total = _Attempts()

    def seconds_to_wait(self, client: str) -> float:
        """:return: How long this client has to wait before its next attempt, or 0."""
        attempts = self._clients.get(client)
        blocked_until = max(self._total.blocked_until, attempts.blocked_until if attempts else 0.0)
        return max(0.0, blocked_until - self._clock())

    def failed(self, client: str) -> None:
        now = self._clock()
        attempts = self._clients.pop(client, None) or _Attempts()
        attempts.forget_before(now - FAILURE_WINDOW_SECONDS)
        attempts.failures.append(now)
        if (excess := len(attempts.failures) - CLIENT_FAILURES) >= 0:
            attempts.blocked_until = now + min(FIRST_PAUSE_SECONDS * 2**excess, LONGEST_PAUSE_SECONDS)
        # Put at the end, so the first one is the one that has been quiet for the longest.
        self._clients[client] = attempts
        while len(self._clients) > MAXIMUM_CLIENTS:
            del self._clients[next(iter(self._clients))]

        self._total.forget_before(now - FAILURE_WINDOW_SECONDS)
        self._total.failures.append(now)
        if len(self._total.failures) >= TOTAL_FAILURES:
            self._total.blocked_until = now + TOTAL_PAUSE_SECONDS

    def succeeded(self, client: str) -> None:
        self._clients.pop(client, None)


def parse_networks(values: Iterable[str]) -> list[Network]:
    """:raises ValueError: If one is not an IP address or a network such as `10.0.0.0/8`."""
    return [ipaddress.ip_network(value) for value in values]


def _is_trusted(address: str | None, trusted_proxies: list[Network]) -> bool:
    try:
        parsed = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    return any(parsed in network for network in trusted_proxies)


def client_address(request: web.Request, trusted_proxies: list[Network]) -> str:
    """
    Who sent the request. Anyone can send an `X-Forwarded-For` header, so it only counts if the request comes
    from one of the user's own proxies, and only up to the last address that isn't one of those.
    """
    address = request.remote or "unknown"
    forwarded = [part.strip() for part in ",".join(request.headers.getall("X-Forwarded-For", [])).split(",")]
    while forwarded and _is_trusted(address, trusted_proxies):
        previous = forwarded.pop()
        try:
            address = str(ipaddress.ip_address(previous))
        except ValueError:
            break
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if parsed.version == 6 and parsed.ipv4_mapped is None:
        # One home gets a whole /64 of addresses, so all of those are the same client.
        return str(ipaddress.ip_network((int(parsed) >> 64 << 64, 64)))
    return str(parsed)


def is_encrypted(request: web.Request, trusted_proxies: list[Network]) -> bool:
    """Whether the browser uses HTTPS, which may end at the proxy."""
    if request.secure:
        return True
    return _is_trusted(request.remote, trusted_proxies) and request.headers.get("X-Forwarded-Proto") == "https"
