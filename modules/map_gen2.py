"""
Minimal map information for Gen 2 (Crystal, Gold and Silver).

Gen 2 maps are identified by a map group and a map number. There is no map enum yet (see
Phase 3 of `docs/gen2-crystal-port-plan.md`), but the map names can be recovered from the
symbol table: every map header points to `<MapName>_MapAttributes`, so the label of that
pointer is the map's name (e.g. `Route28`, `GoldenrodCity`).
"""

import re
from dataclasses import dataclass

from modules.context import context
from modules.game import get_symbol, get_symbol_name
from modules.memory import read_symbol

# The `map` macro in pokecrystal's `macros/data.asm`: attributes bank (1), tileset (1),
# environment (1), attributes pointer (2), location (1), music (1), phone/palette (1), fishing group (1)
MAP_HEADER_SIZE = 9


@dataclass(frozen=True)
class Gen2MapLocation:
    """
    Stands in for Gen 3's `MapRSE`/`MapFRLG` enums where only `.name` and the
    group/number are needed (stats database, encounter info.)
    """

    map_group: int
    map_number: int
    pretty_name: str

    @property
    def name(self) -> str:
        """Name in the same upper-case-with-underscores style as the Gen 3 map enums."""
        return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])", "_", self.pretty_name).upper()

    @property
    def value(self) -> tuple[int, int]:
        return self.map_group, self.map_number

    def __str__(self) -> str:
        return self.pretty_name


_map_name_cache: dict[tuple[int, int], str] = {}


def get_map_name(map_group: int, map_number: int) -> str:
    """
    :return: The disassembly's name for a map (e.g. `Route28`), or `Map 19:2` if it cannot be
             determined.
    """
    key = (map_group, map_number)
    if key in _map_name_cache:
        return _map_name_cache[key]

    name = f"Map {map_group}:{map_number}"
    if map_group > 0 and map_number > 0:
        group_pointers_address, _ = get_symbol("MapGroupPointers")
        bank = group_pointers_address >> 16
        group_pointer = int.from_bytes(
            context.emulator.read_bytes(group_pointers_address + (map_group - 1) * 2, 2), "little"
        )
        header_address = (bank << 16) | (group_pointer + (map_number - 1) * MAP_HEADER_SIZE)
        header = context.emulator.read_bytes(header_address, MAP_HEADER_SIZE)
        attributes_address = (header[0] << 16) | int.from_bytes(header[3:5], "little")
        label = get_symbol_name(attributes_address, pretty_name=True)
        if label.endswith("_MapAttributes"):
            name = label.removesuffix("_MapAttributes")

    _map_name_cache[key] = name
    return name


def get_current_map() -> Gen2MapLocation:
    map_group = read_symbol("wMapGroup", size=1)[0]
    map_number = read_symbol("wMapNumber", size=1)[0]
    return Gen2MapLocation(map_group, map_number, get_map_name(map_group, map_number))


def get_player_coordinates() -> tuple[int, int]:
    return read_symbol("wXCoord", size=1)[0], read_symbol("wYCoord", size=1)[0]
