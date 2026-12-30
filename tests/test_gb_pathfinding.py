"""
Unit tests for the Gen 1/2 path finding in `modules/map_gb.py`, on small made-up maps (so no ROM
is needed.)

Run with: python -m unittest tests.test_gb_pathfinding
"""

import itertools
import unittest
from types import SimpleNamespace
from unittest import mock

from modules import map_gb
from modules.map_gb import (
    Direction,
    GbConnection,
    GbMap,
    GbTile,
    GbWarp,
    NoPathFound,
    PathNode,
    TileType,
    find_path,
    get_nurse_counter_tile,
    over_frames,
    search_path,
    search_paths,
    without_breaks,
)

LAND = 0x00
WALL = 0x07
DOOR = 0x71
CARPET_DOWN = 0x70
HOP_DOWN = 0xA3


def _make_map(key, name, rows: list[str], warps=None, connections=None, objects=None) -> GbMap:
    """
    `.` is land, `#` a wall, `D` a door, `M` a mat at a building exit (walk down to leave),
    `v` a ledge that the player jumps down from (Gen 2 style), `G` grass.
    """
    tiles = []
    for row in rows:
        tile_row = []
        for character in row:
            if character == "#":
                tile_row.append(GbTile(TileType.Wall, WALL))
            elif character == "D":
                tile_row.append(GbTile(TileType.Land, DOOR))
            elif character == "M":
                tile_row.append(GbTile(TileType.Land, CARPET_DOWN))
            elif character == "v":
                tile_row.append(GbTile(TileType.Land, HOP_DOWN, ledge_directions=frozenset({Direction.Down})))
            elif character == "G":
                tile_row.append(GbTile(TileType.Land, 0x18, has_encounters=True))
            else:
                tile_row.append(GbTile(TileType.Land, LAND))
        tiles.append(tile_row)
    return GbMap(
        key=key,
        name=name,
        width=len(rows[0]),
        height=len(rows),
        tileset=0,
        tiles=tiles,
        warps=warps or [],
        connections=connections or {},
        objects=objects or [],
    )


GEN2_ROM = SimpleNamespace(is_gen1=False, is_gen2=True, game_code="TEST")


