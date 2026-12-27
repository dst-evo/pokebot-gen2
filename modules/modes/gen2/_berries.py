"""
Berry (and Apricorn) trees in Pokémon Crystal: where they are, which ones bear fruit and picking it.

Game facts this relies on (pokecrystal, `engine/events/fruit_trees.asm`):

- A tree gives one item a day. Picking it sets the tree's bit in `wFruitTreeFlags`.
- The game clears those bits when the player looks at the first tree of a day. Until then,
  `DAILYFLAGS1_ALL_FRUIT_TREES_F` is not set (it is cleared at midnight), and all trees bear fruit.
- With no room in the bag, the fruit stays on the tree.
"""

from dataclasses import dataclass
from typing import Generator

from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, MapKey, map_name_for_key
from modules.memory import read_symbol
from ._navigation import talk_to_object, wait_until_player_can_move

# `DAILYFLAGS1_ALL_FRUIT_TREES_F` in `constants/ram_constants.asm`.
ALL_FRUIT_TREES_BIT = 4


@dataclass(frozen=True)
class FruitTree:
    # `FRUITTREE_*` in `constants/script_constants.asm`, which counts from 1. The flag is this minus 1.
    tree_id: int
    # What grows on it (`data/items/fruit_trees.asm`.)
    fruit: str
    map_key: MapKey
    # The tree's `object_event` position.
    position: Coordinates

    @property
    def name(self) -> str:
        return f"fruit tree {self.tree_id}"


FRUIT_TREES: tuple[FruitTree, ...] = (
    FruitTree(1, "Berry", (24, 3), (12, 2)),  # Route 29
    FruitTree(2, "Berry", (26, 1), (5, 39)),  # Route 30
    FruitTree(3, "Berry", (1, 12), (12, 10)),  # Route 38
    FruitTree(4, "Berry", (5, 9), (7, 5)),  # Route 46
    FruitTree(5, "PSNCureBerry", (26, 1), (11, 5)),  # Route 30
    FruitTree(6, "PSNCureBerry", (8, 6), (14, 16)),  # Route 33
    FruitTree(7, "Bitter Berry", (26, 2), (16, 7)),  # Route 31
    FruitTree(8, "Bitter Berry", (9, 5), (1, 26)),  # Route 43
    FruitTree(9, "PRZCureBerry", (10, 5), (14, 29)),  # Violet City
    FruitTree(10, "PRZCureBerry", (5, 9), (8, 6)),  # Route 46
    FruitTree(11, "MysteryBerry", (10, 2), (2, 25)),  # Route 35
    FruitTree(12, "MysteryBerry", (5, 8), (16, 82)),  # Route 45
    FruitTree(13, "Ice Berry", (10, 3), (21, 4)),  # Route 36
    FruitTree(14, "Ice Berry", (24, 1), (14, 54)),  # Route 26
    FruitTree(15, "Mint Berry", (1, 13), (9, 3)),  # Route 39
    FruitTree(16, "Burnt Berry", (2, 6), (9, 5)),  # Route 44
    FruitTree(17, "Red Apricorn", (10, 4), (13, 5)),  # Route 37
    FruitTree(18, "Blu Apricorn", (10, 4), (16, 5)),  # Route 37
    FruitTree(19, "Blk Apricorn", (10, 4), (15, 7)),  # Route 37
    FruitTree(20, "Wht Apricorn", (8, 7), (8, 2)),  # Azalea Town
    FruitTree(21, "Pnk Apricorn", (2, 5), (27, 16)),  # Route 42
    FruitTree(22, "Grn Apricorn", (2, 5), (28, 16)),  # Route 42
    FruitTree(23, "Ylw Apricorn", (2, 5), (29, 16)),  # Route 42
    FruitTree(24, "Berry", (12, 2), (32, 2)),  # Route 11
    FruitTree(25, "PSNCureBerry", (23, 1), (10, 14)),  # Route 2
    FruitTree(26, "Bitter Berry", (13, 1), (3, 7)),  # Route 1
    FruitTree(27, "PRZCureBerry", (18, 1), (33, 5)),  # Route 8
    FruitTree(28, "Ice Berry", (14, 2), (32, 3)),  # Pewter City
    FruitTree(29, "Mint Berry", (14, 2), (30, 3)),  # Pewter City
    FruitTree(30, "Burnt Berry", (17, 5), (8, 1)),  # Fuchsia City
)


def tree_has_fruit(tree: FruitTree, daily_flags: int, tree_flags: bytes) -> bool:
    if not daily_flags & (1 << ALL_FRUIT_TREES_BIT):
        # Nobody has looked at a tree today, so the flags are still those of an earlier day.
        return True
    bit = tree.tree_id - 1
    return not tree_flags[bit // 8] & (1 << (bit % 8))


def trees_with_fruit() -> list[FruitTree]:
    daily_flags = read_symbol("wDailyFlags1", size=1)[0]
    tree_flags = read_symbol("wFruitTreeFlags", size=4)
    return [tree for tree in FRUIT_TREES if tree_has_fruit(tree, daily_flags, tree_flags)]


def pick_fruit(tree: FruitTree, **navigation_options) -> Generator[None, None, bool]:
    """
    Walks to the tree and picks its fruit.

    :return: Whether it was picked. If not, there was no room for it in the bag.
    """
    place = map_name_for_key(tree.map_key)
    yield from talk_to_object(tree.map_key, tree.position, f"the tree on {place}", **navigation_options)
    yield from wait_until_player_can_move()
    if tree in trees_with_fruit():
        context.message = f"Could not pick the {tree.fruit} on {place}. Is the bag full?"
        console.print(f"[yellow]{context.message}[/]")
        return False
    console.print(f"[cyan]Picked a {tree.fruit} on {place}.[/]")
    return True
