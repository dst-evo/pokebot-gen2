import unittest
from types import SimpleNamespace
from unittest.mock import patch

from modules.config.schemas_v1 import Battle
from modules.modes.gen2 import spin


class SweetScentTests(unittest.TestCase):
    def setUp(self):
        self.table = SimpleNamespace(land_encounter_rate=5, surf_encounter_rate=10)
        self.user = SimpleNamespace(is_egg=False, has_fainted=False, index=2, moves=(230, 0, 0, 0))
        self.ctx = self.enterContext(patch.object(spin, "context"))
        self.ctx.rom.is_gen1 = False
        self.enterContext(patch.object(spin, "get_party", return_value=[self.user]))
        self.enterContext(patch.object(spin, "get_current_position", return_value=((3, 2), (5, 4))))
        self.enterContext(patch.object(spin, "get_wild_encounters_for_gb_map", return_value=(self.table, {})))
        self.enterContext(patch.object(spin, "tile_can_have_encounters", side_effect=lambda tile: tile == 8))

    def test_default_preserves_walking(self):
        self.assertIsNone(spin.sweet_scent_user(Battle().encounter_method, 8, True))

    def test_fastest_uses_rate_and_neighbors(self):
        self.assertEqual(spin.sweet_scent_user("fastest", 8, True), 2)
        self.table.land_encounter_rate = 25
        self.assertIsNone(spin.sweet_scent_user("fastest", 8, True))
        self.assertEqual(spin.sweet_scent_user("fastest", 8, False), 2)
        self.assertEqual(spin.sweet_scent_user("sweet_scent", 8, True), 2)
        self.assertEqual(spin.sweet_scent_user("fastest", 0x29, False), 2)

    def test_requires_encounters_on_this_tile(self):
        with self.assertRaises(spin.BotModeError):
            spin.sweet_scent_user("sweet_scent", 0, True)
        self.table.land_encounter_rate = 0
        with self.assertRaises(spin.BotModeError):
            spin.sweet_scent_user("sweet_scent", 8, True)

    def test_fallback_for_missing_move_and_gen1(self):
        for attr, val in (("is_egg", True), ("has_fainted", True), ("moves", (0, 0, 0, 0))):
            with patch.object(self.user, attr, val):
                self.assertIsNone(spin.sweet_scent_user("fastest", 8, True))
                with self.assertRaises(spin.BotModeError):
                    spin.sweet_scent_user("sweet_scent", 8, True)
        self.ctx.rom.is_gen1 = True
        self.assertIsNone(spin.sweet_scent_user("fastest", 8, True))
        with self.assertRaises(spin.BotModeError):
            spin.sweet_scent_user("sweet_scent", 8, True)

    def test_field_move_timeout_is_bounded(self):
        with patch.object(spin, "select_field_move", return_value=iter(())):
            with self.assertRaises(spin.BotModeError):
                list(spin.use_sweet_scent(0))
