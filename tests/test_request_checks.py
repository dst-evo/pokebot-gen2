"""
Tests for the checks against other web pages using the bot's API or the dashboard
(modules/web/request_checks.py). These do not need a ROM.

Run with: python -m unittest tests.test_request_checks
"""

import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from modules.web.request_checks import default_host_names, host_allowed, host_check


class TestHostAllowed(unittest.TestCase):
    def test_ip_addresses_and_known_names(self):
        names = {"localhost", "pokebot.example.org"}
        for host in (
            "127.0.0.1",
            "127.0.0.1:8889",
            "192.168.1.20:8889",
            "[::1]:8889",
            "::1",
            "localhost:8889",
            "LOCALHOST",
            "pokebot.example.org",
            "pokebot.example.org.:443",
            "app.localhost",
            None,
        ):
            self.assertTrue(host_allowed(host, names), host)

    def test_other_names_are_refused(self):
        for host in ("evil.example", "evil.example:8889", "127.0.0.1.evil.example", "localhost.evil.example"):
            self.assertFalse(host_allowed(host, {"localhost"}), host)

    def test_this_machines_name_is_allowed(self):
        self.assertIn("localhost", default_host_names())


class TestHostCheckMiddleware(unittest.IsolatedAsyncioTestCase):
    async def test_refused_with_421(self):
        async def ok(request):
            return web.Response(text="ok")

        app = web.Application(middlewares=[host_check({"localhost", "dashboard.example.org"})])
        app.router.add_get("/", ok)
        async with TestClient(TestServer(app)) as client:
            self.assertEqual((await client.get("/", headers={"Host": "evil.example"})).status, 421)
            self.assertEqual((await client.get("/", headers={"Host": "dashboard.example.org"})).status, 200)
            self.assertEqual((await client.get("/")).status, 200)


if __name__ == "__main__":
    unittest.main()
