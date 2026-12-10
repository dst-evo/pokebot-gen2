"""
Helpers for tests that need Gen 2 Pokémon or a Crystal game context, but no ROM.
"""

from pathlib import Path

CYNDAQUIL = 155
SENTRET = 161
UNOWN = 201
GYARADOS = 130

# Defense, Speed and Special 10, Attack 14: the Lake of Rage Gyarados.
SHINY_DV_BYTES = bytes([0xEA, 0xAA])


def party_struct(species_id: int, dv_bytes: bytes, level: int = 5) -> bytes:
    """A 48-byte Gen 2 party struct with only species, DVs and level set."""
    data = bytearray(48)
    data[0x00] = species_id
    data[0x15:0x17] = dv_bytes
    data[0x1F] = level
    return bytes(data)


def make_pokemon(species_id: int, dv_bytes: bytes, level: int = 5):
    from modules.pokemon_gen2 import PokemonGen2

    return PokemonGen2.from_party_struct(party_struct(species_id, dv_bytes, level))


def crystal_rom(revision: int = 0, australian: bool = False):
    """A `ROM` record for Pokémon Crystal, without an actual ROM file behind it."""
    from modules.roms import ROM, ROMLanguage

    name = "Pokémon Crystal (Australia)" if australian else "Pokémon Crystal"
    return ROM(Path("crystal.gbc"), f"{name} (E)", "PM_CRYSTAL", "BYT", ROMLanguage.English, "BYTE", revision)


def gold_silver_rom(silver: bool = False):
    """A `ROM` record for Pokémon Gold (or Silver), without an actual ROM file behind it."""
    from modules.roms import ROM, ROMLanguage

    if silver:
        return ROM(Path("silver.gbc"), "Pokémon Silver (E)", "POKEMON_SLV", "AAX", ROMLanguage.English, "AAXE", 0)
    return ROM(Path("gold.gbc"), "Pokémon Gold (E)", "POKEMON_GLD", "AAU", ROMLanguage.English, "AAUE", 0)
