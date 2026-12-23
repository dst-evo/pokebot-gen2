"""
Looking at a party Pokémon's stats screen (Gen 2), the way a player finds out whether a gift
Pokémon is shiny.

A gift Pokémon (a starter, Eevee from Bill, Shuckle, ...) does not sparkle when it is received:
the only place the game shows that it is shiny is the "⁂" icon in the top right corner of its
stats screen (`StatsScreen_PlaceShinyIcon` in pokecrystal's `engine/pokemon/stats_screen.asm`).
So rather than resetting as soon as the DVs in memory say that it is not shiny, the soft reset
modes play on like a player would: decline the nickname, let the person finish talking, open
START → POKéMON → the new Pokémon → STATS, and look.

Gen 1 has no shiny Pokémon (and nothing on screen tells), so this is Gen 2 only.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.game import decode_string, encode_string
from modules.memory import read_symbol
from ._menus import find_text_on_screen, select_menu_entry
from ._navigation import player_can_move
from ._soft_reset import mash_button
from ._util import get_battle_mode, get_tilemap, tap_and_wait, wait_frames

# "⁂" (pokecrystal's `charmap.asm`), drawn at `hlcoord 19, 0` for a shiny Pokémon.
TILE_SHINY_ICON = 0x3F
SHINY_ICON_POSITION = (19, 0)

# How long the game may keep the player from moving after the gift (the nickname question and
# whatever the person giving it away still has to say.)
MAX_FRAMES_UNTIL_PLAYER_CAN_MOVE = 60 * 60
# How long each menu may take to show up.
MAX_FRAMES_PER_MENU = 120
# How often to press A on STATS, and how long the submenu may take to close after each press.
STATS_ATTEMPTS = 5
FRAMES_UNTIL_SUBMENU_CLOSES = 20
# The screen stays blank this long after the name is in the tilemap, while the picture is loaded.
FRAMES_UNTIL_STATS_SCREEN_IS_VISIBLE = 30
# How long the bot then keeps looking at the stats screen, like a player taking it in.
FRAMES_TO_LOOK_AT_STATS_SCREEN = 30


def is_shiny_icon_visible() -> bool:
    column, row = SHINY_ICON_POSITION
    return get_tilemap()[row][column] == TILE_SHINY_ICON


def is_stats_screen_of(nickname: str) -> bool:
    """
    :return: Whether the stats screen of a Pokémon with this nickname is on screen. Its name is in the
             upper half (`hlcoord 8, 2`), right of its picture, where the party menu has nothing.
    """
    if find_text_on_screen("Choose a") is not None or find_text_on_screen("STATS") is not None:
        return False
    encoded = encode_string(nickname, ignore_errors=True).rstrip(b"\x50")
    if len(encoded) == 0:
        return False
    return any(row.find(encoded, 5) != -1 for row in get_tilemap()[0:7])


def _party_nickname(party_index: int) -> str:
    return decode_string(read_symbol("wPartyMonNicknames", offset=party_index * 11, size=11))


def _wait_until(condition, frames: int) -> Generator[None, None, bool]:
    for _ in range(frames):
        if condition():
            return True
        yield
    return condition()


def wait_until_player_can_move_after_gift() -> Generator[None, None, bool]:
    """
    Presses B through the rest of the gift's script: it answers NO to 'Give a nickname to ...?' and
    confirms the texts that follow, until the player can move.

    :return: Whether the player can move (`False` if a battle started or it took too long.)
    """
    ready_frames = 0
    for frame in range(MAX_FRAMES_UNTIL_PLAYER_CAN_MOVE):
        if get_battle_mode() != 0:
            context.emulator.reset_held_buttons()
            return False
        if player_can_move():
            ready_frames += 1
            if ready_frames >= 10:
                context.emulator.reset_held_buttons()
                return True
        else:
            ready_frames = 0
            mash_button("B", frame)
        yield
    context.emulator.reset_held_buttons()
    return False


def _select_stats(nickname: str) -> Generator[None, None, bool]:
    """
    Selects STATS in the party menu's submenu. The submenu shows its cursor a few frames before it
    reads the buttons, so a press can go unnoticed; as long as the submenu is open, A is pressed again.

    :return: Whether the stats screen opened.
    """
    for _ in range(STATS_ATTEMPTS):
        if not (yield from select_menu_entry("STATS")):
            return False
        yield from _wait_until(lambda: find_text_on_screen("STATS") is None, FRAMES_UNTIL_SUBMENU_CLOSES)
        if find_text_on_screen("STATS") is None:
            return (yield from _wait_until(lambda: is_stats_screen_of(nickname), MAX_FRAMES_PER_MENU))
    return False


def look_at_stats_screen(party_index: int) -> Generator[None, None, bool | None]:
    """
    Finishes the gift's script, then opens the stats screen of a party Pokémon and looks at it. The
    stats screen is left open.

    :param party_index: The Pokémon's position in the party (0-5).
    :return: Whether the shiny icon is shown, or `None` if the stats screen could not be opened.
    """
    context.message = "Looking at the new Pokémon's stats screen..."
    try:
        if not (yield from wait_until_player_can_move_after_gift()):
            return None
        yield from wait_frames(10)

        # START → POKéMON
        for _ in range(3):
            yield from tap_and_wait("Start", 5)
            if (yield from _wait_until(lambda: find_text_on_screen("POKéMON") is not None, 30)):
                break
        if not (yield from select_menu_entry("POKéMON")):
            return None
        if not (yield from _wait_until(lambda: find_text_on_screen("Choose a") is not None, MAX_FRAMES_PER_MENU)):
            return None
        yield from wait_frames(10)

        # The party menu's cursor (`wMenuCursorY`, counted from 1) onto the new Pokémon.
        for _ in range(12):
            cursor = read_symbol("wMenuCursorY", size=1)[0] - 1
            if cursor == party_index:
                break
            yield from tap_and_wait("Down" if cursor < party_index else "Up", 6)
        else:
            return None

        yield from tap_and_wait("A", 10)
        if not (yield from _select_stats(_party_nickname(party_index))):
            return None
        # Let the picture and the rest of the page be drawn, and take a look.
        yield from wait_frames(FRAMES_UNTIL_STATS_SCREEN_IS_VISIBLE + FRAMES_TO_LOOK_AT_STATS_SCREEN)
        return is_shiny_icon_visible()
    finally:
        context.emulator.reset_held_buttons()
        context.message = ""


def check_gift_on_stats_screen(party_index: int, is_shiny_in_memory: bool) -> Generator[None, None, bool | None]:
    """
    `look_at_stats_screen()`, and a warning if what it shows is not what the DVs say.

    :return: What the stats screen showed, or `None` if it could not be opened.
    """
    shown_as_shiny = yield from look_at_stats_screen(party_index)
    if shown_as_shiny is None:
        console.print("[yellow]Could not open the stats screen; the DVs in memory decide whether it is shiny.[/]")
    elif shown_as_shiny != is_shiny_in_memory:
        console.print(
            f"[yellow]The stats screen {'shows' if shown_as_shiny else 'does not show'} the shiny icon, but the "
            f"DVs say the Pokémon is {'' if is_shiny_in_memory else 'not '}shiny. The DVs decide.[/]"
        )
    return shown_as_shiny
