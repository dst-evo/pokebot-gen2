"""
Writes optional records (the fight log) to the stats database from a thread of its own, so that a locked database or
a slow disk never holds up the game. What the bot cannot do without is written by `StatsDatabase` itself.
"""

import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from pathlib import Path
from typing import Callable

from modules.console import console
from modules.shutdown import on_shutdown

Job = Callable[[sqlite3.Connection], None]

MAX_WAITING_JOBS = 1000
RETRY_DELAY_SECONDS = 1.0
# Another bot's write takes milliseconds, so say something only if it goes on for longer.
REPORT_AFTER_SECONDS = 30.0
CLOSE_TIMEOUT_SECONDS = 5.0
# Problems that can go away: the database is in use, or the disk is full or not accessible for a while.
_TEMPORARY_ERRORS = (
    "SQLITE_BUSY",
    "SQLITE_LOCKED",
    "SQLITE_FULL",
    "SQLITE_IOERR",
    "SQLITE_CANTOPEN",
    "SQLITE_READONLY",
)


def _is_temporary(error: Exception) -> bool:
    return (getattr(error, "sqlite_errorname", None) or "").startswith(_TEMPORARY_ERRORS)


class BackgroundWriter:
    """Runs jobs one after the other, in the order in which they were submitted."""

    def __init__(self, path: Path, name: str, record_loss: Callable[[sqlite3.Connection, int], None]):
        """
        :param name: What the user knows these records as.
        :param record_loss: Notes in the database how many jobs were lost, once it can be written to again.
        """
        self._path = path
        self._name = name
        self._record_loss = record_loss
        # Guards everything below. The jobs themselves run outside of it.
        self._changed = threading.Condition()
        # A job stays in here until it is committed (or given up.)
        self._jobs: deque[Job] = deque()
        self._lost = 0
        self._closing = False
        self._thread: threading.Thread | None = None

    def submit(self, job: Job, *, required: bool = False) -> None:
        """
        Never waits for the database.

        :param job: Called with a connection that is in a transaction. If that has to be rolled back, the job is
                    called again.
        :param required: Whether to take it even if too many jobs are waiting. Only for rare ones that change what
                         earlier jobs have written.
        """
        with self._changed:
            if self._closing or (len(self._jobs) >= MAX_WAITING_JOBS and not required):
                self._lost += 1
                return
            self._jobs.append(job)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=f"{self._name} writer", daemon=True)
                self._thread.start()
                # The bot ends with `os._exit()`, which does not wait for threads or `atexit` handlers.
                on_shutdown(f"The {self._name}", lambda seconds: self.close(min(seconds, CLOSE_TIMEOUT_SECONDS)))
            self._changed.notify_all()

    def flush(self, timeout: float) -> bool:
        """:return: Whether everything submitted so far has been dealt with in time."""
        with self._changed:
            return self._changed.wait_for(lambda: not self._jobs, timeout)

    def close(self, timeout: float = CLOSE_TIMEOUT_SECONDS) -> None:
        """Waits for the remaining jobs, but no longer than `timeout`, so that a lock cannot keep the bot from ending."""
        with self._changed:
            if self._closing:
                return
            self._closing = True
            self._changed.notify_all()
        if not self.flush(timeout):
            console.print(f"[yellow]The last entries of the {self._name} could not be saved.[/]")

    def _run(self) -> None:
        failing_since: float | None = None
        reported = False
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._jobs or self._closing)
                if not self._jobs:
                    return
                batch, lost = list(self._jobs), self._lost
            error = self._write(batch, lost)
            if error is not None and not _is_temporary(error) and len(batch) > 1:
                # Find the job that does not work, so that the others are not lost with it.
                batch = batch[:1]
                error = self._write(batch, lost)

            if error is None or not _is_temporary(error):
                self._finish(len(batch), lost, error)
                if reported and error is None:
                    console.print(f"[green]The {self._name} can be saved again.[/]")
                failing_since, reported = None, False
                continue

            failing_since = failing_since or time.monotonic()
            if not reported and time.monotonic() - failing_since >= REPORT_AFTER_SECONDS:
                console.print(f"[yellow]The {self._name} cannot be saved right now ({error}). Trying again.[/]")
                reported = True
            # Not `_changed`, as new jobs would end the wait.
            time.sleep(RETRY_DELAY_SECONDS)

    def _finish(self, job_count: int, recorded_losses: int, error: Exception | None) -> None:
        with self._changed:
            for _ in range(job_count):
                self._jobs.popleft()
            if error is None:
                self._lost -= recorded_losses
            else:
                self._lost += job_count
            self._changed.notify_all()
        if error is not None:
            console.print(f"[yellow]An entry of the {self._name} could not be saved: {error!r}[/]")
        elif recorded_losses:
            console.print(f"[yellow]{recorded_losses} entries of the {self._name} were lost.[/]")

    def _write(self, jobs: list[Job], lost: int) -> Exception | None:
        """:return: What went wrong, in which case nothing has been written."""
        try:
            # `mode=rw`: a database that is gone must not come back as an empty file.
            uri = self._path.resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=RETRY_DELAY_SECONDS)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                for job in jobs:
                    job(connection)
                if lost:
                    self._record_loss(connection, lost)
                connection.commit()
            return None
        except Exception as error:
            return error
