"""
Gen 1 Trainer-Fly with the Route 24 Cooltrainer and Route 25 Slowpoke, hunted like on a real Game Boy.

The glitch is lost when the game is reset, because the game does not save the two bytes that decide
which Pokémon appears. So the bot saves in the game right before the glitch. After a Mew that is not
shiny (or if anything goes wrong on the way) it resets, continues from that save and does the whole
setup again. It never loads an emulator save state.
"""

import random
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.game import get_event_flag_offset, get_symbol
from modules.map_gb import get_current_map_key, get_current_position
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen1 import BOX_STRUCT_LENGTH, PARTY_STRUCT_LENGTH
from ._catch import has_ball
from ._menus import find_text_on_screen, move_cursor_to_row, select_menu_entry
from ._navigation import navigate_to_location, wait_until_player_can_move
from ._party import get_party, party_is_fully_healed
from ._pokecenter import heal_in_pokemon_center
from ._save import save_game
from ._soft_reset import soft_reset_to_overworld
from ._storage import MONS_PER_BOX, PARTY_SIZE, has_space_for_pokemon
from ._trainer_log import settle_attempt_fights
from ._util import assert_game_has_started, get_battle_mode, tap_and_wait, wait_frames

CERULEAN = (0, 3)
ROUTE_24 = (0, 35)
ROUTE_25 = (0, 36)
COOLTRAINER = "EVENT_BEAT_ROUTE_24_TRAINER_0"
YOUNGSTER = "EVENT_BEAT_ROUTE_25_TRAINER_1"
HIKER = "EVENT_BEAT_ROUTE_25_TRAINER_8"
MEW = (21, 7)  # Gen 1 internal species number, then level.
TELEPORT = 100

# One tile outside the Cooltrainer's view, where the game is saved.
START = (ROUTE_24, (5, 15))
# Stepping on these would start the Cooltrainer's battle for real.
COOLTRAINER_VIEW = {(ROUTE_24, 5, y) for y in range(16, 21)}
# `wRoute24CurScript` while a trainer has noticed the player but the battle has not started.
SCRIPT_BATTLE_PENDING = 1
# A trainer battle can be lost to bad luck. Several failures in a row need a person.
MAX_FAILED_SETUPS = 5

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
        raise BotModeError(f"Expected 21 and 7 after Slowpoke, got {species} and {level}.")


def _battle_is_pending() -> bool:
    return read_symbol("wRoute24CurScript", size=1)[0] == SCRIPT_BATTLE_PENDING


def _read_saved(symbol: str, offset: int = 0) -> int:
    """:return: One byte of the in-game save. The game copies `wMainData` to `sMainData` as it is."""
    position = get_symbol(symbol)[0] - get_symbol("wMainDataStart")[0] + offset
    return read_symbol("sMainData", offset=position, size=1)[0]


def _saved_event_flag(name: str) -> bool:
    offset, bit = get_event_flag_offset(name)
    return bool(_read_saved("wEventFlags", offset) >> bit & 1)


def is_saved_before_glitch() -> bool:
    """:return: Whether the in-game save is one from which the glitch can be set up."""
    return (
        ((0, _read_saved("wCurMap")), (_read_saved("wXCoord"), _read_saved("wYCoord"))) == START
        and not _saved_event_flag(COOLTRAINER)
        and not _saved_event_flag(YOUNGSTER)
    )


def _pokemon_identities(symbol: str, capacity: int, struct_length: int) -> list[bytes]:
    """
    :param symbol: A party or box, either the live one or its copy in the save (the layout is the same.)
    :return: Species, original trainer ID and DVs of each Pokémon in it. Unlike HP, experience or
             moves, a battle does not change these.
    """
    # The count, a list of species with an end marker, then the Pokémon.
    data = read_symbol(symbol, size=1 + capacity + 1 + capacity * struct_length)
    count = min(data[0], capacity)
    first = 1 + capacity + 1
    mons = [data[first + i * struct_length : first + (i + 1) * struct_length] for i in range(count)]
    return [bytes(mon[0:1] + mon[12:14] + mon[27:29]) for mon in mons]


def _is_same_game_as_saved() -> bool:
    """:return: Whether the save belongs to this trainer and has every Pokémon that the running game has."""
    if any(read_symbol("wPlayerID", offset=i, size=1)[0] != _read_saved("wPlayerID", i) for i in range(2)):
        return False
    # Sorted, because the order and whether one is in the party or in the box don't matter.
    live, saved = (
        sorted(
            _pokemon_identities(party, PARTY_SIZE, PARTY_STRUCT_LENGTH)
            + _pokemon_identities(box, MONS_PER_BOX, BOX_STRUCT_LENGTH)
        )
        for party, box in (("wPartyDataStart", "wBoxDataStart"), ("sPartyData", "sCurBoxData"))
    )
    return live == saved


