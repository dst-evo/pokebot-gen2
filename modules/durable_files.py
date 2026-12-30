"""
Replacing a file so that a crash, a power cut or a full disk never costs the version that was there.

This module only uses the standard library, so the dashboard and its control helper can use it too.
"""

import os
import re
import shutil
import threading
import time
import uuid
import weakref
from pathlib import Path

# A temporary file this old belongs to a process that died while writing it.
LEFTOVER_AGE_IN_SECONDS = 60 * 60
# The names that `_temporary_name()` gives.
TEMPORARY_NAME = re.compile(r"\..+\.\d+\.[0-9a-f]{32}\.tmp", re.DOTALL)

# Only as long as someone holds or waits for the lock, so the names of one-off files don't pile up.
_target_locks: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_target_locks_guard = threading.Lock()


def write_atomically(path: Path, content: str | bytes) -> None:
    """
    Writes `content` to a temporary file next to `path`, makes sure that it is on the disk, and swaps it in.
    Other readers and writers see either the old or the new file, never half of one.

    :raises OSError: if it could not be written. `path` is then as it was before.
    """
    if isinstance(content, str):
        content = content.encode("utf-8")
    with _lock_for(path):
        temporary = path.with_name(_temporary_name(path.name))
        try:
            with open(temporary, "xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if path.exists():
                shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            _remove_quietly(temporary)
        sync_directory(path.parent)


def sync_directory(directory: Path) -> None:
    """
    Makes sure that new names in `directory` (also those of replaced files) survive a power cut. Windows cannot do
    that, and some network drives refuse it.
    """
    if os.name == "nt":
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        # The file itself has been written and swapped in. Only how soon the disk notes its name is unknown.
        pass
    finally:
        os.close(descriptor)


def remove_leftovers(directory: Path) -> None:
    """
    Removes the temporary files of writes that a crash or a power cut interrupted. Files with any other name than
    those of `write_atomically()` are left alone.
    """
    for temporary in directory.glob(".*.tmp"):
        if TEMPORARY_NAME.fullmatch(temporary.name) is None:
            continue
        try:
            if time.time() - temporary.stat().st_mtime > LEFTOVER_AGE_IN_SECONDS:
                temporary.unlink()
        except OSError:
            continue


def _temporary_name(name: str) -> str:
    return f".{name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"


def _lock_for(path: Path) -> threading.Lock:
    """Two threads that write the same file take turns, so the one that comes last also wins."""
    with _target_locks_guard:
        return _target_locks.setdefault(os.path.abspath(path), threading.Lock())


def _remove_quietly(path: Path) -> None:
    # An error here must not hide the one that stopped the write.
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
