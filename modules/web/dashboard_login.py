"""
An optional login for the standalone dashboard (dashboard.py), for setups where it is open to the
home network (`--host 0.0.0.0`) without anything in front of it.

It is on when the password file (`profiles/_dashboard_password` by default) exists and isn't empty:

    echo 'a long password' > profiles/_dashboard_password

Then every page and every call needs a cookie, which the login page (`/dashboard_login`) sets once
the password was typed in. The cookie is a random number that this server knows for a week (or as long
as `--login-hours` says). Logging out ends it at once, and changing the password logs everyone out. The
file is read again whenever it changes, so no restart is needed.

After five wrong passwords, a client has to wait before the next try (see modules/web/login_guard.py).
"""

import asyncio
import hashlib
import hmac
import html
import math
import secrets
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

from aiohttp import web

from modules.web.live_view import live_view_base_directory
from modules.web.login_guard import AttemptLimiter, Network, SessionStore, client_address, is_encrypted
from modules.web.request_checks import is_from_another_site

PASSWORD_FILE_NAME = "_dashboard_password"
COOKIE_NAME = "pokebot_dashboard"
DEFAULT_LOGIN_HOURS = 7 * 24
MAXIMUM_LOGIN_HOURS = 365 * 24
WRONG_PASSWORD_DELAY_SECONDS = 1.0
# What the login page itself needs.
OPEN_PATHS = ("/dashboard_login", "/static/dashboard-common.css", "/static/dashboard-icon.svg", "/favicon.ico")


def _sessions_file(password_file: Path) -> Path | None:
    """In a folder that only this user can open, and that is empty again after the computer restarts (on Linux.)"""
    name = hashlib.sha256(str(password_file.resolve()).encode()).hexdigest()[:16]
    try:
        return live_view_base_directory() / f".dashboard-logins-{name}.json"
    except OSError:
        return None


