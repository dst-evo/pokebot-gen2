"""
The rematch round (Crystal): while a hunting mode runs, the bot earns the money it needs for
Poké Balls by fighting phone rematches, picks up the evolution stones that some trainers give,
keeps its phone contacts useful, buys Poké Balls and walks (or flies) back to the hunting spot.
See `docs/rematch-round-plan.md`.

Game facts this relies on (pokecrystal):

- A trainer who asks for a battle sets their bit in `wDailyRematchFlags`
  (`ENGINE_*_READY_FOR_REMATCH`). Talking to them with the bit set starts the rematch, and a
  won rematch clears it. All bits are cleared at midnight (`CheckDailyResetTimer`).
- That happens when they call (at random), or when the player calls them on their weekday at their
  time of day (`engine/phone/scripts/*.asm`). That slot works once a day
  (`wDailyPhoneTimeOfDayFlags`, same bit as the rematch flag.)
- Alan, Dana, Gina and Tully give evolution stones (`wDailyPhoneItemFlags`). Their scripts check
  the rematch bit first, so with both set they have to be talked to twice.
- The phone holds 10 contacts. A beaten trainer who is not in the phone asks for the player's
  number when talked to again.
- Calls only happen if the RTC is running and the map has phone service.

When the round runs:

- `rounds_per_day` times a day, at even intervals with the last one shortly before midnight (when the
  game clears the flags). It only leaves the spot if a trainer waits, a stone or a phone number can
  be collected, or a berry tree in reach bears fruit. If nothing does, it goes as soon as something does.
- At once, to buy Poké Balls when fewer than `poke_balls_minimum` are left, or to fight waiting
  trainers when money is too short to buy that many.
- Registered trainers are called in their weekly slot, right where the bot hunts.
- Trainers and trees further away than `max_walk_steps` (flying to a fly point counts as some
  steps) are left alone; the others are visited in order of prize money per step.
"""

from dataclasses import dataclass
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.clock_gen2 import get_game_time, get_time_of_day
from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, Direction, MapKey, gen2_map_has_phone_service, map_name_for_key
from modules.memory import get_event_flag, read_symbol
from modules.modes._interface import BotModeError
from ._berries import FRUIT_TREES, FruitTree, pick_fruit, trees_with_fruit
from ._fly import leave_building_for_flight, plan_route, reachable_flypoints, travel_to, travel_to_location
from ._items import ANTIDOTE, PSNCUREBERRY, inventory, use_item
from ._mart import (
    MAX_ITEM_STACK,
    POKE_BALL_PRICE,
    buy_poke_balls,
    count_all_balls,
    count_poke_balls,
    find_mart_destination,
    read_money,
)
from ._navigation import (
    current_node,
    face_direction,
    find_pokemon_center_destination,
    is_next_to,
    path_length_to,
    talk_to_object,
    wait_until_player_can_move,
)
from ._partner import let_strongest_lead
from ._party import STATUS_POISONED, PartyMon, get_party, lead_needs_healing
from ._pokecenter import heal_in_pokemon_center
from ._pokegear import CONTACT_LIST_SIZE, answer_yes_while_talking, call_contact, delete_contact, has_phone
from ._rematch_trainers import (
    REMATCH_TRAINERS,
    TRAINERS_BY_PHONE_ID,
    WEEKDAY_NAMES,
    RematchTrainer,
    flag_is_set,
    rematch_payout,
)

MINUTES_PER_DAY = 24 * 60
# The last round of the day starts this long before the game clears the flags at midnight.
MINUTES_BEFORE_MIDNIGHT = 15
# What a visit costs besides walking (talking, the battle), counted in steps.
VISIT_OVERHEAD_IN_STEPS = 20
# A gift (an evolution stone sells for ₽1050 and costs ₽2100) is worth a visit like this much prize money.
GIFT_VALUE = 2100
# What a berry sells for. This makes trees the last stop, so waiting trainers come first.
FRUIT_VALUE = 5
# A new contact replaces a registered trainer only if it is worth this much more (so that the
# phone does not keep changing.)
REPLACEMENT_MARGIN = 1.25


