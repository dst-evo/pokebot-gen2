"""
Generation 1 (Red/Blue/Yellow) Pokémon.

Gen 1 has no shinies, but a Pokémon keeps its DVs when it is moved to Gen 2 (Time Capsule
trade or PKHeX), and Gen 2 decides shininess from the DVs alone. So a Gen 1 Pokémon is
treated as shiny if it *would be shiny in Gen 2*.

To keep the rest of the bot (stats database, encounter handling, Discord, dashboard,
`.pk2` export) generation-agnostic, a Gen 1 Pokémon is represented as the Gen 2 Pokémon it
becomes after the transfer: `PokemonGen1` is a `PokemonGen2` whose species is the National
Dex number (Gen 1 uses its own internal species order), with no held item and Gen 2's
gender rule applied to its DVs. The Gen 1-only parts (catch rate, internal species index,
the single Special stat) are kept as extra attributes.

Struct layouts are taken from pret/pokeyellow's `macros/ram.asm`. Multi-byte numbers are
big-endian, as in Gen 2.
"""

from typing import TYPE_CHECKING

from modules.game import decode_string
from modules.pokemon_gen2 import DVs, PokemonGen2, Stats

if TYPE_CHECKING:
    from modules.battle_state import EncounterType

NUM_SPECIES_GEN1 = 151

# `PokedexOrder` in pokeyellow's `data/pokemon/dex_order.asm`: the National Dex number for each
# internal species index (1-190). 0 marks the unused MissingNo. slots.
# fmt: off
_DEX_NUMBER_BY_INTERNAL_INDEX = (
    0,
    112, 115, 32, 35, 21, 100, 34, 80, 2, 103,
    108, 102, 88, 94, 29, 31, 104, 111, 131, 59,
    151, 130, 90, 72, 92, 123, 120, 9, 127, 114,
    0, 0, 58, 95, 22, 16, 79, 64, 75, 113,
    67, 122, 106, 107, 24, 47, 54, 96, 76, 0,
    126, 0, 125, 82, 109, 0, 56, 86, 50, 128,
    0, 0, 0, 83, 48, 149, 0, 0, 0, 84,
    60, 124, 146, 144, 145, 132, 52, 98, 0, 0,
    0, 37, 38, 25, 26, 0, 0, 147, 148, 140,
    141, 116, 117, 0, 0, 27, 28, 138, 139, 39,
    40, 133, 136, 135, 134, 66, 41, 23, 46, 61,
    62, 13, 14, 15, 0, 85, 57, 51, 49, 87,
    0, 0, 10, 11, 12, 68, 0, 55, 97, 42,
    150, 143, 129, 0, 0, 89, 0, 99, 91, 0,
    101, 36, 110, 53, 105, 0, 93, 63, 65, 17,
    18, 121, 1, 3, 73, 0, 118, 119, 0, 0,
    0, 0, 77, 78, 19, 20, 33, 30, 74, 137,
    142, 0, 81, 0, 0, 4, 7, 5, 8, 6,
    0, 0, 0, 0, 43, 44, 45, 69, 70, 71,
)
# fmt: on

PARTY_STRUCT_LENGTH = 0x2C  # 44
BOX_STRUCT_LENGTH = 0x21  # 33
BATTLE_STRUCT_LENGTH = 0x1D  # 29
NAME_LENGTH = 11

# wBattleType values (`constants/battle_constants.asm`)
BATTLE_TYPE_NORMAL = 0
BATTLE_TYPE_OLD_MAN = 1
BATTLE_TYPE_SAFARI = 2
BATTLE_TYPE_RUN = 3
BATTLE_TYPE_PIKACHU = 4

# wWalkBikeSurfState: 0 walking, 1 biking, 2 surfing
WALK_BIKE_SURF_STATE_SURFING = 2


