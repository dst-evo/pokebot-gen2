"""
Looking at a gift Pokémon's stats screen (`modules/modes/gen2/_stats_screen.py`) before resetting:
reading the screen, and that the soft reset modes go there. None of these need a ROM.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.modes.gen2 import _stats_screen, soft_resets
from modules.modes.gen2._stats_screen import TILE_SHINY_ICON, is_shiny_icon_visible, is_stats_screen_of

# Gen 2 tiles: "A" is $80, a space $7F.
BLANK_ROW = bytes([0x7F] * 20)


def text(string: str) -> bytes:
    return bytes(0x80 + ord(character) - ord("A") for character in string)


def tilemap(rows: dict[int, bytes]) -> list[bytes]:
    return [rows.get(index, BLANK_ROW) for index in range(18)]


def put(row: bytes, column: int, content: bytes) -> bytes:
    return row[:column] + content + row[column + len(content) :]


def run(generator):
    try:
        while True:
            next(generator)
    except StopIteration as stop:
        return stop.value


class TestReadingTheScreen(unittest.TestCase):
    def setUp(self):
        from modules.game import _prepare_character_tables, set_rom
        from tests.gen2_fixtures import crystal_rom

        _prepare_character_tables()
        set_rom(crystal_rom())

    def test_shiny_icon(self):
        shiny = tilemap({0: put(BLANK_ROW, 19, bytes([TILE_SHINY_ICON]))})
        with mock.patch.object(_stats_screen, "get_tilemap", lambda: shiny):
            self.assertTrue(is_shiny_icon_visible())
        with mock.patch.object(_stats_screen, "get_tilemap", lambda: tilemap({})):
            self.assertFalse(is_shiny_icon_visible())

    def test_stats_screen_shows_the_name_right_of_the_picture(self):
        screen = tilemap({2: put(BLANK_ROW, 8, text("CYNDAQUIL"))})
        with (
            mock.patch.object(_stats_screen, "get_tilemap", lambda: screen),
            mock.patch.object(_stats_screen, "find_text_on_screen", lambda *args: None),
        ):
            self.assertTrue(is_stats_screen_of("CYNDAQUIL"))
            self.assertFalse(is_stats_screen_of("TOTODILE"))

    def test_party_menu_is_not_the_stats_screen(self):
        # The party menu lists the names at column 3.
        screen = tilemap({1: put(BLANK_ROW, 3, text("CYNDAQUIL"))})
        with (
            mock.patch.object(_stats_screen, "get_tilemap", lambda: screen),
            mock.patch.object(_stats_screen, "find_text_on_screen", lambda *args: None),
        ):
            self.assertFalse(is_stats_screen_of("CYNDAQUIL"))


class TestSelectingStats(unittest.TestCase):
    """The submenu can miss an A press (it shows its cursor before it reads the buttons.)"""

    def select(self, missed_presses: int) -> tuple[bool, int]:
        presses = 0

        def select_menu_entry(_text):
            nonlocal presses
            presses += 1
            return True
            yield

        def submenu_is_open(_text, *_args):
            return (6, 8) if presses <= missed_presses else None

        with (
            mock.patch.object(_stats_screen, "select_menu_entry", select_menu_entry),
            mock.patch.object(_stats_screen, "find_text_on_screen", submenu_is_open),
            mock.patch.object(_stats_screen, "is_stats_screen_of", lambda _name: presses > missed_presses),
        ):
            return run(_stats_screen._select_stats("CYNDAQUIL")), presses

    def test_presses_a_once_if_the_submenu_closes(self):
        self.assertEqual(self.select(missed_presses=0), (True, 1))

    def test_presses_a_again_if_the_press_was_missed(self):
        self.assertEqual(self.select(missed_presses=2), (True, 3))

    def test_gives_up_if_the_submenu_never_closes(self):
        self.assertEqual(self.select(missed_presses=100), (False, _stats_screen.STATS_ATTEMPTS))


class TestSoftResetsLookAtTheGift(unittest.TestCase):
    def check_gift(self, is_gen1: bool, in_box: bool, is_egg: bool) -> list:
        gift = SimpleNamespace(is_shiny=False, is_egg=is_egg)
        looked_at = []

        def read_gift(_in_box, _previous_box):
            return gift
            yield

        def look(party_index, is_shiny):
            looked_at.append((party_index, is_shiny))
            return False
            yield

        fake_context = SimpleNamespace(rom=SimpleNamespace(is_gen1=is_gen1))
        with (
            mock.patch.object(soft_resets, "context", fake_context),
            mock.patch.object(soft_resets, "read_gift_pokemon_when_complete", read_gift),
            mock.patch.object(soft_resets, "check_gift_on_stats_screen", look),
            mock.patch.object(soft_resets, "get_party_count", lambda: 2),
            mock.patch.object(soft_resets.EncounterInfo, "create", lambda *args: None),
            mock.patch.object(soft_resets, "handle_encounter") as handle_encounter,
        ):
            run(soft_resets.Gen2SoftResetsMode._check_gift_pokemon(in_box))
            # The DVs in memory still decide.
            handle_encounter.assert_called_once()
        return looked_at

    def test_gen2_party_gift_is_looked_at(self):
        self.assertEqual(self.check_gift(is_gen1=False, in_box=False, is_egg=False), [(1, False)])

    def test_eggs_gen1_and_pc_gifts_are_not(self):
        self.assertEqual(self.check_gift(is_gen1=False, in_box=False, is_egg=True), [])
        self.assertEqual(self.check_gift(is_gen1=False, in_box=True, is_egg=False), [])
        self.assertEqual(self.check_gift(is_gen1=True, in_box=False, is_egg=False), [])


if __name__ == "__main__":
    unittest.main()
