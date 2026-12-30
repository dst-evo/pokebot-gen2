"""
Pictures of the stream overlay page for the bot's own stream (`modules/stream_output.py`).

OBS shows the overlay in a Browser Source. Without OBS, a headless Chromium opens the same page
(`/stream-overlay` on the bot's HTTP server) and takes a picture of it once a second. The part where
the game goes is transparent, so ffmpeg can lay the picture over the game.

The bot talks to Chromium through two pipes (`--remote-debugging-pipe`), not a network port, so no
other program can control the browser. If Chromium ends or stops answering, it is started again; the
stream shows the last picture until then.
"""

import base64
import io
import itertools
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import IO

from PIL import Image

from modules.console import console

BROWSER_NAMES = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome")

# The overlay page is laid out for 1920x1080, with the game's window in the top left corner.
PAGE_HEIGHT = 1080
GAME_WINDOW = (960, 864)
PAGE_COLOR = (9, 20, 37)

PICTURE_INTERVAL_SECONDS = 1
MEMORY_CHECK_SECONDS = 60
# A browser whose memory has grown by more than this is replaced by a new one, long before a small computer
# runs out of it. Compared with its own beginning, because that depends on the computer (about 1.2 GB on a
# PC, with what its processes share counted once for each.)
MEMORY_GROWTH_LIMIT_MB = 1000
# The browser's own files, in the temporary folder. The bot's process ID follows.
FOLDER_PREFIX = "pokebot-overlay-"
# How long Chromium gets to answer (starting takes the longest on a small computer.)
ANSWER_TIMEOUT_SECONDS = 30
RETRY_DELAYS = (2, 5, 10, 30, 60)
STABLE_AFTER_SECONDS = 60
STOP_TIMEOUT_SECONDS = 5
# Chromium's messages can be long.
MAX_REASON_LENGTH = 300
# `--remote-debugging-pipe` reads commands from file descriptor 3 and answers on 4. The bot's own ends
# are moved out of the way of those two.
FIRST_FREE_DESCRIPTOR = 10
LAUNCH_SCRIPT = 'commands=$1; answers=$2; shift 2; exec "$@" 3<"/dev/fd/$commands" 4>"/dev/fd/$answers"'


class OverlayError(RuntimeError):
    """Chromium ended, stopped answering, or could not show the overlay page."""


def find_browser() -> str | None:
    """:return: The first installed Chromium or Chrome, or `None`."""
    return next((found for name in BROWSER_NAMES if (found := shutil.which(name))), None)


def remove_abandoned_folders() -> None:
    """Removes the browser folders of bots that ended without tidying up (killed, or on SIGTERM.)"""
    for folder in Path(tempfile.gettempdir()).glob(f"{FOLDER_PREFIX}*"):
        process_id = folder.name.removeprefix(FOLDER_PREFIX).split("-")[0]
        if not process_id.isdigit():
            continue
        try:
            os.kill(int(process_id), 0)
        except ProcessLookupError:
            shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass  # still running, as another user


def process_tree_memory(process_id: int) -> tuple[int, int] | None:
    """
    :return: The resident memory (in MB) of a process and all its descendants added up, and how many processes
             that are. `None` if the system doesn't tell (only Linux has `/proc`) or the process has ended.
    """
    parents = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            # The name in parentheses can contain anything, so count from its end: state, parent, ...
            parents[int(stat.parent.name)] = int(stat.read_text(errors="replace").rpartition(")")[2].split()[1])
        except (OSError, IndexError, ValueError):
            continue  # It has just ended.
    if process_id not in parents:
        return None
    tree = {process_id}
    while found := {child for child, parent in parents.items() if parent in tree} - tree:
        tree |= found
    pages = 0
    for member in tree:
        try:
            pages += int(Path(f"/proc/{member}/statm").read_text().split()[1])
        except (OSError, IndexError, ValueError):
            continue
    return pages * os.sysconf("SC_PAGE_SIZE") // 1_000_000, len(tree)


