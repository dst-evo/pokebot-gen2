"""
Tests for the dashboard's Play page backend: the video stream (modules/web/live_view.py) and how
dashboard.py passes calls on to the bot's HTTP API. These do not need a ROM.

Run with: python -m unittest tests.test_play
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from modules.web import live_view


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
            self.assertEqual(response.headers["Content-Type"], "multipart/x-mixed-replace; boundary=frame")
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
        # public-branch: remove-start


class TestPlayRoles(unittest.IsolatedAsyncioTestCase):
    async def start(self, play_roles):
        import dashboard

        async def ok(request):
            return web.json_response({"ok": True})

        async def access(request):
            return web.json_response({"play": dashboard.play_allowed(request, play_roles)})

        app = web.Application(middlewares=[dashboard.play_guard(play_roles)])
        for path in (
            "/dashboard/play",
            "/play/settings",
            "/play/stream",
            "/dashboard_data",
            "/static/dashboard-play.html",
            "/static/dashboard.html",
        ):
            app.router.add_get(path, ok)
        app.router.add_route("*", "/bot/{tail:.*}", ok)
        app.router.add_get("/dashboard_access", access)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    PLAY = [
        "/dashboard/play",
        "/play/settings",
        "/play/stream",
        "/static/dashboard-play.html",
        "/static/./dashboard-play.html",
        "/bot/input",
        "/bot/./input",
        "/play/../play/stream",
    ]

    async def test_players_and_admins_may_play(self):
        client = await self.start({"pokebot_play", "admin"})
        for roles in ("pk2db,pokebot_play", "admin"):
            for path in self.PLAY:
                response = await client.get(path, headers={"X-Portal-Roles": roles})
                self.assertEqual(response.status, 200, (roles, path))
            access = await (await client.get("/dashboard_access", headers={"X-Portal-Roles": roles})).json()
            self.assertEqual(access, {"play": True})

    async def test_others_may_not_play(self):
        client = await self.start({"pokebot_play", "admin"})
        for headers in ({"X-Portal-Roles": "pk2db"}, {"X-Portal-Roles": "pk2db,pokebot_player"}, {}):
            for path in self.PLAY:
                response = await client.get(path, headers=headers)
                self.assertEqual(response.status, 403, (headers, path))
            response = await client.post("/bot/input", json={"buttons": ["A"]}, headers={**headers, "X-Dashboard": "1"})
            self.assertEqual(response.status, 403)
            access = await (await client.get("/dashboard_access", headers=headers)).json()
            self.assertEqual(access, {"play": False})
            # the rest of the dashboard stays open
            for path in ("/dashboard_data", "/static/dashboard.html", "/bot/emulator"):
                self.assertEqual((await client.get(path, headers=headers)).status, 200, path)

    async def test_without_play_roles_everyone_may_play(self):
        client = await self.start(None)
        for path in self.PLAY:
            self.assertEqual((await client.get(path)).status, 200, path)
        # public-branch: remove-end


if __name__ == "__main__":
    unittest.main()
