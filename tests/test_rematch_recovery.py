"""
How the rematch round deals with trouble and change: Poké Balls that could not be bought, trainers that come within or
out of reach while the bot hunts, and a restart of the bot. None of this needs a ROM.
"""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules import clock_gen2, game
from modules.config.schemas_v1 import Rematch
from modules.game import get_symbol
from modules.map_gb import PathNode
from modules.modes._interface import BotModeError
from modules.modes.gen2 import _rematch, _round_memory, _shopping
from modules.modes.gen2._catch import POKE_BALL
from modules.modes.gen2._rematch import RematchRound
from modules.modes.gen2._rematch_trainers import REMATCH_TRAINERS
from modules.modes.gen2._round_memory import MAX_ATTEMPTS, RoundMemory
from modules.modes.gen2._shopping import Shopping
from tests.test_gen2_game_data import GEN1_VARIANTS, GOLD_SILVER_VARIANTS

BY_NAME = {trainer.short_name: trainer for trainer in REMATCH_TRAINERS}
SPOT = PathNode((24, 3), 50, 10)
MINUTE = 60


def nothing(*_, **__):
    return
    yield


def finish(generator):
    """Runs a generator to its end. :return: Its value."""
    while True:
        try:
            next(generator)
        except StopIteration as end:
            return end.value


def bot_context(**rematch) -> SimpleNamespace:
    return SimpleNamespace(
        config=SimpleNamespace(rematch=Rematch(**rematch), clock=SimpleNamespace(gen2_time_of_day="real")),
        rom=SimpleNamespace(is_crystal=True),
        bot_mode="Spin",
        stats=mock.Mock(),
        profile=SimpleNamespace(path=Path("profiles/hunt")),
        message="",
    )


class TestShopping(unittest.TestCase):
    def setUp(self):
        self.balls, self.money, self.slots, self.now = 3, 10_000, 1, 1_000_000.0
        self.trips = 0
        # What a trip to the mart does.
        self.sell = self.sell_all
        self.memory = RoundMemory()
        self.shopping = Shopping(self.memory)
        self.shopping.mart_is_reachable = True
        self.alert = mock.Mock()
        self.context = bot_context()
        self.enterContext(
            mock.patch.multiple(
                _shopping,
                context=self.context,
                console=mock.Mock(),
                time=SimpleNamespace(time=lambda: self.now),
                send_alert=self.alert,
                count_all_balls=lambda: self.balls,
                count_poke_balls=lambda: self.balls,
                get_balls=lambda: [(0, POKE_BALL, self.balls)] if self.balls else [],
                read_symbol=lambda name, size: bytes([self.slots]),
                read_money=lambda: self.money,
                buy_poke_balls=self.go_to_the_mart,
            )
        )

    def go_to_the_mart(self, quantity):
        self.trips += 1
        self.sell(quantity)
        return
        yield

    def sell_all(self, quantity):
        self.balls += quantity
        self.money -= quantity * 200

    def fail(self, _):
        raise BotModeError("The player seems to be stuck.")

    def test_a_failure_is_followed_by_a_success_without_a_restart(self):
        self.sell = self.fail
        self.assertTrue(self.shopping.is_needed())
        finish(self.shopping.shop())
        self.assertFalse(self.shopping.is_needed())
        # A scheduled round in the meantime doesn't go there either.
        finish(self.shopping.shop())
        self.assertEqual(self.trips, 1)

        self.now += 10 * MINUTE
        self.sell = self.sell_all
        self.assertTrue(self.shopping.is_needed())
        finish(self.shopping.shop())
        self.assertEqual((self.trips, self.balls, self.memory.failed_purchases), (2, 50, 0))
        self.assertFalse(self.shopping.is_needed())
        # The bag is full enough, so nothing is bought twice.
        finish(self.shopping.shop())
        self.assertEqual(self.trips, 2)

    def test_the_breaks_get_longer(self):
        self.sell = self.fail
        breaks = []
        for _ in range(6):
            finish(self.shopping.shop())
            breaks.append((self.memory.shop_again_at - self.now) / MINUTE)
            self.now = self.memory.shop_again_at
        self.assertEqual(breaks, [10, 30, 120, 360, 360, 360])

    def test_a_clerk_who_sells_nothing_counts_as_a_failure(self):
        self.sell = lambda _: None
        finish(self.shopping.shop())
        self.assertEqual(self.memory.failed_purchases, 1)

    def test_an_error_after_the_purchase_is_no_failure(self):
        def sell_and_fail(quantity):
            self.sell_all(quantity)
            self.fail(quantity)

        self.sell = sell_and_fail
        finish(self.shopping.shop())
        self.assertEqual((self.balls, self.memory.failed_purchases), (50, 0))
        self.assertFalse(self.shopping.is_needed())

    def test_no_trip_without_a_chance(self):
        for change in ({"money": 199}, {"balls": 0, "slots": 12}, {"mart": False}):
            with self.subTest(change):
                self.balls, self.money, self.slots = change.get("balls", 3), change.get("money", 10_000), 1
                self.slots = change.get("slots", 1)
                self.shopping.mart_is_reachable = change.get("mart", True)
                self.assertFalse(self.shopping.is_needed())
                finish(self.shopping.shop())
        self.assertEqual((self.trips, self.memory.failed_purchases), (0, 0))

    def test_the_user_is_warned_once_per_shortage(self):
        self.money = 0
        for _ in range(3):
            self.assertFalse(self.shopping.is_needed())
        self.alert.assert_called_once()
        self.assertIn("Only 3 balls are left: there is no money left", self.context.message)
        self.balls = 10
        self.shopping.is_needed()
        self.balls = 9
        self.shopping.is_needed()
        self.assertEqual(self.alert.call_count, 2)

    def test_a_clock_that_was_set_back_does_not_end_the_shopping(self):
        self.memory.shop_again_at = self.now + 24 * 60 * MINUTE
        self.assertTrue(self.shopping.is_needed())


