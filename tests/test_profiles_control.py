"""
Tests for the control helper's profile management (modules/web/profiles_control.py), behind the
dashboard's Profiles page. These do not need a ROM: a few bytes stand in for one.

Run with: python -m unittest tests.test_profiles_control
"""

import asyncio
import base64
import binascii
import sqlite3
import tempfile
import unittest
import unittest.mock
import zlib
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from modules.web.control import ConfigError, RunOptions, Services
from modules.web.profiles_control import Profiles, RomInfo, add_profile_routes

REPOSITORY_ROOT = Path(__file__).parent.parent
MODE_FOLDERS = [REPOSITORY_ROOT / "modules" / "modes" / "gen2"]
METADATA = "version: 1\nrom:\n  file_name: crystal.gbc\n  game_code: BYT\n  revision: 0\n  language: E\n"


def png_state(state: bytes) -> bytes:
    """A minimal PNG with mGBA's `gbAs` chunk, like the bot's own `.ss1` files."""
    chunk = zlib.compress(state)
    return b"\x89PNG\r\n\x1a\n" + len(chunk).to_bytes(4, "big") + b"gbAs" + chunk + b"\0\0\0\0"


class TestProfiles(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        root = Path(self._directory.name)
        self.profiles_path = root / "profiles"
        for name in ("crystal", "yellow", "spare"):
            (self.profiles_path / name / "saves").mkdir(parents=True)
            (self.profiles_path / name / "metadata.yml").write_text(METADATA, encoding="utf-8")
        spare = self.profiles_path / "spare"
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

        with unittest.mock.patch("modules.web.profiles_control.datetime") as clock:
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

    def test_load_an_uploaded_state_checks_the_rom(self):
        spare = self.profiles_path / "spare"
        crc = binascii.crc32(self.rom_file.read_bytes()).to_bytes(4, "little")
        state = png_state(b"\x03\x00\x40\x00" + crc + bytes(100))
        upload = {"name": "x.ss1", "content": base64.b64encode(state).decode()}
        result = asyncio.run(self.profiles.load("spare", None, None, upload))
        self.assertEqual("state", result["kind"])
        self.assertEqual(state, (spare / "current_state.ss1").read_bytes())
        self.assertEqual(b"save", (spare / "current_save.sav").read_bytes())
        self.assertEqual(1, len(result["kept"]))
        self.assertEqual(b"state", (spare / result["kept"][0]).read_bytes())

        wrong = b"\x03\x00\x40\x00" + b"\x01\x02\x03\x04" + bytes(100)
        with self.assertRaisesRegex(ConfigError, "another ROM"):
            asyncio.run(
                self.profiles.load("spare", None, None, {"name": "w.ss1", "content": base64.b64encode(wrong).decode()})
            )
        self.assertEqual(state, (spare / "current_state.ss1").read_bytes())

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


FAKE_SYSTEMCTL = """#!/bin/sh
echo "$@" >> "{log}"
"""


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
        patch = unittest.mock.patch.object(control, "REPLY_DELAY_SECONDS", self.delay)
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

    async def wait_for_log(self) -> list[str]:
        for _ in range(50):
            if self.log.exists():
                return self.log.read_text().splitlines()
            await asyncio.sleep(0.05)
        self.fail("systemctl was not called")

    async def test_activate_answers_first_and_restarts_the_helper_last(self):
        response = await self.client.post("/profiles/activate", json={"name": "spare", "restart": True})
        self.assertEqual(200, response.status)
        self.assertEqual(["pokebot", "pokebot-dashboard", "pokebot-control"], (await response.json())["restarting"])
        self.assertFalse(self.log.exists(), "systemctl ran before the answer was sent")
        lines = await self.wait_for_log()
        self.assertEqual(
            ["restart --no-block --no-ask-password pokebot.service pokebot-dashboard.service pokebot-control.service"],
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
        self.assertEqual(["restart --no-block --no-ask-password pokebot.service"], self.log.read_text().splitlines())

    async def test_refused_actions_are_still_answered_with_an_error(self):
        response = await self.client.post("/service/pokebot-control/stop", json={})
        self.assertEqual(403, response.status)
        await asyncio.sleep(self.delay + 0.2)
        self.assertFalse(self.log.exists())


class TestWriteBytesAtomically(unittest.TestCase):
    def test_the_file_is_replaced_whole_and_no_temporary_file_is_left(self):
        from modules.web.profiles_control import _write_bytes_atomically

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "x.ss1"
            _write_bytes_atomically(path, b"one")
            _write_bytes_atomically(path, b"two")
            self.assertEqual(b"two", path.read_bytes())
            self.assertEqual(["x.ss1"], [file.name for file in Path(directory).iterdir()])

            with unittest.mock.patch("modules.web.profiles_control.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    _write_bytes_atomically(path, b"three")
            self.assertEqual(b"two", path.read_bytes())
            self.assertEqual(["x.ss1"], [file.name for file in Path(directory).iterdir()])


if __name__ == "__main__":
    unittest.main()
