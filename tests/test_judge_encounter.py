"""
Tests for `judge_encounter`. These do not need a ROM.

Run with: python -m unittest tests.test_judge_encounter
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from tests.gen2_fixtures import SENTRET, SHINY_DV_BYTES, make_pokemon


class TestJudgeEncounter(unittest.TestCase):
    def test_a_stateful_filter_decides_once_and_survives_a_restart(self):
        from modules.battle_state import EncounterType
        from modules.context import context
        from modules.encounter import EncounterInfo, EncounterValue

        mon = make_pokemon(SENTRET, bytes(2))
        stats = SimpleNamespace(last_encounter=None)
        profile = SimpleNamespace(rom=SimpleNamespace(is_gen1=False))
        with (
            mock.patch.object(context, "profile", profile),
            mock.patch.object(context, "stats", stats),
            mock.patch("modules.map_gen2.get_current_map"),
            mock.patch("modules.map_gen2.get_player_coordinates"),
            mock.patch("modules.encounter.run_custom_catch_filters", side_effect=["wanted", False]) as decide,
        ):
            first = EncounterInfo.create(mon, EncounterType.Land)
            self.assertEqual(first.value, EncounterValue.CustomFilterMatch)
            stats.last_encounter = SimpleNamespace(pokemon=mon, outcome=None, matching_custom_catch_filters="wanted")
            restored = EncounterInfo.create(mon, EncounterType.Land)
            self.assertTrue(restored.is_repeat)
            self.assertEqual(restored.value, EncounterValue.CustomFilterMatch)
            decide.assert_called_once_with(mon)
            stats.last_encounter.outcome = "Caught"
            new = EncounterInfo.create(mon, EncounterType.Land)
            self.assertFalse(new.is_repeat)
            self.assertEqual(new.value, EncounterValue.Trash)
            self.assertEqual(decide.call_count, 2)

    def test_profile_reload_follows_shared_changes_and_local_overrides(self):
        import tempfile
        from pathlib import Path
        from modules.config import Config

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / "player"
            profile.mkdir()
            config = Config(root, strict=False)
            config.load(profile, strict=False)
            (root / "battle.yml").write_text("auto_catch: false\n")
            (root / "catch_block.yml").write_text("block_list: [Pidgey]\n")
            config.reload_file("battle")
            config.reload_file("catch_block")
            self.assertFalse(config.battle.auto_catch)
            self.assertEqual(config.catch_block.block_list, ["Pidgey"])
            (profile / "battle.yml").write_text("auto_catch: true\n")
            config.reload_file("battle")
            self.assertTrue(config.battle.auto_catch)
            (profile / "battle.yml").unlink()
            config.reload_file("battle")
            self.assertFalse(config.battle.auto_catch)

    def test_a_broken_catch_block_file_does_not_lose_a_shiny(self):
        from modules import encounter
        from modules.context import context
        from modules.encounter import EncounterValue, judge_encounter

        def reload_file(name):
            raise ValueError("bad yaml")

        config = SimpleNamespace(reload_file=reload_file, catch_block=SimpleNamespace(block_list=[]))
        stats = SimpleNamespace(last_encounter=None)
        with (
            mock.patch.object(context, "config", config),
            mock.patch.object(context, "stats", stats),
            mock.patch.object(encounter, "console") as console,
        ):
            self.assertEqual(judge_encounter(make_pokemon(SENTRET, SHINY_DV_BYTES)), EncounterValue.Shiny)

        console.print.assert_called_once()
        self.assertIn("catch_block.yml could not be read again", console.print.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
