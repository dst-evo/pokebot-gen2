"""
Save state files: the emulator state is read out of the bot's PNG `.ss1` files by the bot itself, so
loading them doesn't depend on mGBA having been built with libpng (the Raspberry Pi build isn't.)
"""

import io
import tempfile
import types
import unittest
import zlib
from pathlib import Path
from unittest import mock

import PIL.Image
import PIL.PngImagePlugin

from modules.save_state_file import SaveStateError, emulator_state, state_from_png
from tests.test_emulation_speed import FAKE_SOUNDDEVICE, NINTENDO_LOGO
from tests.test_smoke import requires_libmgba


def png_with_chunks(*chunks: tuple[bytes, bytes]) -> bytes:
    """A real PNG (as `LibmgbaEmulator.create_save_state()` writes it) with extra chunks."""
    info = PIL.PngImagePlugin.PngInfo()
    for kind, data in chunks:
        info.add(kind, data)
    output = io.BytesIO()
    PIL.Image.new("RGB", (160, 144)).save(output, format="PNG", pnginfo=info)
    return output.getvalue()


class TestEmulatorState(unittest.TestCase):
    def test_a_raw_state_is_returned_as_it_is(self):
        self.assertEqual(emulator_state(b"\x01\x00\x40\x00raw state"), b"\x01\x00\x40\x00raw state")

    def test_the_state_is_unpacked_from_a_png(self):
        state = bytes(range(256)) * 280
        content = png_with_chunks((b"gbAx", b"\0" * 12), (b"gbAs", zlib.compress(state)))
        self.assertEqual(emulator_state(content), state)
        self.assertEqual(state_from_png(content), state)

    def test_a_png_without_a_state_is_refused(self):
        content = png_with_chunks()
        self.assertIsNone(state_from_png(content))
        with self.assertRaisesRegex(SaveStateError, "no save state in it"):
            emulator_state(content)

    def test_a_damaged_state_is_refused(self):
        with self.assertRaisesRegex(SaveStateError, "damaged"):
            emulator_state(png_with_chunks((b"gbAs", b"not zlib data")))


@requires_libmgba
class TestEmulatorLoadsStateFiles(unittest.TestCase):
    def setUp(self):
        from modules import libmgba

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        rom = bytearray(0x8000)
        rom[0x100:0x104] = bytes([0x00, 0xC3, 0x50, 0x01])  # nop; jp $0150
        rom[0x104:0x134] = NINTENDO_LOGO
        rom[0x134:0x13F] = b"STATETEST\x00\x00"
        rom[0x150:0x152] = bytes([0x18, 0xFE])  # jr -2
        (self.work / "test.gb").write_bytes(bytes(rom))
        profile = types.SimpleNamespace(rom=types.SimpleNamespace(file=self.work / "test.gb"), path=self.work)
        with mock.patch.object(libmgba, "sounddevice", FAKE_SOUNDDEVICE), mock.patch.object(libmgba, "console"):
            self.emulator = libmgba.LibmgbaEmulator(profile, lambda: None, is_test_run=True)
        # libmgba keeps the ROM open until the core is freed (see test_emulation_speed.)
        self.addCleanup(self._free_emulator)
        patch = mock.patch.object(libmgba, "console")
        patch.start()
        self.addCleanup(patch.stop)

    def _free_emulator(self):
        import gc

        del self.emulator
        gc.collect()

    def test_a_state_file_is_loaded(self):
        self.emulator.write_bytes(0xC000, b"\x42")
        self.emulator.create_save_state("Test")
        (state_file,) = (self.work / "states").glob("*_Test.ss1")
        self.emulator.write_bytes(0xC000, b"\x00")

        self.emulator.load_save_state(state_file.read_bytes())
        self.assertEqual(self.emulator.read_bytes(0xC000), b"\x42")

    def test_a_state_mgba_refuses_raises(self):
        with self.assertRaises(SaveStateError):
            self.emulator.load_save_state(b"\x00" * 64)


if __name__ == "__main__":
    unittest.main()
