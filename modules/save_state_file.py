"""
Reads the emulator state out of a save state file.

The bot's `.ss1` files (and mGBA's own `.ss0`-`.ss9`) are PNG pictures of the screen, with the
emulator state zlib-compressed in a `gbAs` chunk. mGBA can read those itself, but only if it was
built with libpng; the Raspberry Pi build (compiled from source) is not, and there it refused
every `.ss1` file without saying so. So the bot unpacks the state itself and gives mGBA only
the raw state, which every build can load.

This module only uses the standard library, so the dashboard's control helper can use it too.
"""

import zlib
from pathlib import Path
from typing import BinaryIO

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class SaveStateError(Exception):
    pass


def state_from_png(content: bytes) -> bytes | None:
    """
    :return: The emulator state in an mGBA PNG save state (its zlib-compressed `gbAs` chunk), or
             `None` if the picture has no such chunk.
    :raises SaveStateError: if the chunk is there but can't be decompressed.
    """
    position = len(PNG_SIGNATURE)
    while position + 8 <= len(content):
        length = int.from_bytes(content[position : position + 4], "big")
        kind = content[position + 4 : position + 8]
        if kind == b"gbAs":
            try:
                return zlib.decompress(content[position + 8 : position + 8 + length])
            except zlib.error as error:
                raise SaveStateError(f"The save state in this file is damaged ({error}).") from error
        # Length, type, data and the CRC that follows it.
        position += 12 + length
    return None


def emulator_state(content: bytes) -> bytes:
    """
    :param content: A save state file (a PNG, as the bot writes them) or a raw emulator state
                    (as `LibmgbaEmulator.get_save_state()` returns it.)
    :return: The raw emulator state, which `mCoreLoadStateNamed()` can load in any mGBA build.
    :raises SaveStateError: if `content` is a PNG without a save state in it.
    """
    if not content.startswith(PNG_SIGNATURE):
        return content
    state = state_from_png(content)
    if state is None:
        raise SaveStateError("This file is a picture, but there is no save state in it.")
    return state


def classify_save(content: bytes, rom_path: Path | None, filename: str) -> str:
    """Identify a Game Boy battery save or validate a raw/PNG mGBA state against the selected ROM."""
    state = emulator_state(content)
    if len(state) >= 8 and state[1:4] == b"\x00\x40\x00":
        if rom_path is None:
            raise SaveStateError("This profile's ROM is not in roms/, so a save state for it cannot be checked.")
        if int.from_bytes(state[4:8], "little") != zlib.crc32(rom_path.read_bytes()):
            raise SaveStateError(
                f"This save state was made with another ROM than {rom_path.name}. Pick its original ROM."
            )
        return "state"
    # Battery saves have no ROM identifier. Some emulators append real-time clock data.
    if not content.startswith(PNG_SIGNATURE) and not Path(filename).suffix.lower().startswith(".ss"):
        if 8 * 1024 <= len(content) <= 160 * 1024:
            return "save"
    raise SaveStateError("Expected a Game Boy save game (.sav) or mGBA save state (.ss0-.ss9).")


def open_backup(directory: Path, stem: str, suffix: str) -> BinaryIO:
    """Reserve a new backup even when several saves share a timestamp."""
    directory.mkdir(exist_ok=True)
    number = 0
    while True:
        sequence = f"-{number:04d}" if number else ""
        try:
            return (directory / f"{stem}{sequence}{suffix}").open("xb")
        except FileExistsError:
            number += 1
