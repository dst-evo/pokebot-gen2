"""
Minimal map information for Gen 1 (Red/Blue/Yellow).

Gen 1 maps are identified by a single number (`wCurMap`). The map name is recovered from the
symbol table: `MapHeaderPointers` and `MapHeaderBanks` point to each map's header, which is
labelled `<MapName>_h` (e.g. `PalletTown_h`).
"""

from modules.context import context
from modules.game import get_symbol, get_symbol_name
from modules.map_gen2 import Gen2MapLocation
from modules.memory import read_symbol

_map_name_cache: dict[int, str] = {}


def get_map_name(map_number: int) -> str:
    """:return: The disassembly's name for a map (e.g. `PalletTown`), or `Map 12` if it is unknown."""
    if map_number in _map_name_cache:
        return _map_name_cache[map_number]

    name = f"Map {map_number}"
    try:
        pointers_address, _ = get_symbol("MapHeaderPointers")
        banks_address, _ = get_symbol("MapHeaderBanks")
        pointer = int.from_bytes(context.emulator.read_bytes(pointers_address + map_number * 2, 2), "little")
        bank = context.emulator.read_bytes(banks_address + map_number, 1)[0]
        label = get_symbol_name((bank << 16) | pointer, pretty_name=True)
        if label.endswith("_h"):
            name = label.removesuffix("_h")
    except (RuntimeError, KeyError, ValueError):
        pass

    _map_name_cache[map_number] = name
    return name


def get_current_map() -> Gen2MapLocation:
    """
    Gen 1 has no map groups; the location uses group 0 and the map number, so that it works
    wherever a Gen 2 location is expected.
    """
    map_number = read_symbol("wCurMap", size=1)[0]
    return Gen2MapLocation(0, map_number, get_map_name(map_number))


def get_player_coordinates() -> tuple[int, int]:
    return read_symbol("wXCoord", size=1)[0], read_symbol("wYCoord", size=1)[0]
