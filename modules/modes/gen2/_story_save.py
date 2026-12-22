"""Keep Start the Game from replacing an unrelated Crystal game."""

import hashlib
import tempfile
from datetime import datetime
from pathlib import Path

from modules.modes._interface import BotModeError

STARTER_MARKER = "start_the_game_soft_resets.txt"
STORY_MARKER = "start_the_game_progress.txt"
# What the bot wrote to STARTER_MARKER before it recorded checkpoints: this, and the starter's name.
LEGACY_STARTER_MARKER = "Soft resetting for a shiny "
SRAM_SIZE = 32768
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
    # mGBA can append an RTC record. A short file is ambiguous even when filled with zeros.
    if not data:
        return True
    return len(data) in (SRAM_SIZE, SRAM_SIZE + 48) and data[:SRAM_SIZE] in (bytes(SRAM_SIZE), b"\xff" * SRAM_SIZE)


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
        if was_running or not (profile / "current_state.ss1").exists():
            return False
    raise BotModeError(PROTECTED)
