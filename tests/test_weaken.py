import unittest
from dataclasses import replace
from unittest.mock import patch

from modules.modes.gen2 import _battle, _catch, _weaken

from modules.modes.gen2._party import PartyMon
from modules.modes.gen2._weaken import Attempts, Target, next_step


class WeakenTests(unittest.TestCase):
    lead = PartyMon(0, 123, 50, 50, 100, 0, (33, 206, 147, 86), (10, 10, 10, 10), False)
    foe = Target(90, 0, (0, 0), (33,), 20)

    def choose(self, mon=None, foe=None, attempts=Attempts(), **kwargs):
        return next_step(mon or self.lead, foe or self.foe, attempts, hp_threshold=20, **kwargs)

    def test_swipe_sleep_and_wake(self):
        self.assertEqual(self.choose(), ("move", 1))
        self.assertEqual(self.choose(foe=replace(self.foe, status=3)), ("move", 1))
        one = replace(self.foe, hp=1)
        self.assertEqual(self.choose(foe=one), ("move", 2))
        self.assertIsNone(self.choose(foe=replace(one, status=2)))
        self.assertEqual(self.choose(foe=one, attempts=Attempts(status=2)), ("move", 2))
        self.assertIsNone(self.choose(attempts=Attempts(swipes=2, status=3)))

    def test_generation_immunities_and_level_ball(self):
        self.assertEqual(self.choose(gen1=True), ("move", 2))
        self.assertEqual(self.choose(level_only=True), ("move", 2))
        self.assertEqual(self.choose(foe=replace(self.foe, types=(7, 7))), ("move", 2))
        self.assertEqual(self.choose(gen1=True, disabled=147), ("move", 3))
        self.assertIsNone(self.choose(gen1=True, disabled=147, foe=replace(self.foe, types=(4, 4))))
        self.assertIsNone(self.choose(gen1=True, foe=replace(self.foe, status=64)))

    def test_only_safe_moves_with_pp(self):
        self.assertIsNone(self.choose(replace(self.lead, pp=(10, 64, 128, 10))))
        self.assertIsNone(self.choose(replace(self.lead, moves=(33, 77, 92, 52))))
        self.assertIsNone(self.choose(replace(self.lead, current_hp=19)))
        self.assertIsNone(self.choose(replace(self.lead, status=1)))

    def test_no_extra_turn(self):
        for move in (18, 36, 38, 46, 66, 100, 120, 153, 165, 174, 195, 201):
            with self.subTest(move=move):
                self.assertIsNone(self.choose(foe=replace(self.foe, moves=(33, move))))
        for change in (dict(risky=True), dict(pp=1), dict(status=8), dict(status=16)):
            self.assertIsNone(self.choose(foe=replace(self.foe, **change)))

    def test_disobedience_can_select_an_unrelated_attack(self):
        with patch.object(_weaken, "context") as ctx, patch.object(_weaken, "read_symbol") as read:
            ctx.rom.is_gen1 = True
            read.side_effect = [bytes([0]), bytes([0, 1]), bytes(11), bytes([0, 2])]
            self.assertFalse(_weaken._will_obey(0))
            read.side_effect = [bytes([128])]
            self.assertTrue(_weaken._will_obey(0))

    def test_one_optional_switch(self):
        lead = replace(self.lead, moves=(33, 0, 0, 0))
        reserve = replace(self.lead, index=1)
        self.assertIsNone(self.choose(lead))
        self.assertEqual(self.choose(lead, reserves=[reserve]), ("switch", 1))
        self.assertIsNone(self.choose(lead, attempts=Attempts(switched=True), reserves=[reserve]))
        self.assertIsNone(self.choose(lead, reserves=[replace(reserve, is_egg=True), replace(reserve, current_hp=0)]))
        self.assertIsNone(self.choose(lead, replace(self.foe, risky=True), reserves=[reserve]))

    def test_trapped_pokemon_cannot_switch(self):
        for gen1, substatus, wrap, trapped in (
            (False, 0x80, 0, True),
            (False, 0, 3, True),
            (False, 0x7F, 0, False),
            (True, 0x80, 3, False),
        ):
            memory = {"wEnemySubStatus5": bytes([substatus]), "wPlayerWrapCount": bytes([wrap])}
            with (
                self.subTest(gen1=gen1, substatus=substatus, wrap=wrap),
                patch.object(_battle, "context") as ctx,
                patch.object(_battle, "read_symbol", side_effect=lambda name, size: memory[name]),
            ):
                ctx.rom.is_gen1 = gen1
                self.assertEqual(_battle.active_mon_is_trapped(), trapped)

    def test_refused_switch_leaves_the_party_list(self):
        for fainted in (False, True):
            pressed = []

            def press(button, frames):
                pressed.append(button)
                yield

            def send_out():
                pressed.append("replacement")
                yield
                return True

            with (
                self.subTest(fainted=fainted),
                patch.object(_catch, "context"),
                patch.object(_catch, "get_battle_mode", side_effect=[1, 0]),
                patch.object(_catch, "get_battle_menu_cursor", return_value=None),
                patch.object(_catch, "is_yes_no_menu_visible", return_value=False),
                patch.object(_catch, "_is_party_menu_visible", return_value=True),
                patch.object(_catch, "active_mon_has_fainted", return_value=fainted),
                patch.object(_catch, "get_party_count", return_value=1),
                patch.object(_catch, "get_current_box_count", return_value=0),
                patch.object(_catch, "press_and_wait", press),
                patch.object(_catch, "send_out_replacement", send_out),
                patch.object(_catch, "_stop", return_value=()),
            ):
                list(_catch.catch_wild_battle())
            self.assertEqual(pressed, ["replacement"] if fainted else ["B"])
