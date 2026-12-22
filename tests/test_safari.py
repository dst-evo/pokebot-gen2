import unittest
from unittest.mock import patch
from modules.modes.gen2 import safari, _util


class SafariTest(unittest.TestCase):
    def test_forest_edges_block_both_directions(self):
        from modules import map_gb

        with patch.object(map_gb, "context") as ctx, patch.object(map_gb, "get_symbol", return_value=(0, 0)):
            ctx.emulator.read_bytes.side_effect = [bytes([17, 32, 5]), bytes([3, 32, 46]), bytes([255, 0, 0])]
            self.assertEqual(map_gb._gen1_blocked_pairs(3), {(32, 46), (46, 32)})

    def test_reserve(self):
        self.assertTrue(safari.can_enter(5500, 5000))
        self.assertFalse(safari.can_enter(5499, 5000))
        self.assertFalse(safari.can_enter(499, 0))

    def test_visit_end(self):
        for key in safari.AREAS.values():
            self.assertEqual(safari.visit_state(key, 10, 10, 1), "hunt")
            self.assertEqual(safari.visit_state(key, 9, 10, 1), "leave")
            self.assertEqual(safari.visit_state(key, 30, 10, 0), "hunt")
            self.assertEqual(safari.visit_state(key, 0, 10, 0), "wait")
        self.assertEqual(safari.visit_state(safari.GATE, 30, 10, 400), "enter")
        self.assertEqual(safari.visit_state(safari.CITY, 0, 10, 0), "enter")

    def test_safari_cursor(self):
        rows = [bytes(20) for _ in range(18)]
        rows[14] = bytes(
            [124, 237, 129, 128, 139, 139, 241, 249, 246, 127, 127, 127, 127, 127, 129, 128, 136, 147, 127, 124]
        )
        rows[16] = bytes(
            [124, 127, 147, 135, 145, 142, 150, 127, 145, 142, 130, 138, 127, 127, 145, 148, 141, 127, 127, 124]
        )
        with patch.object(_util, "get_tilemap", return_value=rows), patch.object(_util, "context") as ctx:
            ctx.rom.is_gen1 = True
            self.assertEqual(_util.get_battle_menu_cursor(), "BALL")
            rows[14] = bytes(20)
            self.assertIsNone(_util.get_battle_menu_cursor())
