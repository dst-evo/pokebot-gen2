"""
Tests for what logging an encounter prints to the console. These do not need a ROM.

Run with: python -m unittest tests.test_console_log
"""

import io
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from rich.console import Console

from tests.gen2_fixtures import SENTRET, SHINY_DV_BYTES, crystal_rom, make_pokemon


class TestConsoleLog(unittest.TestCase):
    def setUp(self):
        from modules import console, encounter
        from modules.context import context
        from modules.stats import StatsDatabase

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stats = StatsDatabase(SimpleNamespace(path=Path(directory.name), rom=crystal_rom()))
        self.addCleanup(self.stats._connection.close)
        self.output = io.StringIO()
        self.seconds = 1000.0
        printer = Console(theme=console.theme, file=self.output, width=80)
        for patch in (
            mock.patch.object(context, "stats", self.stats, create=True),
            mock.patch.object(context, "profile", SimpleNamespace(rom=crystal_rom()), create=True),
            mock.patch.object(console, "console", printer),
            mock.patch.object(encounter, "console", printer),
            mock.patch.object(encounter, "plugin_logging_encounter"),
            mock.patch.object(encounter, "_last_hunt_status", None),
            mock.patch.object(encounter.time, "monotonic", lambda: self.seconds),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def log(self, dv_bytes: bytes, to_console: bool) -> str:
        """:return: What logging this encounter printed."""
        from modules.battle_state import EncounterType
        from modules.context import context
        from modules.encounter import EncounterInfo, EncounterValue, log_encounter

        pokemon = make_pokemon(SENTRET, dv_bytes)
        info = EncounterInfo(
            pokemon=pokemon,
            encounter_time=datetime.now(timezone.utc),
            type=EncounterType.Land,
            value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_29", pretty_name="Route 29"),
            coordinates=(12, 7),
            bot_mode="Spin",
            catch_filters_result=None,
        )
        update = {"log_encounters_to_console": to_console, "log_encounters": True, "shared_stats_database": ""}
        self.output.seek(0)
        self.output.truncate()
        with mock.patch.object(context.config, "logging", context.config.logging.model_copy(update=update)):
            log_encounter(info)
        return self.output.getvalue()

    def test_every_encounter_is_printed_by_default(self):
        for _ in range(2):
            printed = self.log(b"\x12\x34", to_console=True)
            self.assertIn("Statistics", printed)
            self.assertGreater(printed.count("\n"), 10)

    def test_an_unattended_run_prints_one_line_now_and_then(self):
        printed = self.log(b"\x12\x34", to_console=False)
        self.assertEqual(
            printed, "Spin at Route 29: 1 encounters this phase, 1 in total, 0 shiny\n", "at the first one"
        )
        self.seconds += 29 * 60
        self.assertEqual(self.log(b"\x12\x35", to_console=False), "")
        self.seconds += 60
        printed = self.log(SHINY_DV_BYTES, to_console=False)
        self.assertRegex(
            printed, r"^Spin at Route 29: 3 encounters this phase, 3 in total, 1 shiny, [\d,]+ per hour\n$"
        )
        # The database still has every encounter.
        self.assertEqual(self.stats.count_encounters(), 3)


if __name__ == "__main__":
    unittest.main()
