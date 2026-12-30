"""
Reading and operating Game Boy menus from the background tilemap.

Gen 1 and Gen 2 menus (the start menu, YES/NO boxes, the PC menus, the battle move list) are
all drawn as text into `wTilemap`, with a "▶" tile in front of the selected entry. Rather than
reading each menu's own cursor variable (which differ between menus and generations), these
helpers find the entry's text on screen and move the cursor until the "▶" is next to it.
"""

from typing import Generator

from modules.context import context
from modules.game import encode_string
from modules.memory import read_symbol
from ._util import (
    SCREEN_HEIGHT_TILES,
    TILE_CURSOR,
    TILE_TEXT_PROMPT,
    get_tilemap,
    press_and_wait,
    tap_and_wait,
    wait_frames,
)

# The inactive menu cursor ("▷", shown next to the entry a sub-menu was opened from.)
TILE_CURSOR_INACTIVE = 0xEC


def find_text_on_screen(text: str, from_row: int = 0) -> tuple[int, int] | None:
    """:return: (column, row) of the first occurrence of a single-line text, or `None`."""
    encoded = encode_string(text).rstrip(b"\x50")
    for row_index, row in enumerate(get_tilemap()):
        if row_index < from_row:
            continue
        column = row.find(encoded)
        if column != -1:
            return column, row_index
    return None


def get_cursor_positions() -> list[tuple[int, int]]:
    """:return: (column, row) of every active menu cursor ("▶") on screen."""
    return [
        (column, row_index)
        for row_index, row in enumerate(get_tilemap())
        for column, tile in enumerate(row)
        if tile == TILE_CURSOR
    ]


def get_cursor_row_for_column(text_column: int) -> int | None:
    """
    :param text_column: Column at which the menu entries start.
    :return: The row of the cursor that belongs to a menu whose entries start at that column.
    """
    candidates = [(column, row) for column, row in get_cursor_positions() if column < text_column]
    if len(candidates) == 0:
        return None
    return max(candidates, key=lambda position: position[0])[1]


def get_list_position() -> int:
    """:return: Which entry of the open scrolling list the cursor is on, counting from 0."""
    if context.rom.is_gen1:
        return read_symbol("wCurrentMenuItem", size=1)[0] + read_symbol("wListScrollOffset", size=1)[0]
    # The pack's own cursor variables are only updated when it is closed.
    return read_symbol("wMenuCursorY", size=1)[0] - 1 + read_symbol("wMenuScrollPosition", size=1)[0]


def is_yes_no_menu_visible() -> bool:
    yes = find_text_on_screen("YES")
    no = find_text_on_screen("NO")
    if yes is None or no is None or yes[0] != no[0] or no[1] <= yes[1]:
        return False
    return get_cursor_row_for_column(yes[0]) in (yes[1], no[1])


def is_text_prompt_visible() -> bool:
    """:return: Whether a text box waits for a button press (the "▼" at its bottom right.)"""
    tilemap = get_tilemap()
    return any(tile == TILE_TEXT_PROMPT for row in tilemap[12:SCREEN_HEIGHT_TILES] for tile in row[17:20])


def screen_text_contains(*texts: str, from_row: int = 0) -> bool:
    return any(find_text_on_screen(text, from_row) is not None for text in texts)


def select_menu_entry(text: str, max_attempts: int = 30) -> Generator[None, None, bool]:
    """
    Moves the cursor of a vertical menu to the entry that starts with `text` and selects it.

    :return: Whether the entry was found and selected.
    """
    for _ in range(max_attempts):
        position = find_text_on_screen(text)
        if position is None:
            yield from wait_frames(5)
            continue
        cursor_row = get_cursor_row_for_column(position[0])
        if cursor_row is None:
            yield from wait_frames(5)
            continue
        if cursor_row == position[1]:
            yield from tap_and_wait("A", 10)
            return True
        yield from tap_and_wait("Down" if cursor_row < position[1] else "Up", 6)
    return False


def answer_yes_no(answer: bool) -> Generator:
    yield from select_menu_entry("YES" if answer else "NO")


def move_cursor_to_row(target_row: int, text_column: int, max_attempts: int = 30) -> Generator[None, None, bool]:
    """Moves a vertical menu's cursor to a row (without selecting the entry.)"""
    for _ in range(max_attempts):
        cursor_row = get_cursor_row_for_column(text_column)
        if cursor_row is None:
            yield from wait_frames(5)
            continue
        if cursor_row == target_row:
            return True
        yield from tap_and_wait("Down" if cursor_row < target_row else "Up", 6)
    return False


def advance_text() -> Generator:
    """Confirms a text box with B, which (unlike A) never accepts a YES/NO question."""
    context.emulator.reset_held_buttons()
    yield from press_and_wait("B", 3)
