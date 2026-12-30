"""
The game's picture for `/stream_video`, as a stream of PNG files that browsers and OBS can show.

All viewers share one picture. While there is at least one, a task asks the main thread for a copy of the
screen in between two frames (so that a picture never mixes two of them), turns it into a PNG on a thread of
its own (so that other requests don't have to wait) and keeps only the newest. A viewer that is slower than
the others misses pictures instead of getting old ones.
"""

import asyncio
import io
import re
from typing import Awaitable, Callable

from aiohttp import web
from PIL import Image

from modules.console import console

DEFAULT_FPS = 30
MAXIMUM_FPS = 60
# How often a viewer's connection is checked while there is no picture, such as with video turned off.
CHECK_INTERVAL_SECONDS = 1
# How long to wait before trying again after a picture could not be made.
ERROR_DELAY_SECONDS = 1


def parse_fps(value: str | None) -> int:
    """
    :param value: The `fps` parameter of a request, or `None` if it has none.
    :raises ValueError: If it is not a whole number from 1 to 60.
    """
    if value is None:
        return DEFAULT_FPS
    if not re.fullmatch(r"[0-9]{1,3}", value) or not 1 <= int(value) <= MAXIMUM_FPS:
        raise ValueError(f"`fps` must be a whole number from 1 to {MAXIMUM_FPS}.")
    return int(value)


def _encode(image: Image.Image) -> bytes:
    png_data = io.BytesIO()
    image.save(png_data, format="PNG")
    return png_data.getvalue()


class SharedVideo:
    """The newest picture, for any number of viewers. Belongs to the HTTP server's event loop."""

    def __init__(self, capture: Callable[[], Awaitable[Image.Image | None]]):
        """:param capture: Copies the screen on the main thread. `None` means that there is no picture."""
        self._capture = capture
        self._viewers: list[int] = []
        self._task: asyncio.Task | None = None
        self._picture = b""
        self._number = 0
        self._new_picture = asyncio.Event()

    async def _make_pictures(self) -> None:
        loop = asyncio.get_running_loop()
        previous_pixels = None
        last_error = None
        while self._viewers:
            started = loop.time()
            interval = 1 / max(self._viewers)
            try:
                image = await self._capture()
                if image is not None:
                    pixels = image.tobytes()
                    if pixels != previous_pixels:
                        self._picture = await asyncio.to_thread(_encode, image)
                        previous_pixels = pixels
                    self._number += 1
                    # Wakes everyone who waits now. Later ones wait for the next picture.
                    self._new_picture.set()
                    self._new_picture = asyncio.Event()
            except Exception as error:
                interval = ERROR_DELAY_SECONDS
                if repr(error) != last_error:
                    last_error = repr(error)
                    console.print_exception()
            await asyncio.sleep(max(0.0, started + interval - loop.time()))

    async def _next_picture(self, last_number: int) -> tuple[int, bytes] | None:
        """:return: A picture that is newer than the given one, or `None` if there is none for a while."""
        if self._number == last_number:
            try:
                await asyncio.wait_for(self._new_picture.wait(), CHECK_INTERVAL_SECONDS)
            except TimeoutError:
                return None
        return self._number, self._picture

    async def stream(self, request: web.Request, fps: int) -> web.StreamResponse:
        """Sends pictures until the viewer goes away."""
        response = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame"})
        await response.prepare(request)
        loop = asyncio.get_running_loop()
        self._viewers.append(fps)
        try:
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._make_pictures())
            # Not the picture that is left from the last viewer.
            number = self._number
            while request.transport is not None and not request.transport.is_closing():
                started = loop.time()
                newest = await self._next_picture(number)
                if newest is None:
                    continue
                number, picture = newest
                await response.write(b"\r\n--frame\r\nContent-Type: image/png\r\n\r\n" + picture)
                await asyncio.sleep(max(0.0, started + 1 / fps - loop.time()))
        except ConnectionError:
            pass  # The viewer has gone away.
        finally:
            self._viewers.remove(fps)
        return response
