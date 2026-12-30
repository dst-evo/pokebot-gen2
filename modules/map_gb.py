"""
Map data and path finding for the Game Boy games (Gen 1 Red/Blue/Yellow and Gen 2 Gold/Silver/Crystal.)

Everything is read straight from the ROM (map headers, block data, tileset collision data, warps
and map connections), so this works on every map without a hand-written map list. The data
layouts are those of pret's disassemblies:

 - Gen 2: `data/maps/maps.asm`, `data/maps/attributes.asm`, `macros/scripts/maps.asm` and
   `data/tilesets.asm` in pokecrystal (Gold/Silver use the same layout.)
 - Gen 1: `macros/scripts/maps.asm`, `data/tilesets/tileset_headers.asm` and
   `data/tilesets/collision_tile_ids.asm` in pokeyellow (Red/Blue use the same layout.)

Coordinates are the ones the game uses for the player (`wXCoord`/`wYCoord`): one unit is a
16x16 pixel square, i.e. a quarter of a map block.

Maps are identified by a `(map group, map number)` tuple. Gen 1 has no map groups, so its
group is always 0 there (like in `modules/map_gen1.py`.)
"""

import heapq
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cache, cached_property
from typing import Callable, Generator, Hashable, Iterable, TypeVar

from modules.context import context
from modules.game import get_symbol

MapKey = tuple[int, int]
Coordinates = tuple[int, int]


class Direction(Enum):
    Down = (0, 1)
    Up = (0, -1)
    Left = (-1, 0)
    Right = (1, 0)

    @property
    def dx(self) -> int:
        return self.value[0]

    @property
    def dy(self) -> int:
        return self.value[1]

    @property
    def button(self) -> str:
        return self.name

    def opposite(self) -> "Direction":
        return {
            Direction.Down: Direction.Up,
            Direction.Up: Direction.Down,
            Direction.Left: Direction.Right,
            Direction.Right: Direction.Left,
        }[self]


class TileType(Enum):
    Land = "land"
    Wall = "wall"
    Water = "water"


@dataclass
class GbWarp:
    x: int
    y: int
    # `None` means 'the map the player came from' (Gen 1's `LAST_MAP`.)
    destination_map: MapKey | None
    # Index into the destination map's warp list, counting from 0.
    destination_warp: int


@dataclass
class GbConnection:
    direction: Direction
    destination_map: MapKey
    # The game sets the coordinate across the edge to `edge_coordinate` and adds `offset` to the
    # coordinate along the edge (see `EnterMapConnection` in pokecrystal.)
    edge_coordinate: int
    offset: int


@dataclass(frozen=True)
class GbTile:
    type: TileType
    # Gen 2: the collision type (`COLL_*`); Gen 1: the tile ID that the game checks.
    collision: int
    has_encounters: bool = False
    # Gen 2 ledges: the directions in which the player jumps when standing here.
    # Gen 1 ledges: the directions in which the player jumps when walking *into* this tile.
    ledge_directions: frozenset[Direction] = frozenset()
    # Gen 2 one-sided walls (`COLL_*_WALL`): the sides of this tile that block movement.
    wall_sides: frozenset[Direction] = frozenset()
    is_pc: bool = False


# Gen 2 sprites of objects that only a field move gets out of the way (`SPRITE_ROCK` for Rock
# Smash and `SPRITE_BOULDER` for Strength in pokecrystal's `constants/sprite_constants.asm`.)
# The bot does not use field moves while walking, so they are treated as walls. Other objects
# (people, item balls) are expected to move or go away, and are only avoided after bumping into them.
GEN2_OBSTACLE_SPRITES = frozenset({0x59, 0x5A})
# Gen 2 sprites of Pokémon that stand in the way until they are battled (`SPRITE_WEIRD_TREE` for
# Sudowoodo on Route 36, `SPRITE_BIG_SNORLAX` outside Diglett's Cave.) Unlike rocks, they go away
# for good: the object's event flag is set once it has been dealt with.
GEN2_BLOCKING_POKEMON_SPRITES = frozenset({0xF4, 0x33})
# An object's event flag of -1: it is always there.
NO_EVENT_FLAG = 0xFFFF


@cache
def _shared_tile(*args, **options) -> GbTile:
    """
    The maps of a longer search have over 100,000 tiles, but only about 50 different ones. With an object for each, Python's
    garbage collector holds up the game for over 100 ms every now and then.
    """
    return GbTile(*args, **options)


@dataclass(frozen=True)
class StoryGate:
    """Where someone sends the player back until the story has moved on."""

    # The tile that starts the scene (a `coord_event`) and the one that the person never leaves.
    tiles: frozenset[Coordinates]
    # The variable that holds the map's current scene, and the scene in which the player is sent back.
    scene_symbol: str
    closed_scene: int


# Gen 2 ways that are closed until later in the story. The map data alone looks as if they were open.
GEN2_STORY_GATES: dict[MapKey, StoryGate] = {
    # Route 32: the man who sends the player back to Violet City's gym. He lets them pass once they have the
    # Zephyr Badge and Prof. Elm's aide has given them the egg (`SCENE_ROUTE32_COOLTRAINER_M_BLOCKS`.)
    (10, 1): StoryGate(frozenset({(18, 8), (19, 8)}), "wRoute32SceneID", 0),
}


