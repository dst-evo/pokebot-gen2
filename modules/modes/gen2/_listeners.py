"""
Bot listeners for Gen 2 (Crystal).

For now this only contains the battle listener, which detects wild encounters, logs them to
the stats database, checks them for shininess (via DVs) and runs away from anything that
should not be kept.
"""

from typing import Generator

from modules.battle_state import BattleOutcome, EncounterType
from modules.console import console
from modules.clock_gen2 import get_game_time, get_time_of_day, set_time_of_day
from modules.context import context
from modules.encounter import EncounterInfo, EncounterValue, handle_encounter, log_encounter
from modules.memory import GameState, read_symbol
from modules.modes._interface import BattleAction, BotListener, BotMode, BotModeError, FrameInfo
from modules.plugins import plugin_battle_started, plugin_wild_encounter_visible, plugin_battle_ended
from modules.pokemon_gen2 import BATTLE_TYPE_FORCE_SHINY, get_battle_type, get_wild_opponent
from modules.recovery import running_recovery
from modules.stats_trainer_log import TrainerFight
from .bug_contest import BugContestMode
from ._catch import catch_wild_battle, finish_interrupted_catch, stop_if_storage_is_full
from ._flee import run_away_from_wild_battle
from ._navigation import player_can_move
from ._storage import get_current_box_count, get_party_count
from ._trainer_log import describe_trainer_fight, log_trainer_fight, settle_attempt_fights
from ._util import get_battle_menu_cursor, get_battle_mode, screen_contains_text

BATTLE_MODE_WILD = 1
BATTLE_MODE_TRAINER = 2

# `wBattleType` in the Safari Zone of the Gen 1 games.
GEN1_BATTLE_TYPE_SAFARI = 2

# wBattleResult values (`constants/battle_constants.asm`); the upper two bits are flags.
BATTLE_RESULT_WIN = 0
BATTLE_RESULT_LOSE = 1
BATTLE_RESULT_DRAW = 2
BATTLE_RESULT_MASK = 0x3F


def get_last_battle_outcome(ran_away: bool) -> BattleOutcome:
    result = read_symbol("wBattleResult", size=1)[0] & BATTLE_RESULT_MASK
    if result == BATTLE_RESULT_WIN:
        return BattleOutcome.Won
    if result == BATTLE_RESULT_LOSE:
        return BattleOutcome.Lost
    # Crystal records a successful escape as a draw.
    return BattleOutcome.RanAway if ran_away else BattleOutcome.Draw


# Parts of the texts that the game shows when a wild battle starts, see `data/text/battle.asm`
# in pokecrystal: 'Wild X appeared!', 'The hooked X attacked!' (fishing) and 'X fell out of
# the tree!' (Headbutt). The fishing text waits for a button press before it scrolls to its
# last line, so its first line is used.
BATTLE_INTRO_TEXTS = ("appeared!", "The hooked", "of the tree!")


def is_battle_intro_text_visible() -> bool:
    return any(screen_contains_text(text, from_row=12) for text in BATTLE_INTRO_TEXTS)


def is_safari_battle() -> bool:
    return context.rom is not None and context.rom.is_gen1 and get_battle_type() == GEN1_BATTLE_TYPE_SAFARI


def bot_mode_fights_trainers(bot_mode: BotMode | None) -> bool:
    return bot_mode is not None and (
        getattr(bot_mode, "fights_trainer_battles", False)
        or (getattr(bot_mode, "is_hunting_mode", False) and context.config.battle.trainer_battles == "fight")
    )


def may_use_healing_items(bot_mode: BotMode | None) -> bool:
    setting = context.config.battle.trainer_healing_items
    if setting == "except_rematches":
        rematch_round = getattr(bot_mode, "rematch_round", None)
        return rematch_round is None or not rematch_round.running
    return setting == "always"


