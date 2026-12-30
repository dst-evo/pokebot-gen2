"""
Keeps copies of the newest save games in the profile's `saves/` directory.

Gen 2 games write to the save on every soft reset. Keeping each of those would fill the disk (about 100 MB an
hour), so a copy is only made if something in it has changed, and only the newest `SAVE_BACKUPS_TO_KEEP` stay.
Copies with a label in their name (such as `..._before-load.sav`) and the save states are never removed.
"""

import os
import re
import time
from pathlib import Path

from modules.durable_files import sync_directory
from modules.save_state_file import open_backup

SAVE_BACKUPS_TO_KEEP = 25
ROTATED_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:-\d{4,})?")
TIMESTAMP_LENGTH = len("2026-12-31_23-59-59")


def write_labelled_copy(directory: Path, content: bytes, label: str) -> Path:
    """A copy with a label is not part of the rotation. An empty label makes an ordinary one."""
    with open_backup(directory, time.strftime("%Y-%m-%d_%H-%M-%S"), f"{label}.sav") as backup:
        backup.write(content)
        backup.flush()
        os.fsync(backup.fileno())
    sync_directory(directory)
    return Path(backup.name)


def write_save_backup(directory: Path, content: bytes) -> None:
    write_labelled_copy(directory, content, "")
    # The file names start with a timestamp. Within the same second, the number after it says nothing about the age,
    # because the ones that have been removed are used again.
    backups = sorted(
        (path for path in directory.glob("*.sav") if ROTATED_NAME.fullmatch(path.stem)),
        key=lambda path: (path.stem[:TIMESTAMP_LENGTH], path.stat().st_mtime_ns),
    )
    for old_backup in backups[:-SAVE_BACKUPS_TO_KEEP]:
        old_backup.unlink(missing_ok=True)
