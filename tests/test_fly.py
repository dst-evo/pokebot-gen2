"""
Travelling with Fly (Crystal): how far route searches from the fly points go, what is remembered of
them, and that no menu stays open when flying does not work. None of these need a ROM.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.map_gb import PathNode
from modules.modes.gen2 import _fly
from modules.modes.gen2._rematch_trainers import FLYPOINTS

FLYPOINT = FLYPOINTS[0]
ELSEWHERE = (99, 99)
START = PathNode(ELSEWHERE, 1, 1, None)


def nothing(*args, **kwargs):
    return
    yield


def nothing_found():
    return {}
    yield


class TestPlanRoute(unittest.TestCase):
    def setUp(self):
        # How far the destination is from the fly point; it can't be reached from `START`.
        self.distance = 50
        self.budgets = []
        for name, value in (
            ("search_paths", self.search_paths),
            ("_distances_from_flypoints", {}),
            ("closed_story_gates", frozenset),
        ):
            patcher = mock.patch.object(_fly, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def search_paths(self, start, identify, wanted, max_cost=None):
        yield
        if start == START:
            # There is no way on foot.
            return {}
        self.budgets.append(max_cost)
        if max_cost is not None and self.distance > max_cost:
            return {}
        return {"somewhere": [None] * self.distance}

    def plan(self, max_cost):
        return _fly.plan_route(lambda node: False, "somewhere", max_cost=max_cost, start=START, flypoints=[FLYPOINT])

    def test_searches_stay_within_the_limit(self):
        self.assertEqual(self.plan(200).steps, 50)
        self.assertEqual(self.budgets, [200 - _fly.FLY_COST_IN_STEPS])

    def test_a_found_distance_is_remembered(self):
        self.plan(200)
        self.assertEqual(self.plan(300).steps, 50)
        self.assertEqual(self.plan(None).steps, 50)
        self.assertIsNone(self.plan(60))
        self.assertEqual(len(self.budgets), 1)

    def test_too_far_is_only_remembered_up_to_the_searched_limit(self):
        self.assertIsNone(self.plan(60))
        self.assertIsNone(self.plan(60))
        self.assertIsNone(self.plan(50))
        self.assertEqual(self.budgets, [30])
        self.assertEqual(self.plan(200).steps, 50)
        self.assertEqual(self.budgets, [30, 170])

    def test_unreachable_without_a_limit_is_final(self):
        self.distance = 10**9
        with mock.patch.object(_fly, "search_paths", side_effect=lambda *_, **__: nothing_found()) as search:
            self.assertIsNone(self.plan(None))
            searches = search.call_count
            self.assertIsNone(self.plan(None))
            self.assertIsNone(self.plan(200))
            # Only the way on foot is looked for again.
            self.assertEqual(search.call_count, searches + 2)

    def test_other_gates_make_a_distance_unknown_again(self):
        self.plan(200)
        with mock.patch.object(_fly, "closed_story_gates", lambda: frozenset({(10, 1)})):
            self.plan(200)
        self.assertEqual(len(self.budgets), 2)


class TestFlyTo(unittest.TestCase):
    def fly(self, menu_entries, selected=FLYPOINT.index, fly_is_shown=False, position=ELSEWHERE):
        """:return: Whether flying worked, and how often the menus were closed."""
        closed = []

        def select_menu_entry(text, max_attempts=30):
            return text in menu_entries
            yield

        def close_menus():
            closed.append(True)
            return
            yield

        def find_text(text):
            return (0, 0) if text != "FLY" or fly_is_shown else None

        def read_symbol(name, size):
            return bytes([1 if name == "wMenuCursorY" else selected])

        def wait_until_player_can_move():
            # With a menu left open, this would wait for a minute and then raise a `BotModeError`.
            return
            yield

        with (
            mock.patch.object(_fly, "fly_user_index", lambda: 0),
            mock.patch.object(_fly, "select_menu_entry", select_menu_entry),
            mock.patch.object(_fly, "close_menus", close_menus),
            mock.patch.object(_fly, "find_text_on_screen", find_text),
            mock.patch.object(_fly, "read_symbol", read_symbol),
            mock.patch.object(_fly, "tap_and_wait", nothing),
            mock.patch.object(_fly, "wait_frames", nothing),
            mock.patch.object(_fly, "wait_until_player_can_move", wait_until_player_can_move),
            mock.patch.object(_fly, "get_current_position", lambda: (position, (0, 0))),
            mock.patch.object(_fly, "context", SimpleNamespace(emulator=mock.Mock())),
            mock.patch.object(_fly, "console", mock.Mock()),
        ):
            generator = _fly.fly_to(FLYPOINT)
            while True:
                try:
                    next(generator)
                except StopIteration as result:
                    return result.value, len(closed)

    def test_arriving(self):
        self.assertEqual(self.fly({"POKéMON"}, position=FLYPOINT.map_key), (True, 0))

    def test_menus_are_closed_when_flying_does_not_work(self):
        for what, options in {
            "no POKéMON entry": {"menu_entries": set()},
            # Already being on the fly point's map must not hide that a menu step failed.
            "no POKéMON entry, on the same map": {"menu_entries": set(), "position": FLYPOINT.map_key},
            "FLY can't be selected": {"menu_entries": {"POKéMON"}, "fly_is_shown": True},
            "the fly point can't be selected": {"menu_entries": {"POKéMON"}, "selected": 200},
            "the map does not change": {"menu_entries": {"POKéMON"}},
        }.items():
            with self.subTest(what):
                self.assertEqual(self.fly(**options), (False, 1))


if __name__ == "__main__":
    unittest.main()
