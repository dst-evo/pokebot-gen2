"""
Buying Poké Balls at a Poké Mart in Crystal (and Gold/Silver, whose marts work the same way.)

Every Johto/Kanto mart (`maps/*Mart.asm` in pokecrystal) has the clerk as its first object
event, standing behind the counter and facing right. The player talks to them across the
counter. The dialogue (`engine/items/mart.asm`) is:

- 'Welcome! How may I help you?' with the BUY/SELL/QUIT menu,
- the item list (a scrolling menu that ends in CANCEL),
- 'How many?' with a quantity box: Up/Down change it by 1, Right/Left by 10, between 1 and 99
  (`Toss_Sell_Loop` in `engine/items/buy_sell_toss.asm`, value in `wItemQuantityChange`),
- 'N POKé BALL(S) will be ¥X.' with YES/NO,
- 'Here you are. Thank you!' (or 'You don't have enough money.' / 'You can't carry any more
  items.'), then back to the item list,
- after leaving the list: 'Can I do anything else for you?' with BUY/SELL/QUIT again, and
  'Please come again!' after QUIT.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, Direction, GbMap, PathNode, TileType, get_gb_map
from modules.memory import read_symbol
from ._catch import get_balls
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    screen_text_contains,
    select_menu_entry,
)
from ._navigation import face_direction, navigate_to, player_can_move
from ._util import press_and_wait, tap_and_wait, wait_frames

POKE_BALL = 0x05
POKE_BALL_PRICE = 200
MAX_ITEM_STACK = 99
POKE_BALL_NAME = "POKé BALL"

# How long a mart visit may take before giving up (the dialogue takes well under a minute.)
MAX_MART_FRAMES = 4800


def is_mart(gb_map: GbMap) -> bool:
    """:return: Whether a map is a plain Poké Mart (not the Goldenrod Dept. Store or Mahogany's shop.)"""
    return context.rom.is_gen2 and gb_map.name.endswith("Mart")


def get_mart_counter_tile(gb_map: GbMap) -> Coordinates | None:
    """
    :return: The tile from which the player can talk to the mart clerk (facing left), either
             right next to them or with the counter in between.
    """
    if not is_mart(gb_map) or len(gb_map.objects) == 0:
        return None
    clerk_x, clerk_y, _ = gb_map.objects[0]
    for distance in (1, 2):
        tile = gb_map.tile(clerk_x + distance, clerk_y)
        if tile is not None and tile.type is TileType.Land:
            return clerk_x + distance, clerk_y
    return None


def find_mart_destination(node: PathNode) -> bool:
    try:
        gb_map = get_gb_map(node.map)
    except Exception:
        return False
    return is_mart(gb_map) and get_mart_counter_tile(gb_map) == node.coordinates


def count_poke_balls() -> int:
    return sum(quantity for _, item, quantity in get_balls() if item == POKE_BALL)


def count_all_balls() -> int:
    return sum(quantity for _, _, quantity in get_balls())


def read_money() -> int:
    return int.from_bytes(read_symbol("wMoney", size=3), "big")


def _quantity_button(current: int, target: int) -> str | None:
    """:return: The button that brings the 'How many?' box closer to `target`, or `None` if it is there."""
    if current < target:
        return "Right" if target - current >= 10 else "Up"
    if current > target:
        return "Left" if current - target >= 10 else "Down"
    return None


def buy_poke_balls(quantity: int, **navigation_options) -> Generator[None, None, int]:
    """
    Walks to the closest Poké Mart and buys up to `quantity` Poké Balls.

    :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
    :return: How many Poké Balls were added to the bag.
    """
    quantity = max(1, min(quantity, MAX_ITEM_STACK))
    console.print(f"[cyan]Walking to the Poké Mart to buy {quantity} Poké Balls.[/]")
    yield from navigate_to(find_mart_destination, "a Poké Mart", avoid_encounters=True, **navigation_options)
    yield from face_direction(Direction.Left)

    before = count_poke_balls()
    context.emulator.press_button("A")
    yield from wait_frames(10)

    # Whether the purchase has been made or turned down. From then on, every menu is left.
    done = False
    talked = False
    idle_frames = 0
    for _ in range(MAX_MART_FRAMES):
        if screen_text_contains("How many?") and not done:
            button = _quantity_button(read_symbol("wItemQuantityChange", size=1)[0], quantity)
            if button is None:
                yield from tap_and_wait("A", 20)
            else:
                yield from tap_and_wait(button, 4)
            idle_frames = 0
            continue
        if is_yes_no_menu_visible():
            yield from answer_yes_no(not done)
            done = True
            idle_frames = 0
            continue
        if screen_text_contains("Here you are.", "You don't have", "You can't carry"):
            done = True
            yield from press_and_wait("B", 3)
            idle_frames = 0
            continue
        if find_text_on_screen("CANCEL") is not None and find_text_on_screen(POKE_BALL_NAME) is not None:
            # The item list.
            talked = True
            if done:
                yield from press_and_wait("B", 6)
            elif not (yield from select_menu_entry(POKE_BALL_NAME, max_attempts=10)):
                done = True
            idle_frames = 0
            continue
        if screen_text_contains("BUY") and screen_text_contains("SELL") and screen_text_contains("QUIT"):
            talked = True
            yield from select_menu_entry("QUIT" if done else "BUY", max_attempts=10)
            idle_frames = 0
            continue
        if is_text_prompt_visible():
            yield from press_and_wait("B", 3)
            idle_frames = 0
            continue
        if player_can_move():
            idle_frames += 1
            if idle_frames > 30:
                if talked:
                    break
                # The clerk was not reached (e.g. someone walked in the way): try once more.
                talked = True
                context.emulator.press_button("A")
                idle_frames = 0
        else:
            idle_frames = 0
        yield

    bought = count_poke_balls() - before
    if bought > 0:
        console.print(f"[cyan]Bought {bought} Poké Balls.[/]")
    else:
        console.print("[yellow]Could not buy any Poké Balls at the Poké Mart.[/]")
    return bought
