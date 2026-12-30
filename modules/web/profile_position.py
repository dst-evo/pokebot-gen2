"""
Copies where the game of a profile is, together with its stats.

While the bot runs, `current_state.ss1` is from its last start. The newer positions are in `recovery/`, each with the
save that belongs to it (see modules/recovery_files.py). That folder belongs to one profile, its stats and the battle
that is going on there, so a copy doesn't get the folder, but its newest position as an ordinary state and save.

Without the folder, the copy could not tell any more if the position contradicts its save or its stats. So that is
decided here, with the same checks as when the bot starts after a crash, and nothing is copied if they fail.
"""

import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from modules.battery_save import SRAM_SIZE
from modules.durable_files import write_atomically
from modules.recovery import StartingPosition, find_starting_position
from modules.recovery_files import RecoveryError, RecoveryFiles, digest

if TYPE_CHECKING:
    from modules.web.profiles_control import RomInfo

STATE_NAME = "current_state.ss1"
SAVE_NAME = "current_save.sav"
# A running bot may just be saving or catching something. Its position is noted again soon after that.
ATTEMPTS = 10
SECONDS_BETWEEN_ATTEMPTS = 1


class _Source:
    """What `find_starting_position()` needs to know about a profile."""

    def __init__(self, path: Path, rom: "RomInfo | None"):
        self.path = path
        self._rom = rom

    @property
    def rom(self) -> "RomInfo":
        if self._rom is None:
            raise RecoveryError("The last position can't be checked, because the profile's ROM is missing.")
        return self._rom


def copy_position_and_stats(
    source: Path,
    copy: Path,
    rom: "RomInfo | None",
    copy_stats: Callable[[], None],
    stop_if_cancelled: Callable[[], None],
) -> None:
    """
    Gives the profile `copy` the state, the save and, with `copy_stats()`, the stats of `source`, all from the same time.

    :raises RecoveryError: if they contradict each other, now and a few seconds later.
    """
    profile = _Source(source, rom)
    for attempts_left in reversed(range(ATTEMPTS)):
        try:
            # Copying the stats can take a while, so what can be known before is checked before.
            before, _ = _look_at(profile)
            for name in (STATE_NAME, SAVE_NAME):
                _copy_if_exists(source / name, copy / name)
            copy_stats()
            after, position = _look_at(profile)
            if before != after:
                raise RecoveryError("The bot has caught something or was stopped while the profile was being copied.")
        except RecoveryError:
            if attempts_left == 0:
                raise
            stop_if_cancelled()
            time.sleep(SECONDS_BETWEEN_ATTEMPTS)
            continue
        if position.is_checkpoint:
            _use(position, copy)
        return


def _look_at(profile: _Source) -> tuple[tuple, StartingPosition]:
    """
    :return: What changes with every catch and every new `current_state.ss1`, and where the game would go on.
    :raises RecoveryError: if the copy could not go on from there without losing or repeating something.
    """
    position = find_starting_position(profile)
    if position.encounter is not None:
        # Only the `recovery/` folder knows what is left to do about it.
        raise RecoveryError(f"The battle against {position.encounter.name} is not finished, saved and counted yet.")
    generations = RecoveryFiles(profile.path).generations()
    state = profile.path / STATE_NAME
    marks = (
        position.is_checkpoint,
        digest(state.read_bytes()) if state.is_file() else None,
        generations[0].last_finished_encounter if generations else None,
    )
    return marks, position


def _copy_if_exists(source: Path, target: Path) -> None:
    try:
        shutil.copy2(source, target)
    except FileNotFoundError:
        # An earlier attempt may have copied one.
        target.unlink(missing_ok=True)


def _use(position: StartingPosition, copy: Path) -> None:
    save = copy / SAVE_NAME
    # The clock that mGBA appends to the save goes on from where it was.
    clock = save.read_bytes()[SRAM_SIZE:] if save.is_file() else b""
    write_atomically(save, position.save + clock)
    write_atomically(copy / STATE_NAME, position.state)
