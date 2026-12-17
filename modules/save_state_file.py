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
