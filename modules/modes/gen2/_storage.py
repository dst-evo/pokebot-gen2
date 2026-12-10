"""
Party and PC box space in Pokémon Crystal.

Crystal keeps the active PC box in SRAM (`sBox`, bank 1). A Pokémon that is caught or received
while the party is full goes straight into that box. Once both are full, the game does not let
the player throw Poké Balls ('The #MON BOX is full.') and gift Pokémon are refused, so a hunt
should not start (or continue) without space.

Gen 1 keeps the active box in WRAM instead (`wBoxCount`, `wBoxMons`), with the same capacity.
"""

from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from modules.pokemon_gen2 import PokemonGen2

PARTY_SIZE = 6
MONS_PER_BOX = 20
BOX_STRUCT_LENGTH = 0x20
NAME_LENGTH = 11


def get_party_count() -> int:
    return read_symbol("wPartyCount", size=1)[0]


def get_current_box_number() -> int:
    """:return: The active box, counting from 1 like the game does."""
    if context.rom.is_gen1:
        return (read_symbol("wCurrentBoxNum", size=1)[0] & 0x7F) + 1
    return (read_symbol("wCurBox", size=1)[0] & 0x0F) + 1


def get_current_box_count() -> int:
    if context.rom.is_gen1:
        return read_symbol("wBoxCount", size=1)[0]
    return read_symbol("sBoxCount", size=1)[0]


def has_space_for_pokemon() -> bool:
    return get_party_count() < PARTY_SIZE or get_current_box_count() < MONS_PER_BOX


def assert_space_for_pokemon(in_saved_game: bool = False) -> None:
    if has_space_for_pokemon():
        return
    where = "the saved game's" if in_saved_game else "your"
    raise BotModeError(
        f"There is no space for another Pokémon: {where} party is full and box {get_current_box_number()} "
        f"is full ({MONS_PER_BOX}/{MONS_PER_BOX}). Switch to a box with space, save, and start the mode again."
    )


def get_last_box_pokemon() -> PokemonGen2 | None:
    """:return: The Pokémon in the last occupied slot of the active box (i.e. the newest one.)"""
    count = get_current_box_count()
    if count == 0 or count > MONS_PER_BOX:
        return None
    index = count - 1
    if context.rom.is_gen1:
        from modules.pokemon_gen1 import get_box_pokemon_gen1

        return get_box_pokemon_gen1(index)
    data = read_symbol("sBoxMons", offset=index * BOX_STRUCT_LENGTH, size=BOX_STRUCT_LENGTH)
    from modules.game import decode_string

    nickname = decode_string(read_symbol("sBoxMonNicknames", offset=index * NAME_LENGTH, size=NAME_LENGTH))
    return PokemonGen2.from_party_struct(data, nickname)
