"""
Tests for the standalone dashboard's optional login (modules/web/dashboard_login.py).
These do not need a ROM.

Run with: python -m unittest tests.test_dashboard_login
"""

import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

from modules.web import dashboard_login
from modules.web.dashboard_login import COOKIE_NAME, DashboardLogin
from modules.web.login_guard import client_address, parse_networks


class TestDashboardLogin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.password_file = Path(self._directory.name) / "_dashboard_password"
        self.sessions_file = Path(self._directory.name) / "logins.json"
        self.now = 1_000_000.0
        login = self.new_login(trusted_proxies=parse_networks(["127.0.0.1"]))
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

    def new_login(self, **options):
        clock = lambda: self.now
        return DashboardLogin(
            self.password_file, sessions_file=self.sessions_file, clock=clock, monotonic_clock=clock, **options
        )

    async def log_in(self, password="secret", address="10.0.0.1", **headers):
        response = await self.client.post(
            "/dashboard_login",
            data={"password": password},
            headers={"X-Forwarded-For": address, **headers},
            allow_redirects=False,
        )
        return response.status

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
        os.utime(self.password_file, (1, 1))
        self.assertEqual((await self.client.get("/dashboard_data")).status, 401)

    async def test_login_only_sends_to_pages_of_this_server(self):
        self.password_file.write_text("secret")
        for target in ("https://evil.example/", "//evil.example/", "/\\evil.example", "evil"):
            response = await self.client.post(
                "/dashboard_login", data={"password": "secret", "next": target}, allow_redirects=False
            )
            self.assertEqual(response.headers["Location"], "/dashboard", target)

    async def test_a_login_ends_on_the_server(self):
        self.password_file.write_text("secret")
        self.assertEqual(302, await self.log_in())
        cookie = self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))[COOKIE_NAME].value

        async def status():
            self.client.session.cookie_jar.clear()
            return (await self.client.get("/dashboard_data", cookies={COOKIE_NAME: cookie})).status

        self.assertEqual(200, await status())
        self.now += 7 * 24 * 3600 - 1
        self.assertEqual(200, await status())
        self.now += 1
        self.assertEqual(401, await status())

    async def test_logging_out_ends_only_this_login(self):
        self.password_file.write_text("secret")
        cookies = []
        for _ in range(2):
            self.client.session.cookie_jar.clear()
            await self.log_in()
            cookies.append(self.client.session.cookie_jar.filter_cookies(self.client.make_url("/"))[COOKIE_NAME].value)
        self.assertEqual(200, (await self.client.post("/dashboard_logout")).status)
        self.assertEqual(401, (await self.client.get("/dashboard_data")).status)
        for cookie, expected in zip(cookies, (200, 401)):
            response = await self.client.get("/dashboard_data", cookies={COOKIE_NAME: cookie})
            self.assertEqual(expected, response.status)
            # Also after the dashboard was restarted.
            request = make_mocked_request("GET", "/", headers={"Cookie": f"{COOKIE_NAME}={cookie}"})
            self.assertEqual(expected == 200, self.new_login().is_logged_in(request))
            self.assertNotIn(cookie, self.sessions_file.read_text())
        if os.name == "posix":
            self.assertEqual(0o600, self.sessions_file.stat().st_mode & 0o777)

    async def test_wrong_passwords_at_the_same_time_lead_to_a_pause(self):
        self.password_file.write_text("secret")
        with mock.patch.object(dashboard_login, "WRONG_PASSWORD_DELAY_SECONDS", 0.2):
            results = await asyncio.gather(*(self.log_in("wrong") for _ in range(20)))
        self.assertEqual((5, 15), (results.count(403), results.count(429)))
        # Not even the right password is looked at now, but others can log in.
        self.assertEqual(429, await self.log_in())
        self.assertEqual(302, await self.log_in(address="10.0.0.2"))
        self.now += 30
        self.assertEqual(302, await self.log_in())
        # That cleared the count.
        self.assertEqual([403] * 5, [await self.log_in("wrong") for _ in range(5)])

    async def test_other_web_pages_can_not_lock_the_user_out(self):
        self.password_file.write_text("secret")
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://evil.example"}, {"Origin": "null"}):
            for _ in range(6):
                self.assertEqual(403, await self.log_in("wrong", **headers))
        host = f"{self.client.host}:{self.client.port}"
        self.assertEqual(302, await self.log_in(Origin=f"http://{host}"))
        self.assertEqual(302, await self.log_in(**{"Sec-Fetch-Site": "same-origin", "Origin": "https://pi.home"}))
        self.assertEqual(302, await self.log_in(**{"X-Forwarded-Host": "pi.home", "Origin": "http://pi.home:251"}))

    async def test_the_pause_grows_and_is_forgotten_after_a_while(self):
        self.password_file.write_text("secret")
        for _ in range(4):
            await self.log_in("wrong")
        for pause in (30, 60, 120, 240):
            self.assertEqual(403, await self.log_in("wrong"))
            self.now += pause - 1
            self.assertEqual(429, await self.log_in("wrong"))
            self.now += 1
        self.now += 15 * 60
        self.assertEqual([403] * 5, [await self.log_in("wrong") for _ in range(5)])

    async def test_many_addresses_are_limited_together_but_logins_go_on(self):
        self.password_file.write_text("secret")
        await self.log_in()
        for number in range(50):
            self.assertEqual(403, await self.log_in("wrong", address=f"10.0.1.{number}"))
        self.assertEqual(429, await self.log_in("wrong", address="10.0.2.1"))
        self.assertEqual(200, (await self.client.get("/dashboard_data")).status)
        self.now += 30
        self.assertEqual(302, await self.log_in(address="10.0.2.1"))

    async def test_the_cookie_is_kept_from_scripts_and_other_sites(self):
        self.password_file.write_text("secret")
        for protocol, secure in (("http", ""), ("https", True)):
            response = await self.client.post(
                "/dashboard_login",
                data={"password": "secret"},
                headers={"X-Forwarded-Proto": protocol},
                allow_redirects=False,
            )
            cookie = response.cookies[COOKIE_NAME]
            self.assertEqual(
                (True, "Strict", secure, "604800"),
                (cookie["httponly"], cookie["samesite"], cookie["secure"], cookie["max-age"]),
            )

    async def test_a_password_that_can_not_be_read_lets_nobody_in(self):
        self.password_file.write_bytes(b"\xff\xfe\x00")
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(401, (await self.client.get("/dashboard_data")).status)
            self.assertEqual(403, await self.log_in(""))
        self.assertEqual(1, errors.getvalue().count("can't be read"))

    async def test_a_damaged_sessions_file_only_logs_out(self):
        self.password_file.write_text("secret")
        for content in ("", "[]", '{"a": 1}', '{"a": ["x", "y"]}'):
            self.sessions_file.write_text(content)
            self.assertFalse(self.new_login().is_logged_in(make_mocked_request("GET", "/")))