class Gen2BattleListener(BotListener):
    # The intro text comes up about 300 frames after the start of a battle. If neither it nor the
    # battle menu has been seen after this many, the battle was already under way when the bot
    # started (or a save state was loaded), so they may never come up.
    FRAMES_UNTIL_RESUME = 600

    def __init__(self):
        self._in_battle = False
        self._handled_start_of_battle = False
        self._frames_without_start = 0
        self._resume_handler: Generator | None = None
        self._encounter: EncounterInfo | None = None
        self._trainer_announced = False
        self._action: BattleAction | None = None
        self._caught_before = 0
        self._is_safari_battle = False
        self._battle_owner: str | None = None
        self._fighting_trainer = False
        self._trainer_fight: TrainerFight | None = None

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        battle_mode = get_battle_mode()

        if not self._in_battle and battle_mode != 0:
            self._in_battle = True
            self._handled_start_of_battle = False
            self._frames_without_start = 0
            self._resume_handler = None
            self._encounter = None
            self._action = None
            self._battle_owner = None
            self._fighting_trainer = False
            self._trainer_fight = None

        elif self._in_battle and battle_mode == 0:
            self._in_battle = False
            self._handled_start_of_battle = False
            if self._trainer_announced or self._fighting_trainer:
                self._trainer_announced = False
                trainer_outcome = get_last_battle_outcome(ran_away=False)
                self._dispatch(plugin_battle_ended(trainer_outcome))
            if self._fighting_trainer:
                self._fighting_trainer = False
                result = BattleOutcome.Won if trainer_outcome == BattleOutcome.Won else BattleOutcome.Lost
                console.print(f"[cyan]{result.name} the trainer battle.[/]")
                log_trainer_fight(self._trainer_fight, result)
                if bot_mode is not None:
                    bot_mode.on_trainer_battle_ended(result)
            if self._encounter is not None:
                outcome = get_last_battle_outcome(ran_away=self._action == BattleAction.RunAway)
                if isinstance(bot_mode, BugContestMode) and bot_mode.confirm_catch(self._encounter.pokemon):
                    outcome = BattleOutcome.Caught
                elif get_party_count() + get_current_box_count() > self._caught_before:
                    outcome = BattleOutcome.Caught
                elif self._is_safari_battle and self._action is BattleAction.Catch:
                    # Nothing can faint in the Safari Zone, so a Pokémon that was not caught got away.
                    outcome = BattleOutcome.OpponentFled
                elif (
                    outcome is BattleOutcome.Draw
                    and self._action is BattleAction.Catch
                    and self._encounter.type is EncounterType.Roamer
                ):
                    # The games report a fleeing roamer as a draw. The dashboard distinguishes the two.
                    outcome = BattleOutcome.OpponentFled
                self._finish_wild_battle(bot_mode, outcome)
            self._encounter = None

        elif self._handled_start_of_battle and context.bot_mode != self._battle_owner:
            # Changing modes discards the active generator. Starting a new one inside a bag,
            # catch animation or move menu could press the wrong button or wait forever.
            if context.bot_mode != "Manual":
                context.message = "Battle interrupted. Finish this battle in Manual before restarting a bot mode."
                context.set_manual_mode()
            self._battle_owner = "Manual"

        # The opponent's data (`wEnemyMon`) is generated before the battle intro. Once the
        # intro text (or, failing that, the battle menu) is on screen, it is definitely
        # complete. In case of a shiny, the sparkle animation has played by then.
        elif (
            self._in_battle
            and not self._handled_start_of_battle
            and (is_battle_intro_text_visible() or get_battle_menu_cursor() is not None)
        ):
            self._handled_start_of_battle = True
            self._battle_owner = context.bot_mode
            if battle_mode == BATTLE_MODE_WILD:
                self._handle_wild_encounter(bot_mode)
            else:
                self._trainer_announced = True
                if context.bot_mode != "Manual":
                    self._handle_trainer_battle(bot_mode)
                self._dispatch(plugin_battle_started(None))

        elif self._in_battle and not self._handled_start_of_battle:
            self._frames_without_start += 1
            if self._frames_without_start >= self.FRAMES_UNTIL_RESUME and context.bot_mode != "Manual":
                self._resume_battle(battle_mode)

    def _finish_wild_battle(self, bot_mode: BotMode | None, outcome: BattleOutcome) -> None:
        self._log_end_of_battle(outcome)
        self._dispatch(plugin_battle_ended(outcome))
        # There is no mode if the bot was switched to Manual during the battle.
        may_stop = not (self._action is BattleAction.Catch and outcome is BattleOutcome.Caught)
        try:
            if bot_mode is not None:
                bot_mode.on_battle_ended(outcome)
        finally:
            # Switching to manual mode here would cancel the save after a catch. The catch
            # controller checks the space itself once it is done.
            if may_stop:
                stop_if_storage_is_full()

    def _log_end_of_battle(self, outcome: BattleOutcome) -> None:
        recovery = running_recovery()
        if recovery is not None and (outcome is BattleOutcome.Caught or self._encounter.recovery_id is not None):
            # The catch controller saves the game. It has been dropped if the mode was changed in the meantime.
            needs_save = (
                outcome is BattleOutcome.Caught
                and self._action is BattleAction.Catch
                and self._battle_owner == context.bot_mode != "Manual"
                and context.config.battle.save_after_catching
            )
            recovery.on_encounter_ended(self._encounter, outcome, needs_save)
        context.stats.log_end_of_battle(outcome, self._encounter)
        if recovery is not None:
            recovery.on_encounter_recorded()
        if outcome is BattleOutcome.Caught:
            # No bot mode resets the game after a catch, so the battles that led to it count.
            settle_attempt_fights()

    @staticmethod
    def _dispatch(event: Generator) -> None:
        # Synchronous callbacks run even in Manual. Any requested delay goes above the
        # battle controller, so mode changes also cancel pending plugin inputs.
        try:
            next(event)
        except StopIteration:
            return
        if context.bot_mode != "Manual":
            context.controller_stack.append(event)
        else:
            event.close()

    def _stop_for_trainer_battle(self) -> None:
        context.message = "A trainer battle started, which this bot mode does not fight."
        console.print("[yellow]Trainer battle detected, switching to manual mode.[/]")
        context.set_manual_mode()

    def _handle_trainer_battle(self, bot_mode: BotMode) -> None:
        if bot_mode_fights_trainers(bot_mode):
            from ._trainer_battle import fight_trainer_battle

            console.print("[cyan]Trainer battle, fighting it.[/]")
            self._fighting_trainer = True
            # A Mew Glitch attempt that ends with a reset undoes its battles.
            self._trainer_fight = describe_trainer_fight(
                may_be_undone=getattr(bot_mode, "starts_over_after_loss", False)
            )
            # Modes that require battles (including rematches) own their loss handling.
            recover = not getattr(bot_mode, "fights_trainer_battles", False)
            context.controller_stack.append(
                fight_trainer_battle(recover=recover, use_items=may_use_healing_items(bot_mode))
            )
        else:
            self._stop_for_trainer_battle()

    def _resume_battle(self, battle_mode: int) -> None:
        if battle_mode == BATTLE_MODE_TRAINER:
            self._handled_start_of_battle = True
            self._battle_owner = context.bot_mode
            self._trainer_announced = True
            self._handle_trainer_battle(context.bot_mode_instance)
            self._dispatch(plugin_battle_started(None))
        elif self._resume_handler is None or self._resume_handler not in context.controller_stack:
            # Changing the bot mode drops the handler, in which case it is started again.
            from ._battle import resume_wild_battle

            self._resume_handler = resume_wild_battle()
            context.controller_stack.append(self._resume_handler)

    def _handle_wild_encounter(self, bot_mode: BotMode) -> None:
        opponent = get_wild_opponent()
        encounter = EncounterInfo.create(opponent)
        self._encounter = encounter
        self._caught_before = get_party_count() + get_current_box_count()
        # Read now, because the game clears the battle type when the battle ends.
        self._is_safari_battle = is_safari_battle()

        if opponent.is_shiny and get_battle_type() == BATTLE_TYPE_FORCE_SHINY:
            console.print("[yellow]This is a guaranteed shiny (e.g. the Red Gyarados).[/]")

        action = bot_mode.on_battle_started(encounter)
        if action is None:
            action = handle_encounter(encounter)
        encounter.battle_action = action if isinstance(action, BattleAction) else None
        self._action = action

        controller_index = len(context.controller_stack)
        stop_request = None
        if not encounter.is_repeat:
            try:
                self._dispatch(self._announce_wild_battle(encounter))
            except BotModeError as error:
                stop_request = error

        # `handle_encounter()` leaves logging to the battle listener while a battle is active.
        log_encounter(encounter)
        if stop_request is not None:
            raise stop_request

        recovery = running_recovery()
        if recovery is not None and (encounter.is_of_interest or action is BattleAction.Catch):
            recovery.on_encounter_started(encounter)

        if context.bot_mode == "Manual" or action == BattleAction.CustomAction:
            return
        elif action == BattleAction.RunAway:
            context.controller_stack.insert(controller_index, run_away_from_wild_battle())
        elif action == BattleAction.Fight:
            from ._battle import fight_wild_battle

            context.controller_stack.insert(
                controller_index, fight_wild_battle(getattr(bot_mode, "training_target", None))
            )
        elif action == BattleAction.Catch:
            # Shinies and custom filter matches that get away are worth stopping for.
            may_flee = encounter.value is EncounterValue.Roamer
            if isinstance(bot_mode, BugContestMode) and bot_mode.in_contest:
                controller = bot_mode.throw_park_balls(encounter.pokemon)
            else:
                controller = catch_wild_battle(
                    may_flee=may_flee,
                    max_balls=getattr(bot_mode, "catch_ball_limit", None),
                    on_give_up=self._on_catch_given_up,
                )
            context.controller_stack.insert(controller_index, controller)
        else:
            context.message = f"{opponent.species_name_for_stats} should be fought, please do it manually."
            context.set_manual_mode()

    def _on_catch_given_up(self) -> None:
        # From here on it is an escape, which the game itself records as a draw.
        self._action = BattleAction.RunAway
        if self._encounter is not None:
            self._encounter.battle_action = BattleAction.RunAway

    @staticmethod
    def _announce_wild_battle(encounter: EncounterInfo) -> Generator:
        yield from plugin_battle_started(encounter)
        yield from plugin_wild_encounter_visible(encounter)


