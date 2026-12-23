"""
Game data for the HTTP API in the Game Boy games (Gen 1 Red/Blue/Yellow, Gen 2 Gold/Silver/Crystal.)

The Gen 3 classes behind `/player`, `/pokedex`, `/items`, `/pokemon_storage`, `/daycare`, `/map`,
`/map_encounters` and `/map/{group}/{number}` read Gen 3 save blocks, so these endpoints use the
functions here instead. Each returns a JSON-ready dict in the same shape as the Gen 3 endpoint
wherever the concept exists in the Game Boy games, with Game Boy-only extras added next to it
(see `wiki/pages/Configuration - HTTP Server.md` for the differences.)

Everything here reads emulator memory, so it has to run on the main thread (the HTTP server
uses its work queue for that.)

Memory layouts are those of pret's disassemblies (pokecrystal/pokegold `ram/wram.asm` and
`ram/sram.asm`, pokeyellow/pokered `ram/wram.asm`.) Multi-byte numbers are big-endian.
"""

import re

from modules.context import context
from modules.game import decode_string, get_symbol
from modules.map import EffectiveWildEncounterList, WildEncounter, WildEncounterList, _calculate_effective_encounters
from modules.map_gb import Direction, GbMap, MapKey, TileType, get_current_position, get_gb_map
from modules.memory import read_symbol
from modules.pokemon import get_species_by_index
from modules.pokemon_gen2 import SPECIES_EGG, PokemonGen2, get_item_name

NAME_LENGTH = 11
MONS_PER_BOX = 20

JOHTO_BADGES = ("Zephyr", "Hive", "Plain", "Fog", "Storm", "Mineral", "Glacier", "Rising")
KANTO_BADGES = ("Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth")

TIMES_OF_DAY = ("morning", "day", "night")


