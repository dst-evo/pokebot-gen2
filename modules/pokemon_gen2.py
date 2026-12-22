"""
Data classes for Generation 2 (Gold/Silver/Crystal) Pokémon.

Unlike in Gen 3, Gen 2 Pokémon data is not encrypted and there is no personality value.
Most individual traits (gender, shininess, Unown letter, Hidden Power) are derived from
the four 'DVs' (determinant values, 0-15) instead.

Multi-byte numbers (stats, HP, EXP, OT ID) are stored big-endian.

Struct layouts are taken from pret/pokecrystal's `macros/ram.asm`. Species data (names,
types, gender ratio) comes from the Gen 3 `species.json`, whose entries #1-251 match Gen 2
species IDs. Item names are read from the ROM.
"""

from dataclasses import dataclass
from typing import Literal, TYPE_CHECKING

from modules.context import context
from modules.game import decode_string, get_symbol

if TYPE_CHECKING:
    from modules.battle_state import EncounterType
    from modules.pokemon import Species

# Gender ratio constants (`constants/pokemon_data_constants.asm`), Gen 3 uses the same values.
GENDER_F0 = 0x00
GENDER_F100 = 0xFE
GENDER_UNKNOWN = 0xFF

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

# wPlayerState value while surfing (PLAYER_SURF in `constants/wram_constants.asm`)
PLAYER_STATE_SURF = 4
SPECIES_EGG = 0xFD
NAME_LENGTH = 11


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
    def shiny_value(self) -> int:
        """
        Distance to the closest shiny DV combination: 0 means shiny. Each point of Defense,
        Speed and Special away from 10 adds 1, and an Attack DV without bit 1 set adds 1.
        Ranges from 0 to 31.
        """
        return (
            abs(self.defense - 10) + abs(self.speed - 10) + abs(self.special - 10) + (0 if self.attack & 0b0010 else 1)
        )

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


@dataclass(frozen=True)
class Gen2Item:
    index: int
    name: str

    def to_dict(self) -> dict:
        return {"index": self.index, "name": self.name}


class Gen2IVsView:
    """
    Presents DVs with the attribute names of Gen 3's `StatValues`, so that code written
    against Gen 3 Pokémon (stats database, custom catch filters, ...) keeps working.

    Gen 2 has a single Special DV, which is used for both Sp. Atk and Sp. Def. Values are
    0-15 (not 0-31), so the sum is 0-90 when counted over six stats like Gen 3 does.
    """

    def __init__(self, dvs: DVs):
        self.hp = dvs.hp
        self.attack = dvs.attack
        self.defence = dvs.defense
        self.speed = dvs.speed
        self.special_attack = dvs.special
        self.special_defence = dvs.special

    def sum(self) -> int:
        # Gen 2 has a single Special DV, which this view shows as both Sp. Atk and Sp. Def. It is
        # only counted once, so this matches the 'DV sum' shown elsewhere (0-75).
        return self.hp + self.attack + self.defence + self.speed + self.special_attack

    def to_dict(self) -> dict:
        return {
            "hp": self.hp,
            "attack": self.attack,
            "defence": self.defence,
            "speed": self.speed,
            "special_attack": self.special_attack,
            "special_defence": self.special_defence,
        }


_item_names: list[str] = []


def get_item_name(item_id: int) -> str:
    """
    Item names are read from the ROM (`ItemNames`) the first time this is called, which has
    to happen on the main thread (the first encounter does that.)
    """
    if context.emulator is None:
        return f"Item #{item_id}"
    if len(_item_names) == 0:
        address, _ = get_symbol("ItemNames")
        data = context.emulator.read_bytes(address, 0x2000)
        cursor = 0
        while len(_item_names) < 256 and cursor < len(data):
            end = data.index(0x50, cursor)
            _item_names.append(decode_string(data[cursor : end + 1]).strip())
            cursor = end + 1
    if 1 <= item_id <= len(_item_names):
        return _item_names[item_id - 1]
    return f"Item #{item_id}"


