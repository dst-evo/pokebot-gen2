"""Gen 1 Safari hunts. A visit can end in any area, including during a walk."""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.gb_info import _bcd, get_wild_encounters_for_gb_map
from modules.map_gb import MapKey, PathNode, get_current_map_key, get_gb_map
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BotMode, BotModeError
from . import _navigation as nav
from ._pokecenter import ensure_box_space
from ._storage import has_space_for_pokemon
from ._util import assert_game_has_started, tap_and_wait
from .spin import walk_back_and_forth

CITY = (0, 7)
GATE = (0, 156)
AREAS = {"center": (0, 220), "east": (0, 217), "north": (0, 218), "west": (0, 219)}
FEE = 500
# The gate uses a dynamic return warp. The shortest static path through it
# would terminate the paid visit instead of reaching the north or west area.
BLOCK_GATE = {(GATE, x, 1) for x in range(8)}


def can_enter(money: int, reserve: int) -> bool:
    return money >= reserve + FEE


def visit_state(key: MapKey, balls: int, minimum: int, steps: int) -> str:
    if key in (CITY, GATE):
        return "enter"
    if key not in AREAS.values():
        raise BotModeError("Start Safari Zone in Fuchsia City or the Safari gate.")
    # The PA interrupts the step *after* the counter reaches zero.
    if not balls:
        return "wait"
    return "leave" if balls < minimum and steps else "hunt"


def _state() -> str:
    return visit_state(
        get_current_map_key(),
        read_symbol("wNumSafariBalls", size=1)[0],
        context.config.safari.minimum_balls,
        int.from_bytes(read_symbol("wSafariSteps", size=2), "big"),
    )


def _grass(node: PathNode) -> list[str]:
    m = get_gb_map(node.map)
    tile = m.tile(node.x, node.y)
    if not tile or not tile.has_encounters:
        return []
    directions = []
    for name, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Down", 0, 1), ("Up", 0, -1)):
        tile = m.tile(node.x + dx, node.y + dy)
        if tile and tile.has_encounters:
            directions.append(name)
    return directions


def _wait_for_map() -> Generator:
    # Between Safari areas the new map ID is visible before the new coordinates.
    for _ in range(50):
        yield from nav.wait_until_player_can_move(frames_in_a_row=5)
        node = nav.current_node()
        if get_gb_map(node.map).tile(node.x, node.y) is not None:
            return
    raise BotModeError("The Safari warp did not finish.")


def _at_counter() -> bool:
    return (
        get_current_map_key() == GATE
        and 3 <= nav.current_node().y <= 5
        and read_symbol("wSafariZoneGateCurScript", size=1)[0] == 0
        and nav.player_can_move()
    )


def _enter(budget: int) -> Generator:
    money = min(budget, _bcd(read_symbol("wPlayerMoney", size=3)))
    if not can_enter(money, context.config.safari.keep_money):
        raise BotModeError("Another Safari visit would spend the cash reserve.")
    if get_current_map_key() == CITY:
        yield from nav.navigate_to_location(GATE, (3, 4))
    # The map number changes before the gate's scripted walk is complete.
    for _ in range(600):
        if _at_counter():
            break
        yield from tap_and_wait("A", 4)
    else:
        raise BotModeError("Could not return to the Safari counter.")
    # Crossing row 2 starts the clerk's script. Hold Up until the crossing
    # because Gen 1 may sample a one-frame direction press only every other frame.
    context.emulator.hold_button("Up")
    for _ in range(100):
        if nav.current_node().y <= 2:
            break
        yield
    context.emulator.reset_held_buttons()
    for frame in range(2500):
        if get_current_map_key() in AREAS.values():
            yield from nav.wait_until_player_can_move()
            return money - FEE
        if frame % 3 == 0:
            context.emulator.press_button("A")
        yield
    raise BotModeError("Could not pay for a Safari Zone visit. Check the gate in Manual.")


def _leave() -> Generator:
    yield from nav.navigate_to_location(
        AREAS["center"],
        (15, 24),
        avoid_tiles=BLOCK_GATE,
        while_interrupted=_wait_for_map,
        stop_condition=lambda: _state() in ("enter", "wait"),
    )
    if _state() in ("enter", "wait"):
        return
    context.emulator.hold_button("Down")
    for _ in range(80):
        if get_current_map_key() == GATE:
            break
        yield
    context.emulator.reset_held_buttons()
    for frame in range(2200):
        if get_current_map_key() == GATE:
            if _at_counter():
                return
            if frame % 3 == 0:
                context.emulator.press_button("A")
        yield
    raise BotModeError("Could not leave the Safari Zone early.")


class SafariMode(BotMode):
    handles_full_box = True

    @staticmethod
    def name() -> str:
        return "Safari Zone"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_gen1 and game_has_started()

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        area = AREAS[context.config.safari.area]
        table, _ = get_wild_encounters_for_gb_map(area)
        if not table.land_encounter_rate:
            raise BotModeError("No Safari encounters found in this game's selected area.")
        console.print("[yellow]Safari shinies can flee even when you throw a ball immediately.[/]")
        budget = _bcd(read_symbol("wPlayerMoney", size=3))
        while True:
            yield from nav.wait_until_player_can_move()
            state = _state()
            if state == "enter":
                if not has_space_for_pokemon():
                    if get_current_map_key() == GATE:
                        yield from nav.navigate_to_location(CITY, (18, 4))
                    yield from ensure_box_space()
                budget = yield from _enter(budget)
            elif state == "wait":
                for _ in range(360):
                    if _state() != "wait":
                        break
                    yield from tap_and_wait("B", 5)
                else:
                    raise BotModeError("The Safari visit ended but the gate did not load.")
            elif state == "leave" or not has_space_for_pokemon():
                yield from _leave()
            else:

                def interrupted():
                    return _state() != "hunt" or not has_space_for_pokemon()

                yield from nav.navigate_to(
                    lambda n: n.map == area and bool(_grass(n)),
                    "Safari grass",
                    avoid_tiles=BLOCK_GATE,
                    while_interrupted=_wait_for_map,
                    stop_condition=interrupted,
                )
                if not interrupted():
                    yield from walk_back_and_forth(_grass(nav.current_node()), interrupted)