def internal_index_to_dex_number(internal_index: int) -> int:
    """:return: The National Dex number for a Gen 1 internal species index, or 0 if there is none."""
    if 0 < internal_index < len(_DEX_NUMBER_BY_INTERNAL_INDEX):
        return _DEX_NUMBER_BY_INTERNAL_INDEX[internal_index]
    return 0


def dex_number_to_internal_index(dex_number: int) -> int:
    try:
        return _DEX_NUMBER_BY_INTERNAL_INDEX.index(dex_number) if dex_number > 0 else 0
    except ValueError:
        return 0


class PokemonGen1(PokemonGen2):
    """
    A Gen 1 Pokémon, presented as the Gen 2 Pokémon it turns into when it is transferred.
    `species_id` is the National Dex number; the internal index is `internal_species_id`.
    """

    def __init__(self, *args, internal_species_id: int = 0, catch_rate: int = 0, **kwargs):
        super().__init__(*args, **kwargs)
        self.internal_species_id = internal_species_id
        self.catch_rate = catch_rate

    @classmethod
    def _base_arguments(cls, data: bytes) -> dict:
        internal_species = data[0x00]
        return {
            "species_id": internal_index_to_dex_number(internal_species),
            "internal_species_id": internal_species,
            # Byte 0x07 is the catch rate in Gen 1; the Time Capsule turns it into a held item,
            # which is not modelled here.
            "held_item_id": 0,
            "catch_rate": data[0x07],
            "moves": tuple(data[0x08:0x0C]),
            # Gen 1 has no friendship; Gen 2 gives transferred Pokémon the base value of 70.
            "friendship": 70,
        }

    @classmethod
    def from_party_struct(cls, data: bytes, nickname: str | None = None) -> "PokemonGen1":
        """
        `box_struct`/`party_struct` in pokeyellow's `macros/ram.asm` (33/44 bytes):
        0x00 species, 0x01 HP (BE), 0x03 level (box), 0x04 status, 0x05 types (2), 0x07 catch rate,
        0x08 moves[4], 0x0C OT ID (BE), 0x0E EXP (3 bytes BE), 0x11 stat EXP (5x2 bytes BE),
        0x1B DVs (2), 0x1D PP[4]; party only: 0x21 level, 0x22 max HP, Atk, Def, Spe, Spc (BE)
        """
        if len(data) not in (BOX_STRUCT_LENGTH, PARTY_STRUCT_LENGTH):
            raise ValueError(f"Expected 33 or 44 bytes of Gen 1 Pokémon data, got {len(data)}.")
        stats = None
        level = data[0x03]
        if len(data) == PARTY_STRUCT_LENGTH:
            level = data[0x21]
            stats = _stats_from_bytes(data[0x22:0x2C])
        return cls(
            **cls._base_arguments(data),
            dvs=DVs.from_bytes(data[0x1B:0x1D]),
            level=level,
            current_hp=int.from_bytes(data[0x01:0x03], "big"),
            stats=stats,
            ot_id=int.from_bytes(data[0x0C:0x0E], "big"),
            experience=int.from_bytes(data[0x0E:0x11], "big"),
            nickname=nickname,
            source="party" if len(data) == PARTY_STRUCT_LENGTH else "box",
            pp=tuple(data[0x1D:0x21]),
        )

    @classmethod
    def from_battle_struct(cls, data: bytes, ot_id: int | None = None) -> "PokemonGen1":
        """
        `battle_struct` in pokeyellow's `macros/ram.asm` (29 bytes):
        0x00 species, 0x01 HP (BE), 0x03 party position, 0x04 status, 0x05 types (2), 0x07 catch rate,
        0x08 moves[4], 0x0C DVs (2), 0x0E level, 0x0F max HP, Atk, Def, Spe, Spc (BE), 0x19 PP[4]
        """
        if len(data) < BATTLE_STRUCT_LENGTH:
            raise ValueError(f"Expected 29 bytes of Gen 1 battle data, got {len(data)}.")
        return cls(
            **cls._base_arguments(data),
            dvs=DVs.from_bytes(data[0x0C:0x0E]),
            level=data[0x0E],
            current_hp=int.from_bytes(data[0x01:0x03], "big"),
            stats=_stats_from_bytes(data[0x0F:0x19]),
            ot_id=ot_id,
            source="battle",
            pp=tuple(data[0x19:0x1D]),
        )

    @property
    def is_valid(self) -> bool:
        return 1 <= self.species_id <= NUM_SPECIES_GEN1

    def to_dict(self) -> dict:
        result = super().to_dict()
        result["generation"] = 1
        result["internal_species_id"] = self.internal_species_id
        result["catch_rate"] = self.catch_rate
        return result


