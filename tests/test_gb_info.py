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
    "TimeFishGroups", "MapGroupPointers", "wPartyMon1",
    *(f"sBox{suffix}" for suffix in ("Count", "Species", "Mons", "MonNicknames")),
    *(f"sBox{box}{suffix}" for box in range(1, 15) for suffix in ("Count", "Species", "Mons", "MonNicknames")),
]  # fmt: skip
GEN1_SYMBOLS = [
    "wPlayerName", "wRivalName", "wPlayerID", "wPlayTimeHours", "wPlayerMoney", "wPlayerCoins", "wObtainedBadges",
    "wPokedexSeen", "wPokedexOwned", "wNumBagItems", "wBagItems", "wNumBoxItems", "wBoxItems", "wCurrentBoxNum",
    "wBoxCount", "wBoxSpecies", "wBoxMons", "wBoxMonNicks", "wDayCareInUse", "wDayCareMon", "wDayCareMonName",
    "wRepelRemainingSteps", "wEventFlags", "ItemNames", "WildDataPointers", "GoodRodMons", "MapHeaderPointers", "wPartyMon1",
    *(f"sBox{box}" for box in range(1, 13)),
]  # fmt: skip
# Symbols that only some games have; `gb_info` checks the game before it uses them.
PARTIAL_SYMBOLS = {
    "wPlayerGender": ["pokecrystal.sym", "pokecrystal11.sym", "pokecrystal_au.sym"],
    "SuperRodFishingSlots": ["pokeyellow.sym"],
    "SuperRodData": ["pokered.sym", "pokeblue.sym"],
    # The Trainer page's phone list is Crystal only (its rematch tables come from pokecrystal.)
    **{
        symbol: ["pokecrystal.sym", "pokecrystal11.sym", "pokecrystal_au.sym"]
        for symbol in ("wPhoneList", "wDailyRematchFlags", "wDailyPhoneItemFlags", "wDailyPhoneTimeOfDayFlags")
    },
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

    def test_status_name(self):
        from modules.gb_info import _status_name

        self.assertIsNone(_status_name(0, 20))
        self.assertEqual("asleep", _status_name(0b011, 20))
        self.assertEqual("poisoned", _status_name(1 << 3, 20))
        self.assertEqual("burned", _status_name(1 << 4, 20))
        self.assertEqual("frozen", _status_name(1 << 5, 20))
        self.assertEqual("paralysed", _status_name(1 << 6, 20))
        # A fainted Pokémon has 0 HP, whatever its status byte says.
        self.assertEqual("fainted", _status_name(1 << 3, 0))

    def test_pokerus(self):
        from modules.gb_info import _pokerus

        self.assertIsNone(_pokerus(0))
        self.assertEqual("infected", _pokerus(0x13))
        self.assertEqual("cured", _pokerus(0x10))

    def test_balls(self):
        from modules.gb_info import _balls

        bag = {
            "items": [{"item": "POTION", "quantity": 3}],
            "poke_balls": [{"item": "POKé BALL", "quantity": 12}, {"item": "LEVEL BALL", "quantity": 1}],
        }
        pc_items = [{"item": "ULTRA BALL", "quantity": 5}, {"item": "POKé BALL", "quantity": 2}]
        self.assertEqual(
            [
                {"item": "POKé BALL", "bag": 12, "pc": 2},
                {"item": "GREAT BALL", "bag": 0, "pc": 0},
                {"item": "ULTRA BALL", "bag": 0, "pc": 5},
                {"item": "MASTER BALL", "bag": 0, "pc": 0},
                {"item": "LEVEL BALL", "bag": 1, "pc": 0},
            ],
            _balls(bag, pc_items),
        )

    def test_gen1_balls_are_with_the_other_items(self):
        from modules.gb_info import _balls

        bag = {
            "items": [{"item": "SAFARI BALL", "quantity": 30}, {"item": "GREAT BALL", "quantity": 4}],
            "poke_balls": [],
        }
        balls = {ball["item"]: ball["bag"] for ball in _balls(bag, [])}
        self.assertEqual(4, balls["GREAT BALL"])
        self.assertEqual(30, balls["SAFARI BALL"])


class TestTrainerPage(unittest.TestCase):
    def test_dashboard_passes_the_trainer_data_on(self):
        import dashboard

        self.assertIn("trainer", dashboard.BOT_API_GET)
        self.assertNotIn("trainer", dashboard.BOT_API_POST)

    def test_page_is_in_the_menu(self):
        static = REPOSITORY_ROOT / "modules" / "web" / "static"
        self.assertTrue((static / "dashboard-trainer.html").is_file())
        self.assertIn('href: "/dashboard/trainer"', (static / "dashboard-common.js").read_text(encoding="utf-8"))

    def test_every_phone_contact_has_a_name(self):
        from modules.gb_info import _OTHER_PHONE_CONTACTS
        from modules.modes.gen2._rematch_trainers import TRAINERS_BY_PHONE_ID

        # `constants/phone_constants.asm`: 1-37, without the three skipped IDs after Huey and the one after Alan.
        phone_ids = set(range(1, 38)) - {8, 9, 10, 25}
        self.assertFalse(set(_OTHER_PHONE_CONTACTS) & set(TRAINERS_BY_PHONE_ID))
        self.assertEqual(set(_OTHER_PHONE_CONTACTS) | set(TRAINERS_BY_PHONE_ID), phone_ids)
        # The Nugget callers' bits in `wDailyPhoneItemFlags` (ENGINE_BEVERLY_HAS_NUGGET, ENGINE_DEREK_HAS_NUGGET.)
        self.assertEqual(_OTHER_PHONE_CONTACTS[6], ("Pokéfan Beverly", (0, "Nugget")))
        self.assertEqual(_OTHER_PHONE_CONTACTS[28], ("Pokéfan Derek", (6, "Nugget")))


if __name__ == "__main__":
    unittest.main()