def _uint(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _bcd(data: bytes) -> int:
    """Gen 1 stores money and coins as binary-coded decimal."""
    result = 0
    for byte in data:
        result = result * 100 + (byte >> 4) * 10 + (byte & 0x0F)
    return result


def _badges(bits: int, names: tuple[str, ...]) -> list[str]:
    return [name for index, name in enumerate(names) if bits & (1 << index)]


def _species(dex_number: int):
    """Gen 3's species data is indexed by National Dex number for #1-251 (see `PokemonGen2.species`.)"""
    return get_species_by_index(dex_number)


def _gen1_dex_number(internal_index: int) -> int:
    from modules.pokemon_gen1 import internal_index_to_dex_number

    return internal_index_to_dex_number(internal_index)


# ---------------------------------------------------------------------------------------------
# /player
# ---------------------------------------------------------------------------------------------


def get_player_dict() -> dict:
    """
    Gen 3 fields: `name`, `gender`, `trainer_id`, `secret_id` (always `None`: the Game Boy games have
    no secret ID), `money`, `coins`, `registered_item` (always `None` in Gen 1.)
    Game Boy extras: `generation`, `rival_name`, `badges`, `play_time`, and in Gen 2 `moms_money`.
    """
    name = decode_string(read_symbol("wPlayerName", size=NAME_LENGTH))
    rival_name = decode_string(read_symbol("wRivalName", size=NAME_LENGTH))
    trainer_id = _uint(read_symbol("wPlayerID", size=2))

    if context.rom.is_gen1:
        play_time = read_symbol("wPlayTimeHours", size=5)
        return {
            "generation": 1,
            "name": name,
            "gender": "male",
            "trainer_id": trainer_id,
            "secret_id": None,
            "money": _bcd(read_symbol("wPlayerMoney", size=3)),
            "coins": _bcd(read_symbol("wPlayerCoins", size=2)),
            "registered_item": None,
            "rival_name": rival_name,
            "badges": _badges(read_symbol("wObtainedBadges", size=1)[0], KANTO_BADGES),
            # wPlayTimeHours, wPlayTimeMaxed, wPlayTimeMinutes, wPlayTimeSeconds, wPlayTimeFrames
            "play_time": {"hours": play_time[0], "minutes": play_time[2], "seconds": play_time[3]},
        }

    gender = "male"
    if context.rom.is_crystal and read_symbol("wPlayerGender", size=1)[0] & 1:
        gender = "female"
    registered_item_id = read_symbol("wRegisteredItem", size=1)[0]
    play_time = read_symbol("wGameTimeHours", size=4)
    return {
        "generation": 2,
        "name": name,
        "gender": gender,
        "trainer_id": trainer_id,
        "secret_id": None,
        "money": _uint(read_symbol("wMoney", size=3)),
        "coins": _uint(read_symbol("wCoins", size=2)),
        "registered_item": get_item_name(registered_item_id) if registered_item_id != 0 else None,
        "rival_name": rival_name,
        "badges": _badges(read_symbol("wJohtoBadges", size=1)[0], JOHTO_BADGES)
        + _badges(read_symbol("wKantoBadges", size=1)[0], KANTO_BADGES),
        # wGameTimeHours (2 bytes), wGameTimeMinutes, wGameTimeSeconds
        "play_time": {"hours": _uint(play_time[0:2]), "minutes": play_time[2], "seconds": play_time[3]},
        "moms_money": _uint(read_symbol("wMomsMoney", size=3)),
    }


# ---------------------------------------------------------------------------------------------
# /pokedex
# ---------------------------------------------------------------------------------------------


def get_pokedex_dict() -> dict:
    """Same shape as in Gen 3: `seen` and `owned`, each a list of `national_dex_number` and `name`."""
    if context.rom.is_gen1:
        number_of_species, owned_symbol = 151, "wPokedexOwned"
    else:
        number_of_species, owned_symbol = 251, "wPokedexCaught"
    size = (number_of_species + 7) // 8
    seen_flags = read_symbol("wPokedexSeen", size=size)
    owned_flags = read_symbol(owned_symbol, size=size)

    def species_list(flags: bytes) -> list[dict]:
        result = []
        for index in range(number_of_species):
            if flags[index // 8] & (1 << (index % 8)):
                species = _species(index + 1)
                result.append({"national_dex_number": index + 1, "name": species.name})
        return result

    return {"seen": species_list(seen_flags), "owned": species_list(owned_flags)}


# ---------------------------------------------------------------------------------------------
# /items
# ---------------------------------------------------------------------------------------------

# Gen 1 item IDs (pokeyellow's `constants/item_constants.asm`): HM01-HM05 are $C4-$C8 and
# TM01-TM50 are $C9-$FA. `ItemNames` only holds the names of the regular items.
GEN1_HM01 = 0xC4
GEN1_TM01 = 0xC9


_gen1_item_names: list[str] = []


def _gen1_item_name(item_id: int) -> str:
    if item_id >= GEN1_TM01:
        return f"TM{item_id - GEN1_TM01 + 1:02d}"
    if item_id >= GEN1_HM01:
        return f"HM{item_id - GEN1_HM01 + 1:02d}"
    if len(_gen1_item_names) == 0:
        address, _ = get_symbol("ItemNames")
        data = bytes(context.emulator.read_bytes(address, 0x800))
        cursor = 0
        while len(_gen1_item_names) < GEN1_HM01 - 1:
            end = data.find(0x50, cursor)
            if end < 0:
                break
            _gen1_item_names.append(decode_string(data[cursor : end + 1]).strip())
            cursor = end + 1
    if 1 <= item_id <= len(_gen1_item_names):
        return _gen1_item_names[item_id - 1]
    return f"Item #{item_id}"


def _item_name(item_id: int) -> str:
    if context.rom.is_gen1:
        return _gen1_item_name(item_id)
    return get_item_name(item_id)


def _read_item_list(count_symbol: str, list_symbol: str, capacity: int, with_quantity: bool = True) -> list[dict]:
    """Reads an item list as the games store it: a count, then (item, quantity) pairs or just items."""
    count = min(read_symbol(count_symbol, size=1)[0], capacity)
    entry_size = 2 if with_quantity else 1
    data = read_symbol(list_symbol, size=count * entry_size) if count > 0 else b""
    result = []
    for index in range(count):
        item_id = data[index * entry_size]
        if item_id in (0x00, 0xFF):
            break
        quantity = data[index * entry_size + 1] if with_quantity else 1
        result.append({"item": _item_name(item_id), "quantity": quantity})
    return result


def get_items_dict() -> dict:
    """
    Same shape as in Gen 3: `bag` with one list per pocket and `storage` (the PC's items.)

    Gen 2 has the pockets Items, Key Items, Balls and TM/HM (`berries` is always empty, berries are
    regular items there.) Gen 1 has a single pocket, so everything is in `items` there.
    """
    if context.rom.is_gen1:
        return {
            "bag": {
                "items": _read_item_list("wNumBagItems", "wBagItems", 20),
                "key_items": [],
                "poke_balls": [],
                "tms_hms": [],
                "berries": [],
            },
            "storage": _read_item_list("wNumBoxItems", "wBoxItems", 50),
        }

    tms_hms = []
    quantities = read_symbol("wTMsHMs", size=57)
    for index, quantity in enumerate(quantities):
        if quantity > 0:
            name = f"TM{index + 1:02d}" if index < 50 else f"HM{index - 49:02d}"
            tms_hms.append({"item": name, "quantity": quantity})

    return {
        "bag": {
            "items": _read_item_list("wNumItems", "wItems", 20),
            "key_items": _read_item_list("wNumKeyItems", "wKeyItems", 25, with_quantity=False),
            "poke_balls": _read_item_list("wNumBalls", "wBalls", 12),
            "tms_hms": tms_hms,
            "berries": [],
        },
        "storage": _read_item_list("wNumPCItems", "wPCItems", 50),
    }


# ---------------------------------------------------------------------------------------------
# /pokemon_storage
# ---------------------------------------------------------------------------------------------


def _box_slots(count: int, species: bytes, mons: bytes, nicknames: bytes, struct_length: int) -> list[dict]:
    slots = []
    for index in range(min(count, MONS_PER_BOX)):
        data = mons[index * struct_length : (index + 1) * struct_length]
        nickname = decode_string(nicknames[index * NAME_LENGTH : (index + 1) * NAME_LENGTH])
        if context.rom.is_gen1:
            from modules.pokemon_gen1 import PokemonGen1

            pokemon = PokemonGen1.from_party_struct(data, nickname)
        else:
            pokemon = PokemonGen2.from_party_struct(data, nickname)
            pokemon.is_egg = species[index] == SPECIES_EGG
        slots.append({"slot_index": index, "pokemon": pokemon.to_dict()})
    return slots


def _gen2_box_symbols() -> tuple[int, list[tuple[str, int]]]:
    """
    :return: The index of the active box, and for each box the prefix of its symbols and its number of Pokémon.

    Crystal/Gold/Silver keep the active box in SRAM bank 1 (`sBox`); the other 13 boxes are in
    banks 2 and 3 (`sBox1`-`sBox14`), where the active box's copy is only updated when switching
    boxes, so it is read from `sBox` instead.
    """
    active_box_index = read_symbol("wCurBox", size=1)[0] & 0x0F
    boxes = []
    for box_index in range(14):
        prefix = "sBox" if box_index == active_box_index else f"sBox{box_index + 1}"
        count = read_symbol(f"{prefix}Count", size=1)[0]
        if count > MONS_PER_BOX:
            # Uninitialised SRAM (a box that has never been used on a new save.)
            count = 0
        boxes.append((prefix, count))
    return active_box_index, boxes


def _gen2_boxes() -> tuple[int, list[dict]]:
    active_box_index, box_symbols = _gen2_box_symbols()
    names = read_symbol("wBoxNames", size=14 * 9)
    struct_length = 0x20
    boxes = []
    for box_index, (prefix, count) in enumerate(box_symbols):
        slots = _box_slots(
            count,
            read_symbol(f"{prefix}Species", size=MONS_PER_BOX),
            read_symbol(f"{prefix}Mons", size=MONS_PER_BOX * struct_length),
            read_symbol(f"{prefix}MonNicknames", size=MONS_PER_BOX * NAME_LENGTH),
            struct_length,
        )
        name = decode_string(names[box_index * 9 : (box_index + 1) * 9]) or f"BOX{box_index + 1}"
        boxes.append({"name": name, "wallpaper_id": None, "slots": slots})
    return active_box_index, boxes


def get_shiny_species_held() -> list[str]:
    """
    The species name of every shiny in the party, the PC boxes and the Day-Care (Gen 2 only.) Eggs
    are left out until they hatch.
    """
    from modules.pokemon_party import get_party

    pokemon = list(get_party())
    for prefix, count in _gen2_box_symbols()[1]:
        if count == 0:
            continue
        species = read_symbol(f"{prefix}Species", size=MONS_PER_BOX)
        mons = read_symbol(f"{prefix}Mons", size=MONS_PER_BOX * 0x20)
        pokemon.extend(
            PokemonGen2.from_party_struct(mons[index * 0x20 : (index + 1) * 0x20])
            for index in range(count)
            if species[index] != SPECIES_EGG
        )
    for flags_symbol, bit, struct_symbol in (
        ("wDayCareMan", DAYCAREMAN_HAS_MON_F, "wBreedMon1"),
        ("wDayCareLady", DAYCARELADY_HAS_MON_F, "wBreedMon2"),
    ):
        if read_symbol(flags_symbol, size=1)[0] & (1 << bit):
            pokemon.append(PokemonGen2.from_party_struct(read_symbol(struct_symbol, size=0x20)))
    return [entry.species_name for entry in pokemon if entry.is_shiny and not entry.is_egg]


def _gen1_boxes() -> tuple[int, list[dict]]:
    """
    Red/Blue/Yellow keep the active box in WRAM (`wBoxCount` ...); the 12 boxes are in SRAM banks 2
    and 3 (`sBox1`-`sBox12`, same layout as in WRAM.) Until the player changes boxes for the first
    time, the SRAM boxes are not initialised (bit 7 of `wCurrentBoxNum` is set once they are.)
    Gen 1 boxes have no names; they are called `BOX 1` to `BOX 12` here.
    """
    current_box = read_symbol("wCurrentBoxNum", size=1)[0]
    active_box_index = current_box & 0x7F
    boxes_initialised = current_box & 0x80 != 0
    struct_length = 0x21
    # Layout of a box: count (1), species (20 + terminator), mons (20 x 33), OT names, nicknames
    species_offset = 1
    mons_offset = species_offset + MONS_PER_BOX + 1
    nicknames_offset = mons_offset + MONS_PER_BOX * struct_length + MONS_PER_BOX * NAME_LENGTH
    boxes = []
    for box_index in range(12):
        if box_index == active_box_index:
            count = read_symbol("wBoxCount", size=1)[0]
            species = read_symbol("wBoxSpecies", size=MONS_PER_BOX)
            mons = read_symbol("wBoxMons", size=MONS_PER_BOX * struct_length)
            nicknames = read_symbol("wBoxMonNicks", size=MONS_PER_BOX * NAME_LENGTH)
        elif boxes_initialised:
            count = read_symbol(f"sBox{box_index + 1}", size=1)[0]
            species = read_symbol(f"sBox{box_index + 1}", offset=species_offset, size=MONS_PER_BOX)
            mons = read_symbol(f"sBox{box_index + 1}", offset=mons_offset, size=MONS_PER_BOX * struct_length)
            nicknames = read_symbol(f"sBox{box_index + 1}", offset=nicknames_offset, size=MONS_PER_BOX * NAME_LENGTH)
        else:
            count, species, mons, nicknames = 0, b"", b"", b""
        if count > MONS_PER_BOX:
            count = 0
        boxes.append(
            {
                "name": f"BOX {box_index + 1}",
                "wallpaper_id": None,
                "slots": _box_slots(count, species, mons, nicknames, struct_length),
            }
        )
    return active_box_index, boxes


def get_pokemon_storage_dict(size_only: bool = False) -> dict:
    """
    Same shape as in Gen 3 (`active_box_index`, `pokemon_count`, `boxes`), with 14 boxes in Gen 2 and
    12 in Gen 1 of 20 Pokémon each. Game Boy boxes are lists rather than grids, so slots have only a
    `slot_index` (no `row`/`column`), and boxes have no wallpaper (`wallpaper_id` is `None`.)
    """
    active_box_index, boxes = _gen1_boxes() if context.rom.is_gen1 else _gen2_boxes()
    pokemon_count = sum(len(box["slots"]) for box in boxes)
    if size_only:
        return {"pokemon_stored": pokemon_count, "boxes": [len(box["slots"]) for box in boxes]}
    return {"active_box_index": active_box_index, "pokemon_count": pokemon_count, "boxes": boxes}


# ---------------------------------------------------------------------------------------------
# /daycare
# ---------------------------------------------------------------------------------------------

# pokecrystal's `constants/ram_constants.asm`
DAYCAREMAN_HAS_MON_F = 0
DAYCAREMAN_MONS_COMPATIBLE_F = 5
DAYCAREMAN_HAS_EGG_F = 6
DAYCARELADY_HAS_MON_F = 0
SPECIES_DITTO = 132


def _level_from_experience(pokemon: PokemonGen2) -> int | None:
    """Day-Care Pokémon gain 1 EXP per step in both generations; this is the level they have reached."""
    try:
        return pokemon.species.level_up_type.get_level_from_total_experience(pokemon.experience)
    except Exception:
        return None


def _gen2_breeding_compatibility(pokemon1: PokemonGen2, pokemon2: PokemonGen2) -> tuple[str, str]:
    """
    `CheckBreedmonCompatibility` in pokecrystal's `engine/pokemon/breeding.asm`. The game's value is
    the chance (out of 256) to produce an egg when it checks; it is reported in Gen 3's categories:
    High = 254 (same species), Medium = 128 (different species) or 177 (same species, same OT),
    Low = 51 (different species, same OT.)
    """
    egg_groups1 = pokemon1.species.egg_groups
    egg_groups2 = pokemon2.species.egg_groups
    if "no-eggs" in egg_groups1 or "no-eggs" in egg_groups2:
        return "Incompatible", 'At least one of the Pokémon is in the "Undiscovered" egg group'

    is_ditto1 = pokemon1.species_id == SPECIES_DITTO
    is_ditto2 = pokemon2.species_id == SPECIES_DITTO
    if is_ditto1 and is_ditto2:
        return "Incompatible", "Two Ditto cannot be bred"
    if not is_ditto1 and not is_ditto2:
        if pokemon1.gender is None or pokemon2.gender is None:
            return "Incompatible", "At least one of the Pokémon is genderless"
        if pokemon1.gender == pokemon2.gender:
            return "Incompatible", "Pokémon have the same gender"
        if len(set(egg_groups1) & set(egg_groups2)) == 0:
            return "Incompatible", "No overlapping egg groups"

    # The game refuses to breed two Pokémon whose Defense DVs and lower 3 bits of the Special DVs match.
    if pokemon1.dvs.defense == pokemon2.dvs.defense and pokemon1.dvs.special & 7 == pokemon2.dvs.special & 7:
        return "Incompatible", "Defense and Special DVs are too similar"

    same_ot = pokemon1.ot_id == pokemon2.ot_id
    if pokemon1.species_id == pokemon2.species_id:
        return ("Medium", "Same species, same OT") if same_ot else ("High", "Same species, different OT")
    return ("Low", "Different species, same OT") if same_ot else ("Medium", "Different species, different OT")


def get_daycare_dict() -> dict:
    """
    Same keys as in Gen 3 (`pokemon1`, `pokemon1_steps`, `pokemon1_new_level`, the same for
    `pokemon2`, `compatibility`, `compatibility_explanation`, `step_counter`.)

    The Game Boy games do not count steps per Pokémon: the Day-Care adds 1 EXP per step to the
    Pokémon's experience directly, so `pokemonX_steps` is `None` and `pokemonX_new_level` is the
    level that the experience corresponds to (`level` in the Pokémon data is the level at which it
    was deposited.)

    Gen 2: `pokemon1` is with the Day-Care Man, `pokemon2` with the Day-Care Lady; `step_counter` is
    `wStepsToEgg`; extras `has_egg` and `egg` (the egg waiting to be picked up.)
    Gen 1: a single Pokémon (`pokemon2` is always `None`) and no breeding (`compatibility` is
    `Incompatible`, `step_counter`, `has_egg` and `egg` are `None`/`False`.)
    """
    if context.rom.is_gen1:
        from modules.pokemon_gen1 import BOX_STRUCT_LENGTH, PokemonGen1

        pokemon1 = None
        if read_symbol("wDayCareInUse", size=1)[0]:
            pokemon1 = PokemonGen1.from_party_struct(
                read_symbol("wDayCareMon", size=BOX_STRUCT_LENGTH),
                decode_string(read_symbol("wDayCareMonName", size=NAME_LENGTH)),
            )
        return {
            "pokemon1": pokemon1.to_dict() if pokemon1 is not None else None,
            "pokemon1_steps": None,
            "pokemon1_new_level": _level_from_experience(pokemon1) if pokemon1 is not None else None,
            "pokemon2": None,
            "pokemon2_steps": None,
            "pokemon2_new_level": None,
            "compatibility": "Incompatible",
            "compatibility_explanation": "There is no breeding in Gen 1",
            "step_counter": None,
            "has_egg": False,
            "egg": None,
        }

    day_care_man = read_symbol("wDayCareMan", size=1)[0]
    day_care_lady = read_symbol("wDayCareLady", size=1)[0]

    def breed_mon(struct_symbol: str, nickname_symbol: str) -> PokemonGen2:
        return PokemonGen2.from_party_struct(
            read_symbol(struct_symbol, size=0x20), decode_string(read_symbol(nickname_symbol, size=NAME_LENGTH))
        )

    pokemon1 = pokemon2 = None
    if day_care_man & (1 << DAYCAREMAN_HAS_MON_F):
        pokemon1 = breed_mon("wBreedMon1", "wBreedMon1Nickname")
    if day_care_lady & (1 << DAYCARELADY_HAS_MON_F):
        pokemon2 = breed_mon("wBreedMon2", "wBreedMon2Nickname")
    if pokemon1 is None or pokemon2 is None:
        compatibility = ("Incompatible", "Less than two Pokémon in daycare")
    else:
        compatibility = _gen2_breeding_compatibility(pokemon1, pokemon2)

    has_egg = bool(day_care_man & (1 << DAYCAREMAN_HAS_EGG_F))
    egg = None
    if has_egg:
        egg = PokemonGen2.from_party_struct(read_symbol("wEggMon", size=0x20), "EGG")
        egg.is_egg = True

    return {
        "pokemon1": pokemon1.to_dict() if pokemon1 is not None else None,
        "pokemon1_steps": None,
        "pokemon1_new_level": _level_from_experience(pokemon1) if pokemon1 is not None else None,
        "pokemon2": pokemon2.to_dict() if pokemon2 is not None else None,
        "pokemon2_steps": None,
        "pokemon2_new_level": _level_from_experience(pokemon2) if pokemon2 is not None else None,
        "compatibility": compatibility[0],
        "compatibility_explanation": compatibility[1],
        "step_counter": read_symbol("wStepsToEgg", size=1)[0],
        "has_egg": has_egg,
        "egg": egg.to_dict() if egg is not None else None,
    }


# ---------------------------------------------------------------------------------------------
# /map and /map/{group}/{number}
# ---------------------------------------------------------------------------------------------


def _upper_name(name: str) -> str:
    """`Route29` -> `ROUTE_29`, like the map names elsewhere in the bot (see `Gen2MapLocation`.)"""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])", "_", name).upper()


