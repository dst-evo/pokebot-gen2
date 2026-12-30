"""
Standalone live encounter dashboard.

Serves the same page as the bot's `/dashboard`, but without the bot: it only reads the
profile's `stats.db` (read-only), so it can run next to the bot, while the bot is stopped,
or with the bot's own HTTP server turned off.

    python dashboard.py <profile name>
    python dashboard.py <profile name> --port 8889 --host 127.0.0.1

Then open http://127.0.0.1:8889/ in a browser. The live page is at `/dashboard`, the history
page at `/dashboard/history`, the shinies page at `/dashboard/shinies`, the log of rematch
rounds and trainer fights at `/dashboard/fights`, and the menu (top left) also has Settings and About. The optional live video needs `live_view` enabled in the bot's
`http.yml` (see modules/web/live_view.py).

To open it from other devices on the local network (for example when this runs on a
Raspberry Pi), listen on all addresses with `--host 0.0.0.0` and open
http://<this machine's IP>:8889/ there. This only needs the Python packages in
`requirements.py`, not libmgba, so it also runs where the bot itself cannot.

The Settings page can edit the config files and restart the bot, but this server never does that
itself: it only reads. It passes those requests on to the control helper (`control.py`), when it
is started with `--control unix:/path/to/control.sock` (or `--control http://127.0.0.1:<port>`).
Without `--control`, the Settings page says that changes are not possible from here.

Opened from the home network (`--host 0.0.0.0`), anyone there could use the Settings and Profiles
pages. To ask for a password first, put one into `profiles/_dashboard_password` (see
modules/web/dashboard_login.py).
"""

import argparse
import asyncio
import posixpath
import socket
import sys
import time
import webbrowser
from pathlib import Path

import aiohttp
from aiohttp import web

from modules.alerts import alert_for_dashboard
from modules.runtime import get_base_path
from modules.stats_paths import stats_database_path
from modules.web.bot_profile import profile_header
from modules.web.dashboard import DashboardData, about_info, add_dashboard_pages, shiny_export_response
from modules.web.live_view import LiveViewReader, live_view_response, live_view_stream
from modules.web.dashboard_login import DEFAULT_LOGIN_HOURS, MAXIMUM_LOGIN_HOURS, PASSWORD_FILE_NAME, DashboardLogin
from modules.web.login_guard import parse_networks
from modules.web.request_checks import default_host_names, host_check, is_changing_request_allowed


def _query(request: web.Request) -> str:
    """Keeps the query (such as `?game=Yellow`) when redirecting to a dashboard page."""
    return f"?{request.query_string}" if request.query_string else ""


def is_plain_path(tail: str) -> bool:
    """A path to pass on: no `.`, `..` or empty segments, no backslash, nothing that leaves the forwarded prefix."""
    if "\\" in tail or tail.startswith("/"):
        return False
    segments = tail.split("/")
    # A trailing slash leaves one empty last segment, which is fine.
    if segments and segments[-1] == "":
        segments = segments[:-1]
    return all(segment not in ("", ".", "..") for segment in segments)


# Calls of the control helper that may take longer than others: copying a large profile.
SLOW_CALL_SECONDS = {"profiles/duplicate": 15 * 60}