def _stats_from_bytes(data: bytes) -> Stats:
    hp, attack, defense, speed, special = (
        int.from_bytes(data[offset : offset + 2], "big") for offset in range(0, 10, 2)
    )
    return Stats(hp, attack, defense, speed, special, special)


def get_wild_opponent_gen1() -> PokemonGen1:
    """:return: The Pokémon the player is currently battling (`wEnemyMon`)."""
    from modules.memory import read_symbol

    player_id = int.from_bytes(read_symbol("wPlayerID", size=2), "big")
    return PokemonGen1.from_battle_struct(read_symbol("wEnemyMon", size=BATTLE_STRUCT_LENGTH), ot_id=player_id)


def get_party_gen1() -> list[PokemonGen1]:
    from modules.memory import read_symbol

    count = min(6, read_symbol("wPartyCount", size=1)[0])
    party = []
    for index in range(count):
        data = read_symbol("wPartyMon1", offset=index * PARTY_STRUCT_LENGTH, size=PARTY_STRUCT_LENGTH)
        nickname = decode_string(read_symbol("wPartyMonNicks", offset=index * NAME_LENGTH, size=NAME_LENGTH))
        party.append(PokemonGen1.from_party_struct(data, nickname))
    return party


def get_box_count_gen1() -> int:
    """:return: Number of Pokémon in the current PC box (which Gen 1 keeps in WRAM.)"""
    from modules.memory import read_symbol

    return read_symbol("wBoxCount", size=1)[0]


def get_box_pokemon_gen1(index: int) -> PokemonGen1 | None:
    from modules.memory import read_symbol

    if index >= get_box_count_gen1():
        return None
    data = read_symbol("wBoxMon1", offset=index * BOX_STRUCT_LENGTH, size=BOX_STRUCT_LENGTH)
    nickname = decode_string(read_symbol("wBoxMonNicks", offset=index * NAME_LENGTH, size=NAME_LENGTH))
    return PokemonGen1.from_party_struct(data, nickname)


def get_gen1_battle_mode() -> int:
    """
    :return: 0 = not in battle, 1 = wild battle, 2 = trainer battle (like Crystal's `wBattleMode`.)
             `wIsInBattle` is -1 while the player blacks out; that is reported as 0.
    """
    from modules.memory import read_symbol

    value = read_symbol("wIsInBattle", size=1)[0]
    return value if value in (1, 2) else 0


def get_gen1_encounter_type() -> "EncounterType":
    """
    Derives the encounter type from `wIsInBattle`, `wBattleType` and whether the player is
    surfing. Bot modes that know better (fishing with a particular rod, static encounters)
    can override the result.
    """
    from modules.battle_state import EncounterType
    from modules.memory import read_symbol

    if get_gen1_battle_mode() == 2:
        return EncounterType.Trainer

    battle_type = read_symbol("wBattleType", size=1)[0]
    if battle_type in (BATTLE_TYPE_OLD_MAN, BATTLE_TYPE_PIKACHU):
        return EncounterType.Tutorial
    if read_symbol("wWalkBikeSurfState", size=1)[0] == WALK_BIKE_SURF_STATE_SURFING:
        return EncounterType.Surfing
    return EncounterType.Land
