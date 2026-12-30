"""
Tests for the bot's own stream output (modules/stream_output.py): the layout, the ffmpeg command, the
stream keys, restarting ffmpeg, the HTTP API, and short streams through the real ffmpeg into files
(skipped if ffmpeg is not installed). None of them need a ROM.

Run with: python -m unittest tests.test_stream_output
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image
from pydantic import ValidationError

from modules import stream_output
from modules.config import load_config_file
from modules.config.schemas_v1 import Stream
from modules.runtime import get_base_path
from modules.stream_output import (
    StreamConfigError,
    StreamOutput,
    build_ffmpeg_command,
    build_output_arguments,
    compute_layout,
    compute_overlay_layout,
    hide_secrets,
    reserve_recording,
    resolve_background,
    resolve_destination,
    stream_overlay_url,
)

BOT_HEADERS = {"X-Pokebot": "1"}
if os.name == "posix":
    from modules.stream_overlay import PAGE_COLOR, empty_overlay

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


class FakeEmulator:
    def __init__(self, video_enabled: bool = True):
        self.video_enabled = video_enabled
        self.colour = (0, 200, 0)
        self.images_taken = 0

    def get_video_enabled(self):
        return self.video_enabled

    def set_video_enabled(self, enabled):
        self.video_enabled = enabled

    def get_current_screen_image(self):
        self.images_taken += 1
        # mGBA's screen comes as RGBX.
        return Image.new("RGBX", (160, 144), (*self.colour, 0))


class NoisyEmulator(FakeEmulator):
    """Its picture changes all the time, so that a recording grows quickly."""

    def get_current_screen_image(self):
        return Image.frombytes("RGBX", (160, 144), os.urandom(160 * 144 * 4))


class TemporaryProfiles(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.profiles = Path(self._directory.name)


class TestLayout(unittest.TestCase):
    def test_720p_shows_the_game_five_times_as_large(self):
        layout = compute_layout("720p", "left")
        self.assertEqual((1280, 720, 5, 800, 720, 0, 0), tuple(vars(layout).values()))
        self.assertEqual(240, compute_layout("720p", "center").x)
        self.assertEqual(480, compute_layout("720p", "right").x)

    def test_1080p_shows_the_game_seven_times_as_large_with_even_margins(self):
        layout = compute_layout("1080p", "left")
        self.assertEqual((1920, 1080, 7, 1120, 1008, 36, 36), tuple(vars(layout).values()))
        self.assertEqual(400, compute_layout("1080p", "center").x)
        self.assertEqual(764, compute_layout("1080p", "right").x)


class TestSettings(TemporaryProfiles):
    def test_the_template_matches_the_defaults(self):
        template = load_config_file(get_base_path() / "modules" / "config" / "templates" / "stream.yml", Stream)
        self.assertEqual(Stream().model_dump(), template.model_dump())

    def test_bad_values_are_refused(self):
        for values in (
            {"fps": 61},
            {"fps": 0},
            {"background_color": "red"},
            {"resolution": "4k"},
            {"destinations": []},
            {"destinations": ["youtub"]},
            {"destinations": ["twitch", "twitch"]},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Stream(**values)

    def test_each_service_has_its_own_key_file(self):
        with self.assertRaisesRegex(StreamConfigError, "_stream_key_twitch"):
            resolve_destination("twitch", self.profiles)
        (self.profiles / "_stream_key").write_text("abcd-1234\n")
        (self.profiles / "_stream_key_twitch").write_text("live_5678\n")
        self.assertEqual(
            ("rtmp://a.rtmp.youtube.com/live2/abcd-1234", "abcd-1234"), resolve_destination("youtube", self.profiles)
        )
        self.assertEqual(
            ("rtmp://live.twitch.tv/app/live_5678", "live_5678"), resolve_destination("twitch", self.profiles)
        )

    def test_a_url_of_the_users_own_never_gets_the_other_keys(self):
        for file_name, key in (("_stream_key", "yt"), ("_stream_key_twitch", "tw"), ("_stream_key_custom", "own")):
            (self.profiles / file_name).write_text(key)
        self.assertEqual(
            ("rtmp://server/live/own", "own"), resolve_destination("rtmp://server/live/{stream_key}", self.profiles)
        )

    def test_a_key_file_in_another_encoding_is_reported(self):
        (self.profiles / "_stream_key").write_text("abcd-1234", encoding="utf-16")
        with self.assertRaisesRegex(StreamConfigError, "UTF-8"):
            resolve_destination("youtube", self.profiles)

    def test_every_key_is_hidden(self):
        self.assertEqual("a/**** b/****", hide_secrets("a/key b/key-2", ["key", "key-2"]))

    def test_a_file_needs_no_key(self):
        self.assertEqual(("/tmp/test.flv", None), resolve_destination("/tmp/test.flv", self.profiles))

    def test_every_recording_gets_its_own_file(self):
        video = self.profiles / "hunt.flv"
        video.write_bytes(b"video")
        # Another recording that has just started is still empty. It must be left alone.
        (self.profiles / "hunt-3.flv").touch()
        names = [reserve_recording(str(self.profiles / name)) for name in ("hunt.flv", "hunt-2.flv", "hunt.flv")]
        self.assertEqual(["hunt-2.flv", "hunt-2-2.flv", "hunt-4.flv"], [Path(name).name for name in names])
        self.assertEqual(b"video", video.read_bytes())
        self.assertTrue((self.profiles / "hunt-3.flv").exists())

    def test_ffmpeg_never_opens_a_recording_twice(self):
        # Its own reconnecting would start the file from the beginning.
        recording, network = build_output_arguments(["/tmp/a.flv", "rtmp://b/2"])[-1].split("|")
        self.assertNotIn("attempt_recovery", recording)
        self.assertIn("attempt_recovery=1", network)

    def test_the_overlay_is_reached_on_this_machine(self):
        self.assertEqual("http://127.0.0.1:8888/static/stream-overlay/index.html", stream_overlay_url("0.0.0.0", 8888))
        self.assertTrue(stream_overlay_url("::1", 80).startswith("http://[::1]:80/"))

    def test_background_picture_paths_start_in_profiles(self):
        self.assertIsNone(resolve_background(Stream(), self.profiles))
        with self.assertRaises(StreamConfigError):
            resolve_background(Stream(background_image="missing.png"), self.profiles)
        (self.profiles / "bg.png").write_bytes(b"")
        self.assertEqual(self.profiles / "bg.png", resolve_background(Stream(background_image="bg.png"), self.profiles))


class TestCommand(unittest.TestCase):
    def test_colour_background(self):
        config = Stream(fps=30, video_bitrate=4000)
        command = build_ffmpeg_command(config, "ffmpeg", ["rtmp://server/key"], compute_layout("720p", "left"))
        self.assertEqual("rtmp://server/key", command[-1])
        self.assertEqual("flv", command[command.index("-f", len(command) - 4) + 1])
        video_filter = command[command.index("-filter_complex") + 1]
        self.assertIn("scale=800:720:flags=neighbor", video_filter)
        self.assertIn("pad=1280:720:0:0:color=0x101418", video_filter)
        self.assertEqual("60", command[command.index("-g") + 1])
        self.assertEqual("4000k", command[command.index("-b:v") + 1])
        self.assertEqual("160x144", command[command.index("-video_size") + 1])
        # Without it, ffmpeg would go on forever (the silent audio never ends) after the bot stops.
        self.assertIn("-shortest", command)

    def test_picture_background(self):
        command = build_ffmpeg_command(
            Stream(), "ffmpeg", ["out.flv"], compute_layout("720p", "center"), background=Path("bg.png")
        )
        self.assertIn("bg.png", command)
        video_filter = command[command.index("-filter_complex") + 1]
        self.assertIn("overlay=240:0:eof_action=endall", video_filter)

    def test_the_overlay_lies_on_the_game_in_its_window(self):
        # The overlay page's window is 960x864 at 1080p.
        layout = compute_overlay_layout("1080p")
        self.assertEqual((1920, 1080, 6, 960, 864, 0, 0), tuple(vars(layout).values()))
        self.assertEqual((1280, 720, 4, 640, 576, 0, 0), tuple(vars(compute_overlay_layout("720p")).values()))
        command = build_ffmpeg_command(Stream(), "ffmpeg", ["out.flv"], layout, overlay_descriptor=7)
        self.assertIn("pipe:7", command)
        self.assertIn("[game][overlay]overlay=0:0", command[command.index("-filter_complex") + 1])

    def test_several_destinations_share_one_encoder(self):
        command = build_ffmpeg_command(Stream(), "ffmpeg", ["rtmp://a/1", "rtmp://b/2"], compute_layout("720p", "left"))
        self.assertEqual(1, command.count("libx264"))
        self.assertEqual("tee", command[-2])
        self.assertEqual(2, command[-1].count("attempt_recovery=1"))

    def test_special_characters_in_a_destination_are_escaped(self):
        outputs = build_output_arguments(["/tmp/a|b [1].flv", "/tmp/c.flv"])[-1]
        self.assertIn(r"]/tmp/a\|b\ \[1\].flv|[", outputs)


class TestCapture(TemporaryProfiles):
    def setUp(self):
        super().setUp()
        self.output = StreamOutput(lambda: Stream(destinations=["unused.flv"], overlay=False), self.profiles)
        self.addCleanup(self.output.stop)

    def test_nothing_is_copied_while_not_streaming(self):
        emulator = FakeEmulator()
        self.output.on_frame(emulator)
        self.assertEqual(0, emulator.images_taken)

    def test_video_is_turned_on_and_frames_are_copied_as_rgb(self):
        emulator = FakeEmulator(video_enabled=False)
        self.output._capturing = True
        # Long enough that a slow computer doesn't make the next copy due.
        self.output._capture_interval = 60
        self.output.on_frame(emulator)
        self.assertTrue(emulator.video_enabled)
        self.assertEqual(0, emulator.images_taken)
        self.output._next_capture = 0
        self.output.on_frame(emulator)
        self.assertEqual(160 * 144 * 3, len(self.output._latest_frame))
        self.assertEqual(bytes((0, 200, 0)), self.output._latest_frame[:3])
        # Not again until the next copy is due.
        self.output.on_frame(emulator)
        self.assertEqual(1, emulator.images_taken)
        # Once the stream stops, video goes off again, as it was.
        self.output._capturing = False
        self.output.on_frame(emulator)
        self.assertFalse(emulator.video_enabled)

    def test_video_that_was_on_stays_on(self):
        emulator = FakeEmulator(video_enabled=True)
        self.output._capturing = True
        self.output.on_frame(emulator)
        self.output._capturing = False
        self.output.on_frame(emulator)
        self.assertTrue(emulator.video_enabled)

    def test_missing_ffmpeg_is_reported_when_starting(self):
        output = StreamOutput(lambda: Stream(destinations=["x.flv"]), self.profiles)
        with mock.patch.object(stream_output.shutil, "which", return_value=None), self.assertRaisesRegex(
            StreamConfigError, "ffmpeg"
        ):
            output.start()
        self.assertFalse(output.status()["enabled"])

    @unittest.skipUnless(os.name == "posix", "the overlay needs Linux or macOS")
    def test_a_missing_overlay_requirement_is_reported_when_starting(self):
        config = Stream(destinations=["x.flv"])
        for url, reason in ((None, "HTTP server"), ("http://127.0.0.1:1/", "Chromium")):
            output = StreamOutput(lambda: config, self.profiles, overlay_url=url)
            with self.subTest(reason=reason), mock.patch.object(stream_output, "find_ffmpeg", return_value="x"):
                with mock.patch("modules.stream_overlay.find_browser", return_value=None), self.assertRaisesRegex(
                    StreamConfigError, reason
                ):
                    output.start()


@unittest.skipUnless(os.name == "posix", "uses a shell script as a stand-in for ffmpeg")
class TestRestarts(TemporaryProfiles):
    def test_ffmpeg_is_started_again_and_the_key_stays_hidden(self):
        fake_ffmpeg = self.profiles / "fake-ffmpeg"
        fake_ffmpeg.write_text("#!/bin/sh\necho 'Could not connect to rtmp://server/live2/secret-key' >&2\nexit 1\n")
        fake_ffmpeg.chmod(0o755)
        (self.profiles / "_stream_key").write_text("secret-key")
        config = Stream(destinations=["youtube"], overlay=False)
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)

        with (
            mock.patch.object(stream_output, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(stream_output, "console"),
            mock.patch.object(stream_output, "find_ffmpeg", return_value=str(fake_ffmpeg)),
        ):
            output.start()
            deadline = time.monotonic() + 10
            while output.status()["restarts"] < 2 and time.monotonic() < deadline:
                time.sleep(0.05)
            status = output.status()
            output.stop()

        self.assertGreaterEqual(status["restarts"], 2)
        self.assertTrue(status["enabled"])
        self.assertIn(status["state"], ("retrying", "starting"))
        self.assertEqual(["rtmp://a.rtmp.youtube.com/live2/****"], status["destinations"])
        self.assertNotIn("secret-key", str(status))
        self.assertEqual("off", output.status()["state"])

    def test_a_stream_that_ends_late_counts_as_off(self):
        output = StreamOutput(lambda: Stream(destinations=["x.flv"], overlay=False), self.profiles)
        end = threading.Event()
        self.addCleanup(end.set)
        output._thread = threading.Thread(target=end.wait, daemon=True)
        output._thread.start()
        with mock.patch.object(stream_output, "console"), mock.patch.object(
            stream_output, "STOP_TIMEOUT_SECONDS", 0.01
        ):
            output.stop()
        self.assertEqual("stopping", output.status()["state"])
        end.set()
        output._thread.join()
        self.assertEqual(("off", ""), (output.status()["state"], output.status()["message"]))

    def test_starting_while_stopping_gives_a_working_stream(self):
        slow_ffmpeg = self.profiles / "slow-ffmpeg"
        slow_ffmpeg.write_text("#!/bin/sh\ncat >/dev/null\nsleep 1\n")
        slow_ffmpeg.chmod(0o755)
        output = StreamOutput(lambda: Stream(destinations=["x.flv"], overlay=False), self.profiles)
        self.addCleanup(output.stop)
        with (
            mock.patch.object(stream_output, "console"),
            mock.patch.object(stream_output, "find_ffmpeg", return_value=str(slow_ffmpeg)),
        ):
            output.start()
            time.sleep(0.2)
            stopping = threading.Thread(target=output.stop)
            stopping.start()
            time.sleep(0.2)
            output.start()
            stopping.join()
            time.sleep(0.2)
            status = output.status()
            self.assertTrue(status["enabled"])
            self.assertEqual("starting", status["state"])
            self.assertTrue(output._capturing)
            self.assertIsNone(output._process.poll())
            output.stop()
        self.assertEqual("off", output.status()["state"])


@unittest.skipUnless(os.name == "posix", "uses a shell script as a stand-in for ffmpeg")
class TestUnexpectedFailures(TemporaryProfiles):
    """Whatever goes wrong, the thread goes on, and there is never more than one ffmpeg."""

    def setUp(self):
        super().setUp()
        self.ffmpeg = self.profiles / "fake-ffmpeg"
        self.ffmpeg.write_text("#!/bin/sh\nexec cat >/dev/null\n")
        self.ffmpeg.chmod(0o755)
        (self.profiles / "_stream_key").write_text("secret-key")
        config = Stream(destinations=["youtube"], overlay=False)
        self.output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(self.output.stop)
        self.console = mock.Mock()
        self.processes = []
        popen = StreamOutput._popen

        def remember(*arguments, **options):
            self.assertTrue(all(process.returncode is not None for process in self.processes))
            self.processes.append(popen(*arguments, **options))
            return self.processes[-1]

        for patch in (
            mock.patch.object(stream_output, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(stream_output, "console", self.console),
            mock.patch.object(stream_output, "find_ffmpeg", return_value=str(self.ffmpeg)),
            mock.patch.object(self.output, "_popen", remember),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def wait_until(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, self.output.status())
            time.sleep(0.02)

    def assert_stops_quickly(self):
        started = time.monotonic()
        self.output.stop()
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual("off", self.output.status()["state"])
        self.assertTrue(all(process.returncode is not None for process in self.processes))

    def test_after_the_start(self):
        feed = self.output._feed
        results = [RuntimeError("lost secret-key"), MemoryError(), None]

        def fail_twice(*arguments):
            if (result := results.pop(0)) is not None:
                raise result
            feed(*arguments)

        with mock.patch.object(self.output, "_feed", fail_twice):
            self.output.start()
            self.wait_until(lambda: len(self.processes) == 3)
            status = self.output.status()
            self.assertEqual((True, 2), (status["enabled"], status["restarts"]))
            self.assertIn("Unexpected error (MemoryError", status["message"])
            self.assert_stops_quickly()
        self.assertIn("lost ****", str(self.console.mock_calls))
        self.assertNotIn("secret-key", str(self.console.mock_calls))

    def test_while_tidying_up(self):
        with (
            mock.patch.object(self.output, "_feed", side_effect=lambda *_: time.sleep(0.01)),
            mock.patch.object(stream_output, "remove_empty_recordings", side_effect=ValueError("secret-key")),
        ):
            self.output.start()
            self.wait_until(lambda: len(self.processes) >= 3)
            self.assert_stops_quickly()
        self.assertIn("can't tidy up", str(self.console.mock_calls))
        self.assertNotIn("secret-key", str(self.console.mock_calls))

    def test_the_overlays_feed_does_not_start(self):
        self.output._overlay = mock.Mock(latest=b"", problem="")
        with (
            mock.patch.object(self.output, "_prepare_overlay", return_value=self.output._overlay),
            mock.patch.object(stream_output, "OverlayFeed", side_effect=RuntimeError("can't start new thread")),
        ):
            descriptors = len(os.listdir("/dev/fd"))
            self.output.start()
            self.wait_until(lambda: len(self.processes) >= 3)
            self.assert_stops_quickly()
        self.output._overlay.stop.assert_called_once()
        # The pipe of a mocked feed stays open. Everything else is closed.
        self.assertLessEqual(len(os.listdir("/dev/fd")) - descriptors, len(self.processes))


@unittest.skipUnless(HAS_FFMPEG and os.name == "posix", "ffmpeg is not installed")
class TestRealFfmpeg(TemporaryProfiles):
    def test_a_short_stream_into_a_file(self):
        Image.new("RGB", (1280, 720), (200, 0, 0)).save(self.profiles / "background.png")
        video = self.profiles / "stream.flv"
        config = Stream(destinations=[str(video)], overlay=False, background_image="background.png", resolution="720p")
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)
        self.stream(output, seconds=2.5)

        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate"]
            + ["-of", "compact=p=0:nk=1", str(video)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        self.assertIn("h264|video|1280|720|30/1", probe)
        self.assertIn("aac|audio|0/0", probe)

        picture = self.frame_of(video)
        game, background = picture.getpixel((400, 360)), picture.getpixel((1200, 360))
        self.assertGreater(game[1], 180, f"the game should be green, not {game}")
        self.assertGreater(background[0], 180, f"the background should be red, not {background}")

    def test_a_restart_keeps_the_recording_so_far(self):
        # Alone, and next to another destination (which goes through other parts of ffmpeg.)
        for others in ([], ["rtmp://127.0.0.1:1/live/x"]):
            with self.subTest(others=others):
                video = self.profiles / f"hunt-{len(others)}.flv"
                config = Stream(destinations=[str(video), *others], overlay=False, resolution="720p")
                output = StreamOutput(lambda: config, self.profiles)
                self.addCleanup(output.stop)
                emulator = NoisyEmulator()
                with (
                    mock.patch.object(stream_output, "console"),
                    mock.patch.object(stream_output, "RETRY_DELAYS", (0.1,)),
                ):
                    output.start()
                    self.run_until(output, emulator, lambda: video.exists() and video.stat().st_size > 5000)
                    output._process.kill()
                    self.run_until(output, emulator, lambda: output.status()["restarts"] == 1)
                    before = video.read_bytes()
                    second = video.with_stem(f"{video.stem}-2")
                    self.run_until(output, emulator, lambda: second.exists() and second.stat().st_size > 500_000)
                    self.assertEqual(str(second), output.status()["destinations"][0])
                    output.stop()
                self.assertGreater(len(before), 5000)
                self.assertEqual(before, video.read_bytes())
                self.assertEqual((1280, 720), self.frame_of(second, at=None).size)

    def test_two_recordings_with_colliding_names(self):
        first, second, third = (self.profiles / name for name in ("hunt.flv", "hunt-2.flv", "hunt-2-2.flv"))
        first.write_bytes(b"video")
        config = Stream(destinations=[str(first), str(second)], overlay=False, resolution="720p")
        self.stream(StreamOutput(lambda: config, self.profiles), seconds=2)
        self.assertEqual(b"video", first.read_bytes())
        for video in (second, third):
            self.assertEqual((1280, 720), self.frame_of(video, at=None).size)

    def test_failed_starts_leave_only_the_files_of_others(self):
        other = self.profiles / "hunt.flv"
        other.touch()
        config = Stream(destinations=[str(other)], overlay=False)
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)
        with (
            mock.patch.object(stream_output, "console"),
            mock.patch.object(stream_output, "RETRY_DELAYS", (0.05,)),
            mock.patch.object(output, "_build_command", return_value=[sys.executable, "-c", "raise SystemExit(1)"]),
        ):
            output.start()
            self.run_until(output, FakeEmulator(), lambda: output.status()["restarts"] >= 3)
            output.stop()
        self.assertEqual([other], list(self.profiles.glob("*.flv")))

    def test_an_unavailable_recording_does_not_stop_the_others(self):
        video = self.profiles / "hunt.flv"
        missing = self.profiles / "unplugged" / "hunt.flv"
        for destinations in ([video, missing], [missing, video]):
            with self.subTest(destinations=destinations):
                video.unlink(missing_ok=True)
                config = Stream(destinations=[str(path) for path in destinations], overlay=False, resolution="720p")
                with mock.patch.object(stream_output, "LIVE_AFTER_SECONDS", 1):
                    status = self.stream(StreamOutput(lambda: config, self.profiles), seconds=2)
                self.assertEqual(
                    ("live", 0, [str(video)]), tuple(status[k] for k in ("state", "restarts", "destinations"))
                )
                self.assertIn(str(missing), status["message"])
                self.assertEqual((1280, 720), self.frame_of(video, at=None).size)

    def test_the_stream_is_tried_again_when_no_destination_is_left(self):
        # And it starts by itself once the folder is there.
        folder = self.profiles / "unplugged"
        config = Stream(destinations=[str(folder / "a.flv"), str(folder / "b.flv")], overlay=False, resolution="720p")
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)
        with (
            mock.patch.object(stream_output, "console"),
            mock.patch.object(stream_output, "RETRY_DELAYS", (0.2,)),
        ):
            output.start()
            self.run_until(output, FakeEmulator(), lambda: output.status()["restarts"] >= 2)
            for name in ("a.flv", "b.flv"):
                self.assertIn(str(folder / name), output.status()["message"])
            folder.mkdir()
            self.run_until(output, FakeEmulator(), lambda: output.status()["state"] == "live")
            self.assertEqual("", output.status()["message"])
            output.stop()

    def run_until(self, output: StreamOutput, emulator: FakeEmulator, condition) -> None:
        deadline = time.monotonic() + 15
        while not condition():
            self.assertLess(time.monotonic(), deadline, output.status())
            output.on_frame(emulator)
            time.sleep(0.005)

    def test_one_failing_destination_does_not_stop_the_other(self):
        video = self.profiles / "with [brackets].flv"
        # Nothing listens on port 1.
        config = Stream(destinations=[str(video), "rtmp://127.0.0.1:1/live/x"], overlay=False, resolution="720p")
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)
        with mock.patch.object(stream_output, "LIVE_AFTER_SECONDS", 1):
            status = self.stream(output, seconds=2.5)
        self.assertEqual("live", status["state"])
        self.assertEqual(0, status["restarts"])
        self.assertIn("rtmp://127.0.0.1:1", status["message"])
        self.assertGreater(self.frame_of(video).getpixel((400, 360))[1], 180)

    @unittest.skipUnless(os.name == "posix", "stops ffmpeg with a signal")
    def test_a_pause_of_the_connection_shows_in_the_state(self):
        config = Stream(destinations=[str(self.profiles / "a.flv")], overlay=False, resolution="720p")
        output, emulator = StreamOutput(lambda: config, self.profiles), FakeEmulator()
        self.addCleanup(output.stop)
        with mock.patch.object(stream_output, "LIVE_AFTER_SECONDS", 1):
            output.start()
            self.run_until(output, emulator, lambda: output.status()["state"] == "live")
            before = output.status()["pauses"]
            output._process.send_signal(signal.SIGSTOP)
            threading.Timer(0.6, output._process.send_signal, [signal.SIGCONT]).start()
            self.run_until(output, emulator, lambda: output.status()["pauses"] > before)
        self.assertGreater(output.status()["longest_pause_seconds"], 0.3)

    def test_the_overlay_lies_over_the_game(self):
        video = self.profiles / "stream.flv"
        config = Stream(destinations=[str(video)], resolution="720p")
        overlay = mock.Mock(latest=empty_overlay(1280, 720), problem="", **{"status.return_value": {}})
        output = StreamOutput(lambda: config, self.profiles)
        self.addCleanup(output.stop)
        with mock.patch.object(output, "_prepare_overlay", return_value=overlay):
            status = self.stream(output, seconds=2.5)
        self.assertTrue(status["overlay"])
        overlay.start.assert_called_once()
        overlay.stop.assert_called()
        picture = self.frame_of(video)
        self.assertGreater(picture.getpixel((300, 300))[1], 180)
        around = picture.getpixel((1000, 300))
        for expected, actual in zip(PAGE_COLOR, around):
            self.assertAlmostEqual(expected, actual, delta=6, msg=f"around the game: {around}")

    def stream(self, output: StreamOutput, seconds: float) -> dict:
        emulator = FakeEmulator()
        with mock.patch.object(stream_output, "console"):
            output.start()
            started = time.monotonic()
            while time.monotonic() - started < seconds:
                output.on_frame(emulator)
                time.sleep(0.005)
            status = output.status()
            self.assertTrue(status["enabled"])
            output.stop()
        return status

    def frame_of(self, video: Path, at: float | None = 1) -> Image.Image:
        frame = self.profiles / "frame.png"
        # ffmpeg finds nothing when it seeks in a video of less than a second, not even with `-ss 0`.
        seek = [] if at is None else ["-ss", str(at)]
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", *seek, "-i", str(video), "-frames:v", "1", str(frame)], check=True
        )
        with Image.open(frame) as picture:
            return picture.convert("RGB")


class TestHttpApi(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from modules.context import context
        from modules.web import http

        self.output = mock.Mock()
        self.output.status.return_value = {"enabled": True, "state": "live"}
        for patch in (
            mock.patch.object(context, "profile", mock.Mock(path=Path("testing")), create=True),
            mock.patch.object(stream_output, "_stream_output", self.output),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = http.http_server("127.0.0.1", 0).app

    async def asyncSetUp(self):
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_status(self):
        self.assertEqual({"enabled": True, "state": "live"}, await (await self.client.get("/stream_output")).json())

    async def test_start_and_stop(self):
        response = await self.client.post("/stream_output", json={"enable": True}, headers=BOT_HEADERS)
        self.assertEqual(200, response.status)
        self.output.start.assert_called_once()
        response = await self.client.post("/stream_output", json={"enable": False}, headers=BOT_HEADERS)
        self.assertEqual(200, response.status)
        self.output.stop.assert_called_once()

    async def test_a_reason_is_given_when_it_cannot_start(self):
        self.output.start.side_effect = StreamConfigError("There is no stream key.")
        response = await self.client.post("/stream_output", json={"enable": True}, headers=BOT_HEADERS)
        self.assertEqual(422, response.status)
        self.assertEqual("There is no stream key.", (await response.json())["error"])

    async def test_bad_payloads_and_missing_headers_are_refused(self):
        response = await self.client.post("/stream_output", json={"enable": "yes"}, headers=BOT_HEADERS)
        self.assertEqual(422, response.status)
        response = await self.client.post("/stream_output", json={"enable": True})
        self.assertEqual(403, response.status)
        self.output.start.assert_not_called()

    async def test_before_the_game_starts(self):
        with mock.patch.object(stream_output, "_stream_output", None):
            self.assertEqual("off", (await (await self.client.get("/stream_output")).json())["state"])
            response = await self.client.post("/stream_output", json={"enable": True}, headers=BOT_HEADERS)
            self.assertEqual(503, response.status)


if __name__ == "__main__":
    unittest.main()
