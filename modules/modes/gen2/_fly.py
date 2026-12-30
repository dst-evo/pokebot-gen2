"""
Travelling with Fly in Pokémon Crystal, when a party Pokémon already knows it.

Fly works from outdoor maps (towns and routes) once the Storm Badge is won, and only to the
visited fly points of the region the player is in (pokecrystal's `FlyMap`: the Johto map from
Johto, the Kanto map from Kanto once Indigo Plateau has been visited.) On the fly map Up and Down
step through the visited fly points (`wTownMapPlayerIconLandmark` holds the `FLY_*` index of the
selected one) and A flies there.

`travel_to()` compares walking with flying to a fly point and walking from where the player lands,
and takes whichever is shorter.
"""

from dataclasses import dataclass
from functools import partial
from typing import Callable, Collection, Generator, Hashable, Iterable

from modules.console import console
from modules.context import context
from modules.map_gb import (
    PathNode,
    closed_story_gates,
    describe_location,
    gen2_map_environment,
    gen2_map_landmark,
    get_current_position,
    over_frames,
    search_paths,
    without_breaks,
)
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from ._menus import find_text_on_screen, select_menu_entry
from ._navigation import current_node, navigate_to, wait_until_player_can_move
from ._party import get_party
from ._rematch_trainers import FLYPOINTS, Flypoint, has_visited_spawn
from ._save import close_menus
from ._util import tap_and_wait, wait_frames

MOVE_CUT = 0x0F
MOVE_FLY = 0x13
# Bit of the Storm Badge in `wJohtoBadges`, which Fly needs outside of battle.
STORM_BADGE_BIT = 5
# `KANTO_LANDMARK` in pokecrystal's `constants/landmark_constants.asm`.
KANTO_LANDMARK = 47
# Map environments that Fly works from (`TOWN`, `ROUTE` in `constants/map_data_constants.asm`.)
OUTDOOR_ENVIRONMENTS = (1, 2)
# What flying costs, counted in steps: opening the menus, the map and the flight take about as
# long as walking this far.
FLY_COST_IN_STEPS = 30


def fly_user_index() -> int | None:
    """:return: The party index of a Pokémon that can use Fly now, or `None`."""
    if not context.rom.is_crystal:
        return None
    if not read_symbol("wJohtoBadges", size=1)[0] & (1 << STORM_BADGE_BIT):
        return None
    for mon in get_party():
        if not mon.is_egg and not mon.has_fainted and MOVE_FLY in mon.moves:
            return mon.index
    return None


def can_fly_from_here() -> bool:
    map_key, _ = get_current_position()
    return fly_user_index() is not None and gen2_map_environment(map_key) in OUTDOOR_ENVIRONMENTS


def _is_in_kanto() -> bool:
    map_key, _ = get_current_position()
    return gen2_map_landmark(map_key) >= KANTO_LANDMARK


def reachable_flypoints() -> list[Flypoint]:
    """:return: The fly points that Fly can take the player to from here."""
    if not can_fly_from_here():
        return []
    kanto = _is_in_kanto()
    if kanto and not has_visited_spawn(FLYPOINTS[-1].spawn):
        # The Kanto fly map only opens once Indigo Plateau has been visited.
        kanto = False
    return [flypoint for flypoint in FLYPOINTS if flypoint.is_kanto == kanto and has_visited_spawn(flypoint.spawn)]


@dataclass(frozen=True)
class Route:
    """How to get somewhere: optionally fly to `flypoint` first, then walk `steps` steps."""

    flypoint: Flypoint | None
    steps: int

    @property
    def cost(self) -> int:
        return self.steps + (FLY_COST_IN_STEPS if self.flypoint is not None else 0)


@dataclass(frozen=True)
class KnownDistance:
    """The result of looking for a way from a fly point's landing spot to a destination."""

    steps: int | None
    # How far was searched (`None`: without a limit.)
    budget: int | None

    def answers(self, budget: int | None) -> bool:
        """:return: Whether searching again, up to `budget`, could not find anything new."""
        if self.steps is not None or self.budget is None:
            return True
        return budget is not None and budget <= self.budget


# Walking distances from a fly point's landing spot, by (fly point index, destination, what was closed at the time).
_distances_from_flypoints: dict[tuple[int, Hashable, Hashable], KnownDistance] = {}


