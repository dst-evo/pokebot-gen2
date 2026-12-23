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
PARTY_STRUCT_LENGTH = 0x30
BOX_STRUCT_LENGTH = 0x20
NAME_LENGTH = 11
# Species, original trainer ID and DVs, see `get_identities()`.
IDENTITY_LENGTH = 5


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


def get_number_of_boxes() -> int:
    return 12 if context.rom.is_gen1 else 14


def get_box_counts() -> list[int]:
    """
    :return: The number of Pokémon in each PC box (box 1 first.)

    The active box is read from where the game keeps it while it is active (`sBox` in Gen 2,
    `wBoxCount` in Gen 1); the others from their place in SRAM, which is only up to date for
    boxes that are not active.
    """
    current_box = get_current_box_number()
    if context.rom.is_gen1:
        # Until the player has changed boxes once, Gen 1 has not initialised the other boxes in
        # SRAM (bit 7 of `wCurrentBoxNum` is set once it has.)
        boxes_initialised = read_symbol("wCurrentBoxNum", size=1)[0] & 0x80 != 0
    else:
        boxes_initialised = True

    counts = []
    for number in range(1, get_number_of_boxes() + 1):
        if number == current_box:
            counts.append(get_current_box_count())
            continue
        count = read_symbol(f"sBox{number}", size=1)[0] if boxes_initialised else 0
        # Uninitialised SRAM can contain anything.
        counts.append(count if count <= MONS_PER_BOX else 0)
    return counts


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


def get_identities(data: bytes, capacity: int, struct_length: int) -> list[bytes]:
    """
    :param data: A whole Gen 2 party or box: the count, a list of species with an end marker, then the Pokémon.
    :return: Species, original trainer ID and DVs of each Pokémon. Battles and items do not change these.
    """
    count = min(data[0], capacity)
    first = 1 + capacity + 1
    mons = [data[first + i * struct_length : first + (i + 1) * struct_length] for i in range(count)]
    return [mon[0:1] + mon[6:8] + mon[21:23] for mon in mons]


def get_party_identities() -> list[bytes]:
    size = 1 + PARTY_SIZE + 1 + PARTY_SIZE * PARTY_STRUCT_LENGTH
    return get_identities(bytes(read_symbol("wPartyCount", size=size)), PARTY_SIZE, PARTY_STRUCT_LENGTH)


def get_current_box_identities() -> list[bytes]:
    size = 1 + MONS_PER_BOX + 1 + MONS_PER_BOX * BOX_STRUCT_LENGTH
    return get_identities(bytes(read_symbol("sBoxCount", size=size)), MONS_PER_BOX, BOX_STRUCT_LENGTH)


def active_box_records() -> tuple[bytes, ...]:
    """Snapshot occupied slots so a gift can be identified even when the box is reordered."""
    count = get_current_box_count()
    if not 0 < count <= MONS_PER_BOX:
        return ()
    symbol, size = "sBoxMons", BOX_STRUCT_LENGTH
    if context.rom.is_gen1:
        from modules.pokemon_gen1 import BOX_STRUCT_LENGTH as gen1_size

        symbol, size = "wBoxMon1", gen1_size
    data = bytes(read_symbol(symbol, size=count * size))
    return tuple(data[i : i + size] for i in range(0, len(data), size))


def get_new_box_pokemon(previous: tuple[bytes, ...]) -> PokemonGen2 | None:
    # Crystal can insert a new Pokémon at slot zero and shift every previous slot down.
    # Wait for the old records to line up before trusting the increased count.
    current = active_box_records()
    if len(current) != len(previous) + 1:
        return None
    index = next((i for i in range(len(current)) if current[:i] + current[i + 1 :] == previous), None)
    if index is None:
        return None
    if context.rom.is_gen1:
        from modules.pokemon_gen1 import get_box_pokemon_gen1

        return get_box_pokemon_gen1(index)
    data = current[index]
    from modules.game import decode_string

    nickname = decode_string(read_symbol("sBoxMonNicknames", offset=index * NAME_LENGTH, size=NAME_LENGTH))
    return PokemonGen2.from_party_struct(data, nickname)
