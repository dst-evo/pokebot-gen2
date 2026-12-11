"""
Control helper for the dashboard's Settings page.

The dashboard (`dashboard.py`) only reads. This small program is the one part that may change
things: the bot's YAML config files, the run options in `profiles/_service.env`, the profiles
themselves (Profiles page, see modules/web/profiles_control.py), and starting, stopping and
restarting the bot's systemd services. See modules/web/control.py for exactly what
it does and refuses.

It does not listen on the network. It listens on a Unix socket that only its own user can open,
and the dashboard passes the Settings page's requests on to it:

    python control.py <profile name> --socket /run/pokebot-control/control.sock
    python dashboard.py <profile name> --control unix:/run/pokebot-control/control.sock

On the Raspberry Pi, `pi/pokebot-control.service` runs it (see wiki: Running on a Raspberry Pi).
For a quick try on a machine without Unix sockets (Windows), `--port` listens on 127.0.0.1 instead,
and the dashboard takes `--control http://127.0.0.1:<port>`. Anything on that machine can reach a
port, so only use that for testing.
"""

import argparse
import os
import sys
from pathlib import Path

from aiohttp import web

from modules.runtime import get_base_path
from modules.web.control import ConfigFiles, RunOptions, Services, build_control_app
from modules.web.profiles_control import Profiles, add_profile_routes


def main() -> None:
    parser = argparse.ArgumentParser(description="Control helper for the dashboard's Settings page.")
    parser.add_argument("profile", help="Name of the profile (a directory in `profiles/`) whose files to show.")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--socket", help="Path of the Unix socket to listen on.")
    where.add_argument("--port", type=int, help="Listen on 127.0.0.1:<port> instead (for testing only).")
    parser.add_argument(
        "--service",
        action="append",
        default=[],
        help="A systemd service (without .service) the Settings page may start, stop and restart. Repeat for more. "
        "Add :restart (as in pokebot-dashboard:restart) to allow only restarting it.",
    )
    parser.add_argument("--default-mode", default="Soft Resets", help="Bot mode shown while _service.env is missing.")
    parser.add_argument("--default-speed", default="8", help="Emulation speed shown while _service.env is missing.")
    # For the tests: a profiles folder other than the bot's own.
    parser.add_argument("--profiles-folder", help=argparse.SUPPRESS)
    args = parser.parse_args()

    base_path = get_base_path()
    profiles_path = Path(args.profiles_folder) if args.profiles_folder else base_path / "profiles"
    run_options = RunOptions(
        profiles_path,
        [base_path / "modules" / "modes" / "gen2", base_path / "plugins"],
        {"POKEBOT_PROFILE": args.profile, "POKEBOT_MODE": args.default_mode, "POKEBOT_SPEED": args.default_speed},
    )
    services = Services(args.service)
    app = build_control_app(
        ConfigFiles(profiles_path, args.profile, base_path / "modules" / "config" / "templates"),
        run_options,
        services,
    )
    # The Profiles page: create, duplicate, rename, delete (to profiles/_trash/) and switch profiles.
    add_profile_routes(app, Profiles(profiles_path, args.profile, run_options, services))

    if args.socket:
        if sys.platform == "win32":
            print("Unix sockets are not supported here. Use --port for testing.", file=sys.stderr)
            sys.exit(1)
        if os.path.exists(args.socket):
            os.unlink(args.socket)
        # Only this user (the bot's, which the dashboard also runs as) may open the socket.
        os.umask(0o077)
        print(f"Control helper for profile '{args.profile}' on {args.socket}")
        web.run_app(app, path=args.socket, print=None)
    else:
        print(f"Control helper for profile '{args.profile}' on http://127.0.0.1:{args.port}/ (testing only)")
        web.run_app(app, host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
