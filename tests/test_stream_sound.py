"""The game's sound in the bot's own stream: from the emulator, through the buffer, into the recording."""

import math
import os
import struct
import subprocess
import time
import unittest
from queue import SimpleQueue
from unittest import mock

from modules import stream_feeds, stream_output
from modules.config.schemas_v1 import Stream
from modules.stream_feeds import SoundBuffer, SoundFeed
from modules.stream_output import StreamOutput, build_ffmpeg_command, compute_layout
from tests.test_stream_output import HAS_FFMPEG, FakeEmulator, TemporaryProfiles

RATE = 32768
FRAME = RATE // 64
GAME_FPS = 59.7275


def samples(first: int, count: int) -> bytes:
    """Numbered samples, so that a test sees which ones came through."""
    return b"".join(
        struct.pack("<hh", number % 30000 + 1, number % 30000 + 1) for number in range(first, first + count)
    )


def numbers(sound: bytes) -> list[int]:
    return [left for left, _ in struct.iter_unpack("<hh", sound)]


class TestSoundBuffer(unittest.TestCase):
    def setUp(self):
        self.buffer = SoundBuffer(RATE, fps=64)
        self.target = int(stream_feeds.SOUND_TARGET_SECONDS * RATE)

    def test_silence_until_enough_is_there(self):
        self.buffer.add(samples(0, 100))
        self.assertEqual([0] * FRAME, numbers(self.buffer.take(FRAME)))
        self.buffer.add(samples(100, self.target + FRAME - 100))
        self.assertEqual(list(range(1, FRAME + 1)), numbers(self.buffer.take(FRAME)))

    def test_nothing_is_lost_at_a_steady_pace(self):
        self.buffer.add(samples(0, self.target))
        heard = []
        for frame in range(40):
            self.buffer.add(samples(self.target + frame * FRAME, FRAME))
            heard += numbers(self.buffer.take(FRAME))
        self.assertEqual(list(range(1, 40 * FRAME + 1)), heard)

    def test_a_pause_becomes_silence_and_the_sound_comes_back(self):
        self.buffer.add(samples(0, self.target + FRAME))
        self.buffer.take(FRAME)
        while (last := numbers(self.buffer.take(FRAME)))[-1]:
            pass
        self.assertEqual(FRAME, len(last))
        self.assertEqual([0] * FRAME, numbers(self.buffer.take(FRAME)))
        self.buffer.add(samples(0, self.target + FRAME))
        self.assertEqual(1, numbers(self.buffer.take(FRAME))[0])

    def test_a_burst_does_not_leave_the_sound_behind_the_picture(self):
        burst = RATE // 2
        self.buffer.add(samples(0, burst))
        # Only the newest part is kept, enough to go on without a gap.
        self.assertEqual(burst - self.target - FRAME + 1, numbers(self.buffer.take(FRAME))[0])

    def test_a_clock_that_is_slightly_off_never_runs_out(self):
        # The game makes 0.05% too little or too much, for ten minutes at 30 fps.
        for drift in (0.9995, 1.0005):
            with self.subTest(drift=drift):
                buffer, made = SoundBuffer(RATE, fps=30), 0
                buffer.add(bytes(4 * self.target))
                for frame in range(1, 18000):
                    due = int(frame * RATE / 30 * drift)
                    buffer.add(bytes(4 * (due - made)))
                    made = due
                    self.assertEqual(4 * 1092, len(buffer.take(1092)))
                    self.assertFalse(buffer._filling and frame > 10)

    def test_no_clicks_while_the_length_is_corrected(self):
        def tone(first: int, count: int) -> bytes:
            values = (int(10000 * math.sin(2 * math.pi * 1000 * n / RATE)) for n in range(first, first + count))
            return b"".join(struct.pack("<hh", value, value) for value in values)

        steepest = 10000 * 2 * math.pi * 1000 / RATE
        # The buffer is much too full, then almost empty.
        for surplus in (0.2, -0.06):
            with self.subTest(surplus=surplus):
                buffer = SoundBuffer(RATE, fps=30)
                made = self.target + 1092
                buffer.add(tone(0, made))
                heard = numbers(buffer.take(1092))
                extra = int(surplus * RATE)
                if extra > 0:
                    buffer.add(tone(made, extra))
                    made += extra
                else:
                    heard += numbers(buffer.take(-extra))
                before = len(buffer._sound)
                for _ in range(90):
                    buffer.add(tone(made, 1092))
                    made += 1092
                    heard += numbers(buffer.take(1092))
                self.assertLess(max(abs(b - a) for a, b in zip(heard, heard[1:])), 1.1 * steepest)
                # It really was corrected, by more than one sample per frame.
                change = (len(buffer._sound) - before) // 4
                self.assertGreater(-change if surplus > 0 else change, 200)

    def test_sound_from_a_pause_of_the_connection_is_sent_afterwards(self):
        for pause in (0.3, 1.5):
            with self.subTest(pause=pause):
                buffer, feed = self.make_feed(fps=32)
                made = 0
                for number in range(1, 32 * 6):
                    due = (number - 1) / 32
                    # ffmpeg takes nothing for a while at 3 s, then the frames follow in one go.
                    now = max(due, 3 + pause) if due > 3 else due
                    buffer.add(samples(made, int(now * RATE) - made))
                    made = int(now * RATE)
                    feed.before_frame(number, now - due)
                heard = b""
                while not feed._queue.empty():
                    heard += feed._queue.get()
                heard = numbers(heard)[RATE:]
                self.assertNotIn(0, heard)
                steps = [(b - a) % 30000 for a, b in zip(heard, heard[1:])]
                self.assertLessEqual(max(steps), 2)

    @staticmethod
    def make_feed(fps: int) -> tuple[SoundBuffer, SoundFeed]:
        """A feed whose sound stays in its queue."""
        buffer = SoundBuffer(RATE, fps)
        with mock.patch.object(
            stream_feeds.PipeFeed, "__init__", lambda feed, *_: setattr(feed, "_queue", SimpleQueue())
        ):
            return buffer, SoundFeed(0, buffer, fps)

    def test_the_sound_is_close_to_the_picture_from_the_start(self):
        for fps in (5, 15, 24, 30, 60):
            with self.subTest(fps=fps):
                for seconds, delay in self.delays(fps, seconds=10):
                    self.assertGreaterEqual(delay, 0, f"after {seconds:.1f} s")
                    self.assertLessEqual(delay, 0.11, f"after {seconds:.1f} s")

    @staticmethod
    def delays(fps: int, seconds: int) -> list[tuple[float, float]]:
        """How long after it was made each part of the sound is heard, for a game and a stream that both keep time."""
        # `made` holds the time of every sample, so what comes out tells when it was made.
        buffer, feed = TestSoundBuffer.make_feed(fps)
        game_frame, made, position, delays = 0, 0, 0, []
        for number in range(1, seconds * fps):
            # The frame is written at this time. The game has made all of its sound until then.
            now = (number - 1) / fps
            while (game_frame + 1) / GAME_FPS <= now:
                game_frame += 1
                due = int(game_frame * RATE / GAME_FPS)
                buffer.add(b"".join(struct.pack("<i", sample) for sample in range(made + 1, due + 1)))
                made = due
            feed.before_frame(number)
            while not feed._queue.empty():
                part = feed._queue.get()
                (first,) = struct.unpack_from("<i", part)
                if first:
                    # ffmpeg shows frame 1 at 0 s, and plays the first sample then.
                    delays.append((position / RATE, (position - first) / RATE))
                position += len(part) // 4
        return delays

    def test_the_sound_reaches_the_start_of_the_newest_frame(self):
        read_end, write_end = os.pipe()
        with os.fdopen(read_end, "rb") as pipe:
            feed = SoundFeed(write_end, SoundBuffer(RATE, fps=7), fps=7)
            for frame in range(1, 16):
                feed.before_frame(frame)
            feed.close()
            self.assertEqual(2 * RATE * 4, len(pipe.read()))


