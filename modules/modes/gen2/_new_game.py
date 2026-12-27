"""
Getting through the screens of a new game of Pokémon Crystal: the main menu, the gender question,
setting the clock, the naming screen and the dialogue of the story's scripted events.

`play_through_script()` is the centre of it. It is used whenever the game is not waiting for the
player to walk: it confirms texts, answers YES/NO questions (see `answer_for_question()`), types
names and sets the clock, until the player can move again.
"""

import datetime
from typing import Callable, Generator

from modules.console import console
from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    get_cursor_row_for_column,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    screen_text_contains,
    select_menu_entry,
)
from ._mart import is_mart_menu_visible
from ._navigation import player_can_move
from ._util import get_battle_mode, press_and_wait, tap_and_wait, wait_frames

# Crystal's naming screen (`NameInputUpper`/`NameInputLower` in pokecrystal's
# `data/text/name_input_chars.asm`): 9 columns and 4 rows of characters, with 'lower/UPPER', 'DEL'
# and 'END' in a 5th row. Spaces are blank squares that can be typed, too.
NAMING_SCREEN_ROWS = {
    "upper": ["ABCDEFGHI", "JKLMNOPQR", "STUVWXYZ ", "-?!/.,   "],
    "lower": ["abcdefghi", "jklmnopqr", "stuvwxyz ", "×():;[]"],
}
NAMING_SCREEN_COLUMNS = 9
# `wNamingScreenType` (`NAME_*` in `constants/menu_constants.asm`)
NAME_MON = 0
NAME_PLAYER = 1
NAME_RIVAL = 2
# Offsets of the cursor's column and row in its sprite animation struct (`SPRITEANIMSTRUCT_VAR1`
# and `SPRITEANIMSTRUCT_VAR2` in `constants/sprite_anim_constants.asm`.)
CURSOR_COLUMN_OFFSET = 0x0C
CURSOR_ROW_OFFSET = 0x0D

# How long `play_through_script()` waits for something to happen before it gives up.
MAX_FRAMES_WITHOUT_PROGRESS = 60 * 60 * 2


def get_naming_screen_position(character: str, letter_case: str | None = None) -> tuple[str, int, int]:
    """
    :param character: A character to type.
    :param letter_case: The case the keyboard is in. A space can be typed in both, so it is typed in
                        this one if given.
    :return: The keyboard ('upper' or 'lower') and the (column, row) the character is in.
    """
    cases = ["upper", "lower"]
    if letter_case in cases:
        cases.remove(letter_case)
        cases.insert(0, letter_case)
    for case in cases:
        for row_index, row in enumerate(NAMING_SCREEN_ROWS[case]):
            column = row.find(character)
            if column != -1:
                return case, column, row_index
    raise BotModeError(f"The character '{character}' cannot be typed on the naming screen.")


def get_cursor_steps(current: int, target: int, size: int) -> tuple[int, int]:
    """
    :return: How many steps forwards (positive) or backwards (negative) lead from `current` to
             `target` on a menu that wraps around after `size` entries, and how many there are.
    """
    forward = (target - current) % size
    backward = size - forward
    return (forward, forward) if forward <= backward else (-backward, backward)


def is_naming_screen_visible() -> bool:
    # The keyboard's last row: 'lower  DEL   END' (or 'UPPER ...')
    return find_text_on_screen("DEL", from_row=10) is not None and find_text_on_screen("END", from_row=10) is not None


def _get_naming_screen_cursor() -> tuple[int, int]:
    pointer = int.from_bytes(read_symbol("wNamingScreenCursorObjectPointer", size=2), "little")
    data = context.emulator.read_bytes(pointer + CURSOR_COLUMN_OFFSET, 2)
    return data[0], data[1]


def _get_naming_screen_letter_case() -> str:
    return "lower" if read_symbol("wNamingScreenLetterCase", size=1)[0] & 1 else "upper"


def _get_typed_length() -> int:
    return read_symbol("wNamingScreenCurNameLength", size=1)[0]


