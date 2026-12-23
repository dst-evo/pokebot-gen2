"""Renaming PC boxes in Pokémon Crystal by typing on the game's own naming screen."""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from ._menus import find_text_on_screen, select_menu_entry
from ._pokecenter import _leave_pc, _switch_box_gen2, _wait_for_any_text, open_storage_system
from ._storage import get_current_box_number, get_number_of_boxes
from ._util import tap_and_wait, wait_frames

NAME_SIZE = 9  # `BOX_NAME_LENGTH`: up to 8 characters and the terminator.
TERMINATOR = 0x50
KEYBOARD_COLUMNS = 9
KEYBOARD_ROWS = 6  # Five rows of characters, then UPPER/lower, DEL and END.
MAX_NAMING_ATTEMPTS = 3

# `BoxNameInputUpper` and `BoxNameInputLower` in pokecrystal's `data/text/name_input_chars.asm`.
UPPER_KEYS = (
    bytes(range(0x80, 0x89)),  # A-I
    bytes(range(0x89, 0x92)),  # J-R
    bytes(range(0x92, 0x9A)) + b"\x7f",  # S-Z, space
    b"\xf1\x9a\x9b\x9c\x9d\x9e\x9f\xe1\xe2",  # × ( ) : ; [ ] PK MN
    b"\xe3\xe6\xe7\xef\xf5\xf3\xe8\xf4\xe9",  # - ? ! ♂ ♀ / . , &
)
LOWER_KEYS = (
    bytes(range(0xA0, 0xA9)),  # a-i
    bytes(range(0xA9, 0xB2)),  # j-r
    bytes(range(0xB2, 0xBA)) + b"\x7f",  # s-z, space
    b"\xea\xd0\xd1\xd2\xd3\xd4\xd5\xd6\xf6",  # é 'd 'l 'm 'r 's 't 'v 0
    bytes(range(0xF7, 0x100)),  # 1-9
)


def trim_name(data: bytes) -> bytes:
    """:return: The name without its terminator and whatever is left of a longer name behind it."""
    end = data.find(TERMINATOR)
    return bytes(data if end == -1 else data[:end])


def read_box_name(box: int) -> bytes:
    return trim_name(read_symbol("wBoxNames", offset=(box - 1) * NAME_SIZE, size=NAME_SIZE))


def find_key(tile: int, lowercase: bool) -> tuple[bool, int, int] | None:
    """:return: (lowercase page, column, row) of a character, on the current page if it is on both."""
    for page in (lowercase, not lowercase):
        for row, keys in enumerate(LOWER_KEYS if page else UPPER_KEYS):
            if tile in keys:
                return page, keys.index(tile), row
    return None


def can_type(name: bytes) -> bool:
    return 0 < len(name) < NAME_SIZE and all(find_key(tile, False) is not None for tile in name)


def shortest_turn(current: int, target: int, size: int, back: str, forward: str) -> str:
    """:return: The button that gets from `current` to `target` faster on an axis that wraps around."""
    return forward if (target - current) % size <= size // 2 else back


def _is_lowercase() -> bool:
    return read_symbol("wNamingScreenLetterCase", size=1)[0] != 0


def _name_length() -> int:
    return read_symbol("wNamingScreenCurNameLength", size=1)[0]


def _keyboard_cursor() -> tuple[int, int]:
    pointer = int.from_bytes(read_symbol("wNamingScreenCursorObjectPointer", size=2), "little")
    # VAR1 and VAR2 of the cursor's sprite animation.
    column, row = context.emulator.read_bytes(pointer + 12, 2)
    return column, row


