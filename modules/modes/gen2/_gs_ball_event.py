"""
The GS Ball event in Crystal, from the Pokémon Center in Goldenrod City to the shrine in Ilex Forest.

Every step looks at the game's own event flags, so the event can be continued from any point. Once Kurt has
seen that the forest is restless, people block the way to the shrine from Goldenrod City, so the only way in
is from Azalea Town, through a tree that needs Cut.
"""

from typing import Generator

from modules.clock_gen2 import get_game_time
from modules.context import context
from modules.map_gb import (
    Coordinates,
    Direction,
    MapKey,
    NoPathFound,
    find_path,
    get_current_map_key,
    get_current_position,
)
from modules.memory import get_event_flag, read_symbol
from modules.modes._interface import BotModeError
from ._fly import MOVE_CUT, fly_user_index, leave_building_for_flight, plan_route, travel_to_location
from ._gs_ball_glitch import CENTER_2F
from ._menus import answer_yes_no, is_text_prompt_visible, is_yes_no_menu_visible
from ._navigation import (
    current_node,
    face_direction,
    navigate_to_location,
    path_length_to,
    start_talking,
    talk_to_object,
    wait_until_player_can_move,
)
from ._party import get_party
from ._save import save_game
from ._util import press_and_wait, wait_frames

GOLDENROD_CENTER = (11, 20)
AZALEA_TOWN = (8, 7)
KURTS_HOUSE = (8, 4)
ILEX_FOREST = (3, 52)

# Both doormats of the Pokémon Center start the scene, this is the left one.
CENTER_DOORMAT = (3, 7)
CENTER_INSIDE = (3, 5)
KURT = (3, 2)
# Where the player stands after leaving Kurt's house, and where Kurt gives the GS Ball back.
OUTSIDE_KURTS_HOUSE = (9, 6)
NORTH_OF_TREE = (8, 24)
SOUTH_OF_TREE = (8, 26)
IN_FRONT_OF_SHRINE = (8, 23)
# She stands in the only way to the shrine from Goldenrod City while the forest is restless.
LASS_IN_THE_WAY = (ILEX_FOREST, 3, 24)

GS_BALL = 0x73
HIVE_BADGE_BIT = 1
KURT_IS_BUSY_BIT = 0
MAX_TALKS = 6
MAX_WALK_ATTEMPTS = 5

GOT_BALL = "EVENT_GOT_GS_BALL_FROM_GOLDENROD_POKEMON_CENTER"
KURT_HAS_BALL = "EVENT_GAVE_GS_BALL_TO_KURT"
FOREST_IS_RESTLESS = "EVENT_FOREST_IS_RESTLESS"


def has_gs_ball() -> bool:
    count = min(read_symbol("wNumKeyItems", size=1)[0], 25)
    return GS_BALL in read_symbol("wKeyItems", size=25)[:count]


def can_cut() -> bool:
    has_badge = read_symbol("wJohtoBadges", size=1)[0] & (1 << HIVE_BADGE_BIT)
    return bool(has_badge) and any(not mon.is_egg and MOVE_CUT in mon.moves for mon in get_party())


def kurt_is_busy() -> bool:
    return bool(read_symbol("wDailyFlags1", size=1)[0] & (1 << KURT_IS_BUSY_BIT))


def _can_walk_to(map_key: MapKey, coordinates: Coordinates) -> bool:
    return path_length_to(lambda node: (node.map, node.coordinates) == (map_key, coordinates)) is not None


def _turn(direction: Direction) -> Generator:
    # Right after a wild battle the screen still fades in, and the game ignores all buttons for a moment.
    yield from wait_until_player_can_move(frames_in_a_row=60)
    yield from face_direction(direction)


def _cut_through_tree(start: Coordinates, direction: Direction, end: Coordinates) -> Generator:
    yield from travel_to_location(ILEX_FOREST, start)
    yield from _turn(direction)
    yield from start_talking("The tree in Ilex Forest")
    for _ in range(600):
        if is_yes_no_menu_visible():
            yield from answer_yes_no(True)
            break
        if is_text_prompt_visible():
            yield from press_and_wait("A", 3)
        yield
    else:
        raise BotModeError("Could not use Cut on the tree in Ilex Forest.")
    yield from wait_frames(30)
    yield from wait_until_player_can_move(frames_in_a_row=10)
    # The path finder reads the map from the ROM, where the tree is still standing.
    # A wild battle can start on the way, which releases the button.
    for _ in range(MAX_WALK_ATTEMPTS):
        context.emulator.hold_button(direction.button)
        for _ in range(120):
            if get_current_position() == (ILEX_FOREST, end):
                break
            yield
        context.emulator.reset_held_buttons()
        yield from wait_until_player_can_move(frames_in_a_row=60)
        if get_current_position() == (ILEX_FOREST, end):
            return
    raise BotModeError("Could not walk past the tree in Ilex Forest.")


def _go_to(map_key: MapKey, coordinates: Coordinates) -> Generator:
    """Flies or walks to a place, and cuts the tree in Ilex Forest if that is the only way."""
    if get_current_map_key() == CENTER_2F:
        yield from leave_upper_floor()
    if not _can_walk_to(map_key, coordinates):
        if fly_user_index() is not None:
            yield from leave_building_for_flight()
        if plan_route(lambda node: (node.map, node.coordinates) == (map_key, coordinates)) is None:
            if _can_walk_to(ILEX_FOREST, NORTH_OF_TREE):
                yield from _cut_through_tree(NORTH_OF_TREE, Direction.Down, SOUTH_OF_TREE)
            elif _can_walk_to(ILEX_FOREST, SOUTH_OF_TREE):
                yield from _cut_through_tree(SOUTH_OF_TREE, Direction.Up, NORTH_OF_TREE)
    yield from travel_to_location(map_key, coordinates)


