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

from modules.save_state_file import (
    SaveStateError,
    emulator_state,
    has_save_in_state_file,
    save_in_state_file,
    state_from_png,
)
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
        profile = types.SimpleNamespace(
            rom=types.SimpleNamespace(file=self.work / "test.gb", is_gen1=False, is_crystal=True), path=self.work
        )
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

    def test_desktop_and_dashboard_accept_the_same_emulator_outputs(self):
        from modules.save_import import MigrationError, guess_rom_from_save_state
        from modules.save_state_file import classify_save

        rom = self.emulator._profile.rom
        self.emulator.create_save_state()
        png = (self.work / "current_state.ss1").read_bytes()
        for content in (png, emulator_state(png)):
            self.assertEqual(classify_save(content, rom.file, "state.ss1"), "state")
            self.assertEqual(guess_rom_from_save_state(io.BytesIO(content), rom), (rom, content, None))
        for size in (32768, 32816):
            battery = bytes(size)
            self.assertEqual(guess_rom_from_save_state(io.BytesIO(battery), rom), (rom, None, battery))
        wrong = types.SimpleNamespace(file=self.work / "wrong.gb")
        wrong.file.write_bytes(b"different revision")
        with self.assertRaisesRegex(MigrationError, "another ROM"):
            guess_rom_from_save_state(io.BytesIO(png), wrong)
        with self.assertRaises(MigrationError):
            guess_rom_from_save_state(io.BytesIO(b"too short"), rom)

    def test_same_second_states_keep_their_contents(self):
        from modules.web.save_states import describe_state

        with mock.patch("modules.libmgba.time.strftime", return_value="2026-12-21_11-11-11"):
            for n in range(3):
                self.emulator.write_bytes(0xC000, bytes([n]))
                self.emulator.create_save_state("Shiny_Pidgey")
        states = list((self.work / "states").glob("*Shiny_Pidgey.ss1"))
        self.assertEqual(len(states), 3)
        values = []
        for path in states:
            self.assertEqual(describe_state(path)["shiny_species"], "Pidgey")
            self.emulator.load_save_state(path.read_bytes())
            values.append(self.emulator.read_bytes(0xC000, 1)[0])
        self.assertCountEqual(values, [0, 1, 2])

    def test_a_changed_save_is_backed_up_after_the_frame_and_only_once(self):
        saves = [bytes(0x8000), bytes(0x8000), bytes(0x7FFF) + b"1"]
        for save in saves:
            self.emulator._current_save_path.write_bytes(save)
            self.emulator._on_save_data_updated()
            # mGBA calls this in the middle of a frame. Nothing may be read or written there.
            self.assertTrue(self.emulator._save_has_changed)
            with mock.patch.object(self.emulator, "read_save_data", return_value=save):
                self.emulator._handle_changed_save()
            self.assertFalse(self.emulator._save_has_changed)
        self.assertTrue(self.emulator._background_writer.flush(5))
        self.assertCountEqual([path.read_bytes() for path in (self.work / "saves").iterdir()], saves[1:])

    def test_the_save_is_in_the_state_file(self):
        with mock.patch.object(self.emulator, "read_save_data", return_value=b"the save"):
            self.emulator.create_save_state("Test")
        (state_file,) = (self.work / "states").iterdir()
        self.assertEqual(save_in_state_file(state_file.read_bytes()), b"the save")
        self.assertTrue(has_save_in_state_file(state_file))
        self.assertIsNone(save_in_state_file(self.emulator.get_save_state()))
        state_file.write_bytes(png_with_chunks((b"gbAs", b"")))
        self.assertFalse(has_save_in_state_file(state_file))

    def test_a_refused_position_changes_nothing(self):
        from modules.recovery_files import Position

        self.emulator.write_bytes(0xC000, b"\x42")
        with self.assertRaises(SaveStateError):
            self.emulator.load_position(Position(b"\x00" * 64, b""))
        self.assertEqual(self.emulator.read_bytes(0xC000), b"\x42")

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

    def test_a_current_state_that_cannot_be_loaded_is_kept_and_reported(self):
        from modules import libmgba
        from modules.web.save_states import latest_save_states

        self.assertFalse(self.emulator.state_load_failed)
        newer_version = bytearray(self.emulator.get_save_state())
        newer_version[0] += 1
        (self.work / "current_state.ss1").write_bytes(newer_version)
        with (
            mock.patch.object(libmgba, "sounddevice", FAKE_SOUNDDEVICE),
            mock.patch.object(libmgba.atexit, "register"),
        ):
            emulator = libmgba.LibmgbaEmulator(self.emulator._profile, lambda: None)
        self.addCleanup(emulator._profile_lock.close)
        self.assertTrue(emulator.state_load_failed)
        (kept,) = (self.work / "backups" / "unreadable_states").iterdir()
        self.assertEqual(kept.read_bytes(), newer_version)
        # The dashboard must not offer it as the newest save state.
        self.assertIsNone(latest_save_states(self.work)["latest"])


if __name__ == "__main__":
    unittest.main()