class TestMeasuringAgain(unittest.TestCase):
    """The spot is on Route 29. Each known trainer is as many steps away as `steps` says."""

    def setUp(self):
        self.context = bot_context(enable=True)
        self.steps = {"Joey": 90, "Wade": 200}
        self.known = {"Joey"}
        self.phone = {"Joey"}
        self.closed = frozenset()
        self.flypoints = []
        self.position = SPOT
        self.mart = 20
        self.started_from = set()
        self.now = 0.0

        def find_routes(targets, max_cost, start=None, **_):
            self.started_from.add(start)
            steps = {target.name: self.steps.get(getattr(target, "short_name", ""), 9999) for target in targets}
            return {name: SimpleNamespace(cost=cost) for name, cost in steps.items() if cost <= max_cost}
            yield

        def search_path_length(destination, start=None):
            self.started_from.add(start)
            return self.mart if destination is _rematch.find_mart_destination else 10
            yield

        beaten = {trainer.beaten_flag: name for name, trainer in BY_NAME.items()}
        self.enterContext(
            mock.patch.multiple(
                _rematch,
                context=self.context,
                console=mock.Mock(),
                time=SimpleNamespace(monotonic=lambda: self.now),
                current_node=lambda: self.position,
                reachable_flypoints=lambda: self.flypoints,
                closed_story_gates=lambda: self.closed,
                read_phone_list=lambda: bytes(BY_NAME[name].phone_id for name in self.phone),
                get_event_flag=lambda flag: beaten.get(flag) in self.known,
                search_path_length=search_path_length,
                over_frames=lambda search: search,
                _find_routes=find_routes,
                wait_until_player_can_move=nothing,
                gen2_map_has_phone_service=lambda _: True,
                get_game_time=lambda: (12, 0),
                read_day=lambda: 3,
                has_phone=lambda: True,
            )
        )
        self.round = RematchRound()
        self.enterContext(mock.patch.multiple(self.round, due_calls=lambda: [], _round_reason=lambda: None))
        finish(self.round.set_up(SPOT.map))

    def costs_after_the_next_look(self) -> dict:
        self.now += 1
        self.assertTrue(self.round.wants_to_start())
        finish(self.round.run())
        self.assertFalse(self.round.wants_to_start())
        return self.round._costs_from_spot

    def test_nothing_changes(self):
        self.now += 1
        self.assertFalse(self.round.wants_to_start())

    def test_a_newly_beaten_trainer(self):
        self.context.config.rematch = Rematch(enable=True, max_walk_steps=300)
        self.known.add("Wade")
        self.assertEqual(self.costs_after_the_next_look(), {"Joey": 90, "Wade": 200})

    def test_a_contact_who_is_gone(self):
        self.known.clear()
        self.phone.clear()
        self.assertEqual(self.costs_after_the_next_look(), {})

    def test_a_way_that_opens(self):
        self.known.add("Wade")
        self.assertEqual(self.costs_after_the_next_look(), {"Joey": 90, "Wade": None})
        self.steps["Wade"] = 100
        self.closed = frozenset({(10, 1)})
        self.assertEqual(self.costs_after_the_next_look(), {"Joey": 90, "Wade": 100})

    def test_a_new_fly_point(self):
        self.known.add("Wade")
        self.costs_after_the_next_look()
        self.steps["Wade"] = 40
        self.flypoints = [SimpleNamespace(index=3)]
        self.assertEqual(self.costs_after_the_next_look()["Wade"], 40)

    def test_a_mart_that_comes_within_reach(self):
        self.mart = None
        self.closed = frozenset({(10, 1)})
        self.costs_after_the_next_look()
        self.assertFalse(self.round._shopping.mart_is_reachable)
        self.mart = 20
        self.closed = frozenset()
        self.costs_after_the_next_look()
        self.assertTrue(self.round._shopping.mart_is_reachable)

    def test_it_always_measures_from_the_spot(self):
        self.position = PathNode(SPOT.map, SPOT.x + 1, SPOT.y)
        self.known.add("Wade")
        self.costs_after_the_next_look()
        self.assertEqual(self.started_from, {SPOT})

    def test_it_does_not_measure_away_from_the_map_of_the_spot(self):
        self.position = PathNode((26, 3), 1, 1)
        self.known.add("Wade")
        self.now += 1
        self.assertFalse(self.round.wants_to_start())

    def test_it_does_not_look_with_every_frame(self):
        self.now += 1
        self.round.wants_to_start()
        self.known.add("Wade")
        self.assertFalse(self.round.wants_to_start())


