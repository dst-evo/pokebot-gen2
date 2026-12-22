"""Regression checks for offline Game Boy exports and combinations of CLI filters."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zipfile import ZipFile

from modules.battle_state import BattleOutcome
from modules.context import context
from modules.pokemon_gen2 import PokemonGen2
from utility.extract_stats_encounters import export, selection


class TestStatsExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name) / "player"
        self.profile.mkdir()
        self.file = self.profile / "stats.db"
        self.db = sqlite3.connect(self.file)
        self.addCleanup(self.db.close)
        self.db.execute("""
            CREATE TABLE encounters (encounter_id, species_id, personality_value, shiny_phase_id, is_shiny,
                is_roamer, matching_custom_catch_filters TEXT, encounter_time, map, coordinates, bot_mode,
                type, outcome, data, game)
        """)
        data = bytearray(48)
        data[0:2] = bytes([16, 173])
        data[31] = 5
        self.party = bytes(data)
        for number, match, shiny, location, outcome in (
            (1, "0", 0, "Route 1", BattleOutcome.RanAway),
            (2, "target", 0, "Route 2", BattleOutcome.Caught),
            (3, None, 1, "Route 1", BattleOutcome.RanAway),
            (4, "", 0, "Route 1", BattleOutcome.Caught),
        ):
            self.db.execute(
                """INSERT INTO encounters VALUES (?, 16, 0, 1, ?, 0, ?, ?, ?, '1:1', 'Spin', 'land', ?, ?, 'Crystal')""",
                (number, shiny, match, f"2025-03-01 12:34:5{number}+00:00", location, outcome.value, self.party),
            )
        self.args = SimpleNamespace(
            filter="of_interest",
            map=None,
            bot_mode=None,
            outcome=None,
            from_date=None,
            to_date=None,
            format="json",
            profile="player",
        )

    def selected(self, **values):
        clause, parameters = selection(SimpleNamespace(**(vars(self.args) | values)))
        return [
            r[0] for r in self.db.execute(f"SELECT encounter_id FROM encounters WHERE {clause} ORDER BY 1", parameters)
        ]

    def test_combined_filters_and_inclusive_boundaries(self):
        self.assertEqual(self.selected(), [2, 3])
        self.assertEqual(self.selected(map=["nowhere"]), [])
        self.assertEqual(self.selected(map=["route 1"]), [3])
        self.assertEqual(self.selected(filter="custom_catch_filter"), [2])
        self.assertEqual(self.selected(filter="all", outcome=["Caught"]), [2, 4])
        self.assertEqual(self.selected(filter="all", outcome=["RanAway"]), [1, 3])
        self.assertEqual(self.selected(filter="all", from_date="2", to_date="3"), [2, 3])
        self.assertEqual(self.selected(from_date="2025-03-01T12:34:52", to_date="2025-03-01T12:34:52"), [2])

    def test_date_only_upper_limit_includes_the_entire_day(self):
        self.db.execute("UPDATE encounters SET encounter_time='2025-03-02 00:00:00+00:00' WHERE encounter_id=3")
        self.assertEqual(self.selected(from_date="2025-03-01", to_date="2025-03-01"), [2])
        self.assertEqual(self.selected(to_date="2025-03-01T00:00:00"), [])

    def test_legacy_roamer_rows_are_included_without_a_database_upgrade(self):
        self.db.execute("UPDATE encounters SET type='roamer' WHERE encounter_id=1")
        self.assertEqual(self.selected(filter="roamer"), [1])
        self.assertEqual(self.selected(), [1, 2, 3])

    def test_offline_json_and_pk2_zip_preserve_items_and_duplicate_party_records(self):
        output = io.StringIO()
        with mock.patch.object(context, "emulator", None), redirect_stdout(output):
            export(self.db, self.args, self.profile, self.file)
        rows = json.loads(output.getvalue())
        self.assertEqual(rows[0]["pokemon"]["held_item"]["index"], 173)
        self.args.format = "pk2"
        with redirect_stdout(io.StringIO()):
            export(self.db, self.args, self.profile, self.file)
        with ZipFile(next(self.profile.glob("*.zip"))) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            for name in archive.namelist():
                self.assertTrue(name.endswith(".pk2"))
                data = archive.read(name)
                self.assertEqual(len(data), 73)
                self.assertEqual(data[:3], bytes([1, 16, 255]))
                self.assertEqual(PokemonGen2.from_party_struct(data[3:51]).data, self.party)