def empty_overlay(width: int, height: int) -> bytes:
    """What the stream shows until the page has loaded: only the page's colour around the game."""
    picture = Image.new("RGBA", (width, height), (*PAGE_COLOR, 255))
    window = tuple(side * height // PAGE_HEIGHT for side in GAME_WINDOW)
    picture.paste((0, 0, 0, 0), (0, 0, *window))
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    return buffer.getvalue()


def _pipe() -> tuple[int, int]:
    """A pipe whose ends are not 3 or 4, see `LAUNCH_SCRIPT`."""
    # Windows has no fcntl. The overlay doesn't run there, but this module still has to load.
    import fcntl

    ends = os.pipe()
    try:
        return tuple(fcntl.fcntl(end, fcntl.F_DUPFD_CLOEXEC, FIRST_FREE_DESCRIPTOR) for end in ends)
    finally:
        for end in ends:
            os.close(end)


class Browser:
    """One running Chromium with the overlay page open."""

    def __init__(self, path: str, url: str, width: int, height: int, stop_event: threading.Event):
        self._stop_event = stop_event
        self._ids = itertools.count(1)
        self._received = bytearray()
        self._session: str | None = None
        self._loaded: set[str] = set()
        self._user_data = tempfile.TemporaryDirectory(
            prefix=f"{FOLDER_PREFIX}{os.getpid()}-", ignore_cleanup_errors=True
        )
        self._log_path = Path(self._user_data.name) / "pokebot-browser.log"
        self._process: subprocess.Popen | None = None
        self._commands: IO[bytes] | None = None
        self._answers: int | None = None
        try:
            self._launch(path)
            self._open_page(url, width, height)
        except BaseException:
            self.close()
            raise

    def _launch(self, path: str) -> None:
        commands_read, commands_write = _pipe()
        answers_read, answers_write = _pipe()
        self._commands = os.fdopen(commands_write, "wb", buffering=0)
        self._answers = answers_read
        arguments = [
            path,
            "--headless",
            "--remote-debugging-pipe",
            f"--user-data-dir={self._user_data.name}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-extensions",
            "--disable-gpu",
            "--mute-audio",
        ]
        if os.geteuid() == 0:
            # Chromium refuses to start as root with its sandbox on.
            arguments.append("--no-sandbox")
        try:
            with self._log_path.open("wb") as log:
                self._process = subprocess.Popen(
                    ["/bin/sh", "-c", LAUNCH_SCRIPT, "sh", str(commands_read), str(answers_write), *arguments],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=log,
                    pass_fds=(commands_read, answers_write),
                    start_new_session=True,
                )
        except OSError as error:
            raise OverlayError(f"The browser could not start: {error}") from error
        finally:
            os.close(commands_read)
            os.close(answers_write)

    def _open_page(self, url: str, width: int, height: int) -> None:
        target = self._call("Target.createTarget", {"url": "about:blank"})["targetId"]
        self._session = self._call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        self._call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
        )
        self._call("Page.enable", {})
        self._call("Page.setLifecycleEventsEnabled", {"enabled": True})
        navigation = self._call("Page.navigate", {"url": url})
        if navigation.get("errorText"):
            # Otherwise the stream would show the browser's own error page.
            raise OverlayError(f"The overlay page did not load ({navigation['errorText']}).")
        # Chromium takes no pictures while it still switches from the blank page to this one.
        deadline = time.monotonic() + ANSWER_TIMEOUT_SECONDS
        while navigation["loaderId"] not in self._loaded:
            self._next_message(deadline)
        # Only now: opening the page resets it. Without it, the game's window would be white.
        self._call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})

    def take_picture(self) -> bytes:
        """:return: The page as a PNG, transparent where the game goes."""
        answer = self._call("Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True})
        return base64.b64decode(answer["data"])

    def memory(self) -> tuple[int, int] | None:
        """:return: The memory (in MB) of all the browser's processes, and how many there are, if known."""
        return process_tree_memory(self._process.pid)

    def _call(self, method: str, parameters: dict) -> dict:
        call_id = next(self._ids)
        message = {"id": call_id, "method": method, "params": parameters}
        if self._session is not None:
            message["sessionId"] = self._session
        try:
            self._commands.write(json.dumps(message).encode() + b"\0")
        except OSError as error:
            raise OverlayError(self._why_it_ended()) from error
        deadline = time.monotonic() + ANSWER_TIMEOUT_SECONDS
        while True:
            answer = self._next_message(deadline)
            if answer.get("id") != call_id:
                continue  # an event, or a late answer
            if "error" in answer:
                raise OverlayError(f"{method}: {answer['error'].get('message')}")
            return answer["result"]

    def _next_message(self, deadline: float) -> dict:
        while (end := self._received.find(b"\0")) < 0:
            if self._stop_event.is_set():
                raise OverlayError("The stream stopped.")
            if time.monotonic() > deadline:
                raise OverlayError("The browser stopped answering.")
            readable, _, _ = select.select([self._answers], [], [], 0.25)
            if not readable:
                continue
            data = os.read(self._answers, 1 << 20)
            if not data:
                raise OverlayError(self._why_it_ended())
            self._received += data
        message = json.loads(self._received[:end])
        del self._received[: end + 1]
        if message.get("method") == "Page.lifecycleEvent" and message["params"]["name"] == "load":
            self._loaded.add(message["params"]["loaderId"])
        return message

    def _why_it_ended(self) -> str:
        """Chromium's own reason, such as a sandbox that the system doesn't allow."""
        lines = self._log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        reason = next((line for line in lines if "FATAL" in line), lines[-1] if lines else "")
        return f"The browser ended. {reason[:MAX_REASON_LENGTH]}".strip()

    def close(self) -> None:
        # Chromium also ends by itself once its command pipe closes, such as when the bot is killed.
        if self._commands is not None:
            self._commands.close()
        if self._process is not None:
            try:
                self._process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                os.killpg(self._process.pid, signal.SIGKILL)
                self._process.wait()
        if self._answers is not None:
            os.close(self._answers)
            self._answers = None
        self._user_data.cleanup()


class OverlayPictures:
    """Keeps `latest` up to date with a picture of the overlay, from a thread of its own."""

    def __init__(self, browser_path: str, url: str, width: int, height: int):
        self._browser_path = browser_path
        self._url = url
        self._size = (width, height)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name="Stream overlay", daemon=True)
        # Read by the stream's thread (a reference swap is atomic.)
        self.latest = empty_overlay(width, height)
        # Why there is no new picture, or an empty string.
        self.problem = "The overlay is loading."
        self._latest_time: float | None = None
        self._memory: tuple[int, int] | None = None
        self._browser_restarts = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2 * STOP_TIMEOUT_SECONDS)

    def status(self) -> dict:
        """For the HTTP API: how old the newest picture is, and what the browser needs."""
        age = None if self._latest_time is None else round(time.monotonic() - self._latest_time, 1)
        memory, processes = self._memory or (None, None)
        return {
            "picture_age_seconds": age,
            "browser_memory_mb": memory,
            "browser_processes": processes,
            "browser_restarts": self._browser_restarts,
        }

    def _run(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                remove_abandoned_folders()
                self._take_pictures()
            except Exception as error:
                # Whatever it is, the stream goes on with the last picture, and this thread has to go on too.
                if self._stop_event.is_set():
                    return
                reason = (
                    str(error) if isinstance(error, (OverlayError, OSError)) else f"{type(error).__name__}: {error}"
                )
                if time.monotonic() - started >= STABLE_AFTER_SECONDS:
                    failures = 0
                delay = RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)]
                failures += 1
                self._browser_restarts += 1
                self._memory = None
                self.problem = f"Overlay: {reason} Trying again in {delay} s."
                console.print(f"Stream: {self.problem}", style="yellow", markup=False, highlight=False)
                self._stop_event.wait(delay)

    def _take_pictures(self) -> None:
        browser = Browser(self._browser_path, self._url, *self._size, self._stop_event)
        try:
            next_picture = time.monotonic()
            next_memory_check = next_picture + MEMORY_CHECK_SECONDS
            least_memory = None
            while not self._stop_event.is_set():
                self.latest = browser.take_picture()
                self._latest_time = time.monotonic()
                self.problem = ""
                if self._latest_time >= next_memory_check:
                    next_memory_check = self._latest_time + MEMORY_CHECK_SECONDS
                    self._memory = browser.memory()
                    if self._memory is not None:
                        least_memory = min(least_memory or self._memory[0], self._memory[0])
                        if self._memory[0] - least_memory > MEMORY_GROWTH_LIMIT_MB:
                            raise OverlayError(
                                f"The browser's memory has grown from {least_memory} to {self._memory[0]} MB."
                            )
                next_picture = max(next_picture + PICTURE_INTERVAL_SECONDS, time.monotonic())
                self._stop_event.wait(next_picture - time.monotonic())
        finally:
            browser.close()