class TestCommand(unittest.TestCase):
    def test_the_sound_takes_the_place_of_the_silence(self):
        layout = compute_layout("720p", "left")
        silent = build_ffmpeg_command(Stream(), "ffmpeg", ["a.flv"], layout)
        with_sound = build_ffmpeg_command(Stream(), "ffmpeg", ["a.flv"], layout, sound_input=(9, 48000))
        self.assertIn("anullsrc=channel_layout=stereo:sample_rate=44100", silent)
        self.assertNotIn("lavfi", with_sound)
        self.assertEqual(
            "pipe:9", with_sound[with_sound.index("s16le") + with_sound[with_sound.index("s16le") :].index("-i") + 1]
        )
        self.assertEqual("48000", with_sound[with_sound.index("s16le") + 2])


class SoundEmulator(FakeEmulator):
    """Once a second, the screen turns white and a tone plays, both for a fifth of a second."""

    def __init__(self):
        super().__init__()
        self.sample_rate = RATE
        self.is_captured = False
        self.frame = 0

    def run_single_frame(self):
        self.frame += 1
        is_on = self.frame % 60 < 12
        self.colour = (255, 255, 255) if is_on else (0, 0, 0)
        per_frame = self.sample_rate / GAME_FPS
        count = int(self.frame * per_frame) - int((self.frame - 1) * per_frame)
        tone = [int(12000 * math.sin(step / 5)) if is_on else 0 for step in range(count)]
        self.sound = b"".join(struct.pack("<hh", value, value) for value in tone)

    def set_sound_captured(self, is_captured):
        self.is_captured = is_captured

    def get_sample_rate(self):
        return self.sample_rate

    def take_captured_sound(self):
        return self.sound


