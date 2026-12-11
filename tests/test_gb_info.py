"""
Tests for the Game Boy HTTP API data (`modules/gb_info.py`) and the Game Boy event flag lists, without a ROM.

Run with: python -m unittest tests.test_gb_info
"""

import importlib.util
import tempfile
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).parent.parent
SYMBOLS_PATH = REPOSITORY_ROOT / "modules" / "data" / "symbols"

GEN2_SYMBOL_FILES = ["pokecrystal.sym", "pokecrystal11.sym", "pokecrystal_au.sym", "pokegold.sym", "pokesilver.sym"]
GEN1_SYMBOL_FILES = ["pokeyellow.sym", "pokered.sym", "pokeblue.sym"]

# Symbols that `gb_info` reads, per generation. `sBox` + `Count` etc. are built from a prefix there.
GEN2_SYMBOLS = [
    "wPlayerName", "wRivalName", "wPlayerID", "wRegisteredItem", "wGameTimeHours", "wMoney", "wCoins",
    "wJohtoBadges", "wKantoBadges", "wMomsMoney", "wPokedexSeen", "wPokedexCaught", "wTMsHMs",
    "wNumItems", "wItems", "wNumKeyItems", "wKeyItems", "wNumBalls", "wBalls", "wNumPCItems", "wPCItems",
    "wCurBox", "wBoxNames", "wDayCareMan", "wDayCareLady", "wBreedMon1", "wBreedMon1Nickname", "wBreedMon2",
    "wBreedMon2Nickname", "wStepsToEgg", "wEggMon", "wTimeOfDay", "wRepelEffect", "wEventFlags", "ItemNames",
    "JohtoGrassWildMons", "KantoGrassWildMons", "JohtoWaterWildMons", "KantoWaterWildMons", "FishGroups",
    "TimeFishGroups", "MapGroupPointers",
    *(f"sBox{suffix}" for suffix in ("Count", "Species", "Mons", "MonNicknames")),
    *(f"sBox{box}{suffix}" for box in range(1, 15) for suffix in ("Count", "Species", "Mons", "MonNicknames")),
]  # fmt: skip
GEN1_SYMBOLS = [
    "wPlayerName", "wRivalName", "wPlayerID", "wPlayTimeHours", "wPlayerMoney", "wPlayerCoins", "wObtainedBadges",
    "wPokedexSeen", "wPokedexOwned", "wNumBagItems", "wBagItems", "wNumBoxItems", "wBoxItems", "wCurrentBoxNum",
    "wBoxCount", "wBoxSpecies", "wBoxMons", "wBoxMonNicks", "wDayCareInUse", "wDayCareMon", "wDayCareMonName",
    "wRepelRemainingSteps", "wEventFlags", "ItemNames", "WildDataPointers", "GoodRodMons", "MapHeaderPointers",
    *(f"sBox{box}" for box in range(1, 13)),
]  # fmt: skip
# Symbols that only some games have; `gb_info` checks the game before it uses them.
PARTIAL_SYMBOLS = {
    "wPlayerGender": ["pokecrystal.sym", "pokecrystal11.sym", "pokecrystal_au.sym"],
    "SuperRodFishingSlots": ["pokeyellow.sym"],
    "SuperRodData": ["pokered.sym", "pokeblue.sym"],
}


def _symbol_names(file_name: str) -> set[str]:
    names = set()
    with open(SYMBOLS_PATH / file_name) as file:
        for line in file:
            parts = line.strip().split(" ", 1)
            if len(parts) == 2 and not line.startswith(";"):
                names.add(parts[1])
    return names


