"""
Tests for finding and loading profiles (modules/profiles.py): one that cannot be played must not hide the
others. These do not need a ROM: a header stands in for one.

Run with: python -m unittest tests.test_profiles
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import modules.profiles as profiles
import modules.roms as roms
from modules.exceptions import PrettyException


def rom_bytes(title: bytes) -> bytes:
    data = bytearray(0x8000)
    data[0x104:0x108] = b"\xce\xed\x66\x66"  # start of the Nintendo logo
    data[0x134 : 0x134 + len(title)] = title
    data[0x13F:0x143] = b"BYTE"
    return bytes(data)


class TestListingProfiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profiles = Path(folder.name) / "profiles"
        self.roms = Path(folder.name) / "roms"
        self.profiles.mkdir()
        self.roms.mkdir()
        (self.roms / "crystal.gbc").write_bytes(rom_bytes(b"PM_CRYSTAL"))
        self.output = mock.Mock()
        roms.rom_cache.clear()
        self.addCleanup(roms.rom_cache.clear)
        for patcher in (
            mock.patch.object(profiles, "PROFILES_DIRECTORY", self.profiles),
            mock.patch.object(profiles, "ROMS_DIRECTORY", self.roms),
            mock.patch.object(roms, "ROMS_DIRECTORY", self.roms),
            mock.patch.object(roms, "_load_custom_rom_hashes", return_value={"*"}),
            mock.patch.object(profiles, "console", self.output),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, name: str, rom_file: str = "crystal.gbc", game_code: str = "BYT"):
        (self.profiles / name).mkdir()
        (self.profiles / name / "metadata.yml").write_text(
            f"version: 1\nrom:\n  file_name: {rom_file}\n  game_code: {game_code}\n  revision: 0\n  language: E\n"
        )

    def warnings(self) -> str:
        return "\n".join(str(call.args[0]) for call in self.output.print.call_args_list)

    def test_a_missing_rom_does_not_hide_the_other_profiles(self):
        self.add("valid")
        self.add("renamed", rom_file="old name.gbc")
        self.add("missing", rom_file="gold.gbc", game_code="AAU")

        found = {profile.path.name: profile.rom.file.name for profile in profiles.list_available_profiles()}

        self.assertEqual({"valid": "crystal.gbc", "renamed": "crystal.gbc"}, found)
        self.assertIn("missing", self.warnings())
        self.assertIn("gold.gbc", self.warnings())

    def test_broken_metadata_and_an_invalid_rom_do_not_hide_the_other_profiles(self):
        self.add("valid")
        self.add("broken")
        (self.profiles / "broken" / "metadata.yml").write_text("rom: [")
        self.add("truncated", rom_file="short.gbc")
        (self.roms / "short.gbc").write_bytes(b"x")

        self.assertEqual(["valid"], [profile.path.name for profile in profiles.list_available_profiles()])
        self.assertIn("broken", self.warnings())
        self.assertIn("truncated", self.warnings())

    def test_other_folders_are_not_profiles(self):
        self.add(".copy.unfinished")
        self.add("_trash")
        (self.profiles / "notes").mkdir()
        self.assertEqual([], profiles.list_available_profiles())
        self.assertEqual("", self.warnings())

    def test_loading_a_profile_without_its_rom_names_both(self):
        self.add("missing", rom_file="gold.gbc", game_code="AAU")
        with self.assertRaises(profiles.ProfileRomMissing) as caught:
            profiles.load_profile_by_name("missing")
        self.assertIsInstance(caught.exception, PrettyException)
        self.assertIn("`gold.gbc` for the profile `missing`", str(caught.exception))

    def test_starting_the_bot_with_it_ends_with_the_reason(self):
        import pokebot

        self.add("missing", rom_file="gold.gbc", game_code="AAU")
        names = {
            "PROFILES_DIRECTORY": self.profiles,
            "ProfileRomMissing": profiles.ProfileRomMissing,
            "load_profile_by_name": profiles.load_profile_by_name,
            "InvalidROMError": roms.InvalidROMError,
        }
        errors = io.StringIO()
        with (
            mock.patch.multiple(pokebot, create=True, **names),
            mock.patch("sys.argv", ["pokebot.py", "missing", "--headless"]),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as exit_,
        ):
            pokebot.parse_arguments(["Manual"])
        self.assertEqual(1, exit_.exception.code)
        self.assertIn("gold.gbc", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
