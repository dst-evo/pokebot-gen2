"""Gen 1 Trainer-Fly with the Route 24 Cooltrainer and Route 25 Slowpoke."""

import random
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.map_gb import get_current_map_key, get_current_position
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from ._catch import has_ball
from ._menus import find_text_on_screen, move_cursor_to_row, select_menu_entry
from ._navigation import navigate_to_location, wait_until_player_can_move
from ._party import get_party
from ._storage import has_space_for_pokemon
from ._util import assert_game_has_started, get_battle_mode, tap_and_wait, wait_frames

CERULEAN = (0, 3)
ROUTE_24 = (0, 35)
ROUTE_25 = (0, 36)
COOLTRAINER = "EVENT_BEAT_ROUTE_24_TRAINER_0"
YOUNGSTER = "EVENT_BEAT_ROUTE_25_TRAINER_1"
HIKER = "EVENT_BEAT_ROUTE_25_TRAINER_8"
MEW = (21, 7)  # Gen 1 internal species number, then level.
TELEPORT = 100

# Approach from the south. At (15, 7) the Hiker has room to walk to us, which
# prevents a freeze if he is still undefeated. The Youngster must walk too.
EAST_PATH = ((0, 8), (9, 8), (9, 7), (11, 7), (11, 9), (15, 9), (15, 7), (15, 4), (16, 4), (16, 2), (17, 2))


def check_requirements(
    *, cooltrainer: bool, youngster: bool, center: int, teleport_slot: int | None, balls: bool, space: bool
) -> None:
    if cooltrainer:
        raise BotModeError("The Route 24 Cooltrainer west of Nugget Bridge has already been beaten.")
    if youngster:
        raise BotModeError("The Route 25 Youngster with Slowpoke has already been beaten.")
    if center != CERULEAN[1]:
        raise BotModeError("Heal at the Cerulean City Pokémon Center so Teleport will return there.")
    if teleport_slot is None:
        raise BotModeError("Bring a conscious Pokémon that knows Teleport.")
    if not balls:
        raise BotModeError("Bring Poké Balls to catch Mew. Master Balls are excluded.")
    if not space:
        raise BotModeError("Make space in the party or active PC box before starting the Mew hunt.")


def _teleport_slot() -> int | None:
    return next((mon.index for mon in get_party() if TELEPORT in mon.moves and not mon.has_fainted), None)


def _trigger() -> tuple[int, int]:
    # These bytes overlap the previous opponent's Special (low byte) and Attack stage.
    species, level = read_symbol("wEngagedTrainerClass", size=2)
    return species, level


def check_trigger(species: int, level: int) -> None:
    if (species, level) != MEW:
        raise BotModeError(f"Expected 21 and 7 after Slowpoke, got {species} and {level}. Restore BeforeMewGlitch.")


def at_mew_menu() -> bool:
    return (
        get_current_map_key() == ROUTE_24
        and read_symbol("wRoute24CurScript", size=1)[0] == 1
        and _trigger() == MEW
        and find_text_on_screen("SAVE") is not None
        and find_text_on_screen("EXIT") is not None
    )


def next_delay(rng: random.Random) -> int:
    return rng.randint(3, 60)


def _cross_bridge() -> Generator:
    # On the two-tile bridge, pathfinding during the "!" animation can mistake
    # a trainer for a permanent obstruction. Stop on each sight line first.
    for number, tile in [(5, (10, 31)), (4, (11, 28)), (3, (10, 25)), (2, (11, 22)), (1, (10, 19))]:
        flag = f"EVENT_BEAT_ROUTE_24_TRAINER_{number}"
        if not get_event_flag(flag):
            yield from navigate_to_location(ROUTE_24, tile)
            yield from _wait_for_victory(flag, "Nugget Bridge")
    if not get_event_flag("EVENT_BEAT_ROUTE24_ROCKET"):
        yield from navigate_to_location(ROUTE_24, (10, 15))
        yield from _wait_for_victory("EVENT_BEAT_ROUTE24_ROCKET", "Rocket")
    yield from navigate_to_location(ROUTE_24, (10, 12))


def _wait_for_victory(flag: str, trainer: str) -> Generator:
    # The "!" animation looks like idle overworld frames. Moving too early
    # makes navigation reroute into other trainers and can ruin the setup.
    for frame in range(2400):
        if get_event_flag(flag):
            yield from wait_until_player_can_move()
            return
        if frame % 6 == 0:
            context.emulator.press_button("B")
        yield
    raise BotModeError(f"The {trainer} battle did not finish. Check the game in Manual.")


