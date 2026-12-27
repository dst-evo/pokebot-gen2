"""
Tests for Crystal, Gold and Silver game data that the bot loads without a ROM: ROM header detection, the
pret symbol files and the Gen 2 text encoding.

Run with: python -m unittest tests.test_gen2_game_data
"""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gen2_fixtures import crystal_rom, gold_silver_rom

MODULES_PATH = Path(__file__).parent.parent / "modules"

# The Game Boy code; every symbol it looks up must exist in each Crystal, Gold and Silver symbol file, except
# for symbols that only Gen 1 code paths use (shared modes branch on `rom.is_gen1`), which
# must exist in each Gen 1 symbol file instead.
GEN2_SOURCE_FILES = [
    *MODULES_PATH.glob("*_gen2.py"),
    *(path for path in (MODULES_PATH / "modes" / "gen2").glob("*.py") if not path.stem.endswith("_gen1")),
]
GEN1_SOURCE_FILES = [
    *MODULES_PATH.glob("*_gen1.py"),
    *(MODULES_PATH / "modes" / "gen2").glob("*_gen1.py"),
]
# Symbols that only some Gen 1 games have; the code that uses them handles their absence.
# Red and Blue keep Mew's base stats apart from the other species', Yellow does not.
GEN1_PARTIAL_SYMBOLS = {"MewBaseStats": ("Red", "Blue")}
# Symbols that only Crystal code paths use (the rematch round checks `rom.is_crystal` first.)
# Gold and Silver keep the daily rematch and gift flags in a different layout.
CRYSTAL_ONLY_SYMBOLS = {
    "wDailyRematchFlags",
    "wDailyPhoneItemFlags",
    "wDailyPhoneTimeOfDayFlags",
    # The GS Ball event of the Celebi mode only exists in Crystal.
    "sGSBallFlag",
    "sGSBallFlagBackup",
    # The trainer ID setting of Start the Game, which only knows Crystal.
    "wSecretID",
}
SYMBOL_CALL = re.compile(r"\b(?:get_symbol|read_symbol|write_symbol)\(\s*\"([A-Za-z0-9_]+)\"")


def _gen1_rom(game_title: str, game_code: str, game_name: str):
    from modules.roms import ROM, ROMLanguage

    return ROM(Path("gen1.gb"), game_name, game_title, game_code, ROMLanguage.English, "01", 0)


GEN1_VARIANTS = {
    "Yellow": _gen1_rom("POKEMON YELLOW", "APS", "Pokémon Yellow"),
    "Red": _gen1_rom("POKEMON RED", "APA", "Pokémon Red"),
    "Blue": _gen1_rom("POKEMON BLUE", "APE", "Pokémon Blue"),
}

CRYSTAL_VARIANTS = {
    "rev 0": crystal_rom(revision=0),
    "rev 1": crystal_rom(revision=1),
    "Australia": crystal_rom(revision=1, australian=True),
}

GOLD_SILVER_VARIANTS = {
    "Gold": gold_silver_rom(),
    "Silver": gold_silver_rom(silver=True),
}


