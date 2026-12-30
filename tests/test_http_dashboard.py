"""
Tests for the dashboard's HTTP endpoints: the bot's own web server and the standalone
`dashboard.py`. These do not need a ROM.

Run with: python -m unittest tests.test_http_dashboard
"""

import asyncio
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from tests.gen2_fixtures import CYNDAQUIL, SHINY_DV_BYTES, make_pokemon

REPOSITORY_ROOT = Path(__file__).parent.parent


def create_stats_database(profile_path: Path) -> None:
    """Writes a small stats database the way the bot does, with every encounter logged."""
    from datetime import datetime, timezone

    from modules.battle_state import EncounterType
    from modules.context import context
    from modules.encounter import EncounterInfo, EncounterValue
    from modules.stats import StatsDatabase

    logging_config = context.config.logging.model_copy(update={"log_encounters": True})
    with mock.patch.object(context.config, "logging", logging_config):
        database = StatsDatabase(SimpleNamespace(path=profile_path))
        for dv_bytes in (b"\x00\x00", b"\xff\xff", SHINY_DV_BYTES):
            pokemon = make_pokemon(CYNDAQUIL, dv_bytes)
            database.log_encounter(
                EncounterInfo(
                    pokemon=pokemon,
                    encounter_time=datetime.now(timezone.utc),
                    type=EncounterType.Gift,
                    value=EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Trash,
                    map=SimpleNamespace(name="ELMS_LAB"),
                    coordinates=(4, 3),
                    bot_mode="Soft Resets",
                    catch_filters_result=None,
                )
            )
        database._connection.close()


