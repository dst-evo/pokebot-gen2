"""
Unit tests for the live encounter dashboard's data. These do not need a ROM.

Run with: python -m unittest tests.test_dashboard
"""

import math
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random

from modules.web.dashboard import DashboardData, _decode, _name_and_dvs, _phase_length_distribution

CYNDAQUIL = 155


def party_struct(species_id: int, dv_bytes: bytes, level: int = 5) -> bytes:
    data = bytearray(48)
    data[0x00] = species_id
    data[0x15:0x17] = dv_bytes
    data[0x1F] = level
    return bytes(data)


class TestDashboardData(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        # Not in tearDown(), which comes before the other cleanups: Windows can't delete a database that is open.
        self.addCleanup(self._directory.cleanup)
        self.database_path = Path(self._directory.name) / "stats.db"
        connection = sqlite3.connect(self.database_path)
        connection.executescript("""
            CREATE TABLE encounter_summaries (
                species_id INT, species_name TEXT, total_encounters INT, shiny_encounters INT, catches INT,
                phase_encounters INT, last_encounter_time DATETIME);
            CREATE TABLE shiny_phases (
                shiny_phase_id INT, start_time DATETIME, end_time DATETIME, shiny_encounter_id INT,
                encounters INT, longest_streak INT, longest_streak_species INT,
                current_streak INT, current_streak_species INT);
            CREATE TABLE encounters (
                encounter_id INT PRIMARY KEY, shiny_phase_id INT, encounter_time DATETIME, map TEXT,
                bot_mode TEXT, type TEXT, outcome INT, data BLOB);
            """)
        now = datetime.now(timezone.utc)
        self.start = now - timedelta(minutes=10)
        encounters = [
            # Atk 15 / Def 15 / Spe 15 / Spc 15: best DV sum (75)
            party_struct(CYNDAQUIL, bytes([0xFF, 0xFF])),
            # Atk 10 / Def 10 / Spe 10 / Spc 9: one DV off shiny
            party_struct(CYNDAQUIL, bytes([0xAA, 0xA9])),
            # All zero: worst DV sum
            party_struct(CYNDAQUIL, bytes([0x00, 0x00])),
        ]
        for index, data in enumerate(encounters):
            connection.execute(
                "INSERT INTO encounters VALUES (?, 1, ?, 'ELMS_LAB', 'Soft Resets', 'gift', NULL, ?)",
                (index, str(self.start + timedelta(minutes=index + 1)), data),
            )
        connection.execute(
            "INSERT INTO encounter_summaries VALUES (?, 'Cyndaquil', 3, 0, 0, 3, ?)",
            (CYNDAQUIL, str(now)),
        )
        connection.execute(
            "INSERT INTO shiny_phases VALUES (1, ?, NULL, NULL, 3, 3, ?, 3, ?)",
            (str(self.start), CYNDAQUIL, CYNDAQUIL),
        )
        connection.commit()
        connection.close()

    def test_status(self):
        data = DashboardData(self.database_path, "test").status()

        self.assertEqual(data["last_encounter"]["encounter_id"], 2)
        self.assertEqual(data["last_encounter"]["species_name"], "Cyndaquil")
        self.assertEqual(data["last_encounter"]["bot_mode"], "Soft Resets")
        self.assertEqual(data["last_encounter"]["dv_sum"], 0)
        self.assertEqual(data["phase_encounters"], 3)
        self.assertIsNone(data["game"])

    def test_snapshot(self):
        data = DashboardData(self.database_path, "test").snapshot()

        self.assertEqual(data["totals"]["encounters"], 3)
        self.assertEqual(data["totals"]["logged_encounters"], 3)
        self.assertEqual(data["phase"]["encounters"], 3)
        self.assertEqual(data["phase"]["longest_streak"], {"value": 3, "species_name": "Cyndaquil"})

        records = data["phase"]["records"]
        self.assertEqual(records["best_dv_sum"]["dv_sum"], 75)
        self.assertEqual(records["worst_dv_sum"]["dv_sum"], 0)
        self.assertEqual(records["closest_to_shiny"]["shiny_value"], 1)
        self.assertEqual(records["closest_to_shiny"]["dvs_off"], 1)
        self.assertEqual(records["near_misses"], 1)

        self.assertEqual([entry["encounter_id"] for entry in data["recent"]], [2, 1, 0])
        self.assertEqual(sum(hour["count"] for hour in data["rate"]["hourly"]), 3)
        self.assertEqual(data["species"][0]["total_best_dv_sum"], 75)

    def test_picks_up_new_encounters(self):
        dashboard = DashboardData(self.database_path, "test")
        dashboard.snapshot()

        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "INSERT INTO encounters VALUES (3, 1, ?, 'ELMS_LAB', 'Soft Resets', 'gift', NULL, ?)",
            (str(datetime.now(timezone.utc)), party_struct(CYNDAQUIL, bytes([0xEA, 0xAA]))),
        )
        connection.commit()
        connection.close()

        data = dashboard.snapshot()
        self.assertEqual(data["totals"]["logged_encounters"], 4)
        self.assertTrue(data["recent"][0]["is_shiny"])
        # Shinies do not count as 'closest to shiny'.
        self.assertNotIn("records", data)
        # All-time records are on the history page. Shinies do not count as 'closest to shiny' there either.
        self.assertEqual(dashboard.history()["records"]["closest_to_shiny"]["shiny_value"], 1)

    def add_encounters(self, connection, ids, random):
        species = (CYNDAQUIL, 16, 19, 201)  # with Unown, whose letter comes from its DVs
        connection.executemany(
            "INSERT INTO encounters (encounter_id, shiny_phase_id, encounter_time, map, bot_mode, type, data) "
            "VALUES (?, ?, ?, 'ROUTE_29', 'Spin', 'land', ?)",
            [
                (
                    index,
                    1 + index // 150,
                    str(self.start + timedelta(minutes=index + 1)),
                    party_struct(random.choice(species), random.randbytes(2)),
                )
                for index in ids
            ],
        )
        connection.commit()

    def assert_same_as_read_from_scratch(self, dashboard):
        def without_times(value):
            if isinstance(value, dict):
                return {k: without_times(v) for k, v in value.items() if k not in ("generated_at", "duration_seconds")}
            return [without_times(entry) for entry in value] if isinstance(value, list) else value

        for page in ("history", "snapshot"):
            with self.subTest(page=page):
                fresh = getattr(DashboardData(self.database_path, "test"), page)()
                self.assertEqual(without_times(fresh), without_times(getattr(dashboard, page)()))

    def test_added_up_encounters_match_a_full_read(self):
        random = Random(1)
        dashboard = DashboardData(self.database_path, "test")
        connection = sqlite3.connect(self.database_path)
        self.addCleanup(connection.close)
        for first, last in ((100, 150), (150, 151), (151, 500)):
            self.add_encounters(connection, range(first, last), random)
            self.assert_same_as_read_from_scratch(dashboard)
        # An outcome that is written later, by another connection.
        connection.execute("UPDATE encounters SET outcome = 7 WHERE encounter_id = 499")
        connection.commit()
        self.assert_same_as_read_from_scratch(dashboard)
        # Reset statistics, and by the next look there are more encounters than before.
        connection.execute("DELETE FROM encounters")
        self.start += timedelta(seconds=30)
        self.add_encounters(connection, range(0, 600), random)
        self.assert_same_as_read_from_scratch(dashboard)

    def test_the_short_way_to_read_a_pokemon_gives_the_same_values(self):
        random = Random(2)
        for species_id in range(256):
            data = party_struct(species_id, random.randbytes(2))
            with self.subTest(species_id=species_id):
                try:
                    pokemon = _decode(data)
                    expected = (pokemon.species_name_for_stats, pokemon.dvs)
                except Exception as error:
                    with self.assertRaises(type(error)):
                        _name_and_dvs(data)
                else:
                    self.assertEqual(expected, _name_and_dvs(data))

    def test_the_status_bar_does_not_wait_for_the_history(self):
        dashboard = DashboardData(self.database_path, "test")
        with dashboard._lock, ThreadPoolExecutor(1) as executor:
            status = executor.submit(dashboard.status).result(timeout=5)
        self.assertIsNotNone(status["last_encounter"])

    def test_history(self):
        data = DashboardData(self.database_path, "test").history()

        self.assertEqual(data["logged_encounters"], 3)
        self.assertEqual(sum(data["hourly"]["counts"]), 3)
        self.assertFalse(data["hourly"]["truncated"])

        dvs = data["dvs"]
        self.assertEqual(dvs["count"], 3)
        self.assertEqual(dvs["per_stat"]["attack"][15], 1)
        self.assertEqual(dvs["per_stat"]["special"][9], 1)
        self.assertEqual(dvs["dv_sum"][75], 1)
        self.assertEqual(dvs["dv_sum"][0], 1)
        self.assertEqual(dvs["shiny_distance"][1], 1)
        self.assertAlmostEqual(sum(dvs["dv_sum_expected"]), 1)
        self.assertAlmostEqual(sum(dvs["shiny_distance_expected"]), 1)
        self.assertAlmostEqual(dvs["shiny_distance_expected"][0], 1 / 8192)
        self.assertEqual(sum(entry["count"] for entry in dvs["hidden_power"]), 3)

        phases = data["phases"]
        self.assertEqual(len(phases["list"]), 1)
        self.assertIsNone(phases["list"][0]["end_time"])
        self.assertIsNone(phases["summary"])
        self.assertAlmostEqual(phases["expected_median"], 5678, delta=1)
        # The current phase is not finished, so it is not in the distribution yet.
        self.assertEqual(sum(entry["count"] for entry in phases["length_distribution"]), 0)

        odds = data["odds"]
        self.assertEqual(odds["encounters"], 3)
        self.assertEqual(odds["shinies"], 0)
        self.assertAlmostEqual(odds["chance_at_most_this_many"], math.exp(-3 / 8192))

    def test_history_finished_phase(self):
        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "UPDATE shiny_phases SET end_time = ?, shiny_encounter_id = 1", (str(datetime.now(timezone.utc)),)
        )
        connection.execute("UPDATE encounter_summaries SET shiny_encounters = 1")
        connection.commit()
        connection.close()

        data = DashboardData(self.database_path, "test").history()
        self.assertEqual(data["phases"]["summary"]["finished"], 1)
        self.assertEqual(data["phases"]["length_distribution"][0]["count"], 1)
        self.assertEqual(data["phases"]["list"][0]["species_name"], "Cyndaquil")
        self.assertAlmostEqual(data["phases"]["list"][0]["chance_within"], 1 - (8191 / 8192) ** 3)
        self.assertGreater(data["odds"]["chance_at_least_this_many"], 0)
        self.assertLess(data["odds"]["chance_at_least_this_many"], 0.001)

    def test_phase_length_distribution(self):
        distribution = _phase_length_distribution([0, 1, 2000, 2001, 24000, 24001, 90000])

        self.assertEqual([entry["count"] for entry in distribution], [3, 1] + [0] * 9 + [1, 2])
        self.assertEqual((distribution[0]["from"], distribution[0]["to"]), (1, 2000))
        self.assertEqual((distribution[1]["from"], distribution[1]["to"]), (2001, 4000))
        self.assertEqual((distribution[-1]["from"], distribution[-1]["to"]), (24001, None))
        self.assertAlmostEqual(sum(entry["expected"] for entry in distribution), 1)
        self.assertAlmostEqual(distribution[0]["expected"], 1 - (8191 / 8192) ** 2000)
        self.assertAlmostEqual(distribution[-1]["expected"], (8191 / 8192) ** 24000)

    def test_before_the_bot_created_the_database(self):
        missing = Path(self._directory.name) / "new" / "stats.db"
        dashboard = DashboardData(missing, "new")

        for data in (dashboard.snapshot(), dashboard.status(), dashboard.history(), dashboard.shinies()):
            self.assertTrue(data["no_database"])
        self.assertEqual(dashboard.snapshot()["totals"]["encounters"], 0)
        self.assertIsNone(dashboard.status()["last_encounter"])
        self.assertFalse(missing.exists())

        # Once the bot has created it, the next request reads it.
        missing.parent.mkdir()
        missing.write_bytes(self.database_path.read_bytes())
        data = dashboard.status()
        self.assertNotIn("no_database", data)
        self.assertEqual(
            data, {**DashboardData(self.database_path, "new").status(), "generated_at": data["generated_at"]}
        )

    def test_never_writes(self):
        dashboard = DashboardData(self.database_path, "test")
        connection = dashboard._connect()
        with self.assertRaises(sqlite3.OperationalError):
            connection.execute("DELETE FROM encounters")
        connection.close()

    def test_unchanged_database_is_not_read_again(self):
        import os
        from unittest import mock

        dashboard = DashboardData(self.database_path, "test")
        first = dashboard.snapshot()
        status = dashboard.status()
        with mock.patch.object(dashboard, "_connect", side_effect=AssertionError("read again")):
            self.assertEqual(first["totals"], dashboard.snapshot()["totals"])
            self.assertEqual(status, dashboard.status())
        # Once the bot writes (the file changes), it is read again.
        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "INSERT INTO encounters (encounter_id, shiny_phase_id, encounter_time, map, bot_mode, type, outcome, data) "
            "VALUES (99, 1, ?, 'ELMS_LAB', 'Soft Resets', 'gift', NULL, ?)",
            (str(datetime.now(timezone.utc)), party_struct(CYNDAQUIL, bytes([0x12, 0x34]))),
        )
        connection.commit()
        connection.close()
        stat = self.database_path.stat()
        os.utime(self.database_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
        with mock.patch.object(dashboard, "_connect", wraps=dashboard._connect) as connect:
            dashboard.snapshot()
        connect.assert_called()
        self.assertEqual(dashboard._last_encounter_id, 99)


class TestPhaseRecords(unittest.TestCase):
    """Phase records are added up as encounters come in; clearing the phase moves its start forward."""

    setUp = TestDashboardData.setUp

    def write(self, sql: str, *parameters):
        import os

        connection = sqlite3.connect(self.database_path)
        connection.execute(sql, parameters)
        connection.commit()
        connection.close()
        stat = self.database_path.stat()
        os.utime(self.database_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))

    def add_encounter(self, encounter_id: int, time: datetime, dv_bytes: bytes):
        self.write(
            "INSERT INTO encounters VALUES (?, 1, ?, 'ELMS_LAB', 'Soft Resets', 'gift', NULL, ?)",
            encounter_id,
            str(time),
            party_struct(CYNDAQUIL, dv_bytes),
        )

    def test_clearing_the_phase(self):
        from unittest import mock

        from modules.web import dashboard as dashboard_module

        dashboard = DashboardData(self.database_path, "test")
        records = dashboard.snapshot()["phase"]["records"]
        self.assertEqual((records["logged_encounters"], records["best_dv_sum"]["dv_sum"]), (3, 75))

        # Cleared after the first encounter: only the ones from the new start time on count.
        self.write("UPDATE shiny_phases SET start_time = ?", str(self.start + timedelta(minutes=1, seconds=30)))
        self.add_encounter(3, datetime.now(timezone.utc), bytes([0x55, 0x55]))
        data = dashboard.snapshot()
        records = data["phase"]["records"]
        self.assertEqual(records["logged_encounters"], 3)
        self.assertEqual(records["best_dv_sum"]["encounter_id"], 1)
        self.assertEqual(records["best_dv_sum"]["dv_sum"], 40)
        self.assertEqual(data["species"][0]["phase_best_dv_sum"], 40)
        self.assertEqual(data["species"][0]["total_best_dv_sum"], 75)

        # The phase is only read again once: later encounters are just added (and one from before
        # the new start time, from a clock that went back, is left out as before.)
        self.add_encounter(4, datetime.now(timezone.utc), bytes([0x11, 0x11]))
        self.add_encounter(5, self.start, bytes([0xFF, 0xFE]))
        with mock.patch.object(dashboard_module, "_row_from", wraps=dashboard_module._row_from) as row_from:
            records = dashboard.snapshot()["phase"]["records"]
        self.assertEqual(row_from.call_count, 2)
        self.assertEqual(records["logged_encounters"], 4)
        self.assertEqual(records["best_dv_sum"]["encounter_id"], 1)
        self.assertEqual(dashboard.history()["records"]["best_dv_sum"]["encounter_id"], 0)

    def phase_species(self, dashboard: DashboardData) -> dict[str, int]:
        species = dashboard.snapshot()["species"]
        return {entry["species_name"]: entry["phase_encounters"] for entry in species if entry["phase_encounters"]}

    def test_species_of_the_phase(self):
        dashboard = DashboardData(self.database_path, "test")
        self.assertEqual(self.phase_species(dashboard), {"Cyndaquil": 3})

        # A shiny ends the phase: until the next encounter there is no open phase, and no species in it.
        now = datetime.now(timezone.utc)
        self.write("UPDATE shiny_phases SET end_time = ?, shiny_encounter_id = 2", str(now))
        self.write("UPDATE encounter_summaries SET phase_encounters = 0")
        self.assertIsNone(dashboard.snapshot()["phase"])
        self.assertEqual(self.phase_species(dashboard), {})

        # The new phase only has its own species; Cyndaquil keeps its total.
        self.write("INSERT INTO shiny_phases VALUES (2, ?, NULL, NULL, 1, 1, 25, 1, 25)", str(now))
        self.write(
            "INSERT INTO encounters VALUES (3, 2, ?, 'ROUTE_29', 'Spin', 'wild', NULL, ?)",
            str(now),
            party_struct(25, bytes([0x12, 0x34])),
        )
        self.write("INSERT INTO encounter_summaries VALUES (25, 'Pikachu', 1, 0, 0, 1, ?)", str(now))
        self.assertEqual(self.phase_species(dashboard), {"Pikachu": 1})
        totals = {entry["species_name"]: entry["total_encounters"] for entry in dashboard.snapshot()["species"]}
        self.assertEqual(totals, {"Cyndaquil": 3, "Pikachu": 1})

    def test_species_of_a_phase_that_is_not_logged(self):
        # With `log_encounters` off, only the bot's own counts have all of the phase's encounters.
        self.write("DELETE FROM encounters WHERE encounter_id > 0")
        self.assertEqual(self.phase_species(DashboardData(self.database_path, "test")), {"Cyndaquil": 3})


