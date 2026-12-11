"""
Tests for `shiny_action` in battle.yml: what `handle_encounter()` does with a shiny. These do
not need a ROM: the game state, emulator and logging are replaced by stand-ins.

Run with: python -m unittest tests.test_shiny_action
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


class TestShinyAction(unittest.TestCase):
    def setUp(self):
        self.manual_calls = 0
        self.save_states = []
        self.emulator = SimpleNamespace(create_save_state=lambda suffix="": self.save_states.append(suffix))
        self.config = SimpleNamespace(
            battle=Battle(),
            logging=Logging(create_save_state_for_shiny=False),
            reload_file=mock.Mock(),
        )

        def set_manual_mode():
            self.manual_calls += 1

        patches = [
            mock.patch.object(context, "config", self.config),
            mock.patch.object(context, "emulator", self.emulator, create=True),
            mock.patch.object(context, "testing", False),
            mock.patch.object(context, "set_manual_mode", set_manual_mode),
            mock.patch("modules.encounter.get_game_state", return_value=GameState.BATTLE),
            mock.patch("modules.encounter.desktop_notification"),
            mock.patch("modules.encounter.log_encounter"),
            mock.patch("modules.encounter._save_pokemon_file"),
            mock.patch("modules.encounter.get_sprites_path", return_value=Path(".")),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_default_is_stop(self):
        self.assertEqual(Battle().shiny_action, "stop")
        action = handle_encounter(make_encounter(EncounterValue.Shiny), disable_auto_catch=True)
        self.assertEqual(action, BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)
        self.assertEqual(self.save_states, [])  # create_save_state_for_shiny is off in this test

    def test_continue_keeps_a_save_state_and_runs(self):
        self.config.battle = Battle(shiny_action="continue")
        action = handle_encounter(make_encounter(EncounterValue.Shiny), disable_auto_catch=True)
        self.assertEqual(action, BattleAction.RunAway)
        self.assertEqual(self.manual_calls, 0)
        # Made even though create_save_state_for_shiny is off: it is the only copy of the shiny.
        self.assertEqual(self.save_states, ["Shiny_Cyndaquil"])
        self.config.reload_file.assert_called_with("battle")

    def test_continue_also_wins_over_auto_catch(self):
        self.config.battle = Battle(shiny_action="continue", auto_catch=True)
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.RunAway)

    def test_continue_does_not_change_custom_filter_matches(self):
        self.config.battle = Battle(shiny_action="continue")
        action = handle_encounter(make_encounter(EncounterValue.CustomFilterMatch), disable_auto_catch=True)
        self.assertEqual(action, BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)

    def test_a_change_to_the_file_counts_at_the_next_shiny(self):
        def reload(attr):
            self.config.battle = Battle(shiny_action="continue")

        self.config.reload_file.side_effect = reload
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.RunAway)


if __name__ == "__main__":
    unittest.main()
