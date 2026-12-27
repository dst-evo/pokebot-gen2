"""
The trainer tour of 'Start the Game' (Crystal): before the hunt starts, beat every trainer that can be reached without
the first badge, get the phone numbers of those who fight rematches and spend the prize money on Poké Balls.
With `trainers_before_hunt: phone`, it only goes as far as the last phone number (Route 31.)

It stops before Falkner. The road south (Route 32) only opens with his badge, and Sudowoodo blocks Route 36, so these
are all the trainers there are until then. Together they pay ₽1808, as much as 9 Poké Balls. Only Joey and Wade give
their numbers. Psychic Nathan at the Ruins of Alph is left out, his Girafarig is level 26.

A lost battle costs half of the money. So the lead is trained to a few levels above each trainer's strongest Pokémon
first, goes in healthy, and is trained further after a loss. Poison goes on hurting while walking and has cost half the
money on the long way from Wade to the next Pokémon Center, so an Antidote is bought before him.

What is left to do is read from the game (event flags and the phone list), so the tour carries on after a restart.
"""

from dataclasses import dataclass
from io import StringIO
from typing import Callable, Generator

from ruamel.yaml import YAML, YAMLError

from modules.battle_state import BattleOutcome
from modules.console import console
from modules.context import context
from modules.files import write_file
from modules.map_gb import Coordinates, MapKey, map_name_for_key
from modules.memory import get_event_flag
from modules.modes._interface import BotModeError
from ._items import ANTIDOTE, inventory, use_item
from ._mart import (
    MART_ITEMS,
    buy_items,
    buy_poke_balls,
    count_all_balls,
    count_poke_balls,
    read_money,
    walk_to_mart,
)
from ._navigation import is_next_to, navigate_to, talk_to_object
from ._new_game import play_through_script
from ._party import get_lead, lead_needs_healing
from ._pokecenter import heal_in_pokemon_center
from ._pokegear import CONTACT_LIST_SIZE, answer_yes_while_talking, has_phone, read_phone_list
from ._rematch import balls_to_buy
from ._rematch_trainers import REMATCH_TRAINERS, RematchTrainer

# How far the lead has to be above the trainer's strongest Pokémon, and how much further after each loss.
LEVELS_ABOVE_TRAINER = 3
LEVELS_PER_LOSS = 2
# After this many losses against (or failures to talk to) a trainer, the tour goes on without them.
MAX_FAILURES = 3
# The poison bit of a Pokémon's status byte (`PSN` in `constants/battle_constants.asm`.)
STATUS_POISONED = 1 << 3
# Below this HP percentage, the lead is healed before it fights: early on, one bad battle is enough to lose.
MIN_HP_PERCENTAGE = 50


@dataclass(frozen=True)
class TourTrainer:
    name: str
    map_key: MapKey
    # The trainer's `object_event` position.
    position: Coordinates
    beaten_flag: str
    # Level of their strongest Pokémon (`data/trainers/parties.asm`.)
    level: int
    # Whether their Pokémon can poison the lead.
    poisons: bool = False


ROUTE_30: MapKey = (26, 1)
ROUTE_31: MapKey = (26, 2)
SPROUT_TOWER_1F: MapKey = (3, 1)
SPROUT_TOWER_2F: MapKey = (3, 2)
SPROUT_TOWER_3F: MapKey = (3, 3)
VIOLET_GYM: MapKey = (10, 7)

# In the order in which they are visited, which is the order along the way.
TOUR_TRAINERS: tuple[TourTrainer, ...] = (
    TourTrainer("Youngster Joey", ROUTE_30, (2, 28), "EVENT_BEAT_YOUNGSTER_JOEY", 4),
    TourTrainer("Youngster Mikey", ROUTE_30, (5, 23), "EVENT_BEAT_YOUNGSTER_MIKEY", 4),
    TourTrainer("Bug Catcher Don", ROUTE_30, (1, 7), "EVENT_BEAT_BUG_CATCHER_DON", 3),
    TourTrainer("Bug Catcher Wade", ROUTE_31, (21, 13), "EVENT_BEAT_BUG_CATCHER_WADE", 3, poisons=True),
    TourTrainer("Sage Nico", SPROUT_TOWER_2F, (12, 3), "EVENT_BEAT_SAGE_NICO", 3),
    # The way to him leads through the second floor.
    TourTrainer("Sage Chow", SPROUT_TOWER_1F, (3, 5), "EVENT_BEAT_SAGE_CHOW", 3),
    TourTrainer("Sage Edmond", SPROUT_TOWER_2F, (9, 14), "EVENT_BEAT_SAGE_EDMOND", 3),
    TourTrainer("Sage Jin", SPROUT_TOWER_3F, (8, 13), "EVENT_BEAT_SAGE_JIN", 6),
    TourTrainer("Sage Neal", SPROUT_TOWER_3F, (11, 11), "EVENT_BEAT_SAGE_NEAL", 6),
    TourTrainer("Sage Troy", SPROUT_TOWER_3F, (8, 8), "EVENT_BEAT_SAGE_TROY", 7),
    TourTrainer("Elder Li", SPROUT_TOWER_3F, (10, 2), "EVENT_BEAT_SAGE_LI", 10),
    TourTrainer("Bird Keeper Rod", VIOLET_GYM, (7, 6), "EVENT_BEAT_BIRD_KEEPER_ROD", 7),
    TourTrainer("Bird Keeper Abe", VIOLET_GYM, (2, 10), "EVENT_BEAT_BIRD_KEEPER_ABE", 9),
)
_PHONE_TRAINERS = {trainer.beaten_flag: trainer for trainer in REMATCH_TRAINERS}


