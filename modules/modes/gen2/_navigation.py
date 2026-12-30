"""
Walking the player to a place on the map for Gen 1 and Gen 2, e.g. to a Pokémon Center and back.

The route is planned with `modules.map_gb.find_path()` (from the ROM's map data) and then walked
step by step. Whenever something unexpected happens (a wild battle, an NPC in the way, a text
box, a warp that leads elsewhere than planned) the route is planned again from wherever the
player is at that point, so the walking code does not need to know about any of these.
"""

from collections import Counter
from typing import Callable, Generator

from modules.context import context
from modules.map_gb import (
    Coordinates,
    Direction,
    MapKey,
    NoPathFound,
    PathNode,
    PathStep,
    describe_location,
    get_current_position,
    get_gb_map,
    get_last_map_key,
    get_nurse_counter_tile,
    get_pc_tile,
    over_frames,
    search_path,
    without_breaks,
)
from modules.memory import GameState, get_game_state, read_symbol
from modules.modes._interface import BotModeError
from ._menus import is_text_prompt_visible
from ._progress import stuck_error
from ._util import (
    get_battle_mode,
    get_gen1_facing_direction,
    is_gen1_text_box_visible,
    is_phone_call_active,
    is_script_running,
    player_is_standing_still,
    wait_frames,
)

# How often the player may fail to take a step before giving up.
MAX_FAILED_STEPS = 12
# After a script has kept the player from the same tile this often, the way there counts as closed.
MAX_INTERRUPTIONS_PER_TILE = 3
# How long to wait for a text box or script to end before giving up.
MAX_WAITING_FRAMES = 3600
# How often to follow a person who is somewhere else once the player gets there.
MAX_WALKS_TO_OBJECT = 3
# Crystal's `wObjectStructs` (`constants/map_object_constants.asm`): the people on screen right now.
OBJECT_STRUCT_SIZE = 40
NUMBER_OF_OBJECT_STRUCTS = 13
OBJECT_MAP_OBJECT_INDEX = 0x01
OBJECT_MAP_X = 0x10
OBJECT_MAP_Y = 0x11
# Object coordinates count from 4 tiles outside of the map.
OBJECT_COORDINATE_OFFSET = 4


def player_can_move() -> bool:
    return (
        get_game_state() == GameState.OVERWORLD
        and get_battle_mode() == 0
        and not is_script_running()
        and player_is_standing_still()
        # A text box can still be open (waiting for a button press) after a script has ended.
        and not is_gen1_text_box_visible()
    )


def wait_until_player_can_move(frames_in_a_row: int = 3) -> Generator:
    """
    Waits until the player is in control in the overworld. Text boxes that come up in the
    meantime (e.g. a Pokémon fainting from poison, or a phone call in Crystal) are confirmed.
    """
    context.emulator.reset_held_buttons()
    ready_frames = 0
    waited = 0
    while ready_frames < frames_in_a_row:
        if player_can_move():
            ready_frames += 1
        else:
            ready_frames = 0
            if get_battle_mode() == 0 and waited % 10 == 9 and (is_text_prompt_visible() or is_gen1_text_box_visible()):
                context.emulator.press_button("B")
        waited += 1
        if waited > MAX_WAITING_FRAMES and get_battle_mode() == 0:
            raise stuck_error("waiting for the player to be able to move", "that has taken over a minute of game time")
        yield


def get_facing_direction() -> Direction:
    if context.rom.is_gen1:
        return Direction[get_gen1_facing_direction()]
    return {0x00: Direction.Down, 0x04: Direction.Up, 0x08: Direction.Left, 0x0C: Direction.Right}[
        read_symbol("wPlayerDirection", size=1)[0] & 0x0C
    ]


def face_direction(direction: Direction) -> Generator:
    """
    Turns the player without walking. This is meant for facing a counter, PC or NPC, i.e.
    something that blocks the way, so holding the direction cannot make the player move.
    """
    for _ in range(3):
        if get_facing_direction() is direction:
            break
        context.emulator.hold_button(direction.button)
        yield from wait_frames(4)
        context.emulator.reset_held_buttons()
        yield from wait_frames(4)
    context.emulator.reset_held_buttons()
    yield from wait_until_player_can_move()


def current_node() -> PathNode:
    map_key, (x, y) = get_current_position()
    return PathNode(map_key, x, y, get_last_map_key())


