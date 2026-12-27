"""
Optional live view of the game screen for the encounter dashboard.

The dashboard often runs as its own process (`dashboard.py`, e.g. as a separate service on a
Raspberry Pi), so it cannot read the emulator's screen directly. Instead, the two sides
talk through two small files in a folder only this user can open (`live_view_base_directory()`;
a RAM disk on most Linux systems, so this does not wear out an SD card):

- The dashboard touches `viewer` whenever a browser asks it for a frame.
- The bot, if `live_view.enable` is set in `http.yml`, checks that file's age a few times per
  second. Only while it has been touched in the last few seconds (that is, while someone
  actually has the video turned on) does it take a screenshot and write it to `frame.png`.

So with nobody watching, the cost on the bot's side is one `stat()` call per frame interval,
and with the setting off (the default) there is no cost at all. While someone watches, the bot
only encodes and writes a frame when the screen has changed (it only refreshes the file's time
now and then, so the dashboard knows it is still running).

The dashboard's Play page gets the frames as one long-lived stream (`live_view_stream`), which
only sends a frame when it differs from the last one sent.
"""

import asyncio

import os
import re
import stat
import tempfile
import time
from pathlib import Path

# How long after the last request from a dashboard the bot keeps writing frames.
VIEWER_TIMEOUT_SECONDS = 10
# A frame older than this is not served (the bot is stopped, paused, or has live view off.)
FRAME_MAX_AGE_SECONDS = 15
# The dashboard only touches the viewer file this often, however many browsers are watching.
TOUCH_INTERVAL_SECONDS = 1
# While the screen does not change, the bot refreshes the frame file's time this often.
UNCHANGED_REFRESH_SECONDS = 5
# The most frames per second the Play page's stream sends.
MAX_STREAM_FPS = 30


# Set by the systemd services (a `RuntimeDirectory=` both of them share.)
DIRECTORY_ENVIRONMENT_VARIABLE = "POKEBOT_LIVE_VIEW_DIRECTORY"


class LiveViewDirectoryError(OSError):
    """The live-view folder exists but others could reach it, so it is not used."""


def _check_private_directory(path: Path) -> None:
    """
    Creates `path` (only for this user) if needed, and makes sure that nobody else could have put
    it there for us: it must be a real folder (not a symlink) that belongs to this user, which
    no other user can write to.
    """
    try:
        path.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise LiveViewDirectoryError(f"The live view folder {path} is not a folder (or is a symlink).")
    if hasattr(os, "getuid"):
        if info.st_uid != os.getuid():
            raise LiveViewDirectoryError(f"The live view folder {path} belongs to another user.")
        if info.st_mode & 0o022:
            raise LiveViewDirectoryError(f"Other users can write to the live view folder {path}.")


def live_view_base_directory() -> Path:
    """
    The folder that holds one sub-folder per profile, in this order:
    `$POKEBOT_LIVE_VIEW_DIRECTORY` (the Pi's services set it to `/run/pokebot-live-view`),
    `$XDG_RUNTIME_DIR/pokebot-live-view` (Linux desktops), or a folder named after this user in
    the system's temporary directory. Raises `LiveViewDirectoryError` if the folder is unsafe.
    """
    if os.environ.get(DIRECTORY_ENVIRONMENT_VARIABLE):
        base = Path(os.environ[DIRECTORY_ENVIRONMENT_VARIABLE])
    elif os.environ.get("XDG_RUNTIME_DIR"):
        base = Path(os.environ["XDG_RUNTIME_DIR"]) / "pokebot-live-view"
    elif hasattr(os, "getuid"):
        base = Path(tempfile.gettempdir()) / f"pokebot-live-view-{os.getuid()}"
    else:
        # Windows: the temporary directory already belongs to this user only.
        base = Path(tempfile.gettempdir()) / "pokebot-live-view"
    _check_private_directory(base)
    return base


def live_view_directory(profile_name: str) -> Path:
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", profile_name) or "default"
    return live_view_base_directory() / safe_name


class LiveViewReader:
    """The dashboard's side: asks for frames and reads the newest one."""

    def __init__(self, profile_name: str):
        self._profile_name = profile_name
        self._directory: Path | None = None
        self._last_touch = 0.0

    def _get_directory(self) -> Path | None:
        # Looked up (and checked) on first use, so an unsafe folder only turns off the video.
        if self._directory is None:
            try:
                self._directory = live_view_directory(self._profile_name)
            except OSError:
                return None
        return self._directory

    def get_frame(self) -> tuple[bytes, float] | None:
        """
        Marks that someone is watching, and returns the newest frame (PNG data) and its age in
        seconds, or `None` if there is no recent one.
        """
        directory = self._get_directory()
        if directory is None:
            return None
        now = time.time()
        if now - self._last_touch >= TOUCH_INTERVAL_SECONDS:
            self._last_touch = now
            try:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                (directory / "viewer").touch()
            except OSError:
                pass

        frame_path = directory / "frame.png"
        try:
            age = now - frame_path.stat().st_mtime
            if age > FRAME_MAX_AGE_SECONDS:
                return None
            return frame_path.read_bytes(), max(0.0, age)
        except OSError:
            return None