@dataclass(frozen=True)
class Visit:
    trainer: RematchTrainer
    rematch: bool
    gift: bool
    # Talk to them to get their number.
    register: bool = False


def ball_supply(balls: int, money: int) -> int:
    """:return: How many balls the player has, plus how many their money buys."""
    return balls + money // POKE_BALL_PRICE


def needs_money_urgently(balls: int, money: int, poke_balls_minimum: int) -> bool:
    return ball_supply(balls, money) < poke_balls_minimum


def wants_to_shop(balls: int, money: int, poke_balls_minimum: int, shopping_possible: bool) -> bool:
    return shopping_possible and balls < poke_balls_minimum and money >= POKE_BALL_PRICE


def get_pending_visits(
    phone_list: bytes, rematch_flags: bytes, item_flags: bytes, skipped: set[tuple[str, str]] | None = None
) -> list[Visit]:
    """
    :param skipped: (trainer name, "rematch" or "gift") pairs that are not to be visited for now.
    :return: The registered trainers who wait for a rematch or have a gift ready.
    """
    skipped = skipped or set()
    visits = []
    for trainer in REMATCH_TRAINERS:
        if trainer.phone_id not in phone_list:
            continue
        rematch_waiting = flag_is_set(rematch_flags, trainer.rematch_bit)
        rematch = rematch_waiting and (trainer.name, "rematch") not in skipped
        gift = (
            trainer.gift_bit is not None
            and flag_is_set(item_flags, trainer.gift_bit)
            and (trainer.name, "gift") not in skipped
            # Talking to the trainer would start the skipped rematch before handing over the gift.
            and not (rematch_waiting and (trainer.name, "rematch") in skipped)
        )
        if rematch or gift:
            visits.append(Visit(trainer, rematch, gift))
    return visits


def is_call_due(
    trainer: RematchTrainer, weekday: int, hours: int, rematch_flags: bytes, called_flags: bytes, item_flags: bytes
) -> bool:
    """:return: Whether calling the trainer now would set up a rematch."""
    if weekday != trainer.call_weekday or get_time_of_day(hours) != trainer.call_time:
        return False
    if flag_is_set(rematch_flags, trainer.rematch_bit) or flag_is_set(called_flags, trainer.rematch_bit):
        return False
    # With a gift waiting, the call is about the gift (`.HasItem` in the trainer's callee script.)
    return trainer.gift_bit is None or not flag_is_set(item_flags, trainer.gift_bit)


def latest_round_time(minutes: int, rounds_per_day: int) -> int | None:
    """
    :param minutes: The time of day, in minutes since midnight.
    :return: When the latest scheduled round of this day was due (with 4 a day: 5:45, 11:45, 17:45 or
             23:45), also in minutes. `None` before the first one.
    """
    interval = MINUTES_PER_DAY / rounds_per_day
    times = [round(interval * number) - MINUTES_BEFORE_MIDNIGHT for number in range(1, rounds_per_day + 1)]
    return max((time for time in times if time <= minutes), default=None)


def should_start_round(scheduled: bool, urgent: bool, rematches: int, other_stops: int, shopping: bool) -> bool:
    """
    :param scheduled: Whether it is time for one of the day's rounds.
    :param urgent: Whether the balls plus what the money buys are below the minimum.
    :param rematches: How many registered trainers within reach wait for a rematch.
    :param other_stops: How many gifts, phone numbers and berries can be collected within reach.
    """
    if shopping or (urgent and rematches > 0):
        return True
    return scheduled and rematches + other_stops > 0


def needs_poison_cure(party: list[PartyMon]) -> bool:
    """
    :return: Whether poison could cost the player half their money: the only Pokémon left standing is
             poisoned. With another one standing, the player does not black out when it faints.
    """
    standing = [mon for mon in party if not mon.is_egg and not mon.has_fainted]
    return len(standing) == 1 and bool(standing[0].status & STATUS_POISONED)


