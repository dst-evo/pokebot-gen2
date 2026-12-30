"""
Tests for the dashboard's Play page backend: the video stream (modules/web/live_view.py) and how
dashboard.py passes calls on to the bot's HTTP API. These do not need a ROM.

Run with: python -m unittest tests.test_play
"""

import os
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from modules.web import live_view

# What the bot's API asks of every change (see modules/web/request_checks.py).
BOT_HEADERS = {"X-Pokebot": "1"}


ROM = b"the ROM"
# The start of a Game Boy state: its version and the checksum of the ROM.
STATE = b"\x03\x00\x40\x00" + zlib.crc32(ROM).to_bytes(4, "little") + b"the state"


def png_state(state: bytes, save: bytes | None = None) -> bytes:
    """A minimal PNG with mGBA's `gbAs` chunk and the bot's own `gbSv` chunk, like the bot's `.ss1` files."""
    content = b"\x89PNG\r\n\x1a\n"
    for kind, data in ((b"gbAs", state), (b"gbSv", save)):
        if data is not None:
            chunk = zlib.compress(data)
            content += len(chunk).to_bytes(4, "big") + kind + chunk + b"\0\0\0\0"
    return content


class FakeEmulator:
    def __init__(self):
        self.colour = (0, 0, 0)

    def get_screenshot(self):
        return Image.new("RGB", (160, 144), self.colour)


