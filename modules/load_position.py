"""
Loads a save state into the running game, together with the game's save that belongs to it.

A Game Boy save state does not contain the battery save. The PC boxes are only in there, so a state from last week
with today's save could make caught Pokémon appear twice, or not at all. The bot's save states have both in one
file since it started to keep them together (see `modules/save_state_file.py`.)
"""

from typing import TYPE_CHECKING

from modules.context import context
from modules.recovery import running_recovery
from modules.recovery_files import Position
from modules.save_state_file import SaveStateError, classify_save, emulator_state, save_in_state_file

if TYPE_CHECKING:
    from modules.roms import ROM

UNPAIRED = (
    "This save state is from before the bot kept the game's save together with it. If you load it, the PC boxes stay "
    "as they are now, so Pokémon can be there twice or be missing."
)


class UnpairedStateError(SaveStateError):
    """There is only a state in the file, and nobody has agreed to load it without its save."""


def read_position(content: bytes, rom: "ROM", *, without_save: bool = False) -> Position:
    """
    Checks a save state file before anything is changed.

    :param without_save: Load a file without the game's save in it, too. The position then has an empty one.
    :raises SaveStateError: if the file is damaged or from another ROM.
    :raises UnpairedStateError: if only the save is missing.
    """
    if classify_save(content, rom.file, "") != "state":
        raise SaveStateError("This is a save game, not a save state.")
    save = save_in_state_file(content)
    if save is None and not without_save:
        raise UnpairedStateError(UNPAIRED)
    return Position(emulator_state(content), save or b"")


def load_position(position: Position) -> None:
    """
    Backs up the game as it is now, loads `position` and leaves the bot in Manual mode. Must run in between two frames.

    :raises SaveStateError: if mGBA refuses the state. The game then goes on as before.
    :raises OSError: if the backup failed. Nothing has been changed then.
    """
    from modules.modes import get_bot_listeners

    emulator = context.emulator
    # This file has both the state and the save.
    emulator.create_save_state("BeforeLoad")
    emulator.load_position(position)

    context.controller_stack = []
    context.set_manual_mode(enable_video_and_slow_down=False)
    emulator.reset_held_buttons()
    context.frame = 0
    if context.state_cache is not None:
        context.state_cache.reset()
    context.bot_listeners = get_bot_listeners(context.rom)
    if (recovery := running_recovery()) is not None:
        recovery.forget_encounter()
        if context.stats is not None:
            context.stats.trainer_log.remember_last_entry()
    # So that a crash or a restart does not bring back what was there before.
    emulator.store_current_state()
