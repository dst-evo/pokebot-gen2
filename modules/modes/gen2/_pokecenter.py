"""
Using a Pokémon Center in Gen 1 and Gen 2: healing the party at the counter, and changing the
active PC box at the Pokémon Center's PC.

Both are reached with `navigate_to()`, so they work from anywhere from which a Pokémon Center
can be reached on foot.
"""

from datetime import datetime
from pathlib import Path
from typing import Generator

from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, Direction, MapKey, NoPathFound, PathNode, over_frames, search_path
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from modules.save_state_file import open_backup
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    get_cursor_positions,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    get_list_position,
    screen_text_contains,
    select_menu_entry,
)
from ._navigation import (
    current_node,
    face_direction,
    find_pc_destination,
    find_pokemon_center_destination,
    get_facing_direction,
    navigate_to,
    navigate_to_location,
    player_can_move,
    start_talking,
    wait_until_player_can_move,
)
from ._party import party_is_fully_healed
from ._save import save_game
from ._storage import MONS_PER_BOX, get_box_counts, get_current_box_number, get_number_of_boxes, has_space_for_pokemon
from ._util import is_script_running, press_and_wait, tap_and_wait, wait_frames

# A press can go unnoticed, so there are a few more than there are boxes.
MAX_PRESSES_PER_BOX = 3


def heal_in_pokemon_center(**navigation_options) -> Generator:
    """
    Walks to the closest Pokémon Center and lets the nurse heal the party.

    :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
    """
    console.print("[cyan]Walking to the Pokémon Center to heal the party.[/]")
    yield from navigate_to(
        find_pokemon_center_destination, "a Pokémon Center", avoid_encounters=True, **navigation_options
    )

    for attempt in range(3):
        yield from face_direction(Direction.Up)
        yield from _talk_to_nurse()
        if party_is_fully_healed():
            console.print("[cyan]The party has been healed.[/]")
            return
        yield from wait_frames(30)
    raise BotModeError("Talking to the Pokémon Center nurse did not heal the party.")


def _talk_to_nurse() -> Generator:
    context.emulator.press_button("A")
    yield from wait_frames(10)
    # The nurse's dialogue: 'Welcome to our Pokémon Center! Would you like me to heal your
    # Pokémon?' (YES/NO in Gen 2, HEAL/CANCEL in Gen 1), the healing jingle, 'We hope to see you
    # again!'. Everything but the question is confirmed with B, which cannot select CANCEL/NO.
    idle_frames = 0
    for _ in range(1500):
        if is_yes_no_menu_visible():
            yield from answer_yes_no(True)
            idle_frames = 0
            continue
        if find_text_on_screen("HEAL") is not None and find_text_on_screen("CANCEL") is not None:
            yield from select_menu_entry("HEAL")
            idle_frames = 0
            continue
        if is_text_prompt_visible():
            yield from press_and_wait("B", 3)
            idle_frames = 0
            continue
        if player_can_move():
            idle_frames += 1
            if idle_frames > 20:
                return
        else:
            idle_frames = 0
        yield


def find_box_with_space() -> int | None:
    """:return: The number (counting from 1) of the first PC box that is not full, if any."""
    for number, count in enumerate(get_box_counts(), start=1):
        if count < MONS_PER_BOX:
            return number
    return None


def _backup_before_box_change() -> None:
    backup_battery_save("box-change")


def backup_battery_save(label: str) -> None:
    """A labelled battery copy survives the normal rotation of automatic save backups."""
    profile = context.profile.path
    try:
        data = (profile / "current_save.sav").read_bytes()
        if len(data) < 32768:
            raise OSError("The battery save is incomplete.")
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        with open_backup(profile / "saves", stamp, f"_before-{label}.sav") as backup:
            backup.write(data)
        if Path(backup.name).read_bytes() != data:
            raise OSError("The backup could not be verified.")
    except OSError as error:
        raise BotModeError(f"Could not back up the save before {label}. {error}") from error


