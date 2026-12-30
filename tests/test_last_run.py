"""The mode and speed the bot remembers per profile, and how the context keeps them up to date."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.context import BotContext
from modules.last_run import LAST_RUN_FILE_NAME, Hunt, Stop, load_last_run, save_last_run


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

    def set_video_enabled(self, enabled):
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

    def test_the_reason_for_a_stop_is_kept_until_somebody_picks_a_mode(self):
        hunt, stop = Hunt("Spin", 8), Stop("1", "The box is full.", "2026-12-30T10:00:00+01:00")
        save_last_run(self.path, "Manual", 1, hunt, stop)
        last_run = load_last_run(self.path)
        self.assertEqual((hunt, stop), (last_run.hand_back, last_run.stopped))
        # As the dashboard's Profiles page does it.
        save_last_run(self.path, "Manual", 1)
        last_run = load_last_run(self.path)
        self.assertEqual((None, None), (last_run.hand_back, last_run.stopped))

    def test_damaged_details_are_ignored(self):
        details = ('"hand_back": 1, "stopped": 2', '"hand_back": {"bot_mode": "Spin"}, "stopped": {"id": 1}')
        for text in details:
            (self.path / LAST_RUN_FILE_NAME).write_text(f'{{"bot_mode": "Manual", "emulation_speed": 1, {text}}}')
            last_run = load_last_run(self.path)
            self.assertEqual(("Manual", None, None), (last_run.bot_mode, last_run.hand_back, last_run.stopped))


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

    def test_a_stop_keeps_the_hunt_and_alerts_once(self):
        self.context.bot_mode = "Spin"
        self.context.emulation_speed = 8
        self.context.remember_last_run = True
        self.context.message = "The box is full."
        with (
            mock.patch("modules.gui.desktop_notification.desktop_notification"),
            mock.patch("modules.discord.send_alert", return_value=True) as send,
        ):
            self.context.set_manual_mode()
            self.context.set_manual_mode()
        send.assert_called_once()
        self.assertIn("The box is full.", send.call_args.args[0])
        last_run = load_last_run(self.path)
        self.assertEqual(("Manual", 1), (last_run.bot_mode, last_run.emulation_speed))
        self.assertEqual(Hunt("Spin", 8), last_run.hand_back)
        self.assertEqual("The box is full.", last_run.stopped.reason)
        with mock.patch("modules.discord.send_alert") as send:
            self.context.bot_mode = "Spin"
            send.assert_not_called()
            self.context.on_hunt_resumed()
            self.context.on_hunt_resumed()
        send.assert_called_once()
        self.assertIsNone(load_last_run(self.path).stopped)

    def test_manual_mode_that_the_user_asked_for_is_no_stop(self):
        self.context.bot_mode = "Spin"
        self.context.remember_last_run = True
        with mock.patch("modules.discord.send_alert") as send:
            self.context.set_manual_mode(enable_video_and_slow_down=False)
        send.assert_not_called()
        self.assertIsNone(load_last_run(self.path).stopped)


if __name__ == "__main__":
    unittest.main()
