"""
The rematch round (Crystal): which trainers wait, when the round starts, how many Poké Balls
are bought, its settings, the Mart counter, and that trainer battles are only fought while the
round runs. None of these need a ROM; the round itself has not been tried on a ROM yet.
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
from modules.modes.gen2 import _listeners, _mart, _rematch, _util
from modules.modes.gen2._listeners import BATTLE_MODE_TRAINER, Gen2BattleListener
from modules.modes.gen2._mart import _quantity_button, get_mart_counter_tile
from modules.modes.gen2._navigation import direction_towards, is_next_to
from modules.modes.gen2._rematch import (
    REMATCH_TRAINERS,
    RematchRound,
    balls_to_buy,
    flag_is_set,
    get_pending_visits,
    should_start_round,
)
from modules.modes.gen2.fishing import Gen2FishingMode
from modules.modes.gen2.headbutt import Gen2HeadbuttMode
from modules.modes.gen2.spin import Gen2SpinMode
from modules.modes.gen2.training import Gen2TrainingMode
from modules.web.control import SETTING_GROUPS

JOEY, WADE, ALAN, ERIN = REMATCH_TRAINERS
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
        # `ENGINE_*_READY_FOR_REMATCH` counted from `ENGINE_JACK_READY_FOR_REMATCH` (bit 0.)
        self.assertEqual(
            [(t.phone_id, t.rematch_bit) for t in REMATCH_TRAINERS], [(15, 6), (16, 7), (24, 14), (36, 23)]
        )
        self.assertEqual(ALAN.gift_bit, 4)
        self.assertEqual([t.map_key for t in REMATCH_TRAINERS], [(26, 1), (26, 2), (10, 3), (5, 9)])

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
        round_._skipped = {(JOEY.name, "rematch"), (ALAN.name, "gift")}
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

        round_ = RematchRound()
        with (
            # Alan's rematch flag is never cleared: talking to him does not start the rematch.
            mock.patch.object(_rematch, "read_rematch_flags", lambda: flags(ALAN.rematch_bit)),
            mock.patch.object(_rematch, "read_phone_item_flags", lambda: flags(4)),
            mock.patch.object(_rematch, "read_phone_list", lambda: phone_list(ALAN.phone_id)),
            mock.patch.object(_rematch, "path_length_to", lambda *args, **kwargs: 1),
            mock.patch.object(_rematch, "lead_needs_healing", lambda: False),
            mock.patch.object(_rematch, "talk_to_object", none),
            mock.patch.object(_rematch, "wait_until_player_can_move", none),
            mock.patch.object(_rematch, "console", mock.Mock()),
        ):
            list(round_.run())
        self.assertIn((ALAN.name, "rematch"), round_._skipped)
        self.assertIn((ALAN.name, "gift"), round_._skipped)
        self.assertFalse(round_.running)


class TestWhenToGo(unittest.TestCase):
    def go(self, visits=0, hours=12, balls=50, money=0, minimum=10, shopping=True) -> bool:
        return should_start_round(visits, hours, balls, money, minimum, shopping)

    def test_two_visits(self):
        self.assertFalse(self.go(visits=1, hours=21))
        self.assertTrue(self.go(visits=2, hours=8))

    def test_one_visit_late_in_the_evening(self):
        self.assertTrue(self.go(visits=1, hours=22))
        self.assertTrue(self.go(visits=1, hours=23))
        self.assertFalse(self.go(visits=0, hours=23))

    def test_low_on_balls(self):
        self.assertTrue(self.go(balls=9, money=200))
        self.assertFalse(self.go(balls=10, money=200))
        self.assertFalse(self.go(balls=9, money=199))
        self.assertFalse(self.go(balls=9, money=5000, shopping=False))
        self.assertFalse(self.go(balls=0, money=5000, minimum=0))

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


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        settings = Rematch()
        self.assertEqual((settings.enable, settings.poke_balls_minimum, settings.poke_balls_target), (False, 10, 50))

    def test_bad_numbers(self):
        Rematch(poke_balls_minimum=0, poke_balls_target=99)
        for values in (
            {"poke_balls_minimum": 60, "poke_balls_target": 50},
            {"poke_balls_target": 100},
            {"poke_balls_target": 0},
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
        self.listener = Gen2BattleListener()
        self.battle_mode = BATTLE_MODE_TRAINER
        for patch in (
            mock.patch.object(_listeners, "context", self.context),
            mock.patch.object(_listeners, "get_battle_mode", lambda: self.battle_mode),
            mock.patch.object(_listeners, "is_battle_intro_text_visible", lambda: False),
            mock.patch.object(_listeners, "get_battle_menu_cursor", lambda: "FIGHT"),
            mock.patch.object(_listeners, "get_last_battle_outcome", lambda ran_away: BattleOutcome.Lost),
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
        self.assertEqual([handler.__name__ for handler in self.context.controller_stack], ["fight_wild_battle"])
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
        ):
            for _ in _util.wait_until_overworld_control():
                frames["count"] += 1
        self.assertEqual(frames["count"], 40)
        self.assertGreater(emulator.press_button.call_count, 0)
        for call in emulator.press_button.call_args_list:
            self.assertEqual(call.args, ("B",))


if __name__ == "__main__":
    unittest.main()
