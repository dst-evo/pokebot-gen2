"""
Standalone live encounter dashboard.

Serves the same page as the bot's `/dashboard`, but without the bot: it only reads the
profile's `stats.db` (read-only), so it can run next to the bot, while the bot is stopped,
or with the bot's own HTTP server turned off.

    python dashboard.py <profile name>
    python dashboard.py <profile name> --port 8889 --host 127.0.0.1

Then open http://127.0.0.1:8889/ in a browser. The live page is at `/dashboard`, the history
page at `/dashboard/history`, and the menu (top left) also has Settings and About. The optional live video needs `live_view` enabled in the bot's
`http.yml` (see modules/web/live_view.py).

To open it from other devices on the local network (for example when this runs on a
Raspberry Pi), listen on all addresses with `--host 0.0.0.0` and open
http://<this machine's IP>:8889/ there. This only needs the Python packages in
`requirements.py`, not libmgba, so it also runs where the bot itself cannot.

The Settings page can edit the config files and restart the bot, but this server never does that
itself: it only reads. It passes those requests on to the control helper (`control.py`), when it
is started with `--control unix:/path/to/control.sock` (or `--control http://127.0.0.1:<port>`).
Without `--control`, the Settings page says that changes are not possible from here.
"""

import argparse
import asyncio
import socket
import sys
import webbrowser
from pathlib import Path

import aiohttp
from aiohttp import web

from modules.runtime import get_base_path
from modules.web.dashboard import DashboardData, about_info
from modules.web.live_view import LiveViewReader, live_view_response


def _query(request: web.Request) -> str:
    """Keeps the query (such as `?game=Yellow`) when redirecting to a dashboard page."""
    return f"?{request.query_string}" if request.query_string else ""


class ControlProxy:
    """
    Passes the Settings page's requests on to the control helper, unchanged except for this check:
    a request that changes something must be JSON and carry an `X-Dashboard` header. Browsers only
    send such a request from another site after asking first (CORS), and this server never says
    yes, so another web page cannot make a logged-in browser change settings (CSRF).
    """

    def __init__(self, address: str):
        if address.startswith("unix:"):
            self._connector_args = {"path": address[len("unix:") :]}
            self._base_url = "http://control"
        elif address.startswith("http://"):
            self._connector_args = None
            self._base_url = address.rstrip("/")
        else:
            raise SystemExit("--control must look like unix:/path/to/socket or http://127.0.0.1:<port>.")
        self._session: aiohttp.ClientSession | None = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.UnixConnector(**self._connector_args) if self._connector_args else None
            self._session = aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=30))
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    async def forward(self, request: web.Request) -> web.Response:
        if request.method not in ("GET", "POST"):
            return web.json_response({"ok": False, "error": "Only GET and POST are passed on."}, status=405)
        body = None
        if request.method == "POST":
            if request.content_type != "application/json" or request.headers.get("X-Dashboard") != "1":
                return web.json_response({"ok": False, "error": "Refused: not sent by the dashboard."}, status=403)
            body = await request.read()
        url = f"{self._base_url}/{request.match_info['tail']}"
        try:
            async with self._get_session().request(
                request.method,
                url,
                params=request.query,
                data=body,
                headers={"Content-Type": "application/json"} if body is not None else None,
            ) as response:
                payload = await response.read()
                return web.Response(body=payload, status=response.status, content_type="application/json")
        except (aiohttp.ClientError, OSError) as error:
            return web.json_response(
                {"ok": False, "error": f"The control helper is not reachable ({error}). Is pokebot-control running?"},
                status=502,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Live encounter dashboard for a profile's stats database.")
    parser.add_argument("profile", help="Name of the profile (a directory in `profiles/`).")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Address to listen on (default: 127.0.0.1, only this machine). Use 0.0.0.0 to allow other devices on the network.",
    )
    parser.add_argument("--port", type=int, default=8889, help="Port to listen on (default: 8889).")
    parser.add_argument("--database", help="Path to a stats.db file, in place of the profile's own one.")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the dashboard in a browser.")
    parser.add_argument(
        "--control",
        help="Where the control helper (control.py) listens, as unix:/path/to/socket or http://127.0.0.1:<port>. "
        "Without it, the Settings page cannot change anything.",
    )
    args = parser.parse_args()

    if args.database:
        database_path = Path(args.database)
    else:
        database_path = get_base_path() / "profiles" / args.profile / "stats.db"
    if not database_path.is_file():
        print(f"There is no stats database at {database_path}.", file=sys.stderr)
        sys.exit(1)

    dashboard_data = DashboardData(database_path, args.profile)
    live_view = LiveViewReader(args.profile)
    static_path = get_base_path() / "modules" / "web" / "static"

    routes = web.RouteTableDef()

    @routes.get("/")
    @routes.get("/dashboard")
    async def index(request: web.Request):
        raise web.HTTPFound(location=f"/static/dashboard.html{_query(request)}")

    @routes.get("/dashboard/history")
    async def history_page(request: web.Request):
        raise web.HTTPFound(location=f"/static/dashboard-history.html{_query(request)}")

    @routes.get("/dashboard/settings")
    async def settings_page(request: web.Request):
        raise web.HTTPFound(location=f"/static/dashboard-settings.html{_query(request)}")

    @routes.get("/dashboard/about")
    async def about_page(request: web.Request):
        raise web.HTTPFound(location=f"/static/dashboard-about.html{_query(request)}")

    @routes.get("/dashboard_about")
    async def about(request: web.Request):
        return web.json_response(about_info(args.profile, "dashboard.py", control is not None))

    @routes.get("/dashboard_data")
    async def data(request: web.Request):
        return web.json_response(
            await asyncio.to_thread(dashboard_data.snapshot, None, request.query.get("game") or None)
        )

    @routes.get("/dashboard_history")
    async def history(request: web.Request):
        return web.json_response(await asyncio.to_thread(dashboard_data.history, request.query.get("game") or None))

    @routes.get("/dashboard_frame")
    async def frame(request: web.Request):
        return live_view_response(await asyncio.to_thread(live_view.get_frame))

    control = ControlProxy(args.control) if args.control else None

    @routes.route("*", "/control/{tail:.*}")
    async def control_request(request: web.Request):
        if control is None:
            return web.json_response(
                {"ok": False, "error": "This dashboard was started without --control, so it cannot change anything."},
                status=503,
            )
        return await control.forward(request)

    routes.static("/static", static_path)

    app = web.Application(client_max_size=1024 * 1024)
    app.add_routes(routes)
    if control is not None:
        app.on_cleanup.append(lambda _: control.close())

    is_local_only = args.host in ("127.0.0.1", "localhost", "::1")
    if args.host in ("0.0.0.0", "::"):
        url = f"http://{socket.gethostname()}:{args.port}/"
        where = f"{url} (and http://<this machine's IP>:{args.port}/ from other devices on the network)"
    else:
        url = f"http://{args.host}:{args.port}/"
        where = url
    print(f"Dashboard for profile '{args.profile}' at {where}")
    print(f"Reading {database_path} read-only. Press Ctrl+C to stop.")
    if is_local_only and not args.no_browser:
        webbrowser.open(url)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
