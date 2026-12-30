"""
Tests for the control helper's profile management (modules/web/profiles_control.py), behind the
dashboard's Profiles page. These do not need a ROM: a few bytes stand in for one.

Run with: python -m unittest tests.test_profiles_control
"""

import asyncio
import base64
import binascii
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from modules.battery_save import SRAM_SIZE
from modules.durable_files import write_atomically
from modules.last_run import load_last_run
from modules.web.control import ConfigError, RunOptions, Services
from modules.web.profiles_control import Profiles, RomInfo, add_profile_routes
from tests.test_play import png_state

REPOSITORY_ROOT = Path(__file__).parent.parent
MODE_FOLDERS = [REPOSITORY_ROOT / "modules" / "modes" / "gen2"]
METADATA = "version: 1\nrom:\n  file_name: crystal.gbc\n  game_code: BYT\n  revision: 0\n  language: E\n"


class TestProfiles(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        root = Path(self._directory.name)
        self.profiles_path = root / "profiles"
        for name in ("crystal", "yellow", "spare"):
            (self.profiles_path / name / "saves").mkdir(parents=True)
            (self.profiles_path / name / "metadata.yml").write_text(METADATA, encoding="utf-8")
        spare = self.profiles_path / "spare"
        (spare / "states").mkdir()
        (spare / "current_save.sav").write_bytes(b"save")
        (spare / "current_state.ss1").write_bytes(b"state")
        (spare / "saves" / "2026-12-01_10-00-00.sav").write_bytes(b"old save")
        (spare / "battle.yml").write_text("auto_catch: true\n", encoding="utf-8")
        connection = sqlite3.connect(spare / "stats.db")
        connection.execute("CREATE TABLE encounters (encounter_id INT)")
        connection.execute("INSERT INTO encounters VALUES (1)")
        connection.commit()
        connection.close()
        (self.profiles_path / "yellow" / "logging.yml").write_text("shared_stats_database: crystal\n", encoding="utf-8")
        backups = self.profiles_path / "_config-backups"
        backups.mkdir()
        (backups / "profile-spare__battle.yml.20261201-100000-000000").write_text("x", encoding="utf-8")

        self.rom_file = root / "crystal.gbc"
        self.rom_file.write_bytes(b"not really a ROM")
        self.rom = RomInfo(self.rom_file, "Pokémon Crystal (E)", "BYT", 0, "E")
        self.run_options = RunOptions(
            self.profiles_path,
            MODE_FOLDERS,
            {"POKEBOT_PROFILE": "crystal", "POKEBOT_MODE": "Soft Resets", "POKEBOT_SPEED": "8"},
        )
        self.profiles = Profiles(self.profiles_path, "crystal", self.run_options, Services([]), lambda: [self.rom])

    def tearDown(self):
        self._directory.cleanup()

    def test_overview(self):
        overview = self.profiles.overview()
        by_name = {p["name"]: p for p in overview["profiles"]}
        self.assertEqual(["crystal", "spare", "yellow"], sorted(by_name))
        self.assertTrue(by_name["crystal"]["active"])
        self.assertTrue(by_name["crystal"]["running"])
        self.assertIsNotNone(by_name["crystal"]["protected"])
        self.assertEqual("Crystal", by_name["spare"]["game"])
        self.assertTrue(by_name["spare"]["rom_available"])
        self.assertEqual(1, by_name["spare"]["save_backups"])
        self.assertEqual("crystal", by_name["yellow"]["shared_stats_database"])
        self.assertEqual(["crystal.gbc"], [rom["id"] for rom in overview["roms"]])
        self.assertEqual("Pokémon Crystal", overview["roms"][0]["display_name"])
        self.assertIsNone(by_name["spare"]["last_run"])

    def test_create_a_new_game(self):
        self.profiles.create("new", "crystal.gbc", None)
        self.assertIn("game_code: BYT", (self.profiles_path / "new" / "metadata.yml").read_text(encoding="utf-8"))
        self.assertFalse((self.profiles_path / "new" / "current_save.sav").exists())
        self.assertIn("new", self.profiles.names())

    def test_create_from_a_save_game(self):
        save = bytes(32 * 1024)
        self.profiles.create("from-save", "crystal.gbc", {"name": "x.sav", "content": base64.b64encode(save).decode()})
        self.assertEqual(save, (self.profiles_path / "from-save" / "current_save.sav").read_bytes())

    def test_create_from_a_save_state_checks_the_rom(self):
        crc = binascii.crc32(self.rom_file.read_bytes()).to_bytes(4, "little")
        state = png_state(b"\x03\x00\x40\x00" + crc + bytes(100))
        self.profiles.create(
            "from-state", "crystal.gbc", {"name": "x.ss1", "content": base64.b64encode(state).decode()}
        )
        self.assertEqual(state, (self.profiles_path / "from-state" / "current_state.ss1").read_bytes())

        wrong = b"\x03\x00\x40\x00" + b"\x01\x02\x03\x04" + bytes(100)
        with self.assertRaisesRegex(ConfigError, "another ROM"):
            self.profiles.create("wrong", "crystal.gbc", {"name": "x.ss0", "content": base64.b64encode(wrong).decode()})
        self.assertFalse((self.profiles_path / "wrong").exists())

    def test_names_are_checked(self):
        for name in ("", "_hidden", "../escape", "a/b", "with space", "x" * 41, "crystal", "CRYSTAL"):
            with self.subTest(name=name), self.assertRaises(ConfigError):
                self.profiles.create(name, "crystal.gbc", None)
        with self.assertRaises(ConfigError):
            self.profiles.create("ok", "other.gbc", None)

    def test_inherited_owner_is_protected_and_both_copy_options_are_independent(self):
        from modules.stats_paths import stats_database_path

        (self.profiles_path / "logging.yml").write_text("shared_stats_database: spare\nlog_encounters: false\n")
        source = self.profiles_path / "crystal"
        self.assertEqual(stats_database_path(source), self.profiles_path / "spare" / "stats.db")
        with self.assertRaisesRegex(ConfigError, "crystal"):
            self.profiles.rename("spare", "renamed")
        with self.assertRaisesRegex(ConfigError, "crystal"):
            self.profiles.delete("spare", "spare")
        for name, copy_stats in (("empty", False), ("with-stats", True)):
            self.profiles.duplicate("crystal", name, copy_stats)
            target = self.profiles_path / name
            self.assertEqual(stats_database_path(target), target / "stats.db")
            self.assertEqual((target / "stats.db").is_file(), copy_stats)
            self.assertIn("log_encounters: false", (target / "logging.yml").read_text())
        copied = sqlite3.connect(self.profiles_path / "with-stats" / "stats.db")
        try:
            self.assertEqual(copied.execute("SELECT encounter_id FROM encounters").fetchall(), [(1,)])
        finally:
            copied.close()

    def test_explicit_sharing_overrides_parent_and_is_cleared_on_copy(self):
        from modules.stats_paths import stats_database_path

        (self.profiles_path / "logging.yml").write_text("shared_stats_database: spare\n")
        self.assertEqual(
            stats_database_path(self.profiles_path / "yellow"), self.profiles_path / "crystal" / "stats.db"
        )
        self.profiles.duplicate("yellow", "copy", False)
        self.assertEqual(stats_database_path(self.profiles_path / "copy"), self.profiles_path / "copy" / "stats.db")

    def test_two_loads_in_one_second_preserve_both_originals(self):
        from datetime import datetime

        with mock.patch("modules.web.profiles_control.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 21, 12, 30)
            results = []
            for _ in range(2):
                results.append(asyncio.run(self.profiles.load("spare", "saves", "2026-12-01_10-00-00.sav", None)))
        originals = [self.profiles_path / "spare" / result["kept"][0] for result in results]
        self.assertEqual([file.read_bytes() for file in originals], [b"save", b"old save"])

    def test_duplicate_with_and_without_stats(self):
        backup = self.profiles_path / "spare" / "backups" / "stats_v5_2026-12-21_13-30-00.db"
        backup.parent.mkdir()
        backup.write_bytes(b"old stats")
        self.profiles.duplicate("spare", "copy", with_stats=False)
        copy = self.profiles_path / "copy"
        self.assertEqual(b"save", (copy / "current_save.sav").read_bytes())
        self.assertEqual(b"old save", (copy / "saves" / "2026-12-01_10-00-00.sav").read_bytes())
        self.assertTrue((copy / "battle.yml").is_file())
        self.assertFalse((copy / "stats.db").exists())
        self.assertTrue(
            (self.profiles_path / "_config-backups" / "profile-copy__battle.yml.20261201-100000-000000").is_file()
        )

        self.profiles.duplicate("spare", "copy2", with_stats=True)
        for name in ("copy", "copy2"):
            self.assertFalse((self.profiles_path / name / "backups" / backup.name).exists())
        self.assertTrue(backup.is_file())
        connection = sqlite3.connect(self.profiles_path / "copy2" / "stats.db")
        self.assertEqual(1, connection.execute("SELECT COUNT(*) FROM encounters").fetchone()[0])
        connection.close()

    def test_a_copy_does_not_get_what_belongs_to_the_running_bot(self):
        spare = self.profiles_path / "spare"
        (spare / "alerts.json").write_text('{"waiting": []}')
        (spare / ".metadata.yml.1.tmp").write_text("half")
        self.profiles.duplicate("spare", "copy", with_stats=False)
        for name in ("alerts.json", ".metadata.yml.1.tmp"):
            self.assertFalse((self.profiles_path / "copy" / name).exists(), name)
            self.assertTrue((spare / name).exists(), name)

    def test_rename(self):
        self.profiles.rename("spare", "renamed")
        self.assertFalse((self.profiles_path / "spare").exists())
        self.assertEqual(b"save", (self.profiles_path / "renamed" / "current_save.sav").read_bytes())
        backups = [p.name for p in (self.profiles_path / "_config-backups").iterdir()]
        self.assertEqual(["profile-renamed__battle.yml.20261201-100000-000000"], backups)

    def test_the_active_and_shared_profiles_cannot_be_renamed_or_deleted(self):
        with self.assertRaisesRegex(ConfigError, "starts with it|use it right now"):
            self.profiles.rename("crystal", "other")
        with self.assertRaisesRegex(ConfigError, "starts with it|use it right now"):
            self.profiles.delete("crystal", "crystal")
        # Another profile that the helper does not run, but that a third one writes its stats into.
        self.profiles.served_profile = "spare"
        self.run_options.write("spare", "Manual", "1")
        with self.assertRaisesRegex(ConfigError, "yellow writes into its stats database"):
            self.profiles.delete("crystal", "crystal")

    def test_delete_only_moves_to_the_trash_and_restore_brings_it_back(self):
        with self.assertRaisesRegex(ConfigError, "Type the profile's name"):
            self.profiles.delete("spare", "spar")
        trash_name = self.profiles.delete("spare", "spare")["trash_name"]
        trashed = self.profiles_path / "_trash" / trash_name
        self.assertEqual(b"state", (trashed / "current_state.ss1").read_bytes())
        self.assertNotIn("spare", self.profiles.names())
        self.assertEqual("spare", self.profiles.trash()[0]["name"])

        self.profiles.restore(trash_name, None)
        self.assertEqual(b"save", (self.profiles_path / "spare" / "current_save.sav").read_bytes())
        self.assertEqual([], self.profiles.trash())

    def test_activate_gives_a_new_profile_the_current_mode_and_speed(self):
        result = asyncio.run(self.profiles.activate("spare", restart=True))
        self.assertEqual([], result["restarting"])  # no services configured here
        options = self.run_options.read()
        self.assertEqual(("spare", "Soft Resets", "8"), (options["profile"], options["mode"], options["speed"]))
        self.assertEqual(("Soft Resets", "8"), (options["last_run"]["mode"], options["last_run"]["speed"]))

    def test_a_profile_without_its_rom_cannot_be_made_active(self):
        self.rom = RomInfo(Path("other.gbc"), "Pokémon Gold (E)", "AAU", 0, "E")
        with self.assertRaises(ConfigError) as error:
            asyncio.run(self.profiles.activate("spare", restart=False))
        self.assertIn("not in roms/", str(error.exception))
        self.assertNotEqual("spare", self.run_options.read()["profile"])

    def test_activate_keeps_the_new_profiles_own_mode_and_speed(self):
        from modules.last_run import load_last_run, save_last_run

        self.run_options.write("crystal", "Spin", "8")
        save_last_run(self.profiles_path / "spare", "Fishing", 4)
        asyncio.run(self.profiles.activate("spare", restart=False))
        options = self.run_options.read()
        self.assertEqual(("spare", "Fishing", "4"), (options["profile"], options["mode"], options["speed"]))
        last_run = load_last_run(self.profiles_path / "spare")
        self.assertEqual(("Fishing", 4), (last_run.bot_mode, last_run.emulation_speed))
        # The old profile still resumes where it left off.
        self.assertEqual("Spin", load_last_run(self.profiles_path / "crystal").bot_mode)

    def test_activate_does_not_copy_a_mode_the_game_does_not_have(self):
        (self.profiles_path / "spare" / "metadata.yml").write_text(
            METADATA.replace("BYT", "APS").replace("crystal.gbc", "yellow.gbc"), encoding="utf-8"
        )
        self.rom = RomInfo(self.rom_file.with_name("yellow.gbc"), "Pokémon Yellow (E)", "APS", 0, "E")
        self.run_options.write("crystal", "Headbutt", "8")
        asyncio.run(self.profiles.activate("spare", restart=False))
        options = self.run_options.read()
        self.assertEqual(("spare", "Manual", "8"), (options["profile"], options["mode"], options["speed"]))

    def test_downloads_only_saves_and_states(self):
        self.assertEqual(("spare - current_save.sav", b"save"), self.profiles.download("spare", "", "current_save.sav"))
        name, content = self.profiles.download("spare", "saves", "2026-12-01_10-00-00.sav")
        self.assertEqual(b"old save", content)
        for folder, file in (
            ("", "stats.db"),
            ("", "../crystal/metadata.yml"),
            ("saves", "../../x.sav"),
            ("x", "a.sav"),
        ):
            with self.subTest(file=file), self.assertRaises(ConfigError):
                self.profiles.download("spare", folder, file)

    def test_load_a_save_backup_keeps_the_current_save_and_state(self):
        spare = self.profiles_path / "spare"
        result = asyncio.run(self.profiles.load("spare", "saves", "2026-12-01_10-00-00.sav", None))
        self.assertEqual("save", result["kind"])
        self.assertEqual(b"old save", (spare / "current_save.sav").read_bytes())
        # The state would win over the save game, so it is moved aside, and nothing is lost.
        self.assertFalse((spare / "current_state.ss1").exists())
        self.assertEqual(2, len(result["kept"]))
        kept_save, kept_state = (spare / path for path in result["kept"])
        self.assertEqual(b"save", kept_save.read_bytes())
        self.assertEqual(b"state", kept_state.read_bytes())
        # The bot's clean-up of save backups only looks at its own names.
        self.assertNotRegex(kept_save.name, r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.sav$")
        self.assertIn(kept_save.name, [f["name"] for f in self.profiles.details("spare")["save_backups"]])
        self.assertEqual(b"save", self.profiles.download("spare", "saves", kept_save.name)[1])

    def _state(self, save: bytes | None = None, crc: bytes | None = None) -> bytes:
        crc = crc or binascii.crc32(self.rom_file.read_bytes()).to_bytes(4, "little")
        return png_state(b"\x03\x00\x40\x00" + crc + bytes(100), save)

    def _upload(self, content: bytes, **options) -> dict:
        upload = {"name": "x.ss1", "content": base64.b64encode(content).decode()}
        return asyncio.run(self.profiles.load("spare", None, None, upload, **options))

    def test_load_a_state_brings_its_save_along(self):
        spare = self.profiles_path / "spare"
        (spare / "current_save.sav").write_bytes(b"n" * SRAM_SIZE + b"clock")
        state = self._state(b"o" * SRAM_SIZE)
        (spare / "states" / "old.ss1").write_bytes(state)
        result = asyncio.run(self.profiles.load("spare", "states", "old.ss1", None))
        self.assertEqual("state", result["kind"])
        self.assertEqual(state, (spare / "current_state.ss1").read_bytes())
        self.assertEqual(b"o" * SRAM_SIZE + b"clock", (spare / "current_save.sav").read_bytes())
        kept_save, kept_state = (spare / path for path in result["kept"])
        self.assertEqual(b"n" * SRAM_SIZE + b"clock", kept_save.read_bytes())
        self.assertEqual(b"state", kept_state.read_bytes())
        # The hunt that was going on belongs to another place.
        self.assertEqual("Manual", load_last_run(spare).bot_mode)

    def test_load_a_state_without_its_save_needs_a_yes(self):
        spare = self.profiles_path / "spare"
        state = self._state()
        with self.assertRaisesRegex(ConfigError, "PC boxes") as raised:
            self._upload(state)
        self.assertEqual(428, raised.exception.status)
        self.assertEqual(b"state", (spare / "current_state.ss1").read_bytes())
        result = self._upload(state, without_save=True)
        self.assertEqual(state, (spare / "current_state.ss1").read_bytes())
        self.assertEqual(b"save", (spare / "current_save.sav").read_bytes())
        self.assertEqual(1, len(result["kept"]))
        self.assertEqual(b"state", (spare / result["kept"][0]).read_bytes())

    def test_load_a_state_from_another_rom_is_refused(self):
        spare = self.profiles_path / "spare"
        wrong = self._state(b"s" * SRAM_SIZE, crc=b"\x01\x02\x03\x04")
        (spare / "states" / "wrong.ss1").write_bytes(wrong)
        with self.assertRaisesRegex(ConfigError, "another ROM"):
            self._upload(wrong)
        with self.assertRaisesRegex(ConfigError, "another ROM"):
            asyncio.run(self.profiles.load("spare", "states", "wrong.ss1", None))
        self.assertEqual(b"state", (spare / "current_state.ss1").read_bytes())

    def test_a_failed_load_leaves_both_files_as_they_were(self):
        spare = self.profiles_path / "spare"

        def write(path, content):
            if path.name == "current_state.ss1":
                raise OSError("No space left on device")
            write_atomically(path, content)

        with mock.patch("modules.web.profiles_control.write_atomically", side_effect=write):
            with self.assertRaisesRegex(ConfigError, "Nothing was loaded"):
                self._upload(self._state(b"o" * SRAM_SIZE))
        self.assertEqual(b"state", (spare / "current_state.ss1").read_bytes())
        self.assertEqual(b"save", (spare / "current_save.sav").read_bytes())

    def test_load_only_takes_the_profiles_own_backups_and_states(self):
        for folder, file in (("", "current_save.sav"), ("saves", "../../x.sav"), ("x", "a.sav"), ("saves", "none.sav")):
            with self.subTest(file=file), self.assertRaises(ConfigError):
                asyncio.run(self.profiles.load("spare", folder, file, None))

    def test_load_is_refused_while_the_bot_runs_the_profile(self):
        async def running():
            return True

        self.profiles._bot_is_running = running
        with self.assertRaisesRegex(ConfigError, "Stop the bot"):
            asyncio.run(
                self.profiles.load(
                    "crystal", None, None, {"name": "a.sav", "content": base64.b64encode(bytes(32 * 1024)).decode()}
                )
            )
        # Another profile is fine.
        asyncio.run(self.profiles.load("spare", "saves", "2026-12-01_10-00-00.sav", None))


class TestProfileRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._directory = tempfile.TemporaryDirectory()
        profiles_path = Path(self._directory.name) / "profiles"
        (profiles_path / "crystal").mkdir(parents=True)
        (profiles_path / "crystal" / "metadata.yml").write_text(METADATA, encoding="utf-8")
        run_options = RunOptions(profiles_path, MODE_FOLDERS, {"POKEBOT_PROFILE": "crystal"})
        from modules.web.control import ConfigFiles, build_control_app

        app = build_control_app(ConfigFiles(profiles_path, "crystal", REPOSITORY_ROOT), run_options, Services([]))
        add_profile_routes(app, Profiles(profiles_path, "crystal", run_options, Services([]), lambda: []))
        self.client = TestClient(TestServer(app), headers={"X-Pokebot": "1"})
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self._directory.cleanup()

    async def test_list_and_errors(self):
        response = await self.client.get("/profiles")
        self.assertEqual(200, response.status)
        self.assertEqual(["crystal"], [p["name"] for p in (await response.json())["profiles"]])
        response = await self.client.post("/profiles/delete", json={"name": "crystal", "confirm": "crystal"})
        self.assertEqual(409, response.status)
        self.assertFalse((await response.json())["ok"])
        response = await self.client.get("/profiles/download", params={"name": "nope", "file": "current_save.sav"})
        self.assertEqual(404, response.status)


class TestConfigBackupsFollowTheProfile(unittest.TestCase):
    """The Settings page's backups belong to one profile, not to whatever has its name later."""

    STAMP = "20261201-100000-000000"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.path = root / "profiles"
        self.backups = self.path / "_config-backups"
        self.backups.mkdir(parents=True)
        (root / "crystal.gbc").write_bytes(b"not really a ROM")
        self.rom = RomInfo(root / "crystal.gbc", "Pokémon Crystal (E)", "BYT", 0, "E")
        for name in ("active", "red", "red__two"):
            self.add_profile(self.path / name)
            self.add_backup(name, name)
        self.profiles = self.start_helper()

    def start_helper(self) -> Profiles:
        run_options = RunOptions(self.path, MODE_FOLDERS, {"POKEBOT_PROFILE": "active"})
        return Profiles(self.path, "active", run_options, Services([]), lambda: [self.rom])

    def add_profile(self, path: Path):
        path.mkdir(parents=True)
        (path / "metadata.yml").write_text(METADATA, encoding="utf-8")

    def add_backup(self, name: str, content: str, stamp: str = STAMP) -> Path:
        backup = self.backups / f"profile-{name}__battle.yml.{stamp}"
        backup.write_text(content, encoding="utf-8")
        return backup

    def contents(self, name: str) -> list[str]:
        return [path.read_text(encoding="utf-8") for path in self.profiles.backups.of_profile(name)]

    def all_backups(self) -> list[str]:
        return sorted(
            path.read_text(encoding="utf-8") for path in self.path.rglob("profile-*__battle.yml.*") if path.is_file()
        )

    def test_a_new_profile_does_not_get_a_deleted_ones_backups(self):
        trash_name = self.profiles.delete("red", "red")["trash_name"]
        self.profiles.create("red", "crystal.gbc", None)
        self.assertEqual([], self.contents("red"))
        self.add_backup("red", "new red")

        self.profiles.restore(trash_name, "old-red")
        self.assertEqual(["red"], self.contents("old-red"))
        self.assertEqual(["new red"], self.contents("red"))
        self.assertFalse((self.path / "old-red" / "_config-backups").exists())

    def test_a_similar_name_keeps_its_own_backups(self):
        self.profiles.rename("red", "blue")
        self.assertEqual(["red"], self.contents("blue"))
        self.assertEqual(["red__two"], self.contents("red__two"))

    def test_a_copy_gets_copies(self):
        self.profiles.duplicate("red", "copy", False)
        self.assertEqual(["red"], self.contents("copy"))
        self.assertEqual(["red"], self.contents("red"))

    def test_backups_left_by_older_versions_go_to_the_right_deleted_profile(self):
        # Two profiles called "gone" were deleted before backups went to the trash with them.
        first, second = (self.path / "_trash" / f"gone__{stamp}" for stamp in ("20261202-000000", "20261204-000000"))
        self.add_profile(first)
        self.add_profile(second)
        self.add_backup("gone", "first", "20261201-120000-000000")
        self.add_backup("gone", "second", "20261203-120000-000000")
        self.add_backup("gone", "later", "20261205-120000-000000")

        self.profiles.restore(second.name, None)
        self.assertEqual(["second"], self.contents("gone"))
        self.profiles.restore(first.name, "first")
        self.assertEqual(["first"], self.contents("first"))
        # It fits neither of them, so it is only set aside.
        self.assertEqual("later", next((self.backups / "_orphaned").iterdir()).read_text(encoding="utf-8"))

    def test_an_interrupted_rename_or_deletion_is_finished_at_the_next_start(self):
        real_replace = os.replace

        def stop_at_the_folder(source, target):
            if Path(source) == self.path / "red":
                raise KeyboardInterrupt
            real_replace(source, target)

        for action in (lambda: self.profiles.rename("red", "blue"), lambda: self.profiles.delete("red", "red")):
            with self.subTest(), unittest.mock.patch("os.replace", stop_at_the_folder):
                with self.assertRaises(KeyboardInterrupt):
                    action()
            self.assertTrue((self.path / "red" / "_config-backups").is_dir())
            self.profiles = self.start_helper()
            self.assertEqual(["red"], self.contents("red"))
            self.assertFalse((self.path / "red" / "_config-backups").exists())

    def test_a_failed_rename_puts_the_backups_back(self):
        real_replace = os.replace

        def refuse_the_folder(source, target):
            if Path(source) == self.path / "red":
                raise PermissionError("in use")
            real_replace(source, target)

        with unittest.mock.patch("os.replace", refuse_the_folder), self.assertRaises(PermissionError):
            self.profiles.rename("red", "blue")
        self.assertEqual(["red"], self.contents("red"))

    def test_no_backup_replaces_another(self):
        packed = self.path / "red" / "_config-backups"
        packed.mkdir()
        (packed / f"profile-red__battle.yml.{self.STAMP}").write_text("same time", encoding="utf-8")
        before = self.all_backups()
        self.start_helper()
        self.assertEqual(["red", "same time"], self.contents("red"))
        self.assertEqual(before, self.all_backups())

    def test_old_unfinished_copies_are_removed_at_the_start_and_new_ones_kept(self):
        old, new = (self.path / f".{name}.{'0a' * 16}.unfinished" for name in "ab")
        someone_elses = [self.path / name for name in (".a.unfinished", f".c.{'0a' * 16}.unfinished")]
        for folder in (old, new, *someone_elses):
            self.add_profile(folder)
        for folder in (old, new):
            (folder / ".pokebot-unfinished-profile").touch()
        for folder in (old, *someone_elses):
            os.utime(folder, (0, 0))
        profiles = self.start_helper()
        self.assertFalse(old.exists())
        # Copying to that name doesn't touch it either.
        profiles.duplicate("active", "a", with_stats=False)
        for folder in (new, *someone_elses):
            self.assertTrue((folder / "metadata.yml").is_file(), folder)
        self.assertEqual([], list((self.path / "a").glob(".pokebot*")))


class TestLongCopies(unittest.IsolatedAsyncioTestCase):
    """While a profile is copied, the helper answers everything else."""

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "profiles"
        for name in ("crystal", "big", "small"):
            (self.path / name).mkdir(parents=True)
            (self.path / name / "metadata.yml").write_text(METADATA, encoding="utf-8")
        for index in range(20):
            (self.path / "big" / f"{index}.bin").write_bytes(b"x")
        run_options = RunOptions(self.path, MODE_FOLDERS, {"POKEBOT_PROFILE": "crystal"})
        from modules.web import profile_tasks
        from modules.web.control import ConfigFiles, build_control_app

        # The copy waits at its first file until the test lets it go on.
        self.copying, self.go_on = threading.Event(), threading.Event()
        self.addCleanup(self.go_on.set)
        real_copy = shutil.copy2

        def slow_copy(source, target, **options):
            self.copying.set()
            self.go_on.wait(10)
            return real_copy(source, target, **options)

        for patcher in (
            unittest.mock.patch("modules.web.profiles_control.shutil.copy2", slow_copy),
            unittest.mock.patch.object(profile_tasks, "BUSY_WAIT_SECONDS", 0.05),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = build_control_app(ConfigFiles(self.path, "crystal", REPOSITORY_ROOT), run_options, Services([]))
        add_profile_routes(self.app, Profiles(self.path, "crystal", run_options, Services([]), lambda: []))
        self.client = TestClient(TestServer(self.app), headers={"X-Pokebot": "1"})
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def start_copy(self, name: str = "copy") -> asyncio.Task:
        task = asyncio.create_task(self.post("duplicate", source="big", name=name))
        self.assertTrue(await asyncio.to_thread(self.copying.wait, 5))
        return task

    async def post(self, action: str, **body) -> tuple[int, dict]:
        response = await self.client.post(f"/profiles/{action}", json=body)
        return response.status, await response.json()

    async def names(self) -> list[str]:
        response = await self.client.get("/profiles")
        return [profile["name"] for profile in (await response.json())["profiles"]]

    async def test_everything_else_answers_and_the_copy_appears_when_complete(self):
        copy = await self.start_copy()
        self.assertEqual(200, (await asyncio.wait_for(self.client.get("/status"), 2)).status)
        self.assertEqual(["big", "crystal", "small"], await asyncio.wait_for(self.names(), 2))
        self.assertEqual(200, (await self.post("rename", name="small", new_name="tiny"))[0])
        self.go_on.set()
        self.assertEqual(200, (await copy)[0])
        self.assertEqual(["big", "copy", "crystal", "tiny"], await self.names())
        self.assertEqual(21, len(list((self.path / "copy").iterdir())))

    async def test_the_profile_being_copied_cannot_be_changed(self):
        copy = await self.start_copy()
        for action, body in (
            ("rename", {"name": "big", "new_name": "other"}),
            ("delete", {"name": "big", "confirm": "big"}),
            ("rename", {"name": "small", "new_name": "COPY"}),
        ):
            with self.subTest(action=action, body=body):
                status, answer = await self.post(action, **body)
                self.assertEqual(409, status)
                self.assertIn("right now", answer["error"])
        self.go_on.set()
        self.assertEqual(200, (await copy)[0])
        self.assertEqual(200, (await self.post("rename", name="big", new_name="other"))[0])

    async def test_stopping_the_helper_gives_the_copy_up(self):
        copy = await self.start_copy()
        stopping = asyncio.create_task(self.app.shutdown())
        await asyncio.sleep(0.05)
        self.go_on.set()
        await asyncio.wait_for(stopping, 5)
        status, answer = await copy
        self.assertEqual(503, status)
        self.assertIn("cancelled", answer["error"])
        self.assertEqual({"big", "crystal", "small"}, {path.name for path in self.path.iterdir()})

    async def test_a_cancelled_request_ends_the_copy_and_unlocks_the_profile(self):
        from modules.web.profile_tasks import ProfileTasks

        tasks = ProfileTasks()
        started, seen = threading.Event(), threading.Event()

        def work(is_cancelled):
            started.set()
            while not is_cancelled():
                time.sleep(0.005)
            seen.set()

        request = asyncio.create_task(tasks.copy(["a"], work))
        await asyncio.to_thread(started.wait, 5)
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        self.assertTrue(await asyncio.to_thread(seen.wait, 5))
        self.assertEqual("done", await tasks.change(["a"], lambda: "done"))
        await tasks.close()


FAKE_SYSTEMCTL = """#!/bin/sh
echo "$@" >> "{log}"
"""


# Before the bot is started: systemd should not count that as another failed try.
RESET = "reset-failed --no-ask-password pokebot.service"


class TestRestartAfterReply(unittest.IsolatedAsyncioTestCase):
    """Restarting the helper (or the dashboard) only starts once the answer has been sent."""

    async def asyncSetUp(self):
        import sys

        if not sys.platform.startswith("linux"):
            self.skipTest("Needs a shell script as a fake systemctl.")
        from modules.web import control

        self._directory = tempfile.TemporaryDirectory()
        root = Path(self._directory.name)
        profiles_path = root / "profiles"
        for name in ("crystal", "spare"):
            (profiles_path / name).mkdir(parents=True)
            (profiles_path / name / "metadata.yml").write_text(METADATA, encoding="utf-8")
        self.log = root / "systemctl.log"
        systemctl = root / "systemctl"
        systemctl.write_text(FAKE_SYSTEMCTL.format(log=self.log))
        systemctl.chmod(0o755)
        services = Services(["pokebot", "pokebot-dashboard:restart", "pokebot-control:restart"])
        services.systemctl = str(systemctl)
        self.delay = 0.3
        patch = mock.patch.object(control, "REPLY_DELAY_SECONDS", self.delay)
        patch.start()
        self.addCleanup(patch.stop)

        run_options = RunOptions(profiles_path, MODE_FOLDERS, {"POKEBOT_PROFILE": "crystal"})
        from modules.web.control import ConfigFiles, build_control_app

        app = build_control_app(ConfigFiles(profiles_path, "crystal", REPOSITORY_ROOT), run_options, services)
        rom = RomInfo(root / "crystal.gbc", "Pokémon Crystal (E)", "BYT", 0, "E")
        add_profile_routes(app, Profiles(profiles_path, "crystal", run_options, services, lambda: [rom]))
        self.client = TestClient(TestServer(app), headers={"X-Pokebot": "1"})
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self._directory.cleanup()

    async def wait_for_log(self, lines: int = 1) -> list[str]:
        for _ in range(50):
            if self.log.exists() and len(logged := self.log.read_text().splitlines()) >= lines:
                return logged
            await asyncio.sleep(0.05)
        self.fail("systemctl was not called")

    async def test_activate_answers_first_and_restarts_the_helper_last(self):
        response = await self.client.post("/profiles/activate", json={"name": "spare", "restart": True})
        self.assertEqual(200, response.status)
        self.assertEqual(["pokebot", "pokebot-dashboard", "pokebot-control"], (await response.json())["restarting"])
        self.assertFalse(self.log.exists(), "systemctl ran before the answer was sent")
        lines = await self.wait_for_log(lines=2)
        self.assertEqual(
            [
                RESET,
                "restart --no-block --no-ask-password pokebot.service pokebot-dashboard.service pokebot-control.service",
            ],
            lines,
        )

    async def test_restarting_the_helper_from_the_services_card_answers_first(self):
        for name in ("pokebot-control", "pokebot-dashboard"):
            self.log.unlink(missing_ok=True)
            response = await self.client.post(f"/service/{name}/restart", json={})
            self.assertEqual(200, response.status)
            self.assertTrue((await response.json())["after_reply"])
            self.assertFalse(self.log.exists())
            self.assertEqual([f"restart --no-block --no-ask-password {name}.service"], await self.wait_for_log())

    async def test_the_bot_is_restarted_straight_away(self):
        response = await self.client.post("/service/pokebot/restart", json={})
        self.assertEqual(200, response.status)
        self.assertFalse((await response.json())["after_reply"])
        self.assertEqual(
            [RESET, "restart --no-block --no-ask-password pokebot.service"], self.log.read_text().splitlines()
        )

    async def test_refused_actions_are_still_answered_with_an_error(self):
        response = await self.client.post("/service/pokebot-control/stop", json={})
        self.assertEqual(403, response.status)
        await asyncio.sleep(self.delay + 0.2)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
