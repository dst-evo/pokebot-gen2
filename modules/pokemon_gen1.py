"""
Generation 1 (Red/Blue/Yellow) Pokémon.

Gen 1 has no shinies, but a Pokémon keeps its DVs when it is moved to Gen 2 (Time Capsule
trade or PKHeX), and Gen 2 decides shininess from the DVs alone. So a Gen 1 Pokémon is
treated as shiny if it *would be shiny in Gen 2*.

To keep the rest of the bot (stats database, encounter handling, Discord, dashboard)
generation-agnostic, a Gen 1 Pokémon is represented as the Gen 2 Pokémon it
becomes after the transfer: `PokemonGen1` is a `PokemonGen2` whose species is the National
Dex number (Gen 1 uses its own internal species order), with no held item and Gen 2's
gender rule applied to its DVs. The Gen 1-only parts (catch rate, internal species index,
the single Special stat) are kept as extra attributes, along with the original Gen 1 struct,
so that the Pokémon can be exported as a Gen 1 `.pk1` file (see `to_pk1()`).

Struct layouts are taken from pret/pokeyellow's `macros/ram.asm`. Multi-byte numbers are
big-endian, as in Gen 2.
"""

import math
from typing import TYPE_CHECKING

from modules.context import context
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

# Size of a `base_stats` entry in `data/pokemon/base_stats/*.asm`, and the offsets used here.
BASE_STATS_LENGTH = 28
BASE_STATS_OFFSET_STATS = 1  # HP, Attack, Defense, Speed, Special
BASE_STATS_OFFSET_GROWTH_RATE = 19

# `GrowthRateTable` in `data/growth_rates.asm`: (a, b, c, d, e) for a/b*n^3 + c*n^2 + d*n - e.
GROWTH_RATES = (
    (1, 1, 0, 0, 0),  # medium fast
    (3, 4, 10, 0, 30),  # slightly fast (unused)
    (3, 4, 20, 0, 70),  # slightly slow (unused)
    (6, 5, -15, 100, 140),  # medium slow
    (4, 5, 0, 0, 0),  # fast
    (5, 4, 0, 0, 0),  # slow
)

# `MonsterNames` entries are 10 bytes long (without the terminator.)
MONSTER_NAME_LENGTH = 10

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

    def __init__(self, *args, internal_species_id: int = 0, catch_rate: int = 0, gen1_data: bytes = b"", **kwargs):
        super().__init__(*args, **kwargs)
        self.internal_species_id = internal_species_id
        self.catch_rate = catch_rate
        # The struct this Pokémon was read from, as it is in Gen 1 memory (33, 44 or 29 bytes.)
        self.gen1_data = bytes(gen1_data)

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
            gen1_data=data,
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
            gen1_data=data[:BATTLE_STRUCT_LENGTH],
        )

    @property
    def is_valid(self) -> bool:
        return 1 <= self.species_id <= NUM_SPECIES_GEN1

    def to_gen1_party_struct(self) -> bytes:
        """
        :return: The Pokémon as a 44-byte Gen 1 `party_struct`, the format `.pk1` files use.

        A party Pokémon is returned as it is in memory. A box Pokémon gets its level and
        stats added, the way the game does when it is withdrawn. A wild Pokémon is turned
        into the Pokémon the player would get by catching it: the player as Original
        Trainer, the minimum experience for its level and no stat experience.
        """
        data = self.gen1_data
        if len(data) == PARTY_STRUCT_LENGTH:
            return data

        if len(data) == BOX_STRUCT_LENGTH:
            base_stats = get_gen1_base_stats(self.species_id)
            stat_experience = tuple(int.from_bytes(data[0x11 + 2 * i : 0x13 + 2 * i], "big") for i in range(5))
            stats = calculate_gen1_stats(base_stats, self.dvs, stat_experience, data[0x03])
            return data + bytes([data[0x03]]) + b"".join(stat.to_bytes(2, "big") for stat in stats)

        if len(data) == BATTLE_STRUCT_LENGTH:
            growth_rate = get_gen1_growth_rate(self.species_id)
            return (
                data[0x00:0x03]  # species, HP
                + bytes([self.level])  # box level
                + data[0x04:0x0C]  # status, types, catch rate, moves
                + (self.ot_id or 0).to_bytes(2, "big")
                + experience_for_level(growth_rate, self.level).to_bytes(3, "big")
                + bytes(10)  # stat experience
                + data[0x0C:0x0E]  # DVs
                + data[0x19:0x1D]  # PP
                + bytes([self.level])
                + data[0x0F:0x19]  # max HP, Attack, Defense, Speed, Special
            )

        raise ValueError("This Pokémon was not read from Gen 1 memory, so it cannot be exported as a Gen 1 Pokémon.")

    @property
    def gen1_nickname(self) -> str:
        """:return: The nickname, or the species name as Gen 1 writes it (e.g. `MR.MIME`)."""
        if self._nickname is not None:
            return self._nickname
        try:
            return get_gen1_species_name(self.internal_species_id)
        except (RuntimeError, KeyError):
            return self.nickname

    def to_pk1(self, original_trainer_name: str) -> bytes:
        """
        The Pokémon in PKHeX's `.pk1` format: a party list holding a single Pokémon (69 bytes for
        non-Japanese games, see `PokeList1` and `PokeCrypto.SIZE_1ULIST` in PKHeX.Core):

        - 1 byte: number of Pokémon in the list (1)
        - 2 bytes: species list (the internal species index), terminated by $FF
        - 44 bytes: party struct
        - 11 bytes: Original Trainer name, terminated/padded with $50
        - 11 bytes: nickname, terminated/padded with $50
        """
        return (
            bytes([1, self.internal_species_id, 0xFF])
            + self.to_gen1_party_struct()
            + _encode_name(original_trainer_name)
            + _encode_name(self.gen1_nickname)
        )

    def to_dict(self) -> dict:
        result = super().to_dict()
        result["generation"] = 1
        result["internal_species_id"] = self.internal_species_id
        result["catch_rate"] = self.catch_rate
        return result