def _pretty_name(name: str) -> str:
    """`Route29` -> `Route 29`, `SproutTower2F` -> `Sprout Tower 2F`"""
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Za-z])(?=[0-9])", " ", name)


def _map_reference(key: MapKey | None) -> dict:
    if key is None:
        # Gen 1 warps to `LAST_MAP` lead back to wherever the player came from.
        return {"map_group": None, "map_number": None, "map_name": "LAST_MAP"}
    try:
        name = _upper_name(get_gb_map(key).name)
    except Exception:
        name = None
    return {"map_group": key[0], "map_number": key[1], "map_name": name}


def map_exists(map_group: int, map_number: int) -> bool:
    """A map exists if its header has a label in the symbol table (see `map_gen1`/`map_gen2.get_map_name()`.)"""
    try:
        if context.rom.is_gen1:
            from modules.map_gen1 import get_map_name

            return map_group == 0 and 0 <= map_number <= 0xFF and get_map_name(map_number) != f"Map {map_number}"

        from modules.map_gen2 import get_map_name

        return (
            1 <= map_group <= 0xFF
            and 1 <= map_number <= 0xFF
            and not get_map_name(map_group, map_number).startswith("Map ")
        )
    except Exception:
        return False


def _dict_for_map(gb_map: GbMap) -> dict:
    return {
        "map_group": gb_map.key[0],
        "map_number": gb_map.key[1],
        "name": _upper_name(gb_map.name),
        "pretty_name": _pretty_name(gb_map.name),
        "size": (gb_map.width, gb_map.height),
        "tileset": gb_map.tileset,
        "is_pokemon_center": gb_map.is_pokemon_center,
        "connections": [
            {
                "direction": connection.direction.name,
                "offset": connection.offset,
                "edge_coordinate": connection.edge_coordinate,
                "destination": _map_reference(connection.destination_map),
            }
            for connection in gb_map.connections.values()
        ],
        "warps": [
            {
                "local_coordinates": (warp.x, warp.y),
                "destination": {"warp_id": warp.destination_warp, **_map_reference(warp.destination_map)},
            }
            for warp in gb_map.warps
        ],
        "object_templates": [{"local_coordinates": (x, y), "sprite_id": sprite} for x, y, sprite in gb_map.objects],
    }


