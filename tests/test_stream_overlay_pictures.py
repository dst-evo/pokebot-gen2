"""
Tests for the overlay in the bot's own stream (modules/stream_overlay.py): the pictures a real headless
Chromium takes of a page (skipped if none is installed), and starting it again after a failure.

Run with: python -m unittest tests.test_stream_overlay_pictures
"""

import functools
import http.server
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

if os.name != "posix":
    raise unittest.SkipTest("the overlay in the bot's own stream needs Linux or macOS")

from modules import stream_overlay
from modules.runtime import get_base_path
from modules.stream_overlay import (
    PAGE_COLOR,
    Browser,
    OverlayError,
    OverlayPictures,
    empty_overlay,
    find_browser,
    process_tree_memory,
    remove_abandoned_folders,
)

BROWSER = os.environ.get("POKEBOT_TEST_BROWSER") or find_browser()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *arguments):
        pass

    def do_GET(self):
        if self.path == "/static/stream-overlay/config.js":
            self.path = "/static/stream-overlay/config.dist.js"  # as the bot does without a personal one
        # The page also works without the bot's data.
        if self.path.startswith("/static/"):
            super().do_GET()
        else:
            self.send_error(404)


def wait_for(condition, seconds: float = 20) -> bool:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)
    return condition()


class TestEmptyOverlay(unittest.TestCase):
    def test_only_the_games_window_is_transparent(self):
        with Image.open(io.BytesIO(empty_overlay(1280, 720))) as picture:
            self.assertEqual((1280, 720), picture.size)
            self.assertEqual(0, picture.getpixel((639, 575))[3])
            self.assertEqual((*PAGE_COLOR, 255), picture.getpixel((640, 575)))
            self.assertEqual((*PAGE_COLOR, 255), picture.getpixel((639, 576)))


class TestImport(unittest.TestCase):
    def test_the_module_loads_without_fcntl(self):
        # Windows has none. The overlay doesn't run there, but the module must not stop anything from loading.
        script = "import sys; sys.modules['fcntl'] = None; import modules.stream_overlay"
        subprocess.run([sys.executable, "-c", script], cwd=get_base_path(), check=True, timeout=60)