def ensure_box_space(return_to: tuple[MapKey, Coordinates] | None = None, *, before_reset: bool = False) -> Generator:
    """Check both walks before leaving. Spin and Training return to their starting tile without turning."""
    if has_space_for_pokemon():
        return
    if find_box_with_space() is None:
        raise BotModeError("All PC boxes are full. Make some space in the PC and start the bot again.")

    start = current_node()
    destination = return_to or (start.map, start.coordinates)
    facing = get_facing_direction() if return_to is None else None
    try:
        path = yield from over_frames(search_path(start, find_pc_destination, avoid_encounters=True))
        pc = path[-1].to if path else start
        way_back = search_path(pc, lambda node: (node.map, node.coordinates) == destination, avoid_encounters=True)
        yield from over_frames(way_back)
    except NoPathFound as error:
        raise BotModeError("Cannot walk to a Pokémon Center PC and back. Switch boxes manually.") from error

    if before_reset:
        _backup_before_box_change()
    yield from change_box_at_pc(pc)
    yield from navigate_to_location(*destination, avoid_encounters=True)
    if facing is not None:
        yield from face_direction(facing)
    end = current_node()
    if (end.map, end.coordinates) != destination or (facing is not None and get_facing_direction() != facing):
        raise BotModeError("Could not restore the original position and direction after switching boxes.")
    if not has_space_for_pokemon():
        raise BotModeError("The new box has no space. Check the PC before continuing.")
    if before_reset and not (yield from save_game()):
        raise BotModeError("Could not confirm the save after switching boxes. Check the save before resetting.")


def change_box_at_pc(pc: PathNode | None = None) -> Generator:
    """
    Walks to the closest Pokémon Center's PC and switches the active box to the first one that
    has space. Changing the box saves the game.
    """
    target_box = find_box_with_space()
    if target_box is None:
        raise BotModeError("All PC boxes are full. Make some space in the PC and start the bot again.")
    if target_box == get_current_box_number():
        return

    console.print(f"[cyan]Box {get_current_box_number()} is full, walking to a PC to switch to box {target_box}.[/]")
    if pc is None:
        yield from navigate_to(find_pc_destination, "a Pokémon Center PC", avoid_encounters=True)
    else:
        yield from navigate_to_location(pc.map, pc.coordinates, avoid_encounters=True)
    yield from face_direction(Direction.Up)

    for attempt in range(2):
        yield from _switch_box(target_box)
        yield from _leave_pc()
        if get_current_box_number() == target_box:
            console.print(f"[cyan]Switched to box {target_box} (the game has been saved.)[/]")
            return
    raise BotModeError(f"Could not switch the PC to box {target_box}.")


