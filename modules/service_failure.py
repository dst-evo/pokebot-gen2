"""
Tells the user on Discord that a service manager has given up on starting the bot.

This runs as a program of its own (`python -m modules.service_failure <profile>`), because the bot can't do it any
more then. If the message can't be sent, the bot sends it at its next start, and the dashboard shows it until then.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

from modules.alerts import add_alert, new_alert_id, read_alerts
from modules.context import context
from modules.discord import discord_sender, send_alert
from modules.last_run import load_last_run
from modules.profiles import PROFILES_DIRECTORY
from modules.recovery_files import RecoveryError, RecoveryFiles

SECONDS_TO_TRY = 900

# What systemd puts into `MONITOR_SERVICE_RESULT`.
RESULTS = {
    "watchdog": "The bot did not react any more.",
    "oom-kill": "The computer ran out of memory.",
    "timeout": "The bot took too long to start or to stop.",
    "core-dump": "The bot crashed.",
    "signal": "The bot was killed.",
}


def describe_failure(profile_path: Path, result: str) -> tuple[str, str]:
    """:return: The reason, and the whole message."""
    error = read_alerts(profile_path)["last_error"]
    reason = RESULTS.get(result)
    if reason is None:
        reason = f"Its last error ({_when(error['at'])}): {error['reason']}" if error else "See its log for the reason."
    last_run = load_last_run(profile_path)
    mode = f"{last_run.bot_mode} mode, " if last_run is not None else ""
    text = (
        f"🛑 The bot is not running any more ({mode}profile {profile_path.name}). It ended several times in a row, so "
        f"it is not started again by itself.\n{reason}\n{_last_position(profile_path)}\n"
        "What to do: look at its log, then start it again."
    )
    return f"It could not be kept running. {reason}", text


def _last_position(profile_path: Path) -> str:
    try:
        newest, *_ = RecoveryFiles(profile_path).generations()
    except (RecoveryError, OSError, ValueError):
        return "There is no noted position to go on from."
    return f"It will go on from its position of {_when(newest.captured_at)}."


def _when(timestamp: str) -> str:
    try:
        return f"{datetime.fromisoformat(timestamp).astimezone():%Y-%m-%d %H:%M}"
    except ValueError:
        return timestamp


def main() -> None:
    if len(sys.argv) != 2 or Path(sys.argv[1]).name != sys.argv[1]:
        sys.exit("usage: python -m modules.service_failure <profile>")
    profile_path = PROFILES_DIRECTORY / sys.argv[1]
    if not profile_path.is_dir():
        sys.exit(f"There is no profile called '{sys.argv[1]}'.")
    context.config.load(profile_path, strict=False)
    reason, text = describe_failure(profile_path, os.environ.get("MONITOR_SERVICE_RESULT", ""))
    print(text)
    add_alert(profile_path, reason, text, send_alert, new_alert_id())
    if not discord_sender.flush(SECONDS_TO_TRY):
        print("Discord could not be reached. The bot sends the message at its next start.")


if __name__ == "__main__":
    main()