class DashboardLogin:
    def __init__(
        self,
        password_file: Path,
        login_hours: float = DEFAULT_LOGIN_HOURS,
        trusted_proxies: list[Network] | None = None,
        sessions_file: Path | None = None,
        clock: Callable[[], float] = time.time,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ):
        """
        :param trusted_proxies: The addresses of the user's own reverse proxies, whose `X-Forwarded-For` and
                                `X-Forwarded-Proto` headers count.
        """
        self.password_file = password_file
        self._cached: tuple[tuple[int, int], str] | None = None
        self._lifetime = login_hours * 3600
        self._trusted_proxies = trusted_proxies or []
        self._sessions = SessionStore(sessions_file or _sessions_file(password_file), self._lifetime, clock)
        self._limiter = AttemptLimiter(monotonic_clock)
        # What nobody can type in, for while the password can't be read.
        self._unknown_password = secrets.token_urlsafe(32)
        self._problem = ""

    def password(self) -> str | None:
        """The password, or None while there is no (or an empty) password file: then no login is needed."""
        try:
            stat = self.password_file.stat()
            version = (stat.st_mtime_ns, stat.st_size)
            if self._cached is None or self._cached[0] != version:
                self._cached = (version, self.password_file.read_text(encoding="utf-8").strip())
        except FileNotFoundError:
            self._cached = None
            return None
        except (OSError, UnicodeError) as error:
            # There is one, so somebody wants a login. Better nobody gets in than everybody.
            self._cached = None
            if str(error) != self._problem:
                self._problem = str(error)
                print(f"Nobody can log in, {self.password_file} can't be read: {error}", file=sys.stderr)
            return self._unknown_password
        self._problem = ""
        return self._cached[1] or None

    @property
    def enabled(self) -> bool:
        return self.password() is not None

    def is_logged_in(self, request: web.Request) -> bool:
        password = self.password()
        return password is None or self._sessions.is_valid(request.cookies.get(COOKIE_NAME, ""), password)

    def check_password(self, attempt: str) -> bool:
        password = self.password()
        return password is not None and hmac.compare_digest(
            attempt.encode("utf-8", errors="replace"), password.encode("utf-8")
        )

    # --- HTTP ---------------------------------------------------------------------------------

    def middleware(self):
        @web.middleware
        async def middleware(request: web.Request, handler):
            if request.path in OPEN_PATHS or request.path.startswith("/static/font/") or self.is_logged_in(request):
                return await handler(request)
            if request.method == "GET" and (
                request.path in ("/", "/dashboard")
                or request.path.startswith("/dashboard/")
                or (request.path.startswith("/static/") and request.path.endswith(".html"))
            ):
                raise web.HTTPFound(f"/dashboard_login?next={quote(request.path_qs, safe='')}")
            return web.json_response({"ok": False, "error": "Log in first (reload the page)."}, status=401)

        return middleware

    def add_routes(self, routes: web.RouteTableDef) -> None:
        @routes.get("/dashboard_login")
        async def login_page(request: web.Request):
            return self._page(request.query.get("next", "/dashboard"), "")

        @routes.post("/dashboard_login")
        async def login(request: web.Request):
            form = await request.post()
            target = _local_path(str(form.get("next", "/dashboard")))
            if not self.enabled:
                raise web.HTTPFound(target)
            if is_from_another_site(request):
                # Not counted, or any page could lock the user out with wrong passwords.
                error = "This login came from another web page. Open the dashboard itself, and log in there."
                return self._page("/dashboard", error, status=403)
            client = client_address(request, self._trusted_proxies)
            # Nothing in here waits between looking and counting, so attempts at the same time count too.
            if (wait := self._limiter.seconds_to_wait(client)) > 0:
                return self._please_wait(target, wait)
            if not self.check_password(str(form.get("password", ""))):
                self._limiter.failed(client)
                # Slows down guessing.
                await asyncio.sleep(WRONG_PASSWORD_DELAY_SECONDS)
                return self._page(target, "That's not the password.", status=403)
            self._limiter.succeeded(client)
            response = web.HTTPFound(target)
            response.set_cookie(
                COOKIE_NAME,
                self._sessions.open(self.password()),
                max_age=int(self._lifetime),
                httponly=True,
                samesite="Strict",
                secure=is_encrypted(request, self._trusted_proxies),
            )
            raise response

        @routes.post("/dashboard_logout")
        async def logout(request: web.Request):
            self._sessions.close(request.cookies.get(COOKIE_NAME, ""))
            response = web.json_response({"ok": True})
            response.del_cookie(COOKIE_NAME)
            return response

    def _please_wait(self, target: str, seconds: float) -> web.Response:
        minutes = math.ceil(seconds / 60)
        wait = f"{math.ceil(seconds)} seconds" if seconds <= 60 else f"{minutes} minutes"
        response = self._page(target, f"Too many wrong passwords. Try again in {wait}.", status=429)
        response.headers["Retry-After"] = str(math.ceil(seconds))
        return response

    def _page(self, target: str, error: str, status: int = 200) -> web.Response:
        target = _local_path(target)
        message = f'<div class="message error">{html.escape(error)}</div>' if error else ""
        return web.Response(
            status=status,
            content_type="text/html",
            text=f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Log in · Encounter dashboard</title><link rel="icon" type="image/svg+xml" href="/static/dashboard-icon.svg">
<link rel="stylesheet" href="/static/dashboard-common.css"></head>
<body><main class="page-narrow"><section class="card" style="max-width: 360px; margin: 15vh auto 0">
<h2>Encounter dashboard</h2>
<form method="post" action="/dashboard_login">
<input type="hidden" name="next" value="{html.escape(target)}">
<div class="field"><label for="password">Password</label>
<input class="input" id="password" name="password" type="password" autocomplete="current-password" autofocus></div>
<div class="actions" style="margin-top: 12px"><button class="action primary" type="submit">Log in</button></div>
{message}
<p class="muted" style="font-size: 12px">The password is in <code>profiles/{PASSWORD_FILE_NAME}</code>
on the computer the dashboard runs on.</p>
</form></section></main></body></html>""",
        )


def _local_path(target: str) -> str:
    """Only a path on this server (no other site to send the browser to after logging in)."""
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/dashboard"
    return target
