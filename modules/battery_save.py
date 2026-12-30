"""
What is where in the battery save (SRAM) of the Game Boy games, as far as the bot needs it to compare two saves.

The addresses are those of `sGameData` and `sGameDataEnd` (see `modules/data/symbols/`.)
"""

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from modules.roms import ROM

BANK_SIZE = 0x2000
# mGBA appends the real-time clock to the battery. It is different after every start.
SRAM_SIZE = 4 * BANK_SIZE

# In bank 1: what the SAVE command writes, including its checksum in Gen 1.
GEN1_GAME_DATA = (BANK_SIZE + 0x0598, BANK_SIZE + 0x1524)
CRYSTAL_GAME_DATA = (BANK_SIZE + 0x0009, BANK_SIZE + 0x0B83)
GOLD_SILVER_GAME_DATA = (BANK_SIZE + 0x0009, BANK_SIZE + 0x0D69)

# At the start of bank 0: working memory, in which Gen 1 unpacks the picture of every Pokémon.
GEN1_SCRATCH_SIZE = 0x0498
GEN2_SCRATCH_SIZE = 0x0600


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def saved_game_digest(save: bytes, rom: "ROM") -> str:
    """Changes with every SAVE in the game, but not when the bot only starts, resets or uses the PC."""
    if rom.is_gen1:
        start, end = GEN1_GAME_DATA
    elif rom.is_crystal:
        start, end = CRYSTAL_GAME_DATA
    else:
        start, end = GOLD_SILVER_GAME_DATA
    return _digest(save[start:end])


def battery_digest(save: bytes, rom: "ROM") -> str:
    """Changes with everything that is worth a backup: the saved game, the PC boxes, the mail and so on."""
    scratch = GEN1_SCRATCH_SIZE if rom.is_gen1 else GEN2_SCRATCH_SIZE
    return _digest(save[scratch:SRAM_SIZE])
