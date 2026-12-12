"""
Tests for the dashboard's Settings page backend: the control helper (modules/web/control.py,
control.py) and how dashboard.py passes requests on to it. These do not need a ROM.

Run with: python -m unittest tests.test_control
"""

import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from modules.last_run import save_last_run

from modules.web.control import (
    BACKUPS_TO_KEEP,
    ConfigError,
    ConfigFiles,
    RunOptions,
    Services,
    build_control_app,
)

REPOSITORY_ROOT = Path(__file__).parent.parent
TEMPLATES = REPOSITORY_ROOT / "modules" / "config" / "templates"
MODE_FOLDERS = [REPOSITORY_ROOT / "modules" / "modes" / "gen2"]


def make_profiles_folder(root: Path) -> Path:
    profiles = root / "profiles"
    (profiles / "testing").mkdir(parents=True)
    (profiles / "testing" / "metadata.yml").write_text("version: 1\n")
    (profiles / "other").mkdir()
    (profiles / "other" / "metadata.yml").write_text("version: 1\n")
    (profiles / "battle.yml").write_text("auto_catch: true\n")
    (profiles / "testing" / "http.yml").write_text("live_view:\n  enable: true\n")
    return profiles


class TestConfigFiles(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profiles = make_profiles_folder(Path(self._directory.name))
        self.files = ConfigFiles(self.profiles, "testing", TEMPLATES)

    def tearDown(self):
        self._directory.cleanup()

    def test_overview_says_which_file_the_bot_uses(self):
        overview = {entry["name"]: entry for entry in self.files.overview()}
        self.assertEqual(overview["battle.yml"]["in_use"], "shared/battle.yml")
        self.assertEqual(overview["http.yml"]["in_use"], "profile/http.yml")
        self.assertIsNone(overview["discord.yml"]["in_use"])
        self.assertNotIn("customcatchfilters.py", overview)

    def test_sections_missing_from_an_older_file_are_offered(self):
        # profiles/testing/http.yml only has live_view; the template also has http_server and webrtc.
        missing = {section["key"]: section["text"] for section in self.files.read("profile/http.yml")["missing"]}
        self.assertEqual(set(missing), {"http_server", "webrtc"})
        self.assertTrue(missing["http_server"].startswith("http_server:\n  enable: false"))
        self.assertTrue(missing["webrtc"].startswith("# WebRTC"))
        self.assertEqual(self.files.read("shared/discord.yml")["missing"], [])

    def test_update_section_keeps_the_rest_of_the_file(self):
        path = self.profiles / "testing" / "http.yml"
        path.write_text("# my comment\nhttp_server:\n  enable: true  # keep\n")
        result = self.files.update_section("http.yml", "live_view", {"enable": True, "fps": 15})
        self.assertEqual(result["id"], "profile/http.yml")
        content = path.read_text()
        self.assertTrue(content.startswith("# my comment\nhttp_server:\n  enable: true  # keep\n"))
        self.assertIn("live_view:\n  enable: true\n  fps: 15\n", content)
        self.assertIsNotNone(result["backup"])
        with self.assertRaises(ConfigError):
            self.files.update_section("http.yml", "live_view", {"fps": 99})
        self.assertIn("fps: 15", path.read_text())

    def test_update_section_uses_the_shared_file_without_a_profile_one(self):
        (self.profiles / "testing" / "http.yml").unlink()
        result = self.files.update_section("http.yml", "live_view", {"enable": True, "fps": 5})
        self.assertEqual(result["id"], "shared/http.yml")
        self.assertIn("http_server:", (self.profiles / "http.yml").read_text())

    def test_update_top_level_adds_a_missing_setting_with_its_comments(self):
        path = self.profiles / "battle.yml"
        path.write_text("# mine\npickup: true  # keep\n")
        self.assertEqual(self.files.setting_values("battle.yml", ["auto_catch"])["values"], {"auto_catch": True})
        result = self.files.update_top_level("battle.yml", {"auto_catch": False})
        self.assertEqual(result["id"], "shared/battle.yml")
        self.assertIsNotNone(result["backup"])
        content = path.read_text()
        self.assertTrue(content.startswith("# mine\npickup: true  # keep\n"))
        self.assertIn("# Auto Catching:", content)
        self.assertIn("auto_catch: false\n", content)
        self.assertEqual(self.files.setting_values("battle.yml", ["auto_catch"])["values"], {"auto_catch": False})
        # An existing setting is changed in place.
        self.files.update_top_level("battle.yml", {"auto_catch": True})
        self.assertEqual(path.read_text().count("auto_catch:"), 1)
        self.assertIn("auto_catch: true\n", path.read_text())
        with self.assertRaises(ConfigError):
            self.files.update_top_level("battle.yml", {"pickup_threshold": 99})

    def test_update_top_level_uses_the_profile_file_if_there_is_one(self):
        (self.profiles / "testing" / "battle.yml").write_text("pickup: false\n")
        result = self.files.update_top_level("battle.yml", {"save_after_catching": True})
        self.assertEqual(result["id"], "profile/battle.yml")
        self.assertIn("save_after_catching: true", (self.profiles / "testing" / "battle.yml").read_text())
        self.assertNotIn("save_after_catching", (self.profiles / "battle.yml").read_text())

    def test_unknown_or_sneaky_ids_are_refused(self):
        for file_id in ("shared/../../etc/passwd", "profile/customcatchfilters.py", "shared/metadata.yml", ""):
            with self.assertRaises(ConfigError):
                self.files.read(file_id)

    def test_missing_profile_file_starts_from_the_shared_one(self):
        data = self.files.read("profile/battle.yml")
        self.assertFalse(data["exists"])
        self.assertEqual(data["content"], "auto_catch: true\n")

    def test_missing_shared_file_starts_from_the_template(self):
        data = self.files.read("shared/discord.yml")
        self.assertEqual(data["content"], (TEMPLATES / "discord.yml").read_text(encoding="utf-8"))

    def test_invalid_content_is_not_written(self):
        current = self.files.read("shared/battle.yml")
        for content in ("auto_catch: maybe\n", "pickup_threshold: 99\n", "- a list\n", "auto_catch: [\n"):
            with self.assertRaises(ConfigError):
                self.files.write("shared/battle.yml", content, current["sha"])
        self.assertEqual((self.profiles / "battle.yml").read_text(), "auto_catch: true\n")
        self.assertFalse((self.profiles / "_config-backups").exists())

    def test_unknown_settings_are_a_warning(self):
        self.assertEqual(self.files.validate("shared/battle.yml", "auto_catch: true\n"), [])
        warnings = self.files.validate("shared/battle.yml", "auto_cacth: true\n")
        self.assertEqual(len(warnings), 1)
        self.assertIn("auto_cacth", warnings[0])

    def test_write_keeps_a_backup(self):
        current = self.files.read("shared/battle.yml")
        result = self.files.write("shared/battle.yml", "auto_catch: false\n", current["sha"])
        self.assertEqual((self.profiles / "battle.yml").read_text(), "auto_catch: false\n")
        self.assertEqual(self.files.read_backup("shared/battle.yml", result["backup"]), "auto_catch: true\n")
        self.assertEqual(self.files.read("shared/battle.yml")["backups"][0]["name"], result["backup"])

    def test_write_refuses_a_file_changed_in_the_meantime(self):
        current = self.files.read("shared/battle.yml")
        (self.profiles / "battle.yml").write_text("auto_catch: false\n")
        with self.assertRaises(ConfigError) as error:
            self.files.write("shared/battle.yml", "pickup: false\n", current["sha"])
        self.assertEqual(error.exception.status, 409)

    def test_creating_a_profile_file(self):
        current = self.files.read("profile/battle.yml")
        result = self.files.write("profile/battle.yml", "auto_catch: false\n", current["sha"])
        self.assertIsNone(result["backup"])
        self.assertEqual((self.profiles / "testing" / "battle.yml").read_text(), "auto_catch: false\n")

    def test_only_profile_files_can_be_removed(self):
        current = self.files.read("profile/http.yml")
        self.files.delete("profile/http.yml", current["sha"])
        self.assertFalse((self.profiles / "testing" / "http.yml").exists())
        self.assertEqual(len(self.files.read("profile/http.yml")["backups"]), 1)
        with self.assertRaises(ConfigError):
            self.files.delete("shared/battle.yml", self.files.read("shared/battle.yml")["sha"])

    def test_old_backups_are_removed(self):
        for number in range(BACKUPS_TO_KEEP + 5):
            current = self.files.read("shared/battle.yml")
            self.files.write("shared/battle.yml", f"pickup_check_frequency: {number + 1}\n", current["sha"])
        self.assertEqual(len(self.files.read("shared/battle.yml")["backups"]), BACKUPS_TO_KEEP)

    def test_backup_names_are_checked(self):
        with self.assertRaises(ConfigError):
            self.files.read_backup("shared/battle.yml", "../battle.yml")


class TestRunOptions(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profiles = make_profiles_folder(Path(self._directory.name))
        defaults = {"POKEBOT_PROFILE": "testing", "POKEBOT_MODE": "Soft Resets", "POKEBOT_SPEED": "8"}
        self.options = RunOptions(self.profiles, MODE_FOLDERS, defaults)

    def tearDown(self):
        self._directory.cleanup()

    def test_defaults_and_choices(self):
        data = self.options.read()
        self.assertEqual((data["profile"], data["mode"], data["speed"]), ("testing", "Soft Resets", "8"))
        self.assertFalse(data["file_exists"])
        self.assertEqual(data["profiles"], ["other", "testing"])
        self.assertIn("Soft Resets", data["modes"])
        self.assertIn("Manual", data["modes"])

    def test_write_and_read_back(self):
        self.options.write("other", "Spin", "16")
        data = self.options.read()
        self.assertEqual((data["profile"], data["mode"], data["speed"]), ("other", "Spin", "16"))
        self.assertIn('POKEBOT_MODE="Spin"', (self.profiles / "_service.env").read_text())
        # What is saved on purpose also becomes what the bot resumes with (`--resume`).
        self.assertEqual((data["last_run"]["mode"], data["last_run"]["speed"]), ("Spin", "16"))

    def test_last_run_is_shown(self):
        self.assertIsNone(self.options.read()["last_run"])
        save_last_run(self.profiles / "testing", "Spin", 4.0)
        self.assertEqual(
            {k: v for k, v in self.options.read()["last_run"].items() if k != "saved_at"},
            {"mode": "Spin", "speed": "4"},
        )

    def test_bad_values_are_refused(self):
        for profile, mode, speed in (
            ("missing", "Spin", "8"),
            ("../x", "Spin", "8"),
            ("testing", "Spin\nEVIL=1", "8"),
            ("testing", "Spin", "7"),
        ):
            with self.assertRaises(ConfigError):
                self.options.write(profile, mode, speed)
        self.assertFalse((self.profiles / "_service.env").exists())

    def test_mode_and_speed_only_for_the_current_profile(self):
        self.options.save_mode_and_speed("Spin", "16")
        data = self.options.read()
        self.assertEqual((data["profile"], data["mode"], data["speed"]), ("testing", "Spin", "16"))
        with self.assertRaises(ConfigError) as error:
            self.options.save_mode_and_speed("Spin", "16", profile="other")
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.options.read()["profile"], "testing")

    def test_bot_modes_depend_on_the_game(self):
        (self.profiles / "red").mkdir()
        (self.profiles / "red" / "metadata.yml").write_text("version: 1\nrom:\n  game_code: APA\n")
        (self.profiles / "testing" / "metadata.yml").write_text("version: 1\nrom:\n  game_code: BYT\n")
        gen1 = self.options.bot_modes("red")
        gen2 = self.options.bot_modes("testing")
        self.assertNotIn("Headbutt", gen1)
        self.assertNotIn("Rock Smash", gen1)
        self.assertIn("Fishing", gen1)
        self.assertIn("Headbutt", gen2)
        self.assertIn("Rock Smash", gen2)
        with self.assertRaises(ConfigError):
            self.options.write("red", "Headbutt", "8")

    def test_mode_lists_match_the_bot(self):
        # The helper reads the mode files instead of importing them; both must agree.
        from modules.modes.gen2 import get_gen1_bot_modes, get_gen2_bot_modes

        (self.profiles / "red").mkdir()
        (self.profiles / "red" / "metadata.yml").write_text("version: 1\nrom:\n  game_code: APA\n")
        self.assertEqual(
            sorted(self.options.bot_modes("red")), sorted(["Manual", *(m.name() for m in get_gen1_bot_modes())])
        )
        self.assertEqual(
            sorted(self.options.bot_modes("testing")), sorted(["Manual", *(m.name() for m in get_gen2_bot_modes())])
        )


class TestServices(unittest.IsolatedAsyncioTestCase):
    async def test_only_listed_services_and_actions(self):
        services = Services(["pokebot", "pokebot-dashboard:restart"])
        with self.assertRaises(ConfigError):
            await services.act("ssh", "restart")
        with self.assertRaises(ConfigError):
            await services.act("pokebot-dashboard", "stop")
        with self.assertRaises(ConfigError):
            await services.act("pokebot", "enable")

    def test_bad_service_specs(self):
        for spec in ("pokebot;rm", "pokebot:enable", "../x"):
            with self.assertRaises(ValueError):
                Services([spec])


class TestControlApp(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.profiles = make_profiles_folder(Path(self._directory.name))
        app = build_control_app(
            ConfigFiles(self.profiles, "testing", TEMPLATES),
            RunOptions(self.profiles, MODE_FOLDERS, {"POKEBOT_PROFILE": "testing"}),
            Services(["pokebot"]),
        )
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self._directory.cleanup()

    async def test_status(self):
        response = await self.client.get("/status")
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertEqual(data["profile"], "testing")
        self.assertEqual(len(data["files"]), 9)
        self.assertEqual(data["services"][0]["name"], "pokebot")

    async def test_save_round_trip(self):
        current = await (await self.client.get("/file", params={"id": "shared/battle.yml"})).json()
        response = await self.client.post(
            "/file/save", json={"id": "shared/battle.yml", "content": "auto_catch: false\n", "sha": current["sha"]}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual((self.profiles / "battle.yml").read_text(), "auto_catch: false\n")

    async def test_errors_are_json(self):
        response = await self.client.post("/file/save", json={"id": "shared/battle.yml", "content": "x: [", "sha": ""})
        self.assertEqual(response.status, 400)
        self.assertFalse((await response.json())["ok"])
        response = await self.client.get("/file", params={"id": "nope"})
        self.assertEqual(response.status, 404)

    async def test_live_view(self):
        response = await self.client.post("/live_view", json={"enable": "yes", "fps": 10})
        self.assertEqual(response.status, 400)
        response = await self.client.post("/live_view", json={"enable": True, "fps": 10})
        self.assertEqual(response.status, 200)
        self.assertIn("fps: 10", (self.profiles / "testing" / "http.yml").read_text())

    async def test_catching(self):
        response = await self.client.get("/catching")
        data = await response.json()
        self.assertEqual(data["values"], {"auto_catch": True, "save_after_catching": False})
        for bad in ({}, {"auto_catch": "yes"}, {"save_after_catching": 1}):
            response = await self.client.post("/catching", json=bad)
            self.assertEqual(response.status, 400)
        response = await self.client.post("/catching", json={"auto_catch": False, "save_after_catching": True})
        self.assertEqual(response.status, 200)
        content = (self.profiles / "battle.yml").read_text()
        self.assertIn("auto_catch: false", content)
        self.assertIn("save_after_catching: true", content)
        data = await (await self.client.get("/catching")).json()
        self.assertEqual(data["values"], {"auto_catch": False, "save_after_catching": True})

    async def test_validate_reports_problems_without_failing(self):
        response = await self.client.post("/file/validate", json={"id": "shared/battle.yml", "content": "pickup: 5x"})
        data = await response.json()
        self.assertEqual(response.status, 200)
        self.assertFalse(data["ok"])
        self.assertIn("pickup", data["error"])


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start(command: list[str], port: int) -> subprocess.Popen:
    process = subprocess.Popen(command, cwd=REPOSITORY_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 30
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return process
        except OSError:
            if process.poll() is not None or time.monotonic() > deadline:
                process.kill()
                raise RuntimeError(f"{command[1]} did not start: {process.stdout.read().decode(errors='replace')}")
            time.sleep(0.2)


def stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    process.stdout.close()


class TestDashboardPassesRequestsOn(unittest.TestCase):
    """dashboard.py with --control, talking to a real control.py (on a port, so this also runs on Windows)."""

    @classmethod
    def setUpClass(cls):
        from tests.test_http_dashboard import create_stats_database

        cls._directory = tempfile.TemporaryDirectory()
        cls.profiles = make_profiles_folder(Path(cls._directory.name))
        create_stats_database(cls.profiles / "testing")

        control_port = free_port()
        cls.control = start(
            [
                sys.executable,
                "control.py",
                "testing",
                "--port",
                str(control_port),
                "--profiles-folder",
                str(cls.profiles),
            ],
            control_port,
        )
        cls.port = free_port()
        try:
            cls.dashboard = start(
                [
                    sys.executable,
                    "dashboard.py",
                    "testing",
                    "--database",
                    str(cls.profiles / "testing" / "stats.db"),
                    "--port",
                    str(cls.port),
                    "--no-browser",
                    "--control",
                    f"http://127.0.0.1:{control_port}",
                ],
                cls.port,
            )
        except Exception:
            stop(cls.control)
            raise

    @classmethod
    def tearDownClass(cls):
        stop(cls.dashboard)
        stop(cls.control)
        cls._directory.cleanup()

    def request(self, path: str, body: dict | None = None, headers: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers or {})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def test_settings_and_about_pages(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/dashboard/settings", timeout=10) as response:
            self.assertTrue(response.url.endswith("/static/dashboard-settings.html"))
        about = self.request("/dashboard_about")
        self.assertEqual(about["profile"], "testing")
        self.assertTrue(about["control_available"])

    def test_status_through_the_dashboard(self):
        self.assertEqual(self.request("/control/status")["profile"], "testing")

    def test_save_through_the_dashboard(self):
        current = self.request("/control/file?id=profile/cheats.yml")
        result = self.request(
            "/control/file/save",
            {"id": "profile/cheats.yml", "content": "faster_pickup: true\n", "sha": current["sha"]},
            {"Content-Type": "application/json", "X-Dashboard": "1"},
        )
        self.assertTrue(result["ok"])
        self.assertEqual((self.profiles / "testing" / "cheats.yml").read_text(), "faster_pickup: true\n")

    def test_changes_from_other_sites_are_refused(self):
        # A form on another web page can send a POST with the site's login cookie, but not with a custom header
        # or a JSON content type (that needs a CORS preflight, which the dashboard never allows).
        for headers in ({"Content-Type": "application/json"}, {"Content-Type": "text/plain", "X-Dashboard": "1"}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request("/control/run_options", {"profile": "other", "mode": "Spin", "speed": "8"}, headers)
            self.assertEqual(error.exception.code, 403)
        self.assertFalse((self.profiles / "_service.env").exists())


if __name__ == "__main__":
    unittest.main()
