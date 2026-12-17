"""
Tests for the standalone dashboard's optional login (modules/web/dashboard_login.py).
These do not need a ROM.

Run with: python -m unittest tests.test_dashboard_login
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from modules.web import dashboard_login
from modules.web.dashboard_login import COOKIE_NAME, DashboardLogin


class TestDashboardLogin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.password_file = Path(self._directory.name) / "_dashboard_password"
        login = DashboardLogin(self.password_file)
        routes = web.RouteTableDef()
        login.add_routes(routes)

        async def ok(request):
            return web.json_response({"ok": True})

        app = web.Application(middlewares=[login.middleware()])
        app.add_routes(routes)
        for path in (
            "/dashboard_data",
            "/static/dashboard.html",
            "/dashboard/settings",
            "/static/dashboard-common.css",
            "/static/dashboard-icon.svg",
        ):
            app.router.add_get(path, ok)
        app.router.add_post("/control/file/save", ok)
        patch = mock.patch.object(dashboard_login, "WRONG_PASSWORD_DELAY_SECONDS", 0)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_without_a_password_file_everything_is_open(self):
        self.assertEqual((await self.client.get("/dashboard_data")).status, 200)
        self.password_file.write_text("\n")  # empty: still off
        self.assertEqual((await self.client.get("/dashboard_data")).status, 200)

    async def test_with_a_password_file_a_login_is_needed(self):
        self.password_file.write_text("secret\n")
        response = await self.client.get("/dashboard/settings", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertTrue(response.headers["Location"].startswith("/dashboard_login?next="))
        self.assertEqual((await self.client.get("/dashboard_data")).status, 401)
        self.assertEqual((await self.client.post("/control/file/save", json={})).status, 401)
        # The login page, its stylesheet and its icon are open.
        self.assertEqual((await self.client.get("/dashboard_login")).status, 200)
        self.assertEqual((await self.client.get("/static/dashboard-common.css")).status, 200)
        self.assertEqual((await self.client.get("/static/dashboard-icon.svg")).status, 200)

        response = await self.client.post(
            "/dashboard_login", data={"password": "wrong", "next": "/dashboard/settings"}, allow_redirects=False
        )
        self.assertEqual(response.status, 403)
        self.assertEqual((await self.client.get("/dashboard_data")).status, 401)

        response = await self.client.post(
            "/dashboard_login", data={"password": "secret", "next": "/dashboard/settings"}, allow_redirects=False
        )
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/dashboard/settings")
        self.assertNotIn("secret", response.cookies[COOKIE_NAME].value)
        self.assertEqual((await self.client.get("/dashboard_data")).status, 200)

        # A new password logs everyone out.
        self.password_file.write_text("another secret\n")
        import os

        os.utime(self.password_file, (1, 1))
        self.assertEqual((await self.client.get("/dashboard_data")).status, 401)

    async def test_login_only_sends_to_pages_of_this_server(self):
        self.password_file.write_text("secret")
        for target in ("https://evil.example/", "//evil.example/", "/\\evil.example", "evil"):
            response = await self.client.post(
                "/dashboard_login", data={"password": "secret", "next": target}, allow_redirects=False
            )
            self.assertEqual(response.headers["Location"], "/dashboard", target)


if __name__ == "__main__":
    unittest.main()
