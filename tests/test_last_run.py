"""The mode and speed the bot remembers per profile, and how the context keeps them up to date."""

import json
import tempfile
import unittest
from pathlib import Path

from modules.context import BotContext
from modules.last_run import LAST_RUN_FILE_NAME, load_last_run, save_last_run


class FakeEmulator:
    def __init__(self):
        self.speed, self.throttle = 1.0, True

    def get_speed_factor(self):
        return self.speed

    def set_speed_factor(self, speed):
        self.speed = float(speed)

    def get_throttle(self):
        return self.throttle

    def set_throttle(self, throttle):
        self.throttle = throttle

    def reset_held_buttons(self):
        pass


class FakeProfile:
    def __init__(self, path: Path):
        self.path = path


class TestLastRunFile(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.path = Path(self._directory.name)

    def tearDown(self):
        self._directory.cleanup()

    def test_round_trip(self):
        self.assertIsNone(load_last_run(self.path))
        self.assertTrue(save_last_run(self.path, "Soft Resets", 8.0))
        last_run = load_last_run(self.path)
        self.assertEqual((last_run.bot_mode, last_run.emulation_speed), ("Soft Resets", 8))
        self.assertTrue(last_run.saved_at)
        self.assertEqual(list(self.path.iterdir()), [self.path / LAST_RUN_FILE_NAME])

    def test_bad_values(self):
        self.assertFalse(save_last_run(self.path, "Spin", 7))
        self.assertFalse(save_last_run(self.path / "missing", "Spin", 8))
        for content in ("not json", "[]", '{"bot_mode": "Spin", "emulation_speed": 5}', '{"emulation_speed": 4}'):
            (self.path / LAST_RUN_FILE_NAME).write_text(content)
            self.assertIsNone(load_last_run(self.path), content)


class TestContextRemembers(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.path = Path(self._directory.name)
        self.context = BotContext()
        self.context.emulator = FakeEmulator()
        self.context.profile = FakeProfile(self.path)

    def tearDown(self):
        self._directory.cleanup()

    def saved(self):
        return json.loads((self.path / LAST_RUN_FILE_NAME).read_text())

    def test_nothing_is_saved_during_startup(self):
        self.context.emulation_speed = 8
        self.context.bot_mode = "Spin"
        self.assertFalse((self.path / LAST_RUN_FILE_NAME).exists())

    def test_changes_are_saved(self):
        self.context.remember_last_run = True
        self.context.save_last_run()
        self.assertEqual((self.saved()["bot_mode"], self.saved()["emulation_speed"]), ("Manual", 1))
        self.context.bot_mode = "Soft Resets"
        self.context.emulation_speed = 16
        self.assertEqual((self.saved()["bot_mode"], self.saved()["emulation_speed"]), ("Soft Resets", 16))
        self.context.emulation_speed = 0
        self.assertEqual(self.saved()["emulation_speed"], 0)
        # The bot switching to Manual by itself (after a shiny) is remembered too, and so is toggling back.
        self.context.set_manual_mode(enable_video_and_slow_down=False)
        self.assertEqual(self.saved()["bot_mode"], "Manual")
        self.context.toggle_manual_mode()
        self.assertEqual(self.saved()["bot_mode"], "Soft Resets")


if __name__ == "__main__":
    unittest.main()