def tour_trainers() -> tuple[TourTrainer, ...]:
    """:return: The trainers to beat, as set by `trainers_before_hunt`."""
    if context.config.new_game.trainers_before_hunt == "all":
        return TOUR_TRAINERS
    last_phone_trainer = max(
        index for index, trainer in enumerate(TOUR_TRAINERS) if trainer.beaten_flag in _PHONE_TRAINERS
    )
    return TOUR_TRAINERS[: last_phone_trainer + 1]


def lead_is_too_weak_to_fight() -> bool:
    """:return: Whether the lead has to be healed before the next battle, so that it does not cost half the money."""
    lead = get_lead()
    # Any status problem counts, above all poison, which can cost half the money without any battle.
    return lead_needs_healing() or lead is None or lead.hp_percentage < MIN_HP_PERCENTAGE or lead.status != 0


class TrainerTour:
    def __init__(self, train: Callable[[int], Generator]):
        """:param train: Trains the lead up to the level it is given."""
        self._train = train
        self._failures: dict[str, int] = {}
        self._lost = False
        self._has_shopped = False
        self._has_bought_antidote = False

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        self._lost = outcome is BattleOutcome.Lost

    def next_step(self) -> Generator | None:
        """:return: What to do next, or `None` once the tour is over."""
        lead = get_lead()
        if lead is not None and lead.status & STATUS_POISONED and inventory().get(ANTIDOTE, 0) > 0:
            return self._cure(lead.index)
        trainer = self._next_number()
        if trainer is not None:
            return self._get_number(trainer)
        trainer = self._next_opponent()
        if trainer is not None:
            if self._needs_antidote():
                return self._buy_antidote()
            level = self.required_level(trainer)
            if lead is not None and lead.level < level:
                return self._train(level)
        if lead_is_too_weak_to_fight():
            return heal_in_pokemon_center(while_interrupted=play_through_script)
        if trainer is not None:
            return self._fight(trainer)
        if not self._has_shopped and self._balls_to_buy() > 0:
            return self._shop()
        return None

    def required_level(self, trainer: TourTrainer) -> int:
        return trainer.level + LEVELS_ABOVE_TRAINER + LEVELS_PER_LOSS * self._failures.get(trainer.name, 0)

    def _was_given_up(self, key: str) -> bool:
        return self._failures.get(key, 0) >= MAX_FAILURES

    def _add_failure(self, key: str, what: str) -> None:
        self._failures[key] = self._failures.get(key, 0) + 1
        console.print(f"[yellow]{what}[/]")
        if self._was_given_up(key):
            console.print(f"[yellow]That was attempt {MAX_FAILURES}. Going on without it.[/]")

    # ---- battles ----

    def _next_opponent(self) -> TourTrainer | None:
        for trainer in tour_trainers():
            if not get_event_flag(trainer.beaten_flag) and not self._was_given_up(trainer.name):
                return trainer
        return None

    def _fight(self, trainer: TourTrainer) -> Generator:
        console.print(f"[cyan]Going to fight {trainer.name} ({map_name_for_key(trainer.map_key)}).[/]")
        self._lost = False

        def should_stop() -> bool:
            # Other trainers on the way may have left the lead too weak for this one.
            return self._lost or get_event_flag(trainer.beaten_flag) or lead_is_too_weak_to_fight()

        try:
            # Most trainers see the player first and start the battle themselves.
            yield from navigate_to(
                lambda node: is_next_to(node, trainer.map_key, trainer.position),
                trainer.name,
                stop_condition=should_stop,
                while_interrupted=play_through_script,
            )
            if should_stop():
                if self._lost:
                    self._add_failure(trainer.name, f"Lost on the way to {trainer.name}. Training some more.")
                return
            yield from talk_to_object(
                trainer.map_key, trainer.position, trainer.name, while_interrupted=play_through_script
            )
        except BotModeError as error:
            self._add_failure(trainer.name, f"Could not get to {trainer.name} ({error})")
            return
        yield from play_through_script()
        if get_event_flag(trainer.beaten_flag):
            return
        if self._lost:
            self._add_failure(trainer.name, f"Lost to {trainer.name}. Training some more.")
        else:
            self._add_failure(trainer.name, f"{trainer.name} did not fight.")

    # ---- poison ----

    def _needs_antidote(self) -> bool:
        return (
            not self._has_bought_antidote
            and any(trainer.poisons and not get_event_flag(trainer.beaten_flag) for trainer in tour_trainers())
            and inventory().get(ANTIDOTE, 0) == 0
            and read_money() >= MART_ITEMS[ANTIDOTE][1]
        )

    def _buy_antidote(self) -> Generator:
        self._has_bought_antidote = True
        console.print("[cyan]Walking to the Poké Mart to buy an Antidote.[/]")
        try:
            yield from walk_to_mart(while_interrupted=play_through_script)
            yield from buy_items({ANTIDOTE: 1})
        except BotModeError as error:
            console.print(f"[yellow]Could not buy an Antidote ({error}).[/]")

    @staticmethod
    def _cure(party_index: int) -> Generator:
        console.print("[cyan]Using an Antidote.[/]")
        yield from use_item(ANTIDOTE, party_index)

    # ---- phone numbers ----

    @staticmethod
    def _number_key(trainer: RematchTrainer) -> str:
        return f"{trainer.name}'s number"

    def _next_number(self) -> RematchTrainer | None:
        if not has_phone():
            return None
        phone_list = read_phone_list()
        if len(phone_list) >= CONTACT_LIST_SIZE:
            return None
        for tour_trainer in TOUR_TRAINERS:
            trainer = _PHONE_TRAINERS.get(tour_trainer.beaten_flag)
            if (
                trainer is not None
                and trainer.phone_id not in phone_list
                and get_event_flag(trainer.beaten_flag)
                and not self._was_given_up(self._number_key(trainer))
            ):
                return trainer
        return None

    def _get_number(self, trainer: RematchTrainer) -> Generator:
        console.print(f"[cyan]Asking {trainer.name} for their number.[/]")
        try:
            yield from talk_to_object(
                trainer.map_key, trainer.position, trainer.name, while_interrupted=play_through_script
            )
            yield from answer_yes_while_talking()
        except BotModeError as error:
            self._add_failure(self._number_key(trainer), f"Could not talk to {trainer.name} ({error})")
            return
        if trainer.phone_id in read_phone_list():
            console.print(f"[cyan]{trainer.name} is in the phone now.[/]")
        else:
            self._add_failure(self._number_key(trainer), f"{trainer.name} did not give their number.")

    # ---- shopping ----

    @staticmethod
    def _balls_to_buy() -> int:
        return balls_to_buy(
            count_all_balls(), count_poke_balls(), read_money(), context.config.rematch.poke_balls_target
        )

    def _shop(self) -> Generator:
        self._has_shopped = True
        try:
            yield from buy_poke_balls(self._balls_to_buy(), while_interrupted=play_through_script)
        except BotModeError as error:
            console.print(f"[yellow]Could not buy Poké Balls ({error}).[/]")


def turn_on_rematch_round() -> None:
    """
    Turns the rematch round on for the hunt that follows, and for later starts of the bot. It is only saved for this
    profile (in its own `rematch.yml`), the settings that other profiles share stay as they are.
    """
    config = context.config.rematch
    if config.enable:
        return
    context.config.rematch = config.model_copy(update={"enable": True})
    own_file = context.profile.path / config.filename
    shared_file = context.profile.path.parent / config.filename
    yaml = YAML()
    try:
        source = own_file if own_file.is_file() else shared_file
        settings = (yaml.load(source.read_text(encoding="utf-8")) if source.is_file() else None) or {}
        settings["enable"] = True
        text = StringIO()
        yaml.dump(settings, text)
        # Replaces the file in one go: a failed write must not cost the player their settings.
        if not write_file(own_file, text.getvalue()):
            raise OSError(f"could not write {own_file.name}")
    except (OSError, YAMLError) as error:
        console.print(f"[yellow]The rematch round is only on until the bot is restarted ({error}).[/]")
        return
    console.print(f"[cyan]Turned the rematch round on for this profile ({own_file.name}).[/]")