class TestFindBrowser(unittest.TestCase):
    def test_the_first_installed_one_is_used(self):
        with mock.patch.object(stream_overlay.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"):
            self.assertEqual("/usr/bin/chromium", find_browser())
        with mock.patch.object(stream_overlay.shutil, "which", return_value=None):
            self.assertIsNone(find_browser())


class TestAbandonedFolders(unittest.TestCase):
    def test_only_folders_of_ended_bots_are_removed(self):
        ended = subprocess.Popen(["true"])
        ended.wait()
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(tempfile, "tempdir", directory):
            running = Path(directory) / f"pokebot-overlay-{os.getpid()}-abc"
            abandoned = Path(directory) / f"pokebot-overlay-{ended.pid}-abc"
            running.mkdir()
            abandoned.mkdir()
            remove_abandoned_folders()
            self.assertTrue(running.exists())
            self.assertFalse(abandoned.exists())


class TestFailures(unittest.TestCase):
    def test_the_browsers_own_reason_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            browser = Path(directory) / "browser"
            browser.write_text("#!/bin/sh\necho 'FATAL: No usable sandbox!' >&2\necho 'trace' >&2\nexit 1\n")
            browser.chmod(0o755)
            with self.assertRaisesRegex(OverlayError, "The browser ended. FATAL: No usable sandbox!"):
                Browser(str(browser), "http://127.0.0.1:1/", 1280, 720, threading.Event())

    def test_a_browser_that_ends_is_started_again(self):
        pictures = OverlayPictures("/bin/false", "http://127.0.0.1:1/", 1280, 720)
        self.addCleanup(pictures.stop)
        first = pictures.latest
        with (
            mock.patch.object(stream_overlay, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(stream_overlay, "console") as console,
        ):
            pictures.start()
            self.assertTrue(wait_for(lambda: console.print.call_count >= 2))
            pictures.stop()
        self.assertIn("The browser ended.", pictures.problem)
        self.assertIs(first, pictures.latest)

    def test_a_browser_that_needs_more_and_more_memory_is_replaced(self):
        browsers = []

        class GrowingBrowser:
            def __init__(self, *_):
                browsers.append(self)
                # Falls first, as it does once the page has loaded.
                self.samples = iter([(1300, 12), (1200, 11), (2100, 11), None, (2201, 11)])
                self.closed = False

            def take_picture(self):
                return b"picture %d" % len(browsers)

            def memory(self):
                return next(self.samples)

            def close(self):
                self.closed = True

        pictures = OverlayPictures("browser", "http://127.0.0.1:1/", 1280, 720)
        self.addCleanup(pictures.stop)
        with (
            mock.patch.object(stream_overlay, "Browser", GrowingBrowser),
            mock.patch.object(stream_overlay, "PICTURE_INTERVAL_SECONDS", 0.01),
            mock.patch.object(stream_overlay, "MEMORY_CHECK_SECONDS", 0.01),
            mock.patch.object(stream_overlay, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(stream_overlay, "console") as console,
        ):
            pictures.start()
            self.assertTrue(wait_for(lambda: len(browsers) >= 2 and pictures.latest != b"picture 1"))
            pictures.stop()
        self.assertTrue(browsers[0].closed)
        self.assertIn("memory has grown from 1200 to 2201 MB", console.print.call_args_list[0].args[0])
        self.assertGreaterEqual(pictures.status()["browser_restarts"], 1)

    def test_an_unexpected_error_does_not_end_the_thread(self):
        pictures = OverlayPictures("browser", "http://127.0.0.1:1/", 1280, 720)
        self.addCleanup(pictures.stop)
        with (
            mock.patch.object(stream_overlay, "Browser", side_effect=TypeError("surprise")),
            mock.patch.object(stream_overlay, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(stream_overlay, "console") as console,
        ):
            pictures.start()
            self.assertTrue(wait_for(lambda: console.print.call_count >= 2))
            pictures.stop()
        self.assertIn("TypeError: surprise", pictures.problem)


@unittest.skipUnless(Path("/proc/self/statm").exists(), "only Linux has /proc")
class TestMemory(unittest.TestCase):
    def test_all_descendants_count(self):
        script = "import subprocess, sys; print(flush=True) or subprocess.run(['sleep', '30'])"
        parent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, start_new_session=True)
        self.addCleanup(parent.stdout.close)
        self.addCleanup(parent.wait)
        self.addCleanup(os.killpg, parent.pid, signal.SIGKILL)
        parent.stdout.readline()
        self.assertTrue(wait_for(lambda: process_tree_memory(parent.pid)[1] == 2))
        self.assertGreater(process_tree_memory(parent.pid)[0], 5)

    def test_an_ended_process_has_none(self):
        ended = subprocess.Popen(["true"])
        ended.wait()
        self.assertIsNone(process_tree_memory(ended.pid))


@unittest.skipUnless(BROWSER, "Chromium is not installed")
class TestRealBrowser(unittest.TestCase):
    def setUp(self):
        handler = functools.partial(QuietHandler, directory=get_base_path() / "modules" / "web")
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/"

    def test_the_overlay_page_leaves_the_game_visible(self):
        pictures = OverlayPictures(BROWSER, self.base + "static/stream-overlay/index.html", 1920, 1080)
        self.addCleanup(pictures.stop)
        pictures.start()
        self.assertTrue(wait_for(lambda: not pictures.problem), pictures.problem)
        first = pictures.latest
        self.assertTrue(wait_for(lambda: pictures.latest is not first), "there is no second picture")
        with Image.open(io.BytesIO(pictures.latest)) as picture:
            self.assertEqual((1920, 1080), picture.size)
            self.assertEqual(0, picture.getpixel((480, 300))[3])
            self.assertEqual(255, picture.getpixel((1400, 300))[3])

    def test_a_page_that_does_not_load_is_never_shown(self):
        with self.assertRaisesRegex(OverlayError, "did not load"):
            Browser(BROWSER, "http://127.0.0.1:1/", 1280, 720, threading.Event())

    def test_a_killed_browser_is_replaced_and_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(tempfile, "tempdir", directory):
            pictures = OverlayPictures(BROWSER, self.base + "static/stream-overlay/index.html", 1280, 720)
            self.addCleanup(pictures.stop)
            processes = []
            launch = Browser._launch

            def remember(browser, path):
                launch(browser, path)
                processes.append(browser._process)

            with (
                mock.patch.object(Browser, "_launch", remember),
                mock.patch.object(stream_overlay, "RETRY_DELAYS", (0.05,)),
                mock.patch.object(stream_overlay, "console"),
            ):
                pictures.start()
                self.assertTrue(wait_for(lambda: not pictures.problem), pictures.problem)
                os.killpg(processes[0].pid, signal.SIGKILL)
                self.assertTrue(wait_for(lambda: len(processes) == 2 and not pictures.problem), pictures.problem)
                pictures.stop()
            self.assertIsNotNone(processes[1].returncode)
            self.assertEqual([], list(Path(directory).iterdir()))


if __name__ == "__main__":
    unittest.main()