def _check_same_game_as_saved() -> None:
    if not _is_same_game_as_saved():
        if game_has_started():
            # Most likely Mew was caught just before the bot was restarted, so the listener did not see it.
            settle_attempt_fights()
        raise BotModeError(
            "The trainer or the Pokémon differ from the save, so the bot did not reset. Save the game to keep "
            "them. To hunt on without them, continue from the save yourself and start the mode again."
        )


def at_mew_menu() -> bool:
    return (
        get_current_map_key() == ROUTE_24
        and _battle_is_pending()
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
        # Set once there is a save to go back to (see `_trainer_battle.py`.)
        self.starts_over_after_loss = False
        self.hunting = False
        self._is_mew = False
        self._repeat = False
        self._caught = False
        self._lost = False

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        # Picked up by `_stop_after_loss()`, so that an attempt can start over from the save.
        self._lost = outcome != BattleOutcome.Won

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if encounter is None:
            return None
        if (encounter.pokemon.internal_species_id, encounter.pokemon.level) != MEW:
            self._is_mew = False
            if not self.hunting:
                if self.starts_over_after_loss and encounter.is_of_interest:
                    # A catch would be lost with the next reset, and saving now would lose the save from
                    # before the glitch. So stop and leave it to the player.
                    return handle_encounter(encounter, disable_auto_catch=True)
                return None
            raise BotModeError("Expected a level 7 Mew. Check the encounter in Manual.")
        self._is_mew = True
        if encounter.is_shiny:
            action = handle_encounter(encounter)
            if action == BattleAction.RunAway:
                context.message = "Shiny Mew is on the catch block list. Finish the battle in Manual."
                context.set_manual_mode()
                return BattleAction.CustomAction
            return action
        # The listener logs each attempt. Mark it complete before the game is reset, so
        # consecutive identical DVs still count as separate encounters.
        encounter.battle_outcome = BattleOutcome.Forfeited
        self._repeat = True
        return BattleAction.CustomAction

    def on_battle_ended(self, outcome: BattleOutcome) -> None:
        self._caught = self._is_mew and outcome == BattleOutcome.Caught

    def _escape(self) -> Generator:
        self.fights_trainer_battles = False
        slot = _teleport_slot()
        if slot is None:
            raise BotModeError("The Pokémon with Teleport can no longer battle.")
        # The first input read after the coordinates change must include START.
        # This is independent of how many frames the player took to turn around.
        context.emulator.hold_button("Down")
        try:
            for _ in range(40):
                yield
                if get_current_position() == (ROUTE_24, (5, 16)):
                    break
            else:
                raise BotModeError("Could not step into the Cooltrainer's view.")
        finally:
            context.emulator.reset_held_buttons()
        yield from tap_and_wait("Start", 50)
        if not (yield from select_menu_entry("POKéMON")):
            raise BotModeError("Missed the START menu.")
        yield from wait_frames(35)
        # Gen 1 places the cursor next to the HP bar, one row below the name.
        if not (yield from move_cursor_to_row(slot * 2 + 1, 3)):
            raise BotModeError("Could not select the Pokémon with Teleport.")
        yield from tap_and_wait("A", 24)
        if not (yield from select_menu_entry("TELEPORT")):
            raise BotModeError("Could not select Teleport.")
        for frame in range(900):
            if get_current_map_key() == CERULEAN:
                break
            if frame % 3 == 0:
                context.emulator.press_button("A")
            yield
        else:
            raise BotModeError("Teleport did not return to Cerulean.")
        yield from wait_until_player_can_move()
        if not _battle_is_pending():
            raise BotModeError("The Cooltrainer battle was not interrupted.")

    @staticmethod
    def _check_requirements() -> None:
        check_requirements(
            cooltrainer=get_event_flag(COOLTRAINER),
            youngster=get_event_flag(YOUNGSTER),
            center=read_symbol("wLastBlackoutMap", size=1)[0],
            teleport_slot=_teleport_slot(),
            balls=has_ball(),
            space=has_space_for_pokemon(),
        )

    def _stop_after_loss(self, steps: Generator) -> Generator:
        """Runs `steps`, but ends them with an error once a trainer battle has been lost."""
        self._lost = False
        for _ in steps:
            if self._lost:
                raise BotModeError("Lost a trainer battle during the Mew setup. Check your party before retrying.")
            yield

    @staticmethod
    def _walk_east(until: tuple[int, int]) -> Generator:
        yield from navigate_to_location(ROUTE_24, (10, 12))
        yield from navigate_to_location(ROUTE_24, (15, 9))
        for xy in EAST_PATH[: EAST_PATH.index(until) + 1]:
            yield from navigate_to_location(ROUTE_25, xy)

    def _prepare_save(self) -> Generator:
        """
        Gets everything out of the way that does not belong to the glitch, so that it is not repeated
        in every attempt: the other trainers and healing. Then saves in front of the Cooltrainer.
        """
        if get_current_map_key() not in (CERULEAN, ROUTE_24):
            raise BotModeError("Start the Mew Glitch in Cerulean City or on Route 24.")
        self._check_requirements()
        yield from wait_until_player_can_move()
        self.fights_trainer_battles = True
        location, (x, y) = get_current_position()
        if location == CERULEAN or (x in (10, 11) and y > 15):
            yield from _cross_bridge()
        if not get_event_flag(HIKER):
            yield from self._walk_east((15, 7))
            yield from _wait_for_victory(HIKER, "Hiker")
        if not party_is_fully_healed():
            yield from heal_in_pokemon_center(avoid_tiles=COOLTRAINER_VIEW)
        yield from navigate_to_location(*START, avoid_tiles=COOLTRAINER_VIEW)
        self._check_requirements()
        if not (yield from save_game()) or not is_saved_before_glitch():
            raise BotModeError("Could not save in front of the Cooltrainer. Check the save in Manual.")

    def _set_up_glitch(self) -> Generator:
        yield from self._escape()

        self.fights_trainer_battles = True
        yield from self._walk_east(EAST_PATH[-1])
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
        raise BotModeError("The Mew menu did not open on Route 24.")

    def _load_save(self) -> Generator:
        self.hunting = False
        self.fights_trainer_battles = False
        self._repeat = False
        yield from soft_reset_to_overworld()
        context.stats.trainer_log.drop_attempt_fights()
        if get_current_position() != START:
            raise BotModeError("The save is not in front of the Cooltrainer. Check it in Manual.")
        self._check_requirements()

    def _meet_mew(self) -> Generator:
        """Closes the menu, which starts the battle. Returns once a Mew was not shiny or has been caught."""
        self.hunting = True
        yield from wait_frames(next_delay(random.Random()))
        if not at_mew_menu():
            raise BotModeError("The Mew menu changed unexpectedly.")
        yield from tap_and_wait("B")
        for frame in range(1800):
            if self._caught or self._repeat:
                return
            if frame % 6 == 0:
                context.emulator.press_button("B")
            yield
        raise BotModeError("No Mew encounter detected. Check the game in Manual.")

    def _get_save_ready(self) -> Generator:
        """Uses the existing save if the bot was stopped during an attempt, and makes a new one otherwise."""
        if not game_has_started() and is_saved_before_glitch():
            # Stopped on the title screen, on the way back to the save.
            return
        assert_game_has_started(self.name())
        if not _battle_is_pending() and not get_event_flag(YOUNGSTER):
            yield from self._stop_after_loss(self._prepare_save())
            return
        if not is_saved_before_glitch():
            raise BotModeError(
                "The glitch was already started, but there is no in-game save from before it. "
                "Load a save from before both trainers and start the mode again."
            )
        _check_same_game_as_saved()

    def run(self) -> Generator:
        if not context.rom.is_gen1:
            raise BotModeError("The Mew Glitch only works in Red, Blue or Yellow.")
        # The bot may have been restarted during an attempt's battle. The listener handles it.
        self.fights_trainer_battles = True
        # Checked before the battle goes on, so that losing it starts over like in any other attempt.
        self.starts_over_after_loss = (
            get_battle_mode() != 0 and game_has_started() and is_saved_before_glitch() and _is_same_game_as_saved()
        )
        while get_battle_mode() and not self._repeat and not self._lost:
            yield
        if self._caught:
            context.set_manual_mode(notify=False)
            return
        if self.starts_over_after_loss:
            # Checked again: if the bot was restarted while a ball was closing, the listener never saw the
            # encounter, so `_caught` is not set although there is a new Pokémon.
            _check_same_game_as_saved()
        else:
            yield from self._get_save_ready()
            self.starts_over_after_loss = True

        attempts = 0
        failures = 0
        while True:
            yield from self._load_save()
            attempts += 1
            context.message = f"Mew Glitch · Attempt {attempts}"
            try:
                yield from self._stop_after_loss(self._set_up_glitch())
            except BotModeError as error:
                failures += 1
                if failures >= MAX_FAILED_SETUPS:
                    raise
                console.print(f"[yellow]Mew setup failed, trying again from the save. {error}[/]")
                continue
            failures = 0
            yield from self._meet_mew()
            if self._caught:
                context.set_manual_mode(notify=False)
                return
