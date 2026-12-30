"""
Fishing for Gen 1 (Pokémon Yellow.)

Gen 1 cannot register an item to Select, so each cast goes through the menus:
START -> ITEM -> rod -> USE. To keep that short and predictable, the rod is moved to the
top of the bag when the mode starts.
"""

from typing import Generator

from modules.battle_state import EncounterType
from modules.context import context
from modules.encounter import EncounterInfo
from modules.fishing import FishingAttempt, FishingResult, FishingRod
from modules.memory import GameState, game_has_started, get_game_state, read_symbol, write_symbol
from modules.modes._interface import BotMode, BotModeError
from ._pokecenter import ensure_box_space
from ._soft_reset import mash_button
from ._progress import Deadline, look_at_screen
from ._util import (
    TILE_CURSOR,
    assert_game_has_started,
    get_battle_mode,
    get_gen1_facing_direction,
    get_surrounding_collisions,
    get_tilemap,
    is_script_running,
    screen_contains_text,
    wait_frames,
)

# Item IDs from pokeyellow's `constants/item_constants.asm`.
ITEM_OLD_ROD = 0x4C
ITEM_GOOD_ROD = 0x4D
ITEM_SUPER_ROD = 0x4E
RODS = {ITEM_OLD_ROD: FishingRod.OldRod, ITEM_GOOD_ROD: FishingRod.GoodRod, ITEM_SUPER_ROD: FishingRod.SuperRod}
ROD_NAMES = {ITEM_OLD_ROD: "OLD ROD", ITEM_GOOD_ROD: "GOOD ROD", ITEM_SUPER_ROD: "SUPER ROD"}
ENCOUNTER_TYPES = {
    FishingRod.OldRod: EncounterType.FishingWithOldRod,
    FishingRod.GoodRod: EncounterType.FishingWithGoodRod,
    FishingRod.SuperRod: EncounterType.FishingWithSuperRod,
}

# `IsNextTileShoreOrWater` in `engine/items/item_effects.asm`: tilesets with water, and the tiles
# (water and two shore tiles) the player must face.
WATER_TILESETS = {0, 3, 5, 7, 13, 14, 17, 22, 23}
WATER_AND_SHORE_TILES = {0x14, 0x32, 0x48}

# `wRodResponse` after a cast: 0 = no bite, 1 = bite, 2 = no fish on this map (Super Rod.)
ROD_RESPONSE_NO_BITE = 0
ROD_RESPONSE_BITE = 1
ROD_RESPONSE_NO_FISH_HERE = 2

MAX_FRAMES_PER_MENU_STEP = 120


def _get_bag() -> list[tuple[int, int]]:
    count = read_symbol("wNumBagItems", size=1)[0]
    data = read_symbol("wBagItems", size=count * 2) if count > 0 else b""
    return [(data[index], data[index + 1]) for index in range(0, len(data), 2)]


def _set_bag(items: list[tuple[int, int]]) -> None:
    data = b"".join(bytes(item) for item in items)
    write_symbol("wBagItems", data)


def _cursor_row() -> int | None:
    """:return: The screen row that the menu cursor (▶) is on, or None if there is none."""
    for row_index, row in enumerate(get_tilemap()):
        if TILE_CURSOR in row:
            return row_index
    return None


def _row_of_text(text: str) -> int | None:
    from modules.game import encode_string

    encoded = encode_string(text).rstrip(b"\x50")
    for row_index, row in enumerate(get_tilemap()):
        if encoded in row:
            return row_index
    return None


