"""
Party and move data for Gen 1 and Gen 2 battles and training: HP, PP and move power/types.

Move data and the type chart are read from the ROM (`Moves`, `MoveNames`, `TypeMatchups` in
Gen 2 and `TypeEffects` in Gen 1), so that Gen 1's different move types and powers (e.g. Bite
and Gust are Normal moves there) are taken into account.
"""

from dataclasses import dataclass
from functools import cache

from modules.context import context
from modules.game import decode_string, get_symbol
from modules.memory import read_symbol

SPECIES_EGG = 0xFD
# The poison bit of a Pokémon's status byte (`PSN` in `constants/battle_constants.asm`.)
STATUS_POISONED = 1 << 3
NUM_MOVES = 251

# Moves whose base power is not what they do: fixed-damage moves have a power of 1 in the ROM.
FIXED_DAMAGE_POWER = 1


@dataclass(frozen=True)
class MoveData:
    move_id: int
    name: str
    effect: int
    power: int
    type: int
    accuracy: int
    pp: int


@dataclass
class PartyMon:
    index: int
    species: int
    level: int
    current_hp: int
    max_hp: int
    status: int
    moves: tuple[int, int, int, int]
    pp: tuple[int, int, int, int]
    is_egg: bool

    @property
    def hp_percentage(self) -> float:
        return 100 * self.current_hp / self.max_hp if self.max_hp > 0 else 0

    @property
    def has_fainted(self) -> bool:
        return self.current_hp == 0

    def damaging_moves_with_pp(self) -> list[int]:
        return [
            move_id
            for move_id, pp in zip(self.moves, self.pp)
            if move_id != 0 and pp & 0x3F > 0 and is_usable_damaging_move(move_id)
        ]

    def has_usable_damaging_move(self) -> bool:
        return len(self.damaging_moves_with_pp()) > 0


def get_party() -> list[PartyMon]:
    count = min(6, read_symbol("wPartyCount", size=1)[0])
    species_list = read_symbol("wPartySpecies", size=6)
    if context.rom.is_gen1:
        struct_length = 0x2C
        data = read_symbol("wPartyMons", size=struct_length * 6)
    else:
        struct_length = 0x30
        data = read_symbol("wPartyMons", size=struct_length * 6)

    party = []
    for index in range(count):
        mon = data[index * struct_length : (index + 1) * struct_length]
        if context.rom.is_gen1:
            party.append(
                PartyMon(
                    index=index,
                    species=mon[0x00],
                    level=mon[0x21],
                    current_hp=int.from_bytes(mon[0x01:0x03], "big"),
                    max_hp=int.from_bytes(mon[0x22:0x24], "big"),
                    status=mon[0x04],
                    moves=tuple(mon[0x08:0x0C]),
                    pp=tuple(mon[0x1D:0x21]),
                    is_egg=False,
                )
            )
        else:
            party.append(
                PartyMon(
                    index=index,
                    species=mon[0x00],
                    level=mon[0x1F],
                    current_hp=int.from_bytes(mon[0x22:0x24], "big"),
                    max_hp=int.from_bytes(mon[0x24:0x26], "big"),
                    status=mon[0x20],
                    moves=tuple(mon[0x02:0x06]),
                    pp=tuple(mon[0x17:0x1B]),
                    is_egg=species_list[index] == SPECIES_EGG,
                )
            )
    return party


def get_lead() -> PartyMon | None:
    """:return: The first Pokémon in the party that is not an egg (the one sent into battle.)"""
    for mon in get_party():
        if not mon.is_egg:
            return mon
    return None


def lead_needs_healing() -> bool:
    """
    :return: Whether the lead should be healed before it fights again: it has fainted, has no
             usable attacking move left, or is below `hp_threshold` in `battle.yml`.
    """
    lead = get_lead()
    if lead is None:
        return True
    if lead.has_fainted or not lead.has_usable_damaging_move():
        return True
    return lead.hp_percentage < context.config.battle.hp_threshold


def party_is_fully_healed() -> bool:
    for mon in get_party():
        if mon.is_egg:
            continue
        if mon.current_hp < mon.max_hp or mon.status != 0:
            return False
        for move_id, pp in zip(mon.moves, mon.pp):
            if move_id != 0 and pp & 0x3F == 0:
                return False
    return True


@cache
def _get_all_move_data(game_code: str) -> dict[int, MoveData]:
    entry_size = 6 if context.rom.is_gen1 else 7
    moves_address, _ = get_symbol("Moves")
    names_address, _ = get_symbol("MoveNames")
    number_of_moves = 165 if context.rom.is_gen1 else NUM_MOVES

    names_data = bytes(context.emulator.read_bytes(names_address, number_of_moves * 13))
    names = []
    position = 0
    for _ in range(number_of_moves):
        end = names_data.index(0x50, position)
        names.append(decode_string(names_data[position : end + 1]))
        position = end + 1

    table = bytes(context.emulator.read_bytes(moves_address, number_of_moves * entry_size))
    result = {}
    for index in range(number_of_moves):
        entry = table[index * entry_size : (index + 1) * entry_size]
        result[index + 1] = MoveData(
            move_id=index + 1,
            name=names[index],
            effect=entry[1],
            power=entry[2],
            type=entry[3],
            accuracy=entry[4],
            pp=entry[5],
        )
    return result


def get_move_data(move_id: int) -> MoveData | None:
    return _get_all_move_data(context.rom.game_code).get(move_id)


@cache
def _get_type_chart(game_code: str) -> dict[tuple[int, int], float]:
    symbol = "TypeEffects" if context.rom.is_gen1 else "TypeMatchups"
    address, _ = get_symbol(symbol)
    data = bytes(context.emulator.read_bytes(address, 3 * 128))
    chart = {}
    position = 0
    while position < len(data) and data[position] != 0xFF:
        if data[position] == 0xFE:
            # Gen 2: the following entries are the ones that Foresight removes (Ghost
            # immunities.) They do apply normally.
            position += 1
            continue
        attacker, defender, multiplier = data[position : position + 3]
        chart[(attacker, defender)] = multiplier / 10
        position += 3
    return chart


def get_type_effectiveness(move_type: int, defender_types: tuple[int, ...]) -> float:
    chart = _get_type_chart(context.rom.game_code)
    result = 1.0
    for defender_type in dict.fromkeys(defender_types):
        result *= chart.get((move_type, defender_type), 1.0)
    return result


def _banned_move_names() -> set[str]:
    return {_normalise_move_name(name) for name in context.config.battle.banned_moves}


def _normalise_move_name(name: str) -> str:
    return "".join(character for character in name.upper() if character.isalnum())


def is_usable_damaging_move(move_id: int) -> bool:
    move = get_move_data(move_id)
    if move is None or move.power == 0:
        return False
    return _normalise_move_name(move.name) not in _banned_move_names()


def get_move_score(move_id: int, attacker_types: tuple[int, ...], defender_types: tuple[int, ...], level: int) -> float:
    """
    :return: Roughly how much damage a move would do, for choosing between moves. 0 if the move
             should not be used.
    """
    move = get_move_data(move_id)
    if move is None or not is_usable_damaging_move(move_id):
        return 0
    effectiveness = get_type_effectiveness(move.type, defender_types)
    if effectiveness == 0:
        return 0
    if move.power == FIXED_DAMAGE_POWER:
        # Seismic Toss, Night Shade, Dragon Rage, Sonic Boom, Super Fang, Psywave, ...
        power = max(20, level)
    else:
        power = move.power
        if move.type in attacker_types:
            power *= 1.5
        power *= effectiveness
    return power * max(move.accuracy, 1) / 255
