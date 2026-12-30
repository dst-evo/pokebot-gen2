from typing import Generator

from modules.battle_state import EncounterType
from modules.context import context
from modules.encounter import EncounterInfo
from modules.fishing import FishingAttempt, FishingResult, FishingRod
from modules.map_gb import Direction, get_current_position
from modules.memory import game_has_started, read_symbol, write_symbol
from modules.modes._interface import BotMode, BotModeError
from modules.pokemon_gen2 import get_item_name
from ._pokecenter import ensure_box_space
from ._rematch import UsesRematchRound
from ._util import (
    WATER_COLLISIONS,
    assert_game_has_started,
    get_battle_mode,
    get_surrounding_collisions,
    is_phone_call_active,
    is_script_running,
    wait_until_overworld_control,
)

# Item IDs from pokecrystal's `constants/item_constants.asm`.
ITEM_OLD_ROD = 0x3A
ITEM_GOOD_ROD = 0x3B
ITEM_SUPER_ROD = 0x3D
RODS = {ITEM_OLD_ROD: FishingRod.OldRod, ITEM_GOOD_ROD: FishingRod.GoodRod, ITEM_SUPER_ROD: FishingRod.SuperRod}
ENCOUNTER_TYPES = {
    FishingRod.OldRod: EncounterType.FishingWithOldRod,
    FishingRod.GoodRod: EncounterType.FishingWithGoodRod,
    FishingRod.SuperRod: EncounterType.FishingWithSuperRod,
}

# `wWhichRegisteredItem` holds the pocket in its top two bits (KEY_ITEM_POCKET = 2) and the
# item's position in that pocket in the rest. For key items the game only checks that the
# item in `wRegisteredItem` is still in the pocket, see `CheckRegisteredItem`.
KEY_ITEM_POCKET = 2

# `wFishingResult` after a cast, see `FishFunction` in `engine/events/overworld.asm`. It is
# only set a few frames after the cast starts, so it is read once the script has finished.
FISHING_RESULT_NO_FISH_HERE = 0

# `wPlayerDirection` (masked with $0C) to the names used by `get_surrounding_collisions()`.
FACING_DIRECTIONS = {0x00: "Down", 0x04: "Up", 0x08: "Left", 0x0C: "Right"}


def _get_key_items() -> list[int]:
    count = read_symbol("wNumKeyItems", size=1)[0]
    return list(read_symbol("wKeyItems", size=count)) if count > 0 else []


def _get_facing_direction() -> str:
    return FACING_DIRECTIONS[read_symbol("wPlayerDirection", size=1)[0] & 0x0C]


class Gen2FishingMode(UsesRematchRound, BotMode):
    """
    Fishing for Pokémon Crystal.

    Stand facing water and start the mode. It uses the rod registered to Select. If no rod
    is registered, it registers the best one the player owns. Wild Pokémon are handled by
    the battle listener like in the Spin mode (non-shinies are run from).

    With the rematch round turned on (`rematch.yml`), it leaves the spot to fight trainers who
    called for a rematch and to buy Poké Balls, then comes back and faces the water again.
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
        # The game does not keep track of the rod during the battle, so the encounter is
        # labelled with the rod this mode is using. Returning `None` keeps the default
        # handling (run from anything that is not shiny.)
        if encounter is not None and self._rod is not None and encounter.type.is_fishing:
            encounter.type = ENCOUNTER_TYPES[self._rod]
        return None

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if read_symbol("wPartyCount", size=1)[0] == 0:
            raise BotModeError("You need at least one Pokémon in your party to fish.")

        rod = self._register_rod()
        self._rod = rod

        yield from self._wait_until_player_can_move()
        if get_surrounding_collisions()[_get_facing_direction()] not in WATER_COLLISIONS:
            raise BotModeError("The player needs to face water to fish.")
        spot_map, spot_coordinates = self.hunting_spot = get_current_position()
        facing = Direction[_get_facing_direction()]
        yield from self.rematch_round.set_up(spot_map)

        while True:
            yield from self._wait_until_player_can_move()
            if self.rematch_round.wants_to_start():
                yield from self.run_rematch_round(spot_map, spot_coordinates, facing)
            yield from ensure_box_space()
            yield from self._fish_once(rod)

    @staticmethod
    def _register_rod() -> FishingRod:
        """
        Uses the rod that is registered to Select, or registers the best rod in the bag.
        """
        key_items = _get_key_items()
        registered_item = read_symbol("wRegisteredItem", size=1)[0]
        if read_symbol("wWhichRegisteredItem", size=1)[0] != 0 and registered_item in RODS:
            if registered_item in key_items:
                return RODS[registered_item]

        for item_id in (ITEM_SUPER_ROD, ITEM_GOOD_ROD, ITEM_OLD_ROD):
            if item_id in key_items:
                # Same values the game stores when registering the item from the bag.
                write_symbol("wWhichRegisteredItem", bytes([(KEY_ITEM_POCKET << 6) | (key_items.index(item_id) + 1)]))
                write_symbol("wRegisteredItem", bytes([item_id]))
                context.message = f"Registered the {get_item_name(item_id).title()} to Select."
                return RODS[item_id]

        raise BotModeError("You do not own a fishing rod, so you cannot fish.")

    @staticmethod
    def _wait_until_player_can_move() -> Generator:
        yield from wait_until_overworld_control()

    @staticmethod
    def _fish_once(rod: FishingRod) -> Generator:
        # Using the registered item starts a script that casts the rod. The overworld does not
        # look at the joypad on every frame, so Select is pressed repeatedly (holding it would
        # only count as one press.)
        for frame in range(60):
            if frame % 3 == 0:
                context.emulator.press_button("Select")
            yield
            if is_script_running():
                break
        else:
            raise BotModeError("Could not use the fishing rod. Is the player facing water?")
        if is_phone_call_active():
            # A call came in instead of the cast. Its texts are confirmed with B, and the rod is
            # cast again next time.
            yield from wait_until_overworld_control()
            return

        # Press B through 'Not even a nibble!' or 'Oh! A bite!' until the player can move again
        # or the battle starts. The battle itself is handled by the battle listener. B rather than
        # A: a press that comes just after the script has ended would talk to the water, and with
        # a party member that knows Surf, A would then answer 'Want to SURF?' with YES.
        frame = 0
        while is_script_running() and get_battle_mode() == 0:
            frame += 1
            if frame % 3 == 0:
                context.emulator.press_button("B")
            yield
        context.emulator.reset_held_buttons()

        if get_battle_mode() != 0:
            context.stats.log_fishing_attempt(FishingAttempt(rod, FishingResult.Encounter))
        elif read_symbol("wFishingResult", size=1)[0] == FISHING_RESULT_NO_FISH_HERE:
            raise BotModeError("There are no Pokémon to fish for here.")
        else:
            context.stats.log_fishing_attempt(FishingAttempt(rod, FishingResult.Unsuccessful))