def _press_until(button: str, condition: Callable[[], bool], attempts: int = 5) -> Generator[None, None, bool]:
    """Presses a button (and waits a bit) until `condition` is true."""
    for _ in range(attempts):
        yield from tap_and_wait(button, 6, hold_frames=2)
        for _ in range(10):
            if condition():
                return True
            yield
    return False


def type_name_on_naming_screen(name: str) -> Generator:
    """
    Types a name on the naming screen by moving the cursor across the keyboard, the way a player
    would, then selects END.
    """
    console.print(f"[cyan]Typing the name '{name}'.[/]")
    # Start from an empty name (e.g. after the bot was restarted on this screen.)
    for _ in range(20):
        if _get_typed_length() == 0:
            break
        yield from _press_until("B", lambda length=_get_typed_length(): _get_typed_length() < length)

    for index, character in enumerate(name):
        case, target_column, target_row = get_naming_screen_position(character, _get_naming_screen_letter_case())
        if case != _get_naming_screen_letter_case():
            if not (yield from _press_until("Select", lambda: _get_naming_screen_letter_case() == case)):
                raise BotModeError("Could not switch between upper and lower case on the naming screen.")

        column, row = _get_naming_screen_cursor()
        if row > 3:
            # The bottom row (lower/DEL/END) has only 3 entries; go back to the letters first.
            yield from _press_until("Up", lambda: _get_naming_screen_cursor()[1] <= 3)
            column, row = _get_naming_screen_cursor()

        steps, count = get_cursor_steps(column, target_column, NAMING_SCREEN_COLUMNS)
        for _ in range(count):
            before = _get_naming_screen_cursor()
            yield from _press_until("Right" if steps > 0 else "Left", lambda: _get_naming_screen_cursor() != before)
        for _ in range(abs(target_row - row)):
            before = _get_naming_screen_cursor()
            yield from _press_until("Down" if target_row > row else "Up", lambda: _get_naming_screen_cursor() != before)

        if _get_naming_screen_cursor() != (target_column, target_row):
            # Let the next attempt start over from wherever the cursor ended up.
            raise BotModeError(f"Could not move the naming screen's cursor to '{character}'.")
        if not (yield from _press_until("A", lambda length=index + 1: _get_typed_length() >= length)):
            raise BotModeError(f"Could not type '{character}' on the naming screen.")

    # START moves the cursor to END.
    yield from _press_until("Start", lambda: _get_naming_screen_cursor()[1] == 4)
    for _ in range(10):
        if not is_naming_screen_visible():
            break
        yield from tap_and_wait("A", 20, hold_frames=2)


def get_name_to_type() -> str | None:
    """:return: The name to type on the current naming screen (`None` keeps the default name.)"""
    naming_screen_type = read_symbol("wNamingScreenType", size=1)[0]
    if naming_screen_type == NAME_PLAYER:
        return context.config.new_game.player_name
    if naming_screen_type == NAME_RIVAL:
        return context.config.new_game.rival_name
    return None


def answer_for_question() -> bool:
    """
    :return: The answer to the YES/NO question on screen. Everything is answered with YES (the
             questions of the story have to be, e.g. Prof. Elm keeps asking until he gets a YES),
             except these.
    """
    if screen_text_contains("nickname"):
        return False
    if screen_text_contains("Daylight", "Saving Time"):
        return context.config.new_game.daylight_saving_time
    # A purchase that was under way when the bot was restarted: '1 POKé BALL(S) will be ¥200.'
    if screen_text_contains("will be") and screen_text_contains("¥"):
        return False
    # The catching tutorial on Route 29: 'Would you like me to show you how to catch #MON?'
    if screen_text_contains("catch"):
        return False
    return True


def _adjust_value(symbol: str, target: int, size: int, increase_button: str = "Up") -> Generator[None, None, bool]:
    """
    Moves a number on screen (an hour, minute or day of the week set with Up/Down) to `target`.

    :return: Whether it shows `target` now.
    """
    decrease_button = "Down" if increase_button == "Up" else "Up"
    for _ in range(size):
        value = read_symbol(symbol, size=1)[0]
        if value == target:
            return True
        steps, _ = get_cursor_steps(value, target, size)
        yield from _press_until(
            increase_button if steps > 0 else decrease_button,
            lambda before=value: read_symbol(symbol, size=1)[0] != before,
            attempts=3,
        )
    return read_symbol(symbol, size=1)[0] == target


