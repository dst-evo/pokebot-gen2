"""Keep the bot and the Time Capsule from opening the same live profile."""

import errno
import os
from pathlib import Path
from typing import BinaryIO

from modules.exceptions import PrettyException


class ProfileBusy(PrettyException):
    pass


def lock_profile(directory: Path) -> BinaryIO:
    """Hold the returned file open for the lifetime of the session.

    Lock the same inode every time. The OS releases the lock on close or process
    death, so a leftover file is harmless (and unlinking it would be racy).
    """
    handle = (directory / ".profile.lock").open("a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        raise ProfileBusy(
            f"Profile '{directory.name}' is in use. Close the bot or trade tool and try again."
        ) from error

    pending = directory / ".time-capsule-pending"
    if pending.exists():
        handle.close()
        raise ProfileBusy(f"Interrupted trade in '{directory.name}'. Follow the recovery instructions in {pending}.")
    return handle
