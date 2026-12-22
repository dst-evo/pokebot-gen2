import unittest
from dataclasses import replace
from unittest.mock import patch

from pydantic import ValidationError

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import MoneyMaker
from modules.modes.gen2 import money_maker as mm
from modules.modes.gen2._party import PartyMon


class MoneyMakerTests(unittest.TestCase):
    def test_routes_and_restarts(self):
        self.assertEqual(mm.stage_for((16, 1)), "prepare")
        for room in range(3, 8):
            self.assertEqual(mm.stage_for((16, room)), "battle")
        self.assertEqual(mm.stage_for((16, 8)), "credits")
        self.assertEqual(mm.stage_for((24, 4)), "return")
        self.assertEqual(mm.stage_for((24, 2)), "return")
        self.assertRaises(mm.BotModeError, mm.stage_for, (1, 1))

    def test_requirements(self):
        mon = PartyMon(0, 149, 55, 100, 100, 0, (19, 57, 0, 0), (5, 5, 0, 0), False)
        self.assertEqual(mm.missing_requirements([mon], 255, True), [])
        missing = mm.missing_requirements([replace(mon, is_egg=True)], 0, False)
        self.assertEqual(len(missing), 5)
        self.assertIn("Fog Badge", missing)
        self.assertIn("Storm Badge", missing)

    def test_budget_and_capacity(self):
        config = MoneyMaker()
        self.assertEqual(mm.shopping_list({}, 19999, config), {})
        self.assertEqual(mm.shopping_list({}, 22500, config), {16: 2})
        self.assertEqual(mm.shopping_list({16: 8, 39: 3}, 30000, config), {16: 2, 39: 2})
        self.assertEqual(mm.shopping_list(dict.fromkeys(range(100, 120), 1), 50000, config), {})
        self.assertRaises(ValidationError, MoneyMaker, target_money=1000000)

    def test_session_earnings_include_spending_and_losses(self):
        with patch.object(mm, "monotonic", side_effect=[0, 1800]):
            mode = mm.MoneyMakerMode()
            mode._initial, mode._money = 30000, 25000
            self.assertEqual(
                mode.money_stats(), {"runs": 0, "wins": 0, "losses": 0, "earned": -5000, "per_hour": -10000}
            )

    def test_backup_failure_prevents_shopping_and_battling(self):
        mode = mm.MoneyMakerMode()
        mon = PartyMon(0, 149, 55, 100, 100, 0, (19, 57, 0, 0), (5, 5, 0, 0), False)
        with (
            patch.object(mm, "context") as ctx,
            patch.object(mm, "assert_game_has_started"),
            patch.object(mm, "get_current_map_key", return_value=mm.CENTER),
            patch.object(mm, "get_party", return_value=[mon]),
            patch.object(mm, "read_symbol", return_value=bytes([255])),
            patch.object(mm, "has_visited_spawn", return_value=True),
            patch.object(mm, "backup_battery_save", side_effect=mm.BotModeError("missing save")),
            patch.object(mm, "_prepare") as prepare,
        ):
            ctx.rom.is_crystal = True
            with self.assertRaisesRegex(mm.BotModeError, "missing save"):
                next(mode.run())
            prepare.assert_not_called()

    def test_runs_and_loss_streak(self):
        mode = mm.MoneyMakerMode()
        with patch.object(mm, "get_current_map_key", return_value=(16, 3)):
            mode.on_trainer_battle_ended(BattleOutcome.Won)
            self.assertEqual(mode.runs, 0)
            for _ in range(3):
                mode.on_trainer_battle_ended(BattleOutcome.Lost)
        self.assertEqual(mode.runs, 3)
        self.assertTrue(mode.stop_reason(MoneyMaker(), 0))
        self.assertFalse(mode.stop_reason(MoneyMaker(max_losses_in_a_row=0), 0))
        with patch.object(mm, "get_current_map_key", return_value=mm.LANCE):
            mode.on_trainer_battle_ended(BattleOutcome.Won)
        self.assertEqual(mode.streak, 0)
        self.assertEqual(mode.wins, 1)
        self.assertTrue(mode.stop_reason(MoneyMaker(max_runs=4), 0))
        self.assertTrue(mode.stop_reason(MoneyMaker(target_money=100), 100))
