"""Error messages when the bot can't start or can't run a mode: printed once, and saying what to do."""

import sys
import unittest
from unittest import mock

from modules.exceptions import PrettyException


class TestExceptionHook(unittest.TestCase):
    def setUp(self):
        from modules.context import context

        patch = mock.patch.object(context, "debug", False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_other_exceptions_go_to_the_default_hook_once(self):
        from modules.exceptions_hook import exception_hook

        error = RuntimeError("boom")
        with mock.patch.object(sys, "__excepthook__") as default_hook:
            # Raising from inside the hook made Python print the exception twice.
            exception_hook(RuntimeError, error, None)
        default_hook.assert_called_once_with(RuntimeError, error, None)

    def test_pretty_exceptions_are_printed_and_exit(self):
        from modules import exceptions_hook

        with mock.patch.object(exceptions_hook, "console") as console, self.assertRaises(SystemExit) as exit_info:
            exceptions_hook.exception_hook(PrettyException, PrettyException("Nope"), None)
        self.assertIn("Nope", console.print.call_args.args[0])
        self.assertEqual(exit_info.exception.code, 1)

    def test_in_debug_mode_pretty_exceptions_get_a_traceback(self):
        from modules.context import context
        from modules.exceptions_hook import exception_hook

        error = PrettyException("Nope")
        with mock.patch.object(context, "debug", True), mock.patch.object(sys, "__excepthook__") as default_hook:
            exception_hook(PrettyException, error, None)
        default_hook.assert_called_once_with(PrettyException, error, None)


class TestModesNeedALoadedSave(unittest.TestCase):
    def test_title_screen(self):
        from modules.modes import BotModeError
        from modules.modes.gen2 import _util

        with mock.patch.object(_util, "game_has_started", return_value=False):
            with self.assertRaises(BotModeError) as error:
                _util.assert_game_has_started("Spin")
        self.assertIn("No save is loaded yet", str(error.exception))
        self.assertIn("start Spin again", str(error.exception))
        with mock.patch.object(_util, "game_has_started", return_value=True):
            _util.assert_game_has_started("Spin")

    def test_every_overworld_mode_checks_first(self):
        from modules.modes import BotModeError
        from modules.modes.gen2 import _util, get_gen1_bot_modes, get_gen2_bot_modes

        # Soft Resets and Catch and Check Stats load the save themselves, and Start the Game starts a new one.
        modes = {
            mode
            for mode in [*get_gen2_bot_modes(), *get_gen1_bot_modes()]
            if mode.name() not in ("Soft Resets", "Catch and Check Stats", "Start the Game")
        }
        # Spin, Training, Fishing, Headbutt Rock Smash and Money Maker; Gen 1 has its own Fishing.
        self.assertEqual(len(modes), 7)
        # The check comes first, before the mode reads the party (which is still empty.)
        with mock.patch.object(_util, "game_has_started", return_value=False):
            for mode in modes:
                with self.assertRaises(BotModeError, msg=mode.name()) as error:
                    next(mode().run())
                self.assertIn("No save is loaded yet", str(error.exception), mode.name())


if __name__ == "__main__":
    unittest.main()
