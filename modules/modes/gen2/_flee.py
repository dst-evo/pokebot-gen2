"""
Running away from wild battles in Gen 1 and Gen 2.

An attempt can fail, and then the opponent attacks. If the Pokémon in battle faints that way, the game asks whether to
send out the next one (see `faint_action` in `battle.yml`) and insists on it if the player can't get away either.
"""

from typing import Generator

from modules.context import context
from modules.pokemon_gen2 import get_wild_opponent
from ._battle import _continue_to_battle_menu, active_mon_is_trapped, handle_after_battle, use_any_move
from ._menus import get_cursor_positions
from ._progress import battle_with_deadline, stuck_error
from ._util import get_battle_menu_cursor, get_battle_mode, press_and_wait, wait_frames

# The chance to escape grows with each attempt and is certain after nine at most.
MAX_ATTEMPTS = 40


def run_away_from_wild_battle() -> Generator:
    """
    Selects RUN in the battle menu until the battle is over. Text boxes ('Wild X appeared!',
    'Got away safely!', 'Can't escape!') are confirmed by pressing B.
    """
    yield from battle_with_deadline(_run_away(), "running away from a wild Pokémon")


def _run_away() -> Generator:
    context.emulator.reset_held_buttons()
    attempts = 0
    has_attacked = False
    while get_battle_mode() != 0:
        cursor = get_battle_menu_cursor()
        if cursor is None:
            # Everything that needs more than a B to go on has a cursor.
            if not get_cursor_positions():
                yield from press_and_wait("B", 1)
            elif not (yield from _continue_to_battle_menu()):
                context.set_manual_mode()
                return
        elif active_mon_is_trapped():
            # The game refuses without using up the turn, so only the battle itself can end this.
            if get_wild_opponent().is_shiny:
                context.message = "The Pokémon in battle is trapped by a shiny one, which the bot does not attack."
                context.set_manual_mode()
                return
            has_attacked = True
            yield from use_any_move()
        elif cursor == "RUN":
            attempts += 1
            if attempts > MAX_ATTEMPTS:
                raise stuck_error("running away from a wild Pokémon", "the game does not allow it")
            yield from press_and_wait("A", 4)
        elif cursor in ("FIGHT", "PKMN", "BALL", "BAIT"):
            yield from press_and_wait("Down", 2)
        else:
            yield from press_and_wait("Right", 2)
    if has_attacked:
        yield from handle_after_battle()
    else:
        yield from wait_frames(1)