def _directions(directions: frozenset[Direction]) -> list[str]:
    return sorted(direction.name for direction in directions)


def _dicts_for_all_tiles(gb_map: GbMap) -> list[list[dict]]:
    return [
        [
            {
                "local_coordinates": (x, y),
                "type": tile.type.value,
                "has_encounters": tile.has_encounters,
                "collision": tile.collision,
                "is_surfing_possible": tile.type is TileType.Water,
                "ledge_directions": _directions(tile.ledge_directions),
                "wall_sides": _directions(tile.wall_sides),
                "is_pc": tile.is_pc,
            }
            for x, tile in enumerate(row)
        ]
        for y, row in enumerate(gb_map.tiles)
    ]


def get_map_dict(map_group: int | None = None, map_number: int | None = None) -> dict:
    """
    With no arguments: the current map, plus `player_position` (like `/map` in Gen 3.)

    `map` has Gen 3's `map_group`, `map_number`, `name`, `pretty_name`, `size`, `connections`,
    `warps` and `object_templates`, plus `tileset` and `is_pokemon_center`. Gen 3-only properties
    (weather, map type, elevation, bike/escape/run permissions, script events) are left out.
    Gen 1 maps have no group; it is always 0.

    `tiles` is one list per row of `local_coordinates`, `type` (`land`, `wall` or `water`),
    `has_encounters`, `collision` (Gen 2: collision type; Gen 1: tile ID), `is_surfing_possible`,
    and the Game Boy extras `ledge_directions`, `wall_sides` and `is_pc`.
    """
    if map_group is None or map_number is None:
        key, position = get_current_position()
        gb_map = get_gb_map(key)
        return {"map": _dict_for_map(gb_map), "player_position": position, "tiles": _dicts_for_all_tiles(gb_map)}

    gb_map = get_gb_map((map_group, map_number))
    return {"map": _dict_for_map(gb_map), "tiles": _dicts_for_all_tiles(gb_map)}


