"""
Copying a profile whose bot runs or has crashed: the copy must have the same Pokémon in its game and in its stats, and
nothing may be copied that the bot itself would not go on with.

Run with: python -m unittest tests.test_profile_position
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.battery_save import CRYSTAL_GAME_DATA
from modules.battle_state import BattleOutcome
from modules.recovery import choose_starting_position
from modules.web import profile_position
from modules.web.control import ConfigError, RunOptions, Services
from modules.web.live_database_copy import copy_live_database
from modules.web.profiles_control import Profiles, RomInfo, list_bot_roms
from tests import test_recovery

METADATA = "version: 1\nrom:\n  file_name: rom.gbc\n  game_code: BYT\n  revision: 0\n  language: E\n"


class TestCopyingThePosition(test_recovery.RecoveryTestCase):
    def setUp(self):
        super().setUp()
        (self.path / "metadata.yml").write_text(METADATA, encoding="utf-8")
        self.roms = [RomInfo(self.profile.rom.file, "Pokémon Crystal (E)", "BYT", 0, "E", is_crystal=True)]
        root = self.path.parent
        options = RunOptions(root, {}, {"POKEBOT_PROFILE": "other", "POKEBOT_MODE": "Manual", "POKEBOT_SPEED": "1"})
        self.profiles = Profiles(root, "other", options, Services([]), lambda: self.roms)
        self.waited = mock.Mock()
        patch = mock.patch.object(profile_position.time, "sleep", self.waited)
        patch.start()
        self.addCleanup(patch.stop)

    # --- Helpers ---

    def duplicate(self, with_stats: bool = True) -> Path:
        self.profiles.duplicate("profile", "copy", with_stats)
        return self.path.with_name("copy")

    def assert_refused(self, reason: str) -> None:
        for with_stats in (True, False):
            with self.subTest(with_stats=with_stats), self.assertRaisesRegex(ConfigError, reason) as raised:
                self.duplicate(with_stats)
            self.assertEqual(409, raised.exception.status)
            self.assertFalse(self.path.with_name("copy").exists())
        self.assertEqual([], [p.name for p in self.path.parent.iterdir() if "unfinished" in p.name])

    def party_of(self, folder: Path) -> int | None:
        """How many Pokémon the bot would go on with, if it was started with this profile."""
        start = choose_starting_position(SimpleNamespace(path=folder, rom=self.profile.rom))
        self.assertIsNone(start.problem)
        return json.loads(start.state)[0] if start.state is not None else None

    def counted_catches(self, folder: Path) -> int:
        with closing(sqlite3.connect(folder / "stats.db")) as database:
            return database.execute("SELECT COALESCE(SUM(catches), 0) FROM encounter_summaries").fetchone()[0]

    def catch(self, game, recovery, stats, is_recorded: bool = True, needs_save: bool = False):
        encounter = self.encounter()
        stats.log_encounter(encounter, finish_phase=True)
        recovery.on_encounter_started(encounter)
        game.catch(in_box=False)
        recovery.on_encounter_ended(encounter, BattleOutcome.Caught, needs_save=needs_save)
        if is_recorded:
            stats.log_end_of_battle(BattleOutcome.Caught, encounter)
            recovery.on_encounter_recorded()

    # --- Tests ---

    def test_the_copy_goes_on_from_the_newest_position(self):
        (self.path / "current_state.ss1").write_bytes(b"[1, false]")
        game, recovery, stats = self.start()
        self.catch(game, recovery, stats)
        game.party += 1
        recovery.note_position()

        copy = self.duplicate()
        self.assertEqual(3, self.party_of(copy))
        self.assertEqual(1, self.counted_catches(copy))
        self.assertFalse((copy / "recovery").exists())
        self.assertEqual((self.path / "current_save.sav").read_bytes(), (copy / "current_save.sav").read_bytes())
        self.assertEqual(b"[1, false]", (self.path / "current_state.ss1").read_bytes())

    def test_the_save_belongs_to_the_position(self):
        game, recovery, _ = self.start()
        recovery.note_position()
        noted = (self.path / "current_save.sav").read_bytes()
        # Into the box, which the saved game doesn't know about.
        game.catch(in_box=True)
        self.assertEqual(noted, (self.duplicate() / "current_save.sav").read_bytes())

    def test_a_state_from_a_normal_stop_is_copied_as_it_is(self):
        _, recovery, _ = self.start()
        recovery.note_position()
        (self.path / "current_state.ss1").write_bytes(b"[7, false]")
        # Nothing has to be compared with the ROM then.
        self.roms.clear()
        self.assertEqual(7, self.party_of(self.duplicate()))

    def test_a_counted_catch_is_not_repeated_in_the_copy(self):
        game, recovery, stats = self.start()
        recovery.note_position()
        encounter = self.encounter()
        stats.log_encounter(encounter, finish_phase=True)
        recovery.on_encounter_started(encounter)
        game.catch(in_box=False)
        with mock.patch("modules.recovery_files.write_atomically", side_effect=OSError("the disk is full")):
            recovery.on_encounter_ended(encounter, BattleOutcome.Caught, needs_save=False)
        stats.log_end_of_battle(BattleOutcome.Caught, encounter)
        recovery.on_encounter_recorded()

        # The bot itself doesn't go on from there either.
        self.assertIsNotNone(choose_starting_position(self.profile).problem)
        self.assert_refused("already have the end of the battle")

    def test_a_newer_save_is_not_replaced_in_the_copy(self):
        game, recovery, _ = self.start()
        recovery.note_position()
        newer = bytearray((self.path / "current_save.sav").read_bytes())
        newer[CRYSTAL_GAME_DATA[0]] += 1
        (self.path / "current_save.sav").write_bytes(newer)
        self.assertFalse((self.path / "current_state.ss1").exists())

        self.assert_refused("saved after the last position")
        self.assertEqual(newer, (self.path / "current_save.sav").read_bytes())
        # Nothing was put aside for the user, as it would be when the bot starts.
        self.assertFalse((self.path / "backups").exists())

    def test_a_catch_that_is_not_counted_or_saved_yet_is_waited_for(self):
        for options in ({"is_recorded": False}, {"needs_save": True}):
            with self.subTest(**options):
                game, recovery, stats = self.start()
                self.catch(game, recovery, stats, **options)
                self.assert_refused("not finished, saved and counted")
                recovery.forget_encounter()
                recovery.note_position()

    def test_a_damaged_position_and_a_missing_rom_are_refused(self):
        _, recovery, _ = self.start()
        recovery.note_position()
        roms = list(self.roms)
        self.roms.clear()
        self.assert_refused("ROM is missing")
        self.roms.extend(roms)
        for file in (self.path / "recovery").glob("*.state"):
            file.write_bytes(b"damaged")
        self.assert_refused("could not be read")

    def test_it_waits_until_the_bot_has_noted_a_new_position(self):
        game, recovery, _ = self.start()
        recovery.note_position()
        game.party += 1
        game.save_in_game()
        self.waited.side_effect = lambda _: recovery.note_position()
        self.assertEqual(1, self.party_of(self.duplicate()))
        self.assertEqual(1, self.waited.call_count)

    def test_a_catch_while_the_stats_are_copied_is_in_both_or_in_none(self):
        game, recovery, stats = self.start()
        recovery.note_position()
        copies = []

        def copy_and_catch(*args) -> None:
            copy_live_database(*args)
            copies.append(args)
            if len(copies) == 1:
                self.catch(game, recovery, stats)

        with mock.patch("modules.web.profiles_control.copy_live_database", copy_and_catch):
            copy = self.duplicate()
        self.assertEqual(2, len(copies))
        self.assertEqual(1, self.party_of(copy))
        self.assertEqual(1, self.counted_catches(copy))

    def test_a_stop_while_the_stats_are_copied_is_noticed(self):
        game, recovery, _ = self.start()
        recovery.note_position()
        copies = []

        def copy_and_stop(*args) -> None:
            copy_live_database(*args)
            copies.append(args)
            if len(copies) == 1:
                (self.path / "current_state.ss1").write_bytes(b"[5, false]")

        with mock.patch("modules.web.profiles_control.copy_live_database", copy_and_stop):
            self.assertEqual(5, self.party_of(self.duplicate()))
        self.assertEqual(2, len(copies))

    def test_the_kind_of_game_comes_from_the_rom(self):
        details = {"game_name": "x", "game_code": "x", "revision": 0, "language": "E"}
        crystal = SimpleNamespace(file=Path("a.gbc"), is_gen1=False, is_crystal=True, **details)
        red = SimpleNamespace(file=Path("b.gb"), is_gen1=True, is_crystal=False, **details)
        with mock.patch("modules.roms.list_available_roms", return_value=[red, crystal]):
            roms = list_bot_roms()
        self.assertEqual([(False, True), (True, False)], [(rom.is_gen1, rom.is_crystal) for rom in roms])
