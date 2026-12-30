"""
Tests for `/stream_video` (modules/web/video_stream.py): the frame rate, and pictures that all viewers share.
None of them need a ROM.

Run with: python -m unittest tests.test_video_stream
"""

import asyncio
import io
import time
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from modules.web import video_stream
from modules.web.video_stream import SharedVideo, parse_fps

SIZE = (160, 144)
SEPARATOR = b"\r\n--frame\r\nContent-Type: image/png\r\n\r\n"


class TestFps(unittest.TestCase):
    def test_accepted(self):
        for value, fps in ((None, 30), ("1", 1), ("24", 24), ("60", 60)):
            with self.subTest(value=value):
                self.assertEqual(fps, parse_fps(value))

    def test_refused(self):
        for value in ("0", "61", "-5", "", "ten", "12.5", "٣", "9" * 5000):
            with self.subTest(value=value[:10]), self.assertRaises(ValueError):
                parse_fps(value)


class TestSharedVideo(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.captures = 0
        self.colour = lambda number: (255, 0, 0) if number % 2 else (0, 0, 255)

        async def capture():
            self.captures += 1
            colour = self.colour(self.captures)
            return None if colour is None else Image.new("RGB", SIZE, colour)

        self.video = SharedVideo(capture)

        async def stream(request):
            return await self.video.stream(request, parse_fps(request.query.get("fps")))

        async def ping(request):
            return web.Response(text="pong")

        app = web.Application()
        app.router.add_get("/stream_video", stream)
        app.router.add_get("/ping", ping)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    @staticmethod
    async def read_pictures(response, count):
        data = b""
        while data.count(SEPARATOR) <= count:
            data += await asyncio.wait_for(response.content.readany(), 5)
        return [Image.open(io.BytesIO(part)).convert("RGB") for part in data.split(SEPARATOR)[1 : count + 1]]

    async def wait_for_the_end(self):
        deadline = time.monotonic() + 5
        while self.video._viewers or not self.video._task.done():
            self.assertLess(time.monotonic(), deadline)
            await asyncio.sleep(0.02)

    async def test_viewers_share_the_pictures_and_each_is_complete(self):
        responses = [await self.client.get("/stream_video?fps=30") for _ in range(4)]
        for pictures in await asyncio.gather(*(self.read_pictures(response, 6) for response in responses)):
            for picture in pictures:
                self.assertEqual(SIZE, picture.size)
                self.assertEqual(1, len(picture.getcolors()))
        # Four viewers of their own would have needed at least 24.
        self.assertLess(self.captures, 20)
        for response in responses:
            response.close()
        await self.wait_for_the_end()
        captures = self.captures
        await asyncio.sleep(0.1)
        self.assertEqual(captures, self.captures)

    async def test_other_requests_are_answered_while_a_picture_is_encoded(self):
        def encode_slowly(image):
            time.sleep(0.5)
            return b"picture"

        with mock.patch.object(video_stream, "_encode", encode_slowly):
            response = await self.client.get("/stream_video?fps=60")
            await asyncio.sleep(0.1)
            started = time.monotonic()
            self.assertEqual("pong", await (await self.client.get("/ping")).text())
            self.assertLess(time.monotonic() - started, 0.3)
            response.close()
            await self.wait_for_the_end()

    async def test_a_still_screen_is_encoded_once(self):
        self.colour = lambda number: (1, 2, 3)
        with mock.patch.object(video_stream, "_encode", wraps=video_stream._encode) as encode:
            response = await self.client.get("/stream_video?fps=60")
            self.assertEqual(5, len(await self.read_pictures(response, 5)))
            encode.assert_called_once()
            response.close()

    async def test_a_viewer_is_noticed_leaving_while_there_is_no_picture(self):
        self.colour = lambda number: None
        with mock.patch.object(video_stream, "CHECK_INTERVAL_SECONDS", 0.05):
            response = await self.client.get("/stream_video")
            await asyncio.sleep(0.1)
            response.close()
            await self.wait_for_the_end()

    async def test_an_error_does_not_end_the_stream(self):
        def colour(number):
            if number == 1:
                raise RuntimeError("no screen yet")
            return (1, 2, 3)

        self.colour = colour
        with mock.patch.object(video_stream, "ERROR_DELAY_SECONDS", 0.01), mock.patch.object(video_stream, "console"):
            response = await self.client.get("/stream_video")
            self.assertEqual(1, len(await self.read_pictures(response, 1)))
            response.close()


if __name__ == "__main__":
    unittest.main()