class TestBotHttpServer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.context import context
        from modules.web.http import http_server

        self._directory = tempfile.TemporaryDirectory()
        # Cleanups run last in, first out: a test's own cleanups close its database before this,
        # because Windows can't delete an open file.
        self.addCleanup(self._directory.cleanup)
        profile_path = Path(self._directory.name) / "test-profile"
        profile_path.mkdir()
        create_stats_database(profile_path)

        self._patches = [
            mock.patch.object(context, "profile", SimpleNamespace(path=profile_path), create=True),
            mock.patch.object(
                context, "stats", SimpleNamespace(encounter_rate=120, encounter_rate_at_1x=60.0), create=True
            ),
            mock.patch.object(context, "_current_bot_mode", "Soft Resets"),
        ]
        for patch in self._patches:
            patch.start()

        # Building the app (and its API docs) takes a moment, so do it outside the event loop.
        self.app = http_server("127.0.0.1", 0).app

    async def asyncSetUp(self):
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        for patch in reversed(self._patches):
            patch.stop()

    async def test_old_page_address_redirects_to_page(self):
        response = await self.client.get("/static/dashboard.html?game=Yellow", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/dashboard?game=Yellow")

    async def test_dashboard_page_is_served(self):
        response = await self.client.get("/dashboard")
        self.assertEqual(response.status, 200)
        self.assertIn("dashboard_data", await response.text())
        self.assertIn('href="/static/dashboard-icon.svg"', await response.text())
        response = await self.client.get("/dashboard/history")
        self.assertEqual(response.status, 200)
        self.assertIn("dashboard_history", await response.text())

    async def test_dashboard_icon_is_served(self):
        response = await self.client.get("/static/dashboard-icon.svg")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/svg+xml")

    async def test_a_wrong_frame_rate_is_refused_and_the_server_goes_on(self):
        for fps in ("0", "-1", "61", "fast"):
            response = await self.client.get(f"/stream_video?fps={fps}")
            self.assertEqual(422, response.status)
            self.assertIn("1 to 60", await response.text())
        self.assertEqual(200, (await self.client.get("/dashboard")).status)

    async def test_the_video_copies_the_screen_on_the_main_thread(self):
        from PIL import Image

        from modules.context import context
        from modules.web import http

        copies = []

        async def run_in_the_main_thread(callback):
            copies.append(callback)
            return callback()

        emulator = SimpleNamespace(get_current_screen_image=lambda: Image.new("RGBX", (160, 144)))
        with (
            mock.patch.object(context, "emulator", emulator, create=True),
            mock.patch.object(type(context), "video", True),
            mock.patch.object(http, "_run_via_work_queue", run_in_the_main_thread),
        ):
            response = await self.client.get("/stream_video?fps=60")
            self.assertEqual(200, response.status)
            self.assertIn(b"PNG", await response.content.readuntil(b"IHDR"))
            response.close()
        self.assertTrue(copies)

    async def test_dashboard_data(self):
        response = await self.client.get("/dashboard_data")
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertEqual(data["totals"]["encounters"], 3)
        self.assertEqual(data["bot"]["encounter_rate"], 120)
        self.assertEqual(data["bot"]["bot_mode"], "Soft Resets")
        self.assertTrue(data["recent"][0]["is_shiny"])

    async def test_stats_include_all_shinies_and_the_log_can_be_limited_to_the_running_game(self):
        from modules.context import context
        from modules.stats import StatsDatabase
        from modules.web import http

        async def run_directly(callback):
            return callback()

        rom = SimpleNamespace(game_code="BYT", short_game_name="Crystal")
        database = StatsDatabase(SimpleNamespace(path=context.profile.path, rom=rom))
        self.addCleanup(database._connection.close)
        with (
            mock.patch.object(context, "stats", database, create=True),
            mock.patch.object(http, "_run_via_work_queue", run_directly),
        ):
            stats = await (await self.client.get("/stats")).json()
            everything = await (await self.client.get("/encounter_log")).json()
            database.game = "Yellow"
            own = await (await self.client.get("/encounter_log?current_game=true")).json()

        self.assertEqual(stats["totals"]["total_encounters"], 3)
        self.assertIsNotNone(stats["shiny_totals"]["first_phase_start"])
        self.assertIn("species", stats["shiny_totals"])
        self.assertEqual(len(everything), 3)
        self.assertEqual(own, [])

    def open_stats(self):
        from modules.context import context
        from modules.stats import StatsDatabase

        rom = SimpleNamespace(game_code="BYT", short_game_name="Crystal")
        database = StatsDatabase(SimpleNamespace(path=context.profile.path, rom=rom))
        self.addCleanup(database._connection.close)
        patch = mock.patch.object(context, "stats", database, create=True)
        patch.start()
        self.addCleanup(patch.stop)
        return database

    async def test_logs_leave_out_what_the_bot_has_not_committed_yet(self):
        database = self.open_stats()
        encounters = await (await self.client.get("/encounter_log")).json()
        self.assertEqual(len(encounters), 3)

        database._begin_write()
        database._execute_write("UPDATE encounters SET bot_mode = 'half-finished'")
        database._execute_write("UPDATE shiny_phases SET end_time = start_time, shiny_encounter_id = 3")
        self.assertEqual(await (await self.client.get("/encounter_log")).json(), encounters)
        self.assertEqual(await (await self.client.get("/shiny_log")).json(), [])
        self.assertTrue(database._connection.in_transaction)

        database._commit()
        (phase,) = await (await self.client.get("/shiny_log")).json()
        self.assertEqual(phase["shiny_encounter"]["bot_mode"], "half-finished")
        self.assertEqual(phase["phase"]["encounters"], 3)

    async def test_a_slow_log_does_not_hold_up_other_requests(self):
        database = self.open_stats()
        for path, method in (("/shiny_log", "get_shiny_log"), ("/encounter_log", "get_encounter_log")):
            finish = threading.Event()
            self.addCleanup(finish.set)
            with mock.patch.object(database, method, side_effect=lambda **_: finish.wait(10) and []):
                slow = asyncio.ensure_future(self.client.get(path))
                await asyncio.sleep(0.05)
                response = await asyncio.wait_for(self.client.get("/encounter_rate"), 5)
                self.assertEqual(response.status, 200)
                self.assertFalse(slow.done())
                finish.set()
                self.assertEqual(await (await slow).json(), [])

    async def test_logs_report_a_locked_database(self):
        from modules import stats

        database = self.open_stats()
        database._connection.execute("BEGIN EXCLUSIVE")
        self.addCleanup(database._connection.rollback)
        with mock.patch.object(stats, "READ_TIMEOUT_IN_SECONDS", 0.05):
            for path in ("/shiny_log", "/encounter_log"):
                response = await self.client.get(path)
                self.assertEqual(response.status, 503)
                self.assertIn("locked", await response.text())

    async def test_reading_the_logs_cannot_change_the_database(self):
        with self.open_stats()._open_for_reading() as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM encounters")

    async def test_status(self):
        response = await self.client.get("/dashboard_status")
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data["last_encounter"]["is_shiny"])
        self.assertEqual(data["phase_encounters"], 3)

    async def test_shinies_data(self):
        response = await self.client.get("/dashboard_shinies")
        self.assertEqual(response.status, 200)
        self.assertEqual(len((await response.json())["species"]), 251)

    async def test_api_docs_are_valid_json(self):
        response = await self.client.get("/api.json")
        self.assertEqual(response.status, 200)
        api = await response.json()
        self.assertIn("/dashboard_data", api["paths"])

    async def test_avatar_is_null_before_play_and_serializes_the_snapshot(self):
        from modules.map_gen2 import Gen2MapLocation
        from modules.player import PlayerAvatar
        from modules.web import http

        avatar = PlayerAvatar(Gen2MapLocation(0, 1, "ViridianCity"), (14, 26), "Left", "surfing", True)
        with mock.patch.object(http, "_run_via_work_queue", side_effect=[None, avatar]) as queue:
            self.assertIsNone(await (await self.client.get("/player_avatar")).json())
            response = await self.client.get("/player_avatar")
            data = await response.json()
            self.assertEqual(data["map_group_and_number"], [0, 1])
            self.assertEqual(data["map_name"], "VIRIDIAN_CITY")
            self.assertEqual(data["local_coordinates"], [14, 26])
            self.assertEqual(data["facing"], "Left")
            self.assertTrue(data["flags"]["Surfing"])
            self.assertTrue(data["is_moving"])
            self.assertFalse(data["on_bike"])
            queue.assert_awaited_with(http.get_player_avatar)

    async def test_bot_alias_stays_on_this_site(self):
        # `//evil.example` would be a protocol-relative address of another site.
        response = await self.client.get("/bot//evil.example", allow_redirects=False)
        self.assertEqual(response.status, 307)
        self.assertTrue(response.headers["Location"].startswith("/"))
        self.assertFalse(response.headers["Location"].startswith("//"))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestStandaloneDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._directory = tempfile.TemporaryDirectory()
        profile_path = Path(cls._directory.name)
        create_stats_database(profile_path)

        cls.port = free_port()
        cls.process = subprocess.Popen(
            [
                sys.executable,
                str(REPOSITORY_ROOT / "dashboard.py"),
                "test-profile",
                "--database",
                str(profile_path / "stats.db"),
                "--port",
                str(cls.port),
                "--no-browser",
            ],
            cwd=REPOSITORY_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=1):
                    break
            except OSError:
                if cls.process.poll() is not None or time.monotonic() > deadline:
                    cls.tearDownClass()
                    raise RuntimeError("dashboard.py did not start.")
                time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        try:
            cls.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.process.kill()
            cls.process.wait()
        cls.process.stdout.close()
        cls._directory.cleanup()

    def get(self, path: str):
        return urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10)

    def test_index_redirects_to_dashboard(self):
        with self.get("/") as response:
            self.assertEqual(response.status, 200)
            self.assertTrue(response.url.endswith("/dashboard"))

    def test_dashboard_data(self):
        with self.get("/dashboard_data") as response:
            data = json.loads(response.read())
        self.assertEqual(data["totals"]["encounters"], 3)
        self.assertEqual(data["recent"][0]["species_name"], "Cyndaquil")

    def test_status(self):
        with self.get("/dashboard_status") as response:
            data = json.loads(response.read())
        self.assertEqual(data["last_encounter"]["species_name"], "Cyndaquil")

    def test_shinies_data_and_page(self):
        with self.get("/dashboard_shinies") as response:
            data = json.loads(response.read())
        self.assertEqual(len(data["species"]), 251)
        with self.get("/dashboard/shinies") as response:
            self.assertTrue(response.url.endswith("/dashboard/shinies"))
            self.assertIn("dashboard_shinies", response.read().decode("utf-8"))
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get("/dashboard_shiny_export?encounter=12345")
        self.assertEqual(error.exception.code, 404)

    def test_missing_page(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get("/static/does-not-exist.html")
        self.assertEqual(error.exception.code, 404)

    def test_other_host_names_are_refused(self):
        # DNS rebinding: another site's name, pointing at this machine.
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/dashboard_data", headers={"Host": "evil.example"}
        )
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(error.exception.code, 421)
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/dashboard_data", headers={"Host": "localhost"})
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)

    def test_the_history_is_read_before_someone_opens_it(self):
        time.sleep(1.5)
        opened = datetime.now(timezone.utc)
        history = json.loads(self.get("/dashboard_history").read())
        self.assertLess(datetime.fromisoformat(history["generated_at"]), opened)

    def test_database_is_not_changed(self):
        connection = sqlite3.connect(Path(self._directory.name) / "stats.db")
        count = connection.execute("SELECT COUNT(*) FROM encounters").fetchone()[0]
        connection.close()
        self.assertEqual(count, 3)


class TestStandaloneDashboardArguments(unittest.TestCase):
    def test_missing_database_exits_with_error(self):
        result = subprocess.run(
            [sys.executable, str(REPOSITORY_ROOT / "dashboard.py"), "x", "--database", "/does/not/exist.db"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("There is no stats database", result.stderr)

    def test_missing_profile_exits_with_error(self):
        result = subprocess.run(
            [sys.executable, str(REPOSITORY_ROOT / "dashboard.py"), "no-such-profile-here"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("There is no profile 'no-such-profile-here'", result.stderr)


if __name__ == "__main__":
    unittest.main()