class Gen2RecoveryListener(BotListener):
    """
    Notes the position of the game while the player stands around in the overworld, and saves the game if the bot
    crashed after a catch but before it could (see `modules/recovery.py`.)
    """

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        recovery = running_recovery()
        if recovery is None:
            return
        if get_battle_mode() == 0:
            recovery.may_replay_a_battle = False
        if recovery.save_is_missing and context.bot_mode != "Manual":
            recovery.save_is_missing = False
            context.controller_stack.append(finish_interrupted_catch())
        recovery.on_frame(lambda: self._is_safe(bot_mode), self._warn)

    @staticmethod
    def _is_safe(bot_mode: BotMode | None) -> bool:
        return player_can_move() and getattr(bot_mode, "can_resume_from_here", True) is True

    @staticmethod
    def _warn(message: str) -> None:
        # In Manual mode, a menu can stay open for as long as the player likes.
        if context.bot_mode != "Manual":
            console.print(f"[yellow]{message}[/]")


class Gen2ClockListener(BotListener):
    """
    Applies the `gen2_time_of_day` setting from `clock.yml` once the player is in the overworld,
    and again whenever the setting changes.

    Bot listeners are recreated when the emulator is reset, so this also runs after every soft
    reset. With a stopped clock that changes nothing, because the game reads the same time.
    """

    # The game reads the RTC on its own schedule, so the result is checked a little later.
    FRAMES_UNTIL_CHECK = 120
    MAX_ATTEMPTS = 3

    def __init__(self):
        self._applied_setting: str | None = None
        self._frames_until_check: int | None = None
        self._attempts = 0

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        setting = context.config.clock.gen2_time_of_day
        if frame.game_state != GameState.OVERWORLD:
            return

        if setting != self._applied_setting:
            set_time_of_day(setting)
            self._applied_setting = setting
            self._attempts = 1
            self._frames_until_check = self.FRAMES_UNTIL_CHECK if setting != "real" else None
            return

        if self._frames_until_check is None:
            return
        self._frames_until_check -= 1
        if self._frames_until_check > 0:
            return

        hours, minutes = get_game_time()
        if get_time_of_day(hours) == setting:
            self._frames_until_check = None
            console.print(f"[cyan]Clock stopped at {hours:02d}:{minutes:02d} ({setting}).[/]")
        elif self._attempts < self.MAX_ATTEMPTS:
            # mGBA's RTC and the game's clock can be off by a bit; adjust from the new reading.
            set_time_of_day(setting)
            self._attempts += 1
            self._frames_until_check = self.FRAMES_UNTIL_CHECK
        else:
            self._frames_until_check = None
            console.print(f"[yellow]Could not move the clock to the {setting}, it shows {hours:02d}:{minutes:02d}.[/]")