# ---------------------------------------------------------------------------------------------
# /map_encounters
# ---------------------------------------------------------------------------------------------

# Encounter slot chances in percent (pokecrystal's `data/wild/probabilities.asm`)
GEN2_GRASS_RATES = (30, 30, 20, 10, 5, 4, 1)
GEN2_WATER_RATES = (60, 30, 10)
GEN2_GRASS_ENTRY_LENGTH = 2 + 3 + 3 * 7 * 2
GEN2_WATER_ENTRY_LENGTH = 2 + 1 + 3 * 2
# Surfing encounters get 0-4 extra levels (`ChooseWildEncounter` in `engine/overworld/wildmons.asm`.)
GEN2_SURF_LEVEL_BONUS = 4
# Encounter slot chances out of 256 (pokeyellow's `data/wild/probabilities.asm`)
GEN1_SLOT_CHANCES = (51, 51, 39, 25, 25, 25, 13, 13, 11, 3)
GEN1_OLD_ROD = (5, 0x85)  # level 5 Magikarp (internal species index $85)
SUPER_ROD_SLOT_CHANCES_YELLOW = (40, 30, 20, 10)


def _get_time_of_day() -> int:
    """0 = morning, 1 = day, 2 = night (`wTimeOfDay`.)"""
    return min(read_symbol("wTimeOfDay", size=1)[0] & 3, 2)


def _has_water(key: MapKey) -> bool:
    """Fishing needs water. (Many indoor maps name a fishing group in their header, too.)"""
    try:
        return any(tile.type is TileType.Water for row in get_gb_map(key).tiles for tile in row)
    except Exception:
        return False


def _find_gen2_wild_entry(key: MapKey, symbols: tuple[str, ...], entry_length: int) -> bytes | None:
    for symbol in symbols:
        address, _ = get_symbol(symbol)
        for _ in range(256):
            header = context.emulator.read_bytes(address, 2)
            if header[0] == 0xFF:
                break
            if (header[0], header[1]) == key:
                return bytes(context.emulator.read_bytes(address, entry_length))
            address += entry_length
    return None


def _merge_slots(slots: list[tuple[int, int, float]], level_bonus: int = 0) -> list[WildEncounter]:
    """Turns (dex number, level, chance in %) slots into one `WildEncounter` per slot."""
    return [
        WildEncounter(_species(dex_number), level, level + level_bonus, round(chance, 2))
        for dex_number, level, chance in slots
        if dex_number > 0
    ]


def _gen2_fishing_encounters(key: MapKey, time_of_day: int) -> tuple[int, list, list, list]:
    """
    Fishing in Gen 2 (`Fish` in `engine/events/fish.asm`): the map header names a fishing group,
    which has a bite chance and an encounter list per rod. Each list entry is (cumulative chance out
    of 255, species, level); species 0 means 'look up the species for the time of day in
    `TimeFishGroups`'. Swarms (Qwilfish, Remoraid) are not taken into account. Maps without water
    get no fishing encounters.
    """
    from modules.map_gb import _gen2_map_header

    fishing_group = _gen2_map_header(key)[8]
    if fishing_group == 0 or not _has_water(key):
        return 0, [], [], []

    fish_groups_address, _ = get_symbol("FishGroups")
    time_groups_address, _ = get_symbol("TimeFishGroups")
    bank = fish_groups_address >> 16
    group = context.emulator.read_bytes(fish_groups_address + (fishing_group - 1) * 7, 7)
    bite_chance = group[0]
    rods = []
    for rod in range(3):
        pointer = int.from_bytes(group[1 + rod * 2 : 3 + rod * 2], "little")
        slots = []
        previous_threshold = -1
        for entry_index in range(16):
            threshold, species, level = context.emulator.read_bytes((bank << 16) | (pointer + entry_index * 3), 3)
            if species == 0:
                time_group = context.emulator.read_bytes(time_groups_address + level * 4, 4)
                species, level = (time_group[2], time_group[3]) if time_of_day == 2 else (time_group[0], time_group[1])
            slots.append((species, level, (threshold - previous_threshold) * 100 / 256))
            previous_threshold = threshold
            if threshold >= 0xFF:
                break
        rods.append(_merge_slots(slots))
    return bite_chance, rods[0], rods[1], rods[2]


