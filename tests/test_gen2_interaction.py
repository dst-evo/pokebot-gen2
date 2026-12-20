"""
The Gen 2 interaction fixes from running the rematch round on a Crystal ROM: detecting scripts and
phone calls, starting to talk to someone, recognising a ledge jump as a successful step, choosing a
move, and recognising the Mart's item list. None of these need a ROM; their helpers are patched.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.map_gb import Direction, PathNode, PathStep
from modules.modes._interface import BotModeError
from modules.modes.gen2 import _battle, _mart, _navigation, _util


def run(gen):
    """Runs a generator to its end and returns its return value."""
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        return stop.value


class TestScriptDetection(unittest.TestCase):
    def check(self, script_running: int, script_mode: int) -> tuple[bool, bool]:
        memory = {"wScriptRunning": bytes([script_running]), "wScriptMode": bytes([script_mode])}

        def read_symbol(name: str, size: int = 0) -> bytes:
            return memory[name]

        with (
            mock.patch.object(_util, "read_symbol", read_symbol),
            mock.patch.object(_util, "context", SimpleNamespace(rom=SimpleNamespace(is_gen1=False))),
        ):
            return _util.is_script_running(), _util.is_phone_call_active()

    def test_nothing_running(self):
        self.assertEqual(self.check(0, 0), (False, False))

    def test_script_started_by_the_player(self):
        self.assertEqual(self.check(1, 1), (True, False))

    def test_phone_call(self):
        self.assertEqual(self.check(0, 1), (True, True))

    def test_script_running_without_mode(self):
        self.assertEqual(self.check(1, 0), (True, False))

    def test_no_phone_calls_in_gen1(self):
        def read_symbol(name: str, size: int = 0) -> bytes:
            raise AssertionError(f"Read {name} in Gen 1")

        with (
            mock.patch.object(_util, "read_symbol", read_symbol),
            mock.patch.object(_util, "context", SimpleNamespace(rom=SimpleNamespace(is_gen1=True))),
        ):
            self.assertFalse(_util.is_phone_call_active())


class TestStartTalking(unittest.TestCase):
    def talk(self, script_running, phone_call_active) -> tuple[mock.Mock, dict]:
        """Runs `start_talking()`. The emulator mock and the counts are also kept on `self` for when it raises."""
        emulator = mock.Mock()
        counts = {"frames": 0, "waits": 0}

        def wait_until_player_can_move(*args, **kwargs):
            counts["waits"] += 1
            yield

        with (
            mock.patch.object(_navigation, "context", SimpleNamespace(emulator=emulator)),
            mock.patch.object(_navigation, "is_script_running", lambda: script_running(counts["frames"])),
            mock.patch.object(_navigation, "is_phone_call_active", phone_call_active),
            mock.patch.object(_navigation, "wait_until_player_can_move", wait_until_player_can_move),
        ):
            try:
                for _ in _navigation.start_talking("Someone"):
                    counts["frames"] += 1
            finally:
                self.counts = counts
                self.emulator = emulator
        return emulator, counts

    def test_presses_a_every_third_frame_until_a_script_starts(self):
        emulator, counts = self.talk(lambda frames: frames >= 7, lambda: False)
        self.assertEqual(counts["frames"], 7)
        self.assertEqual(emulator.press_button.call_count, 3)
        for call in emulator.press_button.call_args_list:
            self.assertEqual(call.args, ("A",))
        self.assertEqual(counts["waits"], 0)

    def test_no_reaction(self):
        with self.assertRaises(BotModeError):
            self.talk(lambda frames: False, lambda: False)
        self.assertEqual(self.counts["frames"], 60)
        self.assertEqual(self.emulator.press_button.call_count, 20)

    def test_a_phone_call_is_waited_out(self):
        answers = iter([True, False])
        emulator, counts = self.talk(lambda frames: True, lambda: next(answers))
        self.assertEqual(counts["waits"], 1)
        self.assertEqual(emulator.press_button.call_count, 2)

    def test_phone_calls_every_time(self):
        with self.assertRaises(BotModeError) as raised:
            self.talk(lambda frames: True, lambda: True)
        self.assertIn("Phone calls", str(raised.exception))
        self.assertEqual(self.counts["waits"], 3)


class TestTakeStep(unittest.TestCase):
    MAP = (1, 1)
    START = (MAP, (5, 5))

    def step(self, step: PathStep, positions: list) -> tuple[bool, int]:
        remaining = list(positions)
        frames = {"count": 0}

        def get_current_position():
            return remaining.pop(0) if len(remaining) > 1 else remaining[0]

        with (
            mock.patch.object(_navigation, "context", SimpleNamespace(emulator=mock.Mock())),
            mock.patch.object(_navigation, "get_battle_mode", lambda: 0),
            mock.patch.object(_navigation, "is_script_running", lambda: False),
            mock.patch.object(_navigation, "get_current_position", get_current_position),
        ):
            gen = _navigation._take_step(step)
            try:
                while True:
                    next(gen)
                    frames["count"] += 1
            except StopIteration as stop:
                return stop.value, frames["count"]

    def test_ledge_jump_passes_the_tile_in_between(self):
        positions = [self.START, self.START, (self.MAP, (5, 6)), (self.MAP, (5, 6)), (self.MAP, (5, 7))]
        arrived, frames = self.step(PathStep(Direction.Down, PathNode(self.MAP, 5, 7)), positions)
        self.assertTrue(arrived)
        self.assertEqual(frames, 4)

    def test_ending_up_somewhere_else(self):
        positions = [self.START, (self.MAP, (6, 5))]
        arrived, frames = self.step(PathStep(Direction.Down, PathNode(self.MAP, 5, 7)), positions)
        self.assertFalse(arrived)
        self.assertLess(frames, 60)

    def test_one_tile_step(self):
        positions = [self.START, (self.MAP, (5, 6))]
        arrived, frames = self.step(PathStep(Direction.Down, PathNode(self.MAP, 5, 6)), positions)
        self.assertTrue(arrived)
        self.assertEqual(frames, 1)


class TestSelectMove(unittest.TestCase):
    def select(self, visible_checks: int | None) -> tuple[bool, dict]:
        counts = {"rows": 0, "presses": 0}

        def get_move_list_rows(names, *args, **kwargs):
            counts["rows"] += 1
            if visible_checks is None or counts["rows"] <= visible_checks:
                return {0: (2, 13), 1: (2, 14)}
            return None

        def move_cursor_to_row(*args, **kwargs):
            return True
            yield

        def press_and_wait(*args, **kwargs):
            counts["presses"] += 1
            yield

        def wait_frames(*args, **kwargs):
            return
            yield

        with (
            mock.patch.object(_battle, "_battle_mon_move_names", lambda: ["TACKLE", "EMBER"]),
            mock.patch.object(_battle, "_get_move_list_rows", get_move_list_rows),
            mock.patch.object(_battle, "move_cursor_to_row", move_cursor_to_row),
            mock.patch.object(_battle, "press_and_wait", press_and_wait),
            mock.patch.object(_battle, "wait_frames", wait_frames),
        ):
            return run(_battle._select_move(1)), counts

    def test_presses_a_until_the_list_closes(self):
        chosen, counts = self.select(2)
        self.assertTrue(chosen)
        self.assertEqual(counts["presses"], 2)

    def test_list_never_closes(self):
        chosen, counts = self.select(None)
        self.assertFalse(chosen)
        self.assertEqual(counts["presses"], 30)

    def test_list_never_shows(self):
        chosen, counts = self.select(0)
        self.assertFalse(chosen)
        self.assertEqual(counts["presses"], 0)
        self.assertEqual(counts["rows"], 30)


class TestMartItemList(unittest.TestCase):
    def visible(self, yen_shown: bool, how_many_shown: bool, cursor_columns: list[int]) -> bool:
        def find_text_on_screen(text: str, *args, **kwargs):
            return (0, 0) if text == "¥" and yen_shown else None

        def screen_text_contains(*texts: str, **kwargs) -> bool:
            return how_many_shown and "How many" in texts

        with (
            mock.patch.object(_mart, "find_text_on_screen", find_text_on_screen),
            mock.patch.object(_mart, "screen_text_contains", screen_text_contains),
            mock.patch.object(_mart, "get_cursor_positions", lambda: [(column, 4) for column in cursor_columns]),
        ):
            return _mart.is_item_list_visible()

    def test_item_list(self):
        self.assertTrue(self.visible(True, False, [1]))

    def test_how_many_is_open(self):
        self.assertFalse(self.visible(True, True, [1]))

    def test_buy_sell_quit_menu(self):
        self.assertFalse(self.visible(False, False, [1]))

    def test_cursor_only_in_the_quantity_box(self):
        self.assertFalse(self.visible(True, False, [14]))


if __name__ == "__main__":
    unittest.main()