def _type_character(tile: int) -> Generator:
    key = find_key(tile, _is_lowercase())
    if key is None:
        raise BotModeError("A PC box name has a character that the keyboard does not have.")
    lowercase, column, row = key
    if _is_lowercase() != lowercase:
        yield from tap_and_wait("Select", 12)
    for _ in range(40):
        current_column, current_row = _keyboard_cursor()
        if (current_column, current_row) == (column, row):
            break
        if current_row != row:
            button = shortest_turn(current_row, row, KEYBOARD_ROWS, "Up", "Down")
        else:
            button = shortest_turn(current_column, column, KEYBOARD_COLUMNS, "Left", "Right")
        yield from tap_and_wait(button, 4)
    length = _name_length()
    for _ in range(5):
        yield from tap_and_wait("A", 9)
        if _name_length() > length:
            return
    raise BotModeError("The keyboard for the PC box name did not react.")


def _box_under_cursor() -> int:
    return read_symbol("wMenuCursorY", size=1)[0] + read_symbol("wMenuScrollPosition", size=1)[0]


def _open_box_list() -> Generator:
    if not (yield from _wait_for_any_text("CHANGE BOX")):
        raise BotModeError("Could not open the Pokémon storage system.")
    if not (yield from select_menu_entry("CHANGE BOX")):
        raise BotModeError("The PC's box list did not open.")
    yield from wait_frames(60)


def _choose_box(box: int) -> Generator:
    """
    Opens the SWITCH / NAME / PRINT / QUIT menu of a box. Unlike `_choose_box_in_list()`, this also
    works while none of the visible boxes has BOX in its name.
    """
    for _ in range(4 * get_number_of_boxes()):
        current = _box_under_cursor()
        if current == box:
            break
        yield from tap_and_wait("Down" if current < box else "Up", 15)
    else:
        raise BotModeError(f"Could not select box {box} in the PC.")
    yield from tap_and_wait("A", 20)
    if not (yield from _wait_for_any_text("SWITCH")):
        raise BotModeError("The box menu did not open.")


def is_keyboard_open() -> bool:
    return find_text_on_screen("DEL") is not None and find_text_on_screen("END") is not None


def leave_keyboard() -> Generator:
    """Closes a keyboard that was left open halfway through a name. The game keeps the old name of the box."""
    if not is_keyboard_open():
        return
    for _ in range(NAME_SIZE):
        yield from tap_and_wait("B", 9)
    # START jumps to END.
    yield from tap_and_wait("Start", 15)
    yield from tap_and_wait("A", 60)


def _rename_box(box: int, name: bytes) -> Generator:
    yield from _choose_box(box)
    if not (yield from select_menu_entry("NAME")):
        raise BotModeError(f"Could not rename box {box}.")
    for _ in range(300):
        if is_keyboard_open():
            break
        yield
    else:
        raise BotModeError("The keyboard for the PC box name did not open.")
    yield from wait_frames(30)
    for tile in name:
        yield from _type_character(tile)
    # START jumps to END.
    yield from tap_and_wait("Start", 15)
    yield from tap_and_wait("A", 60)


def rename_boxes(names: dict[int, bytes]) -> Generator:
    """Gives boxes new names at the PC the player faces. Boxes that already have theirs are skipped."""
    for _ in range(MAX_NAMING_ATTEMPTS):
        wrong = {box: name for box, name in names.items() if read_box_name(box) != name}
        if not wrong:
            return
        yield from open_storage_system()
        yield from _open_box_list()
        for number, (box, name) in enumerate(wrong.items(), start=1):
            context.message = f"Naming PC boxes ({number}/{len(wrong)})."
            yield from _rename_box(box, name)
        context.message = ""
        yield from _leave_pc()
    if any(read_box_name(box) != name for box, name in names.items()):
        raise BotModeError("Could not type the names of the PC boxes.")


def switch_to_box(box: int) -> Generator:
    """Makes a box the active one at the PC the player faces, whatever it is called. This saves the game."""
    if get_current_box_number() == box:
        return
    yield from open_storage_system()
    yield from _open_box_list()
    yield from _choose_box(box)
    yield from _switch_box_gen2(box)
    yield from _leave_pc()
    if get_current_box_number() != box:
        raise BotModeError(f"Could not switch the PC to box {box}.")
    console.print(f"[cyan]Switched to box {box} (the game has been saved.)[/]")