def _get_gen2_wild_encounters(key: MapKey) -> tuple[WildEncounterList, dict]:
    time_of_day = _get_time_of_day()
    land_rate = surf_rate = 0
    land_encounters, surf_encounters = [], []
    land_by_time = {name: [] for name in TIMES_OF_DAY}

    grass = _find_gen2_wild_entry(key, ("JohtoGrassWildMons", "KantoGrassWildMons"), GEN2_GRASS_ENTRY_LENGTH)
    if grass is not None:
        land_rate = grass[2 + time_of_day]
        for time_index, time_name in enumerate(TIMES_OF_DAY):
            offset = 5 + time_index * 14
            slots = [(grass[offset + n * 2 + 1], grass[offset + n * 2], GEN2_GRASS_RATES[n]) for n in range(7)]
            land_by_time[time_name] = _merge_slots(slots)
        land_encounters = land_by_time[TIMES_OF_DAY[time_of_day]]

    water = _find_gen2_wild_entry(key, ("JohtoWaterWildMons", "KantoWaterWildMons"), GEN2_WATER_ENTRY_LENGTH)
    if water is not None:
        surf_rate = water[2]
        slots = [(water[3 + n * 2 + 1], water[3 + n * 2], GEN2_WATER_RATES[n]) for n in range(3)]
        surf_encounters = _merge_slots(slots, level_bonus=GEN2_SURF_LEVEL_BONUS)

    fishing_rate, old_rod, good_rod, super_rod = _gen2_fishing_encounters(key, time_of_day)
    encounters = WildEncounterList(
        land_encounter_rate=land_rate,
        surf_encounter_rate=surf_rate,
        rock_smash_encounter_rate=0,
        fishing_encounter_rate=fishing_rate,
        land_encounters=land_encounters,
        surf_encounters=surf_encounters,
        rock_smash_encounters=[],
        old_rod_encounters=old_rod,
        good_rod_encounters=good_rod,
        super_rod_encounters=super_rod,
    )
    extras = {
        "time_of_day": TIMES_OF_DAY[time_of_day],
        "land_encounters_by_time_of_day": {
            name: [encounter.to_dict() for encounter in land] for name, land in land_by_time.items()
        },
    }
    return encounters, extras


def _gen1_slots(data: bytes) -> list[tuple[int, int, float]]:
    return [(_gen1_dex_number(data[n * 2 + 1]), data[n * 2], GEN1_SLOT_CHANCES[n] * 100 / 256) for n in range(10)]


def _gen1_super_rod_encounters(map_number: int) -> list[WildEncounter]:
    if context.rom.is_yellow:
        # `SuperRodFishingSlots`: map, then 4 x (species, level) with 40/30/20/10 % chances.
        address, _ = get_symbol("SuperRodFishingSlots")
        for entry_index in range(64):
            entry = context.emulator.read_bytes(address + entry_index * 9, 9)
            if entry[0] == 0xFF:
                break
            if entry[0] == map_number:
                return _merge_slots(
                    [
                        (_gen1_dex_number(entry[1 + n * 2]), entry[2 + n * 2], SUPER_ROD_SLOT_CHANCES_YELLOW[n])
                        for n in range(4)
                    ]
                )
        return []

    # Red/Blue `SuperRodData`: map, pointer to a group of (count, count x (level, species)), all equally likely.
    address, _ = get_symbol("SuperRodData")
    bank = address >> 16
    for entry_index in range(64):
        entry = context.emulator.read_bytes(address + entry_index * 3, 3)
        if entry[0] == 0xFF:
            break
        if entry[0] == map_number:
            pointer = int.from_bytes(entry[1:3], "little")
            count = context.emulator.read_bytes((bank << 16) | pointer, 1)[0]
            data = context.emulator.read_bytes((bank << 16) | (pointer + 1), count * 2)
            return _merge_slots([(_gen1_dex_number(data[n * 2 + 1]), data[n * 2], 100 / count) for n in range(count)])
    return []


def _get_gen1_wild_encounters(key: MapKey) -> tuple[WildEncounterList, dict]:
    """
    `WildDataPointers` (pokeyellow's `data/wild/grass_water.asm`): per map a grass rate, 10 slots of
    (level, species) if it is not 0, then the same for water. Old Rod (always a level 5 Magikarp) and
    Good Rod (`GoodRodMons`, 50/50) work on any water, so they are listed for maps with water tiles;
    the Super Rod has its own list per map (and needs water too.) Rates are chances per step out of 256.
    """
    map_number = key[1]
    pointers_address, _ = get_symbol("WildDataPointers")
    bank = pointers_address >> 16
    pointer = int.from_bytes(context.emulator.read_bytes(pointers_address + map_number * 2, 2), "little")
    address = (bank << 16) | pointer

    land_rate = context.emulator.read_bytes(address, 1)[0]
    land_encounters = []
    address += 1
    if land_rate > 0:
        land_encounters = _merge_slots(_gen1_slots(context.emulator.read_bytes(address, 20)))
        address += 20
    surf_rate = context.emulator.read_bytes(address, 1)[0]
    surf_encounters = []
    if surf_rate > 0:
        surf_encounters = _merge_slots(_gen1_slots(context.emulator.read_bytes(address + 1, 20)))

    old_rod, good_rod = [], []
    if _has_water(key):
        old_rod = _merge_slots([(_gen1_dex_number(GEN1_OLD_ROD[1]), GEN1_OLD_ROD[0], 100)])
        good_rod_address, _ = get_symbol("GoodRodMons")
        good_rod_data = context.emulator.read_bytes(good_rod_address, 4)
        good_rod = _merge_slots(
            [(_gen1_dex_number(good_rod_data[n * 2 + 1]), good_rod_data[n * 2], 50) for n in range(2)]
        )
        super_rod = _gen1_super_rod_encounters(map_number)
    else:
        super_rod = []

    encounters = WildEncounterList(
        land_encounter_rate=land_rate,
        surf_encounter_rate=surf_rate,
        rock_smash_encounter_rate=0,
        # The Good and Super Rods get a bite half the time (the Old Rod always does.)
        fishing_encounter_rate=128 if (good_rod or super_rod) else 0,
        land_encounters=land_encounters,
        surf_encounters=surf_encounters,
        rock_smash_encounters=[],
        old_rod_encounters=old_rod,
        good_rod_encounters=good_rod,
        super_rod_encounters=super_rod,
    )
    return encounters, {}


def get_wild_encounters_for_gb_map(key: MapKey) -> tuple[WildEncounterList, dict]:
    if context.rom.is_gen1:
        return _get_gen1_wild_encounters(key)
    return _get_gen2_wild_encounters(key)


def _get_repel_level() -> int:
    """
    A Repel blocks wild Pokémon with a lower level than the lead: the first Pokémon in the party in
    Gen 1 (`wPartyMon1Level`), the first one that has not fainted in Gen 2 (`CheckRepelEffect`.)
    """
    from modules.pokemon_party import get_party

    party = get_party()
    if context.rom.is_gen1:
        if read_symbol("wRepelRemainingSteps", size=1)[0] == 0 or len(party) == 0:
            return 0
        return party[0].level
    if read_symbol("wRepelEffect", size=1)[0] == 0:
        return 0
    lead = party.first_non_fainted
    return lead.level if lead is not None else 0


