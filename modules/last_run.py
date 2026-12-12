"""
The bot mode and emulation speed the bot last ran with, per profile.

Whenever the mode or the speed changes (from the GUI, the HTTP API, the dashboard or the bot
itself, such as switching to Manual after a shiny), they are written to `last_run.json` in the
profile folder. Started with `--resume`, the bot picks them up again instead of the
`--bot-mode` and `--emulation-speed` it was given, so a restart carries on where it stopped.

This module only uses the standard library, so the dashboard's control helper can use it too.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

LAST_RUN_FILE_NAME = "last_run.json"
EMULATION_SPEEDS = (0, 1, 2, 3, 4, 8, 16, 32)


@dataclass
class LastRun:
    bot_mode: str
    emulation_speed: int
    saved_at: str = ""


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
    return LastRun(bot_mode=bot_mode, emulation_speed=speed, saved_at=saved_at if isinstance(saved_at, str) else "")


def save_last_run(profile_path: Path, bot_mode: str, emulation_speed: float | int | str) -> bool:
    """
    Writes the mode and speed (atomically, so a crash never leaves half a file behind).

    :return: False if nothing was written: the speed isn't a valid one or the file can't be written.
    """
    speed = _speed_as_int(emulation_speed)
    if speed is None or not profile_path.is_dir():
        return False
    content = json.dumps(
        {
            "bot_mode": bot_mode,
            "emulation_speed": speed,
            "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
        indent=2,
    )
    target = profile_path / LAST_RUN_FILE_NAME
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        return True
    except OSError:
        return False
    finally:
        temporary.unlink(missing_ok=True)