class TestRestart(unittest.TestCase):
    """What `recovery.context` holds goes to the disk with the noted position, and comes back with it."""

    MORNING, NOON = (3, 345), (3, 705)

    def setUp(self):
        self.recovery = SimpleNamespace(context={"something else": 1})
        self.context = bot_context()
        self.enterContext(
            mock.patch.multiple(_round_memory, context=self.context, running_recovery=lambda: self.recovery)
        )

    def restart(self) -> RoundMemory:
        self.recovery.context = json.loads(json.dumps(self.recovery.context))
        return RoundMemory.load()

    def test_a_round_that_was_made_is_not_made_again(self):
        memory = RoundMemory()
        memory.called.add((3, "Joey"))
        memory.skipped.add(("Wade", "rematch"))
        memory.skipped_until_next_day = 3
        memory.failed_purchases, memory.shop_again_at = 2, 1234.5
        memory.start(self.MORNING)
        memory.finish()
        after = self.restart()
        self.assertEqual(after, memory)
        self.assertTrue(after.was_made(self.MORNING))
        self.assertFalse(after.was_made(self.NOON))
        # The same time on the next day.
        self.assertFalse(after.was_made((4, 345)))
        self.assertEqual(self.recovery.context["something else"], 1)

    def test_a_round_that_was_cut_short_is_made_again_but_not_for_ever(self):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            memory = self.restart()
            self.assertFalse(memory.has_given_up(self.MORNING), attempt)
            memory.start(self.MORNING)
        memory = self.restart()
        self.assertFalse(memory.was_made(self.MORNING))
        self.assertTrue(memory.has_given_up(self.MORNING))
        self.assertFalse(memory.has_given_up(self.NOON))
        memory.start(self.NOON)
        self.assertEqual(memory.attempts, 1)

    def test_shopping_between_two_rounds_does_not_reopen_the_last_one(self):
        memory = RoundMemory()
        memory.start(self.MORNING)
        memory.finish()
        memory.start(self.MORNING)
        self.assertTrue(self.restart().was_made(self.MORNING))

    def test_shopping_is_not_limited_as_long_as_the_bot_comes_back(self):
        memory = RoundMemory()
        for _ in range(MAX_ATTEMPTS + 2):
            memory.start(self.MORNING)
            memory.finish()
        self.assertFalse(self.restart().has_given_up(self.MORNING))
        for _ in range(MAX_ATTEMPTS):
            memory.start(self.MORNING)
        self.assertTrue(self.restart().has_given_up(self.MORNING))
        self.assertTrue(memory.was_made(self.MORNING))

    def test_without_a_schedule_it_tries_again_after_some_hours(self):
        memory = RoundMemory()
        for _ in range(MAX_ATTEMPTS):
            memory.start(None)
        self.assertTrue(memory.has_given_up(None))
        memory.started_at -= 7 * 60 * MINUTE
        self.assertFalse(memory.has_given_up(None))
        memory.start(None)
        self.assertEqual(memory.attempts, 1)

    def test_no_trigger_gets_around_the_limit(self):
        round_ = RematchRound()
        round_._shopping = mock.Mock(is_needed=lambda: True)
        visits = [SimpleNamespace(rematch=True, gift=True)]
        with mock.patch.multiple(
            round_,
            _scheduled_round=lambda: self.MORNING,
            pending_visits=lambda: visits,
            _reachable=lambda found: found,
            _is_urgent=lambda: True,
            planned_contacts=lambda: [],
            ripe_trees=lambda: [],
            due_calls=lambda: [],
        ):
            round_.enabled = True
            for _ in range(MAX_ATTEMPTS):
                self.assertTrue(round_.wants_to_start())
                round_.memory.start(self.MORNING)
            self.assertFalse(round_.wants_to_start())
            round_.memory.finish()
            self.assertTrue(round_.wants_to_start())

    def test_a_restart_before_the_first_round_of_the_day(self):
        memory = RoundMemory()
        memory.start(None)
        self.assertFalse(self.restart().was_made(self.MORNING))

    def test_unusable_memories_are_ignored(self):
        RoundMemory(slot=self.MORNING, made=self.MORNING).save()
        good = self.recovery.context["rematch_round"]
        for bad in (
            None,
            [],
            {},
            {**good, "slot": "x"},
            {**good, "made": 5},
            {**good, "called": [1]},
            {**good, "profile": "other"},
        ):
            with self.subTest(bad):
                self.recovery.context = {"rematch_round": bad}
                self.assertEqual(RoundMemory.load(), RoundMemory())

    def test_without_noted_positions(self):
        self.recovery = None
        memory = RoundMemory()
        memory.start(self.MORNING)
        self.assertEqual(RoundMemory.load(), RoundMemory())


