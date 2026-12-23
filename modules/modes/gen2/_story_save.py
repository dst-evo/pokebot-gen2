"""Keep Start the Game from replacing an unrelated Crystal game."""

import hashlib
import tempfile
from datetime import datetime
from pathlib import Path

from modules.modes._interface import BotModeError
from modules.save_state_file import SaveStateError, emulator_state

STARTER_MARKER = "start_the_game_soft_resets.txt"
STORY_MARKER = "start_the_game_progress.txt"
# What the bot wrote to STARTER_MARKER before it recorded checkpoints: this, and the starter's name.
LEGACY_STARTER_MARKER = "Soft resetting for a shiny "
SRAM_SIZE = 32768
# The parts of the battery (as offsets into it, up to and without the end) that hold a player's game,
# the same in every version of Crystal. The rest is not evidence of one: Crystal clears its scratch
# area on every boot, and NEW GAME clears the mail, the Mystery Gift, the lucky number, the number of
# Pokémon in the box and the GS Ball flag long before the player can save.
GAME_DATA = (
    (0x1200, 0x1F10),  # sBackupOptions to sBackupCheckValue2
    (0x2000, 0x2D10),  # sOptions to sCheckValue2
    (0x2D12, 0x315E),  # the current box, after sBoxCount and the end of the empty list
    (0x32C0, 0x3E3C),  # sHallOfFame
    (0x4000, 0x8000),  # the other PC boxes
)
# mGBA's raw Game Boy save state: its size, its version (after the first byte), and where
# `wMapGroup` (WRAM bank 1, $DCB5) is in it. That is 0 until a game is loaded or started.
STATE_SIZE = 0x11800
STATE_VERSION = b"\x00\x40\x00"
STATE_MAP_GROUP = 0x4400 + 0x1CB5
PROTECTED = "Existing or uncertain game progress. Use a fresh profile for Start the Game, or continue in Manual."


def has_unexpected_battery_size(profile: Path) -> bool:
    battery = profile / "current_save.sav"
    return battery.exists() and battery.stat().st_size not in (0, SRAM_SIZE, SRAM_SIZE + 48)


def backup_before_new_game(profile: Path) -> Path:
    """Run before mGBA opens the battery, which can resize it or change clock data."""
    directory = profile / "backups"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    destination = Path(tempfile.mkdtemp(prefix=f"before_new_game_{stamp}_", dir=directory))
    for name in ("current_save.sav", "current_state.ss1", STORY_MARKER, STARTER_MARKER):
        source = profile / name
        if source.exists():
            contents = source.read_bytes()
            target = destination / name
            target.write_bytes(contents)
            if target.read_bytes() != contents:
                raise OSError(f"Could not verify {target}.")
    return destination


def is_blank(data: bytes) -> bool:
    """:return: Whether no game has ever been saved in this battery (see `GAME_DATA`.)"""
    # mGBA can append an RTC record. A short file is ambiguous even when filled with zeros.
    if not data:
        return True
    if len(data) not in (SRAM_SIZE, SRAM_SIZE + 48):
        return False
    game_data = b"".join(data[start:end] for start, end in GAME_DATA)
    return game_data in (bytes(len(game_data)), b"\xff" * len(game_data))


def state_has_no_game(path: Path) -> bool:
    """:return: Whether this save state is certain to be from before a game was loaded or started."""
    try:
        state = emulator_state(path.read_bytes())
    except SaveStateError:
        return False
    return len(state) == STATE_SIZE and state[1:4] == STATE_VERSION and state[STATE_MAP_GROUP] == 0


def checkpoint(data: bytes, player: bytes) -> str:
    # The RTC changes across restarts. Fingerprint the actual Crystal game data in SRAM bank 1.
    return f"{player.hex()} {hashlib.sha256(data[0x2009:0x2B83]).hexdigest()}"


def check_progress(profile: Path, battery: bytes, player: bytes | None, was_running: bool = False) -> bool:
    """
    :param player: The player ID of the game that is running, or None on the title screen.
    :param was_running: Whether the bot was in Start the Game when it last stopped. Then a game
                        without a progress marker is its own: it stopped before the first
                        checkpoint, or it is from a version that did not write any.
    :return: True only for a verified restart of this profile's starter hunt.
    """
    marker = profile / STARTER_MARKER
    starter_hunt = marker.read_text(encoding="utf-8") if marker.is_file() else None
    legacy_hunt = starter_hunt is not None and starter_hunt.startswith(LEGACY_STARTER_MARKER)
    progress = profile / STORY_MARKER
    has_save = len(battery) >= SRAM_SIZE and not is_blank(battery)
    saved_player = bytes(battery[0x2009:0x200B]) if has_save else None

    if player is not None:
        if progress.exists():
            known = progress.is_file() and progress.read_text(encoding="utf-8") == checkpoint(battery, player)
        elif legacy_hunt:
            known = saved_player == player
        else:
            known = was_running and (is_blank(battery) or saved_player == player)
        if not known:
            raise BotModeError(PROTECTED)
        if starter_hunt is None:
            return False

    if starter_hunt is not None:
        # The old marker only names the starter. Continuing that save replaces nothing, and the
        # hunt then writes a checkpoint in its place.
        if has_save and (legacy_hunt or starter_hunt == checkpoint(battery, saved_player)):
            return True
    elif is_blank(battery) and not progress.exists():
        # The bot writes this state whenever it stops, on the title screen of a fresh profile, too.
        state = profile / "current_state.ss1"
        if was_running or not state.exists() or state_has_no_game(state):
            return False
    raise BotModeError(PROTECTED)
