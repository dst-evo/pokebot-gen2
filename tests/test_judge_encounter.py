"""
Tests for `judge_encounter`. These do not need a ROM.

Run with: python -m unittest tests.test_judge_encounter
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from tests.gen2_fixtures import SENTRET, SHINY_DV_BYTES, make_pokemon


class TestJudgeEncounter(unittest.TestCase):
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
