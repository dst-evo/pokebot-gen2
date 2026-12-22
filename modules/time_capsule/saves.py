"""Commit a verified pair of battery images, retaining both originals for recovery."""

import os
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import TradeError

BATTERY = "current_save.sav"
STATE = "current_state.ss1"
PENDING = ".time-capsule-pending"


@dataclass(frozen=True)
class Snapshot:
    path: Path
    battery: bytes
    state: bytes | None

    @classmethod
    def read(cls, path: Path) -> "Snapshot":
        save, state = path / BATTERY, path / STATE
        if not save.is_file() or save.is_symlink() or state.is_symlink():
            raise TradeError(f"Expected a local battery save at {save}. Save in-game first.")
        return cls(path, save.read_bytes(), state.read_bytes() if state.exists() else None)


def write_new(path: Path, data: bytes):
    with path.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    if path.read_bytes() != data:
        raise TradeError(f"Could not verify {path}.")


def install(originals: tuple[Snapshot, Snapshot], results: tuple[bytes, bytes]):
    """The two OS replacements cannot be atomic together. Back up before
    the first rename, roll back in reverse order, and block both profiles
    with recovery instructions if interrupted in the middle.
    """
    stamp = datetime.now().strftime("before_time_capsule_%Y-%m-%d_%H-%M-%S_%f")
    backups = [entry.path / "backups" / stamp for entry in originals]
    for entry, result, backup in zip(originals, results, backups, strict=True):
        backup.mkdir(parents=True)
        write_new(backup / BATTERY, entry.battery)
        write_new(backup / "traded.sav", result)
        print(f"Original save backed up in {backup}")
    for entry in originals:
        if Snapshot.read(entry.path) != entry:
            raise TradeError(f"Profile '{entry.path.name}' changed during the trade. No save was replaced.")

    recovery = (
        "Close both games. Restore current_save.sav and any current_state.ss1 from BOTH backup folders "
        "to their respective profiles. Then remove .time-capsule-pending from both profiles.\n"
        + "\n".join(str(path) for path in backups)
    )
    markers = []
    try:
        for entry in originals:
            marker = entry.path / PENDING
            write_new(marker, recovery.encode("utf-8"))
            markers.append(marker)
    except BaseException:
        for marker in markers:
            marker.unlink()
        raise

    try:
        with ExitStack() as rollback:
            for entry, backup in zip(originals, backups):
                if entry.state is not None:
                    os.replace(entry.path / STATE, backup / STATE)
                    rollback.callback(os.replace, backup / STATE, entry.path / STATE)
                os.replace(backup / "traded.sav", entry.path / BATTERY)
                rollback.callback(os.replace, backup / BATTERY, entry.path / BATTERY)
            for entry, result in zip(originals, results):
                if (entry.path / BATTERY).read_bytes() != result:
                    raise TradeError("Could not verify the installed save.")
            rollback.pop_all()
    except BaseException:
        if all(Snapshot.read(entry.path) == entry for entry in originals):
            for marker in markers:
                marker.unlink()
        else:
            raise TradeError(recovery)
        raise

    for marker in markers:
        marker.unlink()
