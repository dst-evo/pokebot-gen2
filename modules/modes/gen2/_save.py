"""Saving the game from the start menu (Gen 1 and Gen 2), for `save_after_catching` in battle.yml."""

from typing import Generator

from modules.console import console
from modules.context import context
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    select_menu_entry,
)
from ._navigation import player_can_move
from ._util import press_and_wait, tap_and_wait, wait_frames

# 'PLAYER saved the game.' (both generations; the line can break after 'saved'.)
SAVED_TEXT = "saved"


def save_game() -> Generator[None, None, bool]:
    """
    Opens the start menu, selects SAVE and answers YES to 'Would you like to save the game?' (and
    to overwriting the save file, if the game asks.) Returns once the player can move again.

    :return: Whether the game was saved.
    """
    context.emulator.reset_held_buttons()
    for _ in range(600):
        if player_can_move():
            break
        yield
    else:
        return False

    yield from tap_and_wait("Start", 20)
    if not (yield from select_menu_entry("SAVE")):
        yield from close_menus()
        return False

    saved = False
    for _ in range(1500):
        if find_text_on_screen(SAVED_TEXT) is not None:
            saved = True
            break
        if is_yes_no_menu_visible():
            yield from answer_yes_no(True)
            continue
        if is_text_prompt_visible():
            # Crystal asks 'There is already a save file. Is it OK to overwrite?' when saving a game
            # that was loaded from the save file, and that text needs a button press to scroll.
            yield from press_and_wait("A", 3)
            continue
        yield
    yield from close_menus()
    if saved:
        console.print("[cyan]Saved the game.[/]")
    else:
        console.print("[yellow]Could not save the game.[/]")
    return saved


def close_menus() -> Generator:
    """Presses B until the player can move (closes the start menu and anything opened from it.)"""
    for _ in range(40):
        if player_can_move():
            return
        yield from press_and_wait("B", 10)
    yield from wait_frames(1)