class TestLiveViewWriter(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        patch = mock.patch.object(live_view, "live_view_directory", lambda _: Path(self._directory.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self._directory.cleanup)
        self.writer = live_view.LiveViewWriter("test", 30)
        (Path(self._directory.name) / "viewer").touch()
        self.frame = Path(self._directory.name) / "frame.png"

    def write(self, emulator):
        self.writer._next_check = 0
        self.writer.on_frame(emulator)

    def test_unchanged_screen_is_not_written_again(self):
        emulator = FakeEmulator()
        self.write(emulator)
        first = self.frame.stat().st_mtime_ns
        os.utime(self.frame, ns=(first - 10**9, first - 10**9))
        self.write(emulator)
        self.assertEqual(self.frame.stat().st_mtime_ns, first - 10**9)

        emulator.colour = (255, 0, 0)
        self.write(emulator)
        self.assertGreater(self.frame.stat().st_mtime_ns, first - 10**9)

    def test_unchanged_screen_is_refreshed_now_and_then(self):
        emulator = FakeEmulator()
        self.write(emulator)
        old = self.frame.stat().st_mtime_ns - 10**10
        os.utime(self.frame, ns=(old, old))
        self.writer._last_write -= live_view.UNCHANGED_REFRESH_SECONDS + 1
        self.write(emulator)
        self.assertGreater(self.frame.stat().st_mtime_ns, old)


class TestLiveViewStream(unittest.IsolatedAsyncioTestCase):
    async def test_only_changed_frames_are_sent(self):
        frames = [(b"one", 0.0), (b"one", 0.0), (b"two", 0.0), None, (b"two", 0.0)]

        class Reader:
            def get_frame(self):
                return frames.pop(0) if frames else (b"two", 0.0)

        async def stream(request):
            return await live_view.live_view_stream(request, Reader(), 30)

        app = web.Application()
        app.router.add_get("/stream", stream)
        async with TestClient(TestServer(app)) as client:
            response = await client.get("/stream")
            # Not `multipart/...`: Safari (and every browser on an iPhone) cancels a `fetch()` of that type.
            self.assertEqual(response.headers["Content-Type"], "application/octet-stream")
            received = b""
            deadline = time.monotonic() + 2
            while received.count(b"image/png") < 2 and time.monotonic() < deadline:
                received += await response.content.readany()
            response.close()
        self.assertEqual(received.count(b"Content-Type: image/png"), 2)
        self.assertIn(b"Content-Length: 3\r\nX-Frame-Age: 0.00\r\n\r\none\r\n", received)
        self.assertIn(b"\r\n\r\ntwo\r\n", received)


class TestBotForwarding(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import dashboard

        self.received = []
        bot = web.Application()

        async def emulator(request):
            if request.method == "POST":
                self.received.append(("emulator", await request.json()))
            return web.json_response({"bot_mode": "Manual", "emulation_speed": 1})

        async def input_(request):
            self.received.append(("input", await request.json()))
            return web.Response(status=204)

        async def memory(request):
            return web.Response(text="should never be reached")

        async def load(request):
            self.received.append(("save_states/load", await request.json()))
            return web.json_response({"loaded": {}})

        async def preview(request):
            return web.Response(body=f"preview {request.query['name']}".encode(), content_type="image/png")

        bot.router.add_post("/save_states/load", load)
        bot.router.add_get("/save_states/preview", preview)
        bot.router.add_route("*", "/emulator", emulator)
        bot.router.add_post("/input", input_)
        bot.router.add_get("/memory", memory)
        self.bot_server = TestServer(bot)
        await self.bot_server.start_server()

        forwarder = dashboard.Forwarder(
            f"http://127.0.0.1:{self.bot_server.port}", "bot's HTTP API", dashboard.BOT_API_GET, dashboard.BOT_API_POST
        )
        app = web.Application()
        app.router.add_route("*", "/bot/{tail:.*}", forwarder.forward)
        app.on_cleanup.append(lambda _: forwarder.close())
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.headers = {"X-Dashboard": "1"}

    async def asyncTearDown(self):
        await self.client.close()
        await self.bot_server.close()

    async def test_reading_is_passed_on(self):
        response = await self.client.get("/bot/emulator")
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["bot_mode"], "Manual")

    async def test_input_is_passed_on(self):
        response = await self.client.post("/bot/input", json=["A", "Up"], headers=self.headers)
        self.assertEqual(response.status, 204)
        self.assertEqual(self.received, [("input", ["A", "Up"])])

    async def test_save_states_are_passed_on(self):
        response = await self.client.post("/bot/save_states/load", json={"name": "a.ss1"}, headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.received, [("save_states/load", {"name": "a.ss1"})])
        response = await self.client.get("/bot/save_states/preview", params={"name": "a.ss1"})
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.read(), b"preview a.ss1")

    async def test_other_calls_are_refused(self):
        response = await self.client.get("/bot/memory")
        self.assertEqual(response.status, 403)
        response = await self.client.post("/bot/rtc", json={}, headers=self.headers)
        self.assertEqual(response.status, 403)

    async def test_changes_from_other_sites_are_refused(self):
        response = await self.client.post("/bot/input", json=["A"])
        self.assertEqual(response.status, 403)
        response = await self.client.post("/bot/emulator", data="bot_mode=Manual", headers=self.headers)
        self.assertEqual(response.status, 403)
        self.assertEqual(self.received, [])

    async def test_unreachable_bot(self):
        await self.bot_server.close()
        response = await self.client.get("/bot/emulator")
        self.assertEqual(response.status, 502)
        self.assertIn("not reachable", (await response.json())["error"])

    async def test_dot_segments_are_refused(self):
        # Called directly, so no client-side URL normalisation gets in the way. Without an allow-list
        # (like the control helper's forwarder), `../file/save` would otherwise reach `/file/save`.
        import dashboard
        from aiohttp.test_utils import make_mocked_request

        forwarder = dashboard.Forwarder("http://127.0.0.1:1", "control helper")
        try:
            for tail in ("../file/save", "a/../b", "./status", "a//b", "/etc", "a\\b"):
                with self.subTest(tail=tail):
                    request = make_mocked_request("POST", "/control/x", match_info={"tail": tail})
                    self.assertEqual((await forwarder.forward(request)).status, 400)
        finally:
            await forwarder.close()

    def test_is_plain_path(self):
        import dashboard

        cases = [("status", True), ("settings/http", True), ("profiles/", True)]
        cases += [(tail, False) for tail in ("../file/save", "a/../b", "./status", "a//b", "/etc", "a\\b")]
        for tail, expected in cases:
            with self.subTest(tail=tail):
                self.assertEqual(dashboard.is_plain_path(tail), expected)


class TestBotConnection(unittest.IsolatedAsyncioTestCase):
    """The dashboard follows the profile's `http.yml`, and only talks to the bot of its own profile."""

    async def asyncSetUp(self):
        import dashboard

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profiles = Path(folder.name) / "profiles"
        (self.profiles / "red").mkdir(parents=True)
        (self.profiles / "red" / "metadata.yml").write_text(
            "version: 1\nrom:\n  file_name: a.gb\n  game_code: RED\n  revision: 0\n  language: E\n"
        )
        patcher = mock.patch.object(dashboard, "get_base_path", return_value=Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.received = []
        self.dashboard = dashboard

    async def start_bot(self, name: str, profile: str) -> TestServer:
        bot = web.Application()

        bot["profile"] = profile

        async def about(request):
            return web.json_response({"profile": bot["profile"]})

        async def emulator(request):
            self.received.append((name, request.method))
            self.expected_profile = request.headers.get("X-Pokebot-Profile")
            return web.json_response({"bot": name})

        bot.router.add_get("/dashboard_about", about)
        bot.router.add_route("*", "/emulator", emulator)
        server = TestServer(bot)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        return server

    async def start_dashboard(self, fixed_address: str | None = None):
        connection = self.dashboard.BotConnection("red", fixed_address)
        app = web.Application()
        app.router.add_route("*", "/bot/{tail:.*}", connection.forward)
        app.on_cleanup.append(lambda _: connection.close())
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return connection, client

    def configure(self, port: int, enable: bool = True):
        (self.profiles / "red" / "http.yml").write_text(
            f"http_server:\n  enable: {str(enable).lower()}\n  ip: 127.0.0.1\n  port: {port}\n"
        )

    async def command(self, client) -> int:
        response = await client.post("/bot/emulator", json={}, headers={"X-Dashboard": "1"})
        return response.status

    async def test_changed_port_is_followed_and_the_old_connection_closed(self):
        old, new = await self.start_bot("old", "red"), await self.start_bot("new", "red")
        self.configure(old.port)
        connection, client = await self.start_dashboard()
        self.assertEqual(await self.command(client), 200)
        obsolete = connection._forwarder

        self.configure(new.port)
        self.assertEqual(await self.command(client), 200)
        self.assertEqual(self.received, [("old", "POST"), ("new", "POST")])
        self.assertTrue(obsolete._session.closed)

    async def test_disabling_and_enabling_again(self):
        bot = await self.start_bot("bot", "red")
        self.configure(bot.port)
        connection, client = await self.start_dashboard()
        self.assertTrue(await connection.is_available())
        self.configure(bot.port, enable=False)
        self.assertFalse(await connection.is_available())
        self.assertEqual(await self.command(client), 503)
        self.assertEqual(self.received, [])
        self.configure(bot.port)
        self.assertTrue(await connection.is_available())
        self.assertEqual(await self.command(client), 200)

    async def test_no_command_reaches_the_bot_of_another_profile(self):
        previous = await self.start_bot("previous", "blue")
        self.configure(previous.port)
        _, client = await self.start_dashboard()
        self.assertEqual(await self.command(client), 502)
        self.assertEqual(self.received, [])

    async def test_a_command_right_after_the_bot_was_replaced_is_refused(self):
        bot = await self.start_bot("bot", "red")
        self.configure(bot.port)
        _, client = await self.start_dashboard()
        self.assertEqual(await self.command(client), 200)
        self.assertEqual(self.expected_profile, "red")
        bot.app["profile"] = "gold"
        self.assertEqual(await self.command(client), 502)
        self.assertEqual((await client.get("/bot/emulator")).status, 502)
        self.assertEqual(self.received, [("bot", "POST")])

    async def test_other_calls_stay_refused(self):
        bot = await self.start_bot("bot", "red")
        self.configure(bot.port)
        _, client = await self.start_dashboard()
        self.assertEqual((await client.get("/bot/memory")).status, 403)
        self.assertEqual((await client.get("/bot/dashboard_about")).status, 403)
        self.assertEqual((await client.post("/bot/emulator", json={})).status, 403)

    async def test_an_explicit_address_wins(self):
        explicit, configured = await self.start_bot("explicit", "blue"), await self.start_bot("configured", "red")
        self.configure(configured.port)
        _, client = await self.start_dashboard(f"http://127.0.0.1:{explicit.port}")
        self.assertEqual(await self.command(client), 200)
        self.configure(configured.port, enable=False)
        self.assertEqual(await self.command(client), 200)
        self.assertEqual({name for name, _ in self.received}, {"explicit"})

    async def test_stopped_bot_is_reported(self):
        self.configure(1)
        _, client = await self.start_dashboard()
        response = await client.get("/bot/emulator")
        self.assertEqual(response.status, 502)
        self.assertIn("not reachable", (await response.json())["error"])


class TestSaveStates(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.profile = Path(self._directory.name)
        self.states = self.profile / "states"
        self.states.mkdir()

    def write(self, name, age):
        file = self.states / name
        file.write_bytes(b"\x89PNG state " + name.encode())
        moment = time.time() - age
        os.utime(file, (moment, moment))
        return file

    def test_no_states(self):
        from modules.web.save_states import latest_save_states

        self.assertEqual(latest_save_states(self.profile), {"latest": None, "latest_shiny": None})
        self.states.rmdir()
        self.assertEqual(latest_save_states(self.profile), {"latest": None, "latest_shiny": None})

    def test_latest_and_latest_shiny(self):
        from modules.web.save_states import latest_save_states

        self.write("2026-12-01_10-00-00_Shiny_Wooper.ss1", 500)
        self.write("2026-12-02_10-00-00_Shiny_Mr._Mime.ss1", 400)
        self.write("2026-12-03_10-00-00_ShinyOnBlockList_Rattata.ss1", 300)
        self.write("2026-12-04_10-00-00.ss1", 200)
        self.write("2026-12-05_10-00-00_Manual.ss1", 100)
        (self.states / "notes.txt").write_text("not a state")
        result = latest_save_states(self.profile)
        self.assertEqual(result["latest"]["name"], "2026-12-05_10-00-00_Manual.ss1")
        self.assertEqual(result["latest"]["label"], "Manual")
        self.assertIsNone(result["latest"]["shiny_species"])
        self.assertEqual(result["latest_shiny"]["name"], "2026-12-02_10-00-00_Shiny_Mr._Mime.ss1")
        self.assertEqual(result["latest_shiny"]["label"], "Shiny Mr. Mime")
        self.write("2026-12-06_10-00-00.ss1", 50)
        self.assertEqual(latest_save_states(self.profile)["latest"]["label"], "Made when the bot stopped")

    def test_only_files_in_states_are_found(self):
        from modules.web.save_states import find_save_state

        file = self.write("2026-12-04_10-00-00.ss1", 0)
        (self.profile / "current_state.ss1").write_bytes(b"x")
        self.assertEqual(find_save_state(self.profile, file.name), file)
        for name in ("../current_state.ss1", "current_state.ss1", "/etc/passwd", "..", ".ss1", "missing.ss1", None, 5):
            self.assertIsNone(find_save_state(self.profile, name), name)


class TestBotSaveStateApi(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.context import context
        from modules.web import http

        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        profile = Path(self._directory.name)
        (profile / "states").mkdir()
        self.state = profile / "states" / "2026-12-01_10-00-00_Shiny_Wooper.ss1"
        self.state.write_bytes(png_state(STATE, b"the save"))
        rom = mock.Mock(file=profile / "rom.gbc")
        rom.file.write_bytes(ROM)
        self.calls = []
        self.refuse_load = False

        test = self

        class Emulator:
            def reset_held_buttons(self):
                test.calls.append("release")

            def create_save_state(self, suffix=""):
                test.calls.append(("save", suffix))

            def load_position(self, position):
                from modules.save_state_file import SaveStateError

                if test.refuse_load:
                    raise SaveStateError("mGBA could not load this save state.")
                test.calls.append(("load", position.state, position.save))

            def store_current_state(self):
                test.calls.append("store")

        async def run_now(callback):
            return callback()

        for patch in (
            mock.patch.object(context, "profile", mock.Mock(path=profile, rom=rom), create=True),
            mock.patch.object(context, "emulator", Emulator(), create=True),
            mock.patch.object(context, "_current_bot_mode", "Soft Resets"),
            mock.patch.object(type(context), "emulation_speed", mock.PropertyMock()),
            mock.patch.object(context, "_update_gui", lambda: None),
            mock.patch.object(context, "controller_stack", []),
            mock.patch.object(context, "bot_listeners", []),
            mock.patch("modules.modes.get_bot_listeners", return_value=["fresh"]),
            mock.patch.object(http, "_run_via_work_queue", run_now),
            mock.patch.object(context, "hand_back_to", None),
            mock.patch.object(context, "stopped", None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = http.http_server("127.0.0.1", 0).app

    async def asyncSetUp(self):
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_list_and_preview(self):
        result = await (await self.client.get("/save_states")).json()
        self.assertEqual(result["latest_shiny"]["name"], self.state.name)
        response = await self.client.get("/save_states/preview", params={"name": self.state.name})
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.read(), png_state(STATE, b"the save"))
        response = await self.client.get("/save_states/preview", params={"name": "../x.ss1"})
        self.assertEqual(response.status, 404)

    async def test_load_saves_first_and_switches_to_manual(self):
        from modules.context import context

        response = await self.client.post("/save_states/load", json={"name": self.state.name}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["loaded"]["label"], "Shiny Wooper")
        self.assertEqual(context.bot_mode, "Manual")
        saves = [call for call in self.calls if call != "release"]
        # The emulator gets the state itself, not the PNG around it: mGBA can only read PNG save
        # states if it was built with libpng, and the Raspberry Pi build is not.
        self.assertEqual(saves, [("save", "BeforeLoad"), ("load", STATE, b"the save"), "store"])
        self.assertEqual(context.bot_listeners, ["fresh"])
        self.assertTrue(self.state.exists())

    async def test_a_file_without_a_state_is_not_loaded(self):
        from modules.context import context

        self.state.write_bytes(b"\x89PNG\r\n\x1a\n but no state")
        response = await self.client.post("/save_states/load", json={"name": self.state.name}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 422)
        self.assertIn("no save state", await response.text())
        self.assertEqual(self.calls, [])
        self.assertEqual(context.bot_mode, "Soft Resets")

    async def test_a_state_the_emulator_refuses_leaves_the_bot_as_it_was(self):
        from modules.context import context

        self.refuse_load = True
        response = await self.client.post("/save_states/load", json={"name": self.state.name}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 422)
        self.assertIn("could not load", await response.text())
        # Only the backup of the current position was made.
        self.assertEqual(self.calls, [("save", "BeforeLoad")])
        self.assertEqual(context.bot_mode, "Soft Resets")
        self.assertIsNone(context.hand_back_to)

    async def test_a_state_without_its_save_needs_a_yes(self):
        self.state.write_bytes(png_state(STATE))
        listed = await (await self.client.get("/save_states")).json()
        self.assertFalse(listed["latest"]["has_save"])
        body = {"name": self.state.name}
        response = await self.client.post("/save_states/load", json=body, headers=BOT_HEADERS)
        self.assertEqual(response.status, 428)
        self.assertIn("PC boxes", await response.text())
        self.assertEqual(self.calls, [])
        response = await self.client.post("/save_states/load", json=body | {"without_save": True}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 200)
        self.assertIn(("load", STATE, b""), self.calls)

    async def test_a_state_from_another_rom_is_refused(self):
        self.state.write_bytes(png_state(STATE[:4] + b"\0\0\0\0" + STATE[8:], b"the save"))
        response = await self.client.post("/save_states/load", json={"name": self.state.name}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 422)
        self.assertIn("another ROM", await response.text())
        self.assertEqual(self.calls, [])

    async def test_load_refuses_unknown_names(self):
        response = await self.client.post("/save_states/load", json={"name": "../../stats.db"}, headers=BOT_HEADERS)
        self.assertEqual(response.status, 404)
        self.assertEqual(self.calls, [])


class BotApiTestCase(unittest.IsolatedAsyncioTestCase):
    """The bot's own HTTP server, with a fake emulator, running callbacks right away."""

    def setUp(self):
        from modules.context import context
        from modules.web import http

        speed = {"value": 8}
        emulator = mock.Mock()
        emulator.get_throttle = lambda: speed["value"] != 0
        emulator.get_speed_factor = lambda: speed["value"]
        emulator.set_throttle = lambda on: speed.update(value=speed["value"] if on else 0)
        emulator.set_speed_factor = lambda factor: speed.update(value=factor)
        emulator.get_frame_count.return_value = 0
        emulator.get_current_fps.return_value = 0
        emulator.get_current_time_spent_in_bot_fraction.return_value = 0
        emulator.get_video_enabled.return_value = True
        emulator.get_audio_enabled.return_value = False

        rom = mock.Mock(is_gen1=False, game_title="PM_CRYSTAL", game_name="Crystal", language="E", revision=0)

        async def run_now(callback):
            return callback()

        for patch in (
            mock.patch.object(context, "profile", mock.Mock(path=Path("testing"), rom=rom), create=True),
            mock.patch.object(context, "emulator", emulator, create=True),
            mock.patch.object(context, "_current_bot_mode", "Spin"),
            mock.patch.object(context, "_update_gui", lambda: None),
            mock.patch.object(http, "_run_via_work_queue", run_now),
            mock.patch.object(context, "hand_back_to", None),
            mock.patch.object(context, "stopped", None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = http.http_server("127.0.0.1", 0).app

    async def asyncSetUp(self):
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, body):
        return await self.client.post("/emulator", json=body, headers=BOT_HEADERS)


class TestExpectedProfile(BotApiTestCase):
    async def test_the_bot_refuses_what_is_meant_for_another_profile(self):
        from modules.context import context

        mode = context.bot_mode
        for profile, status in (("gold", 409), ("Testing", 200)):
            headers = BOT_HEADERS | {"X-Pokebot-Profile": profile}
            response = await self.client.post("/emulator", json={"bot_mode": "Manual"}, headers=headers)
            self.assertEqual(response.status, status, await response.text())
            self.assertEqual(context.bot_mode, mode if status == 409 else "Manual")
        response = await self.client.get("/dashboard_about", headers={"X-Pokebot-Profile": "gold"})
        self.assertEqual("testing", (await response.json())["profile"])


class TestHandBack(BotApiTestCase):
    """The mode to hand back to is kept in the bot, so "Hand back" works from any device."""

    async def test_take_control_and_hand_back(self):
        response = await self.post({"take_control": True})
        self.assertEqual(response.status, 200)
        state = await response.json()
        self.assertEqual((state["bot_mode"], state["emulation_speed"]), ("Manual", 1))
        self.assertEqual(state["hand_back"], {"bot_mode": "Spin", "emulation_speed": 8})
        # Another device (another client) can hand back.
        response = await self.post({"hand_back": True})
        self.assertEqual(response.status, 200)
        state = await response.json()
        self.assertEqual((state["bot_mode"], state["emulation_speed"]), ("Spin", 8))
        self.assertIsNone(state["hand_back"])
        # Nothing to hand back now.
        self.assertEqual((await self.post({"hand_back": True})).status, 409)

    async def test_a_bot_that_stopped_by_itself_says_why_and_can_go_on(self):
        from modules.context import context

        context.message = "The box is full."
        context.set_manual_mode(notify=False)
        state = await (await self.client.get("/emulator")).json()
        self.assertEqual("The box is full.", state["stopped"]["reason"])
        self.assertEqual({"bot_mode": "Spin", "emulation_speed": 8}, state["hand_back"])
        state = await (await self.post({"hand_back": True})).json()
        self.assertEqual(("Spin", 8, None), (state["bot_mode"], state["emulation_speed"], state["stopped"]))

    async def test_nothing_to_hand_back_without_take_control(self):
        await self.post({"bot_mode": "Manual"})
        self.assertEqual((await self.post({"hand_back": True})).status, 409)

    async def test_changes_from_other_pages_are_refused(self):
        from modules.context import context

        # A form or a simple fetch() from another site: no JSON content type, or no custom header.
        response = await self.client.post("/emulator", data='{"bot_mode": "Manual"}', headers=BOT_HEADERS)
        self.assertEqual(response.status, 403)
        response = await self.client.post("/emulator", json={"bot_mode": "Manual"})
        self.assertEqual(response.status, 403)
        self.assertEqual(context.bot_mode, "Spin")
        # DNS rebinding: a page of its own name, pointing at 127.0.0.1.
        response = await self.client.get("/emulator", headers={"Host": "evil.example:8888"})
        self.assertEqual(response.status, 421)
        for host in ("127.0.0.1:8888", "localhost:8888", "192.168.1.20", "[::1]:8888"):
            self.assertEqual((await self.client.get("/emulator", headers={"Host": host})).status, 200, host)

    async def test_shortcuts_are_sent_alone(self):
        self.assertEqual((await self.post({"take_control": True, "bot_mode": "Spin"})).status, 422)
        self.assertEqual((await self.post({"hand_back": False})).status, 422)


class TestBotApiValidation(BotApiTestCase):
    async def test_invalid_json_is_a_bad_request(self):
        for path in ("/emulator", "/input", "/save_states/load"):
            response = await self.client.post(
                path, data="{not json", headers={**BOT_HEADERS, "Content-Type": "application/json"}
            )
            self.assertEqual(response.status, 400, path)

    async def test_a_boolean_is_not_a_speed(self):
        from modules.context import context

        for speed in (True, False, "8", 5):
            self.assertEqual((await self.post({"emulation_speed": speed})).status, 422, speed)
        self.assertEqual(context.emulation_speed, 8)
        self.assertEqual((await self.post({"emulation_speed": 1})).status, 200)
        self.assertEqual(context.emulation_speed, 1)

    async def test_no_current_map_before_the_game_has_started(self):
        from modules import gb_info

        get_map = mock.Mock(return_value={"map": "NEW_BARK_TOWN"})
        get_encounters = mock.Mock(return_value={"regular": {}})
        with (
            mock.patch.object(gb_info, "get_map_dict", get_map),
            mock.patch.object(gb_info, "get_map_encounters_dict", get_encounters),
            mock.patch("modules.memory.game_has_started", return_value=False),
        ):
            for path in ("/map", "/map_encounters"):
                response = await self.client.get(path)
                self.assertEqual(response.status, 200, path)
                self.assertIsNone(await response.json(), path)
        get_map.assert_not_called()
        get_encounters.assert_not_called()
        with (
            mock.patch.object(gb_info, "get_map_dict", get_map),
            mock.patch("modules.memory.game_has_started", return_value=True),
        ):
            self.assertEqual(await (await self.client.get("/map")).json(), {"map": "NEW_BARK_TOWN"})


if __name__ == "__main__":
    unittest.main()
