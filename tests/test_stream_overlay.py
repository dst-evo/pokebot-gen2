"""Game Boy stream overlay. Uses fixture data and needs no emulator or running bot."""

import shutil
import subprocess
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]


class TestStreamOverlay(unittest.IsolatedAsyncioTestCase):
    async def test_browser_source_loads_without_a_personal_config(self):
        from modules.web.http import http_server

        async with TestClient(TestServer(http_server("127.0.0.1", 0).app)) as client:
            page = await client.get("/stream-overlay")
            self.assertEqual(page.status, 200)
            self.assertIn('src="./overlay.js"', await page.text())
            for name in ("overlay.css", "overlay.js", "config.js", "adapter.js", "connection.js"):
                resource = await client.get("/static/stream-overlay/" + name)
                self.assertEqual(resource.status, 200, name)
                self.assertTrue(await resource.read(), name)

    @unittest.skipUnless(shutil.which("node"), "Install Node.js to exercise the browser adapter")
    def test_game_boy_adapter(self):
        version = subprocess.check_output(["node", "--version"], text=True)
        if int(version.lstrip("v").split(".")[0]) < 22:
            self.skipTest("The overlay tests use Node.js 22 or newer")
        result = subprocess.run(
            ["node", "--test", "tests/stream_overlay.test.mjs"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
