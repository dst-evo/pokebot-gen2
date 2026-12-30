"""
Tests for the times in the stats database: how they are written, and that older ones are still read
and sorted correctly. These do not need a ROM.

Run with: python -m unittest tests.test_stats_time
"""

import sqlite3
import tempfile
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from tests.gen2_fixtures import SENTRET, SHINY_DV_BYTES, make_pokemon
from tests.test_stats_database import log_all_encounters

SUMMER_TIME = timezone(timedelta(hours=2))
NOON = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


class TestTimeFormat(unittest.TestCase):
    def test_writes_the_same_text_as_pythons_old_conversion(self):
        from modules.stats_time import to_database

        with warnings.catch_warnings(), sqlite3.connect(":memory:") as connection:
            warnings.simplefilter("ignore", DeprecationWarning)
            for value in (NOON, NOON + timedelta(microseconds=1), NOON + timedelta(milliseconds=500)):
                (old,) = connection.execute("SELECT ?", (value,)).fetchone()
                self.assertEqual(to_database(value), old)

    def test_reads_old_and_new_values_as_utc(self):
        from modules.stats_time import from_database

        for text in (
            "2026-12-01 12:00:00+00:00",
            "2026-12-01T12:00:00+00:00",
            "2026-12-01 14:00:00+02:00",
            "2026-12-01 12:00:00",
        ):
            self.assertEqual(from_database(text).isoformat(), "2026-12-01T12:00:00+00:00", text)
        self.assertEqual(from_database("2026-12-01 14:00:00.000250+02:00"), NOON + timedelta(microseconds=250))

    def test_other_time_zones_are_stored_in_utc(self):
        from modules.stats_time import from_database, to_database

        local = NOON.astimezone(SUMMER_TIME)
        self.assertEqual(to_database(local), "2026-12-01 12:00:00+00:00")
        self.assertEqual(to_database(NOON.replace(tzinfo=None)), "2026-12-01 12:00:00+00:00")
        self.assertEqual(from_database(to_database(local)), NOON)

    def test_text_sorts_by_time(self):
        from modules.stats_time import to_database

        offsets = (0, 1, 10, 500_000, 999_999, 1_000_000, 1_000_001)
        texts = [to_database(NOON + timedelta(microseconds=offset)) for offset in offsets]
        self.assertEqual(sorted(texts), texts)


class TestTimesInTheDatabase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.profile = SimpleNamespace(path=Path(directory.name))

    def open_database(self):
        from modules.stats import StatsDatabase

        database = StatsDatabase(self.profile)
        self.addCleanup(database._connection.close)
        return database

    def log_shiny(self, database, time):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        encounter = database.log_encounter(
            EncounterInfo(
                pokemon=make_pokemon(SENTRET, SHINY_DV_BYTES),
                encounter_time=time,
                type=EncounterType.Land,
                value=EncounterValue.Shiny,
                map=SimpleNamespace(name="ROUTE_29"),
                coordinates=(12, 7),
                bot_mode="Spin",
                catch_filters_result=None,
            ),
            finish_phase=True,
        )
        database.reset_shiny_phase(encounter)

    def test_nothing_uses_the_deprecated_conversion(self):
        with warnings.catch_warnings(), log_all_encounters():
            warnings.simplefilter("error", DeprecationWarning)
            database = self.open_database()
            self.log_shiny(database, NOON)
            database.clear_current_shiny_phase()
            self.assertEqual(self.open_database().last_encounter.encounter_time, NOON)

    def test_an_encounter_time_in_another_time_zone_keeps_its_moment(self):
        database = self.open_database()
        self.log_shiny(database, NOON.astimezone(SUMMER_TIME))
        self.assertEqual(self.open_database().last_encounter.encounter_time, NOON)

    def test_shiny_logs_sort_imported_times_with_other_offsets_correctly(self):
        from modules.web.dashboard import DashboardData

        database = self.open_database()
        for hours in range(4):
            self.log_shiny(database, NOON + timedelta(hours=hours))
        # As an import of old stats wrote them: phase 1 ended at 12:00 UTC, but its text sorts last.
        for phase, end in ((1, "2026-12-01 23:00:00+11:00"), (2, "2026-12-01T13:00:00")):
            database._connection.execute("UPDATE shiny_phases SET end_time = ? WHERE shiny_phase_id = ?", (end, phase))
        # Within one second, the fraction decides.
        database._connection.execute(
            "UPDATE shiny_phases SET end_time = '2026-12-01 14:00:00.250000+00:00' WHERE shiny_phase_id = 4"
        )
        database._connection.commit()

        self.assertEqual([phase.shiny_phase_id for phase in database.get_shiny_log()], [4, 3, 2, 1])
        snapshot = DashboardData(database.database_path, "test").snapshot()
        self.assertEqual([phase["shiny_phase_id"] for phase in snapshot["shiny_log"]], [4, 3, 2, 1])
        self.assertEqual(snapshot["shiny_log"][3]["end_time"], "2026-12-01T12:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