class Forwarder:
    """
    Passes requests from the dashboard's pages on to another local server (the control helper, or
    the bot's own HTTP API), unchanged except for these checks:

    - Only the paths in `allowed_get` and `allowed_post` are passed on (`None` allows any path).
    - A request that changes something must be JSON and carry an `X-Dashboard` header. Browsers only
      send such a request from another site after asking first (CORS), and this server never says
      yes, so another web page cannot make a logged-in browser change anything (CSRF). It is passed
      on with an `X-Pokebot` header, which the bot's own API asks for in the same way.
    """

    def __init__(
        self,
        address: str,
        name: str,
        allowed_get: set[str] | None = None,
        allowed_post: set[str] | None = None,
        timeout: float = 30,
        unreachable_hint: str = "",
        headers: dict[str, str] | None = None,
    ):
        if address.startswith("unix:"):
            self._connector_args = {"path": address[len("unix:") :]}
            self._base_url = "http://localhost"
        elif address.startswith("http://"):
            self._connector_args = None
            self._base_url = address.rstrip("/")
        else:
            raise SystemExit(
                f"The address of the {name} must look like unix:/path/to/socket or http://127.0.0.1:<port>."
            )
        self.address = address
        self.name = name
        self.allowed_get = allowed_get
        self.allowed_post = allowed_post
        self._timeout = timeout
        self._unreachable_hint = unreachable_hint
        # Sent with every request.
        self._headers = headers
        self._session: aiohttp.ClientSession | None = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.UnixConnector(**self._connector_args) if self._connector_args else None
            self._session = aiohttp.ClientSession(
                connector=connector, headers=self._headers, timeout=aiohttp.ClientTimeout(total=self._timeout)
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    async def fetch_json(self, path: str):
        """An answer of the other server for the dashboard itself, without the checks for passed on requests."""
        async with self._get_session().get(f"{self._base_url}/{path}") as response:
            response.raise_for_status()
            return await response.json()

    def unreachable(self, error: BaseException) -> web.Response:
        return web.json_response(
            {
                "ok": False,
                "error": f"The {self.name} is not reachable.{self._unreachable_hint} "
                f"({error or type(error).__name__})",
            },
            status=502,
        )

    async def forward(self, request: web.Request) -> web.Response:
        tail = request.match_info["tail"]
        if not is_plain_path(tail):
            return web.json_response({"ok": False, "error": "This path is not passed on."}, status=400)
        if request.method not in ("GET", "POST"):
            return web.json_response({"ok": False, "error": "Only GET and POST are passed on."}, status=405)
        allowed = self.allowed_get if request.method == "GET" else self.allowed_post
        if allowed is not None and tail not in allowed:
            return web.json_response(
                {"ok": False, "error": f"The dashboard does not pass {request.method} /{tail} on to the {self.name}."},
                status=403,
            )
        body = None
        if request.method == "POST":
            if not is_changing_request_allowed(request, "X-Dashboard"):
                return web.json_response({"ok": False, "error": "Refused: not sent by the dashboard."}, status=403)
            body = await request.read()
        try:
            async with self._get_session().request(
                request.method,
                f"{self._base_url}/{tail}",
                params=request.query,
                data=body,
                headers={"Content-Type": "application/json", "X-Pokebot": "1"} if body is not None else None,
                timeout=aiohttp.ClientTimeout(total=SLOW_CALL_SECONDS.get(tail, self._timeout)),
            ) as response:
                payload = await response.read()
                return web.Response(
                    body=payload,
                    status=response.status,
                    content_type=response.content_type if payload else None,
                    headers={"Cache-Control": "no-store"},
                )
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as error:
            return self.unreachable(error)


READ_AHEAD_TASK = web.AppKey("read_ahead", asyncio.Task)

# What the dashboard passes on to the bot's own HTTP API (`/bot/...`): reading the game's and
# the emulator's state, and the calls the Play and Settings pages need to change something:
# `emulator` (bot mode, speed), `input` (which buttons are held; the bot only takes them in
# Manual mode) and `save_states/load` (play from the last or last shiny save state).
# Everything else in the bot's API (memory, RTC, WebRTC, ...) stays unreachable.
BOT_API_GET = {
    "emulator",
    "input",
    "bot_modes",
    "fps",
    "party",
    "opponent",
    "game_state",
    "encounter_rate",
    "guide",
    "trainer",
    "save_states",
    "save_states/preview",
}
BOT_API_POST = {"emulator", "input", "save_states/load"}


# The Play page and what only it uses: the video, its settings, and sending buttons to the bot.
PLAY_PATHS = ("/dashboard/play", "/play/", "/bot/input", "/bot/save_states")
PLAY_PAGE_FILE = "dashboard-play.html"


def bot_api_address(profile: str) -> str | None:
    """Where the bot's HTTP API listens, from the profile's `http.yml` (None if it is turned off)."""
    try:
        from modules.config import Config

        config = Config()
        profile_path = get_base_path() / "profiles" / profile
        if profile_path.is_dir():
            config.load(profile_path, strict=False)
        server = config.http.http_server
    except Exception:
        return None
    if not server.enable:
        return None
    host = "127.0.0.1" if server.ip in ("0.0.0.0", "", "localhost") else server.ip
    if host == "::":
        host = "::1"
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{server.port}"


class BotConnection:
    """
    Passes requests on to the bot's HTTP API at the address in the profile's `http.yml`, and follows
    changes of that file, so the dashboard needs no restart after them. With `fixed_address`
    (`--bot-api`), only that address is used.

    The bots of all profiles usually share one port. Before anything is passed on, the bot there is
    asked for its profile. For reading, its answer counts for a moment. It is asked again before every
    change, which also names the profile, so that a bot that took over just then refuses it.
    """

    PROFILE_CHECK_SECONDS = 2

    def __init__(self, profile: str, fixed_address: str | None = None):
        self._profile = profile
        self._fixed_address = fixed_address
        self._config_stamp: tuple | None = None
        self._address: str | None = None
        self._forwarder: Forwarder | None = None
        self._checked_until = 0.0
        self._lock = asyncio.Lock()
        if fixed_address:
            self._use_address(fixed_address)

    @property
    def address(self) -> str | None:
        return self._address

    def _use_address(self, address: str | None) -> None:
        self._address = address
        self._checked_until = 0.0
        self._forwarder = (
            Forwarder(
                address,
                "bot's HTTP API",
                BOT_API_GET,
                BOT_API_POST,
                timeout=10,
                unreachable_hint=" Is the bot running? It answers once it has started, and uses a changed address "
                "after its next restart.",
                headers=None if self._fixed_address else profile_header(self._profile),
            )
            if address
            else None
        )

    def _read_config_stamp(self) -> tuple:
        profiles = get_base_path() / "profiles"
        stamp = []
        for path in (profiles / "http.yml", profiles / self._profile / "http.yml"):
            try:
                info = path.stat()
                stamp.append((info.st_mtime_ns, info.st_size, info.st_ino))
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    async def forwarder(self) -> Forwarder | None:
        """The forwarder for the address in the settings as they are now (None if the API is turned off)."""
        if self._fixed_address:
            return self._forwarder
        async with self._lock:
            stamp = await asyncio.to_thread(self._read_config_stamp)
            if stamp != self._config_stamp:
                address = await asyncio.to_thread(bot_api_address, self._profile)
                self._config_stamp = stamp
                if address != self._address:
                    obsolete = self._forwarder
                    self._use_address(address)
                    if obsolete is not None:
                        await obsolete.close()
            return self._forwarder

    async def is_available(self) -> bool:
        return await self.forwarder() is not None

    async def _is_own_bot(self, forwarder: Forwarder, is_change: bool) -> bool:
        if self._fixed_address or (not is_change and time.monotonic() < self._checked_until):
            return True
        about = await forwarder.fetch_json("dashboard_about")
        profile = about.get("profile") if isinstance(about, dict) else None
        if not isinstance(profile, str) or profile.casefold() != self._profile.casefold():
            self._checked_until = 0.0
            return False
        if forwarder is self._forwarder:
            self._checked_until = time.monotonic() + self.PROFILE_CHECK_SECONDS
        return True

    async def forward(self, request: web.Request) -> web.Response:
        forwarder = await self.forwarder()
        if forwarder is None:
            return web.json_response(
                {
                    "ok": False,
                    "error": "The bot's HTTP server is turned off. Turn it on under Bot API on the Settings page "
                    "(http_server in http.yml), then restart the bot.",
                },
                status=503,
            )
        try:
            is_own_bot = await self._is_own_bot(forwarder, is_change=request.method != "GET")
        except (aiohttp.ClientError, OSError, RuntimeError, ValueError, asyncio.TimeoutError) as error:
            # RuntimeError: the settings changed meanwhile, which closed this connection.
            return forwarder.unreachable(error)
        if not is_own_bot:
            return web.json_response(
                {
                    "ok": False,
                    "error": f"The bot at {forwarder.address} doesn't run the profile '{self._profile}'. "
                    "Nothing was sent to it.",
                },
                status=502,
            )
        return await forwarder.forward(request)

    async def close(self) -> None:
        if self._forwarder is not None:
            await self._forwarder.close()


def play_settings(profile: str) -> dict:
    """What the Play page needs to know: the key mapping (`keys.yml`) and whether video is on."""
    from modules.config import Config

    config = Config()
    profile_path = get_base_path() / "profiles" / profile
    if profile_path.is_dir():
        config.load(profile_path, strict=False)
    from modules.last_run import EMULATION_SPEEDS

    return {
        "keys": config.keys.gb.model_dump(),
        "live_view": {"enable": config.http.live_view.enable, "fps": config.http.live_view.fps},
        "speeds": list(EMULATION_SPEEDS),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Live encounter dashboard for a profile's stats database.")
    parser.add_argument("profile", help="Name of the profile (a directory in `profiles/`).")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Address to listen on (default: 127.0.0.1, only this machine). Use 0.0.0.0 to allow other devices on the network.",
    )
    parser.add_argument("--port", type=int, default=8889, help="Port to listen on (default: 8889).")
    parser.add_argument(
        "--password-file",
        help=f"A file with the password the dashboard asks for (default: profiles/{PASSWORD_FILE_NAME}). While it "
        "doesn't exist or is empty, no password is needed.",
    )
    parser.add_argument(
        "--login-hours",
        type=float,
        default=DEFAULT_LOGIN_HOURS,
        help=f"How long a login lasts, in hours (default: {DEFAULT_LOGIN_HOURS}, a week).",
    )
    parser.add_argument(
        "--trusted-proxy",
        action="append",
        default=[],
        help="The IP address (or network, such as 10.0.0.0/8) of your own reverse proxy. The limit on wrong passwords "
        "then counts for each of its visitors (X-Forwarded-For) instead of all of them together. Repeat for more.",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="A host name the dashboard is opened with, besides IP addresses, localhost and this machine's name "
        "(for example behind a reverse proxy). Requests for other names are refused, against DNS rebinding. "
        "Repeat for more.",
    )
    parser.add_argument(
        "--database", help="Path to a stats.db file. Overrides the profile's shared_stats_database setting."
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open the dashboard in a browser.")
    parser.add_argument(
        "--bot-api",
        help="Where the bot's HTTP API listens (http://127.0.0.1:<port>), for the Play page and live changes on "
        "the Settings page. Default: from the profile's http.yml, if `http_server` is enabled there.",
    )
    parser.add_argument(
        "--control",
        help="Where the control helper (control.py) listens, as unix:/path/to/socket or http://127.0.0.1:<port>. "
        "Without it, the Settings page cannot change anything.",
    )
    args = parser.parse_args()

    if not 0 < args.login_hours <= MAXIMUM_LOGIN_HOURS:
        parser.error(f"--login-hours must be more than 0 and at most {MAXIMUM_LOGIN_HOURS} (a year).")
    try:
        trusted_proxies = parse_networks(args.trusted_proxy)
    except ValueError as error:
        parser.error(f"--trusted-proxy: {error}")

    if args.database:
        database_path = Path(args.database)
    else:
        profile_path = get_base_path() / "profiles" / args.profile
        if not profile_path.is_dir():
            sys.exit(f"There is no profile '{args.profile}' (no folder {profile_path}).")
        try:
            database_path = stats_database_path(profile_path)
        except RuntimeError as error:
            sys.exit(str(error))
    if args.database and not database_path.is_file():
        print(f"There is no stats database at {database_path}.", file=sys.stderr)
        sys.exit(1)
    if not database_path.parent.is_dir():
        # A profile's own database may not exist yet: the bot creates it at its first start.
        print(f"There is no profile '{args.profile}' (no folder {database_path.parent}).", file=sys.stderr)
        sys.exit(1)

    dashboard_data = DashboardData(database_path, args.profile)
    live_view = LiveViewReader(args.profile)
    static_path = get_base_path() / "modules" / "web" / "static"

    routes = web.RouteTableDef()
    login = DashboardLogin(
        Path(args.password_file) if args.password_file else get_base_path() / "profiles" / PASSWORD_FILE_NAME,
        login_hours=args.login_hours,
        trusted_proxies=trusted_proxies,
    )
    login.add_routes(routes)

    @routes.get("/")
    async def index(request: web.Request):
        raise web.HTTPFound(location=f"/dashboard{_query(request)}")

    add_dashboard_pages(routes, static_path)

    @routes.get("/dashboard_about")
    async def about(request: web.Request):
        from modules.web.control import active_profile

        info = about_info(args.profile, "dashboard.py", control is not None)
        # The profile the services start with (profiles/_service.env): the Profiles page checks it
        # when its request to switch profiles got no answer.
        info["active_profile"] = active_profile(get_base_path() / "profiles")
        # Whether a password is asked for: then the menu has "Log out".
        info["login"] = login.enabled
        return web.json_response(info)

    @routes.get("/dashboard_data")
    async def data(request: web.Request):
        return web.json_response(
            await asyncio.to_thread(dashboard_data.snapshot, None, request.query.get("game") or None)
        )

    @routes.get("/dashboard_status")
    async def status(request: web.Request):
        status = await asyncio.to_thread(dashboard_data.status, request.query.get("game") or None)
        # Also when the bot is not running, which is when it matters most.
        alert = alert_for_dashboard(get_base_path() / "profiles" / args.profile)
        return web.json_response(status | {"alert": alert})

    @routes.get("/dashboard_history")
    async def history(request: web.Request):
        return web.json_response(await asyncio.to_thread(dashboard_data.history, request.query.get("game") or None))

    @routes.get("/dashboard_shinies")
    async def shinies(request: web.Request):
        return web.json_response(await asyncio.to_thread(dashboard_data.shinies, request.query.get("game") or None))

    @routes.get("/dashboard_fights")
    async def fights(request: web.Request):
        return web.json_response(
            await asyncio.to_thread(
                dashboard_data.fights, request.query.get("game") or None, request.query.get("profile") or None
            )
        )

    @routes.get("/dashboard_shiny_export")
    async def shiny_export(request: web.Request):
        return await asyncio.to_thread(shiny_export_response, dashboard_data, request.query)

    @routes.get("/dashboard_frame")
    async def frame(request: web.Request):
        return live_view_response(await asyncio.to_thread(live_view.get_frame))

    @routes.get("/play/stream")
    async def play_stream(request: web.Request):
        try:
            fps = float(request.query.get("fps", "15"))
        except ValueError:
            fps = 15
        return await live_view_stream(request, live_view, fps)

    @routes.get("/play/settings")
    async def play_config(request: web.Request):
        settings = await asyncio.to_thread(play_settings, args.profile)
        return web.json_response({**settings, "bot_api": await bot.is_available(), "control": control is not None})

    control = (
        Forwarder(args.control, "control helper", unreachable_hint=" Is pokebot-control running?")
        if args.control
        else None
    )
    bot = BotConnection(args.profile, args.bot_api)

    @routes.route("*", "/bot/{tail:.*}")
    async def bot_request(request: web.Request):
        return await bot.forward(request)

    @routes.route("*", "/control/{tail:.*}")
    async def control_request(request: web.Request):
        if control is None:
            return web.json_response(
                {"ok": False, "error": "This dashboard was started without --control, so it cannot change anything."},
                status=503,
            )
        return await control.forward(request)

    routes.static("/static", static_path)

    # Requests for other host names are refused (DNS rebinding, see modules/web/request_checks.py).
    allowed_hosts = default_host_names() | {name.lower() for name in args.allowed_host}
    if args.host not in ("0.0.0.0", "::"):
        allowed_hosts.add(args.host.lower())
    app = web.Application(client_max_size=1024 * 1024, middlewares=[host_check(allowed_hosts), login.middleware()])
    app.add_routes(routes)
    for forwarder in (control, bot):
        if forwarder is not None:
            app.on_cleanup.append(lambda _, f=forwarder: f.close())

    async def read_ahead(_: web.Application) -> None:
        # Reading a long history for the first time takes a while, so do it before someone opens the page.
        async def read() -> None:
            try:
                await asyncio.to_thread(dashboard_data.history)
            except Exception as error:
                # The page tries again, and shows the error if there still is one.
                print(f"The history could not be read yet: {error}", file=sys.stderr)

        app[READ_AHEAD_TASK] = asyncio.create_task(read())

    app.on_startup.append(read_ahead)

    is_local_only = args.host in ("127.0.0.1", "localhost", "::1")
    if args.host in ("0.0.0.0", "::"):
        url = f"http://{socket.gethostname()}:{args.port}/"
        where = f"{url} (and http://<this machine's IP>:{args.port}/ from other devices on the network)"
    else:
        url = f"http://{args.host}:{args.port}/"
        where = url
    print(f"Dashboard for profile '{args.profile}' at {where}")
    if database_path.is_file():
        print(f"Reading {database_path} read-only. Press Ctrl+C to stop.")
    else:
        print(f"{database_path} doesn't exist yet: the bot creates it at its first start. Press Ctrl+C to stop.")
    if login.enabled:
        print(f"Asks for the password in {login.password_file}.")
    elif not is_local_only:
        print(f"No password: anyone who can reach it can use it. To ask for one, put it in {login.password_file}.")
    bot_address = args.bot_api or bot_api_address(args.profile)
    if bot_address:
        print(f"Play page and live changes through the bot's HTTP API at {bot_address}.")
    if is_local_only and not args.no_browser:
        webbrowser.open(url)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