class TestRemovedEncounters(unittest.TestCase):
    """Once the encounters it has read are removed (e.g. the stats were reset), the dashboard starts over."""

    setUp = TestDashboardData.setUp
    write = TestPhaseRecords.write
    add_encounter = TestPhaseRecords.add_encounter

    def test_removed_encounters_start_over(self):
        dashboard = DashboardData(self.database_path, "test")
        self.assertEqual(dashboard.snapshot()["totals"]["logged_encounters"], 3)

        # The new encounter has a lower id than the newest one read before.
        self.write("DELETE FROM encounters")
        self.add_encounter(1, datetime.now(timezone.utc), bytes([0x12, 0x34]))
        self.assertEqual(dashboard.snapshot()["totals"]["logged_encounters"], 1)

        # The new encounters have higher ids than the newest one read before.
        self.write("DELETE FROM encounters")
        self.add_encounter(5, datetime.now(timezone.utc), bytes([0x12, 0x34]))
        self.add_encounter(6, datetime.now(timezone.utc), bytes([0x56, 0x78]))
        data = dashboard.snapshot()
        self.assertEqual(data["totals"]["logged_encounters"], 2)
        self.assertEqual([entry["encounter_id"] for entry in data["recent"]], [6, 5])


if __name__ == "__main__":
    unittest.main()


