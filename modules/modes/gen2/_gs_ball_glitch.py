"""
Switches on the GS Ball event in Crystal with nothing but button presses, so it also works on a Game Boy.

The event only ever ran in Japan, but the English games still contain it. It waits for one byte in the
save (`sGSBallFlag`). The bot sets that byte with the "0x1500" text glitch:

1. The names of PC boxes 1 to 11 spell a small program that writes the byte, and the name of the active
   box spells a jump to it.
2. Resetting while the PC saves leaves a copy of a Pokémon without a complete nickname in an unused box.
3. When the PC lists that copy right after Spearow's menu was opened, the game prints past the nickname and
   runs the program.

Steps from https://glitchcity.wiki/wiki/Guides:Fast_0x1500_ACE, program from
https://glitchcity.wiki/wiki/Crystal_box_name_codes. The last name is changed, because the published one
does not return to the game. English Crystal 1.0 and 1.1 use the same addresses in every step.
"""

from typing import Callable, Generator

from modules.console import console
from modules.context import context
from modules.game import get_symbol
from modules.map_gb import Direction, get_current_position
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from modules.pokemon_gen2 import PokemonGen2, get_party_gen2
from ._box_names import TERMINATOR, rename_boxes, switch_to_box
from ._fly import MOVE_CUT, MOVE_FLY, open_party_member_menu
from ._menus import answer_yes_no, find_text_on_screen, is_yes_no_menu_visible, select_menu_entry
from ._navigation import face_direction, navigate_to_location
from ._pokecenter import _leave_pc, _wait_for_any_text, open_storage_system
from ._save import close_menus, save_game
from ._soft_reset import continue_saved_game
from ._storage import (
    NAME_LENGTH,
    get_box_counts,
    get_current_box_count,
    get_current_box_identities,
    get_current_box_number,
    get_party_count,
    get_party_identities,
)
from ._util import tap_and_wait, wait_frames

# The PC on the upper floor of every Pokémon Center. How the player walks up to it matters, see `_run_program()`.
CENTER_2F = (20, 1)
PC_TILE = (2, 3)
BELOW_PC = (2, 4)
WALK_UP_START = (1, 4)

GS_BALL_AVAILABLE = 0x0B
SPEAROW = 21
TRAVEL_MOVES = frozenset({MOVE_CUT, MOVE_FLY})
MAIL_ITEMS = frozenset({0x9E, *range(0xB5, 0xBE)})

# Box names in the game's character codes. Read as instructions, 1 to 6 write the rest of the program into
# the gaps, 7 and 8 do nothing, 9 and 10 write $0B to `sGSBallFlag`, and 11 returns to the game.
PROGRAM = {
    1: bytes.fromhex("afd6b2ea89fbafe1"),  # p 'v s é J 5 p PK
    2: bytes.fromhex("f681d680ea88fbfb"),  # 0 B 'v A é I 5 5
    3: bytes.fromhex("ea8080aff68dd680"),  # é A A p 0 N 'v A
    4: bytes.fromhex("eaa4fbaff681d680"),  # é e 5 p 0 B 'v A
    5: bytes.fromhex("eaa3fbaff68ad680"),  # é d 5 p 0 K 'v A
    6: bytes.fromhex("ea8181afd6a0d6a2"),  # é B B p 'v a 'v c
    7: bytes.fromhex("fbfbfbfbfbfbfbfb"),  # 5 5 5 5 5 5 5 5
    8: bytes.fromhex("fbfbfbfbfbfbfbfb"),  # 5 5 5 5 5 5 5 5
    9: bytes.fromhex("ead1fbafd6efd6d5"),  # é 'l 5 p 'v ♂ 'v 't
    10: bytes.fromhex("ead0fbaff68bd680"),  # é 'd 5 p 0 L 'v A
    11: bytes.fromhex("ea8888e1e1af85f7"),  # é I I PK PK p F 1
}
# The name of the active box: jumps to the names of the boxes.
JUMP = bytes.fromhex("aff6fbf5e1d686f7")  # p 0 5 ♀ PK 'v G 1
# Boxes that the program does not need, in the order in which they are tried for the copy.
COPY_BOXES = (14, 13, 12)

# What walking up to the PC leaves in `wBGMapBufferPointers`: the first jump to the program.
FIRST_JUMP = bytes.fromhex("c29bc4")