class Gen1FishingMode(BotMode):
    """
    Stand facing water and start the mode. It uses the best rod in the bag (and moves it to the
    top of the bag.) Wild Pokémon are handled by the battle listener, like in the Spin mode.
    """

    may_restart_after_error = True

    handles_full_box = True

    @staticmethod
    def name() -> str:
        return "Fishing"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def __init__(self):
        super().__init__()
        self._rod: FishingRod | None = None

    def on_battle_started(self, encounter: EncounterInfo | None) -> None:
        if encounter is not None and self._rod is not None and encounter.type.is_wild:
            encounter.type = ENCOUNTER_TYPES[self._rod]
        return None

    is_hunting_mode = True

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if read_symbol("wPartyCount", size=1)[0] == 0:
            raise BotModeError("You need at least one Pokémon in your party to fish.")

        rod_item = self._move_best_rod_to_top_of_bag()

        yield from self._wait_until_player_can_move()
        if (
            read_symbol("wCurMapTileset", size=1)[0] not in WATER_TILESETS
            # wTileInFrontOfPlayer can still describe the previous step after a turn.
            or get_surrounding_collisions()[get_gen1_facing_direction()] not in WATER_AND_SHORE_TILES
        ):
            raise BotModeError("The player needs to face water to fish.")

        while True:
            yield from self._wait_until_player_can_move()
            # Encounters on the walk to the PC must keep their ordinary encounter type.
            self._rod = None
            yield from ensure_box_space()
            self._rod = RODS[rod_item]
            yield from self._fish_once(rod_item)

    @staticmethod
    def _move_best_rod_to_top_of_bag() -> int:
        bag = _get_bag()
        for item_id in (ITEM_SUPER_ROD, ITEM_GOOD_ROD, ITEM_OLD_ROD):
            for index, (bag_item, _) in enumerate(bag):
                if bag_item == item_id:
                    if index != 0:
                        bag.insert(0, bag.pop(index))
                        _set_bag(bag)
                    # Make the bag open with the cursor on the first item.
                    write_symbol("wBagSavedMenuItem", b"\x00")
                    write_symbol("wListScrollOffset", b"\x00")
                    return item_id
        raise BotModeError("You do not own a fishing rod, so you cannot fish.")

    @staticmethod
    def _wait_until_player_can_move() -> Generator:
        deadline = Deadline("waiting for the player to be in control again", look_at_screen)
        while get_game_state() != GameState.OVERWORLD or get_battle_mode() != 0 or is_script_running():
            context.emulator.reset_held_buttons()
            deadline.on_frame()
            yield

    @staticmethod
    def _press_until(button: str, condition, error: str) -> Generator:
        for frame in range(MAX_FRAMES_PER_MENU_STEP):
            if condition():
                return
            mash_button(button, frame)
            yield
        context.emulator.reset_held_buttons()
        raise BotModeError(error)

    def _fish_once(self, rod_item: int) -> Generator:
        rod_name = ROD_NAMES[rod_item]

        # Open the start menu and put the cursor on ITEM.
        yield from self._press_until(
            "Start", lambda: _row_of_text("ITEM") is not None and _cursor_row() is not None, "Could not open the menu."
        )
        yield from wait_frames(5)
        for _ in range(10):
            item_row, cursor_row = _row_of_text("ITEM"), _cursor_row()
            if item_row is None or cursor_row is None or item_row == cursor_row:
                break
            yield from self._tap("Down" if cursor_row < item_row else "Up")

        # Open the bag; the rod is the first item and the cursor starts there.
        yield from self._press_until(
            "A", lambda: _row_of_text(rod_name) is not None, f"Could not find the {rod_name} in the bag."
        )
        yield from wait_frames(5)
        if _cursor_row() != _row_of_text(rod_name):
            raise BotModeError(f"The cursor is not on the {rod_name}.")

        # Select it, then USE (the first option of the USE/TOSS menu.)
        yield from self._press_until("A", lambda: screen_contains_text("TOSS"), "Could not select the rod.")
        yield from wait_frames(5)
        write_symbol("wRodResponse", b"\xff")
        yield from self._tap("A")

        # Press through 'Not even a nibble!' / 'Oh! It's a bite!' until a battle starts or the
        # player is back in the overworld.
        frame = 0
        while get_battle_mode() == 0:
            frame += 1
            if frame > 30 * 60:
                context.emulator.reset_held_buttons()
                raise BotModeError("Fishing did not finish.")
            response = read_symbol("wRodResponse", size=1)[0]
            # After a bite, the battle starts once the text has been confirmed; otherwise the
            # cast is over once the text box is gone.
            if frame > 30 and not is_script_running() and response not in (0xFF, ROD_RESPONSE_BITE):
                break
            mash_button("A", frame)
            yield
        context.emulator.reset_held_buttons()

        response = read_symbol("wRodResponse", size=1)[0]
        if get_battle_mode() != 0 or response == ROD_RESPONSE_BITE:
            context.stats.log_fishing_attempt(FishingAttempt(self._rod, FishingResult.Encounter))
        elif response == ROD_RESPONSE_NO_FISH_HERE:
            raise BotModeError("There are no Pokémon to fish for here.")
        else:
            context.stats.log_fishing_attempt(FishingAttempt(self._rod, FishingResult.Unsuccessful))

    @staticmethod
    def _tap(button: str) -> Generator:
        context.emulator.press_button(button)
        yield
        yield from wait_frames(6)