class TestOtherGames(unittest.TestCase):
    """Spin, Training, Fishing and Headbutt set the round up in every game, with the symbols that the game has."""

    def test_the_round_stays_off_without_an_error(self):
        for name, rom in {**GEN1_VARIANTS, **GOLD_SILVER_VARIANTS}.items():
            for enable in (False, True):
                with self.subTest(name, enable=enable):
                    context, console = bot_context(enable=enable), mock.Mock()
                    context.rom = rom
                    memory = RoundMemory(attempts=MAX_ATTEMPTS)
                    game.set_rom(rom)
                    with (
                        mock.patch.multiple(_rematch, context=context, console=console),
                        mock.patch.object(RoundMemory, "load", return_value=memory),
                        mock.patch.object(clock_gen2, "read_symbol", side_effect=lambda name, **_: get_symbol(name)),
                    ):
                        rematch_round = RematchRound()
                        finish(rematch_round.set_up(SPOT.map))
                        self.assertFalse(rematch_round.enabled)
                        self.assertFalse(rematch_round.wants_to_start())
                    # At most that it only works in Crystal, and nothing about rounds that were cut short.
                    self.assertEqual(console.print.call_count, int(enable))


class TestLeavingAndComingBack(unittest.TestCase):
    def setUp(self):
        self.recovery = mock.Mock(context={})
        self.position = SPOT
        self.is_in_a_step = True
        self.round = RematchRound()
        self.round.enabled, self.round._spot = True, SPOT
        self.round._shopping = mock.Mock(shop=nothing)
        self.enterContext(
            mock.patch.multiple(
                self.round,
                _is_outdated=lambda: False,
                _make_calls=nothing,
                _round_reason=lambda: "scheduled",
                _scheduled_round=lambda: (3, 345),
                _care_for_party=nothing,
                _best_visit=nothing,
                _log_start=mock.Mock(),
            )
        )
        self.enterContext(
            mock.patch.multiple(
                _rematch,
                context=bot_context(),
                read_money=lambda: 0,
                count_all_balls=lambda: 0,
                running_recovery=lambda: self.recovery,
                current_node=lambda: self.position,
                player_can_move=lambda: not self.is_in_a_step,
                let_strongest_lead=nothing,
                wait_until_player_can_move=self.finish_the_step,
                console=mock.Mock(),
            )
        )
        self.enterContext(
            mock.patch.multiple(_round_memory, context=bot_context(), running_recovery=lambda: self.recovery)
        )

    def finish_the_step(self):
        yield
        self.is_in_a_step = False

    def attempts_on_the_disk(self) -> int:
        return self.recovery.context["rematch_round"]["attempts"]

    def test_the_start_is_noted_at_the_spot_and_the_end_after_the_return(self):
        def leave():
            self.recovery.note_position.assert_called_once_with(wait=False)
            self.position = PathNode((26, 3), 1, 1)
            return
            yield

        with mock.patch.object(_rematch, "let_strongest_lead", leave):
            finish(self.round.run())
        self.assertEqual(self.attempts_on_the_disk(), 1)
        self.position = SPOT
        self.round.finish()
        self.assertEqual(self.attempts_on_the_disk(), 0)
        self.assertEqual(self.recovery.note_position.call_count, 2)

    def test_no_position_is_noted_away_from_the_spot(self):
        self.position = PathNode((26, 3), 1, 1)
        finish(self.round.run())
        self.recovery.note_position.assert_not_called()

    def test_coming_back_without_a_round_ends_nothing(self):
        self.round.memory.start((3, 345))
        self.round.finish()
        self.assertEqual(self.attempts_on_the_disk(), 1)


if __name__ == "__main__":
    unittest.main()