class PokemonGen2:
    """
    A Gen 2 Pokémon, created either from a 48-byte party struct, a 32-byte box struct or
    the 32-byte battle struct (`wEnemyMon`/`wBattleMon`), which has a different layout.

    It exposes the parts of Gen 3's `Pokemon` interface that the stats database, encounter
    handling and plugins use (`species`, `personality_value`, `shiny_value`, `ivs`, ...)
    so those can handle both generations.
    """

    PARTY_STRUCT_LENGTH = 0x30

    def __init__(
        self,
        species_id: int,
        held_item_id: int,
        moves: tuple[int, ...],
        dvs: DVs,
        level: int,
        friendship: int,
        current_hp: int | None = None,
        stats: Stats | None = None,
        ot_id: int | None = None,
        experience: int | None = None,
        nickname: str | None = None,
        source: Literal["party", "box", "battle"] = "party",
        pp: tuple[int, ...] = (0, 0, 0, 0),
    ):
        self.species_id = species_id
        self.held_item_id = held_item_id
        self.move_ids = moves
        self.dvs = dvs
        self.level = level
        self.friendship = friendship
        self.current_hp = current_hp
        self.stats = stats
        self.ot_id = ot_id
        self.experience = experience
        self._nickname = nickname
        self.source = source
        self.pp = pp
        # In Gen 2 the egg flag is not part of the struct: `wPartySpecies` holds EGG (0xFD)
        # in place of the species for an egg, so whoever reads the party sets this.
        self.is_egg = False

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
            species_id=data[0x00],
            held_item_id=data[0x01],
            moves=tuple(data[0x02:0x06]),
            ot_id=int.from_bytes(data[0x06:0x08], "big"),
            experience=int.from_bytes(data[0x08:0x0B], "big"),
            dvs=DVs.from_bytes(data[0x15:0x17]),
            pp=tuple(data[0x17:0x1B]),
            friendship=data[0x1B],
            level=data[0x1F],
            current_hp=current_hp,
            stats=stats,
            nickname=nickname,
            source="party" if len(data) == 48 else "box",
        )

    @classmethod
    def from_battle_struct(cls, data: bytes, ot_id: int | None = None) -> "PokemonGen2":
        """
        `battle_struct` in pokecrystal's `macros/ram.asm` (32 bytes):
        0x00 species, 0x01 item, 0x02 moves[4], 0x06 DVs (2), 0x08 PP[4], 0x0C happiness, 0x0D level,
        0x0E status (2), 0x10 HP (BE), 0x12 max HP (BE), 0x14 Atk, Def, Spe, SpA, SpD (BE), 0x1E types (2)

        :param ot_id: Trainer ID to record (for wild Pokémon, the player's ID, which the
                      Pokémon would get if it were caught.)
        """
        if len(data) < 0x20:
            raise ValueError(f"Expected 32 bytes of Gen 2 battle data, got {len(data)}.")
        return cls(
            species_id=data[0x00],
            held_item_id=data[0x01],
            moves=tuple(data[0x02:0x06]),
            dvs=DVs.from_bytes(data[0x06:0x08]),
            pp=tuple(data[0x08:0x0C]),
            friendship=data[0x0C],
            level=data[0x0D],
            current_hp=int.from_bytes(data[0x10:0x12], "big"),
            # wEnemyMonMaxHP comes first, then the other stats
            stats=Stats(*(int.from_bytes(data[offset : offset + 2], "big") for offset in range(0x12, 0x1E, 2))),
            ot_id=ot_id,
            source="battle",
        )

    @property
    def data(self) -> bytes:
        """
        The Pokémon as a 48-byte party struct. This is what gets stored in the stats database,
        and `PokemonGen2.from_party_struct()` restores it. (Its length also tells it apart from
        Gen 3 data, which is 80 or 100 bytes long.)

        Battle structs do not contain EXP, stat EXP, Pokérus or caught data, so those are 0
        for wild encounters.
        """
        result = bytearray(self.PARTY_STRUCT_LENGTH)
        result[0x00] = self.species_id
        result[0x01] = self.held_item_id
        result[0x02:0x06] = bytes((list(self.move_ids) + [0, 0, 0, 0])[:4])
        result[0x06:0x08] = (self.ot_id or 0).to_bytes(2, "big")
        result[0x08:0x0B] = (self.experience or 0).to_bytes(3, "big")
        result[0x15] = (self.dvs.attack << 4) | self.dvs.defense
        result[0x16] = (self.dvs.speed << 4) | self.dvs.special
        result[0x17:0x1B] = bytes((list(self.pp) + [0, 0, 0, 0])[:4])
        result[0x1B] = self.friendship
        result[0x1F] = self.level
        if self.current_hp is not None:
            result[0x22:0x24] = self.current_hp.to_bytes(2, "big")
        if self.stats is not None:
            for index, value in enumerate(
                (
                    self.stats.hp,
                    self.stats.attack,
                    self.stats.defense,
                    self.stats.speed,
                    self.stats.special_attack,
                    self.stats.special_defense,
                )
            ):
                result[0x24 + 2 * index : 0x26 + 2 * index] = value.to_bytes(2, "big")
        return bytes(result)

    @property
    def species(self) -> "Species":
        """
        Gen 3's species data is indexed by national dex number for #1-251, which is also the
        Gen 2 species ID, so it can be reused for names, types and gender ratios.
        """
        from modules.pokemon import get_species_by_index

        return get_species_by_index(self.species_id)

    @property
    def species_name(self) -> str:
        return self.species.name

    def to_pk2(self, original_trainer_name: str) -> bytes:
        """
        The Pokémon in PKHeX's `.pk2` format: a party list holding a single Pokémon (73 bytes for
        non-Japanese games, see `PokeList2` and `PokeCrypto.SIZE_2ULIST` in PKHeX.Core):

        - 1 byte: number of Pokémon in the list (1)
        - 2 bytes: species list (the species, or $FD for an egg), terminated by $FF
        - 48 bytes: party struct
        - 11 bytes: Original Trainer name, terminated/padded with $50
        - 11 bytes: nickname, terminated/padded with $50
        """
        from modules.game import encode_string

        def encode_name(name: str) -> bytes:
            encoded = encode_string(name, ignore_errors=True)[:10].rstrip(b"\x50")
            return (encoded + b"\x50" * NAME_LENGTH)[:NAME_LENGTH]

        return self.to_pk2_with_names(encode_name(original_trainer_name), encode_name(self.nickname))

    def to_pk2_with_names(self, trainer: bytes, nickname: bytes) -> bytes:
        """Use already encoded Game Boy names, including names read offline from a battery save."""
        if len(trainer) != NAME_LENGTH or len(nickname) != NAME_LENGTH:
            raise ValueError("Expected two fixed-length Game Boy names.")
        species_marker = SPECIES_EGG if getattr(self, "is_egg", False) else self.species_id
        return bytes([1, species_marker, 0xFF]) + self.data + trainer + nickname

    @property
    def nickname(self) -> str:
        # A Pokémon that has not been nicknamed shows its species name in capitals.
        return self._nickname if self._nickname is not None else self.species_name.upper()

    @property
    def personality_value(self) -> int:
        """
        Gen 2 has no personality value. The bot uses it to recognise the same Pokémon again
        (to avoid counting an encounter twice after reloading a save state) and as a lookup
        key in the stats database. As a replacement, this packs species, level and both DV
        bytes into 32 bits: `species << 24 | level << 16 | DVs`.

        This is not unique (two Pokémon of the same species and level with identical DVs
        collide, roughly 1 in 65,536), but it is stable for a given encounter.
        """
        dv_word = (((self.dvs.attack << 4) | self.dvs.defense) << 8) | (self.dvs.speed << 4) | self.dvs.special
        return (self.species_id << 24) | (self.level << 16) | dv_word

    @property
    def shiny_value(self) -> int:
        """
        Replacement for Gen 3's shiny value (where lower means closer to shiny, and anything
        below 8 is shiny): 0 means shiny, higher numbers are further away from shiny DVs.
        """
        return self.dvs.shiny_value

    @property
    def is_shiny(self) -> bool:
        return self.dvs.is_shiny

    @property
    def is_anti_shiny(self) -> bool:
        return False

    @property
    def is_empty(self) -> bool:
        return self.species_id == 0

    @property
    def is_valid(self) -> bool:
        return 1 <= self.species_id <= NUM_SPECIES

    @property
    def ivs(self) -> Gen2IVsView:
        return Gen2IVsView(self.dvs)

    @property
    def nature(self) -> None:
        return None

    @property
    def ability(self) -> None:
        return None

    @property
    def held_item(self) -> Gen2Item | None:
        if self.held_item_id == 0:
            return None
        return Gen2Item(self.held_item_id, get_item_name(self.held_item_id))

    @property
    def move_names(self) -> list[str]:
        from modules.pokemon import get_move_by_index

        return [get_move_by_index(move_id).name for move_id in self.move_ids if move_id != 0]

    @property
    def gender(self) -> Literal["male", "female"] | None:
        ratio = self.species.gender_ratio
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
        return self.dvs.unown_letter if self.species_id == SPECIES_UNOWN else None

    @property
    def species_name_for_stats(self) -> str:
        if self.species_id == SPECIES_UNOWN:
            return f"{self.species_name} ({self.unown_letter})"
        return self.species_name

    def to_dict(self) -> dict:
        held_item = self.held_item
        return {
            "generation": 2,
            "personality_value": self.personality_value,
            "species": {"index": self.species_id, "name": self.species_name},
            "species_name_for_stats": self.species_name_for_stats,
            "nickname": self.nickname,
            "is_egg": self.is_egg,
            "level": self.level,
            "held_item": held_item.to_dict() if held_item is not None else None,
            "moves": self.move_names,
            "dvs": self.dvs.to_dict(),
            "dv_sum": self.dvs.sum,
            "ivs": self.ivs.to_dict(),
            "is_shiny": self.is_shiny,
            "shiny_value": self.shiny_value,
            "gender": self.gender,
            "unown_letter": self.unown_letter,
            "hidden_power": {"type": self.dvs.hidden_power_type, "damage": self.dvs.hidden_power_damage},
            "friendship": self.friendship,
            "ot_id": self.ot_id,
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

    if context.rom.is_gen1:
        from modules.pokemon_gen1 import get_wild_opponent_gen1

        return get_wild_opponent_gen1()

    player_id = int.from_bytes(read_symbol("wPlayerID", size=2), "big")
    return PokemonGen2.from_battle_struct(read_symbol("wEnemyMon", size=0x20), ot_id=player_id)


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
        pokemon = PokemonGen2.from_party_struct(data, nickname)
        pokemon.is_egg = read_symbol("wPartySpecies", offset=index, size=1)[0] == SPECIES_EGG
        party.append(pokemon)
    return party


def get_gen2_encounter_type() -> "EncounterType":
    """
    Derives the encounter type from `wBattleMode` and `wBattleType`. Bot modes that know
    better (fishing with a particular rod, Rock Smash) can override the result.
    """
    from modules.battle_state import EncounterType
    from modules.memory import read_symbol

    if read_symbol("wBattleMode", size=1)[0] == 2:
        return EncounterType.Trainer

    match BATTLE_TYPES.get(get_battle_type()):
        case "CanLose" | "Tutorial" | "Debug":
            return EncounterType.Tutorial
        case "Fish":
            # The rod is not known here (`wFishingRodUsed` is overwritten once the battle
            # starts), so the fishing mode sets the right type itself.
            return EncounterType.FishingWithOldRod
        case "Roaming":
            return EncounterType.Roamer
        case "Tree":
            return EncounterType.Headbutt
        case "ForceShiny" | "ForceItem" | "Celebi" | "Suicune" | "Trap":
            return EncounterType.Static
        case _:
            if read_symbol("wPlayerState", size=1)[0] == PLAYER_STATE_SURF:
                return EncounterType.Surfing
            return EncounterType.Land
