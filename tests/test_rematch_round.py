"""
The rematch round (Crystal): the trainer table, which trainers wait, when to call them, when the
round starts, which contacts to keep, how many Poké Balls are bought, its settings, the Mart
counter, and that trainer battles are only fought while the round runs. None of these need a ROM.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import Rematch
from modules.context import BotContext
from modules.map_gb import Direction, TileType
from modules.modes import BotMode
from modules.modes.gen2 import _listeners, _mart, _rematch, _rematch_trainers, _util
from modules.modes.gen2._items import ANTIDOTE, PSNCUREBERRY
from modules.modes.gen2._listeners import BATTLE_MODE_TRAINER, Gen2BattleListener
from modules.modes.gen2._mart import _quantity_button, get_mart_counter_tile
from modules.modes.gen2._navigation import direction_towards, is_next_to
from modules.modes.gen2._party import PartyMon
from modules.modes.gen2._rematch import (
    RematchRound,
    contact_value,
    get_pending_visits,
    is_call_due,
    latest_round_time,
    needs_money_urgently,
    needs_poison_cure,
    plan_contacts,
    round_reason,
)
from modules.modes.gen2._rematch_trainers import (
    FLYPOINTS,
    REMATCH_TRAINERS,
    TRAINERS_BY_PHONE_ID,
    flag_is_set,
    rematch_team,
)
from modules.modes.gen2._shopping import balls_to_buy, wants_to_shop
from modules.modes.gen2.fishing import Gen2FishingMode
from modules.modes.gen2.headbutt import Gen2HeadbuttMode
from modules.modes.gen2.spin import Gen2SpinMode
from modules.modes.gen2.training import Gen2TrainingMode
from modules.web.control import SETTING_GROUPS

BY_NAME = {trainer.short_name: trainer for trainer in REMATCH_TRAINERS}
JOEY, WADE, ALAN, ERIN = BY_NAME["Joey"], BY_NAME["Wade"], BY_NAME["Alan"], BY_NAME["Erin"]
DANA, GINA, TULLY, RALPH, BRENT = BY_NAME["Dana"], BY_NAME["Gina"], BY_NAME["Tully"], BY_NAME["Ralph"], BY_NAME["Brent"]
MOM, ELM = 1, 4


def flags(*bits: int) -> bytes:
    data = bytearray(4)
    for bit in bits:
        data[bit // 8] |= 1 << (bit % 8)
    return bytes(data)


def phone_list(*contacts: int) -> bytes:
    return bytes(contacts) + bytes(10 - len(contacts))


class TestPendingVisits(unittest.TestCase):
    def test_flags(self):
        self.assertTrue(flag_is_set(flags(14), 14))
        self.assertEqual(flags(14), bytes([0, 0x40, 0, 0]))
        self.assertEqual(flags(23), bytes([0, 0, 0x80, 0]))
        self.assertFalse(flag_is_set(flags(14), 6))

    def test_the_trainers_bits_and_places(self):
        self.assertEqual(len(REMATCH_TRAINERS), 24)
        # `ENGINE_*_READY_FOR_REMATCH` counted from `ENGINE_JACK_READY_FOR_REMATCH` (bit 0.)
        self.assertEqual([t.rematch_bit for t in REMATCH_TRAINERS], list(range(24)))
        self.assertEqual(
            [(t.phone_id, t.rematch_bit, t.map_key, t.position) for t in (JOEY, WADE, ALAN, ERIN)],
            [
                (15, 6, (26, 1), (2, 28)),
                (16, 7, (26, 2), (21, 13)),
                (24, 14, (10, 3), (31, 14)),
                (36, 23, (5, 9), (2, 13)),
            ],
        )
        self.assertEqual(len(TRAINERS_BY_PHONE_ID), 24)
        for trainer in REMATCH_TRAINERS:
            self.assertEqual(len(trainer.payouts), len(trainer.gates) + 1, trainer.name)

    def test_call_slots(self):
        self.assertEqual((JOEY.call_weekday, JOEY.call_time), (1, "day"))
        self.assertEqual((ALAN.call_weekday, ALAN.call_time), (3, "day"))
        self.assertEqual((ERIN.call_weekday, ERIN.call_time), (6, "night"))
        self.assertEqual((BRENT.call_weekday, BRENT.call_time), (1, "morning"))

    def test_stone_gifters_stay_in_the_phone(self):
        self.assertEqual(
            {t.short_name: (t.gift_bit, t.gift_name) for t in REMATCH_TRAINERS if t.keep_in_phone},
            {
                "Alan": (4, "Fire Stone"),
                "Dana": (5, "Thunderstone"),
                "Gina": (3, "Leaf Stone"),
                "Tully": (7, "Water Stone"),
            },
        )

    def test_flypoints(self):
        self.assertEqual(len(FLYPOINTS), 24)
        self.assertEqual(
            (FLYPOINTS[2].name, FLYPOINTS[2].map_key, FLYPOINTS[2].coordinates), ("Violet City", (10, 5), (31, 26))
        )
        self.assertTrue(FLYPOINTS[-1].is_kanto)
        self.assertFalse(FLYPOINTS[11].is_kanto)

    def test_only_registered_trainers_with_a_flag(self):
        contacts = phone_list(MOM, ELM, JOEY.phone_id, ALAN.phone_id)
        visits = get_pending_visits(contacts, flags(6, 14, 23), flags())
        self.assertEqual([(v.trainer, v.rematch, v.gift) for v in visits], [(JOEY, True, False), (ALAN, True, False)])

    def test_alans_fire_stone(self):
        contacts = phone_list(ALAN.phone_id)
        self.assertEqual(
            [(v.rematch, v.gift) for v in get_pending_visits(contacts, flags(), flags(4))], [(False, True)]
        )
        self.assertEqual(
            [(v.rematch, v.gift) for v in get_pending_visits(contacts, flags(14), flags(4))], [(True, True)]
        )

    def test_skipped(self):
        contacts = phone_list(JOEY.phone_id, ALAN.phone_id)
        skipped = {(JOEY.name, "rematch"), (ALAN.name, "gift")}
        visits = get_pending_visits(contacts, flags(6, 14), flags(4), skipped)
        self.assertEqual([(v.trainer, v.rematch, v.gift) for v in visits], [(ALAN, True, False)])

    def test_no_gift_while_the_rematch_is_skipped(self):
        # Talking to Alan would start the skipped rematch first.
        contacts = phone_list(ALAN.phone_id)
        skipped = {(ALAN.name, "rematch")}
        self.assertEqual(get_pending_visits(contacts, flags(ALAN.rematch_bit), flags(4), skipped), [])
        visits = get_pending_visits(contacts, flags(), flags(4), skipped)
        self.assertEqual([(v.trainer, v.rematch, v.gift) for v in visits], [(ALAN, False, True)])

    def test_a_skip_lasts_until_the_flag_is_cleared(self):
        round_ = RematchRound()
        round_.memory.skipped = {(JOEY.name, "rematch"), (ALAN.name, "gift")}
        state = {"rematch": flags(6), "items": flags(4)}
        with (
            mock.patch.object(_rematch, "read_rematch_flags", lambda: state["rematch"]),
            mock.patch.object(_rematch, "read_phone_item_flags", lambda: state["items"]),
            mock.patch.object(_rematch, "read_phone_list", lambda: phone_list(JOEY.phone_id, ALAN.phone_id)),
        ):
            self.assertEqual(round_.pending_visits(), [])
            # Midnight: the game clears the flags, and the next call sets Joey's again.
            state["rematch"], state["items"] = flags(), flags()
            round_.pending_visits()
            state["rematch"] = flags(6)
            self.assertEqual([v.trainer for v in round_.pending_visits()], [JOEY])


class TestRound(unittest.TestCase):
    def test_a_rematch_that_does_not_happen_ends_the_round(self):
        def none(*args, **kwargs):
            return
            yield

        def find_routes(targets, max_cost):
            return {target.name: SimpleNamespace(cost=1) for target in targets}
            yield

        round_ = RematchRound()
        round_._costs_from_spot = {"Alan": 50}
        round_._shopping = mock.Mock(is_needed=lambda: False, shop=none)
        config = SimpleNamespace(rematch=Rematch(), clock=SimpleNamespace(gen2_time_of_day="real"))
        # One patch for all: Python 3.11 allows only 20 nested blocks.
        with mock.patch.multiple(
            _rematch,
            context=SimpleNamespace(config=config, bot_mode="Spin", stats=mock.Mock()),
            # Alan's rematch flag is never cleared: talking to him does not start the rematch.
            read_rematch_flags=lambda: flags(ALAN.rematch_bit),
            read_phone_item_flags=lambda: flags(4),
            read_phone_list=lambda: phone_list(ALAN.phone_id),
            _find_routes=find_routes,
            lead_needs_healing=lambda: False,
            let_strongest_lead=none,
            get_party=lambda: [],
            read_day=lambda: 0,
            travel_to=none,
            talk_to_object=none,
            has_phone=lambda: True,
            read_weekday=lambda: 0,
            get_game_time=lambda: (23, 45),
            count_all_balls=lambda: 0,
            read_money=lambda: 0,
            rematch_payout=lambda trainer: 500,
            get_event_flag=lambda flag: False,
            wait_until_player_can_move=none,
            console=mock.Mock(),
        ):
            list(round_.run())
        self.assertIn((ALAN.name, "rematch"), round_.memory.skipped)
        self.assertIn((ALAN.name, "gift"), round_.memory.skipped)
        self.assertFalse(round_.running)


class TestWhenToGo(unittest.TestCase):
    def go(self, scheduled=False, urgent=False, rematches=0, other_stops=0, shopping=False) -> bool:
        return round_reason(scheduled, urgent, rematches, other_stops, shopping)

    def test_a_scheduled_round_needs_something_to_do(self):
        self.assertFalse(self.go(scheduled=True))
        self.assertTrue(self.go(scheduled=True, rematches=1))
        self.assertTrue(self.go(scheduled=True, other_stops=1))
        self.assertFalse(self.go(rematches=3, other_stops=3))

    def test_urgent_goes_at_once(self):
        self.assertTrue(self.go(urgent=True, rematches=1))
        self.assertFalse(self.go(urgent=True, other_stops=1))

    def test_shopping(self):
        self.assertTrue(self.go(shopping=True))

    def test_four_rounds_a_day(self):
        def latest(hours, minutes):
            return latest_round_time(hours * 60 + minutes, 4)

        self.assertIsNone(latest(0, 0))
        self.assertIsNone(latest(5, 44))
        self.assertEqual(latest(5, 45), 5 * 60 + 45)
        self.assertEqual(latest(11, 44), 5 * 60 + 45)
        self.assertEqual(latest(11, 45), 11 * 60 + 45)
        self.assertEqual(latest(17, 45), 17 * 60 + 45)
        self.assertEqual(latest(23, 59), 23 * 60 + 45)

    def test_the_last_round_is_always_before_midnight(self):
        for rounds in range(1, 13):
            self.assertEqual(latest_round_time(23 * 60 + 45, rounds), 23 * 60 + 45)
            self.assertNotEqual(latest_round_time(23 * 60 + 44, rounds), 23 * 60 + 45)

    def test_each_scheduled_round_is_made_once(self):
        round_ = RematchRound()
        now = {"time": (5, 45), "day": 3}
        clock = SimpleNamespace(gen2_time_of_day="real")
        with (
            mock.patch.object(_rematch, "get_game_time", lambda: now["time"]),
            mock.patch.object(_rematch, "read_day", lambda: now["day"]),
            mock.patch.object(
                _rematch, "context", SimpleNamespace(config=SimpleNamespace(rematch=Rematch(), clock=clock))
            ),
        ):
            self.assertTrue(round_._is_round_scheduled())
            round_.memory.start(round_._scheduled_round())
            round_.memory.finish()
            now["time"] = (11, 44)
            self.assertFalse(round_._is_round_scheduled())
            now["time"] = (11, 45)
            self.assertTrue(round_._is_round_scheduled())
            now["time"], now["day"] = (5, 45), 4
            self.assertTrue(round_._is_round_scheduled())
            clock.gen2_time_of_day = "night"
            self.assertFalse(round_._is_round_scheduled())

    def test_money(self):
        self.assertTrue(needs_money_urgently(2, 1000, 10))
        self.assertFalse(needs_money_urgently(2, 1600, 10))

    def test_low_on_balls(self):
        self.assertTrue(wants_to_shop(balls=9, money=200, poke_balls_minimum=10, shopping_possible=True))
        self.assertFalse(wants_to_shop(balls=10, money=200, poke_balls_minimum=10, shopping_possible=True))
        self.assertFalse(wants_to_shop(balls=9, money=199, poke_balls_minimum=10, shopping_possible=True))
        self.assertFalse(wants_to_shop(balls=9, money=5000, poke_balls_minimum=10, shopping_possible=False))
        self.assertFalse(wants_to_shop(balls=0, money=5000, poke_balls_minimum=0, shopping_possible=True))

    def test_balls_to_buy(self):
        self.assertEqual(balls_to_buy(balls=8, poke_balls=8, money=100000, target=50), 42)
        self.assertEqual(balls_to_buy(balls=8, poke_balls=8, money=1000, target=50), 5)
        self.assertEqual(balls_to_buy(balls=60, poke_balls=60, money=100000, target=50), 0)
        self.assertEqual(balls_to_buy(balls=8, poke_balls=8, money=199, target=50), 0)
        # A bag slot holds 99 at most.
        self.assertEqual(balls_to_buy(balls=95, poke_balls=95, money=100000, target=99), 4)
        # Other balls count towards the target, but not towards the 99.
        self.assertEqual(balls_to_buy(balls=20, poke_balls=5, money=100000, target=50), 30)

    def test_round_is_off_unless_set_up(self):
        self.assertFalse(RematchRound().wants_to_start())


class TestPartyCare(unittest.TestCase):
    @staticmethod
    def mon(index=0, hp=20, status=0, is_egg=False):
        return PartyMon(index, 155, 10, hp, 30, status, (33, 0, 0, 0), (35, 0, 0, 0), is_egg)

    def test_poison_only_matters_for_the_last_one_standing(self):
        poisoned = self.mon(status=8)
        self.assertTrue(needs_poison_cure([poisoned]))
        self.assertFalse(needs_poison_cure([self.mon()]))
        self.assertFalse(needs_poison_cure([poisoned, self.mon(1)]))
        self.assertTrue(needs_poison_cure([poisoned, self.mon(1, hp=0)]))
        self.assertTrue(needs_poison_cure([poisoned, self.mon(1, is_egg=True)]))

    def test_cure_from_the_bag_or_at_the_pokemon_center(self):
        used, healed = [], []

        def use_item(item, target):
            used.append((item, target))
            yield

        def heal(**_):
            healed.append(True)
            yield

        bag = {}
        with (
            mock.patch.object(_rematch, "get_party", lambda: [self.mon(status=8)]),
            mock.patch.object(_rematch, "inventory", lambda: bag),
            mock.patch.object(_rematch, "use_item", use_item),
            mock.patch.object(_rematch, "heal_in_pokemon_center", heal),
            mock.patch.object(_rematch, "lead_needs_healing", lambda: False),
            mock.patch.object(_rematch, "console", mock.Mock()),
        ):
            list(RematchRound._care_for_party())
            self.assertEqual((used, healed), ([], [True]))
            bag[ANTIDOTE] = 1
            list(RematchRound._care_for_party())
            bag[PSNCUREBERRY] = 1
            list(RematchRound._care_for_party())
            self.assertEqual((used, healed), ([(ANTIDOTE, 0), (PSNCUREBERRY, 0)], [True]))


class TestCalls(unittest.TestCase):
    def test_joey_on_monday_afternoon(self):
        nothing = flags()
        self.assertTrue(is_call_due(JOEY, 1, 14, nothing, nothing, nothing))
        self.assertFalse(is_call_due(JOEY, 1, 9, nothing, nothing, nothing))
        self.assertFalse(is_call_due(JOEY, 2, 14, nothing, nothing, nothing))
        # Already waiting, or already called in this slot today.
        self.assertFalse(is_call_due(JOEY, 1, 14, flags(JOEY.rematch_bit), nothing, nothing))
        self.assertFalse(is_call_due(JOEY, 1, 14, nothing, flags(JOEY.rematch_bit), nothing))

    def test_night_wraps_around_midnight(self):
        self.assertTrue(is_call_due(ERIN, 6, 23, flags(), flags(), flags()))
        self.assertTrue(is_call_due(ERIN, 6, 2, flags(), flags(), flags()))
        self.assertFalse(is_call_due(ERIN, 6, 5, flags(), flags(), flags()))

    def test_a_waiting_gift_takes_the_call(self):
        self.assertFalse(is_call_due(ALAN, 3, 12, flags(), flags(), flags(ALAN.gift_bit)))

    def test_called_again_a_week_later(self):
        calls = []

        def call_contact(phone_id, name):
            calls.append(name)
            return False
            yield

        round_ = RematchRound()
        round_._phone_service = True
        round_._costs_from_spot = {"Joey": 10}
        today = {"day": 8}  # a Monday
        with (
            mock.patch.object(_rematch, "read_symbol", lambda name, size: bytes([today["day"]])),
            mock.patch.object(_rematch, "read_rematch_flags", flags),
            mock.patch.object(_rematch, "read_called_flags", flags),
            mock.patch.object(_rematch, "read_phone_item_flags", flags),
            mock.patch.object(_rematch, "read_phone_list", lambda: phone_list(JOEY.phone_id)),
            mock.patch.object(_rematch, "has_phone", lambda: True),
            mock.patch.object(_rematch, "get_game_time", lambda: (14, 0)),
            mock.patch.object(_rematch, "current_node", return_value=SimpleNamespace(map=(19, 2))) as location,
            mock.patch.object(_rematch, "call_contact", call_contact),
            mock.patch.object(
                _rematch,
                "context",
                SimpleNamespace(config=SimpleNamespace(clock=SimpleNamespace(gen2_time_of_day="real"))),
            ),
        ):
            round_._phone_service = False
            self.assertEqual(round_.due_calls(), [])
            round_._phone_service = True
            location.return_value.map = JOEY.map_key
            self.assertEqual(round_.due_calls(), [])
            location.return_value.map = (19, 2)
            round_._costs_from_spot["Joey"] = None
            self.assertEqual(round_.due_calls(), [])
            round_._costs_from_spot["Joey"] = 10
            list(round_._make_calls())
            list(round_._make_calls())
            self.assertEqual(calls, [JOEY.name])
            # Nobody was called in between.
            today["day"] += 7
            list(round_._make_calls())
            self.assertEqual(calls, [JOEY.name] * 2)


class TestTeams(unittest.TestCase):
    def test_team_follows_the_gates(self):
        open_gates = set()
        with mock.patch.object(_rematch_trainers, "gate_is_open", lambda gate: gate in open_gates):
            self.assertEqual(rematch_team(JOEY, 0), 0)
            # Fought once, but the Goldenrod fly point is not set yet: the first team again.
            self.assertEqual(rematch_team(JOEY, 1), 0)
            open_gates.add("ENGINE_FLYPOINT_GOLDENROD")
            self.assertEqual(rematch_team(JOEY, 1), 1)
            # The count is ahead of the story: the best team whose gate is open.
            self.assertEqual(rematch_team(JOEY, 4), 1)
            open_gates.update(JOEY.gates)
            self.assertEqual(rematch_team(JOEY, 4), 4)


class TestContacts(unittest.TestCase):
    def test_free_slots_are_filled_best_first(self):
        plan = plan_contacts([MOM, ELM], [(JOEY, 1.0), (BRENT, 9.0)], {})
        self.assertEqual(plan, [(BRENT, None), (JOEY, None)])

    def test_a_much_better_trainer_replaces_the_weakest(self):
        registered = [MOM, ELM] + [
            t.phone_id
            for t in (JOEY, WADE, RALPH, ERIN, BY_NAME["Dana"], BY_NAME["Chad"], BY_NAME["Todd"], BY_NAME["Arnie"])
        ]
        values = {phone_id: 5.0 for phone_id in registered}
        values.update({JOEY.phone_id: 1.0, WADE.phone_id: 0.5})
        self.assertEqual(plan_contacts(registered, [(BRENT, 9.0)], values), [(BRENT, WADE)])
        # Only a little better: no change.
        self.assertEqual(plan_contacts(registered, [(BRENT, 0.55)], values), [])

    def test_stone_gifters_always_get_a_slot_and_keep_it(self):
        full = [MOM, ELM, ALAN.phone_id, DANA.phone_id, GINA.phone_id] + [
            t.phone_id for t in (JOEY, WADE, RALPH, ERIN, BRENT)
        ]
        values = {JOEY.phone_id: 3.0, WADE.phone_id: 4.0, RALPH.phone_id: 5.0, ERIN.phone_id: 6.0, BRENT.phone_id: 7.0}
        self.assertEqual(plan_contacts(full, [(TULLY, 0.1)], values), [(TULLY, JOEY)])
        # Alan, Dana and Gina are never the ones to go.
        everyone_else = [(t, 100.0) for t in REMATCH_TRAINERS if t.phone_id not in full and not t.keep_in_phone]
        deleted = {deleted for _, deleted in plan_contacts(full, everyone_else, values)}
        self.assertFalse(any(trainer.keep_in_phone for trainer in deleted))
        self.assertEqual(len(deleted), 5)

    def test_value(self):
        self.assertEqual(contact_value(JOEY, 600, None), 0.0)
        self.assertAlmostEqual(contact_value(JOEY, 600, 40), 10.0)


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        settings = Rematch()
        self.assertEqual(
            (settings.enable, settings.poke_balls_minimum, settings.poke_balls_target, settings.max_walk_steps),
            (False, 10, 50, 150),
        )
        self.assertEqual((settings.rounds_per_day, settings.pick_berries, settings.catch_pidgey), (4, True, True))
        self.assertEqual(settings.pidgey_level, 100)

    def test_bad_numbers(self):
        Rematch(poke_balls_minimum=0, poke_balls_target=99)
        for values in (
            {"poke_balls_minimum": 60, "poke_balls_target": 50},
            {"poke_balls_target": 100},
            {"poke_balls_target": 0},
            {"rounds_per_day": 0},
            {"rounds_per_day": 13},
            {"pidgey_level": 1},
            {"pidgey_level": 101},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Rematch(**values)

    def test_settings_page_group(self):
        filename, settings = SETTING_GROUPS["rematch"]
        self.assertEqual(filename, Rematch.filename)
        self.assertEqual(set(settings), set(Rematch.model_fields))


class TestMart(unittest.TestCase):
    def mart(self, name: str, counter: int):
        """A mart with the clerk at (1, 3) and `counter` tiles of counter to their right."""

        def tile(x: int, y: int):
            return SimpleNamespace(type=TileType.Wall if 1 < x <= 1 + counter else TileType.Land)

        return SimpleNamespace(name=name, objects=[(1, 3, 0)], tile=tile)

    def test_counter_tile(self):
        with mock.patch.object(_mart, "context", SimpleNamespace(rom=SimpleNamespace(is_gen2=True))):
            self.assertEqual(get_mart_counter_tile(self.mart("VioletMart", counter=1)), (3, 3))
            self.assertEqual(get_mart_counter_tile(self.mart("CherrygroveMart", counter=0)), (2, 3))
            self.assertIsNone(get_mart_counter_tile(self.mart("VioletPokecenter1F", counter=1)))
            self.assertIsNone(get_mart_counter_tile(self.mart("VioletMart", counter=2)))

    def test_quantity_buttons(self):
        self.assertEqual(_quantity_button(1, 42), "Right")
        self.assertEqual(_quantity_button(41, 42), "Up")
        self.assertEqual(_quantity_button(51, 42), "Down")
        self.assertEqual(_quantity_button(99, 42), "Left")
        self.assertIsNone(_quantity_button(42, 42))

    def test_next_to(self):
        self.assertTrue(is_next_to(SimpleNamespace(map=(26, 1), x=3, y=28), (26, 1), (2, 28)))
        self.assertFalse(is_next_to(SimpleNamespace(map=(26, 1), x=3, y=29), (26, 1), (2, 28)))
        self.assertFalse(is_next_to(SimpleNamespace(map=(26, 2), x=3, y=28), (26, 1), (2, 28)))
        self.assertEqual(direction_towards((3, 28), (2, 28)), Direction.Left)
        self.assertIsNone(direction_towards((4, 28), (2, 28)))


class TestTrainerBattles(unittest.TestCase):
    def setUp(self):
        self.context = BotContext()
        self.context._current_bot_mode = "Spin"
        self.context.set_manual_mode = mock.Mock()
        self.context.stats = mock.Mock()
        self.listener = Gen2BattleListener()
        self.battle_mode = BATTLE_MODE_TRAINER
        for patch in (
            mock.patch.object(_listeners, "context", self.context),
            mock.patch.object(_listeners, "get_battle_mode", lambda: self.battle_mode),
            mock.patch.object(_listeners, "is_battle_intro_text_visible", lambda: False),
            mock.patch.object(_listeners, "get_battle_menu_cursor", lambda: "FIGHT"),
            mock.patch.object(_listeners, "get_last_battle_outcome", lambda ran_away: BattleOutcome.Lost),
            mock.patch.object(_listeners, "describe_trainer_fight", mock.Mock()),
            mock.patch.object(_listeners, "log_trainer_fight", mock.Mock()),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_frames(self, mode: BotMode, count: int = 2) -> None:
        for _ in range(count):
            self.listener.handle_frame(mode, mock.Mock())

    def test_hunting_modes_only_fight_during_the_round(self):
        for mode_class in (Gen2SpinMode, Gen2TrainingMode, Gen2FishingMode, Gen2HeadbuttMode):
            with self.subTest(mode=mode_class.name()):
                mode = mode_class()
                self.assertFalse(mode.fights_trainer_battles)
                mode.rematch_round.running = True
                self.assertTrue(mode.fights_trainer_battles)

    def test_a_trainer_battle_outside_the_round_stops_the_bot(self):
        self.run_frames(Gen2SpinMode())
        self.assertEqual(self.context.controller_stack, [])
        self.context.set_manual_mode.assert_called_once()

    def test_the_round_fights_and_learns_the_outcome(self):
        mode = Gen2SpinMode()
        mode.rematch_round.running = True
        self.run_frames(mode)
        self.assertEqual([handler.__name__ for handler in self.context.controller_stack], ["fight_trainer_battle"])
        self.context.set_manual_mode.assert_not_called()
        self.battle_mode = 0
        self.run_frames(mode, 1)
        self.assertEqual(mode.rematch_round._last_outcome, BattleOutcome.Lost)

    def test_other_modes_ignore_the_outcome(self):
        BotMode.on_trainer_battle_ended(mock.Mock(spec=BotMode), BattleOutcome.Won)


class TestPhoneCalls(unittest.TestCase):
    def test_texts_are_confirmed_while_a_script_runs(self):
        emulator = mock.Mock()
        frames = {"count": 0}

        def script_running() -> bool:
            return frames["count"] < 40

        with (
            mock.patch.object(_util, "context", SimpleNamespace(emulator=emulator)),
            mock.patch.object(_util, "get_game_state", lambda: _util.GameState.OVERWORLD),
            mock.patch.object(_util, "get_battle_mode", lambda: 0),
            mock.patch.object(_util, "is_script_running", script_running),
            mock.patch.object(_util, "is_text_prompt_visible", lambda: True),
            mock.patch.object(_util, "look_at_screen", lambda: frames["count"]),
        ):
            for _ in _util.wait_until_overworld_control():
                frames["count"] += 1
        self.assertEqual(frames["count"], 40)
        self.assertGreater(emulator.press_button.call_count, 0)
        for call in emulator.press_button.call_args_list:
            self.assertEqual(call.args, ("B",))


if __name__ == "__main__":
    unittest.main()