def _encode_name(name: str) -> bytes:
    from modules.game import encode_string

    encoded = encode_string(name, ignore_errors=True)[: NAME_LENGTH - 1].rstrip(b"\x50")
    return (encoded + b"\x50" * NAME_LENGTH)[:NAME_LENGTH]


def _read_base_stats_entry(dex_number: int) -> bytes:
    """
    :return: The `base_stats` entry of a species, from the ROM. Red and Blue keep Mew's entry
             apart from the others (`MewBaseStats`), Yellow has all 151 in `BaseStats`.
    """
    from modules.game import get_symbol

    if not 1 <= dex_number <= NUM_SPECIES_GEN1:
        raise ValueError(f"Not a Gen 1 species: {dex_number}")
    address, _ = get_symbol("BaseStats")
    if dex_number == NUM_SPECIES_GEN1:
        try:
            address, _ = get_symbol("MewBaseStats")
            dex_number = 1
        except RuntimeError:
            pass
    return context.emulator.read_bytes(address + (dex_number - 1) * BASE_STATS_LENGTH, BASE_STATS_LENGTH)


def get_gen1_base_stats(dex_number: int) -> tuple[int, int, int, int, int]:
    """:return: Base HP, Attack, Defense, Speed and Special of a species."""
    entry = _read_base_stats_entry(dex_number)
    return tuple(entry[BASE_STATS_OFFSET_STATS : BASE_STATS_OFFSET_STATS + 5])


def get_gen1_growth_rate(dex_number: int) -> int:
    """:return: The growth rate of a species (an index into `GROWTH_RATES`.)"""
    return _read_base_stats_entry(dex_number)[BASE_STATS_OFFSET_GROWTH_RATE]


def get_gen1_species_name(internal_index: int) -> str:
    """:return: The species name as the game writes it, from the ROM's `MonsterNames` table."""
    from modules.game import get_symbol

    address, _ = get_symbol("MonsterNames")
    name = context.emulator.read_bytes(address + (internal_index - 1) * MONSTER_NAME_LENGTH, MONSTER_NAME_LENGTH)
    return decode_string(name)


def experience_for_level(growth_rate: int, level: int) -> int:
    """`CalcExperience` in `engine/pokemon/experience.asm`: the experience needed to reach a level."""
    a, b, c, d, e = GROWTH_RATES[growth_rate]
    experience = (a * level**3) // b + c * level**2 + d * level - e
    return max(0, experience)


def calculate_gen1_stats(
    base_stats: tuple[int, ...], dvs: DVs, stat_experience: tuple[int, ...], level: int
) -> tuple[int, int, int, int, int]:
    """
    `CalcStat` in `engine/pokemon/stats.asm` (pokered's `home/move_mon.asm`):
    `((base + DV) * 2 + ceil(sqrt(stat exp)) / 4) * level / 100 + 5`, and `+ level + 10` for HP.
    """
    stat_dvs = (dvs.hp, dvs.attack, dvs.defense, dvs.speed, dvs.special)
    result = []
    for index, (base, dv, experience) in enumerate(zip(base_stats, stat_dvs, stat_experience)):
        root = min(255, math.isqrt(experience - 1) + 1 if experience > 0 else 0)
        value = ((base + dv) * 2 + root // 4) * level // 100
        result.append(value + (level + 10 if index == 0 else 5))
    return tuple(result)


def dvs_from_gen1_stats(
    base_stats: tuple[int, ...], stats: tuple[int, ...], level: int, stat_experience: tuple[int, ...] = (0,) * 5
) -> DVs | None:
    """
    Works out the DVs from a Pokémon's stats, the way a player would with the stat formula
    (`calculate_gen1_stats()`.)

    For a freshly caught Pokémon (no stat experience) this is exact from level 50 on: each DV
    point then adds at least 1 to the stat. At lower levels two DVs can give the same stat.

    :param stats: HP, Attack, Defense, Speed and Special, as the stats screen shows them.
    :return: The DVs, or `None` if the stats don't fit exactly one set of DVs (a lower level, or
             stats that were changed in battle, for example by Amnesia or paralysis, before the catch.)
    """
    candidates = []
    for index in range(5):
        matching = [
            dv
            for dv in range(16)
            if calculate_gen1_stats(base_stats, _single_dv(index, dv), stat_experience, level)[index] == stats[index]
        ]
        candidates.append(matching)
    if any(len(matching) != 1 for matching in candidates[1:]):
        return None
    dvs = DVs(attack=candidates[1][0], defense=candidates[2][0], speed=candidates[3][0], special=candidates[4][0])
    # The HP DV is made of the lowest bits of the other four, so the HP has to agree with them.
    if dvs.hp not in candidates[0]:
        return None
    return dvs


def _single_dv(index: int, dv: int) -> DVs:
    """:return: DVs with `dv` for stat `index` (0 = HP ... 4 = Special) and 0 elsewhere."""
    if index == 0:
        # HP's DV is derived from the others; only its value matters to the formula.
        return DVs(attack=(dv >> 3) & 1, defense=(dv >> 2) & 1, speed=(dv >> 1) & 1, special=dv & 1)
    values = [0, 0, 0, 0]
    values[index - 1] = dv
    return DVs(attack=values[0], defense=values[1], speed=values[2], special=values[3])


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
