"""
How the emulator holds the emulation speed. With audio, playing back the game's samples paces it
(fewer samples per frame at higher speeds); without audio, it sleeps until the next frame is due.

Uses a tiny generated Game Boy ROM (an endless loop) and a fake sound device, so it needs
libmgba-py but no real ROM and no audio hardware.
"""

import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.test_smoke import requires_libmgba

NINTENDO_LOGO = bytes.fromhex(
    "CEED6666CC0D000B03730083000C000D0008111F8889000EDCCC6EE6DDDDD999BBBB67636E0EECCCDDDC999FBBB9333E"
)


class FakeStream:
    def __init__(self, channels, samplerate, dtype):
        self.samplerate = samplerate
        self.fail_next_write = False
        self.samples_written = 0

    def start(self):
        pass

    def stop(self, ignore_errors=False):
        pass

    def close(self, ignore_errors=False):
        pass

    def write(self, data):
        if self.fail_next_write:
            self.fail_next_write = False
            raise RuntimeError("the audio device went away")
        self.samples_written += len(data) // 4


FAKE_SOUNDDEVICE = types.SimpleNamespace(
    query_devices=lambda device=None, kind=None: {"default_samplerate": 48000, "max_output_channels": 2},
    default=types.SimpleNamespace(device=None),
    RawOutputStream=FakeStream,
    PortAudioError=RuntimeError,
)


class FakeClock:
    """`time.perf_counter()` and `time.sleep()` that only move when slept, plus a fixed oversleep."""

    def __init__(self, oversleep: float = 0.0):
        self.now = 1000.0
        self.oversleep = oversleep

    def perf_counter(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds + self.oversleep


@requires_libmgba
class TestEmulationSpeed(unittest.TestCase):
    def make_emulator(self, sounddevice):
        from modules import libmgba

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        work = Path(directory.name)
        rom = bytearray(0x8000)
        rom[0x100:0x104] = bytes([0x00, 0xC3, 0x50, 0x01])  # nop; jp $0150
        rom[0x104:0x134] = NINTENDO_LOGO
        rom[0x134:0x13F] = b"SPEEDTEST\x00\x00"
        rom[0x150:0x152] = bytes([0x18, 0xFE])  # jr -2
        (work / "test.gb").write_bytes(bytes(rom))
        profile = types.SimpleNamespace(rom=types.SimpleNamespace(file=work / "test.gb"), path=work)
        with mock.patch.object(libmgba, "sounddevice", sounddevice), mock.patch.object(libmgba, "console"):
            emulator = libmgba.LibmgbaEmulator(profile, lambda: None, is_test_run=True)
        patch = mock.patch.object(libmgba, "sounddevice", sounddevice)
        patch.start()
        self.addCleanup(patch.stop)
        # libmgba keeps the ROM file open until the core is freed, and Windows can't delete an open
        # file. Cleanups run last-in first-out, so this runs before the directory is deleted.
        self.addCleanup(self._free_emulator, emulator.__dict__)
        return emulator

    @staticmethod
    def _free_emulator(emulator_attributes: dict) -> None:
        import gc

        emulator_attributes.clear()
        gc.collect()

    @staticmethod
    def set_speed(emulator, speed):
        # What `context.emulation_speed = speed` does.
        if speed == 0:
            emulator.set_throttle(False)
        else:
            emulator.set_throttle(True)
            emulator.set_speed_factor(speed)

    @staticmethod
    def samples_per_frame(emulator, frames=240) -> float:
        """What the sound device gets per frame, on average: the speed it is paced at is 1x / this."""
        for _ in range(10):
            emulator.run_single_frame()
        stream = emulator._audio_stream
        before = stream.samples_written
        for _ in range(frames):
            emulator.run_single_frame()
        return (stream.samples_written - before) / frames

    def test_higher_speed_means_fewer_samples_per_frame(self):
        emulator = self.make_emulator(FAKE_SOUNDDEVICE)
        at_1x = self.samples_per_frame(emulator)
        self.set_speed(emulator, 8)
        at_8x = self.samples_per_frame(emulator)
        self.assertAlmostEqual(at_1x / 8, at_8x, delta=1)

    def test_speed_survives_an_audio_error(self):
        from modules import libmgba

        emulator = self.make_emulator(FAKE_SOUNDDEVICE)
        at_1x = self.samples_per_frame(emulator)
        self.set_speed(emulator, 8)
        emulator._audio_stream.fail_next_write = True
        with mock.patch.object(libmgba, "console"):
            emulator.run_single_frame()  # the error re-opens the audio stream
        self.assertEqual(8, emulator.get_speed_factor())
        self.assertAlmostEqual(at_1x / 8, self.samples_per_frame(emulator), delta=1)

    def test_back_from_unthrottled_keeps_the_speed(self):
        emulator = self.make_emulator(FAKE_SOUNDDEVICE)
        at_1x = self.samples_per_frame(emulator)
        self.set_speed(emulator, 4)
        self.set_speed(emulator, 0)
        self.set_speed(emulator, 4)
        self.assertAlmostEqual(at_1x / 4, self.samples_per_frame(emulator), delta=1)

    def run_frames_without_audio(self, speed, frames, oversleep=0.0) -> float:
        from modules import libmgba

        emulator = self.make_emulator(None)
        self.assertIsNone(emulator._audio_stream)
        self.set_speed(emulator, speed)
        clock = FakeClock(oversleep)
        with mock.patch.object(libmgba.time, "perf_counter", clock.perf_counter), mock.patch.object(
            libmgba.time, "sleep", clock.sleep
        ):
            emulator.run_single_frame()  # starts the schedule
            start = clock.now
            for _ in range(frames):
                emulator.run_single_frame()
            return clock.now - start

    def test_without_audio_every_speed_is_kept(self):
        from modules.libmgba import GB_FRAMES_PER_SECOND

        for speed in (1, 2, 8, 32):
            with self.subTest(speed=speed):
                elapsed = self.run_frames_without_audio(speed, frames=600)
                self.assertAlmostEqual(600 / (GB_FRAMES_PER_SECOND * speed), elapsed, places=6)

    def test_late_wake_ups_do_not_add_up(self):
        from modules.libmgba import GB_FRAMES_PER_SECOND

        # Each sleep() wakes up 0.2 ms late. Measured frame by frame, that made 32x run at about 28x.
        elapsed = self.run_frames_without_audio(32, frames=1920, oversleep=0.0002)
        expected = 1920 / (GB_FRAMES_PER_SECOND * 32)
        self.assertLess(abs(elapsed - expected), 0.001)


if __name__ == "__main__":
    unittest.main()
