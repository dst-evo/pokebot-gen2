"""
Tests for auto-catching in Gen 1/2: what `handle_encounter()` decides with `auto_catch` in
battle.yml, and which ball the bot throws. These do not need a ROM: the game state, emulator and
memory are replaced by stand-ins.

Run with: python -m unittest tests.test_auto_catch
"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.config.schemas_v1 import Battle, Logging
from modules.context import context
from modules.encounter import EncounterValue, handle_encounter
from modules.memory import GameState
from modules.modes import BattleAction


def make_encounter(value: EncounterValue):
    pokemon = SimpleNamespace(
        species=SimpleNamespace(name="Cyndaquil"),
        species_name_for_stats="Cyndaquil",
        is_shiny=value is EncounterValue.Shiny,
    )
    return SimpleNamespace(pokemon=pokemon, value=value, battle_action=None, catch_filters_result=None, type=None)


class TestHandleEncounter(unittest.TestCase):
    def setUp(self):
        self.manual_calls = 0
        self.config = SimpleNamespace(
            battle=Battle(),
            logging=Logging(create_save_state_for_shiny=False),
            reload_file=mock.Mock(),
        )

        def set_manual_mode():
            self.manual_calls += 1

        patches = [
            mock.patch.object(context, "config", self.config),
            mock.patch.object(context, "testing", False),
            mock.patch.object(context, "set_manual_mode", set_manual_mode),
            mock.patch("modules.encounter.get_game_state", return_value=GameState.BATTLE),
            mock.patch("modules.gui.desktop_notification.desktop_notification"),
            mock.patch("modules.encounter.log_encounter"),
            mock.patch("modules.encounter._save_pokemon_file"),
            mock.patch("modules.encounter.get_sprites_path", return_value=Path(".")),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_auto_catch_catches_a_shiny(self):
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.Catch)
        self.assertEqual(self.manual_calls, 0)
        self.config.reload_file.assert_called_with("battle")

    def test_without_auto_catch_the_bot_stops(self):
        self.config.battle = Battle(auto_catch=False)
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)

    def test_modes_that_reset_always_stop(self):
        action = handle_encounter(make_encounter(EncounterValue.Shiny), disable_auto_catch=True)
        self.assertEqual(action, BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)

    def test_a_change_to_the_file_counts_at_the_next_shiny(self):
        def reload(attr):
            self.config.battle = Battle(auto_catch=False)

        self.config.reload_file.side_effect = reload
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.CustomAction)

    def test_other_pokemon_are_run_from(self):
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Trash)), BattleAction.RunAway)
        self.config.reload_file.assert_not_called()


class TestBallChoice(unittest.TestCase):
    def balls(self, is_gen1: bool, items: list[tuple[int, int]]):
        from modules.modes.gen2 import _catch

        data = b"".join(bytes(item) for item in items)
        memory = {
            ("wNumBagItems" if is_gen1 else "wNumBalls"): bytes([len(items)]),
            ("wBagItems" if is_gen1 else "wBalls"): data,
        }

        def read_symbol(name, size=1):
            return (memory[name] + bytes(size))[:size]

        with (
            mock.patch.object(type(context), "rom", SimpleNamespace(is_gen1=is_gen1)),
            mock.patch.object(_catch, "read_symbol", read_symbol),
        ):
            return [(position, item) for position, item, _ in _catch.get_balls()]

    def test_gen2_best_ball_first_and_never_a_master_ball(self):
        # Master Ball, Poké Ball, Ultra Ball (empty), Great Ball, Level Ball
        items = [(0x01, 1), (0x05, 9), (0x02, 0), (0x04, 3), (0x9F, 1)]
        self.assertEqual(self.balls(False, items), [(3, 0x04), (1, 0x05), (4, 0x9F)])

    def test_gen1_balls_among_other_items(self):
        # Potion, Poké Ball, Master Ball, Ultra Ball, Town Map
        items = [(0x14, 2), (0x04, 5), (0x01, 1), (0x02, 2), (0x05, 1)]
        self.assertEqual(self.balls(True, items), [(3, 0x02), (1, 0x04)])

    def test_no_balls(self):
        self.assertEqual(self.balls(False, [(0x01, 1)]), [])


if __name__ == "__main__":
    unittest.main()
