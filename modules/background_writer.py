"""
Writes files in a background thread, one after another, so that a slow disk does not hold up the game.

The jobs only get copies of what they write. Nothing in here may touch the emulator.
"""

import threading
from collections import deque
from typing import Callable


class BackgroundWriter:
    """
    Runs jobs in the order in which they came in.

    If the disk can't keep up, the oldest job of the same kind is dropped once `limit` of them wait, because
    a newer copy replaces an older one anyway.
    """

    def __init__(self, name: str, on_error: Callable[[str, Exception], None], limit: int = 25):
        self._jobs: deque[tuple[str, Callable[[], None]]] = deque()
        self._changed = threading.Condition()
        self._busy = False
        self._closed = False
        self._limit = limit
        self._name = name
        self._on_error = on_error
        self._thread: threading.Thread | None = None
        self.dropped = 0

    def submit(self, kind: str, job: Callable[[], None]) -> None:
        with self._changed:
            if self._closed:
                raise RuntimeError("The background writer has ended.")
            waiting = [entry for entry in self._jobs if entry[0] == kind]
            if len(waiting) >= self._limit:
                self._jobs.remove(waiting[0])
                self.dropped += 1
            self._jobs.append((kind, job))
            if self._thread is None:
                # A daemon, so that a disk that never answers can't keep the bot from ending.
                self._thread = threading.Thread(target=self._work, name=self._name, daemon=True)
                self._thread.start()
            self._changed.notify_all()

    def flush(self, timeout: float | None = None) -> bool:
        """:return: Whether everything that was waiting has been dealt with in time."""
        with self._changed:
            return self._changed.wait_for(lambda: not self._jobs and not self._busy, timeout)

    def close(self, timeout: float = 5) -> bool:
        """Finishes what is waiting. :return: Whether that worked in time."""
        finished = self.flush(timeout)
        with self._changed:
            self._closed = True
            self._changed.notify_all()
        return finished

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._jobs or self._closed)
                if not self._jobs:
                    return
                kind, job = self._jobs.popleft()
                self._busy = True
            try:
                job()
            except Exception as error:
                self._on_error(kind, error)
            finally:
                with self._changed:
                    self._busy = False
                    self._changed.notify_all()