class TestClientAddress(unittest.TestCase):
    def address(self, remote, forwarded=None, trusted=("127.0.0.1", "10.0.0.0/8")):
        headers = {"X-Forwarded-For": forwarded} if forwarded else {}
        request = make_mocked_request("GET", "/", headers=headers).clone(remote=remote)
        return client_address(request, parse_networks(trusted))

    def test_the_header_only_counts_from_a_trusted_proxy(self):
        self.assertEqual("192.168.1.5", self.address("192.168.1.5", "1.2.3.4"))
        self.assertEqual("1.2.3.4", self.address("127.0.0.1", "1.2.3.4"))
        self.assertEqual("127.0.0.1", self.address("127.0.0.1", "1.2.3.4", trusted=()))

    def test_the_first_untrusted_address_from_the_end_counts(self):
        # The visitor made up the first one.
        self.assertEqual("1.2.3.4", self.address("127.0.0.1", "9.9.9.9, 1.2.3.4, 10.0.0.7"))
        self.assertEqual("10.0.0.7", self.address("127.0.0.1", "nonsense, 10.0.0.7"))

    def test_a_home_network_with_ipv6_is_one_client(self):
        self.assertEqual("2001:db8:1:2::/64", self.address("2001:db8:1:2:3:4:5:6"))


if __name__ == "__main__":
    unittest.main()