class Gen1MewGlitchMode(BotMode):
    # Aurora Beam and Psychic can lower the two enemy stats that control the encounter.
    excluded_trainer_moves = frozenset({62, 94})

    @staticmethod
    def name() -> str:
        return "Mew Glitch"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_gen1 and game_has_started()

    def __init__(self):
        super().__init__()
        self.fights_trainer_battles = False
        self.hunting = False
        self._repeat = False
        self._caught = False

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        if outcome != BattleOutcome.Won:
            raise BotModeError("Lost a trainer battle during the Mew setup. Check your party before retrying.")

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if encounter is None or not self.hunting:
            return None
        if (encounter.pokemon.internal_species_id, encounter.pokemon.level) != MEW:
            raise BotModeError("Expected a level 7 Mew. Check the encounter in Manual.")
        if encounter.is_shiny:
            action = handle_encounter(encounter)
            if action == BattleAction.RunAway:
                context.message = "Shiny Mew is on the catch block list. Finish the battle in Manual."
                context.set_manual_mode()
                return BattleAction.CustomAction
            return action
        # The listener logs each attempt. Mark it complete before the emulator rolls
        # back, so consecutive identical DVs still count as separate encounters.
        encounter.battle_outcome = BattleOutcome.Forfeited
        self._repeat = True
        return BattleAction.CustomAction

    def on_battle_ended(self, outcome: BattleOutcome) -> None:
        if self.hunting:
            self._caught = outcome == BattleOutcome.Caught

    def _escape(self) -> Generator:
        self.fights_trainer_battles = False
        slot = _teleport_slot()
        if slot is None:
            raise BotModeError("The Pokémon with Teleport can no longer battle.")
        context.emulator.create_save_state("BeforeMewGlitch")
        # The first input read after the coordinates change must include START.
        # This is independent of how many frames the player took to turn around.
        context.emulator.hold_button("Down")
        try:
            for _ in range(40):
                yield
                if get_current_position() == (ROUTE_24, (5, 16)):
                    break
            else:
                raise BotModeError("Could not step into the Cooltrainer's view. Restore BeforeMewGlitch.")
        finally:
            context.emulator.reset_held_buttons()
        yield from tap_and_wait("Start", 50)
        if not (yield from select_menu_entry("POKéMON")):
            raise BotModeError("Missed the START menu. Restore BeforeMewGlitch before continuing.")
        yield from wait_frames(35)
        # Gen 1 places the cursor next to the HP bar, one row below the name.
        if not (yield from move_cursor_to_row(slot * 2 + 1, 3)):
            raise BotModeError("Could not select the Pokémon with Teleport. Restore BeforeMewGlitch.")
        yield from tap_and_wait("A", 24)
        if not (yield from select_menu_entry("TELEPORT")):
            raise BotModeError("Could not select Teleport. Restore BeforeMewGlitch.")
        for frame in range(900):
            if get_current_map_key() == CERULEAN:
                break
            if frame % 3 == 0:
                context.emulator.press_button("A")
            yield
        else:
            raise BotModeError("Teleport did not return to Cerulean. Restore BeforeMewGlitch.")
        yield from wait_until_player_can_move()
        if read_symbol("wRoute24CurScript", size=1)[0] != 1:
            raise BotModeError("The Cooltrainer battle was not interrupted. Restore BeforeMewGlitch.")

    def _setup(self) -> Generator:
        if get_current_map_key() not in (CERULEAN, ROUTE_24):
            raise BotModeError("Start the Mew Glitch in Cerulean City or on Route 24.")
        check_requirements(
            cooltrainer=get_event_flag(COOLTRAINER),
            youngster=get_event_flag(YOUNGSTER),
            center=read_symbol("wLastBlackoutMap", size=1)[0],
            teleport_slot=_teleport_slot(),
            balls=has_ball(),
            space=has_space_for_pokemon(),
        )
        yield from wait_until_player_can_move()
        location, (x, y) = get_current_position()
        if (location, x, y) != (ROUTE_24, 5, 15):
            self.fights_trainer_battles = True
            if location == CERULEAN or (x in (10, 11) and y > 15):
                yield from _cross_bridge()
            yield from navigate_to_location(ROUTE_24, (5, 15), avoid_tiles={(ROUTE_24, 5, y) for y in range(16, 21)})
        yield from self._escape()

        self.fights_trainer_battles = True
        yield from navigate_to_location(ROUTE_24, (10, 12))
        yield from navigate_to_location(ROUTE_24, (15, 9))
        for xy in EAST_PATH:
            yield from navigate_to_location(ROUTE_25, xy)
            if xy == (15, 7):
                yield from _wait_for_victory(HIKER, "Hiker")
        yield from navigate_to_location(ROUTE_25, (18, 2))
        yield from _wait_for_victory(YOUNGSTER, "Slowpoke")
        self.fights_trainer_battles = False
        check_trigger(*_trigger())
        for xy in reversed(EAST_PATH):
            yield from navigate_to_location(ROUTE_25, xy)
        check_trigger(*_trigger())
        # Regular navigation would press B to dismiss the very menu we need to keep.
        context.emulator.hold_button("Left")
        try:
            for _ in range(60):
                yield
                if get_current_map_key() == ROUTE_24:
                    break
        finally:
            context.emulator.reset_held_buttons()
        for _ in range(150):
            if at_mew_menu():
                return
            yield
        raise BotModeError("The Mew menu did not open on Route 24. Restore BeforeMewGlitch.")

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if not context.rom.is_gen1 or get_battle_mode():
            raise BotModeError("Start the Mew Glitch outside battle in Red, Blue or Yellow.")
        if not at_mew_menu():
            yield from self._setup()
        if not has_ball() or not has_space_for_pokemon():
            raise BotModeError("Mew needs space in the party or current box and a usable Poké Ball.")
        context.emulator.create_save_state("MewMenu")
        self.hunting = True
        rng = random.Random()
        attempts = 0
        while True:
            attempts += 1
            self._repeat = False
            context.message = f"Mew Glitch · Attempt {attempts}"
            yield from wait_frames(next_delay(rng))
            if not at_mew_menu():
                raise BotModeError("The Mew menu changed unexpectedly. Restore MewMenu.")
            # Refresh the in-memory checkpoint each time. Reusing the exact same
            # checkpoint would restrict the hunt to just a few dozen possible rolls.
            state = context.emulator.get_save_state()
            yield from tap_and_wait("B")
            for frame in range(1800):
                if self._caught:
                    context.set_manual_mode(notify=False)
                    return
                if self._repeat:
                    break
                if frame % 6 == 0:
                    context.emulator.press_button("B")
                yield
            else:
                raise BotModeError("No Mew encounter detected. Check the game in Manual.")
            context.emulator.reset_held_buttons()
            context.emulator.load_save_state(state)
            context.state_cache.reset()
            yield
