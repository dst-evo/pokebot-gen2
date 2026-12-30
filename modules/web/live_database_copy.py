"""
Copies a stats database while the bot may be writing to it.

The copy is made with SQLite's backup, a megabyte at a time. The database is only locked while one of these
steps is read, so the bot never waits longer than that. When it writes something in between, SQLite starts
again from the beginning, so the copy is always one consistent state. To be faster than the time between two
writes, the file is read once beforehand, which brings it into the computer's memory, and the copy isn't
forced to the disk before it is complete.
"""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Callable

PAGES_PER_STEP = 256
BYTES_PER_READ = 1 << 20
# How long to try, if the bot writes so often that the copy is never finished in between.
GIVE_UP_AFTER_SECONDS = 180
# Before a step is tried again that found the database locked.
LOCKED_WAIT_SECONDS = 0.05


class DatabaseTooBusy(Exception):
    pass


def copy_live_database(source: Path, target: Path, stop_if_cancelled: Callable[[], None]) -> None:
    """
    Copies `source` to the new file `target`. `stop_if_cancelled` is called between the steps, and may raise.

    :raises DatabaseTooBusy: if it was written to again and again.
    """
    with open(source, "rb") as file:
        # Only as far as it goes now, because it may be growing.
        for _ in range(0, source.stat().st_size, BYTES_PER_READ):
            file.read(BYTES_PER_READ)
            stop_if_cancelled()

    deadline = time.monotonic() + GIVE_UP_AFTER_SECONDS

    def after_each_step(*_) -> None:
        stop_if_cancelled()
        if time.monotonic() > deadline:
            raise DatabaseTooBusy(f"{source} was written to too often.")

    with (
        closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as original,
        closing(sqlite3.connect(target)) as copy,
    ):
        copy.execute("PRAGMA synchronous = OFF")
        original.backup(copy, pages=PAGES_PER_STEP, progress=after_each_step, sleep=LOCKED_WAIT_SECONDS)
    # Not read-only: Windows can't write such a file to the disk.
    with open(target, "rb+") as file:
        os.fsync(file.fileno())
