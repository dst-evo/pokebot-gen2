"""
Standalone live encounter dashboard.

Serves the same page as the bot's `/dashboard`, but without the bot: it only reads the
profile's `stats.db` (read-only), so it can run next to the bot, while the bot is stopped,
or with the bot's own HTTP server turned off.

    python dashboard.py <profile name>
    python dashboard.py <profile name> --port 8889 --host 127.0.0.1

Then open http://127.0.0.1:8889/ in a browser. The live page is at `/dashboard`, the history
page at `/dashboard/history`. The optional live video needs `live_view` enabled in the bot's
`http.yml` (see modules/web/live_view.py).

To open it from other devices on the local network (for example when this runs on a
Raspberry Pi), listen on all addresses with `--host 0.0.0.0` and open
http://<this machine's IP>:8889/ there. This only needs the Python packages in
`requirements.py`, not libmgba, so it also runs where the bot itself cannot.
"""

import argparse
import asyncio
import socket
import sys
import webbrowser
from pathlib import Path

from aiohttp import web

from modules.runtime import get_base_path
from modules.web.dashboard import DashboardData
from modules.web.live_view import LiveViewReader, live_view_response


def _query(request: web.Request) -> str:
    """Keeps the query (such as `?game=Yellow`) when redirecting to a dashboard page."""
    return f"?{request.query_string}" if request.query_string else ""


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

    routes.static("/static", static_path)

    app = web.Application()
    app.add_routes(routes)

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
