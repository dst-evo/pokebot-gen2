"""
Tells the user when the bot has stopped by itself, and when it hunts again.

A Discord message can get lost, for example because the network is down as well. So each alert is kept in the
profile's `alerts.json` until Discord has accepted it, and is sent again at the next start. The file also says what
has stopped the bot last, for the dashboard, which can still read it when the bot is not running.
"""

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from modules.durable_files import write_atomically

ALERTS_FILE_NAME = "alerts.json"
MAX_WAITING_ALERTS = 20

# Several threads change the file: the main thread adds alerts, and the Discord thread removes them.
_lock = threading.Lock()


def new_alert_id() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_alerts(profile_path: Path) -> dict:
    """:return: `waiting` (alerts that were not sent yet), `unresolved` and `last_error`, the latter can be `None`."""
    try:
        data = json.loads((profile_path / ALERTS_FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    waiting = data.get("waiting")
    waiting = waiting if isinstance(waiting, list) else []
    return {
        "waiting": [alert for alert in waiting if _has_texts(alert, "id", "text")],
        "unresolved": data["unresolved"] if _has_texts(data.get("unresolved"), "reason", "at") else None,
        "last_error": data["last_error"] if _has_texts(data.get("last_error"), "reason", "at") else None,
    }


def alert_for_dashboard(profile_path: Path) -> dict | None:
    """:return: What has stopped the bot, and whether the message about it still waits to be sent."""
    alerts = read_alerts(profile_path)
    unresolved = alerts["unresolved"]
    if unresolved is None:
        return None
    is_waiting = any(alert["id"] == unresolved.get("id") for alert in alerts["waiting"])
    return {"reason": unresolved["reason"], "at": unresolved["at"], "is_waiting": is_waiting}


def _has_texts(entry: object, *keys: str) -> bool:
    return isinstance(entry, dict) and all(isinstance(entry.get(key), str) for key in keys)


def _change(profile_path: Path, change: Callable[[dict], dict]) -> bool:
    """:return: Whether the file could be written. An alert must never be the reason for another problem."""
    with _lock:
        before = read_alerts(profile_path)
        after = before | change(before)
        if after == before:
            return True
        try:
            write_atomically(profile_path / ALERTS_FILE_NAME, json.dumps(after, indent=2, ensure_ascii=False) + "\n")
        except OSError:
            return False
        return True


def note_error(profile_path: Path, reason: str) -> None:
    """Keeps why the bot had to end, in case that it can't be started again."""
    _change(profile_path, lambda _: {"last_error": {"reason": reason, "at": _now()}})


def add_alert(
    profile_path: Path, reason: str, text: str, send: Callable[[str, Callable[[], None]], bool], alert_id: str
) -> None:
    """
    :param reason: What the dashboard shows until the bot hunts again.
    :param text: The message.
    :param send: Gets the text and a function that has to be called once the message has arrived. Returns False if
                 there is nowhere to send it to.
    """
    alert = {"id": alert_id, "text": text, "at": _now()}

    def change(alerts: dict) -> dict:
        others = [waiting for waiting in alerts["waiting"] if waiting["id"] != alert_id]
        return {
            "waiting": [*others, alert][-MAX_WAITING_ALERTS:],
            "unresolved": {"id": alert_id, "reason": reason, "at": alert["at"]},
        }

    _change(profile_path, change)
    _send(profile_path, alert, send)


def send_waiting_alerts(profile_path: Path, send: Callable[[str, Callable[[], None]], bool]) -> None:
    """After a start: what could not be sent before."""
    for alert in read_alerts(profile_path)["waiting"]:
        _send(profile_path, alert, send)


def resolve(profile_path: Path) -> dict | None:
    """The bot hunts again. :return: What had stopped it, or `None` if it had not been stopped."""
    unresolved = read_alerts(profile_path)["unresolved"]
    if unresolved is not None and _change(profile_path, lambda _: {"unresolved": None}):
        return unresolved
    return None


def _send(profile_path: Path, alert: dict, send: Callable[[str, Callable[[], None]], bool]) -> None:
    def forget() -> None:
        _change(
            profile_path,
            lambda alerts: {"waiting": [waiting for waiting in alerts["waiting"] if waiting["id"] != alert["id"]]},
        )

    if not send(alert["text"], forget):
        # Alerts are off, so nobody waits for this one.
        forget()