def leave_upper_floor() -> Generator:
    """The stairs lead back to the Pokémon Center the player came from, which the ROM's map data can't tell."""
    yield from navigate_to_location(CENTER_2F, (0, 6))
    context.emulator.hold_button("Down")
    for _ in range(200):
        if get_current_map_key() != CENTER_2F:
            break
        yield
    context.emulator.reset_held_buttons()
    yield from wait_until_player_can_move(frames_in_a_row=10)
    if get_current_map_key() == CENTER_2F:
        raise BotModeError("Could not leave the upper floor of the Pokémon Center.")


def go_to_goldenrod_center() -> Generator:
    yield from _go_to(GOLDENROD_CENTER, CENTER_INSIDE)


def _save(after: str) -> Generator:
    if not (yield from save_game()):
        raise BotModeError(f"Could not save the game after {after}. Save it in Manual, then start again.")


def receive_gs_ball() -> Generator:
    yield from go_to_goldenrod_center()
    yield from navigate_to_location(GOLDENROD_CENTER, CENTER_DOORMAT)
    yield from wait_until_player_can_move(frames_in_a_row=30)
    if not has_gs_ball():
        raise BotModeError("Nobody handed over the GS Ball in the Goldenrod City Pokémon Center.")
    yield from _save("receiving the GS Ball")


def _talk_to_kurt() -> Generator:
    if get_current_map_key() == KURTS_HOUSE:
        # Where Kurt stands is only decided when the player walks in.
        yield from navigate_to_location(AZALEA_TOWN, OUTSIDE_KURTS_HOUSE)
    yield from _go_to(AZALEA_TOWN, OUTSIDE_KURTS_HOUSE)
    yield from talk_to_object(KURTS_HOUSE, KURT, "Kurt")
    yield from wait_until_player_can_move(frames_in_a_row=60)


def check_slowpoke_well() -> None:
    if not get_event_flag("EVENT_CLEARED_SLOWPOKE_WELL"):
        raise BotModeError("Kurt only helps after Team Rocket has left Slowpoke Well. Do that first, then start again.")


def give_gs_ball_to_kurt() -> Generator:
    check_slowpoke_well()
    for _ in range(MAX_TALKS):
        # He can be busy with Apricorns, and hands over finished balls before he looks at the GS Ball.
        yield from wait_for_kurt()
        yield from _talk_to_kurt()
        if get_event_flag(KURT_HAS_BALL):
            yield from _save("giving Kurt the GS Ball")
            return
    raise BotModeError("Kurt did not take the GS Ball. Talk to him in Manual, there may be no space for his balls.")


def wait_for_kurt() -> Generator:
    """Waits until the game's clock has passed midnight."""
    context.bot_mode_instance.is_waiting = True
    while kurt_is_busy():
        if context.config.clock.gen2_time_of_day != "real":
            raise BotModeError(
                "Kurt needs until tomorrow, but the game's clock is stopped. "
                "Set gen2_time_of_day to real, then start this mode again."
            )
        hours, minutes = get_game_time()
        remaining = 24 * 60 - hours * 60 - minutes
        context.message = (
            f"Waiting for Kurt until midnight in the game (about {remaining // 60}h {remaining % 60:02d}m)."
        )
        yield from wait_until_player_can_move()
        yield from wait_frames(60)
    context.bot_mode_instance.is_waiting = False
    context.message = ""


def hear_about_restless_forest() -> Generator:
    yield from wait_for_kurt()
    yield from _talk_to_kurt()
    if not get_event_flag(FOREST_IS_RESTLESS):
        raise BotModeError("Kurt did not say anything about Ilex Forest. Talk to him in Manual, then start again.")


def take_gs_ball_back() -> Generator:
    """Kurt waits outside his house and gives the ball back."""
    yield from _go_to(AZALEA_TOWN, OUTSIDE_KURTS_HOUSE)
    yield from wait_until_player_can_move(frames_in_a_row=60)
    if not has_gs_ball():
        raise BotModeError("Kurt did not give the GS Ball back. Walk up to his house in Manual, then start again.")
    yield from _save("getting the GS Ball back")


def _can_reach_shrine() -> bool:
    try:
        find_path(
            current_node(),
            lambda node: (node.map, node.coordinates) == (ILEX_FOREST, IN_FRONT_OF_SHRINE),
            blocked={LASS_IN_THE_WAY},
        )
    except NoPathFound:
        return False
    return True


def go_to_shrine() -> Generator:
    """Walks up to the shrine and saves in front of it."""
    if not _can_reach_shrine():
        if fly_user_index() is not None:
            yield from leave_building_for_flight()
        yield from _cut_through_tree(SOUTH_OF_TREE, Direction.Up, NORTH_OF_TREE)
    yield from navigate_to_location(ILEX_FOREST, IN_FRONT_OF_SHRINE, avoid_tiles={LASS_IN_THE_WAY})
    yield from _turn(Direction.Up)
    yield from _save("walking to the shrine")


def continue_gs_ball_event() -> Generator[None, None, bool]:
    """
    Plays the next part of the event.

    :return: Whether the player now stands at the shrine with the GS Ball, with the game saved.
    """
    if get_event_flag(FOREST_IS_RESTLESS):
        if has_gs_ball():
            yield from go_to_shrine()
            return True
        yield from take_gs_ball_back()
    elif get_event_flag(KURT_HAS_BALL):
        yield from hear_about_restless_forest()
    elif has_gs_ball():
        yield from give_gs_ball_to_kurt()
    else:
        raise BotModeError("The GS Ball of this save is already used up, and the game hands it out only once.")
    return False