def handle_clock_screens() -> Generator[None, None, bool]:
    """
    Sets the game's clock to this computer's time when the game asks for it: the hour and minutes
    (Prof. Oak, at the start) and the day of the week (Mom, when she hands over the Pokégear.)

    :return: Whether one of these screens was handled.
    """
    now = datetime.datetime.now()
    if screen_text_contains("What time is it"):
        target, symbol, size = now.hour, "wInitHourBuffer", 24
    elif screen_text_contains("How many minutes"):
        target, symbol, size = now.minute, "wInitMinuteBuffer", 60
    elif screen_text_contains("What day is it"):
        # Sunday is 0 in the game (`SUNDAY` in `constants/wram_constants.asm`), Monday in Python.
        target, symbol, size = (now.weekday() + 1) % 7, "wTempDayOfWeek", 7
    else:
        return False

    # The question is printed before the number can be changed; give the game a moment.
    yield from wait_frames(15)
    yield from _adjust_value(symbol, target, size)
    yield from tap_and_wait("A", 20, hold_frames=2)
    return True


def handle_screen() -> Generator[None, None, bool]:
    """
    Does whatever the screen asks for, once: confirm a text, answer a question, choose from a menu,
    type a name, set the clock.

    :return: Whether there was anything to do.
    """
    if is_naming_screen_visible():
        name = get_name_to_type()
        if name is None:
            # A Pokémon's nickname (which is not given): END keeps the default name.
            yield from _press_until("Start", lambda: _get_naming_screen_cursor()[1] == 4)
            yield from tap_and_wait("A", 20, hold_frames=2)
        else:
            yield from type_name_on_naming_screen(name)
        return True

    if (yield from handle_clock_screens()):
        return True

    if is_yes_no_menu_visible():
        yield from answer_yes_no(answer_for_question())
        return True

    if is_mart_menu_visible():
        # Only after a restart in the middle of a purchase. The bot starts it again from the counter.
        yield from press_and_wait("B", 6)
        return True

    # 'Are you a boy? Or are you a girl?'
    boy, girl = find_text_on_screen("Boy"), find_text_on_screen("Girl")
    if boy is not None and girl is not None and get_cursor_row_for_column(boy[0]) is not None:
        yield from select_menu_entry("Boy" if context.config.new_game.player_gender == "boy" else "Girl")
        return True

    # The list of names Prof. Oak suggests ('NEW NAME', 'CHRIS', ...)
    new_name = find_text_on_screen("NEW NAME")
    if new_name is not None and get_cursor_row_for_column(new_name[0]) is not None:
        yield from select_menu_entry("NEW NAME")
        return True

    if is_text_prompt_visible():
        yield from press_and_wait("A", 3)
        return True

    return False


def play_through_script(frames_in_a_row: int = 5) -> Generator:
    """
    Goes through whatever keeps the player from moving (texts, questions, scripted scenes and the
    menus of a new game) until the player can move again. Battles are left to the battle listener.
    """
    context.emulator.reset_held_buttons()
    ready_frames = 0
    idle_frames = 0
    for _ in range(MAX_FRAMES_WITHOUT_PROGRESS):
        if get_battle_mode() != 0:
            # The battle listener fights or flees (its handler runs instead of this one.)
            ready_frames = 0
            idle_frames = 0
            context.emulator.reset_held_buttons()
            yield
            continue

        if player_can_move():
            ready_frames += 1
            if ready_frames >= frames_in_a_row:
                return
            yield
            continue
        ready_frames = 0

        if (yield from handle_screen()):
            idle_frames = 0
            continue

        idle_frames += 1
        if idle_frames % 120 == 0:
            # Some texts wait for a button without showing the '▼' (or a script waits for one.)
            yield from press_and_wait("A", 3)
            continue
        yield
    raise BotModeError("The game has not let the player move for two minutes.")