def _closed_gate_tiles(key: MapKey) -> frozenset[Coordinates]:
    """:return: Tiles of a map on which the player would be sent back now (read from the game each time.)"""
    from modules.memory import read_symbol

    gate = GEN2_STORY_GATES.get(key) if context.rom.is_gen2 else None
    if gate is None or read_symbol(gate.scene_symbol, size=1)[0] != gate.closed_scene:
        return frozenset()
    return gate.tiles


def closed_story_gates() -> frozenset[MapKey]:
    """:return: The maps with a closed gate. Distances that were measured with other gates closed are out of date."""
    return frozenset(key for key in GEN2_STORY_GATES if _closed_gate_tiles(key))


def _event_flag_is_set(flag: int) -> bool:
    from modules.memory import read_symbol

    return bool(read_symbol("wEventFlags", offset=flag // 8, size=1)[0] & (1 << (flag % 8)))


@dataclass
class GbMap:
    key: MapKey
    name: str
    width: int
    height: int
    tileset: int
    tiles: list[list[GbTile]]
    warps: list[GbWarp]
    connections: dict[Direction, GbConnection]
    # (x, y, sprite) of every object event (NPCs, item balls, ...) defined for this map.
    objects: list[tuple[int, int, int]] = field(default_factory=list)
    # Gen 1 tile IDs that warp the player immediately when stepped on.
    warp_tile_ids: frozenset[int] = frozenset()
    # (x, y, event flag that hides it) of Pokémon that block the way, such as Sudowoodo (Gen 2.)
    blocking_pokemon: list[tuple[int, int, int]] = field(default_factory=list)

    def tile(self, x: int, y: int) -> GbTile | None:
        if 0 <= x < self.width and 0 <= y < self.height:
            return self.tiles[y][x]
        return None

    @cached_property
    def obstacle_tiles(self) -> frozenset[tuple[int, int]]:
        """:return: Tiles taken up by breakable rocks and boulders (Gen 2), which the player cannot walk through."""
        if not context.rom.is_gen2:
            return frozenset()
        return frozenset((x, y) for x, y, sprite in self.objects if sprite in GEN2_OBSTACLE_SPRITES)

    def blocking_pokemon_tiles(self) -> frozenset[tuple[int, int]]:
        """:return: Tiles of Pokémon that block the way and are still there (read from the game each time.)"""
        return frozenset(
            (x, y) for x, y, flag in self.blocking_pokemon if flag == NO_EVENT_FLAG or not _event_flag_is_set(flag)
        )

    def warp_at(self, x: int, y: int) -> int | None:
        for index, warp in enumerate(self.warps):
            if warp.x == x and warp.y == y:
                return index
        return None

    @property
    def is_pokemon_center(self) -> bool:
        if context.rom.is_gen1:
            return self.name.endswith("Pokecenter")
        return self.name.endswith("Pokecenter1F")

    def __str__(self) -> str:
        return self.name


def _read_rom(bank: int, address: int, length: int) -> bytes:
    return bytes(context.emulator.read_bytes((bank << 16) | address, length))


def _read_rom_pointer(bank: int, address: int) -> int:
    return int.from_bytes(_read_rom(bank, address, 2), "little")


def _signed(value: int) -> int:
    return value - 256 if value >= 128 else value


# The order in which connections are stored in the map data, and the bit that marks each one in
# the connection flags (`shift_const EAST, WEST, SOUTH, NORTH`).
_CONNECTION_ORDER = (
    (Direction.Up, 0b1000),
    (Direction.Down, 0b0100),
    (Direction.Left, 0b0010),
    (Direction.Right, 0b0001),
)


def _parse_connection(direction: Direction, destination: MapKey, y_offset: int, x_offset: int) -> GbConnection:
    # For north/south connections, the Y coordinate is set and the X offset is added; for
    # west/east ones, the X coordinate is set and the Y offset is added.
    if direction in (Direction.Up, Direction.Down):
        return GbConnection(direction, destination, edge_coordinate=y_offset, offset=_signed(x_offset))
    return GbConnection(direction, destination, edge_coordinate=x_offset, offset=_signed(y_offset))


# ---------------------------------------------------------------------------------------------
# Gen 2
# ---------------------------------------------------------------------------------------------

GEN2_MAP_HEADER_SIZE = 9
GEN2_TILESET_SIZE = 15
GEN2_CONNECTION_SIZE = 12

GEN2_COLL_PC = 0x93
GEN2_LAND_TILE = 0x00
GEN2_WATER_TILE = 0x01
GEN2_CARPET_WARPS = {
    0x70: Direction.Down,  # COLL_WARP_CARPET_DOWN
    0x76: Direction.Left,  # COLL_WARP_CARPET_LEFT
    0x78: Direction.Up,  # COLL_WARP_CARPET_UP
    0x7E: Direction.Right,  # COLL_WARP_CARPET_RIGHT
}
GEN2_PIT_COLLISIONS = {0x60, 0x68}
# Ledges (`COLL_HOP_*`, `.ledge_table` in pokecrystal's `engine/overworld/player_movement.asm`)
GEN2_LEDGES = {
    0: frozenset({Direction.Right}),
    1: frozenset({Direction.Left}),
    2: frozenset({Direction.Up}),
    3: frozenset({Direction.Down}),
    4: frozenset({Direction.Down, Direction.Right}),
    5: frozenset({Direction.Down, Direction.Left}),
    6: frozenset({Direction.Up, Direction.Right}),
    7: frozenset({Direction.Up, Direction.Left}),
}
# One-sided walls (`COLL_*_WALL` and `COLL_*_BUOY`, see `GetMovementPermissions` in pokecrystal)
GEN2_WALL_SIDES = {
    0: frozenset({Direction.Right}),
    1: frozenset({Direction.Left}),
    2: frozenset({Direction.Up}),
    3: frozenset({Direction.Down}),
    4: frozenset({Direction.Down, Direction.Right}),
    5: frozenset({Direction.Down, Direction.Left}),
    6: frozenset({Direction.Up, Direction.Right}),
    7: frozenset({Direction.Up, Direction.Left}),
}
# Collision types that can have wild encounters (see `modules/modes/gen2/_util.py`)
GEN2_GRASS_COLLISIONS = {0x08, 0x14, 0x18, 0x28, 0x48, 0x49, 0x4A, 0x4B, 0x4C}
GEN2_ENVIRONMENT_CAVE = 4
GEN2_ENVIRONMENT_DUNGEON = 7


@cache
def _gen2_collision_permissions() -> bytes:
    address, _ = get_symbol("CollisionPermissionTable")
    return bytes(context.emulator.read_bytes(address, 256))


def _gen2_map_header(key: MapKey) -> bytes:
    map_group, map_number = key
    group_pointers_address, _ = get_symbol("MapGroupPointers")
    bank = group_pointers_address >> 16
    group_pointer = int.from_bytes(
        context.emulator.read_bytes(group_pointers_address + (map_group - 1) * 2, 2), "little"
    )
    return _read_rom(bank, group_pointer + (map_number - 1) * GEN2_MAP_HEADER_SIZE, GEN2_MAP_HEADER_SIZE)


def gen2_map_has_phone_service(key: MapKey) -> bool:
    """
    :return: Whether phone calls can come in on a Gen 2 map. The `map` macro (pokecrystal's
             `data/maps/maps.asm`) stores the 'no phone service' flag in the upper nibble of the
             header's 8th byte (`dn \\6, \\7`), which `GetMapPhoneService` reads.
    """
    return _gen2_map_header(key)[7] >> 4 == 0


def gen2_map_environment(key: MapKey) -> int:
    """:return: The map's environment (`TOWN` = 1, `ROUTE` = 2, `INDOOR` = 3, `CAVE` = 4, ...)"""
    return _gen2_map_header(key)[2]


def gen2_map_landmark(key: MapKey) -> int:
    """:return: The map's landmark (`LANDMARK_*`), which also tells Johto (< 47) from Kanto."""
    return _gen2_map_header(key)[5]


def _load_gen2_map(key: MapKey) -> GbMap:
    from modules.map_gen2 import get_map_name

    header = _gen2_map_header(key)
    attributes_bank = header[0]
    tileset = header[1]
    environment = header[2]
    attributes_pointer = int.from_bytes(header[3:5], "little")

    attributes = _read_rom(attributes_bank, attributes_pointer, 12)
    block_height, block_width = attributes[1], attributes[2]
    blocks_bank = attributes[3]
    blocks_pointer = int.from_bytes(attributes[4:6], "little")
    events_bank = attributes[6]
    events_pointer = int.from_bytes(attributes[9:11], "little")
    connection_flags = attributes[11]

    connections: dict[Direction, GbConnection] = {}
    connection_address = attributes_pointer + 12
    for direction, flag in _CONNECTION_ORDER:
        if connection_flags & flag:
            data = _read_rom(attributes_bank, connection_address, GEN2_CONNECTION_SIZE)
            connections[direction] = _parse_connection(direction, (data[0], data[1]), data[8], data[9])
            connection_address += GEN2_CONNECTION_SIZE

    # Map events: 2 filler bytes, then warps, coord events, bg events and object events.
    address = events_pointer + 2
    warps: list[GbWarp] = []
    (warp_count,) = _read_rom(events_bank, address, 1)
    address += 1
    for _ in range(warp_count):
        y, x, warp_number, group, number = _read_rom(events_bank, address, 5)
        warps.append(GbWarp(x, y, (group, number), max(0, warp_number - 1)))
        address += 5
    (coord_count,) = _read_rom(events_bank, address, 1)
    address += 1 + coord_count * 8
    (bg_count,) = _read_rom(events_bank, address, 1)
    address += 1 + bg_count * 5
    (object_count,) = _read_rom(events_bank, address, 1)
    address += 1
    objects = []
    blocking_pokemon = []
    for _ in range(object_count):
        # `object_event`: sprite, y + 4, x + 4, movement, radius, hours, type, sight, script, event flag.
        data = _read_rom(events_bank, address, 13)
        objects.append((data[2] - 4, data[1] - 4, data[0]))
        if data[0] in GEN2_BLOCKING_POKEMON_SPRITES:
            blocking_pokemon.append((data[2] - 4, data[1] - 4, int.from_bytes(data[11:13], "little")))
        address += 13

    # Tileset: `dba GFX, Meta, Coll` (bank + pointer each), followed by 6 bytes of pointers.
    tilesets_address, _ = get_symbol("Tilesets")
    tileset_data = bytes(context.emulator.read_bytes(tilesets_address + tileset * GEN2_TILESET_SIZE, GEN2_TILESET_SIZE))
    collision_bank = tileset_data[6]
    collision_pointer = int.from_bytes(tileset_data[7:9], "little")

    blocks = _read_rom(blocks_bank, blocks_pointer, block_width * block_height)
    used_blocks = max(blocks) + 1 if len(blocks) > 0 else 1
    block_collisions = _read_rom(collision_bank, collision_pointer, used_blocks * 4)
    permissions = _gen2_collision_permissions()
    all_tiles_have_encounters = environment in (GEN2_ENVIRONMENT_CAVE, GEN2_ENVIRONMENT_DUNGEON)

    width, height = block_width * 2, block_height * 2
    tiles: list[list[GbTile]] = []
    for y in range(height):
        row = []
        for x in range(width):
            block = blocks[(y // 2) * block_width + x // 2]
            collision = block_collisions[block * 4 + (y % 2) * 2 + (x % 2)]
            permission = permissions[collision] & 0x0F
            if permission == GEN2_LAND_TILE:
                tile_type = TileType.Land
            elif permission == GEN2_WATER_TILE:
                tile_type = TileType.Water
            else:
                tile_type = TileType.Wall

            ledges = frozenset()
            walls = frozenset()
            if collision & 0xF0 == 0xA0:
                ledges = GEN2_LEDGES[collision & 0x07]
            elif collision & 0xF0 in (0xB0, 0xC0):
                walls = GEN2_WALL_SIDES[collision & 0x07]

            has_encounters = collision in GEN2_GRASS_COLLISIONS or (
                all_tiles_have_encounters and tile_type is TileType.Land and collision not in (0x23, 0x2B)
            )
            row.append(
                _shared_tile(
                    tile_type,
                    collision,
                    has_encounters=has_encounters,
                    ledge_directions=ledges,
                    wall_sides=walls,
                    is_pc=collision == GEN2_COLL_PC,
                )
            )
        tiles.append(row)

    return GbMap(
        key,
        get_map_name(*key),
        width,
        height,
        tileset,
        tiles,
        warps,
        connections,
        objects,
        blocking_pokemon=blocking_pokemon,
    )


# ---------------------------------------------------------------------------------------------
# Gen 1
# ---------------------------------------------------------------------------------------------

GEN1_TILESET_SIZE = 12
GEN1_CONNECTION_SIZE = 11
GEN1_LAST_MAP = 0xFF
GEN1_FIRST_INDOOR_MAP = 0x25
GEN1_TILESET_FOREST = 3
GEN1_WATER_TILE = 0x14
# `SPRITE_FACING_*` values used in `LedgeTiles`
GEN1_FACING = {0x00: Direction.Down, 0x04: Direction.Up, 0x08: Direction.Left, 0x0C: Direction.Right}
# The Pokémon Center PC is a hidden event at the same place in every Pokémon Center
# (`hidden_event 13, 3, OpenPokemonCenterPC` in pokeyellow's `data/events/hidden_events.asm`.)
GEN1_POKECENTER_PC = (13, 3)


@cache
def _gen1_ledge_tiles() -> list[tuple[Direction, int, int]]:
    """:return: (direction, tile the player stands on, ledge tile) from `LedgeTiles`."""
    address, _ = get_symbol("LedgeTiles")
    result = []
    for index in range(32):
        entry = bytes(context.emulator.read_bytes(address + index * 4, 4))
        if entry[0] == 0xFF:
            break
        result.append((GEN1_FACING.get(entry[0], Direction.Down), entry[1], entry[2]))
    return result


def _read_terminated_list(bank: int, address: int, limit: int = 64) -> list[int]:
    data = _read_rom(bank, address, limit)
    result = []
    for value in data:
        if value == 0xFF:
            break
        result.append(value)
    return result


@cache
def _gen1_tileset(tileset: int) -> tuple[bytes, frozenset[int], int, frozenset[int]]:
    """:return: (block definitions, walkable tile IDs, grass tile, warp tile IDs) of a tileset."""
    tilesets_address, _ = get_symbol("Tilesets")
    data = bytes(context.emulator.read_bytes(tilesets_address + tileset * GEN1_TILESET_SIZE, GEN1_TILESET_SIZE))
    bank = data[0]
    blocks_pointer = int.from_bytes(data[1:3], "little")
    collision_pointer = int.from_bytes(data[5:7], "little")
    grass_tile = data[10]

    # Every tileset has at most 128 blocks of 4x4 tiles.
    block_definitions = _read_rom(bank, blocks_pointer, 128 * 16)
    collision_bank = get_symbol("Overworld_Coll")[0] >> 16
    walkable = frozenset(_read_terminated_list(collision_bank, collision_pointer))

    warp_pointers_address, _ = get_symbol("WarpTileIDPointers")
    warp_bank = warp_pointers_address >> 16
    warp_list_pointer = _read_rom_pointer(warp_bank, (warp_pointers_address & 0xFFFF) + tileset * 2)
    warp_tiles = frozenset(_read_terminated_list(warp_bank, warp_list_pointer, 16))
    return block_definitions, walkable, grass_tile, warp_tiles


def _gen1_blocked_pairs(tileset: int) -> set[tuple[int, int]]:
    """Gen 1 forbids crossing certain pairs of otherwise walkable land tiles in either direction."""
    address, _ = get_symbol("TilePairCollisionsLand")
    pairs = set()
    for index in range(64):
        current, first, second = context.emulator.read_bytes(address + 3 * index, 3)
        if current == 0xFF:
            break
        if current == tileset:
            pairs.update(((first, second), (second, first)))
    return pairs


def _load_gen1_map(key: MapKey) -> GbMap:
    from modules.map_gen1 import get_map_name

    _, map_number = key
    pointers_address, _ = get_symbol("MapHeaderPointers")
    banks_address, _ = get_symbol("MapHeaderBanks")
    header_pointer = int.from_bytes(context.emulator.read_bytes(pointers_address + map_number * 2, 2), "little")
    bank = context.emulator.read_bytes(banks_address + map_number, 1)[0]

    header = _read_rom(bank, header_pointer, 10)
    tileset = header[0]
    block_height, block_width = header[1], header[2]
    blocks_pointer = int.from_bytes(header[3:5], "little")
    connection_flags = header[9]

    connections: dict[Direction, GbConnection] = {}
    address = header_pointer + 10
    for direction, flag in _CONNECTION_ORDER:
        if connection_flags & flag:
            data = _read_rom(bank, address, GEN1_CONNECTION_SIZE)
            connections[direction] = _parse_connection(direction, (0, data[0]), data[7], data[8])
            address += GEN1_CONNECTION_SIZE
    object_pointer = _read_rom_pointer(bank, address)

    # Object data: border block, warps, signs (bg events), objects.
    address = object_pointer + 1
    warps: list[GbWarp] = []
    (warp_count,) = _read_rom(bank, address, 1)
    address += 1
    for _ in range(warp_count):
        y, x, warp_index, destination = _read_rom(bank, address, 4)
        warps.append(GbWarp(x, y, None if destination == GEN1_LAST_MAP else (0, destination), warp_index))
        address += 4
    (sign_count,) = _read_rom(bank, address, 1)
    address += 1 + sign_count * 3
    (object_count,) = _read_rom(bank, address, 1)
    address += 1
    objects = []
    for _ in range(object_count):
        sprite, y, x, _movement, _range, text_id = _read_rom(bank, address, 6)
        objects.append((x - 4, y - 4, sprite))
        address += 6
        if text_id & 0x40:  # TRAINER: trainer class + number (or Pokémon + level)
            address += 2
        elif text_id & 0x80:  # ITEM: item ID
            address += 1

    block_definitions, walkable_tiles, grass_tile, warp_tiles = _gen1_tileset(tileset)
    blocks = _read_rom(bank, blocks_pointer, block_width * block_height)
    ledge_tiles = _gen1_ledge_tiles()
    pairs = _gen1_blocked_pairs(tileset)
    is_indoor_encounter_map = map_number >= GEN1_FIRST_INDOOR_MAP and tileset != GEN1_TILESET_FOREST

    # Whether the map has wild Pokémon at all (`WildDataPointers`) is not checked here; this only
    # says which tiles *can* have encounters.
    width, height = block_width * 2, block_height * 2
    tile_ids = [[0] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            block = blocks[(y // 2) * block_width + x // 2]
            # The game checks the bottom-left tile of each 2x2 square.
            tile_ids[y][x] = block_definitions[block * 16 + ((y % 2) * 2 + 1) * 4 + (x % 2) * 2]

    tiles: list[list[GbTile]] = []
    for y in range(height):
        row = []
        for x in range(width):
            tile_id = tile_ids[y][x]
            if tile_id in walkable_tiles:
                tile_type = TileType.Land
            elif tile_id == GEN1_WATER_TILE:
                tile_type = TileType.Water
            else:
                tile_type = TileType.Wall
            ledges = set()
            if tileset == 0:  # Ledges only exist in the overworld tileset.
                for direction, standing_tile, ledge_tile in ledge_tiles:
                    if tile_id != ledge_tile:
                        continue
                    # This tile is a ledge when entered in `direction` from a specific tile.
                    source_x, source_y = x - direction.dx, y - direction.dy
                    if 0 <= source_x < width and 0 <= source_y < height:
                        if tile_ids[source_y][source_x] == standing_tile:
                            ledges.add(direction)
            has_encounters = (tile_type is TileType.Land and tile_id == grass_tile) or (
                is_indoor_encounter_map and tile_type is TileType.Land
            )
            walls = frozenset(
                d
                for d in Direction
                if pairs
                and 0 <= x + d.dx < width
                and 0 <= y + d.dy < height
                and (tile_id, tile_ids[y + d.dy][x + d.dx]) in pairs
            )
            row.append(
                _shared_tile(
                    tile_type,
                    tile_id,
                    has_encounters=has_encounters,
                    ledge_directions=frozenset(ledges),
                    wall_sides=walls,
                )
            )
        tiles.append(row)

    gb_map = GbMap(
        key, get_map_name(map_number), width, height, tileset, tiles, warps, connections, objects, warp_tiles
    )
    if gb_map.is_pokemon_center:
        pc_x, pc_y = GEN1_POKECENTER_PC
        if gb_map.tile(pc_x, pc_y) is not None:
            gb_map.tiles[pc_y][pc_x] = replace(gb_map.tiles[pc_y][pc_x], is_pc=True)
    return gb_map


# ---------------------------------------------------------------------------------------------
# Common
# ---------------------------------------------------------------------------------------------

_map_cache: dict[tuple[str, MapKey], GbMap] = {}


def get_gb_map(key: MapKey) -> GbMap:
    cache_key = (context.rom.game_code, key)
    if cache_key not in _map_cache:
        _map_cache[cache_key] = _load_gen1_map(key) if context.rom.is_gen1 else _load_gen2_map(key)
    return _map_cache[cache_key]


def get_current_map_key() -> MapKey:
    from modules.memory import read_symbol

    if context.rom.is_gen1:
        return 0, read_symbol("wCurMap", size=1)[0]
    return read_symbol("wMapGroup", size=1)[0], read_symbol("wMapNumber", size=1)[0]


def get_last_map_key() -> MapKey | None:
    """:return: Gen 1's `wLastMap`, which `LAST_MAP` warps lead to (the outside of a building.)"""
    from modules.memory import read_symbol

    if context.rom.is_gen1:
        return 0, read_symbol("wLastMap", size=1)[0]
    return None


def get_current_position() -> tuple[MapKey, Coordinates]:
    from modules.memory import read_symbol

    return get_current_map_key(), (read_symbol("wXCoord", size=1)[0], read_symbol("wYCoord", size=1)[0])


def map_name_for_key(key: MapKey) -> str:
    try:
        return get_gb_map(key).name
    except Exception:
        return f"Map {key[0]}:{key[1]}"


class WarpTrigger(Enum):
    # The warp happens as soon as the player steps onto the tile (doors, stairs, ...)
    OnArrival = "arrival"
    # The player must stand on the tile and walk towards the edge (mats at building exits.)
    WalkOff = "walk_off"


def get_warp_trigger(gb_map: GbMap, warp: GbWarp) -> tuple[WarpTrigger, Direction | None] | None:
    """
    :return: How a warp is triggered, and in which direction the player needs to walk for a
             `WalkOff` warp; or `None` if the warp cannot be used by walking.
    """
    tile = gb_map.tile(warp.x, warp.y)
    if tile is None:
        return None

    if context.rom.is_gen2:
        if tile.collision in GEN2_CARPET_WARPS:
            return WarpTrigger.WalkOff, GEN2_CARPET_WARPS[tile.collision]
        if tile.collision & 0xF0 == 0x70 or tile.collision in GEN2_PIT_COLLISIONS:
            return WarpTrigger.OnArrival, None
        return None

    if tile.collision in gb_map.warp_tile_ids:
        return WarpTrigger.OnArrival, None
    # Gen 1 building exits: the mat at the edge of the map, used by walking off the map.
    if warp.y == gb_map.height - 1:
        return WarpTrigger.WalkOff, Direction.Down
    if warp.y == 0:
        return WarpTrigger.WalkOff, Direction.Up
    if warp.x == 0:
        return WarpTrigger.WalkOff, Direction.Left
    if warp.x == gb_map.width - 1:
        return WarpTrigger.WalkOff, Direction.Right
    # Overworld warps in front of a warp tile (e.g. cave entrances) are used by walking into it.
    for direction in Direction:
        front = gb_map.tile(warp.x + direction.dx, warp.y + direction.dy)
        if front is not None and front.collision in gb_map.warp_tile_ids:
            return WarpTrigger.WalkOff, direction
    return WarpTrigger.OnArrival, None


@dataclass(frozen=True)
class PathNode:
    map: MapKey
    x: int
    y: int
    # Gen 1 `LAST_MAP` warps depend on the map the player came from.
    previous_map: MapKey | None = None

    @property
    def coordinates(self) -> Coordinates:
        return self.x, self.y


@dataclass
class PathStep:
    """Walk one step (or jump a ledge, or walk into a warp) in `direction`, ending up at `to`."""

    direction: Direction
    to: PathNode
    # Whether this step leads to a different map (warp or map connection.)
    changes_map: bool = False


class NoPathFound(Exception):
    pass


Result = TypeVar("Result")

# How many tiles a search looks at before it checks the time.
NODES_BETWEEN_BREAKS = 8
# At 1x speed, a frame lasts 16.7 ms, and the game and the stream need most of that.
SECONDS_PER_FRAME_FOR_SEARCHES = 0.004


def _resolve_warp_destination(warp: GbWarp, node: PathNode) -> PathNode | None:
    destination_key = warp.destination_map if warp.destination_map is not None else node.previous_map
    if destination_key is None:
        return None
    try:
        destination_map = get_gb_map(destination_key)
    except Exception:
        return None
    if warp.destination_warp >= len(destination_map.warps):
        return None
    destination_warp = destination_map.warps[warp.destination_warp]
    return PathNode(destination_key, destination_warp.x, destination_warp.y, node.map)


def _step_allowed(gb_map: GbMap, x: int, y: int, direction: Direction) -> bool:
    """Checks one-sided walls between (x, y) and the neighbouring tile in `direction`."""
    source = gb_map.tile(x, y)
    if source is not None and direction in source.wall_sides:
        return False
    target = gb_map.tile(x + direction.dx, y + direction.dy)
    if target is not None and direction.opposite() in target.wall_sides:
        return False
    return True


def _find_obstacles(gb_map: GbMap) -> frozenset[Coordinates] | set[Coordinates]:
    obstacles = gb_map.obstacle_tiles
    if gb_map.blocking_pokemon:
        obstacles = obstacles | gb_map.blocking_pokemon_tiles()
    return obstacles | _closed_gate_tiles(gb_map.key)


def _neighbours(
    node: PathNode,
    blocked: set[tuple[MapKey, int, int]],
    avoid_encounters: bool,
    obstacles_by_map: dict[MapKey, frozenset[Coordinates] | set[Coordinates]],
) -> Iterable[tuple[PathStep, int]]:
    """:param obstacles_by_map: What has been read from the game so far in this search."""
    gb_map = get_gb_map(node.map)
    current_tile = gb_map.tile(node.x, node.y)
    if node.map not in obstacles_by_map:
        obstacles_by_map[node.map] = _find_obstacles(gb_map)
    obstacles = obstacles_by_map[node.map]

    for direction in Direction:
        new_x, new_y = node.x + direction.dx, node.y + direction.dy

        # Walking off a mat (or other edge warp.)
        warp_index = gb_map.warp_at(node.x, node.y)
        if warp_index is not None:
            trigger = get_warp_trigger(gb_map, gb_map.warps[warp_index])
            if trigger is not None and trigger[0] is WarpTrigger.WalkOff and trigger[1] is direction:
                destination = _resolve_warp_destination(gb_map.warps[warp_index], node)
                if destination is not None:
                    yield PathStep(direction, destination, changes_map=True), 2
                continue

        target = gb_map.tile(new_x, new_y)
        if target is None:
            # Map connection
            connection = gb_map.connections.get(direction)
            if connection is None:
                continue
            if direction in (Direction.Up, Direction.Down):
                destination_xy = (new_x + connection.offset, connection.edge_coordinate)
            else:
                destination_xy = (connection.edge_coordinate, new_y + connection.offset)
            try:
                destination_map = get_gb_map(connection.destination_map)
            except Exception:
                continue
            destination_tile = destination_map.tile(*destination_xy)
            if destination_tile is None or destination_tile.type is not TileType.Land:
                continue
            if (connection.destination_map, *destination_xy) in blocked:
                continue
            yield PathStep(direction, PathNode(connection.destination_map, *destination_xy, node.map), True), 1
            continue

        # Ledges
        if context.rom.is_gen1:
            jumps = direction in target.ledge_directions
        else:
            jumps = (
                current_tile is not None
                and direction in current_tile.ledge_directions
                and (target.type is not TileType.Land or not _step_allowed(gb_map, node.x, node.y, direction))
            )
        if jumps:
            landing_x, landing_y = node.x + 2 * direction.dx, node.y + 2 * direction.dy
            landing = gb_map.tile(landing_x, landing_y)
            if (
                landing is not None
                and landing.type is TileType.Land
                and (node.map, landing_x, landing_y) not in blocked
            ):
                yield PathStep(direction, PathNode(node.map, landing_x, landing_y, node.previous_map)), 2
            continue

        if target.type is not TileType.Land or target.is_pc:
            continue
        if not _step_allowed(gb_map, node.x, node.y, direction):
            continue
        if (node.map, new_x, new_y) in blocked or (new_x, new_y) in obstacles:
            continue

        cost = 1
        if avoid_encounters and target.has_encounters:
            cost = 4

        warp_index = gb_map.warp_at(new_x, new_y)
        if warp_index is not None:
            trigger = get_warp_trigger(gb_map, gb_map.warps[warp_index])
            if trigger is not None and trigger[0] is WarpTrigger.OnArrival:
                destination = _resolve_warp_destination(gb_map.warps[warp_index], node)
                if destination is not None:
                    yield PathStep(direction, destination, changes_map=True), cost + 1
                continue

        yield PathStep(direction, PathNode(node.map, new_x, new_y, node.previous_map)), cost


def search_paths(
    start: PathNode,
    identify: Callable[[PathNode], Iterable[Hashable]],
    wanted: int = 1,
    blocked: set[tuple[MapKey, int, int]] | None = None,
    avoid_encounters: bool = False,
    max_maps: int = 120,
    max_nodes: int = 60000,
    max_cost: int | None = None,
) -> Generator[None, None, dict[Hashable, list[PathStep]]]:
    """
    Finds the shortest paths from `start` to several destinations in one go, crossing map connections and warps. That
    can take a second, so this is a generator that takes a break now and then, see `over_frames()`.

    :param identify: Returns the names of the destinations that a tile belongs to.
    :param wanted: How many destinations there are. The search ends once it has found them all.
    :param blocked: Tiles to treat as walls, as (map, x, y), e.g. ones that NPCs stand on.
    :param avoid_encounters: Makes tiles with wild encounters more expensive, so that the path
                             goes around grass if that is not much longer.
    :param max_cost: Give up on paths that cost more than this (keeps searches for far-away or
                     unreachable places short.)
    :return: The steps to each destination that can be reached. The list is empty if the player already is there.
    """
    blocked = blocked or set()
    found: dict[Hashable, list[PathStep]] = {}
    is_gen1 = context.rom.is_gen1

    def state_key(node: PathNode) -> tuple[MapKey, int, int, MapKey | None]:
        # Where the player came from only matters for Gen 1 `LAST_MAP` warps.
        return node.map, node.x, node.y, node.previous_map if is_gen1 else None

    counter = 0
    visited = 0
    queue: list[tuple[int, int, PathNode]] = [(0, counter, start)]
    best_cost: dict[tuple[MapKey, int, int, MapKey | None], int] = {state_key(start): 0}
    came_from: dict[PathNode, tuple[PathNode, PathStep]] = {}
    visited_maps: set[MapKey] = {start.map}
    obstacles_by_map: dict[MapKey, frozenset[Coordinates] | set[Coordinates]] = {}

    while queue:
        cost, _, node = heapq.heappop(queue)
        if cost > best_cost.get(state_key(node), cost):
            continue
        for name in identify(node):
            if name not in found:
                found[name] = _trace_back(came_from, start, node)
        if len(found) >= wanted or counter >= max_nodes:
            break
        visited += 1
        if visited % NODES_BETWEEN_BREAKS == 0:
            yield

        for step, step_cost in _neighbours(node, blocked, avoid_encounters, obstacles_by_map):
            if step.to.map not in visited_maps:
                if len(visited_maps) >= max_maps:
                    continue
                visited_maps.add(step.to.map)
            new_cost = cost + step_cost
            if max_cost is not None and new_cost > max_cost:
                continue
            key = state_key(step.to)
            if new_cost < best_cost.get(key, 1 << 30):
                best_cost[key] = new_cost
                came_from[step.to] = (node, step)
                counter += 1
                heapq.heappush(queue, (new_cost, counter, step.to))
    return found


def _trace_back(
    came_from: dict[PathNode, tuple[PathNode, PathStep]], start: PathNode, node: PathNode
) -> list[PathStep]:
    steps: list[PathStep] = []
    while node != start:
        node, step = came_from[node]
        steps.append(step)
    steps.reverse()
    return steps


def search_path(
    start: PathNode, is_destination: Callable[[PathNode], bool], **options
) -> Generator[None, None, list[PathStep]]:
    """
    Finds the shortest path from `start` to any tile for which `is_destination` returns True.

    :param options: See `search_paths()`.
    :return: The steps to take. An empty list if the player already is at a destination.
    :raises NoPathFound: if there is none.
    """
    found = yield from search_paths(start, lambda node: ("destination",) if is_destination(node) else (), **options)
    if "destination" not in found:
        raise NoPathFound(f"Could not find a path from {map_name_for_key(start.map)} ({start.x}, {start.y}).")
    return found["destination"]


def find_path(start: PathNode, is_destination: Callable[[PathNode], bool], **options) -> list[PathStep]:
    """As `search_path()`, but the game stands still meanwhile. Only for short ways, or before a hunt begins."""
    return without_breaks(search_path(start, is_destination, **options))


def without_breaks(search: Generator[None, None, Result]) -> Result:
    while True:
        try:
            next(search)
        except StopIteration as end:
            return end.value


def over_frames(search: Generator[None, None, Result]) -> Generator[None, None, Result]:
    """Spreads a search over as many frames as it takes, so that the game and the stream don't stop for it."""
    started = time.perf_counter()
    while True:
        try:
            next(search)
        except StopIteration as end:
            return end.value
        if time.perf_counter() - started >= SECONDS_PER_FRAME_FOR_SEARCHES:
            yield
            started = time.perf_counter()


def get_nurse_counter_tile(gb_map: GbMap) -> Coordinates | None:
    """
    :return: The tile in front of the Pokémon Center counter from which the player can talk to
             the nurse (two tiles below her, as the counter is in between.)
    """
    if not gb_map.is_pokemon_center:
        return None
    # The nurse is the first object event in every Pokémon Center, at (3, 1).
    candidates = [(x, y) for x, y, _ in gb_map.objects[:1]] + [(3, 1)]
    for x, y in candidates:
        tile = gb_map.tile(x, y + 2)
        if tile is not None and tile.type is TileType.Land:
            return x, y + 2
    return None


def get_pc_tile(gb_map: GbMap) -> tuple[Coordinates, Direction] | None:
    """:return: The tile from which the PC can be used, and the direction to face."""
    for y in range(gb_map.height):
        for x in range(gb_map.width):
            if gb_map.tiles[y][x].is_pc:
                below = gb_map.tile(x, y + 1)
                if below is not None and below.type is TileType.Land:
                    return (x, y + 1), Direction.Up
    return None


def describe_location(key: MapKey, coordinates: Coordinates) -> str:
    return f"{map_name_for_key(key)} ({coordinates[0]}, {coordinates[1]})"


def clear_map_cache() -> None:
    _map_cache.clear()
    _gen2_collision_permissions.cache_clear()
    _gen1_ledge_tiles.cache_clear()
    _gen1_tileset.cache_clear()
