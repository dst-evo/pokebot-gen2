"""
The Pokégear's phone card in Pokémon Crystal: calling a contact and deleting one.

START → POKéGEAR opens on the clock card; Left/Right switch cards (`wPokegearCard`.) On the phone
card the contacts are listed in `wPhoneList` order, `wPokegearPhoneScrollPosition` +
`wPokegearPhoneCursorPosition` is the selected entry, and A opens CALL/DELETE/CANCEL (Mom and Elm
only get CALL/CANCEL.) See pokecrystal's `engine/pokegear/pokegear.asm`.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.memory import read_symbol
from ._menus import answer_yes_no, is_yes_no_menu_visible, screen_text_contains, select_menu_entry
from ._navigation import player_can_move, wait_until_player_can_move
from ._save import close_menus
from ._util import get_battle_mode, tap_and_wait, wait_frames

CONTACT_LIST_SIZE = 10
POKEGEAR_OBTAINED_BIT = 7
POKEGEAR_PHONE_CARD_BIT = 2
POKEGEARCARD_PHONE = 2
# 'Whom do you want to call?', shown on the phone card when it waits for a contact to be chosen.
PHONE_CARD_PROMPT = "call?"


def read_phone_list() -> list[int]:
    """:return: The phone IDs of the registered contacts, in the order the phone card lists them."""
    return [phone_id for phone_id in read_symbol("wPhoneList", size=CONTACT_LIST_SIZE) if phone_id != 0]


def has_phone() -> bool:
    flags = read_symbol("wPokegearFlags", size=1)[0]
    return bool(flags & (1 << POKEGEAR_OBTAINED_BIT)) and bool(flags & (1 << POKEGEAR_PHONE_CARD_BIT))


def _selected_contact_index() -> int:
    scroll = read_symbol("wPokegearPhoneScrollPosition", size=1)[0]
    cursor = read_symbol("wPokegearPhoneCursorPosition", size=1)[0]
    return scroll + cursor


def _open_phone_card() -> Generator[None, None, bool]:
    """Opens the Pokégear on the phone card, waiting for 'Whom do you want to call?'."""
    yield from wait_until_player_can_move()
    yield from tap_and_wait("Start", 20)
    # The start menu draws POKéGEAR with the "PO" and "Ké" tiles, so only "GEAR" can be found.
    if not (yield from select_menu_entry("GEAR")):
        yield from close_menus()
        return False
    for _ in range(40):
        yield from wait_frames(10)
        card = read_symbol("wPokegearCard", size=1)[0]
        if card == POKEGEARCARD_PHONE:
            if screen_text_contains(PHONE_CARD_PROMPT):
                return True
            continue
        yield from tap_and_wait("Right" if card < POKEGEARCARD_PHONE else "Left", 10)
    yield from close_menus()
    return False


def _select_contact(phone_id: int, option: str) -> Generator[None, None, bool]:
    """Moves the phone card's cursor to a contact and picks CALL or DELETE in its submenu."""
    contacts = list(read_symbol("wPhoneList", size=CONTACT_LIST_SIZE))
    if phone_id not in contacts:
        return False
    target = contacts.index(phone_id)
    for _ in range(2 * CONTACT_LIST_SIZE):
        current = _selected_contact_index()
        if current == target:
            break
        yield from tap_and_wait("Down" if current < target else "Up", 8)
    else:
        return False
    yield from tap_and_wait("A", 15)
    return (yield from select_menu_entry(option, max_attempts=10))


def _leave_pokegear() -> Generator:
    """Presses B through the call's texts and out of the Pokégear until the player can move."""
    for _ in range(120):
        if player_can_move():
            break
        if is_yes_no_menu_visible():
            yield from answer_yes_no(False)
            continue
        yield from tap_and_wait("B", 10)
    yield from wait_until_player_can_move()


def call_contact(phone_id: int, name: str) -> Generator[None, None, bool]:
    """
    Calls a contact from the Pokégear and hangs up again.

    :return: Whether the phone card could be opened and the call was made. What the call led to has
             to be read from the game's flags.
    """
    console.print(f"[cyan]Calling {name}.[/]")
    if not (yield from _open_phone_card()):
        console.print("[yellow]Could not open the Pokégear's phone card.[/]")
        return False
    called = yield from _select_contact(phone_id, "CALL")
    yield from _leave_pokegear()
    if not called:
        console.print(f"[yellow]Could not call {name}.[/]")
    return called


def delete_contact(phone_id: int, name: str) -> Generator[None, None, bool]:
    """:return: Whether the contact is gone from the phone list."""
    console.print(f"[cyan]Deleting {name}'s number to make room in the phone.[/]")
    if not (yield from _open_phone_card()):
        console.print("[yellow]Could not open the Pokégear's phone card.[/]")
        return False
    if (yield from _select_contact(phone_id, "DELETE")):
        # 'Delete this stored phone number?'
        # The YES/NO box shows up before it takes input, so answer until it is gone.
        answered = False
        for _ in range(60):
            if is_yes_no_menu_visible():
                yield from wait_frames(10)
                yield from answer_yes_no(True)
                answered = True
            elif answered:
                break
            yield from wait_frames(5)
    yield from _leave_pokegear()
    deleted = phone_id not in read_phone_list()
    if not deleted:
        console.print(f"[yellow]Could not delete {name}'s number.[/]")
    return deleted


def answer_yes_while_talking() -> Generator:
    """
    Used in place of `wait_until_player_can_move()` while a trainer talks: it answers YES to
    'Do you want my number?' (`wait_until_player_can_move()` would answer NO with B.)
    """
    context.emulator.reset_held_buttons()
    ready = 0
    for _ in range(3600):
        if player_can_move():
            ready += 1
            if ready >= 3:
                return
            yield
            continue
        ready = 0
        if get_battle_mode() != 0:
            # A battle is left to the battle listener.
            yield
            continue
        if is_yes_no_menu_visible():
            yield from answer_yes_no(True)
            continue
        yield from tap_and_wait("B", 10)