@unittest.skipUnless(HAS_FFMPEG and os.name == "posix", "ffmpeg is not installed")
class TestRecording(TemporaryProfiles):
    def setUp(self):
        super().setUp()
        self.video = self.profiles / "a.flv"
        self.emulator = SoundEmulator()
        patch = mock.patch.object(stream_output, "console")
        patch.start()
        self.addCleanup(patch.stop)

    def output(self, **settings) -> StreamOutput:
        config = Stream(destinations=[str(self.video)], overlay=False, resolution="720p", **settings)
        output = StreamOutput(lambda: config, self.profiles, get_sample_rate=self.emulator.get_sample_rate)
        self.addCleanup(output.stop)
        output.start()
        return output

    def play(self, output: StreamOutput, seconds: float) -> None:
        started = time.monotonic()
        for frame in range(int(seconds * GAME_FPS)):
            self.emulator.run_single_frame()
            output.on_frame(self.emulator)
            time.sleep(max(0.0, started + frame / GAME_FPS - time.monotonic()))

    def decode(self, *arguments: str) -> bytes:
        command = ["ffmpeg", "-v", "error", "-i", str(self.video), *arguments, "-"]
        return subprocess.run(command, check=True, capture_output=True).stdout

    def heard(self) -> list[int]:
        """The loudest sample of every hundredth of a second."""
        sound = self.decode("-vn", "-f", "s16le", "-ac", "1", "-ar", "8000")
        values = [abs(value) for (value,) in struct.iter_unpack("<h", sound)]
        return [max(values[start : start + 80]) for start in range(0, len(values), 80)]

    def test_picture_and_sound_belong_together(self):
        output = self.output()
        self.play(output, 6)
        output.stop()
        picture = self.decode("-an", "-vf", "crop=400:400:200:100,scale=1:1", "-f", "rawvideo", "-pix_fmt", "gray")
        flashes = [n / 30 for n in range(1, len(picture)) if picture[n] > 128 >= picture[n - 1]]
        loud = self.heard()
        tones = [n / 100 for n in range(1, len(loud)) if loud[n] > 4000 >= max(loud[max(0, n - 5) : n])]
        self.assertAlmostEqual(len(picture) / 30, len(loud) / 100, delta=0.15)
        pairs = [(flash, min(tones, key=lambda tone: abs(tone - flash))) for flash in flashes[1:]]
        self.assertGreaterEqual(len(pairs), 3)
        for flash, tone in pairs:
            # Broadcasters allow sound to be 125 ms late and 45 ms early. A busy test machine adds a bit.
            self.assertGreater(tone - flash, -0.06, pairs)
            self.assertLess(tone - flash, 0.16, pairs)

        # Without a stream, the emulator doesn't have to keep the sound.
        self.assertTrue(self.emulator.is_captured)
        output.on_frame(self.emulator)
        self.assertFalse(self.emulator.is_captured)

    def test_every_frame_rate_starts_and_has_sound(self):
        # Few frames need much sound each, and with many, ffmpeg gets little sound to start with.
        for fps, sample_rate in ((1, RATE), (5, RATE), (60, RATE), (60, 48000), (24, 96000)):
            with self.subTest(fps=fps, sample_rate=sample_rate):
                self.video.unlink(missing_ok=True)
                self.emulator.sample_rate = sample_rate
                with mock.patch.object(stream_output, "LIVE_AFTER_SECONDS", 1):
                    output = self.output(fps=fps)
                    self.play(output, 4)
                    self.assertEqual(("live", 0), (output.status()["state"], output.status()["restarts"]))
                    output.stop()
                self.assertGreater(max(self.heard()), 4000)

    def test_a_silent_stream(self):
        for reason, can_pass_pipes, settings in (("turned off", True, {"sound": False}), ("Windows", False, {})):
            with self.subTest(reason), mock.patch.object(stream_output, "CAN_PASS_PIPES", can_pass_pipes):
                self.video.unlink(missing_ok=True)
                output = self.output(**settings)
                self.play(output, 2)
                output.stop()
                self.assertFalse(self.emulator.is_captured)
                self.assertEqual(0, max(self.heard()))

    def test_another_sound_device_starts_ffmpeg_again(self):
        with mock.patch.object(stream_output, "RETRY_DELAYS", (0.1,)):
            output = self.output()
            self.play(output, 1)
            self.emulator.sample_rate = 48000
            self.play(output, 1.5)
            self.assertEqual(1, output.status()["restarts"])
            self.assertEqual(48000, output._sound.sample_rate)
            output.stop()


if __name__ == "__main__":
    unittest.main()
