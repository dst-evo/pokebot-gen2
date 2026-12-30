"""
Runs the control helper's work on profiles (measuring, copying and moving folders) outside its event
loop, so the Settings page gets its answers while a large profile is copied.

- Reading runs in a few threads, so many open pages can't start unlimited disk scans.
- Copying a profile runs one at a time.
- A profile that is being changed is locked: another change of it waits for a moment and is then refused.
"""

import asyncio
import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable

from modules.web.control import ConfigError

READING_THREADS = 2
CHANGING_THREADS = 2
# How long a change waits for another one of the same profile. Shorter than the dashboard waits for an answer.
BUSY_WAIT_SECONDS = 5


class ProfileTasks:
    def __init__(self):
        self._reading = ThreadPoolExecutor(READING_THREADS, "profiles-read")
        self._changing = ThreadPoolExecutor(CHANGING_THREADS, "profiles-change")
        self._copying = ThreadPoolExecutor(1, "profiles-copy")
        self._busy: set[str] = set()
        self._changed = asyncio.Condition()
        self._running: set[asyncio.Task] = set()
        self._cancel_events: set[threading.Event] = set()
        self._closing = False

    async def read(self, function: Callable, *args):
        return await asyncio.get_running_loop().run_in_executor(self._reading, function, *args)

    async def change(self, names: Iterable[str], function: Callable, *args):
        """Runs `function(*args)` in a thread, while nothing else changes the profiles `names`."""

        async def run():
            return await asyncio.get_running_loop().run_in_executor(self._changing, function, *args)

        return await self.change_with(names, run)

    async def copy(self, names: Iterable[str], function: Callable, *args):
        """
        Like `change()`, for long copies: `function` also gets `is_cancelled=`, a function that it calls
        regularly, and that says when to give up (the request was cancelled, or the helper is stopping).
        """
        cancelled = threading.Event()
        self._cancel_events.add(cancelled)

        async def run():
            def work():
                return function(*args, is_cancelled=cancelled.is_set)

            return await asyncio.get_running_loop().run_in_executor(self._copying, work)

        try:
            return await self.change_with(names, run)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        finally:
            # The set only keeps what close() may still have to cancel; a cancelled one already is.
            self._cancel_events.discard(cancelled)

    async def change_with(self, names: Iterable[str], run: Callable):
        """
        Awaits `run()` while nothing else changes the profiles `names`. A thread can't be stopped from
        outside, so the profiles stay locked until it is finished, even if the request is cancelled.
        """

        async def locked():
            async with self._lock(names):
                return await run()

        task = asyncio.create_task(locked())
        self._running.add(task)
        task.add_done_callback(self._forget)
        return await asyncio.shield(task)

    def _forget(self, task: asyncio.Task) -> None:
        self._running.discard(task)
        if not task.cancelled():
            # Marks the error as seen: nobody waits for it any more if the request was cancelled.
            task.exception()

    @contextlib.asynccontextmanager
    async def _lock(self, names: Iterable[str]):
        # Names that only differ in case are the same folder on Windows and macOS.
        wanted = {str(name).strip().casefold(): str(name).strip() for name in names if name}
        async with self._changed:
            try:
                await asyncio.wait_for(
                    self._changed.wait_for(lambda: self._closing or not self._busy & wanted.keys()),
                    BUSY_WAIT_SECONDS,
                )
            except asyncio.TimeoutError:
                busy = next((name for key, name in wanted.items() if key in self._busy), "")
                raise ConfigError(
                    f"'{busy}' is being copied or changed right now. Try again when that is finished.", 409
                ) from None
            if self._closing:
                raise ConfigError("The control helper is stopping. Try again in a moment.", 503)
            self._busy |= wanted.keys()
        try:
            yield
        finally:
            async with self._changed:
                self._busy -= wanted.keys()
                self._changed.notify_all()

    async def close(self) -> None:
        """Gives up running copies, and waits for the other changes, which are short."""
        self._closing = True
        for event in list(self._cancel_events):
            event.set()
        async with self._changed:
            self._changed.notify_all()
        if self._running:
            await asyncio.wait(list(self._running))
        for pool in (self._reading, self._changing, self._copying):
            pool.shutdown(wait=False, cancel_futures=True)
