"""
Catching wild Pokémon in Gen 1 and Gen 2.

The bot throws the best Poké Ball it has (Ultra, then Great, then Poké Ball, then the Gen 2
Apricorn balls) until the Pokémon is caught. It never throws a Master Ball. Before each throw
it can use False Swipe and non-damaging status moves under the limits in _weaken.

Questions on the way are answered: 'Give a nickname?' with NO, and if the Pokémon in battle
faints, the next one that can still battle is sent out. The bot switches to manual mode if it
runs out of balls, if no Pokémon is left to send out, or if the opponent gets away. Only an
ordinary roamer or Safari encounter may get away without stopping the bot, since fleeing is what roamers do.
"""

from typing import Callable, Generator

from modules.battle_state import BattleOutcome
from modules.console import console
from modules.context import context
from modules.memory import read_symbol
from ._battle import (
    _choose_party_member,
    _get_current_battle_mon_index,
    _is_party_menu_visible,
    _select_battle_menu_option,
    active_mon_has_fainted,
)
from ._weaken import Attempts, weaken
from ._menus import answer_yes_no, find_text_on_screen, is_yes_no_menu_visible, select_menu_entry
from ._party import get_party
from ._storage import get_current_box_count, get_party_count, has_space_for_pokemon
from ._util import get_battle_menu_cursor, get_battle_mode, get_tilemap, press_and_wait, tap_and_wait, wait_frames

# Item IDs, best ball first. (`constants/item_constants.asm` in pokered / pokecrystal.)
GEN1_BALLS = {0x02: "Ultra Ball", 0x03: "Great Ball", 0x04: "Poké Ball"}
GEN2_BALLS = {
    0x02: "Ultra Ball",
    0x04: "Great Ball",
    0x05: "Poké Ball",
    0x9D: "Heavy Ball",
    0x9F: "Level Ball",
    0xA0: "Lure Ball",
    0xA1: "Fast Ball",
    0xA4: "Friend Ball",
    0xA5: "Moon Ball",
    0xA6: "Love Ball",
}
MASTER_BALL = 0x01
# Gen 2 only, it is 0x04 in Gen 1.
POKE_BALL = 0x05

# Gen 2's pack has a pocket for balls (`BALL_POCKET` in pokecrystal.)
GEN2_BALL_POCKET = 1

# A battle takes this many turns at most before the bot gives up (and leaves it to you.)
MAX_THROWS = 100


class CatchFailed(Exception):
    pass


def _read_item_list(count_symbol: str, list_symbol: str, capacity: int) -> list[tuple[int, int]]:
    count = min(read_symbol(count_symbol, size=1)[0], capacity)
    data = read_symbol(list_symbol, size=capacity * 2)
    return [(data[index * 2], data[index * 2 + 1]) for index in range(count)]


def get_balls() -> list[tuple[int, int, int]]:
    """:return: (position in the list, item ID, quantity) of every ball that can be thrown, best first."""
    if context.rom.is_gen1:
        items, preference = _read_item_list("wNumBagItems", "wBagItems", 20), GEN1_BALLS
    else:
        items, preference = _read_item_list("wNumBalls", "wBalls", 12), GEN2_BALLS
    order = list(preference)
    balls = [
        (position, item, quantity)
        for position, (item, quantity) in enumerate(items)
        if item in preference and quantity > 0
    ]
    return sorted(balls, key=lambda ball: order.index(ball[1]))


def ball_name(item: int) -> str:
    return (GEN1_BALLS if context.rom.is_gen1 else GEN2_BALLS).get(item, f"item {item}")


def has_ball() -> bool:
    return len(get_balls()) > 0


def _list_position() -> int:
    """:return: Which entry of the open item list the cursor is on."""
    if context.rom.is_gen1:
        return read_symbol("wCurrentMenuItem", size=1)[0] + read_symbol("wListScrollOffset", size=1)[0]
    # The pocket's own cursor variables are only updated when the pack is closed.
    return read_symbol("wMenuCursorY", size=1)[0] - 1 + read_symbol("wMenuScrollPosition", size=1)[0]


def _is_item_list_open() -> bool:
    if get_battle_menu_cursor() is not None:
        return False
    # A full pocket scrolls CANCEL off screen. Crystal draws the pack's header as
    # twenty consecutive graphics tiles, so searching for its text cannot find it.
    if context.rom.is_crystal and get_tilemap()[0] == bytes(range(0x28, 0x3C)):
        return True
    return find_text_on_screen("CANCEL") is not None


def _throw_ball(list_position: int) -> Generator[None, None, bool]:
    """Opens the pack (ITEM in Gen 1), selects the ball at `list_position` and throws it."""
    return (yield from select_pack_item(list_position, GEN2_BALL_POCKET, in_battle=True))