# The game stores the copy a fixed time after 'SAVING...' shows up. Resetting too early stores nothing, so
# the bot starts just below the frame that worked in every test (100) and waits longer each time. Resetting
# too late stores the nickname as well, which makes a normal copy.
RESET_DELAYS = range(98, 108)
MAX_PROGRAM_ATTEMPTS = 3
# Codes below this one (apart from 0) control the text instead of printing something.
FIRST_PRINTABLE_TILE = 0x60


def has_program_names(names: dict[int, bytes]) -> bool:
    """:return: Whether any of these box names belongs to the glitch."""
    return any(name in (PROGRAM.get(box), JUMP) for box, name in names.items())


def gs_ball_flag_is_set() -> bool:
    return read_symbol("sGSBallFlag", size=1)[0] == GS_BALL_AVAILABLE


def _first_nickname(box: int) -> bytes:
    if box == get_current_box_number():
        return bytes(read_symbol("sBoxMonNicknames", size=NAME_LENGTH))
    # `sBox14` and so on have the same layout as the active box.
    offset = 1 + 20 + 1 + 20 * 32 + 20 * NAME_LENGTH
    return bytes(read_symbol(f"sBox{box}", offset=offset, size=NAME_LENGTH))


def is_unused_slot(count: int, nickname: bytes) -> bool:
    """:return: Whether a box is empty and its first slot never held a Pokémon (its nickname would stay there.)"""
    return count == 0 and set(nickname) in ({0x00}, {0xFF})


def _is_glitched_copy(count: int, nickname: bytes) -> bool:
    return count == 1 and TERMINATOR not in nickname


def _has_glitched_copy() -> bool:
    return _is_glitched_copy(get_current_box_count(), _first_nickname(get_current_box_number()))


def find_copy_box() -> int | None:
    """:return: The box to use for the copy: the one that already has it, or one that was never used."""
    if get_current_box_number() in COPY_BOXES and _has_glitched_copy():
        return get_current_box_number()
    counts = get_box_counts()
    return next((box for box in COPY_BOXES if is_unused_slot(counts[box - 1], _first_nickname(box))), None)


def spearow_index(party: list[PokemonGen2]) -> int | None:
    return next((i for i, mon in enumerate(party) if mon.species_id == SPEAROW and not mon.is_egg), None)


def deposit_index(party: list[PokemonGen2]) -> int | None:
    """
    :return: The party member to copy: the last one that the PC accepts, so somebody who can still battle
             stays in the party, and if possible one that does not know Cut or Fly. The original never leaves the party in the saved game.
    """
    lead = spearow_index(party)
    candidates = [index for index in reversed(range(len(party))) if index != lead and not party[index].is_egg]
    # If the bot is stopped in the middle of the save, the deposit can end up saved. The event needs Cut and Fly.
    for index in sorted(candidates, key=lambda index: bool(TRAVEL_MOVES & set(party[index].move_ids))):
        if any(other.current_hp > 0 and not other.is_egg for i, other in enumerate(party) if i != index):
            return index
    return None


def check_glitch_requirements() -> None:
    party = get_party_gen2()
    if spearow_index(party) is None:
        raise BotModeError("Bring a Spearow in your party. The PC glitch needs one, at any level.")
    if deposit_index(party) is None:
        raise BotModeError("Bring one more healthy Pokémon. The PC glitch makes a copy of it.")
    if any(mon.held_item_id in MAIL_ITEMS for mon in party):
        raise BotModeError("Take the mail from your party. With mail, the PC does not start the save that is needed.")
    if find_copy_box() is None:
        raise BotModeError("The PC glitch needs box 12, 13 or 14 to be empty and never used before.")


def go_to_pc() -> Generator:
    yield from navigate_to_location(CENTER_2F, PC_TILE, avoid_encounters=True)
    yield from face_direction(Direction.Up)


def _load_save(expected: tuple[int, int]) -> Generator:
    context.emulator.reset_held_buttons()
    context.emulator.reset()
    yield from wait_frames(60)
    yield from continue_saved_game()
    yield from close_menus()
    if get_current_position() != (CENTER_2F, expected):
        raise BotModeError("The game did not continue at the PC. Check the save in Manual.")


def _save_or_stop() -> Generator:
    if not (yield from save_game()):
        raise BotModeError("Could not save the game during the PC glitch. Check the save in Manual.")


