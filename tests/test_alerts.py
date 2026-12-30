"""Alerts after a stop, the watchdog for systemd, and noticing a hunt that does not get anywhere."""

import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from modules import alerts, hunt_monitor, service_failure
from modules.context import context
from modules.last_run import save_last_run
from modules.modes import StuckError
from modules.watchdog import Watchdog


class TestAlerts(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sent = []

    def send(self, text, on_delivered):
        self.sent.append((text, on_delivered))
        return True

    def test_an_alert_waits_until_it_has_arrived(self):
        alerts.add_alert(self.profile, "Box full", "It has stopped.", self.send, "1")
        # The bot ends before Discord has answered.
        alerts.send_waiting_alerts(self.profile, self.send)
        self.assertEqual(["It has stopped."] * 2, [text for text, _ in self.sent])
        self.assertTrue(alerts.alert_for_dashboard(self.profile)["is_waiting"])
        self.sent[-1][1]()
        alerts.send_waiting_alerts(self.profile, self.send)
        self.assertEqual(2, len(self.sent))
        self.assertEqual(
            ("Box full", False),
            tuple(alerts.alert_for_dashboard(self.profile)[key] for key in ("reason", "is_waiting")),
        )

    def test_nothing_waits_if_there_is_no_webhook(self):
        alerts.add_alert(self.profile, "Box full", "It has stopped.", lambda *_: False, "1")
        self.assertEqual([], alerts.read_alerts(self.profile)["waiting"])
        self.assertEqual("Box full", alerts.alert_for_dashboard(self.profile)["reason"])

    def test_resolving_is_only_done_once(self):
        alerts.add_alert(self.profile, "Box full", "It has stopped.", self.send, "1")
        self.assertEqual("Box full", alerts.resolve(self.profile)["reason"])
        self.assertIsNone(alerts.resolve(self.profile))
        self.assertIsNone(alerts.alert_for_dashboard(self.profile))

    def test_a_damaged_file_and_a_full_disk_do_no_harm(self):
        file = self.profile / alerts.ALERTS_FILE_NAME
        for content in ("no json", "[]", '{"waiting": {}, "unresolved": 1}', '{"waiting": [1, {"id": 2}]}'):
            file.write_text(content)
            self.assertEqual({"waiting": [], "unresolved": None, "last_error": None}, alerts.read_alerts(self.profile))
        with mock.patch.object(alerts, "write_atomically", side_effect=OSError("full")):
            alerts.add_alert(self.profile, "Box full", "It has stopped.", self.send, "1")
        self.assertEqual(1, len(self.sent))

    def test_the_list_does_not_grow_without_end(self):
        for number in range(30):
            alerts.add_alert(self.profile, "Error", str(number), self.send, str(number))
        waiting = alerts.read_alerts(self.profile)["waiting"]
        self.assertEqual((20, "29"), (len(waiting), waiting[-1]["text"]))


class TestServiceFailure(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_the_message_says_what_is_known(self):
        save_last_run(self.profile, "Spin", 1)
        alerts.note_error(self.profile, "The stats database is locked by another program.")
        reason, text = service_failure.describe_failure(self.profile, "exit-code")
        self.assertIn("stats database is locked", reason)
        self.assertIn("Spin mode", text)
        self.assertIn("no noted position", text)
        reason, _ = service_failure.describe_failure(self.profile, "watchdog")
        self.assertIn("did not react", reason)

    def test_a_new_profile(self):
        reason, _ = service_failure.describe_failure(self.profile, "")
        self.assertIn("log", reason)

    def test_the_program_keeps_what_it_can_not_send(self):
        with (
            mock.patch.object(service_failure, "PROFILES_DIRECTORY", self.profile.parent),
            mock.patch.object(service_failure.sys, "argv", ["", self.profile.name]),
            mock.patch.object(service_failure, "context"),
            mock.patch.object(service_failure, "send_alert", return_value=True),
            mock.patch.object(service_failure.discord_sender, "flush", return_value=False),
            mock.patch("builtins.print"),
        ):
            service_failure.main()
        self.assertEqual(1, len(alerts.read_alerts(self.profile)["waiting"]))

    def test_other_folders_are_refused(self):
        with mock.patch.object(service_failure.sys, "argv", ["", "../x"]), self.assertRaises(SystemExit):
            service_failure.main()


class TestWatchdog(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows has no such sockets")
    def test_only_a_running_main_loop_sends_heartbeats(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        address = str(Path(folder) / "notify")
        systemd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(systemd.close)
        systemd.bind(address)
        systemd.settimeout(5)
        watchdog = Watchdog(address)
        self.assertFalse(watchdog.is_alive())
        with (
            mock.patch("modules.watchdog.SECONDS_BETWEEN_HEARTBEATS", 0.05),
            mock.patch("modules.watchdog.SECONDS_UNTIL_STALE", 0.3),
            mock.patch("modules.watchdog._print_stacks_on_abort"),
        ):
            watchdog.on_frame()
            self.assertEqual(b"READY=1", systemd.recv(100))
            self.assertEqual(b"WATCHDOG=1", systemd.recv(100))
            # The main loop hangs from now on.
            time.sleep(0.5)
            systemd.settimeout(0.3)
            with self.assertRaises(TimeoutError):
                while True:
                    systemd.recv(100)
            watchdog.on_frame()
            self.assertEqual(b"WATCHDOG=1", systemd.recv(100))
            # Ends the thread's messages before the socket is gone.
            watchdog._last_frame = 0

    def test_without_systemd_there_is_no_thread(self):
        watchdog = Watchdog(None)
        with mock.patch("threading.Thread") as thread:
            watchdog.on_frame()
        thread.assert_not_called()


class TestHuntMonitor(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(context, "_current_bot_mode", "Spin"))
        self.resumed = self.enterContext(mock.patch.object(type(context), "on_hunt_resumed"))
        self.view = ("place", "screen 1")
        self.monitor = hunt_monitor.HuntMonitor(lambda: self.view)
        self.mode = mock.Mock(may_restart_after_error=True, can_resume_from_here=True, is_waiting=False)

    def run_frames(self, count: int, change=None):
        for frame in range(count):
            if change is not None:
                self.view = change(frame)
            self.monitor.on_frame(self.mode)

    def test_the_same_prompt_forever_is_noticed(self):
        with self.assertRaises(StuckError):
            self.run_frames(40_000)

    def test_a_menu_that_opens_and_closes_is_noticed(self):
        with self.assertRaises(StuckError):
            self.run_frames(40_000, lambda frame: ("place", f"screen {frame // 100 % 5}"))

    def test_walking_back_and_forth_without_encounters_is_fine(self):
        self.run_frames(80_000, lambda frame: (frame // 100 % 2, "grass"))

    def test_a_long_battle_is_fine(self):
        self.run_frames(80_000, lambda frame: ("battle", f"text {frame // 2000}"))

    def test_waiting_on_purpose_and_manual_mode_are_fine(self):
        self.mode.is_waiting = True
        self.run_frames(80_000)
        self.mode.is_waiting = False
        with mock.patch.object(context, "_current_bot_mode", "Manual"):
            self.run_frames(80_000)

    def test_a_hunt_counts_as_resumed_after_a_minute(self):
        with mock.patch.object(hunt_monitor.time, "monotonic") as clock:
            clock.return_value = 0
            self.run_frames(100)
            self.resumed.assert_not_called()
            clock.return_value = 61
            self.run_frames(200)
        self.resumed.assert_called_once()

    def test_what_it_reads_from_the_game_can_be_compared(self):
        memory = {"wPlayerDirection": bytearray(1), "wTilemap": bytearray(360)}
        with (
            mock.patch.object(hunt_monitor, "context") as bot,
            mock.patch.object(hunt_monitor, "read_symbol", side_effect=lambda name, size: memory[name]),
            mock.patch("modules.modes.gen2._util.get_battle_mode", return_value=0),
            mock.patch("modules.modes.gen2._util.get_player_coordinates", return_value=(24, 3, 1, 2)),
        ):
            bot.rom.is_gen1 = False
            bot.stats.get_global_stats.return_value.totals.total_encounters = 5
            before = hunt_monitor._look_at_game()
            hash(before)
            memory["wTilemap"][0] = 1
            after = hunt_monitor._look_at_game()
        self.assertEqual((True, False), (before[0] == after[0], before[1] == after[1]))

    def test_only_a_few_tries_and_only_at_a_safe_spot(self):
        with (
            mock.patch.object(hunt_monitor, "console"),
            mock.patch.object(hunt_monitor, "_is_at_safe_spot", return_value=False) as is_safe,
            mock.patch.object(hunt_monitor.time, "monotonic", return_value=0) as clock,
        ):
            self.assertFalse(self.monitor.may_try_again(self.mode))
            is_safe.return_value = True
            self.assertEqual([True] * 3 + [False], [self.monitor.may_try_again(self.mode) for _ in range(4)])
            clock.return_value = 3601
            self.mode.may_restart_after_error = False
            self.assertFalse(self.monitor.may_try_again(self.mode))
            self.mode.may_restart_after_error = True
            self.assertTrue(self.monitor.may_try_again(self.mode))

    def test_a_safe_spot(self):
        recovery = mock.Mock(encounter=None)
        with (
            mock.patch("modules.modes.gen2._util.get_battle_mode", return_value=0) as battle,
            mock.patch("modules.modes.gen2._navigation.player_can_move", return_value=True) as can_move,
            mock.patch("modules.recovery.running_recovery", return_value=recovery),
        ):
            self.assertTrue(hunt_monitor._is_at_safe_spot(self.mode))
            recovery.encounter = object()
            self.assertFalse(hunt_monitor._is_at_safe_spot(self.mode))
            recovery.encounter = None
            battle.return_value = 1
            self.assertFalse(hunt_monitor._is_at_safe_spot(self.mode))
            battle.return_value = 0
            can_move.side_effect = RuntimeError
            self.assertFalse(hunt_monitor._is_at_safe_spot(self.mode))


class TestErrorsInTheMainLoop(unittest.TestCase):
    def stop_or_try_again(self, is_safe: bool, **kwargs):
        from modules.main import stop_or_try_again

        monitor = mock.Mock()
        monitor.may_try_again.return_value = is_safe
        with mock.patch("modules.main.context") as bot:
            stop_or_try_again(monitor, "broken", **kwargs)
        bot.emulator.reset_held_buttons.assert_called_once()
        return bot

    def test_a_safe_error_starts_the_mode_again(self):
        bot = self.stop_or_try_again(True)
        self.assertEqual([], bot.controller_stack)
        bot.set_manual_mode.assert_not_called()

    def test_other_errors_stop_the_bot(self):
        self.stop_or_try_again(False).set_manual_mode.assert_called_once()
        self.stop_or_try_again(True, may_try_again=False).set_manual_mode.assert_called_once()


if __name__ == "__main__":
    unittest.main()
