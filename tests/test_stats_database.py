"""
Tests for the stats database with Gen 2 (DV-based) encounters, and that the dashboard reads
what the bot writes. These do not need a ROM.

Run with: python -m unittest tests.test_stats_database
"""

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.gen2_fixtures import CYNDAQUIL, SENTRET, SHINY_DV_BYTES, UNOWN, make_pokemon


def log_encounters(enabled: bool = True):
    """
    Sets `logging.log_encounters`: on, every encounter is stored, not only shinies. The tests set it
    either way, since `context.config` comes from this checkout's `profiles/logging.yml`.
    """
    from modules.context import context

    logging_config = context.config.logging.model_copy(update={"log_encounters": enabled})
    return mock.patch.object(context.config, "logging", logging_config)


def log_all_encounters():
    """Turns on `logging.log_encounters`, so that every encounter is stored (not only shinies.)"""
    return log_encounters(True)


class TestUnownCatches(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profile = SimpleNamespace(path=Path(self._directory.name))
        self.databases = []

    def tearDown(self):
        for database in self.databases:
            database._connection.close()
        self._directory.cleanup()

    def open_database(self):
        from modules.stats import StatsDatabase

        database = StatsDatabase(self.profile)
        self.databases.append(database)
        return database

    def test_caught_unown_is_counted(self):
        from modules.battle_state import BattleOutcome, EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        database = self.open_database()
        info = EncounterInfo(
            pokemon=make_pokemon(UNOWN, SHINY_DV_BYTES),  # V
            encounter_time=datetime.now(timezone.utc) - timedelta(minutes=5),
            type=EncounterType.Land,
            value=EncounterValue.Shiny,
            map=SimpleNamespace(name="RUINS_OF_ALPH_INNER_CHAMBER"),
            coordinates=(5, 4),
            bot_mode="Spin",
            catch_filters_result=None,
            battle_outcome=BattleOutcome.Caught,
        )
        database.log_encounter(info)

        def unown_v(summaries):
            return next(summary for summary in summaries.values() if summary.species_name == "Unown (V)")

        self.assertEqual(unown_v(database._encounter_summaries).catches, 1)

        # The catch is stored, not only counted in memory.
        reopened = self.open_database()
        self.assertEqual(unown_v(reopened._encounter_summaries).catches, 1)


class TestStatsDatabase(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profile = SimpleNamespace(path=Path(self._directory.name))
        self.time = datetime.now(timezone.utc) - timedelta(minutes=30)
        self.databases = []

    def tearDown(self):
        for database in self.databases:
            database._connection.close()
        self._directory.cleanup()

    def open_database(self):
        from modules.stats import StatsDatabase

        database = StatsDatabase(self.profile)
        self.databases.append(database)
        return database

    def log(self, database, pokemon, bot_mode: str = "Spin", finish_phase: bool = False):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        self.time += timedelta(seconds=10)
        info = EncounterInfo(
            pokemon=pokemon,
            encounter_time=self.time,
            type=EncounterType.Land,
            value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_29"),
            coordinates=(12, 7),
            bot_mode=bot_mode,
            catch_filters_result=None,
        )
        return database.log_encounter(info, finish_phase=finish_phase)

    def test_legacy_box_and_party_payloads_remain_readable(self):
        from modules.stats import pokemon_from_stored_data
        from modules.pokemon import Pokemon

        for size in (80, 100):
            payload = bytes(range(size))
            restored = pokemon_from_stored_data(payload)
            self.assertIsInstance(restored, Pokemon)
            self.assertEqual(restored.data, payload)

    def test_new_database_is_empty(self):
        from modules.stats import current_schema_version

        database = self.open_database()
        self.assertEqual(database._get_schema_version(), current_schema_version)
        self.assertEqual(database.get_global_stats().totals.total_encounters, 0)
        self.assertIsNone(database.last_encounter)
        self.assertTrue((self.profile.path / "stats.db").is_file())

    def test_logs_dv_based_values(self):
        database = self.open_database()
        # Atk 1 / Def 2 / Spe 3 / Spc 4, so HP DV is 0b1010 = 10 and the sum is 20.
        encounter = self.log(database, make_pokemon(SENTRET, b"\x12\x34"))
        self.assertEqual(encounter.iv_sum, 20)
        self.assertEqual(encounter.shiny_value, 8 + 7 + 6 + 1)
        self.assertFalse(encounter.is_shiny)
        self.assertEqual(encounter.map, "ROUTE_29")
        self.assertEqual(encounter.coordinates, "12:7")

        totals = database.get_global_stats().totals
        self.assertEqual(totals.total_encounters, 1)
        self.assertEqual(totals.shiny_encounters, 0)
        self.assertEqual(totals.total_highest_iv_sum.value, 20)
        self.assertEqual(totals.total_lowest_sv.value, 22)

    def test_shiny_counts_and_phase_records(self):
        database = self.open_database()
        for dv_bytes in (b"\x00\x00", b"\xff\xff", b"\xfa\xa9"):
            self.log(database, make_pokemon(SENTRET, dv_bytes))
        self.log(database, make_pokemon(SENTRET, SHINY_DV_BYTES))

        totals = database.get_global_stats().totals
        self.assertEqual(totals.total_encounters, 4)
        self.assertEqual(totals.shiny_encounters, 1)
        self.assertEqual(totals.total_highest_iv_sum.value, 75)
        self.assertEqual(totals.total_lowest_iv_sum.value, 0)

        phase = database.current_shiny_phase
        self.assertEqual(phase.encounters, 4)
        # The shiny itself does not count towards 'closest to shiny' in its own phase.
        self.assertEqual(phase.lowest_sv.value, 1)
        self.assertEqual(phase.highest_sv.value, 31)
        self.assertEqual(phase.longest_streak.value, 4)

    def assert_first_shiny_is_counted(self, normal_encounters, shiny, key):
        """Logs a species' (or letter's) first shiny as the bot does, and compares every place that counts it."""
        database = self.open_database()
        for pokemon in normal_encounters:
            self.log(database, pokemon)
        encounter = self.log(database, shiny, finish_phase=True)

        summary = database._encounter_summaries[key]
        total = len(normal_encounters) + 1
        self.assertEqual(summary.shiny_encounters, 1)
        # What the console's table shows adds up to the phase that ended.
        self.assertEqual(database.get_global_stats().totals.phase_encounters, total)
        self.assertEqual(database.current_shiny_phase.encounters, total)
        self.assertEqual(database.current_shiny_phase.snapshot_species_encounters, summary.total_encounters)
        self.assertGreaterEqual(summary.phase_highest_iv_sum, shiny.ivs.sum())
        self.assertLessEqual(summary.phase_lowest_iv_sum, shiny.ivs.sum())

        # The stored numbers of the phase are the same.
        stored = database._connection.execute(
            "SELECT phase_encounters, phase_highest_iv_sum, phase_lowest_iv_sum, phase_highest_sv, phase_lowest_sv "
            "FROM phase_species WHERE shiny_phase_id = ? AND species_id = ?",
            (encounter.shiny_phase_id, key),
        ).fetchone()
        self.assertEqual(
            stored,
            (
                summary.phase_encounters,
                summary.phase_highest_iv_sum,
                summary.phase_lowest_iv_sum,
                summary.phase_highest_sv,
                summary.phase_lowest_sv,
            ),
        )
        phase_encounters = summary.phase_encounters
        phase_sv = summary.phase_highest_sv, summary.phase_lowest_sv

        database.reset_shiny_phase(encounter)
        self.assertEqual(database.last_shiny_species_phase_encounters, phase_encounters)
        reopened = self.open_database()
        self.assertEqual(reopened._encounter_summaries[key].total_encounters, summary.total_encounters)
        self.assertEqual(reopened._encounter_summaries[key].phase_encounters, 0)
        self.assertEqual(reopened.get_shiny_log()[0].encounters, total)
        return phase_encounters, phase_sv

    def test_the_very_first_encounter_being_shiny_counts_for_its_phase(self):
        result = self.assert_first_shiny_is_counted([], make_pokemon(SENTRET, SHINY_DV_BYTES), SENTRET)
        # No non-shiny came close, so there is no distance to show.
        self.assertEqual(result, (1, (None, None)))

    def test_a_shiny_after_a_normal_one_counts_for_its_phase(self):
        normal = make_pokemon(SENTRET, b"\x12\x34")
        result = self.assert_first_shiny_is_counted([normal], make_pokemon(SENTRET, SHINY_DV_BYTES), SENTRET)
        self.assertEqual(result, (2, (normal.shiny_value, normal.shiny_value)))

    def test_the_first_shiny_of_an_unown_letter_counts_for_its_phase(self):
        others = [make_pokemon(UNOWN, b"\x00\x00")]  # A
        result = self.assert_first_shiny_is_counted(others, make_pokemon(UNOWN, SHINY_DV_BYTES), 20121)  # V
        self.assertEqual(result, (1, (None, None)))

    def test_clearing_the_phase_also_clears_its_anti_shinies(self):
        from modules.pokemon_gen2 import PokemonGen2

        database = self.open_database()
        # Game Boy Pokémon are never anti-shiny, but the counter is there for every game.
        with mock.patch.object(PokemonGen2, "is_anti_shiny", True):
            self.log(database, make_pokemon(SENTRET, b"\x00\x00"))
        self.log(database, make_pokemon(SENTRET, b"\x12\x34"))
        self.assertEqual(self.open_database().current_shiny_phase.anti_shiny_encounters, 1)

        database.clear_current_shiny_phase()

        for opened in (database, self.open_database()):
            self.assertEqual(opened.current_shiny_phase.anti_shiny_encounters, 0)
            self.assertEqual(opened.current_shiny_phase.encounters, 0)
            self.assertEqual(opened.get_global_stats().totals.total_encounters, 2)

    def test_reset_shiny_phase_starts_a_new_phase(self):
        database = self.open_database()
        self.log(database, make_pokemon(SENTRET, b"\x00\x00"))
        shiny = self.log(database, make_pokemon(SENTRET, SHINY_DV_BYTES))
        database.reset_shiny_phase(shiny)
        self.assertIsNone(database.current_shiny_phase)

        self.log(database, make_pokemon(CYNDAQUIL, b"\x00\x00"))
        self.assertEqual(database.current_shiny_phase.shiny_phase_id, 2)
        self.assertEqual(database.current_shiny_phase.encounters, 1)

        shiny_log = database.get_shiny_log()
        self.assertEqual(len(shiny_log), 1)
        self.assertEqual(shiny_log[0].encounters, 2)
        self.assertEqual(shiny_log[0].shiny_encounter.species_name, "Sentret")

    def test_unown_letters_are_counted_separately(self):
        database = self.open_database()
        self.log(database, make_pokemon(UNOWN, b"\x00\x00"))  # A
        self.log(database, make_pokemon(UNOWN, b"\x00\x00"))  # A
        self.log(database, make_pokemon(UNOWN, SHINY_DV_BYTES))  # V

        summaries = database._encounter_summaries
        names = sorted(summary.species_name for summary in summaries.values())
        self.assertEqual(names, ["Unown (A)", "Unown (V)"])
        self.assertEqual(summaries[20100].total_encounters, 2)

        # Letters survive a restart of the bot.
        reopened = self.open_database()
        names = sorted(summary.species_name for summary in reopened._encounter_summaries.values())
        self.assertEqual(names, ["Unown (A)", "Unown (V)"])

    def test_a_new_shiny_like_an_old_one_is_not_a_repeat(self):
        from modules.context import context
        from modules.encounter import is_repeat_encounter

        with log_all_encounters():
            database = self.open_database()
            self.log(database, make_pokemon(SENTRET, SHINY_DV_BYTES))
            self.log(database, make_pokemon(CYNDAQUIL, b"\x00\x00"))

        # After a restart, a new shiny with the same species, level and DVs as an older one is still logged.
        reopened = self.open_database()
        with mock.patch.object(context, "stats", reopened):
            self.assertFalse(is_repeat_encounter(make_pokemon(SENTRET, SHINY_DV_BYTES)))

    def test_reloading_the_last_encounter_is_a_repeat(self):
        from modules.context import context
        from modules.encounter import is_repeat_encounter

        database = self.open_database()
        self.log(database, make_pokemon(SENTRET, SHINY_DV_BYTES))

        # Reloading the save state of the last encounter after a restart does not count that shiny twice.
        reopened = self.open_database()
        with mock.patch.object(context, "stats", reopened):
            self.assertTrue(is_repeat_encounter(make_pokemon(SENTRET, SHINY_DV_BYTES)))

    def test_the_previous_encounter_is_a_repeat(self):
        from modules.context import context
        from modules.encounter import is_repeat_encounter

        database = self.open_database()
        self.log(database, make_pokemon(CYNDAQUIL, b"\x12\x34"))
        with mock.patch.object(context, "stats", database):
            self.assertTrue(is_repeat_encounter(make_pokemon(CYNDAQUIL, b"\x12\x34")))
            self.assertFalse(is_repeat_encounter(make_pokemon(CYNDAQUIL, b"\x12\x35")))

    def test_every_encounter_is_stored_by_default(self):
        from modules.config.schemas_v1 import Logging

        # The default (as in the template), whatever this checkout's own `logging.yml` says.
        self.assertTrue(Logging().log_encounters)

    def test_only_encounters_of_interest_are_stored_with_log_encounters_off(self):
        database = self.open_database()
        with log_encounters(False):
            self.log(database, make_pokemon(SENTRET, b"\x00\x00"))
            self.log(database, make_pokemon(SENTRET, SHINY_DV_BYTES))
        self.assertEqual(database.count_encounters(), 1)
        self.assertTrue(
            database.has_encounter_with_personality_value(make_pokemon(SENTRET, SHINY_DV_BYTES).personality_value)
        )

    def make_encounter(self, pokemon, outcome=None):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        return EncounterInfo(
            pokemon=pokemon,
            encounter_time=self.time,
            type=EncounterType.Land,
            value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_29"),
            coordinates=(12, 7),
            bot_mode="Spin",
            catch_filters_result=None,
            battle_outcome=outcome,
        )

    def test_an_encounter_with_a_known_outcome_is_stored_in_one_commit(self):
        from modules.battle_state import BattleOutcome

        database = self.open_database()
        info = self.make_encounter(make_pokemon(SENTRET, SHINY_DV_BYTES), BattleOutcome.Caught)
        with mock.patch.object(database, "_commit", side_effect=database._commit) as commits:
            encounter = database.log_encounter(info, finish_phase=True)
            database.log_end_of_battle(BattleOutcome.Caught, info)  # Already known, so it changes nothing.
        self.assertEqual(commits.call_count, 1)
        self.assertIs(encounter.outcome, BattleOutcome.Caught)

        reopened = self.open_database()
        self.assertIs(reopened.last_encounter.outcome, BattleOutcome.Caught)
        self.assertEqual(reopened._encounter_summaries[SENTRET].catches, 1)

    def test_an_interrupted_write_stores_neither_the_encounter_nor_its_outcome(self):
        from modules.battle_state import BattleOutcome

        database = self.open_database()
        info = self.make_encounter(make_pokemon(SENTRET, SHINY_DV_BYTES), BattleOutcome.Caught)
        with mock.patch.object(database, "_commit", side_effect=ValueError("stopped")):
            with self.assertRaises(ValueError):
                database.log_encounter(info, finish_phase=True)
        self.assertIsNone(info.logged_encounter)

        for opened in (database, self.open_database()):
            self.assertEqual(opened.get_stats_snapshot()["totals"]["total_encounters"], 0)
            self.assertEqual(opened.count_encounters(), 0)
        database.log_encounter(info, finish_phase=True)
        self.assertEqual(self.open_database()._encounter_summaries[SENTRET].catches, 1)

    def test_the_outcome_of_an_encounter_without_a_row_does_not_wait_for_the_database(self):
        from modules.battle_state import BattleOutcome

        database = self.open_database()
        with log_encounters(False):
            info = self.make_encounter(make_pokemon(SENTRET, b"\x00\x00"))
            database.log_encounter(info)
            with closing(sqlite3.connect(database.database_path)) as other:
                other.execute("BEGIN IMMEDIATE")
                database.log_end_of_battle(BattleOutcome.RanAway, info)
            self.assertIs(info.logged_encounter.outcome, BattleOutcome.RanAway)

            # A catch counts, whether or not its encounter has a row.
            caught = self.make_encounter(make_pokemon(SENTRET, b"\x00\x01"))
            database.log_encounter(caught)
            database.log_end_of_battle(BattleOutcome.Caught, caught)
        self.assertEqual(self.open_database()._encounter_summaries[SENTRET].catches, 1)

    def test_stored_encounters_come_back_as_gen2_pokemon(self):
        from modules.pokemon_gen2 import PokemonGen2

        with log_all_encounters():
            database = self.open_database()
            self.log(database, make_pokemon(CYNDAQUIL, b"\x6b\xfe", level=7))
            self.log(database, make_pokemon(CYNDAQUIL, SHINY_DV_BYTES, level=8))

        reopened = self.open_database()
        self.assertEqual(reopened.last_encounter.encounter_id, 2)
        log = reopened.get_encounter_log()
        self.assertEqual(len(log), 2)
        for encounter in log:
            self.assertIsInstance(encounter.pokemon, PokemonGen2)
        self.assertEqual({encounter.pokemon.level for encounter in log}, {7, 8})
        self.assertEqual(reopened.get_global_stats().totals.total_encounters, 2)
        self.assertEqual(reopened._next_encounter_id, 3)

    def test_dashboard_reads_what_the_bot_writes(self):
        from modules.web.dashboard import DashboardData

        with log_all_encounters():
            database = self.open_database()
            for dv_bytes in (b"\x00\x00", b"\xff\xff", b"\xfa\xa9"):
                self.log(database, make_pokemon(CYNDAQUIL, dv_bytes), bot_mode="Soft Resets")

        snapshot = DashboardData(self.profile.path / "stats.db", "test").snapshot()
        self.assertNotIn("stale", snapshot)
        self.assertEqual(snapshot["totals"]["encounters"], 3)
        self.assertEqual(snapshot["totals"]["logged_encounters"], 3)
        self.assertEqual(snapshot["phase"]["encounters"], 3)
        self.assertEqual(snapshot["phase"]["records"]["best_dv_sum"]["dv_sum"], 75)
        self.assertEqual(snapshot["phase"]["records"]["closest_to_shiny"]["dvs_off"], 1)
        self.assertEqual(snapshot["recent"][0]["encounter_id"], 3)
        self.assertEqual(snapshot["species"][0]["species_name"], "Cyndaquil")

    def test_refuses_newer_schema(self):
        from modules.stats import StatsDatabaseSchemaTooNew, current_schema_version

        self.open_database()._connection.close()
        self.databases.clear()
        connection = sqlite3.connect(self.profile.path / "stats.db")
        connection.execute("UPDATE schema_version SET version = ?", (current_schema_version + 1,))
        connection.commit()
        connection.close()
        with self.assertRaises(StatsDatabaseSchemaTooNew):
            self.open_database()


class TestStatsSchemaMigration(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profile = SimpleNamespace(path=Path(self._directory.name))
        self.time = datetime.now(timezone.utc) - timedelta(minutes=30)
        self.databases = []

    def tearDown(self):
        for database in self.databases:
            database._connection.close()
        self._directory.cleanup()

    def open_database(self):
        from modules.stats import StatsDatabase

        database = StatsDatabase(self.profile)
        self.databases.append(database)
        return database

    def log(self, database, pokemon):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        self.time += timedelta(seconds=10)
        info = EncounterInfo(
            pokemon=pokemon,
            encounter_time=self.time,
            type=EncounterType.Land,
            value=EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_29"),
            coordinates=(12, 7),
            bot_mode="Spin",
            catch_filters_result=None,
        )
        return database.log_encounter(info)

    def make_version_3_database(self):
        """Creates a database with one encounter, then turns it back into schema version 3."""
        with log_all_encounters():
            database = self.open_database()
            self.log(database, make_pokemon(SENTRET, b"\x12\x34"))
        database._connection.close()
        self.databases.clear()

        connection = sqlite3.connect(self.profile.path / "stats.db")
        connection.execute("DROP INDEX encounters_roamers")
        connection.execute("ALTER TABLE encounters DROP COLUMN game")
        connection.execute("ALTER TABLE shiny_phases DROP COLUMN game")
        connection.execute("UPDATE schema_version SET version = 3")
        connection.commit()
        connection.close()

    def read_raw_schema(self) -> tuple[list[str], int]:
        connection = sqlite3.connect(self.profile.path / "stats.db")
        try:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(encounters)")]
            version = connection.execute("SELECT version FROM schema_version").fetchone()[0]
        finally:
            connection.close()
        return columns, version

    def test_backup_contains_the_old_schema_and_encounters_even_after_a_multi_version_upgrade(self):
        self.make_version_3_database()
        directory = self.profile.path / "backups"
        self.assertFalse(directory.exists())
        self.open_database()
        self.open_database()
        (path,) = directory.iterdir()
        self.assertRegex(path.name, r"^stats_v3_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.db$")
        with closing(sqlite3.connect(path)) as backup:
            self.assertEqual(backup.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(backup.execute("SELECT version FROM schema_version").fetchone(), (3,))
            self.assertNotIn("game", [r[1] for r in backup.execute("PRAGMA table_info(encounters)")])
            self.assertEqual(backup.execute("SELECT species_id FROM encounters").fetchall(), [(SENTRET,)])

    def test_failed_backup_stops_migration_and_can_be_retried(self):
        self.make_version_3_database()
        with mock.patch.object(Path, "rename", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "upgrade was cancelled.*disk full"):
                self.open_database()
        columns, version = self.read_raw_schema()
        self.assertEqual(version, 3)
        self.assertNotIn("game", columns)
        self.assertEqual(list((self.profile.path / "backups").iterdir()), [])
        self.assertEqual(self.open_database().count_encounters(), 1)

    def test_inconsistent_backup_is_rejected_before_any_schema_change(self):
        self.make_version_3_database()
        with closing(sqlite3.connect(self.profile.path / "stats.db")) as db:
            # Create a check violation that SQLite can copy but quick_check will reject.
            db.execute("CREATE TABLE invalid_data (value INTEGER CHECK (value > 0))")
            db.execute("PRAGMA ignore_check_constraints=ON")
            db.execute("INSERT INTO invalid_data VALUES (-1)")
            db.commit()
        with self.assertRaisesRegex(RuntimeError, "consistency check"):
            self.open_database()
        self.assertEqual(self.read_raw_schema()[1], 3)
        self.assertEqual(list((self.profile.path / "backups").iterdir()), [])

    def test_two_bots_racing_to_upgrade_create_one_backup(self):
        from modules.stats import StatsDatabase, current_schema_version

        self.make_version_3_database()
        ready = threading.Barrier(2, timeout=10)
        update = StatsDatabase._update_schema

        def upgrade_together(database, version, owner):
            ready.wait()  # Both connections have read version 3 before either gets the write lock.
            return update(database, version, owner)

        with mock.patch.object(StatsDatabase, "_update_schema", upgrade_together), ThreadPoolExecutor(2) as pool:
            bots = [pool.submit(self.open_database) for _ in range(2)]
            for bot in bots:
                self.assertEqual(bot.result()._get_schema_version(), current_schema_version)
        self.assertEqual(len(list((self.profile.path / "backups").glob("stats_v3_*.db"))), 1)

    def test_interrupted_migration_can_run_again(self):
        from modules.stats import StatsDatabase, current_schema_version

        self.make_version_3_database()

        original_execute_write = StatsDatabase._execute_write
        interrupted_databases = []

        def interrupt_while_filling_in_game(self_, query, parameters=()):
            if query.startswith("UPDATE encounters SET game"):
                interrupted_databases.append(self_)
                raise KeyboardInterrupt
            return original_execute_write(self_, query, parameters)

        clock = mock.patch("modules.stats.datetime", wraps=datetime)
        clock.start().now.return_value = datetime(2026, 12, 21, 13, 30)
        self.addCleanup(clock.stop)
        with mock.patch.object(StatsDatabase, "_execute_write", interrupt_while_filling_in_game):
            with self.assertRaises(KeyboardInterrupt):
                self.open_database()
        self.assertEqual(len(interrupted_databases), 1)
        original = self.profile.path / "backups" / "stats_v3_2026-12-21_13-30-00.db"
        before = original.read_bytes()

        # Nothing of the interrupted migration was kept, not even the `ALTER TABLE`.
        columns, version = self.read_raw_schema()
        self.assertNotIn("game", columns)
        self.assertEqual(version, 3)

        database = self.open_database()
        self.assertEqual(database._get_schema_version(), current_schema_version)
        self.assertEqual(database.count_encounters(), 1)
        self.assertEqual(original.read_bytes(), before)
        self.assertTrue(original.with_name(original.stem + "_1.db").is_file())

    def test_migration_skips_when_already_done(self):
        from modules.stats import current_schema_version

        database = self.open_database()
        # Another bot sharing the database could have updated it after this one read the version.
        self.assertEqual(database._update_schema(3), current_schema_version)
        self.assertEqual(database._get_schema_version(), current_schema_version)
        self.assertFalse(database._connection.in_transaction)
        self.assertFalse((self.profile.path / "backups").exists())

    def index_names(self) -> set[str]:
        connection = sqlite3.connect(self.profile.path / "stats.db")
        try:
            return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        finally:
            connection.close()

    def change_database(self, *statements):
        """Closes the database and changes it, as if an older version of the bot had made it."""
        for database in self.databases:
            database._connection.close()
        self.databases.clear()
        with closing(sqlite3.connect(self.profile.path / "stats.db")) as connection:
            for statement in statements:
                connection.execute(statement)
            connection.commit()

    def assert_has_current_indexes(self):
        self.assertLessEqual({"encounters_shiny_phase_id", "encounters_roamers"}, self.index_names())
        self.assertNotIn("encounters_personality_value", self.index_names())

    def test_encounter_indexes_exist(self):
        from modules.stats import current_schema_version

        self.open_database()
        self.assert_has_current_indexes()

        # A version 4 database gets them when it is updated.
        self.change_database(
            "DROP INDEX encounters_shiny_phase_id",
            "DROP INDEX encounters_roamers",
            "UPDATE schema_version SET version = 4",
        )
        self.assertEqual(self.open_database()._get_schema_version(), current_schema_version)
        self.assert_has_current_indexes()

    def test_indexes_are_replaced_without_a_new_schema_version(self):
        with log_all_encounters():
            database = self.open_database()
            self.log(database, make_pokemon(SENTRET, b"\x12\x34"))
        version = database._get_schema_version()
        self.change_database(
            "DROP INDEX encounters_roamers",
            "CREATE INDEX encounters_personality_value ON encounters (personality_value)",
        )

        database = self.open_database()
        self.assert_has_current_indexes()
        self.assertEqual(database._get_schema_version(), version)
        self.assertFalse((self.profile.path / "backups").exists())
        self.assertEqual(database.count_encounters(), 1)

        # Nothing is left to do for a second bot, so it opens the database while the first one writes.
        database._begin_write()
        self.open_database()
        database._commit()

    def test_queries_use_the_indexes(self):
        database = self.open_database()
        queries = []
        database._connection.set_trace_callback(queries.append)
        database.has_seen_roamer(243)
        list(database.query_encounters("shiny_phase_id = 1"))
        list(database.query_encounters("game = 'Crystal'"))
        database._connection.set_trace_callback(None)

        plans = [database._connection.execute(f"EXPLAIN QUERY PLAN {query}").fetchall()[0][3] for query in queries]
        self.assertEqual(len(plans), 3)
        self.assertRegex(plans[0], r"^SEARCH encounters USING .*INDEX encounters_roamers \(game=\? AND species_id=\?\)")
        self.assertIn("INDEX encounters_shiny_phase_id (shiny_phase_id=?)", plans[1])
        # The newest rows of a game are at the end, so reading backwards by ID finds them at once. An
        # index that starts with `game` would make SQLite sort all of the game's encounters instead.
        self.assertNotIn("encounters_roamers", plans[2])


if __name__ == "__main__":
    unittest.main()
