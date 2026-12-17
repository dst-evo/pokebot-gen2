"""
Tests for a stats database shared by a Crystal and a Yellow profile (`shared_stats_database` in
logging.yml.) These do not need a ROM.

Run with: python -m unittest tests.test_stats_shared
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SHINY_DV_BYTES = bytes([0xEA, 0xAA])


def _rom(title: str, code: str, name: str):
    from modules.roms import ROM, ROMLanguage

    return ROM(Path(f"{code}.gbc"), f"{name} (E)", title, code, ROMLanguage.English, "01", 0)


def _crystal_pokemon(species_id: int, dv_bytes: bytes):
    from modules.pokemon_gen2 import PokemonGen2

    data = bytearray(48)
    data[0x00] = species_id
    data[0x15:0x17] = dv_bytes
    data[0x1F] = 5
    return PokemonGen2.from_party_struct(bytes(data))


def _yellow_pokemon(internal_species: int, dv_bytes: bytes):
    from modules.pokemon_gen1 import PokemonGen1

    data = bytearray(44)
    data[0x00] = internal_species
    data[0x1B:0x1D] = dv_bytes
    data[0x21] = 5
    return PokemonGen1.from_party_struct(bytes(data))


class TestSharedStatsDatabase(unittest.TestCase):
    def setUp(self):
        from modules.context import context

        self._directory = tempfile.TemporaryDirectory()
        profiles = Path(self._directory.name)
        (profiles / "crystal").mkdir()
        (profiles / "yellow").mkdir()
        (profiles / "crystal" / "metadata.yml").write_text(
            "version: 1\nrom:\n  file_name: crystal.gbc\n  game_code: BYT\n  revision: 0\n  language: E\n"
        )
        self.crystal_profile = SimpleNamespace(
            path=profiles / "crystal", rom=_rom("PM_CRYSTAL", "BYT", "Pokémon Crystal")
        )
        self.yellow_profile = SimpleNamespace(
            path=profiles / "yellow", rom=_rom("POKEMON YELLOW", "APS", "Pokémon Yellow")
        )
        self.time = datetime.now(timezone.utc) - timedelta(minutes=30)
        self.databases = []
        self._logging = context.config.logging

    def tearDown(self):
        for database in self.databases:
            database._connection.close()
        self._directory.cleanup()

    def open_database(self, profile, shared_with: str = ""):
        from modules.context import context
        from modules.stats import StatsDatabase

        logging_config = self._logging.model_copy(update={"log_encounters": True, "shared_stats_database": shared_with})
        with mock.patch.object(context.config, "logging", logging_config):
            database = StatsDatabase(profile)
        self.databases.append(database)
        return database

    def log(self, database, pokemon):
        from modules.battle_state import EncounterType
        from modules.context import context
        from modules.encounter import EncounterInfo, EncounterValue

        self.time += timedelta(seconds=10)
        info = EncounterInfo(
            pokemon=pokemon,
            encounter_time=self.time,
            type=EncounterType.Land,
            value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_1"),
            coordinates=(1, 2),
            bot_mode="Spin",
            catch_filters_result=None,
        )
        logging_config = self._logging.model_copy(update={"log_encounters": True})
        with mock.patch.object(context.config, "logging", logging_config):
            return database.log_encounter(info)

    def test_yellow_writes_into_the_crystal_database(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        self.assertTrue(yellow.is_shared)
        self.assertEqual(yellow.database_path, self.crystal_profile.path / "stats.db")
        self.assertFalse((self.yellow_profile.path / "stats.db").exists())
        self.assertEqual((crystal.game, yellow.game), ("Crystal", "Yellow"))

    def test_encounters_from_both_games_get_unique_ids_and_combined_totals(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")

        ids = []
        for _ in range(3):
            ids.append(self.log(crystal, _crystal_pokemon(16, b"\x12\x34")).encounter_id)  # Pidgey
            ids.append(self.log(yellow, _yellow_pokemon(0x24, b"\x12\x34")).encounter_id)  # Pidgey
        self.assertEqual(len(set(ids)), 6)

        rows = crystal._connection.execute("SELECT game, COUNT(*) FROM encounters GROUP BY game").fetchall()
        self.assertEqual(dict(rows), {"Crystal": 3, "Yellow": 3})

        # Neither bot overwrote the other's count for the species they share.
        for database in (crystal, yellow):
            self.log(database, _crystal_pokemon(19, b"\x00\x00"))  # Rattata, to trigger a write
            self.assertEqual(database._encounter_summaries[16].total_encounters, 6)

    def test_each_game_keeps_its_own_shiny_phase(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")

        self.log(crystal, _crystal_pokemon(16, b"\x00\x00"))
        self.log(yellow, _yellow_pokemon(0x24, b"\x00\x00"))
        self.log(yellow, _yellow_pokemon(0x24, b"\x00\x00"))
        self.assertNotEqual(crystal.current_shiny_phase.shiny_phase_id, yellow.current_shiny_phase.shiny_phase_id)

        shiny = self.log(yellow, _yellow_pokemon(0x24, SHINY_DV_BYTES))
        yellow.reset_shiny_phase(shiny)
        self.assertIsNone(yellow.current_shiny_phase)

        self.log(crystal, _crystal_pokemon(16, b"\x00\x00"))
        self.assertEqual(crystal.current_shiny_phase.encounters, 2)

        reopened_crystal = self.open_database(self.crystal_profile)
        self.assertEqual(reopened_crystal.current_shiny_phase.encounters, 2)
        reopened_yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        self.assertIsNone(reopened_yellow.current_shiny_phase)

    def test_missing_shared_profile_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.open_database(self.yellow_profile, shared_with="does-not-exist")


if __name__ == "__main__":
    unittest.main()
