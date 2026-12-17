"""
An optional login for the standalone dashboard (dashboard.py), for setups where it is open to the
home network (`--host 0.0.0.0`) without anything in front of it.

It is on when the password file (`profiles/_dashboard_password` by default) exists and isn't empty:

    echo 'a long password' > profiles/_dashboard_password

Then every page and every call needs a cookie, which the login page (`/dashboard_login`) sets once
the password was typed in. The cookie holds no password, only an HMAC of it, so changing the file
logs everyone out. The file is read again whenever it changes, so no restart is needed.
"""

import asyncio
import hashlib
import hmac
import html
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import web

PASSWORD_FILE_NAME = "_dashboard_password"
COOKIE_NAME = "pokebot_dashboard"
COOKIE_MAX_AGE = 365 * 24 * 3600
WRONG_PASSWORD_DELAY_SECONDS = 1.0
# What the login page itself needs.
OPEN_PATHS = ("/dashboard_login", "/static/dashboard-common.css", "/static/dashboard-icon.svg", "/favicon.ico")


class DashboardLogin:
    def __init__(self, password_file: Path):
        self.password_file = password_file
        self._cached: tuple[float, str] | None = None

    def password(self) -> str | None:
        """The password, or None while there is no (or an empty) password file: then no login is needed."""
        try:
            modified = self.password_file.stat().st_mtime
        except OSError:
            self._cached = None
            return None
        if self._cached is None or self._cached[0] != modified:
            try:
                self._cached = (modified, self.password_file.read_text(encoding="utf-8").strip())
            except OSError:
                return None
        return self._cached[1] or None

    @property
    def enabled(self) -> bool:
        return self.password() is not None

    @staticmethod
    def _cookie_value(password: str) -> str:
        return hmac.new(password.encode("utf-8"), b"pokebot-dashboard-login", hashlib.sha256).hexdigest()

    def is_logged_in(self, request: web.Request) -> bool:
        password = self.password()
        if password is None:
            return True
        cookie = request.cookies.get(COOKIE_NAME, "")
        return hmac.compare_digest(cookie.encode(), self._cookie_value(password).encode())

    def check_password(self, attempt: str) -> bool:
        password = self.password()
        return password is not None and hmac.compare_digest(attempt.encode("utf-8"), password.encode("utf-8"))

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
            if not self.check_password(str(form.get("password", ""))):
                # Slows down guessing.
                await asyncio.sleep(WRONG_PASSWORD_DELAY_SECONDS)
                return self._page(target, "That's not the password.", status=403)
            response = web.HTTPFound(target)
            response.set_cookie(
                COOKIE_NAME,
                self._cookie_value(self.password()),
                max_age=COOKIE_MAX_AGE,
                httponly=True,
                samesite="Strict",
                secure=request.secure,
            )
            raise response

        @routes.post("/dashboard_logout")
        async def logout(request: web.Request):
            response = web.json_response({"ok": True})
            response.del_cookie(COOKIE_NAME)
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
