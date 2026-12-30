"""
Unit tests for walking a planned route in `modules/modes/gen2/_navigation.py`, with a made-up game (so no ROM
is needed.)

Run with: python -m unittest tests.test_gb_navigation
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.map_gb import Direction, NoPathFound, PathNode, PathStep
from modules.modes._interface import BotModeError
from modules.modes.gen2 import _navigation

ROUTE = (1, 1)
START = PathNode(ROUTE, 0, 0)
GATE = PathNode(ROUTE, 1, 0)
MAX_FRAMES = 500


class TestSentBack(unittest.TestCase):
    """The only way leads over GATE. `self.sent_back` times, a script on it takes the player back to START."""

    def setUp(self):
        self.position = START
        self.script_running = False
        self.steps = 0
        self.sent_back = 0
        patches = {
            "search_path": self.search_path,
            "_take_step": self.take_step,
            "current_node": lambda: self.position,
            "get_current_position": lambda: (self.position.map, self.position.coordinates),
            "get_battle_mode": lambda: 0,
            "is_script_running": lambda: self.script_running,
            "describe_location": lambda *_: "the start",
            "context": SimpleNamespace(),
        }
        for name, replacement in patches.items():
            patch = mock.patch.object(_navigation, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def search_path(self, start, is_destination, blocked, avoid_encounters):
        yield
        if is_destination(start):
            return []
        if (GATE.map, GATE.x, GATE.y) in blocked:
            raise NoPathFound()
        return [PathStep(Direction.Right, GATE)]

    def take_step(self, step, _wait):
        self.steps += 1
        self.position = step.to
        self.script_running = self.steps <= self.sent_back
        yield
        return True

    def wait(self):
        if self.script_running:
            self.position = START
            self.script_running = False
        yield

    def walk(self):
        walk = _navigation.navigate_to(lambda node: node == GATE, "the other side", while_interrupted=self.wait)
        for frame, _ in enumerate(walk):
            self.assertLess(frame, MAX_FRAMES, "The player walks into the same script forever.")

    def test_gives_up_when_always_sent_back(self):
        self.sent_back = MAX_FRAMES
        with self.assertRaises(BotModeError):
            self.walk()
        self.assertEqual(self.steps, _navigation.MAX_INTERRUPTIONS_PER_TILE)

    def test_walks_on_after_a_single_interruption(self):
        self.sent_back = 1
        self.walk()
        self.assertEqual(self.position, GATE)
        self.assertEqual(self.steps, 2)


if __name__ == "__main__":
    unittest.main()