class TestGbInfoSymbols(unittest.TestCase):
    def test_gen2_symbols_exist(self):
        for file_name in GEN2_SYMBOL_FILES:
            names = _symbol_names(file_name)
            for symbol in GEN2_SYMBOLS:
                with self.subTest(file=file_name, symbol=symbol):
                    self.assertIn(symbol, names)

    def test_gen1_symbols_exist(self):
        for file_name in GEN1_SYMBOL_FILES:
            names = _symbol_names(file_name)
            for symbol in GEN1_SYMBOLS:
                with self.subTest(file=file_name, symbol=symbol):
                    self.assertIn(symbol, names)

    def test_partial_symbols_exist(self):
        for symbol, file_names in PARTIAL_SYMBOLS.items():
            for file_name in file_names:
                with self.subTest(file=file_name, symbol=symbol):
                    self.assertIn(symbol, _symbol_names(file_name))

    def test_symbols_listed_here_are_used(self):
        source = (REPOSITORY_ROOT / "modules" / "gb_info.py").read_text(encoding="utf-8")
        # Read through `memory.get_event_flag()` and `map_gb`/`map_gen1`/`map_gen2`, not directly.
        read_elsewhere = {"wEventFlags", "MapGroupPointers", "MapHeaderPointers"}
        for symbol in [*GEN2_SYMBOLS, *GEN1_SYMBOLS, *PARTIAL_SYMBOLS]:
            if symbol.startswith("sBox") or symbol in read_elsewhere:
                continue
            with self.subTest(symbol=symbol):
                self.assertTrue(f'"{symbol}"' in source, f"{symbol} is not used in modules/gb_info.py")


class TestGbEventFlags(unittest.TestCase):
    def test_flag_lists_load(self):
        from modules.game import _load_gb_event_flags

        for file_name in ("crystal.txt", "gold_silver.txt"):
            flags, reverse_flags = _load_gb_event_flags(file_name)
            # `InitializeEvents` sets this flag on every new game (flag 54 in pokecrystal and pokegold.)
            self.assertEqual((54 // 8, 54 % 8), flags["EVENT_INITIALIZED_EVENTS"])
            self.assertEqual("EVENT_INITIALIZED_EVENTS", reverse_flags[54])
            # wEventFlags holds 2048 flags.
            self.assertLess(max(reverse_flags), 2048)

        for file_name in ("yellow.txt", "red_blue.txt"):
            flags, reverse_flags = _load_gb_event_flags(file_name)
            self.assertEqual((0, 0), flags["EVENT_FOLLOWED_OAK_INTO_LAB"])
            self.assertIn("EVENT_BEAT_ARTICUNO", flags)
            # wEventFlags is 320 bytes long in Gen 1.
            self.assertLess(max(reverse_flags), 320 * 8)

    def test_generator_parses_const_macros(self):
        spec = importlib.util.spec_from_file_location(
            "generate_gb_event_flags", REPOSITORY_ROOT / "utility" / "generate_gb_event_flags.py"
        )
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)

        source = "\n".join(
            [
                "\tconst_def",
                "\tconst EVENT_A ; 000",
                "\tconst_skip",
                "\tconst EVENT_B",
                "\tconst_skip 3",
                "\tconst EVENT_C",
                "\tconst_next $10",
                "\tconst EVENT_D",
                "\tconst_next $20 - 2",
                "\tconst EVENT_E",
                "DEF NUM_EVENTS EQU const_value",
            ]
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "event_flags.asm"
            path.write_text(source, encoding="utf-8")
            flags = generator.parse_event_constants(path)
        self.assertEqual([(0, "EVENT_A"), (2, "EVENT_B"), (6, "EVENT_C"), (16, "EVENT_D"), (30, "EVENT_E")], flags)


class TestGbInfoHelpers(unittest.TestCase):
    def test_bcd(self):
        from modules.gb_info import _bcd

        self.assertEqual(12345, _bcd(bytes([0x01, 0x23, 0x45])))
        self.assertEqual(9999, _bcd(bytes([0x99, 0x99])))

    def test_map_names(self):
        from modules.gb_info import _pretty_name, _upper_name

        self.assertEqual("ROUTE_29", _upper_name("Route29"))
        self.assertEqual("Route 29", _pretty_name("Route29"))
        self.assertEqual("Sprout Tower 2F", _pretty_name("SproutTower2F"))
        self.assertEqual("Pokemon Center 1F", _pretty_name("PokemonCenter1F"))

    def test_badges(self):
        from modules.gb_info import JOHTO_BADGES, _badges

        self.assertEqual(["Zephyr", "Plain"], _badges(0b101, JOHTO_BADGES))


if __name__ == "__main__":
    unittest.main()
