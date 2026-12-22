"""
Tests for the dashboard's Shinies page data and its .pk1/.pk2 export. These do not need a ROM.

Run with: python -m unittest tests.test_dashboard_shinies
"""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules.web.dashboard import DashboardData, ShinyExportError

CYNDAQUIL = 155
PIKACHU = 25
SHINY_DVS = bytes([0xAA, 0xAA])
CAUGHT = 7
RAN_AWAY = 4


def party_struct(species_id: int, dv_bytes: bytes, level: int = 5) -> bytes:
    data = bytearray(48)
    data[0x00] = species_id
    data[0x02] = 33  # Tackle
    data[0x15:0x17] = dv_bytes
    data[0x1F] = level
    return bytes(data)


def gb_name(text: str) -> bytes:
    encoded = bytes(0x80 + ord(c) - ord("A") for c in text)
    return (encoded + b"\x50" * 11)[:11]


class TestShinies(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profiles = Path(self._directory.name) / "profiles"
        self.crystal = self.profiles / "crystal"
        self.yellow = self.profiles / "yellow"
        for path, code in ((self.crystal, "BYT"), (self.yellow, "APS")):
            (path / "pokemon").mkdir(parents=True)
            (path / "metadata.yml").write_text(
                f"version: 1\nrom:\n  file_name: x.gbc\n  game_code: {code}\n  revision: 0\n  language: E\n",
                encoding="utf-8",
            )
        self.database_path = self.crystal / "stats.db"
        connection = sqlite3.connect(self.database_path)
        connection.executescript("""
            CREATE TABLE encounter_summaries (
                species_id INT, species_name TEXT, total_encounters INT, shiny_encounters INT, catches INT,
                phase_encounters INT, last_encounter_time DATETIME);
            CREATE TABLE shiny_phases (
                shiny_phase_id INT, start_time DATETIME, end_time DATETIME, shiny_encounter_id INT,
                encounters INT, longest_streak INT, longest_streak_species INT,
                current_streak INT, current_streak_species INT, game TEXT);
            CREATE TABLE encounters (
                encounter_id INT PRIMARY KEY, shiny_phase_id INT, encounter_time DATETIME, map TEXT,
                bot_mode TEXT, type TEXT, outcome INT, data BLOB, game TEXT);
            """)
        start = datetime.now(timezone.utc) - timedelta(days=2)
        rows = [
            # id, map, type, outcome, data, game
            (1, "ELMS_LAB", "gift", None, party_struct(CYNDAQUIL, SHINY_DVS), "Crystal"),
            (2, "ROUTE_29", "land", None, party_struct(CYNDAQUIL, bytes([0x12, 0x34])), "Crystal"),
            (3, "ROUTE_1", "land", RAN_AWAY, party_struct(PIKACHU, SHINY_DVS), "Yellow"),
            (4, "ROUTE_29", "gift", None, party_struct(CYNDAQUIL, bytes([0xFA, 0xAA])), "Crystal"),
            (5, "VIRIDIAN_FOREST", "land", CAUGHT, party_struct(PIKACHU, bytes([0x2A, 0xAA]), 4), "Yellow"),
        ]
        for encounter_id, map_name, kind, outcome, data, game in rows:
            connection.execute(
                "INSERT INTO encounters VALUES (?, 1, ?, ?, 'Soft Resets', ?, ?, ?, ?)",
                (encounter_id, str(start + timedelta(hours=encounter_id)), map_name, kind, outcome, data, game),
            )
        connection.execute(
            "INSERT INTO shiny_phases VALUES (1, ?, NULL, NULL, 5, 0, 0, 0, 0, 'Crystal')", (str(start),)
        )
        connection.execute("INSERT INTO shiny_phases VALUES (2, ?, NULL, NULL, 2, 0, 0, 0, 0, 'Yellow')", (str(start),))
        connection.commit()
        connection.close()
        self.data = DashboardData(self.database_path, "crystal")

    def tearDown(self):
        self._directory.cleanup()

    def test_lists_all_251_pokemon_with_their_shinies(self):
        result = self.data.shinies()
        self.assertEqual(251, len(result["species"]))
        self.assertEqual(251, result["species_limit"])
        cyndaquil = result["species"][CYNDAQUIL - 1]
        self.assertEqual("Cyndaquil", cyndaquil["name"])
        self.assertEqual(2, cyndaquil["caught"])
        self.assertEqual(1, cyndaquil["first_caught"]["encounter_id"])
        self.assertEqual("ELMS_LAB", cyndaquil["first_caught"]["map"])
        self.assertEqual(
            {"hp": 0, "attack": 10, "defense": 10, "speed": 10, "special": 10}, cyndaquil["first_caught"]["dvs"]
        )
        self.assertEqual(0, result["species"][0]["seen"])
        self.assertEqual(
            {"species_caught": 2, "species_in_game": 251, "shinies_caught": 3, "shinies_seen": 4}, result["totals"]
        )

    def test_a_shiny_that_ran_away_is_listed_but_not_caught(self):
        pikachu = self.data.shinies()["species"][PIKACHU - 1]
        self.assertEqual(2, pikachu["seen"])
        self.assertEqual(1, pikachu["caught"])
        self.assertEqual(5, pikachu["first_caught"]["encounter_id"])
        self.assertFalse(pikachu["shinies"][0]["obtained"])
        self.assertEqual("RanAway", pikachu["shinies"][0]["outcome"])
        self.assertEqual("pk1", pikachu["shinies"][0]["export"]["format"])

    def test_a_shiny_egg_from_breeding_counts_as_caught(self):
        with sqlite3.connect(self.database_path) as connection:
            connection.execute("UPDATE encounters SET type = 'egg' WHERE encounter_id = 1")
        connection.close()
        cyndaquil = self.data.shinies()["species"][CYNDAQUIL - 1]
        self.assertEqual(2, cyndaquil["caught"])
        self.assertTrue(cyndaquil["shinies"][0]["obtained"])

    def test_gen1_games_only_have_151_pokemon(self):
        result = self.data.shinies("Yellow")
        self.assertEqual(151, result["species_limit"])
        self.assertTrue(result["species"][150]["in_game"])
        self.assertFalse(result["species"][151]["in_game"])
        self.assertEqual(0, result["species"][CYNDAQUIL - 1]["seen"])

    def test_export_gives_the_file_the_bot_saved(self):
        saved = self.yellow / "pokemon" / "25 ★ - Pikachu [40] - 2AAA.pk1"
        party = bytearray(44)
        party[0] = 0x54  # Pikachu's Gen 1 index
        party[8] = 33
        party[0x1B:0x1D] = bytes([0x2A, 0xAA])
        party[0x21] = 4
        original = bytes([1, 0x54, 0xFF]) + party + gb_name("RED") + gb_name("PIKACHU")
        saved.write_bytes(original)
        name, content = self.data.shiny_export(5)
        self.assertEqual(saved.name, name)
        self.assertEqual(original, content)
        self.assertEqual(saved.name, self.data.shinies()["species"][PIKACHU - 1]["shinies"][1]["export"]["saved_file"])

    def test_export_builds_a_pk2_with_the_player_name_from_the_save(self):
        save = bytearray(0x8000)
        save[0x200B : 0x200B + 11] = gb_name("GOLD")
        (self.crystal / "current_save.sav").write_bytes(bytes(save))
        name, content = self.data.shiny_export(1)
        self.assertTrue(name.endswith("- AAAA.pk2"), name)
        self.assertEqual(73, len(content))
        self.assertEqual(bytes([1, CYNDAQUIL, 0xFF]), content[:3])
        self.assertEqual(party_struct(CYNDAQUIL, SHINY_DVS), content[3:51])
        self.assertEqual(gb_name("GOLD"), content[51:62])
        self.assertEqual(gb_name("CYNDAQUIL"), content[62:73])

    def test_export_refuses_encounters_that_are_not_shiny(self):
        with self.assertRaises(ShinyExportError):
            self.data.shiny_export(2)
        with self.assertRaises(ShinyExportError):
            self.data.shiny_export(99)


if __name__ == "__main__":
    unittest.main()
