"""
The bot mode and emulation speed the bot last ran with, per profile.

Whenever the mode or the speed changes (from the GUI, the HTTP API, the dashboard or the bot
itself, such as switching to Manual after a shiny), they are written to `last_run.json` in the
profile folder. Started with `--resume`, the bot picks them up again instead of the
`--bot-mode` and `--emulation-speed` it was given, so a restart carries on where it stopped.

If the bot has switched to Manual by itself, the file also says why (`stopped`), so that it stays in Manual after a
restart and still knows the reason. `hand_back` is the mode and speed from before, for "Hand back" on the Play page.
Older versions of the bot ignore both.

This module only uses the standard library, so the dashboard's control helper can use it too.
"""

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from modules.durable_files import write_atomically

LAST_RUN_FILE_NAME = "last_run.json"
EMULATION_SPEEDS = (0, 1, 2, 3, 4, 8, 16, 32)


@dataclass(frozen=True)
class Hunt:
    """What the bot did before it switched to Manual."""

    bot_mode: str
    emulation_speed: int


@dataclass(frozen=True)
class Stop:
    """Why the bot has switched to Manual by itself."""

    id: str
    reason: str
    at: str


@dataclass
class LastRun:
    bot_mode: str
    emulation_speed: int
    saved_at: str = ""
    hand_back: Hunt | None = None
    stopped: Stop | None = None


def _speed_as_int(speed: float | int | str) -> int | None:
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return None
    if not value.is_integer() or int(value) not in EMULATION_SPEEDS:
        return None
    return int(value)


def load_last_run(profile_path: Path) -> LastRun | None:
    """The saved mode and speed, or None if there are none (or the file can't be used)."""
    try:
        data = json.loads((profile_path / LAST_RUN_FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    bot_mode = data.get("bot_mode")
    speed = _speed_as_int(data.get("emulation_speed"))
    if not isinstance(bot_mode, str) or not bot_mode or speed is None:
        return None
    saved_at = data.get("saved_at")
    return LastRun(
        bot_mode=bot_mode,
        emulation_speed=speed,
        saved_at=saved_at if isinstance(saved_at, str) else "",
        # Both only mean something in Manual mode.
        hand_back=_hunt_from(data.get("hand_back")) if bot_mode == "Manual" else None,
        stopped=_stop_from(data.get("stopped")) if bot_mode == "Manual" else None,
    )


def _hunt_from(data: object) -> Hunt | None:
    if not isinstance(data, dict) or not isinstance(data.get("bot_mode"), str):
        return None
    speed = _speed_as_int(data.get("emulation_speed"))
    return Hunt(data["bot_mode"], speed) if speed is not None else None


def _stop_from(data: object) -> Stop | None:
    if not isinstance(data, dict):
        return None
    values = [data.get(key) for key in ("id", "reason", "at")]
    return Stop(*values) if all(isinstance(value, str) for value in values) else None


def save_last_run(
    profile_path: Path,
    bot_mode: str,
    emulation_speed: float | int | str,
    hand_back: Hunt | None = None,
    stopped: Stop | None = None,
) -> bool:
    """
    Writes the mode and speed (atomically, so a crash never leaves half a file behind). Somebody who picks a mode for
    the next start leaves out the rest, because the reason for an earlier stop is settled then.

    :return: False if nothing was written: the speed isn't a valid one or the file can't be written.
    """
    speed = _speed_as_int(emulation_speed)
    if speed is None or not profile_path.is_dir():
        return False
    data = {
        "bot_mode": bot_mode,
        "emulation_speed": speed,
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if hand_back is not None:
        data["hand_back"] = asdict(hand_back)
    if stopped is not None:
        data["stopped"] = asdict(stopped)
    content = json.dumps(data, indent=2)
    target = profile_path / LAST_RUN_FILE_NAME
    try:
        write_atomically(target, content + "\n")
    except OSError:
        return False
    return True