def swap_with_lead(index: int) -> Generator:
    """Swaps a party member with the first one. Doing it again restores the order."""
    if index == 0:
        return
    expected = get_party_gen2()[index].species_id
    if (yield from open_party_member_menu(index)) and (yield from select_menu_entry("SWITCH")):
        yield from wait_frames(20)
        for _ in range(12):
            if read_symbol("wMenuCursorY", size=1)[0] == 1:
                break
            yield from tap_and_wait("Up", 8)
        yield from tap_and_wait("A", 40)
    yield from close_menus()
    if get_party_gen2()[0].species_id != expected:
        raise BotModeError("Could not change the order of the party. Put Spearow first yourself, then start again.")


def _deposit(index: int) -> Generator:
    """Deposits a party member and stays in the PC's menu."""
    count = get_party_count()
    yield from select_menu_entry("DEPOSIT")
    yield from wait_frames(120)
    for _ in range(12):
        current = read_symbol("wBillsPC_CursorPosition", size=1)[0] + read_symbol("wBillsPC_ScrollPosition", size=1)[0]
        if current == index:
            break
        yield from tap_and_wait("Down" if current < index else "Up", 30)
    else:
        raise BotModeError("Could not select the Pokémon to copy in the PC.")
    yield from tap_and_wait("A", 30)
    # DEPOSIT, STATS, RELEASE and CANCEL, starting at DEPOSIT.
    if not (yield from _wait_for_any_text("RELEASE")) or not (yield from select_menu_entry("DEPOSIT")):
        raise BotModeError("Could not deposit the Pokémon to copy.")
    for _ in range(600):
        if get_party_count() < count:
            break
        yield
    else:
        raise BotModeError("The PC did not accept the Pokémon to copy.")
    yield from wait_frames(150)
    for _ in range(12):
        if find_text_on_screen("CHANGE BOX") is not None:
            return
        yield from tap_and_wait("B", 45)
    raise BotModeError("Could not go back to the PC's menu after depositing.")


def _start_saving() -> Generator:
    """MOVE PKMN W/O MAIL saves first. Returns on the first frame on which 'SAVING...' shows up."""
    yield from select_menu_entry("MOVE")
    for frame in range(3600):
        if find_text_on_screen("SAVING") is not None:
            return
        # Every question here (save, overwrite) starts on YES.
        if frame % 45 == 0:
            context.emulator.hold_button("A")
        elif frame % 45 == 5:
            context.emulator.reset_held_buttons()
        yield
    raise BotModeError("The PC did not start to save.")


def _make_copy(remember_original: Callable[[bytes], None]) -> Generator[None, None, bool]:
    """
    :param remember_original: Gets the identity of the Pokémon before it is deposited.
    :return: Whether the active box has the glitched copy. If not, its first slot is used up.
    """
    for attempt, delay in enumerate(RESET_DELAYS, start=1):
        context.message = f"Celebi: resetting while the PC saves (attempt {attempt})."
        yield from face_direction(Direction.Up)
        index = deposit_index(get_party_gen2())
        remember_original(get_party_identities()[index])
        yield from open_storage_system()
        yield from _deposit(index)
        yield from _start_saving()
        yield from wait_frames(delay)
        yield from _load_save(PC_TILE)
        if _has_glitched_copy():
            return True
        if get_current_box_count() > 0:
            return False
    raise BotModeError("Resetting while the PC saves never made a copy. Your party and boxes are unchanged.")


def _run_program() -> Generator[None, None, bool]:
    """
    Walks up to the PC right after loading the save, looks at Spearow and lets the PC list the copy.

    :return: Whether the program has run.
    """
    yield from navigate_to_location(CENTER_2F, BELOW_PC)
    yield from navigate_to_location(CENTER_2F, PC_TILE)
    yield from face_direction(Direction.Up)
    if read_symbol("wBGMapBufferPointers", size=len(FIRST_JUMP)) != FIRST_JUMP:
        return False
    if not (yield from open_party_member_menu(0)):
        yield from close_menus()
        return False
    yield from close_menus()
    if bytes(read_symbol("wCurPartySpecies", size=2)) != bytes([SPEAROW, 0]):
        return False
    yield from open_storage_system()
    yield from select_menu_entry("WITHDRAW")
    yield from wait_frames(200)
    # B only: selecting the copy would run the program again, which has changed itself.
    yield from _leave_pc()
    return gs_ball_flag_is_set()


def _save_at(tile: tuple[int, int]) -> Generator:
    yield from navigate_to_location(CENTER_2F, tile)
    yield from _save_or_stop()