class TestSharedDatabase(TestDashboardData):
    """A Crystal database that a Yellow profile also writes to (stats schema v4, with `game` columns)."""

    def setUp(self):
        super().setUp()
        connection = sqlite3.connect(self.database_path)
        connection.execute("ALTER TABLE encounters ADD game TEXT DEFAULT NULL")
        connection.execute("ALTER TABLE shiny_phases ADD game TEXT DEFAULT NULL")
        connection.execute("UPDATE encounters SET game = 'Crystal'")
        connection.execute("UPDATE shiny_phases SET game = 'Crystal'")
        now = datetime.now(timezone.utc)
        # Yellow's own open phase, with two encounters that come after Crystal's.
        connection.execute("INSERT INTO shiny_phases VALUES (2, ?, NULL, NULL, 2, 2, 25, 2, 25, 'Yellow')", (str(now),))
        for encounter_id in (10, 11):
            connection.execute(
                "INSERT INTO encounters VALUES (?, 2, ?, 'VIRIDIAN_FOREST', 'Spin', 'wild', NULL, ?, 'Yellow')",
                (encounter_id, str(now + timedelta(seconds=encounter_id)), party_struct(25, bytes([0x12, 0x34]))),
            )
        connection.execute("INSERT INTO encounter_summaries VALUES (25, 'Pikachu', 2, 0, 0, 2, ?)", (str(now),))
        connection.commit()
        connection.close()

    def test_snapshot(self):
        dashboard = DashboardData(self.database_path, "test")

        crystal = dashboard.snapshot(game="Crystal")
        self.assertEqual(crystal["games"], ["Yellow", "Crystal"])
        self.assertEqual(crystal["game"], "Crystal")
        self.assertEqual(crystal["phase"]["shiny_phase_id"], 1)
        self.assertEqual(crystal["phase"]["records"]["logged_encounters"], 3)
        self.assertEqual([entry["encounter_id"] for entry in crystal["recent"]], [2, 1, 0])

        # Without a game, the one with the newest encounter.
        newest = dashboard.snapshot()
        self.assertEqual(newest["game"], "Yellow")
        self.assertEqual(newest["phase"]["shiny_phase_id"], 2)
        self.assertEqual(newest["totals"]["logged_encounters"], 2)

        # Each game's phase only counts its own species.
        for data, expected in ((crystal, {"Cyndaquil": 3, "Pikachu": 0}), (newest, {"Cyndaquil": 0, "Pikachu": 2})):
            counts = {entry["species_name"]: entry["phase_encounters"] for entry in data["species"]}
            self.assertEqual(counts, expected)

    def test_picks_up_new_encounters(self):
        pass

    def test_status(self):
        dashboard = DashboardData(self.database_path, "test")

        newest = dashboard.status()
        self.assertEqual(newest["game"], "Yellow")
        self.assertEqual(newest["last_encounter"]["species_name"], "Pikachu")
        self.assertEqual(newest["last_encounter"]["map"], "VIRIDIAN_FOREST")
        self.assertEqual(newest["phase_encounters"], 2)

        crystal = dashboard.status("Crystal")
        self.assertEqual(crystal["game"], "Crystal")
        self.assertEqual(crystal["last_encounter"]["encounter_id"], 2)
        self.assertEqual(crystal["phase_encounters"], 3)

    def test_history(self):
        dashboard = DashboardData(self.database_path, "test")
        everything = dashboard.history()
        self.assertIsNone(everything["game"])
        self.assertEqual(everything["logged_encounters"], 5)
        self.assertEqual([phase["game"] for phase in everything["phases"]["list"]], ["Crystal", "Yellow"])
        self.assertEqual(everything["odds"]["encounters"], 5)

        yellow = dashboard.history("Yellow")
        self.assertEqual(yellow["logged_encounters"], 2)
        self.assertEqual(yellow["dvs"]["count"], 2)
        self.assertEqual(len(yellow["phases"]["list"]), 1)
        self.assertEqual(yellow["odds"]["encounters"], 2)

    def test_history_finished_phase(self):
        pass


class TestLiveView(unittest.TestCase):
    def test_frames_only_while_watched(self):
        from PIL import Image

        from modules.web import live_view

        profile = f"test-{id(self)}"

        class FakeEmulator:
            screenshots = 0

            def get_screenshot(self):
                FakeEmulator.screenshots += 1
                return Image.new("RGB", (160, 144))

        emulator = FakeEmulator()
        writer = live_view.LiveViewWriter(profile, fps=1000)
        reader = live_view.LiveViewReader(profile)
        try:
            writer.on_frame(emulator)
            self.assertEqual(FakeEmulator.screenshots, 0, "Nobody is watching yet.")
            self.assertIsNone(reader.get_frame())

            writer._next_check = 0
            writer.on_frame(emulator)
            self.assertEqual(FakeEmulator.screenshots, 1)
            frame = reader.get_frame()
            self.assertIsNotNone(frame)
            self.assertTrue(frame[0].startswith(b"\x89PNG"))
        finally:
            import shutil

            shutil.rmtree(live_view.live_view_directory(profile), ignore_errors=True)
