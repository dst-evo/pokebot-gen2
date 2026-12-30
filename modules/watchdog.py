"""
Tells systemd that the main loop is still running, so that it can restart a bot that hangs (`WatchdogSec`).

Without systemd (or if the service does not ask for it), nothing in here does anything.
"""

import faulthandler
import os
import socket
import threading
import time

SECONDS_BETWEEN_HEARTBEATS = 20
# Longer than a write to the stats database waits for another program. After this, no more heartbeats are sent, and
# systemd restarts the bot once its own limit is over as well.
SECONDS_UNTIL_STALE = 45


class Watchdog:
    def __init__(self, address: str | None):
        """:param address: The socket on which systemd waits for messages, from `NOTIFY_SOCKET`."""
        self._address = address
        self._last_frame: float | None = None

    def on_frame(self) -> None:
        """Call this after each frame, when it is certain that the main loop really gets on."""
        is_first = self._last_frame is None
        self._last_frame = time.monotonic()
        if is_first and self._address:
            _print_stacks_on_abort()
            self._notify("READY=1")
            threading.Thread(target=self._send_heartbeats, name="Watchdog", daemon=True).start()

    def is_alive(self) -> bool:
        return self._last_frame is not None and time.monotonic() - self._last_frame < SECONDS_UNTIL_STALE

    def _send_heartbeats(self) -> None:
        while True:
            if self.is_alive():
                self._notify("WATCHDOG=1")
            time.sleep(SECONDS_BETWEEN_HEARTBEATS)

    def _notify(self, message: str) -> None:
        # A leading @ stands for a socket without a file.
        address = "\0" + self._address[1:] if self._address.startswith("@") else self._address
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as connection:
                connection.settimeout(5)
                connection.sendto(message.encode(), address)
        except OSError:
            # Systemd will notice that nothing came.
            pass


def _print_stacks_on_abort() -> None:
    """Systemd ends a hanging process with SIGABRT. Its log then says where the bot was stuck."""
    try:
        faulthandler.enable()
    except (OSError, ValueError, RuntimeError):
        pass


# Taken out of the environment, so that ffmpeg and other programs that the bot starts don't get it.
watchdog = Watchdog(os.environ.pop("NOTIFY_SOCKET", None))