def balls_to_buy(balls: int, poke_balls: int, money: int, target: int) -> int:
    """
    :param balls: How many balls the player has in total.
    :param poke_balls: How many of them are Poké Balls (a bag slot holds at most 99.)
    :return: How many Poké Balls to buy to reach `target`.
    """
    return max(0, min(target - balls, money // POKE_BALL_PRICE, MAX_ITEM_STACK - poke_balls))


def contact_value(trainer: RematchTrainer, payout: int, cost: int | None) -> float:
    """:return: Prize money per step for a trainer `cost` steps away (0 if out of reach.)"""
    if cost is None:
        return 0.0
    return payout / (cost + VISIT_OVERHEAD_IN_STEPS)


def plan_contacts(
    registered: list[int],
    candidates: list[tuple[RematchTrainer, float]],
    values: dict[int, float],
) -> list[tuple[RematchTrainer, RematchTrainer | None]]:
    """
    Decides which beaten trainers to add to the phone, and whom to delete for them.

    :param registered: Phone IDs in the phone.
    :param candidates: Beaten trainers who are not in the phone (and can be reached), with their value.
    :param values: The value of each registered rematch trainer, by phone ID.
    :return: (trainer to add, registered trainer to delete first or `None`) pairs.
    """
    free = CONTACT_LIST_SIZE - len(registered)
    deletable = sorted(
        (
            TRAINERS_BY_PHONE_ID[phone_id]
            for phone_id in registered
            if phone_id in TRAINERS_BY_PHONE_ID and not TRAINERS_BY_PHONE_ID[phone_id].keep_in_phone
        ),
        key=lambda trainer: values.get(trainer.phone_id, 0.0),
    )
    plan: list[tuple[RematchTrainer, RematchTrainer | None]] = []
    for trainer, value in sorted(candidates, key=lambda entry: (not entry[0].keep_in_phone, -entry[1])):
        if free > 0:
            plan.append((trainer, None))
            free -= 1
            continue
        if len(deletable) == 0:
            break
        weakest = deletable[0]
        if trainer.keep_in_phone or value > values.get(weakest.phone_id, 0.0) * REPLACEMENT_MARGIN:
            plan.append((trainer, weakest))
            deletable.pop(0)
        else:
            break
    return plan


def read_phone_list() -> bytes:
    return read_symbol("wPhoneList", size=CONTACT_LIST_SIZE)


def read_rematch_flags() -> bytes:
    return read_symbol("wDailyRematchFlags", size=4)


def read_phone_item_flags() -> bytes:
    return read_symbol("wDailyPhoneItemFlags", size=4)


def read_called_flags() -> bytes:
    return read_symbol("wDailyPhoneTimeOfDayFlags", size=4)


def read_day() -> int:
    """:return: The game's day counter (it starts over after 20 weeks.)"""
    return read_symbol("wCurDay", size=1)[0]


def read_weekday() -> int:
    return read_day() % 7


def registered_trainers(phone_list: bytes) -> list[RematchTrainer]:
    return [trainer for trainer in REMATCH_TRAINERS if trainer.phone_id in phone_list]


def _next_to(target: RematchTrainer | FruitTree):
    return lambda node: is_next_to(node, target.map_key, target.position)


class RematchRound:
    """
    Used by the hunting modes: they call `set_up()` once, check `wants_to_start()` whenever the
    player is in control, and then run `run()` and walk back to their spot. While the round
    runs (`running`), the mode lets the battle listener fight trainer battles, and passes the
    result on to `on_trainer_battle_ended()`.
    """

    def __init__(self):
        self.enabled = False
        self.running = False
        self._shopping_possible = False
        self._phone_service = False
        self._flies_from_spot = False
        # (trainer or tree name, "rematch"/"gift"/"register"/"fruit") pairs that are skipped until the game
        # clears that flag (or until the next day, for "register" and "fruit"), after a lost battle, a full bag, or a
        # visit that did not work out.
        self._skipped: set[tuple[str, str]] = set()
        self._skipped_until_next_day: int | None = None
        # The last scheduled round that was made, as (day, minutes since midnight.)
        self._last_scheduled_round: tuple[int, int] | None = None
        self._last_outcome: BattleOutcome | None = None
        # Trainers called today, as (day, name): a call is not repeated even if it did not work. This is
        # the day counter and not the weekday, as each trainer is only ever called on the same weekday.
        self._called: set[tuple[int, str]] = set()
        # How far each trainer is from the hunting spot (`None`: further than `max_walk_steps`.)
        self._costs_from_spot: dict[str, int | None] = {}
        self._trees_in_reach: list[FruitTree] = []

    # ---- set-up ----

    def set_up(self, spot_map: MapKey) -> None:
        """Checks the settings and the surroundings and says what will not work."""
        self.enabled = False
        config = context.config.rematch
        if not config.enable:
            return
        if not context.rom.is_crystal:
            console.print("[yellow]The rematch round only works in Pokémon Crystal, it is turned off.[/]")
            return

        self._phone_service = gen2_map_has_phone_service(spot_map)
        if context.config.clock.gen2_time_of_day != "real":
            console.print(
                "[yellow]Rematch round: the game clock is stopped (Time of day is not 'Real time'), "
                "so there are no scheduled rounds. Only Poké Balls will be bought.[/]"
            )
        elif not has_phone():
            console.print(
                "[yellow]Rematch round: the player has no Pokégear phone yet, so no trainers will be visited.[/]"
            )
        elif not self._phone_service:
            console.print(
                f"[yellow]Rematch round: there is no phone service in {map_name_for_key(spot_map)}, "
                "so the bot cannot call trainers from here (it still visits those who call.)[/]"
            )

        if path_length_to(find_pokemon_center_destination) is None:
            console.print("[yellow]Rematch round: no Pokémon Center can be reached on foot, it is turned off.[/]")
            return
        self._shopping_possible = path_length_to(find_mart_destination) is not None
        if not self._shopping_possible:
            console.print("[yellow]Rematch round: no Poké Mart can be reached on foot, so no balls will be bought.[/]")
        self._measure_distances()
        self.enabled = True
        reachable = [name for name, cost in self._costs_from_spot.items() if cost is not None]
        console.print(
            "[cyan]Rematch round is on.[/]"
            + (f" [cyan]Trainers within reach: {', '.join(reachable)}.[/]" if reachable else "")
        )

    def _measure_distances(self) -> None:
        """Works out how far the beaten trainers are from the spot (walking or flying.)"""
        self._costs_from_spot = {}
        max_cost = context.config.rematch.max_walk_steps
        start = current_node()
        flypoints = reachable_flypoints()
        self._flies_from_spot = bool(flypoints)
        phone_list = read_phone_list()
        for trainer in REMATCH_TRAINERS:
            if trainer.phone_id not in phone_list and not get_event_flag(trainer.beaten_flag):
                continue
            route = plan_route(
                _next_to(trainer), f"trainer {trainer.name}", max_cost=max_cost, start=start, flypoints=flypoints
            )
            self._costs_from_spot[trainer.short_name] = route.cost if route is not None else None
        self._trees_in_reach = []
        if context.config.rematch.pick_berries:
            # Only on foot: a flight for a berry is not worth it.
            self._trees_in_reach = [
                tree
                for tree in FRUIT_TREES
                if plan_route(_next_to(tree), tree.name, max_cost=max_cost, start=start, flypoints=[]) is not None
            ]

    def _cost_from_spot(self, trainer: RematchTrainer) -> int | None:
        return self._costs_from_spot.get(trainer.short_name)

    # ---- what is waiting ----

    def pending_visits(self) -> list[Visit]:
        rematch_flags = read_rematch_flags()
        item_flags = read_phone_item_flags()
        # A skip lasts until the flag has been cleared (by a later visit or at midnight.)
        for trainer in REMATCH_TRAINERS:
            if not flag_is_set(rematch_flags, trainer.rematch_bit):
                self._skipped.discard((trainer.name, "rematch"))
            if trainer.gift_bit is None or not flag_is_set(item_flags, trainer.gift_bit):
                self._skipped.discard((trainer.name, "gift"))
        return get_pending_visits(read_phone_list(), rematch_flags, item_flags, self._skipped)

    def _reachable(self, visits: list[Visit]) -> list[Visit]:
        return [visit for visit in visits if self._cost_from_spot(visit.trainer) is not None]

    def _is_urgent(self) -> bool:
        return needs_money_urgently(count_all_balls(), read_money(), context.config.rematch.poke_balls_minimum)

    def _scheduled_round(self) -> tuple[int, int] | None:
        """:return: The latest round that was due today, as (day, minutes since midnight)."""
        if context.config.clock.gen2_time_of_day != "real":
            return None
        hours, minutes = get_game_time()
        due_at = latest_round_time(hours * 60 + minutes, context.config.rematch.rounds_per_day)
        return None if due_at is None else (read_day(), due_at)

    def _is_round_scheduled(self) -> bool:
        scheduled = self._scheduled_round()
        return scheduled is not None and scheduled != self._last_scheduled_round

    def _forget_yesterdays_skips(self) -> None:
        weekday = read_weekday()
        if self._skipped_until_next_day != weekday:
            self._skipped = {entry for entry in self._skipped if entry[1] not in ("register", "fruit")}
            self._skipped_until_next_day = weekday

    def ripe_trees(self) -> list[FruitTree]:
        """:return: The trees within reach of the spot whose fruit has not been picked today."""
        if not self._trees_in_reach:
            return []
        self._forget_yesterdays_skips()
        return [
            tree
            for tree in trees_with_fruit()
            if tree in self._trees_in_reach and (tree.name, "fruit") not in self._skipped
        ]

    def _contact_values(self) -> dict[int, float]:
        return {
            trainer.phone_id: contact_value(trainer, rematch_payout(trainer), self._cost_from_spot(trainer))
            for trainer in registered_trainers(read_phone_list())
        }

    def planned_contacts(self) -> list[tuple[RematchTrainer, RematchTrainer | None]]:
        if not has_phone():
            return []
        self._forget_yesterdays_skips()
        phone_list = read_phone_list()
        registered = [phone_id for phone_id in phone_list if phone_id != 0]
        candidates = [
            (trainer, contact_value(trainer, rematch_payout(trainer), self._cost_from_spot(trainer)))
            for trainer in REMATCH_TRAINERS
            if trainer.phone_id not in phone_list
            and (trainer.name, "register") not in self._skipped
            and self._cost_from_spot(trainer) is not None
            and get_event_flag(trainer.beaten_flag)
        ]
        return plan_contacts(registered, candidates, self._contact_values())

    def due_calls(self) -> list[RematchTrainer]:
        """:return: Registered trainers within reach whom calling now would set up a rematch."""
        if not self._phone_service or context.config.clock.gen2_time_of_day != "real" or not has_phone():
            return []
        day = read_day()
        hours, _ = get_game_time()
        rematch_flags, called_flags, item_flags = read_rematch_flags(), read_called_flags(), read_phone_item_flags()
        calling_from = current_node().map
        return [
            trainer
            for trainer in registered_trainers(read_phone_list())
            if trainer.map_key != calling_from
            and (day, trainer.name) not in self._called
            and self._cost_from_spot(trainer) is not None
            and is_call_due(trainer, day % 7, hours, rematch_flags, called_flags, item_flags)
        ]

    def _round_is_due(self) -> bool:
        scheduled = self._is_round_scheduled()
        visits = self._reachable(self.pending_visits())
        rematches = sum(1 for visit in visits if visit.rematch)
        other_stops = 0
        if scheduled:
            gifts = sum(1 for visit in visits if visit.gift)
            other_stops = gifts + len(self.planned_contacts()) + len(self.ripe_trees())
        return should_start_round(
            scheduled,
            self._is_urgent(),
            rematches,
            other_stops,
            shopping=wants_to_shop(
                count_all_balls(), read_money(), context.config.rematch.poke_balls_minimum, self._shopping_possible
            ),
        )

    def wants_to_start(self) -> bool:
        if not self.enabled or self.running:
            return False
        return len(self.due_calls()) > 0 or self._round_is_due()

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        if self.running:
            self._last_outcome = outcome

    # ---- the round ----

    def run(self, **navigation_options) -> Generator:
        """
        Makes the phone calls that are due. If a round is due as well, it then registers new
        contacts, visits the waiting trainers (best prize money per step first), picks berries and
        buys Poké Balls. The caller walks back to its spot afterwards.

        :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
        """
        self.running = True
        try:
            yield from self._make_calls()
            if not self._round_is_due():
                return
            console.print("[cyan]Starting a rematch round.[/]")
            self._last_scheduled_round = self._scheduled_round()
            yield from let_strongest_lead()
            for _ in range(3 * len(REMATCH_TRAINERS) + len(FRUIT_TREES)):
                if self._flies_from_spot:
                    yield from leave_building_for_flight(**navigation_options)
                # Before anything else: poison goes on hurting with every few steps.
                yield from self._care_for_party(**navigation_options)
                visit = self._best_visit()
                if visit is None:
                    break
                if isinstance(visit, FruitTree):
                    yield from self._pick(visit, **navigation_options)
                    continue
                lost = yield from self._visit(visit, **navigation_options)
                if lost:
                    # Blacked out: the party has been healed in the last Pokémon Center, but half the
                    # money is gone. Leave the other trainers for the next round.
                    break
            else:
                console.print("[yellow]The rematch round stopped after too many visits.[/]")
            yield from self._shop(**navigation_options)
            yield from self._care_for_party(**navigation_options)
            if self._flies_from_spot:
                yield from leave_building_for_flight(**navigation_options)
            console.print("[cyan]The rematch round is over.[/]")
        finally:
            self.running = False

    @staticmethod
    def _care_for_party(**navigation_options) -> Generator:
        """Cures the only Pokémon standing of poison, and heals at a Pokémon Center if the lead needs it."""
        party = get_party()
        if needs_poison_cure(party):
            items = inventory()
            cure = next((item for item in (PSNCUREBERRY, ANTIDOTE) if items.get(item, 0) > 0), None)
            if cure is None:
                yield from heal_in_pokemon_center(**navigation_options)
                return
            console.print("[cyan]Curing the poison.[/]")
            yield from use_item(cure, next(mon.index for mon in party if not mon.is_egg and not mon.has_fainted))
        if lead_needs_healing():
            yield from heal_in_pokemon_center(**navigation_options)

    def _pick(self, tree: FruitTree, **navigation_options) -> Generator:
        try:
            yield from travel_to(_next_to(tree), tree.name, destination_key=tree.name, **navigation_options)
            picked = yield from pick_fruit(tree, **navigation_options)
        except BotModeError as error:
            console.print(f"[yellow]Could not get to a tree ({error}), skipping it for today.[/]")
            picked = False
        if not picked:
            self._skipped.add((tree.name, "fruit"))

    def _make_calls(self) -> Generator:
        for trainer in self.due_calls():
            day = read_day()
            # Calls from earlier days do not matter any more.
            self._called = {entry for entry in self._called if entry[0] == day} | {(day, trainer.name)}
            if (yield from call_contact(trainer.phone_id, trainer.name)):
                if flag_is_set(read_rematch_flags(), trainer.rematch_bit):
                    console.print(
                        f"[cyan]{trainer.name} wants a rematch ({WEEKDAY_NAMES[day % 7]} {trainer.call_time}).[/]"
                    )

    def _candidate_visits(self) -> list[tuple[Visit | FruitTree, float]]:
        """:return: Everything worth a stop now, with the prize money (or its equivalent) it brings."""
        candidates: list[tuple[Visit | FruitTree, float]] = []
        for visit in self._reachable(self.pending_visits()):
            value = float(rematch_payout(visit.trainer)) if visit.rematch else 0.0
            candidates.append((visit, value + (GIFT_VALUE if visit.gift else 0)))
        for trainer, _ in self.planned_contacts():
            candidates.append((Visit(trainer, rematch=False, gift=False, register=True), float(GIFT_VALUE)))
        return candidates + [(tree, float(FRUIT_VALUE)) for tree in self.ripe_trees()]

    def _best_visit(self) -> Visit | FruitTree | None:
        # Everything is in reach of the spot, but can be further away from where the round has led.
        max_cost = 2 * context.config.rematch.max_walk_steps
        flypoints = reachable_flypoints()
        best: tuple[float, Visit | FruitTree] | None = None
        for visit, value in self._candidate_visits():
            is_tree = isinstance(visit, FruitTree)
            target = visit if is_tree else visit.trainer
            key = target.name if is_tree else f"trainer {target.name}"
            route = plan_route(_next_to(target), key, max_cost=max_cost, flypoints=flypoints)
            if route is None:
                console.print(f"[yellow]{target.name} is out of reach from here, leaving it for today.[/]")
                if is_tree:
                    self._skipped.add((target.name, "fruit"))
                else:
                    self._skip(visit)
                continue
            score = value / (route.cost + VISIT_OVERHEAD_IN_STEPS)
            if best is None or score > best[0]:
                best = (score, visit)
        return best[1] if best is not None else None

    def _skip(self, visit: Visit) -> None:
        if visit.rematch:
            self._skipped.add((visit.trainer.name, "rematch"))
        if visit.gift:
            self._skipped.add((visit.trainer.name, "gift"))
        if visit.register:
            self._skipped.add((visit.trainer.name, "register"))

    def _visit(self, visit: Visit, **navigation_options) -> Generator[None, None, bool]:
        """:return: Whether a battle was lost."""
        trainer = visit.trainer
        if visit.register:
            yield from self._register(visit, **navigation_options)
            return False

        what = " and the ".join(
            part for part, wanted in (("rematch", visit.rematch), (trainer.gift_name, visit.gift)) if wanted
        )
        console.print(f"[cyan]Visiting {trainer.name} ({map_name_for_key(trainer.map_key)}) for the {what}.[/]")

        talks = int(visit.rematch) + int(visit.gift)
        for _ in range(talks):
            rematch_was_set = flag_is_set(read_rematch_flags(), trainer.rematch_bit)
            self._last_outcome = None
            try:
                yield from self._go_and_talk(trainer, **navigation_options)
                yield from wait_until_player_can_move()
            except BotModeError as error:
                console.print(f"[yellow]Could not talk to {trainer.name} ({error}), skipping them for today.[/]")
                self._skip(visit)
                return False

            if self._last_outcome == BattleOutcome.Lost:
                console.print(f"[yellow]Lost the rematch against {trainer.name}, leaving them for today.[/]")
                self._skipped.add((trainer.name, "rematch"))
                return True
            if rematch_was_set:
                if flag_is_set(read_rematch_flags(), trainer.rematch_bit):
                    console.print(
                        f"[yellow]The rematch against {trainer.name} did not happen, skipping it for today.[/]"
                    )
                    self._skip(visit)
                    return False
                console.print(f"[cyan]Won the rematch against {trainer.name}.[/]")
                continue

            if trainer.gift_bit is not None and flag_is_set(read_phone_item_flags(), trainer.gift_bit):
                context.message = f"Could not take {trainer.name}'s {trainer.gift_name}: the bag is full."
                console.print(f"[yellow]{context.message}[/]")
                self._skipped.add((trainer.name, "gift"))
            elif trainer.gift_name is not None:
                console.print(f"[cyan]Got a {trainer.gift_name} from {trainer.name}.[/]")
        return False

    def _go_and_talk(self, trainer: RematchTrainer, **navigation_options) -> Generator:
        yield from travel_to(
            _next_to(trainer), trainer.name, destination_key=f"trainer {trainer.name}", **navigation_options
        )
        yield from talk_to_object(trainer.map_key, trainer.position, trainer.name, **navigation_options)

    def _register(self, visit: Visit, **navigation_options) -> Generator:
        """Makes room in the phone if needed, then talks to the trainer and accepts their number."""
        trainer = visit.trainer
        plan = {added.phone_id: deleted for added, deleted in self.planned_contacts()}
        if trainer.phone_id not in plan:
            return
        to_delete = plan[trainer.phone_id]
        if to_delete is not None:
            if not (yield from delete_contact(to_delete.phone_id, to_delete.name)):
                self._skip(visit)
                return
        console.print(f"[cyan]Asking {trainer.name} ({map_name_for_key(trainer.map_key)}) for their number.[/]")
        try:
            yield from self._go_and_talk(trainer, **navigation_options)
            yield from answer_yes_while_talking()
        except BotModeError as error:
            console.print(f"[yellow]Could not talk to {trainer.name} ({error}).[/]")
        if trainer.phone_id in read_phone_list():
            console.print(f"[cyan]{trainer.name} is in the phone now.[/]")
        else:
            console.print(f"[yellow]{trainer.name} did not give their number, trying again tomorrow.[/]")
            self._skip(visit)

    def _shop(self, **navigation_options) -> Generator:
        if not self._shopping_possible:
            return
        config = context.config.rematch
        quantity = balls_to_buy(count_all_balls(), count_poke_balls(), read_money(), config.poke_balls_target)
        if quantity == 0:
            return
        try:
            bought = yield from buy_poke_balls(quantity, **navigation_options)
        except BotModeError as error:
            console.print(f"[yellow]Could not buy Poké Balls ({error}).[/]")
            bought = 0
        if bought == 0:
            console.print("[yellow]Buying Poké Balls is turned off until the bot mode is started again.[/]")
            self._shopping_possible = False


class UsesRematchRound:
    """
    Hunting modes can opt into incidental trainer fights. Active rounds always fight.
    """

    is_hunting_mode = True

    @property
    def rematch_round(self) -> RematchRound:
        if not hasattr(self, "_rematch_round"):
            self._rematch_round = RematchRound()
        return self._rematch_round

    _returning_to_spot = False

    @property
    def is_away_from_spot(self) -> bool:
        return self.rematch_round.running or self._returning_to_spot

    @property
    def manual_handoff_reason(self) -> str | None:
        if self.is_away_from_spot:
            return "Rematch round interrupted. Finish any battle, close the menus and return to your hunting spot in Manual."
        return None

    @property
    def fights_trainer_battles(self) -> bool:
        return self.rematch_round.running

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        self.rematch_round.on_trainer_battle_ended(outcome)

    def run_rematch_round(
        self, spot_map: MapKey, spot_coordinates: Coordinates, facing: Direction | None = None
    ) -> Generator:
        """Runs a rematch round and goes back to the hunting spot (and faces `facing` there.)"""
        yield from self.rematch_round.run()
        self._returning_to_spot = True
        try:
            if (spot_map, spot_coordinates) != (current_node().map, current_node().coordinates):
                console.print("[cyan]Going back to the hunting spot.[/]")
                yield from travel_to_location(spot_map, spot_coordinates)
            if facing is not None:
                yield from face_direction(facing)
            yield from wait_until_player_can_move()
        finally:
            self._returning_to_spot = False
