"""
Changing the bot mode while one is running (bot window, HTTP API, dashboard): the new mode must take
over on the next frame, also when switching straight from one mode to another without Manual.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.context import BotContext
from modules.modes import BotMode


class FakeEmulator:
    def __init__(self):
        self.held_buttons_resets = 0

    def reset_held_buttons(self):
        self.held_buttons_resets += 1

    def get_speed_factor(self):
        return 1.0

    def get_throttle(self):
        return True

    def set_throttle(self, throttle):
        pass

    def set_speed_factor(self, speed):
        pass

    def set_video_enabled(self, video_on):
        pass


def make_mode(mode_name: str, runs: list[str]):
    class FakeMode(BotMode):
        @staticmethod
        def name() -> str:
            return mode_name

        def run(self):
            while True:
                runs.append(mode_name)
                yield

    return FakeMode


class TestBotModeSwitching(unittest.TestCase):
    def setUp(self):
        import modules.main

        self.main = modules.main
        self.runs: list[str] = []
        self.modes = {name: make_mode(name, self.runs) for name in ("Soft Resets", "Fishing")}
        self.context = BotContext()
        self.context.emulator = FakeEmulator()
        self.context.profile = SimpleNamespace(rom=SimpleNamespace(game_name="Pokémon Crystal"))
        for patch in (
            mock.patch.object(modules.main, "context", self.context),
            mock.patch.object(modules.main, "get_bot_mode_by_name", self.modes.get),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_frames(self, count: int = 1) -> None:
        """What the main loop does with the bot mode in each frame."""
        for _ in range(count):
            self.main.prepare_bot_mode()
            if self.context.bot_mode == "Manual":
                self.context.controller_stack = []
            if len(self.context.controller_stack) > 0:
                next(self.context.controller_stack[-1])

    def test_switch_while_calling_or_travelling_requires_manual_handoff(self):
        from modules.modes.gen2.spin import Gen2SpinMode

        for returning in (False, True):
            mode = Gen2SpinMode()
            mode.rematch_round.running = not returning
            mode._returning_to_spot = returning
            self.context.bot_mode_instance = mode
            self.context.controller_stack = [mode.run()]
            self.context.bot_mode = "Fishing"
            self.run_frames()
            self.assertEqual(self.context.bot_mode, "Manual")
            self.assertEqual(self.context.controller_stack, [])
            self.assertIn("hunting spot", self.context.message)
            self.assertEqual(self.runs, [])

    def test_switching_straight_to_another_mode_starts_it(self):
        self.context.bot_mode = "Soft Resets"
        self.run_frames(2)
        self.context.bot_mode = "Fishing"
        self.run_frames(2)
        self.assertEqual(self.runs, ["Soft Resets", "Soft Resets", "Fishing", "Fishing"])
        self.assertEqual(self.context.bot_mode_instance.name(), "Fishing")
        self.assertEqual(len(self.context.controller_stack), 1)
        self.assertEqual(self.context.emulator.held_buttons_resets, 1)

    def test_a_battle_handler_of_the_old_mode_is_dropped_too(self):
        self.context.bot_mode = "Soft Resets"
        self.run_frames()

        def battle_handler():
            while True:
                self.runs.append("battle handler")
                yield

        # The battle listener pushes its handler on top of the mode's generator.
        self.context.controller_stack.append(battle_handler())
        self.run_frames()
        self.context.bot_mode = "Fishing"
        self.run_frames()
        self.assertEqual(self.runs, ["Soft Resets", "battle handler", "Fishing"])

    def test_the_running_mode_and_its_battle_handler_carry_on(self):
        self.context.bot_mode = "Soft Resets"
        self.run_frames()
        mode_generator = self.context.controller_stack[0]
        self.context.controller_stack.append(iter([None, None]))
        self.run_frames(2)
        self.assertIs(self.context.controller_stack[0], mode_generator)
        self.assertEqual(len(self.context.controller_stack), 2)
        self.assertEqual(self.context.emulator.held_buttons_resets, 0)

    def test_going_through_manual_still_works(self):
        self.context.bot_mode = "Soft Resets"
        self.run_frames()
        self.context.set_manual_mode(enable_video_and_slow_down=False)
        self.run_frames()
        self.context.bot_mode = "Fishing"
        self.run_frames()
        self.assertEqual(self.runs, ["Soft Resets", "Fishing"])

    def test_a_mode_the_game_does_not_have_switches_to_manual(self):
        self.context.bot_mode = "Headbutt"
        with (
            mock.patch.object(self.main, "console"),
            mock.patch("modules.gui.desktop_notification.desktop_notification"),
        ):
            self.run_frames()
        self.assertEqual(self.context.bot_mode, "Manual")
        self.assertEqual(self.context.controller_stack, [])
        self.assertIn("has no 'Headbutt' mode", self.context.message)


if __name__ == "__main__":
    unittest.main()
