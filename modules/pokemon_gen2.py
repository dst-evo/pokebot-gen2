"""
Data classes for Generation 2 (Gold/Silver/Crystal) Pokémon.

Unlike in Gen 3, Gen 2 Pokémon data is not encrypted and there is no personality value.
Most individual traits (gender, shininess, Unown letter, Hidden Power) are derived from
the four 'DVs' (determinant values, 0-15) instead.

Multi-byte numbers (stats, HP, EXP, OT ID) are stored big-endian.

Struct layouts are taken from pret/pokecrystal's `macros/ram.asm`. Species names and
base data (for the gender ratio) are read straight from the ROM, so this does not depend
on any of the Gen 3 JSON data files.
"""

from dataclasses import dataclass
from functools import cached_property
from typing import Literal

from modules.context import context
from modules.game import decode_string, get_symbol

# `BASE_DATA_SIZE` and `BASE_GENDER` in pokecrystal's `constants/pokemon_data_constants.asm`
BASE_DATA_SIZE = 0x20
BASE_GENDER_OFFSET = 0x0D
GENDER_F0 = 0x00
GENDER_F100 = 0xFE
GENDER_UNKNOWN = 0xFF

POKEMON_NAME_LENGTH = 10
NUM_SPECIES = 251

SPECIES_UNOWN = 201

# BATTLETYPE_* constants from pokecrystal's `constants/battle_constants.asm`
BATTLE_TYPES = {
    0: "Normal",
    1: "CanLose",
    2: "Debug",
    3: "Tutorial",
    4: "Fish",
    5: "Roaming",
    6: "Contest",
    7: "ForceShiny",
    8: "Tree",
    9: "Trap",
    10: "ForceItem",
    11: "Celebi",
    12: "Suicune",
}
BATTLE_TYPE_FORCE_SHINY = 7


def _read_rom(symbol: str, offset: int, size: int) -> bytes:
    address, _ = get_symbol(symbol)
    return context.emulator.read_bytes(address + offset, size)


def get_species_name(species_id: int) -> str:
    if not 1 <= species_id <= NUM_SPECIES:
        return f"Unknown #{species_id}"
    encoded_name = _read_rom("PokemonNames", (species_id - 1) * POKEMON_NAME_LENGTH, POKEMON_NAME_LENGTH)
    return decode_string(encoded_name).strip()


def get_species_gender_ratio(species_id: int) -> int:
    if not 1 <= species_id <= NUM_SPECIES:
        return GENDER_UNKNOWN
    return _read_rom("BaseData", (species_id - 1) * BASE_DATA_SIZE + BASE_GENDER_OFFSET, 1)[0]