class TestGbPathfinding(unittest.TestCase):
    def setUp(self):
        self.maps: dict = {}
        self._patches = [
            mock.patch("modules.map_gb.get_gb_map", side_effect=lambda key: self.maps[key]),
            mock.patch("modules.map_gb.context", SimpleNamespace(rom=GEN2_ROM)),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in self._patches:
            patch.stop()

    def test_walks_around_walls(self):
        self.maps[(1, 1)] = _make_map(
            (1, 1),
            "Room",
            [
                ".....",
                ".###.",
                ".#...",
                ".#.#.",
                "...#.",
            ],
        )
        path = find_path(PathNode((1, 1), 2, 2), lambda node: node.coordinates == (2, 4))
        self.assertEqual(path[-1].to.coordinates, (2, 4))
        # The direct way down is blocked by the wall at (3, 3), so it goes round.
        self.assertEqual([step.direction for step in path], [Direction.Down, Direction.Down])

    def test_one_search_finds_the_same_ways_as_many(self):
        self.maps[(1, 1)] = _make_map((1, 1), "Room", [".....", ".###.", ".#...", ".#.#.", "...#."])
        start = PathNode((1, 1), 2, 2)
        wanted = {(4, 4), (0, 0), (2, 4), (2, 2), (2, 1)}
        search = search_paths(start, lambda node: {node.coordinates} & wanted, len(wanted))
        found = without_breaks(search)
        # (2, 1) is a wall.
        self.assertEqual(set(found), wanted - {(2, 1)})
        for name, path in found.items():
            self.assertEqual(path, find_path(start, lambda node, name=name: node.coordinates == name))
        near = without_breaks(search_paths(start, lambda node: {node.coordinates} & wanted, len(wanted), max_cost=2))
        self.assertEqual(set(near), {(2, 4), (2, 2)})

    def test_a_long_search_is_spread_over_frames(self):
        self.maps[(1, 1)] = _make_map((1, 1), "Field", ["." * 40] * 40)
        corner = search_path(PathNode((1, 1), 0, 0), lambda node: node.coordinates == (39, 39))
        # Each look at the clock is a millisecond later than the last one.
        with mock.patch.object(map_gb.time, "perf_counter", side_effect=(n / 1000 for n in itertools.count())):
            frames = 0
            steps = over_frames(corner)
            while True:
                try:
                    next(steps)
                except StopIteration as end:
                    self.assertEqual(len(end.value), 78)
                    break
                frames += 1
        self.assertGreater(frames, 20)

    def test_no_path(self):
        self.maps[(1, 1)] = _make_map((1, 1), "Room", ["..#..", "..#..", "..#.."])
        with self.assertRaises(NoPathFound):
            find_path(PathNode((1, 1), 0, 0), lambda node: node.coordinates == (4, 0))

    def test_crosses_map_connection(self):
        # Walking off the left edge of map (1, 2) leads to the right edge of map (1, 1), with
        # the Y coordinate shifted by 2.
        self.maps[(1, 1)] = _make_map((1, 1), "West", ["....", "....", "....", "....", "...."])
        self.maps[(1, 2)] = _make_map(
            (1, 2),
            "East",
            ["....", "....", "...."],
            connections={Direction.Left: GbConnection(Direction.Left, (1, 1), edge_coordinate=3, offset=2)},
        )
        path = find_path(PathNode((1, 2), 1, 1), lambda node: node.map == (1, 1) and node.coordinates == (2, 3))
        self.assertEqual(
            [step.direction for step in path],
            [Direction.Left, Direction.Left, Direction.Left],
        )
        self.assertTrue(path[1].changes_map)
        self.assertEqual(path[1].to, PathNode((1, 1), 3, 3, (1, 2)))

    def test_enters_door_and_leaves_by_the_mat(self):
        self.maps[(1, 1)] = _make_map(
            (1, 1),
            "Town",
            ["#D#", "...", "..."],
            warps=[GbWarp(1, 0, (1, 2), 0)],
        )
        self.maps[(1, 2)] = _make_map(
            (1, 2),
            "TownPokecenter1F",
            ["...", "...", ".M."],
            warps=[GbWarp(1, 2, (1, 1), 0)],
            objects=[(1, 0, 0x37)],
        )
        path_in = find_path(PathNode((1, 1), 1, 2), lambda node: node.map == (1, 2) and node.coordinates == (1, 0))
        self.assertEqual([step.direction for step in path_in], [Direction.Up, Direction.Up, Direction.Up, Direction.Up])
        self.assertTrue(path_in[1].changes_map)

        path_out = find_path(PathNode((1, 2), 1, 0), lambda node: node.map == (1, 1) and node.coordinates == (1, 2))
        # Walk onto the mat, walk 'off' the map to leave, then down from the door.
        self.assertEqual(
            [step.direction for step in path_out],
            [Direction.Down, Direction.Down, Direction.Down, Direction.Down, Direction.Down],
        )
        self.assertTrue(path_out[2].changes_map)

    def test_jumps_ledges_only_downwards(self):
        self.maps[(1, 1)] = _make_map(
            (1, 1),
            "Route",
            [
                "...",
                "vvv",
                "###",
                "...",
            ],
        )
        path = find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 3))
        self.assertEqual([step.direction for step in path], [Direction.Down, Direction.Down])
        self.assertEqual(path[1].to.coordinates, (1, 3))
        with self.assertRaises(NoPathFound):
            find_path(PathNode((1, 1), 1, 3), lambda node: node.coordinates == (1, 0))

    def test_avoids_grass_if_asked(self):
        self.maps[(1, 1)] = _make_map(
            (1, 1),
            "Route",
            [
                ".....",
                ".GGG.",
                ".GGG.",
                ".GGG.",
                ".....",
            ],
        )

        def is_destination(node):
            return node.coordinates == (2, 4)

        straight = find_path(PathNode((1, 1), 2, 0), is_destination)
        self.assertEqual(len(straight), 4)
        around = find_path(PathNode((1, 1), 2, 0), is_destination, avoid_encounters=True)
        self.assertTrue(all(not self.maps[(1, 1)].tile(*step.to.coordinates).has_encounters for step in around))

    def test_blocked_tiles(self):
        self.maps[(1, 1)] = _make_map((1, 1), "Room", ["...", "...", "..."])
        path = find_path(PathNode((1, 1), 0, 1), lambda node: node.coordinates == (2, 1), blocked={((1, 1), 1, 1)})
        self.assertNotIn((1, 1), [step.to.coordinates for step in path])

    def test_rocks_and_boulders_are_walls(self):
        rock, boulder, person = (1, 1, 0x59), (1, 3, 0x5A), (1, 2, 0x01)
        self.maps[(1, 1)] = _make_map((1, 1), "Cave", ["#.#", "#.#", "#.#", "#.#", "#.#"], objects=[rock])
        with self.assertRaises(NoPathFound):
            find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 4))
        self.maps[(1, 1)] = _make_map((1, 1), "Cave", ["#.#", "#.#", "#.#", "#.#", "#.#"], objects=[boulder])
        with self.assertRaises(NoPathFound):
            find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 4))
        # People may step aside, so they do not block the path.
        self.maps[(1, 1)] = _make_map((1, 1), "Cave", ["#.#", "#.#", "#.#", "#.#", "#.#"], objects=[person])
        self.assertEqual(len(find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 4))), 4)

    def test_sudowoodo_blocks_the_way_until_it_is_gone(self):
        # Sudowoodo's object is hidden by EVENT_ROUTE_36_SUDOWOODO (flag 1234 here) once it has been dealt with.
        event_flags = bytearray(512)
        corridor = _make_map((1, 1), "Route36", ["#.#", "#.#", "#.#"])
        corridor.blocking_pokemon = [(1, 1, 1234)]
        self.maps[(1, 1)] = corridor
        with mock.patch(
            "modules.memory.read_symbol", lambda name, offset=0, size=1: bytes(event_flags[offset : offset + size])
        ):
            with self.assertRaises(NoPathFound):
                find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 2))
            event_flags[1234 // 8] |= 1 << (1234 % 8)
            self.assertEqual(len(find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 2))), 2)
        # A blocking Pokémon without an event flag is always there.
        corridor.blocking_pokemon = [(1, 1, 0xFFFF)]
        with self.assertRaises(NoPathFound):
            find_path(PathNode((1, 1), 1, 0), lambda node: node.coordinates == (1, 2))

    def test_route_32_is_closed_until_the_story_opens_it(self):
        # The man at (19, 8) sends the player back from (18, 8) until Prof. Elm's aide has given them the egg.
        corridor = ["#" * 18 + ".."] * 12
        self.maps[(10, 1)] = _make_map((10, 1), "Route32", corridor)
        scene = 0
        with mock.patch("modules.memory.read_symbol", lambda name, offset=0, size=1: bytes([scene])):
            with self.assertRaises(NoPathFound):
                find_path(PathNode((10, 1), 18, 0), lambda node: node.coordinates == (18, 11))
            scene = 1
            self.assertEqual(len(find_path(PathNode((10, 1), 18, 0), lambda node: node.coordinates == (18, 11))), 11)

    def test_nurse_counter_tile(self):
        pokecenter = _make_map(
            (1, 2),
            "TownPokecenter1F",
            ["......", "......", "......", "......"],
            objects=[(3, 1, 0x37)],
        )
        self.assertEqual(get_nurse_counter_tile(pokecenter), (3, 3))
        self.assertIsNone(get_nurse_counter_tile(_make_map((1, 1), "Town", ["..."])))


if __name__ == "__main__":
    unittest.main()
