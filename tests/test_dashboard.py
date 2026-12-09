"""
Unit tests for the live encounter dashboard's data. These do not need a ROM.

Run with: python -m unittest tests.test_dashboard
"""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules.web.dashboard import DashboardData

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

    def tearDown(self):
        self._directory.cleanup()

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
        self.assertEqual(data["records"]["closest_to_shiny"]["shiny_value"], 1)

    def test_never_writes(self):
        dashboard = DashboardData(self.database_path, "test")
        connection = dashboard._connect()
        with self.assertRaises(sqlite3.OperationalError):
            connection.execute("DELETE FROM encounters")
        connection.close()


if __name__ == "__main__":
    unittest.main()