def select_pack_item(list_position: int, pocket: int, *, in_battle: bool) -> Generator[None, None, bool]:
    """Open the pack and select an entry by its absolute list position."""
    if not in_battle:
        yield from tap_and_wait("Start", 20)
        if not (yield from select_menu_entry("ITEM" if context.rom.is_gen1 else "PACK")):
            return False
    for _ in range(5):
        # A press can go unnoticed right after the menu appears, so this is tried again.
        if in_battle and get_battle_menu_cursor() is not None:
            yield from _select_battle_menu_option("PACK")
        for _ in range(20):
            if _is_item_list_open():
                break
            yield from wait_frames(4)
        if _is_item_list_open():
            break
    else:
        return False
    # The list reads no buttons while it is still being drawn.
    yield from wait_frames(15)

    if not context.rom.is_gen1:
        # The pack opens in the pocket that was used last.
        for _ in range(8):
            if read_symbol("wCurPocket", size=1)[0] == pocket:
                break
            yield from tap_and_wait("Right", 10)
        else:
            return False
        yield from wait_frames(10)

    for _ in range(40):
        current = _list_position()
        if current == list_position:
            break
        yield from tap_and_wait("Down" if current < list_position else "Up", 6)
    else:
        return False

    for _ in range(5):
        yield from tap_and_wait("A", 15)
        if context.rom.is_gen1 and not in_battle:
            if find_text_on_screen("TOSS") is not None:
                return (yield from select_menu_entry("USE"))
        elif context.rom.is_gen1:
            # Gen 1 uses the item right away, which closes the list.
            if not _is_item_list_open():
                return True
        elif find_text_on_screen("USE") is not None:
            # Gen 2 asks USE / QUIT.
            return (yield from select_menu_entry("USE"))
    return False


def _send_out_next() -> Generator[None, None, bool]:
    current = _get_current_battle_mon_index()
    for mon in get_party():
        if mon.index != current and not mon.is_egg and not mon.has_fainted:
            return (yield from _choose_party_member(mon.index))
    return False


def stop_if_storage_is_full() -> None:
    """Switches to manual mode if the next shiny could not be caught, unless the mode changes the box itself."""
    if (
        context.bot_mode == "Manual"
        or has_space_for_pokemon()
        or getattr(context.bot_mode_instance, "handles_full_box", False)
    ):
        return
    context.message = (
        "The party and the current PC box are full, so the next shiny could not be caught. "
        "Switch to a box with space and start the bot again."
    )
    console.print(f"[yellow]{context.message}[/]")
    context.set_manual_mode()