def search_routes(
    identify: Callable[[PathNode], Iterable[Hashable]],
    wanted: Collection[Hashable],
    max_cost: int | None = None,
    start: PathNode | None = None,
    flypoints: list[Flypoint] | None = None,
    remember: bool = True,
) -> Generator[None, None, dict[Hashable, Route]]:
    """
    Finds the cheapest routes to several destinations. Each starting point is only searched once for all of them.

    :param identify: Returns the names of the destinations that a tile belongs to.
    :param wanted: The names of all destinations.
    :param max_cost: Routes that cost more than this are not looked for.
    :param start: Where the player is (default: where the player is now.)
    :param flypoints: The fly points to consider (default: those that can be flown to from here.)
    :param remember: Whether to only work out the distances from fly points once. The names must then always stand for
                     the same places.
    :return: The routes, without the destinations that can't be reached within `max_cost`.
    """
    paths = yield from search_paths(
        start if start is not None else current_node(), identify, len(wanted), max_cost=max_cost
    )
    best = {name: Route(None, len(path)) for name, path in paths.items()}
    if flypoints is None:
        flypoints = reachable_flypoints()
    closed = closed_story_gates()
    for flypoint in flypoints:
        budgets = {name: _budget(best.get(name), max_cost) for name in wanted}
        open_questions = [
            name
            for name, budget in budgets.items()
            if (budget is None or budget >= 0)
            and not (
                remember
                and (known := _distances_from_flypoints.get((flypoint.index, name, closed))) is not None
                and known.answers(budget)
            )
        ]
        steps: dict[Hashable, int | None] = {}
        if open_questions:
            limits = [budgets[name] for name in open_questions]
            limit = None if None in limits else max(limits)
            landing = PathNode(flypoint.map_key, *flypoint.coordinates, None)
            paths = yield from search_paths(
                landing, partial(_only, identify, set(open_questions)), len(open_questions), max_cost=limit
            )
            for name in open_questions:
                steps[name] = len(paths[name]) if name in paths else None
                if remember:
                    _distances_from_flypoints[flypoint.index, name, closed] = KnownDistance(steps[name], limit)
        for name, budget in budgets.items():
            if name not in steps and remember:
                known = _distances_from_flypoints.get((flypoint.index, name, closed))
                steps[name] = known.steps if known is not None else None
            if steps.get(name) is None or (budget is not None and steps[name] > budget):
                continue
            route = Route(flypoint, steps[name])
            if name not in best or route.cost < best[name].cost:
                best[name] = route
    return {name: route for name, route in best.items() if max_cost is None or route.cost <= max_cost}


def _only(
    identify: Callable[[PathNode], Iterable[Hashable]], names: set[Hashable], node: PathNode
) -> Iterable[Hashable]:
    return [name for name in identify(node) if name in names]


def _budget(best: Route | None, max_cost: int | None) -> int | None:
    """:return: How far a walk after a flight may be to beat what has been found so far. Negative if it can't."""
    if best is not None:
        return best.cost - FLY_COST_IN_STEPS - 1
    return None if max_cost is None else max_cost - FLY_COST_IN_STEPS


def search_route(
    is_destination: Callable[[PathNode], bool],
    destination_key: str | None = None,
    max_cost: int | None = None,
    start: PathNode | None = None,
    flypoints: list[Flypoint] | None = None,
) -> Generator[None, None, Route | None]:
    """
    :param destination_key: A name for the destination, so that walking distances from fly points are only worked out
                            once.
    :return: The cheapest route, or `None` if there is none within `max_cost`. See `search_routes()`.
    """
    name = destination_key if destination_key is not None else "destination"
    routes = yield from search_routes(
        lambda node: (name,) if is_destination(node) else (),
        (name,),
        max_cost=max_cost,
        start=start,
        flypoints=flypoints,
        remember=destination_key is not None,
    )
    return routes.get(name)


def plan_route(is_destination: Callable[[PathNode], bool], *args, **options) -> Route | None:
    """As `search_route()`, but the game stands still meanwhile."""
    return without_breaks(search_route(is_destination, *args, **options))


def fly_to(flypoint: Flypoint) -> Generator[None, None, bool]:
    """
    START → POKéMON → the Pokémon that knows Fly → FLY → the fly point on the map → A.

    :return: Whether the player arrived there. If not, any menus that were opened are closed again.
    """
    party_index = fly_user_index()
    if party_index is None:
        return False
    console.print(f"[cyan]Flying to {flypoint.name}.[/]")
    yield from wait_until_player_can_move()
    if (yield from _take_off(flypoint, party_index)):
        yield from wait_until_player_can_move()
        return True
    console.print(f"[yellow]Flying to {flypoint.name} did not work.[/]")
    yield from close_menus()
    return False