def _take_step(step: PathStep, wait: Callable[[], Generator] | None = None) -> Generator[None, None, bool]:
    """
    Holds the step's direction until the player has arrived at the step's destination (or
    something else happened.)

    :return: Whether the player arrived where the step was supposed to lead.
    """
    start = get_current_position()
    target = (step.to.map, step.to.coordinates)
    # A ledge jump goes two tiles, and the game reports the tile in between on the way.
    passing = None
    if not step.changes_map and start[0] == step.to.map:
        (start_x, start_y), (target_x, target_y) = start[1], step.to.coordinates
        if abs(target_x - start_x) + abs(target_y - start_y) == 2:
            passing = (step.to.map, ((start_x + target_x) // 2, (start_y + target_y) // 2))
    context.emulator.hold_button(step.direction.button)
    # Turning takes a few frames, a step 16 (Gen 1/2 walk at 1 pixel per frame), a ledge jump
    # twice that and a warp needs the screen to fade out and back in.
    timeout = 150 if step.changes_map else 60
    for frame in range(timeout):
        yield
        if get_battle_mode() != 0 or (is_script_running() and not step.changes_map):
            break
        position = get_current_position()
        if position == target:
            break
        if position != start and position != passing and not step.changes_map:
            # Walked somewhere else (e.g. slid on ice.)
            break
    context.emulator.reset_held_buttons()
    if step.changes_map:
        # Wait for the new map to finish loading (and for a scene that starts on entering it.)
        yield from (wait() if wait is not None else wait_until_player_can_move(frames_in_a_row=5))
    return get_current_position() == target


def navigate_to(
    is_destination: Callable[[PathNode], bool],
    description: str,
    avoid_encounters: bool = False,
    stop_condition: Callable[[], bool] | None = None,
    avoid_tiles: set[tuple[MapKey, int, int]] | None = None,
    while_interrupted: Callable[[], Generator] | None = None,
) -> Generator:
    """
    Walks the player to a tile for which `is_destination` returns True.

    :param description: Name of the destination for error messages.
    :param avoid_encounters: Prefer paths that do not go through grass (e.g. when the party is
                             weak and on its way to a Pokémon Center.)
    :param stop_condition: Stop walking when this returns True (checked after every step.)
    :param avoid_tiles: Tiles, as (map, x, y), that the path must not cross, e.g. ones that start
                        an event that should not happen yet.
    :param while_interrupted: Called when a text box, script or battle interrupts the walk, in place
                              of `wait_until_player_can_move()` (which answers every question with B.)
                              It should return once the player can move again. Also used to wait for
                              a new map to load, as entering one can start a scene.
    """
    wait = while_interrupted if while_interrupted is not None else wait_until_player_can_move
    avoid_tiles = avoid_tiles or set()
    blocked: set[tuple[MapKey, int, int]] = set()
    # Unlike people in the way, someone who sends the player back each time does not go away.
    closed: set[tuple[MapKey, int, int]] = set()
    interruptions: Counter[tuple[MapKey, int, int]] = Counter()
    failed_steps = 0
    yield from wait()
    while True:
        if stop_condition is not None and stop_condition():
            return
        start = current_node()
        try:
            path = yield from over_frames(
                search_path(
                    start, is_destination, blocked=blocked | closed | avoid_tiles, avoid_encounters=avoid_encounters
                )
            )
        except NoPathFound:
            if len(blocked) > 0:
                # Maybe an NPC was only in the way for a moment.
                blocked.clear()
                failed_steps += 1
                if failed_steps <= MAX_FAILED_STEPS:
                    yield from wait_frames(30)
                    continue
            raise BotModeError(
                f"Could not find a way from {describe_location(start.map, start.coordinates)} to {description}."
            )
        if len(path) == 0:
            return
        if get_battle_mode() != 0 or is_script_running():
            # A phone call can come in while the bot thinks.
            yield from wait()
            continue

        for step in path:
            arrived = yield from _take_step(step, while_interrupted)
            if get_battle_mode() != 0 or is_script_running():
                # A wild battle (handled by the battle listener) or a text box/script
                # interrupted the walk. Wait for it to end and plan the route again.
                was_battle = get_battle_mode() != 0
                yield from wait()
                if not was_battle and get_current_position() != (step.to.map, step.to.coordinates):
                    tile = (step.to.map, step.to.x, step.to.y)
                    interruptions[tile] += 1
                    if interruptions[tile] >= MAX_INTERRUPTIONS_PER_TILE:
                        closed.add(tile)
                break
            if not arrived:
                if get_current_position() == (start.map, start.coordinates) or not step.changes_map:
                    # Could not move in that direction: most likely an NPC is in the way.
                    failed_steps += 1
                    if failed_steps > MAX_FAILED_STEPS:
                        raise BotModeError(f"The player seems to be stuck on the way to {description}.")
                    if not step.changes_map:
                        blocked.add((step.to.map, step.to.x, step.to.y))
                    yield from wait_frames(10)
                break
            if stop_condition is not None and stop_condition():
                return
            # The map (and its objects) changed, so plan again from here.
            if step.changes_map:
                blocked.clear()
                break
            start = step.to


def navigate_to_location(map_key: MapKey, coordinates: Coordinates, **kwargs) -> Generator:
    yield from navigate_to(
        lambda node: node.map == map_key and node.coordinates == coordinates,
        describe_location(map_key, coordinates),
        **kwargs,
    )


def is_next_to(node: PathNode, map_key: MapKey, coordinates: Coordinates) -> bool:
    """:return: Whether `node` is one of the four tiles around `coordinates` on that map."""
    return node.map == map_key and abs(node.x - coordinates[0]) + abs(node.y - coordinates[1]) == 1


def direction_towards(start: Coordinates, target: Coordinates) -> Direction | None:
    """:return: The direction from `start` to a neighbouring tile `target`, or `None` if it is not next to it."""
    for direction in Direction:
        if (start[0] + direction.dx, start[1] + direction.dy) == target:
            return direction
    return None


def get_object_position(map_key: MapKey, coordinates: Coordinates) -> Coordinates:
    """
    :param coordinates: The position that the map's `object_event` gives a person.
    :return: Where that person is now. A trainer who walked up to the player stays there until the map is loaded
             again. People who are out of sight are where the map puts them.
    """
    if not context.rom.is_crystal or get_current_position()[0] != map_key:
        return coordinates
    positions = [(x, y) for x, y, _ in get_gb_map(map_key).objects]
    if coordinates not in positions:
        return coordinates
    # The player is the first of the map's objects.
    object_index = positions.index(coordinates) + 1
    structs = read_symbol("wObjectStructs", size=OBJECT_STRUCT_SIZE * NUMBER_OF_OBJECT_STRUCTS)
    for start in range(OBJECT_STRUCT_SIZE, len(structs), OBJECT_STRUCT_SIZE):
        if structs[start] != 0 and structs[start + OBJECT_MAP_OBJECT_INDEX] == object_index:
            return (
                structs[start + OBJECT_MAP_X] - OBJECT_COORDINATE_OFFSET,
                structs[start + OBJECT_MAP_Y] - OBJECT_COORDINATE_OFFSET,
            )
    return coordinates


def talk_to_object(map_key: MapKey, coordinates: Coordinates, description: str, **navigation_options) -> Generator:
    """
    Walks to a tile next to a person standing at `coordinates` (an `object_event`'s position, as in
    `GbMap.objects`), faces them and presses A until they start talking. What they say is left to
    the caller.

    :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
    """
    direction = None
    for _ in range(MAX_WALKS_TO_OBJECT):
        # On the way there, a trainer may see the player and walk up to them.
        current_coordinates = get_object_position(map_key, coordinates)
        yield from navigate_to(
            lambda node, target=current_coordinates: is_next_to(node, map_key, target),
            description,
            avoid_encounters=True,
            **navigation_options,
        )
        _, position = get_current_position()
        direction = direction_towards(position, get_object_position(map_key, coordinates))
        if direction is not None:
            break
    if direction is None:
        raise BotModeError(f"Could not get next to {description}.")
    yield from face_direction(direction)
    yield from start_talking(description)


def start_talking(description: str) -> Generator:
    """
    Presses A until the person (or object) the player faces starts talking, i.e. a script runs.
    The overworld does not read the joypad on every frame, so a single press can go unnoticed.
    A phone call that comes in first is waited out, then A is pressed again.
    """
    for _ in range(3):
        for frame in range(60):
            if frame % 3 == 0:
                context.emulator.press_button("A")
            yield
            if is_script_running():
                break
        else:
            raise BotModeError(f"{description} did not react when talked to.")
        if not is_phone_call_active():
            return
        yield from wait_until_player_can_move()
    raise BotModeError(f"Phone calls kept coming in while trying to talk to {description}.")


def find_pokemon_center_destination(node: PathNode) -> bool:
    try:
        gb_map = get_gb_map(node.map)
    except Exception:
        return False
    return gb_map.is_pokemon_center and get_nurse_counter_tile(gb_map) == node.coordinates


def find_pc_destination(node: PathNode) -> bool:
    try:
        gb_map = get_gb_map(node.map)
    except Exception:
        return False
    if not gb_map.is_pokemon_center:
        return False
    pc = get_pc_tile(gb_map)
    return pc is not None and pc[0] == node.coordinates


def search_path_length(
    is_destination: Callable[[PathNode], bool],
    avoid_encounters: bool = False,
    start: PathNode | None = None,
    max_cost: int | None = None,
) -> Generator[None, None, int | None]:
    """
    :param start: Where to start (default: where the player is.)
    :param max_cost: Treat places that are further away than this as unreachable.
    :return: How many steps it takes to reach a destination, or `None` if it cannot be reached.
    """
    try:
        path = yield from search_path(
            start if start is not None else current_node(),
            is_destination,
            avoid_encounters=avoid_encounters,
            max_cost=max_cost,
        )
    except NoPathFound:
        return None
    return len(path)


def path_length_to(is_destination: Callable[[PathNode], bool], **options) -> int | None:
    """As `search_path_length()`, but the game stands still meanwhile."""
    return without_breaks(search_path_length(is_destination, **options))


def assert_pokemon_center_is_reachable() -> Generator:
    """Raises a `BotModeError` if there is no Pokémon Center that the player can walk to."""
    start = current_node()
    try:
        yield from over_frames(search_path(start, find_pokemon_center_destination))
    except NoPathFound:
        raise BotModeError(
            f"Could not find a Pokémon Center that can be reached on foot from "
            f"{describe_location(start.map, start.coordinates)}."
        )
