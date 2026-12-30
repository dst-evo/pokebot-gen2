"""
Tests for a stats database shared by a Crystal and a Yellow profile (`shared_stats_database` in
logging.yml.) These do not need a ROM.

Run with: python -m unittest tests.test_stats_shared
"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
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

    def encounter(self, pokemon):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterInfo, EncounterValue

        self.time += timedelta(seconds=10)
        return EncounterInfo(
            pokemon=pokemon,
            encounter_time=self.time,
            type=EncounterType.Land,
            value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_1"),
            coordinates=(1, 2),
            bot_mode="Spin",
            catch_filters_result=None,
        )

    def log(self, database, pokemon):
        from modules.context import context

        info = self.encounter(pokemon)
        logging_config = self._logging.model_copy(update={"log_encounters": True})
        with mock.patch.object(context.config, "logging", logging_config):
            return database.log_encounter(info)

    def test_roamer_record_and_old_type_only_rows_are_scoped_to_the_game(self):
        from modules.battle_state import EncounterType
        from modules.encounter import EncounterValue
        from modules.context import context

        crystal = self.open_database(self.crystal_profile)
        info = self.encounter(_crystal_pokemon(243, bytes(2)))
        info.type = EncounterType.Roamer
        info.value = EncounterValue.RoamerOnBlockList
        with mock.patch.object(context.config, "logging", self._logging.model_copy(update={"log_encounters": False})):
            crystal.log_encounter(info)
        db = crystal._connection
        self.assertEqual(db.execute("SELECT is_roamer FROM encounters").fetchone()[0], 1)
        self.assertTrue(crystal.has_seen_roamer(243))
        self.assertFalse(crystal.has_seen_roamer(244))
        db.execute("UPDATE encounters SET is_roamer=0")
        db.commit()
        reopened = self.open_database(self.crystal_profile)
        self.assertTrue(reopened.has_seen_roamer(243))
        self.assertEqual(reopened.last_encounter.type, EncounterType.Roamer)
        db.execute("UPDATE encounters SET game='Other'")
        db.commit()
        self.assertFalse(crystal.has_seen_roamer(243))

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

    def test_encounter_log_can_leave_out_the_other_game(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        own = self.log(crystal, _crystal_pokemon(16, b"\x12\x34"))
        self.log(yellow, _yellow_pokemon(0x24, b"\x12\x34"))

        self.assertEqual(len(crystal.get_encounter_log()), 2)
        log = crystal.get_encounter_log(current_game_only=True)
        self.assertEqual([encounter.encounter_id for encounter in log], [own.encounter_id])

    def log_shiny_phase(self, database, pokemon, outcome):
        from modules.context import context

        info = self.encounter(pokemon)
        logging_config = self._logging.model_copy(update={"log_encounters": True})
        with mock.patch.object(context.config, "logging", logging_config):
            encounter = database.log_encounter(info, finish_phase=True)
            if outcome is not None:
                database.log_end_of_battle(outcome, info)
            database.reset_shiny_phase(encounter)

    def test_shiny_totals_cover_every_phase_of_both_games(self):
        from modules.battle_state import BattleOutcome

        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        self.assertEqual(crystal.get_shiny_totals(), {"first_phase_start": None, "species": {}})

        # The oldest phase is a missed Tangela, and eleven caught species follow.
        self.log_shiny_phase(crystal, _crystal_pokemon(114, SHINY_DV_BYTES), BattleOutcome.OpponentFled)
        start = self.time
        for species_id in range(152, 163):
            self.log_shiny_phase(crystal, _crystal_pokemon(species_id, SHINY_DV_BYTES), BattleOutcome.Caught)
        self.log_shiny_phase(yellow, _yellow_pokemon(0x24, SHINY_DV_BYTES), BattleOutcome.Caught)  # Pidgey
        # This battle is still running.
        self.log_shiny_phase(crystal, _crystal_pokemon(19, SHINY_DV_BYTES), None)

        totals = crystal.get_shiny_totals()
        self.assertEqual(len(crystal.get_shiny_log()), 10)
        self.assertEqual(datetime.fromisoformat(totals["first_phase_start"]), start)
        self.assertEqual(totals["species"]["Tangela"], {"index": 114, "obtained": 0, "missed": 1})
        self.assertEqual(totals["species"]["Pidgey"], {"index": 16, "obtained": 1, "missed": 0})
        self.assertEqual(totals["species"]["Rattata"], {"index": 19, "obtained": 0, "missed": 0})
        self.assertEqual(sum(entry["obtained"] > 0 for entry in totals["species"].values()), 12)

    def assert_shinies_and_encounters(self, stats, shinies, encounters):
        species = stats["shiny_totals"]["species"].values()
        self.assertEqual(sum(entry["obtained"] for entry in species), shinies)
        self.assertEqual(stats["totals"]["shiny_encounters"], shinies)
        self.assertEqual(stats["totals"]["total_encounters"], encounters)

    def test_stats_include_what_the_other_game_wrote_since(self):
        from modules.battle_state import BattleOutcome

        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        self.log(crystal, _crystal_pokemon(16, bytes(2)))
        self.assert_shinies_and_encounters(crystal.get_stats_snapshot(), 0, 1)

        self.log_shiny_phase(yellow, _yellow_pokemon(0x24, SHINY_DV_BYTES), BattleOutcome.Caught)
        stats = crystal.get_stats_snapshot()
        self.assert_shinies_and_encounters(stats, 1, 2)
        self.assertEqual(stats["longest_phase"], {"value": 1, "species_name": "Pidgey"})
        self.assertEqual(stats["current_phase"]["encounters"], 1)

        # Reading leaves no transaction open, so both games can go on writing.
        self.log(yellow, _yellow_pokemon(0x24, bytes(2)))
        self.log(crystal, _crystal_pokemon(16, bytes(2)))
        self.assert_shinies_and_encounters(crystal.get_stats_snapshot(), 1, 4)
        self.assertEqual(crystal.current_shiny_phase.encounters, 2)

    def test_stats_ignore_what_the_other_game_writes_while_they_are_read(self):
        from modules.battle_state import BattleOutcome

        crystal = self.open_database(self.crystal_profile)
        # With a write-ahead log, a reader doesn't block the other game's commit.
        crystal._connection.execute("PRAGMA journal_mode=WAL")
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        self.log(crystal, _crystal_pokemon(16, bytes(2)))
        read_shiny_totals = crystal.get_shiny_totals

        def write_then_read():
            self.log_shiny_phase(yellow, _yellow_pokemon(0x24, SHINY_DV_BYTES), BattleOutcome.Caught)
            return read_shiny_totals()

        with mock.patch.object(crystal, "get_shiny_totals", write_then_read):
            self.assert_shinies_and_encounters(crystal.get_stats_snapshot(), 0, 1)
        self.assert_shinies_and_encounters(crystal.get_stats_snapshot(), 1, 2)

    def test_a_failed_read_of_the_stats_ends_its_transaction(self):
        crystal = self.open_database(self.crystal_profile)
        with mock.patch.object(crystal, "get_shiny_totals", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertRaises(sqlite3.OperationalError):
                crystal.get_stats_snapshot()
        self.assertFalse(crystal._connection.in_transaction)
        self.log(crystal, _crystal_pokemon(16, bytes(2)))
        self.assert_shinies_and_encounters(crystal.get_stats_snapshot(), 0, 1)

    def test_pickup_items_of_two_writers_are_added_up(self):
        from modules.items import get_item_by_index

        potion, antidote = get_item_by_index(13), get_item_by_index(14)
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, shared_with="crystal")
        crystal.log_pickup_items([potion])
        yellow.log_pickup_items([potion, antidote, potion])
        crystal.log_pickup_items([potion])

        expected = {potion.name: 4, antidote.name: 1}
        self.assertEqual(crystal.get_stats_snapshot()["pickup_items"], expected)
        self.assertEqual(yellow.get_stats_snapshot()["pickup_items"], expected)
        reopened = self.open_database(self.crystal_profile)
        self.assertEqual(reopened.get_stats_snapshot()["pickup_items"], expected)

    def test_pickup_items_are_stored_together_or_not_at_all(self):
        from modules.items import get_item_by_index

        items = [get_item_by_index(13), get_item_by_index(14)]
        crystal = self.open_database(self.crystal_profile)
        crystal.log_pickup_items(items)
        write = crystal._insert_or_update_pickup_item
        with mock.patch.object(crystal, "_insert_or_update_pickup_item", side_effect=[None, ValueError("no item")]):
            with self.assertRaises(ValueError):
                crystal.log_pickup_items(items)
        with mock.patch.object(crystal, "_insert_or_update_pickup_item", side_effect=write) as writes:
            crystal.log_pickup_items([])
            writes.assert_not_called()
        self.assertFalse(crystal._connection.in_transaction)
        self.assertEqual(set(crystal.get_stats_snapshot()["pickup_items"].values()), {1})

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

    def test_interleaved_writers_share_one_open_phase_and_close_it_before_notifications(self):
        first = self.open_database(self.crystal_profile)
        other = self.open_database(self.crystal_profile)
        for db in (first, other, first, other):
            self.log(db, _crystal_pokemon(16, bytes(2)))
        phase = self.open_database(self.crystal_profile).current_shiny_phase
        self.assertEqual(phase.encounters, 4)
        shiny = first.log_encounter(self.encounter(_crystal_pokemon(16, SHINY_DV_BYTES)), finish_phase=True)
        later = self.log(other, _crystal_pokemon(16, bytes(2)))
        first.reset_shiny_phase(shiny)
        self.assertNotEqual(shiny.shiny_phase_id, later.shiny_phase_id)
        rows = first._connection.execute(
            "SELECT encounters, end_time IS NULL FROM shiny_phases ORDER BY shiny_phase_id"
        )
        self.assertEqual(rows.fetchall(), [(5, 0), (1, 1)])

    def test_unlogged_outcome_cannot_overwrite_another_writers_row(self):
        from modules.battle_state import BattleOutcome
        from modules.context import context

        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, "crystal")
        skipped = self.encounter(_crystal_pokemon(16, bytes(2)))
        caught = self.encounter(_yellow_pokemon(0x24, SHINY_DV_BYTES))
        with mock.patch.object(context.config, "logging", self._logging.model_copy(update={"log_encounters": False})):
            self.assertIsNone(crystal.log_encounter(skipped).encounter_id)
            yellow.log_encounter(caught)
        yellow.log_end_of_battle(BattleOutcome.Caught, caught)
        yellow.log_end_of_battle(BattleOutcome.Caught, caught)
        crystal.log_end_of_battle(BattleOutcome.RanAway, skipped)
        rows = crystal._connection.execute("SELECT game, outcome FROM encounters").fetchall()
        self.assertEqual(rows, [("Yellow", BattleOutcome.Caught.value)])
        self.assertEqual(self.open_database(self.crystal_profile)._encounter_summaries[16].catches, 1)

    def test_partial_logging_preserves_per_game_counts_and_blocked_shiny_links(self):
        from modules.context import context
        from modules.encounter import EncounterValue
        from modules.web.dashboard import DashboardData

        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, "crystal")
        with mock.patch.object(context.config, "logging", self._logging.model_copy(update={"log_encounters": False})):
            for _ in range(2):
                crystal.log_encounter(self.encounter(_crystal_pokemon(16, bytes(2))))
            yellow.log_encounter(self.encounter(_yellow_pokemon(0x24, bytes(2))))
            blocked = self.encounter(_yellow_pokemon(0x24, SHINY_DV_BYTES))
            blocked.value = EncounterValue.ShinyOnBlockList
            shiny = yellow.log_encounter(blocked)
            yellow.reset_shiny_phase(shiny)
        self.assertIsNotNone(shiny.encounter_id)
        reopened = self.open_database(self.crystal_profile)
        self.assertEqual(reopened._encounter_summaries[16].phase_encounters, 2)
        self.assertEqual(reopened.get_shiny_log()[0].shiny_encounter.encounter_id, shiny.encounter_id)
        data = DashboardData(crystal.database_path).snapshot(game="Crystal")
        self.assertEqual(data["species"][0]["phase_encounters"], 2)

    def test_shared_upgrade_backs_up_the_owners_committed_wal_data(self):
        crystal = self.open_database(self.crystal_profile)
        db = crystal._connection
        self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("DROP TABLE phase_species")
        db.execute("DROP TABLE encounter_exports")
        db.execute("UPDATE schema_version SET version=5")
        db.execute("INSERT INTO base_data VALUES ('wal_only', 'committed')")
        db.commit()

        self.open_database(self.yellow_profile, "crystal")
        self.assertFalse((self.yellow_profile.path / "backups").exists())
        (path,) = (self.crystal_profile.path / "backups").iterdir()
        self.assertTrue(path.name.startswith("stats_v5_"))
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as backup:
            self.assertEqual(backup.execute("SELECT version FROM schema_version").fetchone(), (5,))
            self.assertEqual(
                backup.execute("SELECT value FROM base_data WHERE data_key='wal_only'").fetchone(), ("committed",)
            )
            self.assertIsNone(backup.execute("SELECT 1 FROM sqlite_master WHERE name='phase_species'").fetchone())

    def test_schema_five_keeps_single_game_partial_counts_and_detaches_invalid_links(self):
        crystal = self.open_database(self.crystal_profile)
        row = self.log(crystal, _crystal_pokemon(16, bytes(2)))
        db = crystal._connection
        db.execute("DROP TABLE phase_species")
        db.execute("DROP TABLE encounter_exports")
        db.execute("UPDATE schema_version SET version=5")
        db.execute("UPDATE encounters SET matching_custom_catch_filters='0'")
        db.execute("UPDATE shiny_phases SET shiny_encounter_id=?", (row.encounter_id,))
        db.execute("UPDATE encounter_summaries SET phase_encounters=17")
        db.commit()
        reopened = self.open_database(self.crystal_profile)
        self.assertEqual(reopened._encounter_summaries[16].phase_encounters, 17)
        self.assertIsNone(db.execute("SELECT shiny_encounter_id FROM shiny_phases").fetchone()[0])
        self.assertIsNone(db.execute("SELECT matching_custom_catch_filters FROM encounters").fetchone()[0])

    def downgrade_to_schema_five(self, db):
        db.execute("DROP TABLE phase_species")
        db.execute("DROP TABLE encounter_exports")
        db.execute("UPDATE schema_version SET version=5")
        db.commit()

    def test_schema_five_keeps_valid_shiny_links_of_both_games(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, "crystal")
        expected = []
        for database, pokemon in ((crystal, _crystal_pokemon), (yellow, _yellow_pokemon), (crystal, _crystal_pokemon)):
            species = 16 if database is crystal else 0x24
            self.log(database, pokemon(species, bytes(2)))
            shiny = self.log(database, pokemon(species, SHINY_DV_BYTES))
            database.reset_shiny_phase(shiny)
            expected.append((shiny.shiny_phase_id, shiny.encounter_id))
        db = crystal._connection
        # The last phase points to a row that is gone.
        db.execute("DELETE FROM encounters WHERE encounter_id=?", (expected[-1][1],))
        expected[-1] = (expected[-1][0], None)
        self.downgrade_to_schema_five(db)
        self.open_database(self.crystal_profile)
        rows = db.execute("SELECT shiny_phase_id, shiny_encounter_id FROM shiny_phases ORDER BY shiny_phase_id")
        self.assertEqual(rows.fetchall(), expected)

    def test_schema_five_with_two_open_phases_recounts_each_game(self):
        crystal = self.open_database(self.crystal_profile)
        yellow = self.open_database(self.yellow_profile, "crystal")
        for _ in range(3):
            self.log(crystal, _crystal_pokemon(16, bytes(2)))
        for _ in range(2):
            self.log(yellow, _yellow_pokemon(0x24, bytes(2)))
        db = crystal._connection
        phases = {database.game: database.current_shiny_phase.shiny_phase_id for database in (crystal, yellow)}
        # Encounters from before the phase was started again do not count.
        cleared_at = db.execute(
            "SELECT encounter_time FROM encounters ORDER BY encounter_id LIMIT 1 OFFSET 1"
        ).fetchone()
        db.execute("UPDATE shiny_phases SET start_time=? WHERE shiny_phase_id=?", (*cleared_at, phases["Crystal"]))
        self.downgrade_to_schema_five(db)
        self.open_database(self.crystal_profile)
        rows = db.execute("SELECT shiny_phase_id, species_id, phase_encounters FROM phase_species").fetchall()
        self.assertEqual(sorted(rows), sorted([(phases["Crystal"], 16, 2), (phases["Yellow"], 16, 2)]))
        self.assertEqual(db.execute("SELECT total_encounters FROM encounter_summaries").fetchall(), [(5,)])

    def test_a_failed_encounter_write_leaves_nothing_behind(self):
        database = self.open_database(self.crystal_profile)
        first = self.log(database, _crystal_pokemon(16, bytes(2)))
        with mock.patch.object(database, "_insert_or_update_encounter_summary", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.log(database, _crystal_pokemon(16, bytes(2)))
        self.assertFalse(database._connection.in_transaction)
        self.assertEqual(database.last_encounter.encounter_id, first.encounter_id)
        second = self.log(database, _crystal_pokemon(16, bytes(2)))
        for db in (database, self.open_database(self.crystal_profile)):
            self.assertEqual(db.current_shiny_phase.encounters, 2)
            self.assertEqual(db._encounter_summaries[16].total_encounters, 2)
        rows = database._connection.execute("SELECT encounter_id FROM encounters ORDER BY encounter_id").fetchall()
        self.assertEqual(rows, [(first.encounter_id,), (second.encounter_id,)])

    def test_a_failed_outcome_write_can_be_repeated(self):
        from modules.battle_state import BattleOutcome

        database = self.open_database(self.crystal_profile)
        info = self.encounter(_crystal_pokemon(16, SHINY_DV_BYTES))
        database.log_encounter(info)
        with mock.patch.object(database, "_insert_or_update_encounter_summary", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                database.log_end_of_battle(BattleOutcome.Caught, info)
        self.assertFalse(database._connection.in_transaction)
        self.assertIsNone(info.logged_encounter.outcome)
        database.log_end_of_battle(BattleOutcome.Caught, info)
        self.assertEqual(database._encounter_summaries[16].catches, 1)
        self.assertEqual(self.open_database(self.crystal_profile).last_encounter.outcome, BattleOutcome.Caught)

    def test_an_encounter_resumed_after_a_restart_gets_its_outcome_once(self):
        from modules.battle_state import BattleOutcome, EncounterType
        from modules.context import context
        from modules.encounter import EncounterInfo, log_encounter

        self.log(self.open_database(self.crystal_profile), _crystal_pokemon(16, SHINY_DV_BYTES))
        restarted = self.open_database(self.crystal_profile)
        config = mock.Mock()
        config.catch_block.block_list = []
        with (
            mock.patch.object(context, "profile", self.crystal_profile),
            mock.patch.object(context, "stats", restarted),
            mock.patch.object(context, "config", config),
            mock.patch("modules.map_gen2.get_current_map"),
            mock.patch("modules.map_gen2.get_player_coordinates"),
            mock.patch("modules.encounter.run_custom_catch_filters", return_value=False),
        ):
            info = EncounterInfo.create(_crystal_pokemon(16, SHINY_DV_BYTES), EncounterType.Land)
            log_encounter(info)
            restarted.log_end_of_battle(BattleOutcome.Caught, info)
        self.assertTrue(info.is_repeat)
        rows = restarted._connection.execute("SELECT outcome FROM encounters").fetchall()
        self.assertEqual(rows, [(BattleOutcome.Caught.value,)])
        self.assertEqual(restarted._encounter_summaries[16].catches, 1)

    def test_the_event_stream_tells_unlogged_encounters_apart(self):
        from modules.context import context
        from modules.web.http_stream import _encounter_key

        database = self.open_database(self.crystal_profile)
        self.assertIsNone(_encounter_key(database.last_encounter))
        keys = []
        with mock.patch.object(context.config, "logging", self._logging.model_copy(update={"log_encounters": False})):
            for _ in range(2):
                database.log_encounter(self.encounter(_crystal_pokemon(16, bytes(2))))
                keys.append(_encounter_key(database.last_encounter))
        self.assertEqual([key[0] for key in keys], [None, None])
        self.assertNotEqual(*keys)
        # Reading the same encounter back from the database does not make it a new one.
        logged = self.log(database, _crystal_pokemon(16, bytes(2)))
        self.assertEqual(
            _encounter_key(logged), _encounter_key(self.open_database(self.crystal_profile).last_encounter)
        )

    def test_matching_dvs_do_not_overwrite_the_original_export(self):
        from modules.context import context
        from modules.files import save_pk2
        from modules.web.dashboard import DashboardData

        database = self.open_database(self.crystal_profile)
        dashboard = DashboardData(database.database_path)
        entries = []
        with (
            mock.patch.object(context, "profile", self.crystal_profile),
            mock.patch("modules.game.decode_string", return_value="GOLD"),
            mock.patch("modules.memory.read_symbol", return_value=bytes(11)),
            mock.patch("modules.game.encode_string", return_value=b"\x80"),
        ):
            for level in (5, 8):
                info = self.encounter(_crystal_pokemon(16, SHINY_DV_BYTES))
                info.pokemon.level = level
                info.export_filename = save_pk2(info.pokemon)
                entry = database.log_encounter(info)
                database.reset_shiny_phase(entry)
                entries.append((entry, info.export_filename))
        self.assertNotEqual(entries[0][1], entries[1][1])
        for entry, filename in entries:
            name, content = dashboard.shiny_export(entry.encounter_id)
            self.assertEqual(name, filename)
            self.assertEqual(content[3:51], entry.data)

    def test_missing_shared_profile_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.open_database(self.yellow_profile, shared_with="does-not-exist")


if __name__ == "__main__":
    unittest.main()