def get_map_encounters_dict() -> dict:
    """
    Same shape as in Gen 3: `repel_level`, `active_ability` (always `None`), `active_items` (always
    empty), `regular` (the map's encounter table) and `effective` (encounters merged by species,
    with Repel taken into account.)

    Encounter rates in `regular` are the game's chance per step out of 256 (Gen 3 uses another
    scale.) Each encounter's `encounter_rate` is in percent in `regular` and a fraction (0-1) in
    `effective`, as in Gen 3.

    Gen 2: land encounters are those for the current time of day; the extras `time_of_day` and
    `land_encounters_by_time_of_day` have all three. Swarms, Headbutt trees and Rock Smash are not
    included. Surfing levels include the 0-4 level bonus the game adds.
    """
    from modules.pokemon_party import get_party

    key, _ = get_current_position()
    regular, extras = get_wild_encounters_for_gb_map(key)
    party = get_party()
    repel_level = _get_repel_level()

    if len(party) == 0:
        effective = EffectiveWildEncounterList(key[0], key[1], repel_level, None, [], regular, [], [], [], [], [], [])
    else:
        lead = party[0]
        effective = EffectiveWildEncounterList(
            map_group=key[0],
            map_number=key[1],
            repel_level=repel_level,
            active_ability=None,
            active_items=[],
            regular_encounters=regular,
            land_encounters=_calculate_effective_encounters(regular.land_encounters, "land", lead, repel_level),
            surf_encounters=_calculate_effective_encounters(regular.surf_encounters, "surf", lead, repel_level),
            rock_smash_encounters=[],
            old_rod_encounters=_calculate_effective_encounters(regular.old_rod_encounters, "fishing", lead, 0),
            good_rod_encounters=_calculate_effective_encounters(regular.good_rod_encounters, "fishing", lead, 0),
            super_rod_encounters=_calculate_effective_encounters(regular.super_rod_encounters, "fishing", lead, 0),
        )

    result = effective.to_dict()
    result["map_group"], result["map_number"] = key
    result.update(extras)
    return result


# ---------------------------------------------------------------------------------------------
# /trainer (the dashboard's Trainer page)
# ---------------------------------------------------------------------------------------------

# The Poké Balls of both generations, in the order the page lists them. The first four are always
# listed (with 0 if there are none), the others only when there are some.
BALL_NAMES = (
    "POKé BALL",
    "GREAT BALL",
    "ULTRA BALL",
    "MASTER BALL",
    "SAFARI BALL",
    "PARK BALL",
    "LEVEL BALL",
    "LURE BALL",
    "MOON BALL",
    "FRIEND BALL",
    "FAST BALL",
    "HEAVY BALL",
    "LOVE BALL",
)
ALWAYS_LISTED_BALLS = 4

# The status byte of a party Pokémon is the same in both generations (`constants/battle_constants.asm`):
# bits 0-2 are the turns left asleep, then one bit each for poisoned, burned, frozen and paralysed.
STATUS_SLEEP_MASK = 0b111
STATUS_FLAGS = ((3, "poisoned"), (4, "burned"), (5, "frozen"), (6, "paralysed"))

# Offset of the status byte in a party struct, and the struct's length.
GEN2_PARTY_STATUS = (0x20, 0x30)
GEN1_PARTY_STATUS = (0x04, 0x2C)
GEN2_PARTY_POKERUS = 0x1C


def _ball_key(name: str) -> str:
    return name.upper().replace("É", "E")


def _status_name(status: int, current_hp: int | None) -> str | None:
    if current_hp == 0:
        return "fainted"
    if status & STATUS_SLEEP_MASK:
        return "asleep"
    for bit, name in STATUS_FLAGS:
        if status & (1 << bit):
            return name
    return None


def _pokerus(value: int) -> str | None:
    """Gen 2 only: the high nibble is the strain, the low one the days left (0 once it is cured.)"""
    if value == 0:
        return None
    return "infected" if value & 0x0F else "cured"


