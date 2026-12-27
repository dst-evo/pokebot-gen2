"""
Buying Poké Balls at a Poké Mart in Crystal (and Gold/Silver, whose marts work the same way.)

Every Johto/Kanto mart (`maps/*Mart.asm` in pokecrystal) has the clerk as its first object
event, standing behind the counter and facing right. The player talks to them across the
counter. The dialogue (`engine/items/mart.asm`) is:

- 'Welcome! How may I help you?' with the BUY/SELL/QUIT menu,
- the item list (a scrolling menu that shows four items with their prices at a time and ends
  in CANCEL; the money box with '¥' is at the top),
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
from ._items import ANTIDOTE, HYPER_POTION, REVIVE, inventory
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    get_cursor_positions,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    screen_text_contains,
    select_menu_entry,
)
from ._navigation import face_direction, navigate_to, player_can_move, start_talking
from ._util import is_gen1_text_box_visible, press_and_wait, tap_and_wait

POKE_BALL = 0x05
POKE_BALL_PRICE = 200
MAX_ITEM_STACK = 99
POKE_BALL_NAME = "POKé BALL"

# How long a mart visit may take before giving up (the dialogue takes well under a minute.)
MAX_MART_FRAMES = 4800
# The item list's cursor column (`MenuHeader_Buy` in `engine/items/mart.asm` puts the menu at x=1.)
ITEM_LIST_CURSOR_COLUMN = 1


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


def is_item_list_visible() -> bool:
    """
    :return: Whether the mart's item list waits for a choice: the money box ('¥') is shown and the
             list's cursor is active (an active '▶', not the hollow one it leaves behind while
             'How many?' is open.) CANCEL cannot be used to recognise it, as it is only on screen
             once the list has been scrolled down to its end.
    """
    if find_text_on_screen("¥") is None or screen_text_contains("How many"):
        return False
    return any(column == ITEM_LIST_CURSOR_COLUMN for column, _ in get_cursor_positions())


def is_mart_menu_visible() -> bool:
    """:return: Whether any of the mart's menus is open: BUY/SELL/QUIT, the item list or 'How many?'."""
    if screen_text_contains("BUY") and screen_text_contains("SELL") and screen_text_contains("QUIT"):
        return True
    return screen_text_contains("How many?") or is_item_list_visible()


def _quantity_button(current: int, target: int) -> str | None:
    """:return: The button that brings the 'How many?' box closer to `target`, or `None` if it is there."""
    if current < target:
        return "Right" if target - current >= 10 else "Up"
    if current > target:
        return "Left" if current - target >= 10 else "Down"
    return None


def walk_to_mart(**navigation_options) -> Generator:
    """Walks to the closest Poké Mart and faces the clerk."""
    yield from navigate_to(find_mart_destination, "a Poké Mart", avoid_encounters=True, **navigation_options)
    yield from face_direction(Direction.Left)


def buy_poke_balls(quantity: int, **navigation_options) -> Generator[None, None, int]:
    """
    Walks to the closest Poké Mart and buys up to `quantity` Poké Balls.

    :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
    :return: How many Poké Balls were added to the bag.
    """
    quantity = max(1, min(quantity, MAX_ITEM_STACK))
    console.print(f"[cyan]Walking to the Poké Mart to buy {quantity} Poké Balls.[/]")
    yield from walk_to_mart(**navigation_options)
    purchases = yield from buy_items({POKE_BALL: quantity})
    return purchases.get(POKE_BALL, 0)


MART_ITEMS = {
    POKE_BALL: (POKE_BALL_NAME, POKE_BALL_PRICE),
    HYPER_POTION: ("HYPER POTION", 1200),
    REVIVE: ("REVIVE", 1500),
    ANTIDOTE: ("ANTIDOTE", 100),
}


def buy_items(shopping_list: dict[int, int], *, reserve: int = 0) -> Generator[None, None, dict[int, int]]:
    """Buy from the clerk the player is facing, checking each item's actual bag increase."""
    purchases = {}
    for item, requested in shopping_list.items():
        name, price = MART_ITEMS[item]
        count = count_poke_balls if item == POKE_BALL else lambda: inventory().get(item, 0)
        before = count()
        quantity = min(requested, MAX_ITEM_STACK - before, (read_money() - reserve) // price)
        if quantity <= 0:
            continue
        yield from _buy_entry(name, quantity)
        purchases[item] = count() - before
        console.print(f"[cyan]Bought {purchases[item]} × {name}.[/]")
    return purchases


def _buy_entry(name: str, quantity: int) -> Generator:
    yield from start_talking("the Poké Mart clerk")

    # Whether the purchase has been made or turned down. From then on, every menu is left.
    done = False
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
        if is_item_list_visible():
            idle_frames = 0
            if done:
                yield from press_and_wait("B", 6)
            elif find_text_on_screen(name) is not None:
                if not (yield from select_menu_entry(name, max_attempts=10)):
                    done = True
                    continue
                # 'How many?' is typed out letter by letter while the list's cursor is still
                # active, so wait for it instead of looking at the list again.
                for _ in range(60):
                    if screen_text_contains("How many?"):
                        break
                    yield
            elif find_text_on_screen("CANCEL") is not None:
                # Scrolled to the end of the list: this mart does not sell this item.
                done = True
            else:
                yield from tap_and_wait("Down", 6)
            continue
        if screen_text_contains("BUY") and screen_text_contains("SELL") and screen_text_contains("QUIT"):
            yield from select_menu_entry("QUIT" if done else "BUY", max_attempts=10)
            idle_frames = 0
            continue
        # Once the purchase is over, texts without a '▼' (such as 'Please come again!') wait for
        # a button too. Before that, such a text is still being typed out and leads to a menu.
        if is_text_prompt_visible() or (done and is_gen1_text_box_visible()):
            yield from press_and_wait("B", 3)
            idle_frames = 0
            continue
        if player_can_move():
            idle_frames += 1
            if idle_frames > 30:
                break
        else:
            idle_frames = 0
        yield