class LiveViewWriter:
    """The bot's side: writes a screenshot every `1 / fps` seconds while a dashboard is watching."""

    def __init__(self, profile_name: str, fps: float):
        self._directory = live_view_directory(profile_name)
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._viewer_path = self._directory / "viewer"
        self._frame_path = self._directory / "frame.png"
        self._temporary_path = self._directory / f"frame.{os.getpid()}.tmp"
        self._interval = 1 / fps
        self._next_check = 0.0
        self._last_pixels: bytes | None = None
        self._last_write = 0.0

    def is_watched(self, now: float) -> bool:
        try:
            return now - self._viewer_path.stat().st_mtime < VIEWER_TIMEOUT_SECONDS
        except OSError:
            return False

    def on_frame(self, emulator) -> None:
        """Called by the main loop once per emulated frame; returns at once most of the time."""
        now = time.monotonic()
        if now < self._next_check:
            return
        self._next_check = now + self._interval
        if not self.is_watched(time.time()):
            return
        try:
            # `get_screenshot()` also works with video output turned off (e.g. `--no-video`.)
            screenshot = emulator.get_screenshot()
            pixels = screenshot.tobytes()
            if pixels == self._last_pixels and self._frame_path.exists():
                # Nothing changed: skip encoding, only show now and then that the bot is still there.
                if now - self._last_write >= UNCHANGED_REFRESH_SECONDS:
                    os.utime(self._frame_path)
                    self._last_write = now
                return
            screenshot.save(self._temporary_path, format="PNG")
            os.replace(self._temporary_path, self._frame_path)
            self._last_pixels = pixels
            self._last_write = now
        except OSError:
            pass


def live_view_response(frame: tuple[bytes, float] | None):
    """An HTTP response with the newest frame, or 404 if the bot is not sending any (live view
    off, or the bot stopped.)"""
    from aiohttp import web

    if frame is None:
        return web.Response(status=404, text="No live view frame", headers={"Cache-Control": "no-store"})
    png_data, age = frame
    return web.Response(
        body=png_data,
        content_type="image/png",
        headers={"Cache-Control": "no-store", "X-Frame-Age": f"{age:.2f}"},
    )


async def live_view_stream(request, reader: LiveViewReader, fps: float):
    """
    Streams frames to the browser as multipart parts over one connection, and only when the
    picture has changed. Each part has a `Content-Length`, so the page can read the
    stream with `fetch()` and draw the frames on a canvas. Ends when the browser goes away.
    """
    from aiohttp import web

    fps = max(1.0, min(float(fps), MAX_STREAM_FPS))
    response = web.StreamResponse(
        headers={
            # Not `multipart/x-mixed-replace`, although the parts look like it: WebKit (Safari, and every
            # browser on an iPhone) cancels a `fetch()` of that type with "Load failed".
            "Content-Type": "application/octet-stream",
            "Cache-Control": "no-store",
            # Asks a reverse proxy (such as nginx) in front of the dashboard not to buffer the stream.
            "X-Accel-Buffering": "no",
        }
    )
    await response.prepare(request)
    last_sent = None
    # The first empty part goes out straight away: the page then says "No picture" at once while
    # the bot sends none, instead of "Connecting…" until the first keep-alive.
    last_keepalive = time.monotonic() - 5
    try:
        while True:
            frame = await asyncio.to_thread(reader.get_frame)
            now = time.monotonic()
            if frame is not None and frame[0] != last_sent:
                png_data, age = frame
                header = (
                    "--frame\r\nContent-Type: image/png\r\n"
                    f"Content-Length: {len(png_data)}\r\nX-Frame-Age: {age:.2f}\r\n\r\n"
                )
                await response.write(header.encode() + png_data + b"\r\n")
                last_sent = png_data
                last_keepalive = now
            elif now - last_keepalive >= 5:
                # An empty part now and then: lets the page tell a still picture from a lost connection,
                # and makes the server notice a browser that went away.
                status = "waiting" if frame is None else "unchanged"
                await response.write(
                    f"--frame\r\nContent-Type: text/plain\r\nContent-Length: {len(status)}\r\n\r\n{status}\r\n".encode()
                )
                last_keepalive = now
            await asyncio.sleep(1 / fps)
    except ConnectionResetError:
        pass
    return response
