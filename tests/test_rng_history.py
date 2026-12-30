"""
The file with the RNG states that soft resets have used (`modules/rng_history.py`.) It does not need a ROM.
"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules import rng_history
from modules.modes.gen2 import _soft_reset
from modules.rng_history import RngHistory


class TestRngHistory(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.file = self.path / "soft_reset_frames.bin"
        self.old_file = self.path / "soft_reset_frames.json"
        self.console = self.enterContext(mock.patch.object(rng_history, "console"))

    def known(self) -> set[int]:
        """:return: What a new start of the bot finds."""
        history = RngHistory(self.path)
        return {state for state in range(0x10000) if state in history}

    def test_each_state_costs_two_bytes(self):
        history = RngHistory(self.path)
        history.add(1)
        with mock.patch.object(rng_history, "write_atomically") as write_everything:
            for state in (0xFFFF, 0, 0x1234, 0x1234):
                history.add(state)
        write_everything.assert_not_called()
        self.assertEqual(self.file.stat().st_size, 4 * 2)
        self.assertEqual(self.known(), {1, 0xFFFF, 0, 0x1234})

    def test_the_old_file_is_taken_over(self):
        self.old_file.write_text(json.dumps([5, 600, 70000, "x"]))
        history = RngHistory(self.path)
        self.assertEqual((5 in history, 600 in history, len(history)), (True, True, 2))
        # Nothing is lost if the bot dies before the first reset.
        self.assertTrue(self.old_file.exists())
        history.add(7)
        self.assertFalse(self.old_file.exists())
        self.assertEqual(self.known(), {5, 600, 7})

    def test_a_damaged_old_file(self):
        for content in ("", "[1, 2", "3", "null"):
            with self.subTest(content):
                self.old_file.write_text(content)
                self.file.unlink(missing_ok=True)
                self.assertEqual(self.known(), set())
                RngHistory(self.path).add(1)
                self.assertEqual(self.old_file.read_text(), content)

    def test_half_a_state_at_the_end(self):
        self.file.write_bytes(bytes([0, 1, 0, 2, 9]))
        history = RngHistory(self.path)
        self.assertEqual(len(history), 2)
        history.add(3)
        history.add(4)
        self.assertEqual(self.known(), {1, 2, 3, 4})

    def test_starting_over(self):
        history = RngHistory(self.path)
        for state in range(10):
            history.add(state)
        history.start_over()
        self.assertNotIn(3, history)
        history.add(3)
        history.add(4)
        self.assertEqual(self.known(), {3, 4})

    def test_a_full_disk_costs_nothing_but_a_message(self):
        history = RngHistory(self.path)
        history.add(1)
        with mock.patch("builtins.open", side_effect=OSError("disk full")):
            history.add(2)
            history.add(3)
        self.console.print.assert_called_once()
        self.assertIn(3, history)
        history.add(4)
        self.assertEqual(self.known(), {1, 2, 3, 4})

    def test_a_file_that_cannot_be_read_for_a_while_is_kept(self):
        for name, content in (
            ("soft_reset_frames.bin", bytes([0, 3, 0, 4])),
            ("soft_reset_frames.json", b"[3, 4]"),
        ):
            with self.subTest(name):
                file = self.path / name
                self.file.unlink(missing_ok=True)
                file.write_bytes(content)
                real = Path.read_bytes if name.endswith("bin") else Path.read_text
                self.console.print.reset_mock()

                def refuse(path, *args, **kwargs):
                    if path == file:
                        raise PermissionError("in use")
                    return real(path, *args, **kwargs)

                with mock.patch.object(Path, real.__name__, refuse):
                    history = RngHistory(self.path)
                    history.add(5)
                    history.add(6)
                    self.assertIn(5, history)
                self.assertEqual(file.read_bytes(), content)
                self.console.print.assert_called_once()
                # What was added in the meantime is not lost either.
                history.add(7)
                self.assertEqual(self.known(), {3, 4, 5, 6, 7})
                self.assertIn(4, history)

    def test_a_known_state_that_was_added_before_the_file_could_be_read(self):
        self.file.write_bytes(bytes([0, 3, 0, 4]))
        with mock.patch.object(Path, "read_bytes", side_effect=OSError("in use")):
            history = RngHistory(self.path)
            history.add(3)
        history.add(9)
        history.add(10)
        self.assertEqual(self.known(), {3, 4, 9, 10})

    def test_the_file_is_read_once(self):
        with mock.patch.dict(rng_history._histories, clear=True):
            history = rng_history.rng_history(self.path)
            self.assertIs(rng_history.rng_history(self.path), history)
            self.assertIsNot(rng_history.rng_history(self.path / "other"), history)


class TestWaitingForAnUnusedState(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.states = iter(())
        context = SimpleNamespace(profile=SimpleNamespace(path=self.path), message="")
        self.enterContext(mock.patch.dict(rng_history._histories, clear=True))
        self.enterContext(mock.patch.multiple(_soft_reset, context=context, get_rng_state=lambda: next(self.states)))

    def frames_waited(self, *states: int) -> int:
        self.states = iter(states)
        return len(list(_soft_reset.wait_for_unique_rng_state()))

    def test_it_waits_until_the_state_is_new(self):
        self.assertEqual(self.frames_waited(1), 0)
        self.assertEqual(self.frames_waited(1, 1, 2), 2)
        self.assertEqual(self.frames_waited(2, 1, 3), 2)

    def test_it_starts_over_when_almost_all_are_used(self):
        with mock.patch.object(_soft_reset, "MAX_RNG_HISTORY_SIZE", 2):
            self.frames_waited(1)
            self.frames_waited(2)
            self.assertEqual(self.frames_waited(1), 0)
        self.assertEqual((self.path / "soft_reset_frames.bin").read_bytes(), bytes([0, 1]))


if __name__ == "__main__":
    unittest.main()