def _copy_into_unused_box(remember_original: Callable[[bytes], None]) -> Generator:
    while (box := find_copy_box()) is not None:
        yield from rename_boxes({**PROGRAM, box: JUMP})
        yield from switch_to_box(box)
        if _has_glitched_copy():
            return
        yield from _save_or_stop()
        if (yield from _make_copy(remember_original)):
            return
        console.print(f"[yellow]Box {box} got a normal copy instead, trying the next box.[/]")
    raise BotModeError("Boxes 12, 13 and 14 are used up. Empty boxes keep old nicknames, so the glitch can't use them.")


def switch_on_gs_ball_event(remember_original: Callable[[bytes], None]) -> Generator:
    """Runs all steps at the PC the player faces. The game is saved with the event switched on at the end."""
    yield from _copy_into_unused_box(remember_original)
    yield from swap_with_lead(spearow_index(get_party_gen2()))
    # Down, then left: the walk back up to the PC has to be the same every time.
    yield from navigate_to_location(CENTER_2F, BELOW_PC)
    yield from _save_at(WALK_UP_START)
    for attempt in range(1, MAX_PROGRAM_ATTEMPTS + 1):
        context.message = f"Celebi: running the program in the box names (attempt {attempt})."
        yield from _load_save(WALK_UP_START)
        if (yield from _run_program()):
            break
    else:
        raise BotModeError("The program in the box names did not run. Load your save and start the mode again.")
    # The flag is only kept once the game has been saved.
    yield from _save_at(BELOW_PC)
    if read_symbol("sGSBallFlagBackup", size=1)[0] != GS_BALL_AVAILABLE:
        raise BotModeError("The GS Ball event is on, but saving did not keep it. Save in Manual, then start again.")
    context.message = ""
    console.print("[bold green]The GS Ball event is switched on.[/]")


def _copy_can_be_listed() -> bool:
    """
    The game prints on past the copy's nickname until it finds the end of some other text. Without one in the
    text buffers behind it, the PC's menu gets covered with garbage.
    """
    size = get_symbol("wCurPartySpecies")[0] - get_symbol("wStringBuffer1")[0]
    text, terminator, _ = bytes(read_symbol("wStringBuffer1", size=size))[NAME_LENGTH:].partition(bytes([TERMINATOR]))
    return bool(terminator) and all(tile == 0 or tile >= FIRST_PRINTABLE_TILE for tile in text)


def _check_release(original: bytes) -> None:
    """Stops unless the box has nothing but a copy of `original`, and `original` itself is in the party."""
    is_copy = bool(original) and _has_glitched_copy() and get_current_box_identities() == [original]
    if not is_copy or original not in get_party_identities():
        raise BotModeError(
            f"Could not confirm that the Pokémon in box {get_current_box_number()} is a copy of one in your party, "
            f"so it was not released. Look at a party member other than Spearow, then withdraw or release it yourself "
            f"and start the mode again."
        )


def release_copy(original: bytes) -> Generator:
    """
    Releases the glitched copy from the active box. The original is still in the party, and without its
    nickname the copy could confuse the PC again. Does nothing if the active box does not have the copy.

    :param original: The identity noted before the deposit. Without a match in both places, the bot stops.
    """
    box = get_current_box_number()
    if box not in COPY_BOXES or not _has_glitched_copy():
        return
    _check_release(original)
    # With another party member selected last, listing the copy does not run anything.
    if not (yield from open_party_member_menu(1)):
        raise BotModeError("Could not open the party menu before releasing the copy.")
    yield from close_menus()
    if read_symbol("wCurPartySpecies", size=1)[0] == SPEAROW or not _copy_can_be_listed():
        console.print(
            f"[yellow]The copy stays in box {box}. Release it later, right after looking at another "
            f"party member than Spearow.[/]"
        )
        return
    yield from open_storage_system()
    yield from select_menu_entry("WITHDRAW")
    yield from wait_frames(200)
    yield from tap_and_wait("A", 30)
    if not (yield from _wait_for_any_text("RELEASE")) or not (yield from select_menu_entry("RELEASE")):
        raise BotModeError("Could not release the copy.")
    for _ in range(300):
        if is_yes_no_menu_visible():
            _check_release(original)
            yield from answer_yes_no(True)
            break
        yield
    yield from wait_frames(300)
    yield from _leave_pc()
    if get_current_box_count() != 0:
        raise BotModeError("Could not release the copy.")