def catch_wild_battle(
    *, may_flee: bool = False, max_balls: int | None = None, on_give_up: Callable[[], None] | None = None
) -> Generator:
    """
    Throws balls until the wild Pokémon in battle is caught, then continues with the bot mode.

    :param may_flee: Whether to go on with the bot mode, too, if the Pokémon flees.
    :param max_balls: For a Pokémon that is not worth more: after this many balls, run away and go on.
    :param on_give_up: Called before running away because of `max_balls`.
    """
    context.emulator.reset_held_buttons()
    caught_before = get_party_count() + get_current_box_count()
    species = None
    try:
        from modules.pokemon_gen2 import get_wild_opponent

        species = get_wild_opponent().species_name_for_stats
    except Exception:
        pass
    name = species or "the Pokémon"

    safari = False
    attempts = Attempts()
    throws = 0
    balls_before_throw = None
    throws_that_did_nothing = 0
    while get_battle_mode() != 0:
        cursor = get_battle_menu_cursor()
        if cursor is not None:
            safari = safari or cursor in ("BALL", "BAIT", "ROCK")
            balls_left = read_symbol("wNumSafariBalls", size=1)[0] if safari else sum(ball[2] for ball in get_balls())
            if balls_before_throw is not None and balls_left >= balls_before_throw:
                # Back in the battle menu, but no ball was used.
                throws -= 1
                throws_that_did_nothing += 1
                if throws_that_did_nothing >= 3:
                    yield from _stop(f"Could not throw a ball at {name}, catch it yourself.")
                    return
            balls_before_throw = None
            if not has_space_for_pokemon():
                yield from _stop(f"The party and the PC box are full, so {name} can't be caught. Catch it yourself.")
                return
            if safari:
                # BALL is the top-left Safari command. Never enter the pack or weaken.
                if not balls_left or throws >= 30:
                    yield from _stop("Could not confirm another Safari Ball. Check the battle in Manual.")
                    return
                if not (yield from _select_battle_menu_option("BALL")):
                    yield from _stop("Could not select BALL in the Safari Zone.")
                    return
                throws += 1
                balls_before_throw = balls_left
                continue
            balls = get_balls()
            if max_balls is not None:
                # Better balls are kept for the Pokémon that the hunt is for.
                balls = [ball for ball in balls if ball[1] == POKE_BALL]
            if not balls and max_balls is None:
                yield from _stop(f"Out of Poké Balls, catch {name} yourself.")
                return
            if max_balls is not None and (not balls or throws >= max_balls):
                from ._listeners import run_away_from_wild_battle

                console.print(f"[yellow]Still not caught after {throws} balls, leaving {name} alone.[/]")
                if on_give_up is not None:
                    on_give_up()
                yield from run_away_from_wild_battle()
                return
            if throws >= MAX_THROWS:
                yield from _stop(f"Still not caught after {throws} balls, catch {name} yourself.")
                return
            if context.config.battle.weaken_before_catching and not may_flee:
                result = yield from weaken(attempts, level_only=all(item == 0x9F for _, item, _ in balls))
                if result is False:
                    yield from _stop(f"Could not confirm a safe move or switch. Catch {name} yourself.")
                    return
                if result:
                    continue
            balls_before_throw = balls_left
            position, item, quantity = balls[0]
            throws += 1
            console.print(f"[cyan]Throwing {_article(ball_name(item))} at {name} ({quantity} left before this one.)[/]")
            context.message = f"Catching {name}: throwing {_article(ball_name(item))} (ball {throws})."
            if not (yield from _throw_ball(position)):
                yield from _stop(f"Could not throw a ball at {name}, catch it yourself.")
                return
            continue

        if is_yes_no_menu_visible():
            if find_text_on_screen("Use next") is not None:
                # Answering NO would try to run away.
                yield from answer_yes_no(True)
            else:
                # 'Give a nickname to X?'
                yield from answer_yes_no(False)
            continue

        if _is_party_menu_visible():
            if not active_mon_has_fainted():
                # The game refused an optional switch and went back to the list. Trying again would never end.
                yield from press_and_wait("B", 10)
                continue
            if not (yield from _send_out_next()):
                yield from _stop(f"No Pokémon left that can battle, catch {name} yourself.")
                return
            continue

        if _is_item_list_open():
            # Left over from a throw that went wrong.
            yield from press_and_wait("B", 10)
            continue

        # Texts: the throw, 'Gotcha!', the Pokédex entry, 'sent to BILL's PC', ...
        yield from press_and_wait("B", 3)

    if get_party_count() + get_current_box_count() > caught_before:
        context.message = f"Caught {name} after {throws} ball{'s' if throws != 1 else ''}!"
        console.print(f"[bold green]{context.message}[/]")
        yield from _after_catch()
    elif safari or (may_flee and _opponent_fled()):
        context.message = f"{name} fled. Going on with {context.bot_mode}."
        console.print(context.message, style="yellow", markup=False)
        yield from wait_frames(1)
    else:
        yield from _stop(f"{name} got away.")


def _opponent_fled() -> bool:
    from ._listeners import get_last_battle_outcome

    # The game records an opponent that flees as a draw. A lost battle must still stop the bot.
    return get_last_battle_outcome(ran_away=False) is BattleOutcome.Draw


def _after_catch() -> Generator:
    from ._battle import handle_after_battle

    yield from handle_after_battle()
    if context.config.battle.save_after_catching and not (yield from _save_after_catch()):
        return
    # The battle listener leaves this check to the catch, so that the save above comes first.
    stop_if_storage_is_full()


def _save_after_catch() -> Generator[None, None, bool]:
    """:return: Whether the game was saved. If not, the bot has stopped in manual mode."""
    from ._save import save_game

    saved = False
    try:
        saved = yield from save_game()
    except Exception as error:
        console.print(f"Save attempt failed. {error}", markup=False)
    if saved:
        context.bot_mode_instance.on_game_saved()
        return True
    context.emulator.reset_held_buttons()
    message = "Pokémon caught, but the in-game save is unconfirmed. Save manually before continuing."
    try:
        context.emulator.create_save_state("CatchRecovery")
        message += " A CatchRecovery state is in the states folder."
    except Exception as error:
        message += f" The recovery state also failed. Keep the game open. {error}"
    yield from _stop(message)
    return False


def _stop(message: str) -> Generator:
    context.message = message
    console.print(message, style="yellow", markup=False)
    context.set_manual_mode()
    yield from wait_frames(1)


def _article(name: str) -> str:
    return f"{'an' if name[0] in 'AEIOU' else 'a'} {name}"