class TestCrystalSymbols(unittest.TestCase):
    def test_gen2_source_files_are_found(self):
        self.assertGreaterEqual(len(GEN2_SOURCE_FILES), 5)

    def test_symbols_used_by_gen2_code_exist(self):
        from modules.game import get_symbol, set_rom

        used_symbols = set()
        for file in GEN2_SOURCE_FILES:
            used_symbols.update(SYMBOL_CALL.findall(file.read_text(encoding="utf-8")))
        self.assertIn("wEnemyMon", used_symbols)

        def missing_symbols(variants: dict, symbols: set[str]) -> set[str]:
            missing = set()
            for rom in variants.values():
                set_rom(rom)
                for symbol in symbols:
                    try:
                        get_symbol(symbol)
                    except RuntimeError:
                        missing.add(symbol)
            return missing

        gen1_symbols = set()
        for file in GEN1_SOURCE_FILES:
            gen1_symbols.update(SYMBOL_CALL.findall(file.read_text(encoding="utf-8")))

        # Symbols missing from Crystal are allowed only if every Gen 1 game has them.
        not_in_crystal = missing_symbols(CRYSTAL_VARIANTS, used_symbols)
        # Gold and Silver run the same code paths as Crystal.
        self.assertLessEqual(CRYSTAL_ONLY_SYMBOLS, used_symbols - not_in_crystal)
        self.assertEqual(
            set(), missing_symbols(GOLD_SILVER_VARIANTS, used_symbols - not_in_crystal - CRYSTAL_ONLY_SYMBOLS)
        )
        self.assertEqual(
            set(), missing_symbols(GEN1_VARIANTS, (not_in_crystal | gen1_symbols) - GEN1_PARTIAL_SYMBOLS.keys())
        )
        for symbol, games in GEN1_PARTIAL_SYMBOLS.items():
            self.assertIn(symbol, gen1_symbols)
            self.assertEqual(set(), missing_symbols({game: GEN1_VARIANTS[game] for game in games}, {symbol}))
        self.assertLess(len(not_in_crystal), len(used_symbols) // 2, "Most symbols should be Crystal ones")

    def test_known_wram_addresses(self):
        from modules.game import get_symbol, get_symbol_name, set_rom

        # Addresses are encoded as (bank << 16) | address, see `_load_gen2_symbols()`.
        for variant, rom in CRYSTAL_VARIANTS.items():
            set_rom(rom)
            with self.subTest(variant=variant):
                self.assertEqual(get_symbol("wEnemyMon")[0], 0x01D206)
                self.assertEqual(get_symbol("wPartyMon1")[0], 0x01DCDF)
                self.assertEqual(get_symbol("wenemymon"), get_symbol("wEnemyMon"))
                self.assertEqual(get_symbol_name(0x01D206), "WENEMYMON")
        for variant, rom in GOLD_SILVER_VARIANTS.items():
            set_rom(rom)
            with self.subTest(variant=variant):
                self.assertEqual(get_symbol("wEnemyMon")[0], 0x01D0EF)
                self.assertEqual(get_symbol("wPartyMon1")[0], 0x01DA2A)

    def test_unknown_symbol_raises(self):
        from modules.game import get_symbol, set_rom

        set_rom(crystal_rom())
        with self.assertRaises(RuntimeError):
            get_symbol("gPlayerParty")


class TestGen2Text(unittest.TestCase):
    def setUp(self):
        from modules.game import set_rom

        set_rom(crystal_rom())

    def test_round_trip(self):
        from modules.game import decode_string, encode_string

        for text in ("GOLD", "Cyndaquil", "Hi! 123", "SILVER?"):
            with self.subTest(text=text):
                self.assertEqual(decode_string(encode_string(text)), text)

    def test_known_encoding(self):
        from modules.game import encode_string

        # pokecrystal's charmap: "A" is $80, the string terminator is $50.
        self.assertEqual(encode_string("GOLD"), bytes([0x86, 0x8E, 0x8B, 0x83, 0x50]))


def gb_rom_bytes(title: bytes, game_code: bytes = b"BYTE", revision: int = 0) -> bytes:
    data = bytearray(0x8000)
    data[0x104:0x108] = b"\xce\xed\x66\x66"  # start of the Nintendo logo
    data[0x134 : 0x134 + len(title)] = title
    data[0x13F:0x143] = game_code
    data[0x14C] = revision
    return bytes(data)


class TestRomDetection(unittest.TestCase):
    def setUp(self):
        import modules.roms

        self._directory = tempfile.TemporaryDirectory()
        self.directory = Path(self._directory.name)
        modules.roms.rom_cache.clear()

    def tearDown(self):
        import modules.roms

        modules.roms.rom_cache.clear()
        self._directory.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.directory / name
        path.write_bytes(data)
        return path

    def test_unknown_dump_is_refused(self):
        from modules.roms import InvalidROMError, load_rom_data

        with mock.patch("modules.roms._load_custom_rom_hashes", return_value=set()):
            with self.assertRaises(InvalidROMError):
                load_rom_data(self.write("crystal.gbc", gb_rom_bytes(b"PM_CRYSTAL")))

    def test_allowed_custom_crystal_rom(self):
        from modules.roms import ROMLanguage, load_rom_data

        with mock.patch("modules.roms._load_custom_rom_hashes", return_value={"*"}):
            rom = load_rom_data(self.write("crystal.gbc", gb_rom_bytes(b"PM_CRYSTAL", revision=1)))
        self.assertTrue(rom.is_crystal)
        self.assertTrue(rom.is_gen2)
        self.assertFalse(rom.is_gen3)
        self.assertEqual(rom.game_code, "BYT")
        self.assertEqual(rom.language, ROMLanguage.English)
        self.assertEqual(rom.game_name, "Unsupported Crystal (Rev 1) (E)")

    def test_gold_and_silver_are_gen2(self):
        from modules.roms import load_rom_data

        with mock.patch("modules.roms._load_custom_rom_hashes", return_value={"*"}):
            gold = load_rom_data(self.write("gold.gbc", gb_rom_bytes(b"POKEMON_GLD", b"AAUE")))
            silver = load_rom_data(self.write("silver.gbc", gb_rom_bytes(b"POKEMON_SLV", b"AAXE")))
        self.assertTrue(gold.is_gold and gold.is_gen2)
        self.assertTrue(silver.is_silver and silver.is_gen2)

    def test_other_gb_game_is_refused(self):
        from modules.roms import InvalidROMError, load_rom_data

        with mock.patch("modules.roms._load_custom_rom_hashes", return_value={"*"}):
            with self.assertRaises(InvalidROMError):
                load_rom_data(self.write("tetris.gb", gb_rom_bytes(b"TETRIS", b"\x00\x00\x00\x00")))

    def test_gba_games_are_refused(self):
        from modules.roms import InvalidROMError, load_rom_data

        header = bytearray(0x200)
        header[0xA0:0xAC] = b"POKEMON EMER"
        header[0xAC:0xB0] = b"BPEE"
        header[0xB2] = 0x96
        with mock.patch("modules.roms._load_custom_rom_hashes", return_value={"*"}):
            with self.assertRaisesRegex(InvalidROMError, "Game Boy Advance"):
                load_rom_data(self.write("emerald.gba", bytes(header)))

    def test_files_that_are_not_roms(self):
        from modules.roms import InvalidROMError, load_rom_data

        with self.assertRaises(InvalidROMError):
            load_rom_data(self.write("tiny.gbc", b"\x00" * 16))
        with self.assertRaises(InvalidROMError):
            load_rom_data(self.write("notes.txt", b"hello" * 100))

    def test_known_crystal_hashes(self):
        from modules.roms import GB_ROMS

        crystal_entries = [entry for entry in GB_ROMS.values() if entry[0].startswith("Pokémon Crystal")]
        self.assertEqual(len(crystal_entries), 3)
        gold_silver_entries = [entry[0] for entry in GB_ROMS.values() if entry[0] in ("Pokémon Gold", "Pokémon Silver")]
        self.assertEqual(sorted(gold_silver_entries), ["Pokémon Gold", "Pokémon Silver"])
        for sha1 in GB_ROMS:
            self.assertRegex(sha1, r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