def open_party_member_menu(party_index: int) -> Generator[None, None, bool]:
    """START → POKéMON → a party member, in Crystal. Opens the menu with its field moves, STATS and SWITCH."""
    yield from tap_and_wait("Start", 20)
    if not (yield from select_menu_entry("POKéMON")):
        return False
    for _ in range(60):
        if find_text_on_screen("Choose a") is not None:
            break
        yield from wait_frames(5)
    yield from wait_frames(10)
    for _ in range(12):
        cursor = read_symbol("wMenuCursorY", size=1)[0] - 1
        if cursor == party_index:
            break
        yield from tap_and_wait("Down" if cursor < party_index else "Up", 6)
    yield from tap_and_wait("A", 10)
    for _ in range(60):
        if find_text_on_screen("SWITCH") is not None:
            return True
        yield
    return False


def swap_with_lead(index: int) -> Generator:
    """Swaps a party member with the first one, in Crystal. Doing it again restores the order."""
    if index == 0:
        return
    expected = get_party()[index].species
    if (yield from open_party_member_menu(index)) and (yield from select_menu_entry("SWITCH")):
        yield from wait_frames(20)
        for _ in range(12):
            if read_symbol("wMenuCursorY", size=1)[0] == 1:
                break
            yield from tap_and_wait("Up", 8)
        yield from tap_and_wait("A", 40)
    yield from close_menus()
    if get_party()[0].species != expected:
        raise BotModeError("Could not change the order of the party. Change it yourself, then start again.")


def select_field_move(move: str, party_index: int) -> Generator[None, None, bool]:
    """Select a field move from the party menu in Crystal."""
    if not (yield from open_party_member_menu(party_index)):
        return False
    # The submenu (FLY, STATS, SWITCH, ...) is drawn before it takes input, so select the move
    # until the submenu is gone.
    for _ in range(4):
        yield from wait_frames(20)
        if find_text_on_screen(move) is None:
            break
        yield from select_menu_entry(move, max_attempts=10)
    else:
        return False
    return True


def surf() -> Generator[None, None, bool]:
    user = next((m.index for m in get_party() if not m.is_egg and not m.has_fainted and 57 in m.moves), None)
    if user is None or not read_symbol("wJohtoBadges", size=1)[0] & (1 << 3):
        return False
    yield from wait_until_player_can_move()
    if not (yield from select_field_move("SURF", user)):
        yield from close_menus()
        return False
    for _ in range(600):
        if read_symbol("wPlayerState", size=1)[0] in (4, 8):
            yield from wait_until_player_can_move()
            return True
        yield from tap_and_wait("A", 5)
    return False


def _take_off(flypoint: Flypoint, party_index: int) -> Generator[None, None, bool]:
    """:return: Whether the player is on the fly point's map. If not, a menu may still be open."""
    try:
        if not (yield from select_field_move("FLY", party_index)):
            return False
        # The fly map: wait for it to show up, then step through the fly points.
        yield from wait_frames(60)
        for _ in range(2 * len(FLYPOINTS)):
            selected = read_symbol("wTownMapPlayerIconLandmark", size=1)[0]
            if selected == flypoint.index:
                break
            # Up goes to the next visited fly point, Down to the previous one.
            yield from tap_and_wait("Up" if selected < flypoint.index else "Down", 8)
        else:
            return False
        yield from tap_and_wait("A", 10)
        for _ in range(600):
            if get_current_position()[0] == flypoint.map_key:
                return True
            yield
        return False
    finally:
        context.emulator.reset_held_buttons()


def leave_building_for_flight(**navigation_options) -> Generator:
    """After a visit or purchase, walk out before planning the next flight."""
    if not can_fly_from_here() and fly_user_index() is not None:
        yield from navigate_to(
            lambda node: gen2_map_environment(node.map) in OUTDOOR_ENVIRONMENTS,
            "an outdoor tile to use Fly",
            avoid_encounters=True,
            **navigation_options,
        )


def travel_to(
    is_destination: Callable[[PathNode], bool],
    description: str,
    destination_key: str | None = None,
    **navigation_options,
) -> Generator:
    """
    Gets the player to a destination, flying first if that is quicker than walking all the way.

    :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
    """
    flypoints = reachable_flypoints()
    if len(flypoints) > 0:
        route = yield from over_frames(search_route(is_destination, destination_key, flypoints=flypoints))
        if route is not None and route.flypoint is not None:
            yield from fly_to(route.flypoint)
    yield from navigate_to(is_destination, description, avoid_encounters=True, **navigation_options)


def travel_to_location(map_key, coordinates, **navigation_options) -> Generator:
    yield from travel_to(
        lambda node: node.map == map_key and node.coordinates == coordinates,
        describe_location(map_key, coordinates),
        destination_key=f"location {map_key} {coordinates}",
        **navigation_options,
    )
