"""
Checks that the bot's HTTP API (modules/web/http.py) and the dashboard (dashboard.py) make on every
request, so that other web pages open in the same browser can't use them.

- **Changes** (POST and the like) must be JSON and carry a custom header (`X-Pokebot` for the bot,
  `X-Dashboard` for the dashboard). A web page on another site can only send such a request after
  asking first (CORS preflight), and neither server ever says yes, so it can't send it at all.
  A plain form or `fetch()` without those headers is refused (CSRF).
- **DNS rebinding:** a page from evil.example can make its own name point at 127.0.0.1 and then
  counts as "the same site" for the browser, custom headers or not. Its requests still carry
  `Host: evil.example`, though, so only requests for a known host name are answered: any IP
  address (a rebinding attack needs a name), `localhost`, this machine's own name, and the names
  given in the configuration.
"""

import ipaddress
import socket
from urllib.parse import urlsplit

from aiohttp import web

CHANGING_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _split_host(host_header: str) -> str:
    """The name or address in a Host header, without the port (and without [] around IPv6)."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def default_host_names() -> set[str]:
    """`localhost` and this machine's own name (as `name` and `name.local`)."""
    names = {"localhost"}
    try:
        name = socket.gethostname().lower().rstrip(".")
    except OSError:
        name = ""
    if name:
        names.update({name, f"{name}.local", name.split(".", 1)[0]})
    return names


def host_allowed(host_header: str | None, allowed_names: set[str]) -> bool:
    if not host_header:
        # HTTP/1.0 clients may leave it out; browsers always send it.
        return True
    host = _split_host(host_header)
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return host in allowed_names or host.endswith(".localhost")


def is_changing_request_allowed(request: web.Request, header: str) -> bool:
    """A changing request must be JSON and carry `header` (any value but empty)."""
    if request.method not in CHANGING_METHODS:
        return True
    return request.content_type == "application/json" and bool(request.headers.get(header))


def is_from_another_site(request: web.Request) -> bool:
    """
    Whether another web page sent this form. For the login, which is a plain form and so can't carry a custom
    header. Browsers say it themselves with HTTPS (and for localhost), else the `Origin` tells.
    """
    if site := request.headers.get("Sec-Fetch-Site"):
        return site not in ("same-origin", "none")
    origin = request.headers.get("Origin")
    if not origin:
        # Not a browser: they all send it with a form.
        return False
    # A reverse proxy may replace `Host`. No web page can set either header on someone else's request.
    own_names = (request.headers.get(name) for name in ("Host", "X-Forwarded-Host"))
    return _split_host(urlsplit(origin).netloc) not in [_split_host(name) for name in own_names if name]


def host_check(allowed_names: set[str]):
    """Middleware: refuses requests for a host name that isn't one of `allowed_names` (DNS rebinding)."""
    names = {name.lower().rstrip(".") for name in allowed_names}

    @web.middleware
    async def middleware(request: web.Request, handler):
        if not host_allowed(request.headers.get("Host"), names):
            return web.Response(
                status=421,
                text=f"This server doesn't answer requests for '{_split_host(request.headers['Host'])}'. "
                "Add the name to the allowed host names (--allowed-host for the dashboard, "
                "http_server.allowed_hosts in http.yml for the bot).",
            )
        return await handler(request)

    return middleware