def _wait_for_any_text(*texts: str, max_frames: int = 600) -> Generator[None, None, bool]:
    for _ in range(max_frames // 4):
        if screen_text_contains(*texts):
            return True
        if is_text_prompt_visible():
            yield from press_and_wait("B", 3)
        else:
            yield from wait_frames(4)
    return False


def open_storage_system() -> Generator:
    """Opens Bill's PC menu (WITHDRAW, DEPOSIT, CHANGE BOX, ...) at the PC the player faces."""
    if context.rom.is_gen1:
        context.emulator.press_button("A")
    else:
        # A single press can go unnoticed, for example right after saving.
        yield from start_talking("The PC")
    yield from wait_frames(20)

    # PC main menu: "BILL's PC" (or "SOMEONE's PC" before meeting Bill) is the first entry.
    # ("'s" is a single tile, so only the name is searched for.)
    if not (yield from _wait_for_any_text("BILL", "SOMEONE")):
        raise BotModeError("The PC menu did not open.")
    yield from select_menu_entry("BILL" if find_text_on_screen("BILL") is not None else "SOMEONE")

    # Bill's PC menu
    if not (yield from _wait_for_any_text("CHANGE BOX")):
        raise BotModeError("Could not open the Pokémon storage system.")


def _switch_box(target_box: int) -> Generator:
    yield from open_storage_system()
    yield from select_menu_entry("CHANGE BOX")

    if context.rom.is_gen1:
        yield from _switch_box_gen1(target_box)
    else:
        # Box list, then SWITCH / NAME / PRINT / QUIT for the chosen box.
        yield from _choose_box_in_list(target_box)
        yield from _switch_box_gen2(target_box)


def _switch_box_gen1(target_box: int) -> Generator:
    # 'When you change a POKéMON BOX, data in the bank will be saved. Is that okay?'
    for _ in range(150):
        if is_yes_no_menu_visible():
            break
        if is_text_prompt_visible():
            yield from press_and_wait("B", 3)
        else:
            yield from wait_frames(4)
    else:
        raise BotModeError("The PC did not ask to save before changing the box.")
    yield from answer_yes_no(True)

    # The box list ("BOX 1" ... "BOX12")
    yield from _choose_box_in_list(target_box)

    # Saving takes a moment, then the PC menu comes back.
    yield from _wait_for_any_text("CHANGE BOX", max_frames=1200)


def _switch_box_gen2(target_box: int) -> Generator:
    """Selects SWITCH in the menu of the chosen box and waits until the game has saved."""
    if not (yield from _wait_for_any_text("SWITCH")):
        raise BotModeError("The box menu did not open.")
    yield from select_menu_entry("SWITCH")

    # 'When you switch a #MON BOX, data will be saved. OK?'
    for _ in range(150):
        if is_yes_no_menu_visible():
            break
        if is_text_prompt_visible():
            yield from press_and_wait("B", 3)
        else:
            yield from wait_frames(4)
    else:
        raise BotModeError("The PC did not ask to save before switching the box.")
    yield from answer_yes_no(True)
    # Saving takes a while, then the box list shows up again.
    for _ in range(600):
        if is_yes_no_menu_visible():
            # A game loaded from a battery save can ask separately about overwriting it.
            if screen_text_contains("overwrite", from_row=12):
                yield from answer_yes_no(True)
            else:
                yield from wait_frames(4)
        elif get_current_box_number() == target_box:
            break
        elif is_text_prompt_visible():
            yield from press_and_wait("B", 3)
        else:
            yield from wait_frames(4)


def _selected_box() -> int:
    if context.rom.is_gen1:
        # All twelve boxes fit on the screen. The scroll offset is still that of the last list that scrolled.
        return read_symbol("wCurrentMenuItem", size=1)[0] + 1
    return get_list_position() + 1


def _choose_box_in_list(target_box: int) -> Generator:
    """Selects a box in the box list, whose entries are called BOX 1, BOX 2, ... by default."""
    # What only this list shows. The menu that it was opened from also has a cursor, and names can be changed in Gen 2.
    list_text = "BOX12" if context.rom.is_gen1 else "CURRENT"
    column = None
    for _ in range(100):
        # Among the cursors, the one of the list is furthest to the left.
        cursors = get_cursor_positions()
        if len(cursors) > 0 and screen_text_contains(list_text):
            column = min(cursors)[0] + 1
            break
        yield from wait_frames(4)
    if column is None:
        raise BotModeError("The PC's box list did not open.")
    yield from wait_frames(20)

    # Boxes can be renamed (Gen 2) and the list scrolls, so the game's own cursor says which box is selected.
    for _ in range(MAX_PRESSES_PER_BOX * get_number_of_boxes()):
        box = _selected_box()
        if box == target_box:
            break
        if not 1 <= box <= get_number_of_boxes() + 1 or not any(x == column - 1 for x, _ in get_cursor_positions()):
            # The last entry can be CANCEL.
            raise BotModeError("Could not tell which PC box is selected. Check the PC in Manual.")
        yield from tap_and_wait("Down" if box < target_box else "Up", 10)
    else:
        raise BotModeError(f"Could not select box {target_box} at the PC.")
    yield from wait_frames(10)
    yield from tap_and_wait("A", 20)


def _leave_pc() -> Generator:
    """Backs out of the PC menus until the player can move again."""
    for _ in range(60):
        if not is_script_running() and player_can_move():
            yield from wait_until_player_can_move()
            return
        yield from press_and_wait("B", 10)
    yield from wait_until_player_can_move()