@dataclass(frozen=True)
class DVs:
    """Determinant values (Gen 1/2 equivalent of IVs), each 0-15."""

    attack: int
    defense: int
    speed: int
    special: int

    @classmethod
    def from_bytes(cls, data: bytes) -> "DVs":
        return cls(attack=data[0] >> 4, defense=data[0] & 0xF, speed=data[1] >> 4, special=data[1] & 0xF)

    @property
    def hp(self) -> int:
        """The HP DV is not stored, it is made up of the lowest bit of each of the other DVs."""
        return ((self.attack & 1) << 3) | ((self.defense & 1) << 2) | ((self.speed & 1) << 1) | (self.special & 1)

    @property
    def sum(self) -> int:
        """Sum of all five DVs (including HP), 0-75."""
        return self.hp + self.attack + self.defense + self.speed + self.special

    @property
    def is_shiny(self) -> bool:
        """
        A Pokémon is shiny if its Defense, Speed and Special DVs are 10 and its Attack DV
        is 2, 3, 6, 7, 10, 11, 14 or 15 (i.e. has bit 1 set). See `CheckShininess` in pokecrystal.
        """
        return self.defense == 10 and self.speed == 10 and self.special == 10 and bool(self.attack & 0b0010)

    @property
    def shiny_distance(self) -> int:
        """
        How many DVs would need to change for this to be shiny (0 = shiny, 4 = nowhere near.)
        Stands in for Gen 3's 'shiny value' in logs.
        """
        return int(self.defense != 10) + int(self.speed != 10) + int(self.special != 10) + int(not self.attack & 0b0010)

    @property
    def unown_letter(self) -> str:
        """
        Unown's letter is made from bits 1-2 of each DV, see `GetUnownLetter` in pokecrystal.
        """
        value = (
            ((self.attack & 0b0110) << 5)
            | ((self.defense & 0b0110) << 3)
            | ((self.speed & 0b0110) << 1)
            | ((self.special & 0b0110) >> 1)
        )
        return chr(ord("A") + value // 10)

    @property
    def hidden_power_type(self) -> str:
        types = [
            "Fighting",
            "Flying",
            "Poison",
            "Ground",
            "Rock",
            "Bug",
            "Ghost",
            "Steel",
            "Fire",
            "Water",
            "Grass",
            "Electric",
            "Psychic",
            "Ice",
            "Dragon",
            "Dark",
        ]
        return types[((self.attack & 0b11) << 2) | (self.defense & 0b11)]

    @property
    def hidden_power_damage(self) -> int:
        msb = ((self.special >> 3) & 1) | (((self.speed >> 3) & 1) << 1)
        msb |= (((self.defense >> 3) & 1) << 2) | (((self.attack >> 3) & 1) << 3)
        return (5 * msb + (self.special & 0b11)) // 2 + 31

    def to_dict(self) -> dict:
        return {
            "hp": self.hp,
            "attack": self.attack,
            "defense": self.defense,
            "speed": self.speed,
            "special": self.special,
        }

    def __str__(self) -> str:
        return f"HP {self.hp} / Atk {self.attack} / Def {self.defense} / Spe {self.speed} / Spc {self.special}"


@dataclass(frozen=True)
class Stats:
    hp: int
    attack: int
    defense: int
    speed: int
    special_attack: int
    special_defense: int


class PokemonGen2:
    """
    A Gen 2 Pokémon, created either from a 48-byte party struct, a 32-byte box struct or
    the 32-byte battle struct (`wEnemyMon`/`wBattleMon`), which has a different layout.
    """

    def __init__(
        self,
        species: int,
        held_item: int,
        moves: tuple[int, int, int, int],
        dvs: DVs,
        level: int,
        friendship: int,
        current_hp: int | None = None,
        stats: Stats | None = None,
        ot_id: int | None = None,
        experience: int | None = None,
        nickname: str | None = None,
        source: Literal["party", "box", "battle"] = "party",
        raw_data: bytes = b"",
    ):
        self.species = species
        self.held_item = held_item
        self.moves = moves
        self.dvs = dvs
        self.level = level
        self.friendship = friendship
        self.current_hp = current_hp
        self.stats = stats
        self.ot_id = ot_id
        self.experience = experience
        self._nickname = nickname
        self.source = source
        self.data = raw_data

    @classmethod
    def from_party_struct(cls, data: bytes, nickname: str | None = None) -> "PokemonGen2":
        """
        `party_struct` in pokecrystal's `macros/ram.asm` (48 bytes, the first 32 are the box struct):
        0x00 species, 0x01 item, 0x02 moves[4], 0x06 OT ID (BE), 0x08 EXP (3 bytes BE),
        0x0B stat EXP (5x2 bytes BE), 0x15 DVs (2), 0x17 PP[4], 0x1B happiness, 0x1C Pokérus,
        0x1D caught data (2), 0x1F level, 0x20 status, 0x21 unused, 0x22 HP (BE), 0x24 max HP (BE),
        0x26 Atk, Def, Spe, SpA, SpD (BE)
        """
        if len(data) not in (32, 48):
            raise ValueError(f"Expected 32 or 48 bytes of Gen 2 Pokémon data, got {len(data)}.")
        current_hp = None
        stats = None
        if len(data) == 48:
            current_hp = int.from_bytes(data[0x22:0x24], "big")
            stats = Stats(*(int.from_bytes(data[offset : offset + 2], "big") for offset in range(0x24, 0x30, 2)))
        return cls(
            species=data[0x00],
            held_item=data[0x01],
            moves=tuple(data[0x02:0x06]),
            ot_id=int.from_bytes(data[0x06:0x08], "big"),
            experience=int.from_bytes(data[0x08:0x0B], "big"),
            dvs=DVs.from_bytes(data[0x15:0x17]),
            friendship=data[0x1B],
            level=data[0x1F],
            current_hp=current_hp,
            stats=stats,
            nickname=nickname,
            source="party" if len(data) == 48 else "box",
            raw_data=bytes(data),
        )

    @classmethod
    def from_battle_struct(cls, data: bytes) -> "PokemonGen2":
        """
        `battle_struct` in pokecrystal's `macros/ram.asm` (32 bytes):
        0x00 species, 0x01 item, 0x02 moves[4], 0x06 DVs (2), 0x08 PP[4], 0x0C happiness, 0x0D level,
        0x0E status (2), 0x10 HP (BE), 0x12 max HP (BE), 0x14 Atk, Def, Spe, SpA, SpD (BE), 0x1E types (2)
        """
        if len(data) < 0x20:
            raise ValueError(f"Expected 32 bytes of Gen 2 battle data, got {len(data)}.")
        return cls(
            species=data[0x00],
            held_item=data[0x01],
            moves=tuple(data[0x02:0x06]),
            dvs=DVs.from_bytes(data[0x06:0x08]),
            friendship=data[0x0C],
            level=data[0x0D],
            current_hp=int.from_bytes(data[0x10:0x12], "big"),
            stats=Stats(*(int.from_bytes(data[offset : offset + 2], "big") for offset in range(0x12, 0x1E, 2))),
            source="battle",
            raw_data=bytes(data[:0x20]),
        )

    @cached_property
    def species_name(self) -> str:
        return get_species_name(self.species)

    @property
    def nickname(self) -> str:
        return self._nickname if self._nickname is not None else self.species_name

    @property
    def is_shiny(self) -> bool:
        return self.dvs.is_shiny

    @property
    def is_empty(self) -> bool:
        return self.species == 0

    @cached_property
    def gender(self) -> Literal["male", "female"] | None:
        ratio = get_species_gender_ratio(self.species)
        if ratio == GENDER_UNKNOWN:
            return None
        if ratio == GENDER_F0:
            return "male"
        if ratio == GENDER_F100:
            return "female"
        # See `GetGender` in pokecrystal: Attack and Speed DV are combined into one byte,
        # values up to the species' gender ratio are female.
        combined = (self.dvs.attack << 4) | self.dvs.speed
        return "female" if combined <= ratio else "male"

    @property
    def unown_letter(self) -> str | None:
        return self.dvs.unown_letter if self.species == SPECIES_UNOWN else None

    @property
    def species_name_for_stats(self) -> str:
        if self.species == SPECIES_UNOWN:
            return f"{self.species_name} ({self.unown_letter})"
        return self.species_name

    def to_dict(self) -> dict:
        return {
            "species": {"index": self.species, "name": self.species_name},
            "nickname": self.nickname,
            "level": self.level,
            "held_item": self.held_item,
            "moves": list(self.moves),
            "dvs": self.dvs.to_dict(),
            "dv_sum": self.dvs.sum,
            "is_shiny": self.is_shiny,
            "gender": self.gender,
            "unown_letter": self.unown_letter,
            "hidden_power": {"type": self.dvs.hidden_power_type, "damage": self.dvs.hidden_power_damage},
            "current_hp": self.current_hp,
            "stats": self.stats.__dict__ if self.stats is not None else None,
        }

    def __str__(self) -> str:
        gender = {"male": " ♂", "female": " ♀"}.get(self.gender, "")
        shiny = " (SHINY)" if self.is_shiny else ""
        return f"{self.species_name_for_stats}{gender} Lv. {self.level}{shiny}"


def get_wild_opponent() -> PokemonGen2:
    """
    :return: The wild Pokémon the player is currently battling (`wEnemyMon`).
    """
    from modules.memory import read_symbol

    return PokemonGen2.from_battle_struct(read_symbol("wEnemyMon", size=0x20))


def get_battle_type() -> int:
    from modules.memory import read_symbol

    return read_symbol("wBattleType", size=1)[0]


def get_party_gen2() -> list[PokemonGen2]:
    from modules.memory import read_symbol

    count = min(6, read_symbol("wPartyCount", size=1)[0])
    party = []
    for index in range(count):
        data = read_symbol("wPartyMon1", offset=index * 0x30, size=0x30)
        nickname = decode_string(read_symbol("wPartyMonNicknames", offset=index * 11, size=11))
        party.append(PokemonGen2.from_party_struct(data, nickname))
    return party
