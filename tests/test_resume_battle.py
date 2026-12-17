"""
Starting the bot from a save state made in the middle of a battle, e.g. after the opponent has fainted
but before the last texts were confirmed. The battle intro and the battle menu never come up then, so
the battle listener has to carry on by itself.
"""

import unittest
from unittest import mock

from modules.context import BotContext
from modules.modes.gen2 import _battle, _listeners
from modules.modes.gen2._listeners import BATTLE_MODE_TRAINER, BATTLE_MODE_WILD, Gen2BattleListener


class TestResumeBattle(unittest.TestCase):
    def setUp(self):
        self.battle_mode = BATTLE_MODE_WILD
        self.intro_visible = False
        self.menu_cursor = None
        self.context = BotContext()
        self.context._current_bot_mode = "Spin"
        self.context.set_manual_mode = mock.Mock()
        self.listener = Gen2BattleListener()
        for patch in (
            mock.patch.object(_listeners, "context", self.context),
            mock.patch.object(_listeners, "get_battle_mode", lambda: self.battle_mode),
            mock.patch.object(_listeners, "is_battle_intro_text_visible", lambda: self.intro_visible),
            mock.patch.object(_listeners, "get_battle_menu_cursor", lambda: self.menu_cursor),
            mock.patch.object(Gen2BattleListener, "_handle_wild_encounter"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_frames(self, count: int) -> None:
        for _ in range(count):
            self.listener.handle_frame(mock.Mock(), mock.Mock())

    def handler_names(self) -> list[str]:
        return [handler.__name__ for handler in self.context.controller_stack]

    def test_resumes_a_battle_without_intro_or_menu(self):
        self.run_frames(Gen2BattleListener.FRAMES_UNTIL_RESUME)
        self.assertEqual(self.handler_names(), [])
        self.run_frames(100)
        self.assertEqual(self.handler_names(), ["resume_wild_battle"])

    def test_leaves_a_battle_that_starts_normally_alone(self):
        self.run_frames(300)
        self.intro_visible = True
        self.run_frames(1)
        self.intro_visible = False
        self.run_frames(2 * Gen2BattleListener.FRAMES_UNTIL_RESUME)
        self.listener._handle_wild_encounter.assert_called_once()
        self.assertEqual(self.handler_names(), [])

    def test_the_battle_menu_is_handled_as_usual_after_resuming(self):
        self.run_frames(Gen2BattleListener.FRAMES_UNTIL_RESUME + 1)
        self.menu_cursor = "FIGHT"
        self.run_frames(2)
        self.listener._handle_wild_encounter.assert_called_once()

    def test_does_nothing_in_manual_mode_until_a_mode_is_started(self):
        self.context._current_bot_mode = "Manual"
        self.run_frames(2 * Gen2BattleListener.FRAMES_UNTIL_RESUME)
        self.assertEqual(self.handler_names(), [])
        self.context._current_bot_mode = "Spin"
        self.run_frames(1)
        self.assertEqual(self.handler_names(), ["resume_wild_battle"])

    def test_starts_again_if_changing_the_mode_dropped_the_handler(self):
        self.run_frames(Gen2BattleListener.FRAMES_UNTIL_RESUME + 1)
        self.context.controller_stack = []
        self.run_frames(2)
        self.assertEqual(self.handler_names(), ["resume_wild_battle"])

    def test_switches_to_manual_mode_in_a_trainer_battle(self):
        self.battle_mode = BATTLE_MODE_TRAINER
        self.run_frames(Gen2BattleListener.FRAMES_UNTIL_RESUME + 1)
        self.context.set_manual_mode.assert_called_once()
        self.assertEqual(self.handler_names(), [])


class TestResumeHandler(unittest.TestCase):
    def test_stops_at_the_battle_menu(self):
        # The menu belongs to the battle listener (which may flee, fight, catch or leave it alone.)
        context = BotContext()
        context.emulator = mock.Mock()
        with (
            mock.patch.object(_battle, "context", context),
            mock.patch.object(_battle, "get_battle_mode", lambda: 1),
            mock.patch.object(_battle, "get_battle_menu_cursor", lambda: "FIGHT"),
        ):
            self.assertEqual(list(_battle.resume_wild_battle()), [])
        context.emulator.press_button.assert_not_called()


if __name__ == "__main__":
    unittest.main()