def _move_details(pokemon: PokemonGen2) -> list[dict]:
    """The moves with their type and PP. The top 2 bits of a PP byte are the PP Ups used."""
    from modules.pokemon import get_move_by_index

    result = []
    for move_id, pp in zip(pokemon.move_ids, pokemon.pp):
        if move_id == 0:
            continue
        move = get_move_by_index(move_id)
        pp_ups = pp >> 6
        result.append(
            {
                "name": move.name,
                "type": move.type.name,
                "pp": pp & 0x3F,
                "max_pp": move.pp + min(move.pp // 5, 7) * pp_ups,
            }
        )
    return result


def _experience(pokemon: PokemonGen2) -> dict | None:
    """Total EXP, and the EXP at which the current and the next level start (`None` at level 100.)"""
    if pokemon.experience is None:
        return None
    level_up_type = pokemon.species.level_up_type
    level = pokemon.level
    return {
        "total": pokemon.experience,
        "this_level": level_up_type.get_experience_needed_for_level(level),
        "next_level": level_up_type.get_experience_needed_for_level(level + 1) if level < 100 else None,
    }


def _party_entries() -> list[dict]:
    from modules.pokemon_party import get_party

    status_offset, struct_length = GEN1_PARTY_STATUS if context.rom.is_gen1 else GEN2_PARTY_STATUS
    result = []
    for index, pokemon in enumerate(get_party()):
        entry = pokemon.to_dict()
        if pokemon.is_egg:
            result.append(entry)
            continue
        struct = read_symbol("wPartyMon1", offset=index * struct_length, size=struct_length)
        types = [t.name for t in pokemon.species.types]
        if context.rom.is_gen1:
            # The species data is Gen 2's (Gen 3's for #1-251), where Magnemite and Magneton are also Steel.
            types = [name for name in types if name not in ("Steel", "Dark")] or types
        entry.update(
            {
                "status": _status_name(struct[status_offset], pokemon.current_hp),
                "types": list(dict.fromkeys(types)),
                "move_details": _move_details(pokemon),
                "experience": _experience(pokemon),
                "pokerus": None if context.rom.is_gen1 else _pokerus(struct[GEN2_PARTY_POKERUS]),
            }
        )
        result.append(entry)
    return result


def _balls(bag: dict, pc_items: list[dict]) -> list[dict]:
    def count(items: list[dict]) -> dict[str, int]:
        counts = {}
        for entry in items:
            key = _ball_key(entry["item"])
            counts[key] = counts.get(key, 0) + entry["quantity"]
        return counts

    # Gen 2 has a pocket for them, Gen 1 keeps them with everything else.
    in_bag = count(bag["poke_balls"] + bag["items"])
    in_pc = count(pc_items)
    result = []
    for index, name in enumerate(BALL_NAMES):
        key = _ball_key(name)
        bag_count, pc_count = in_bag.get(key, 0), in_pc.get(key, 0)
        if index < ALWAYS_LISTED_BALLS or bag_count or pc_count:
            result.append({"item": name, "bag": bag_count, "pc": pc_count})
    return result


def _box_counts() -> dict:
    """How full the PC boxes are, without reading the Pokémon in them (see `_gen2_boxes()`/`_gen1_boxes()`.)"""
    counts = []
    if context.rom.is_gen1:
        current_box = read_symbol("wCurrentBoxNum", size=1)[0]
        active_box_index = current_box & 0x7F
        for box_index in range(12):
            if box_index == active_box_index:
                count = read_symbol("wBoxCount", size=1)[0]
            elif current_box & 0x80:
                count = read_symbol(f"sBox{box_index + 1}", size=1)[0]
            else:
                count = 0
            counts.append(count if count <= MONS_PER_BOX else 0)
        names = [f"BOX {index + 1}" for index in range(12)]
    else:
        active_box_index = read_symbol("wCurBox", size=1)[0] & 0x0F
        raw_names = read_symbol("wBoxNames", size=14 * 9)
        names = []
        for box_index in range(14):
            prefix = "sBox" if box_index == active_box_index else f"sBox{box_index + 1}"
            count = read_symbol(f"{prefix}Count", size=1)[0]
            counts.append(count if count <= MONS_PER_BOX else 0)
            names.append(decode_string(raw_names[box_index * 9 : (box_index + 1) * 9]) or f"BOX{box_index + 1}")
    return {
        "active_box_index": active_box_index,
        "active_box_name": names[active_box_index],
        "box_size": MONS_PER_BOX,
        "boxes": counts,
        "stored": sum(counts),
        "capacity": MONS_PER_BOX * len(counts),
    }


# Phone contacts that are not rematch trainers (`constants/phone_constants.asm`.) Beverly and Derek
# call when they have a Nugget for the player (bit in `wDailyPhoneItemFlags`.)
_OTHER_PHONE_CONTACTS = {
    1: ("Mom", None),
    2: ("Prof. Oak", None),
    3: ("Bill", None),
    4: ("Prof. Elm", None),
    6: ("Pokéfan Beverly", (0, "Nugget")),
    22: ("Juggler Irwin", None),
    28: ("Pokéfan Derek", (6, "Nugget")),
    34: ("Black Belt Kenji", None),
    37: ("Buena", None),
}


def _phone_contacts() -> dict | None:
    """
    :return: The Pokégear's phone list (Crystal only) in the order the phone card shows it, with
             each rematch trainer's call slot, whether they wait for a rematch, whether they have a
             gift ready and what the next rematch pays; None if the player has no phone yet.
    """
    if not context.rom.is_crystal:
        return None
    from modules.modes.gen2._pokegear import CONTACT_LIST_SIZE, has_phone
    from modules.modes.gen2._rematch_trainers import (
        TRAINERS_BY_PHONE_ID,
        WEEKDAY_NAMES,
        flag_is_set,
        rematch_payout,
    )
    from modules.map_gb import map_name_for_key

    if not has_phone():
        return None
    phone_list = [phone_id for phone_id in read_symbol("wPhoneList", size=CONTACT_LIST_SIZE) if phone_id != 0]
    rematch_flags = read_symbol("wDailyRematchFlags", size=4)
    item_flags = read_symbol("wDailyPhoneItemFlags", size=4)
    called_flags = read_symbol("wDailyPhoneTimeOfDayFlags", size=4)
    contacts = []
    for phone_id in phone_list:
        trainer = TRAINERS_BY_PHONE_ID.get(phone_id)
        if trainer is not None:
            gift = (trainer.gift_bit, trainer.gift_name) if trainer.gift_bit is not None else None
            contacts.append(
                {
                    "phone_id": phone_id,
                    "name": trainer.name,
                    "trainer": True,
                    "location": _pretty_name(map_name_for_key(trainer.map_key)),
                    "call_weekday": WEEKDAY_NAMES[trainer.call_weekday],
                    "call_time": trainer.call_time,
                    "called_today": flag_is_set(called_flags, trainer.rematch_bit),
                    "ready_for_rematch": flag_is_set(rematch_flags, trainer.rematch_bit),
                    "rematch_payout": rematch_payout(trainer),
                    "gift": gift[1] if gift else None,
                    "gift_ready": bool(gift) and flag_is_set(item_flags, gift[0]),
                    "keep_in_phone": trainer.keep_in_phone,
                }
            )
        else:
            name, gift = _OTHER_PHONE_CONTACTS.get(phone_id, (f"Contact {phone_id}", None))
            contacts.append(
                {
                    "phone_id": phone_id,
                    "name": name,
                    "trainer": False,
                    "location": None,
                    "call_weekday": None,
                    "call_time": None,
                    "called_today": False,
                    "ready_for_rematch": False,
                    "rematch_payout": None,
                    "gift": gift[1] if gift else None,
                    "gift_ready": bool(gift) and flag_is_set(item_flags, gift[0]),
                    "keep_in_phone": phone_id in (1, 4),
                }
            )
    return {"size": CONTACT_LIST_SIZE, "contacts": contacts}


def get_trainer_dict() -> dict:
    """
    Everything the dashboard's Trainer page shows, in one go: the trainer (as `/player`), the party
    (as `/party`, plus `status`, `types`, `move_details`, `experience` and `pokerus`), Poké Balls in
    the bag and the PC, the bag's pockets and the PC's items (as `/items`), the Pokédex counts, how
    full the PC boxes are, the Repel that is active, the Day-Care (as `/daycare`) and, in Crystal,
    the Pokégear's phone contacts (`phone`, None without a phone.)
    """
    from modules.memory import game_has_started

    if not game_has_started():
        return {"available": False, "reason": "No save has been loaded yet (the game is at the title screen)."}

    items = get_items_dict()
    pokedex = get_pokedex_dict()
    repel_steps = read_symbol("wRepelRemainingSteps" if context.rom.is_gen1 else "wRepelEffect", size=1)[0]
    return {
        "available": True,
        "generation": 1 if context.rom.is_gen1 else 2,
        "game": context.rom.game_name,
        "player": get_player_dict(),
        "party": _party_entries(),
        "balls": _balls(items["bag"], items["storage"]),
        "bag": items["bag"],
        "pc_items": items["storage"],
        "pokedex": {
            "seen": len(pokedex["seen"]),
            "owned": len(pokedex["owned"]),
            "total": 151 if context.rom.is_gen1 else 251,
        },
        "pc_boxes": _box_counts(),
        "repel": {"steps": repel_steps, "level": _get_repel_level()},
        "daycare": get_daycare_dict(),
        "phone": _phone_contacts(),
    }
