"""Keep Start the Game from replacing an unrelated Crystal game."""

import hashlib
import tempfile
from datetime import datetime
from pathlib import Path

from modules.modes._interface import BotModeError
from modules.save_state_file import SaveStateError, emulator_state

STARTER_MARKER = "start_the_game_soft_resets.txt"
STORY_MARKER = "start_the_game_progress.txt"
# The identity (see `player_identity()`) of the last game for which the bot itself chose NEW GAME.
# This is the proof that a game is the bot's own until STORY_MARKER is written after the introduction.
# `last_run.json` is not: the dashboard also writes the mode there that somebody picked for the next start.
NEW_GAME_MARKER = "start_the_game_new_game.txt"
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
# `wGameData` to `wGameDataEnd` (WRAM bank 1, $D47B to $DFF5): the player's data while a game runs.
PLAYER_DATA_SIZE = 0xB7A
# Where `wSecretID` ($D84A) is in it. `wPlayerID` is at the start.
SECRET_ID = 0x3CF
# mGBA's raw Game Boy save state: its size, how the version that is known here starts, and where
# `wGameData` is in it.
STATE_SIZE = 0x11800
STATE_VERSION = b"\x03\x00\x40\x00"
STATE_PLAYER_DATA = 0x4400 + 0x147B
PROTECTED = "Existing or uncertain game progress. Use a fresh profile for Start the Game, or continue in Manual."
UNREADABLE_STATE = (
    "This profile's current_state.ss1 could not be loaded, so there may be progress in it. "
    "A copy is in the profile's backups/unreadable_states folder. Use a fresh profile for Start the Game, or continue in Manual."
)


def has_unexpected_battery_size(profile: Path) -> bool:
    battery = profile / "current_save.sav"
    return battery.exists() and battery.stat().st_size not in (0, SRAM_SIZE, SRAM_SIZE + 48)


def backup_before_new_game(profile: Path) -> Path:
    """Run before mGBA opens the battery, which can resize it or change clock data."""
    directory = profile / "backups"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    destination = Path(tempfile.mkdtemp(prefix=f"before_new_game_{stamp}_", dir=directory))
    for name in ("current_save.sav", "current_state.ss1", STORY_MARKER, STARTER_MARKER, NEW_GAME_MARKER):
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


def is_before_new_game(player_data: bytes) -> bool:
    """
    :param player_data: `wGameData`, `PLAYER_DATA_SIZE` bytes.
    :return: Whether no game has been loaded or started. The map alone does not tell: it is not set
             until the end of the introduction, but NEW GAME sets a player ID and the money first.
    """
    # Zero on the title screen. Until Crystal clears the memory after power-on, mGBA's pattern of 0 and 255.
    return len(player_data) == PLAYER_DATA_SIZE and set(player_data) <= {0x00, 0xFF}


def player_identity(player_data: bytes) -> str:
    """:return: The random player ID and secret ID that NEW GAME picks, to recognise that game by."""
    return (bytes(player_data[:2]) + bytes(player_data[SECRET_ID : SECRET_ID + 2])).hex()


def is_own_new_game(profile: Path, player_data: bytes) -> bool:
    """:return: Whether this is the game for which the bot itself chose NEW GAME."""
    marker = profile / NEW_GAME_MARKER
    if is_before_new_game(player_data) or not marker.is_file():
        return False
    return marker.read_text(encoding="utf-8") == player_identity(player_data)


def state_has_no_game(path: Path) -> bool:
    """:return: Whether this save state is certain to be from before a game was loaded or started."""
    try:
        state = emulator_state(path.read_bytes())
    except SaveStateError:
        return False
    if len(state) != STATE_SIZE or not state.startswith(STATE_VERSION):
        return False
    return is_before_new_game(state[STATE_PLAYER_DATA : STATE_PLAYER_DATA + PLAYER_DATA_SIZE])


def checkpoint(data: bytes, player: bytes) -> str:
    # The RTC changes across restarts. Fingerprint the actual Crystal game data in SRAM bank 1.
    return f"{player.hex()} {hashlib.sha256(data[0x2009:0x2B83]).hexdigest()}"


def check_progress(profile: Path, battery: bytes, player: bytes | None, is_own_game: bool = False) -> bool:
    """
    :param player: The player ID of the game that is running, or None on the title screen.
    :param is_own_game: Whether the game that is running is the bot's own (see `is_own_new_game()`.)
                        Then it may be without a progress marker, which is only written after the
                        introduction.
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
            known = is_own_game and (is_blank(battery) or saved_player == player)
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
        if is_own_game or not state.exists() or state_has_no_game(state):
            return False
    raise BotModeError(PROTECTED)
