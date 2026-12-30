"""Storage trips must protect the reset save and put the player back on the hunting tile."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules.config.schemas_v1 import Battle
from modules.map_gb import Direction, NoPathFound, PathNode, PathStep
from modules.modes._interface import BotModeError, BattleAction
from modules.modes.gen2 import _pokecenter as pc
from modules.modes.gen2 import _soft_reset as resets
from modules.modes.gen2.fishing import Gen2FishingMode
from modules.modes.gen2.fishing_gen1 import Gen1FishingMode
from modules.modes.gen2.headbutt import Gen2HeadbuttMode
from modules.modes.gen2.rock_smash import Gen2RockSmashMode
from modules.modes.gen2.soft_resets import Gen2SoftResetsMode


def at_once(result):
    """Stands in for `over_frames()`, with a search that is done already."""
    return result
    yield


class TestReturnFromPC(unittest.TestCase):
    def setUp(self):
        def stub(name, result):
            return self.enterContext(patch.object(pc, name, return_value=result))

        self.origin = PathNode((1, 2), 3, 4)
        self.counter = PathNode((1, 3), 9, 2)
        self.space = stub("has_space_for_pokemon", True)
        self.boxes = stub("get_box_counts", [20, 0])
        self.location = stub("current_node", self.origin)
        self.facing = stub("get_facing_direction", Direction.Left)
        self.route = stub("search_path", [PathStep(Direction.Up, self.counter)])
        self.enterContext(patch.object(pc, "over_frames", at_once))
        self.switch = stub("change_box_at_pc", ())
        self.walk = stub("navigate_to_location", ())
        self.turn = stub("face_direction", ())
        self.save = stub("save_game", iter(()))
        self.backup = stub("_backup_before_box_change", None)

    def test_space_left_skips_the_trip(self):
        list(pc.ensure_box_space())
        self.route.assert_not_called()
        self.switch.assert_not_called()

    def test_all_boxes_full(self):
        self.space.return_value = False
        self.boxes.return_value = [20] * 14
        with self.assertRaisesRegex(BotModeError, "All PC boxes"):
            list(pc.ensure_box_space(before_reset=True))
        self.backup.assert_not_called()
        self.switch.assert_not_called()

    def test_one_way_route_stops_before_leaving(self):
        self.space.return_value = False
        self.route.side_effect = [self.route.return_value, NoPathFound()]
        with self.assertRaisesRegex(BotModeError, "back"):
            list(pc.ensure_box_space(before_reset=True))
        self.assertEqual(self.route.call_args.args[0], self.counter)
        self.backup.assert_not_called()
        self.switch.assert_not_called()

    def test_return_to_fishing_tile_and_face_water(self):
        self.space.side_effect = [False, True]
        list(pc.ensure_box_space())
        self.walk.assert_called_once_with(self.origin.map, self.origin.coordinates, avoid_encounters=True)
        self.turn.assert_called_once_with(Direction.Left)
        self.backup.assert_not_called()
        self.save.assert_not_called()
        for mode in (Gen1FishingMode, Gen2FishingMode, Gen2HeadbuttMode):
            self.assertTrue(mode.handles_full_box)

    def test_dont_save_in_wrong_place_or_facing_wrong_way(self):
        for node, direction in ((self.counter, Direction.Left), (self.origin, Direction.Down)):
            with self.subTest(node=node, direction=direction):
                self.space.side_effect = [False, True]
                self.location.side_effect = [self.origin, node]
                self.facing.side_effect = [Direction.Left, direction]
                with self.assertRaisesRegex(BotModeError, "position"):
                    list(pc.ensure_box_space(before_reset=True))
                self.save.assert_not_called()

    def test_unconfirmed_save_stops_before_reset(self):
        self.space.side_effect = [False, True]
        with self.assertRaisesRegex(BotModeError, "save"):
            list(pc.ensure_box_space(before_reset=True))
        self.backup.assert_called_once()
        self.save.assert_called_once()

    def test_backup_failure_prevents_departure(self):
        self.space.return_value = False
        self.backup.side_effect = BotModeError("Backup failed")
        with self.assertRaisesRegex(BotModeError, "Backup"):
            list(pc.ensure_box_space(before_reset=True))
        self.switch.assert_not_called()


class TestResetStorage(unittest.TestCase):
    def test_gen1_turn_cannot_move_player_before_switch(self):
        with (
            patch.object(resets, "soft_reset_to_overworld", return_value=()),
            patch.object(resets, "turn_gen1_player", return_value=()),
            patch.object(resets, "get_current_position", side_effect=[((0, 1), (4, 5)), ((0, 1), (5, 5))]),
            patch.object(resets, "ensure_box_space") as switch,
        ):
            with self.assertRaisesRegex(BotModeError, "position"):
                list(Gen2SoftResetsMode().load_reset_target("Right"))
            switch.assert_not_called()

    def test_backup_is_separate_from_rotating_saves(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            original = path / "current_save.sav"
            original.write_bytes(bytes(32816))
            with patch.object(pc.context, "profile", SimpleNamespace(path=path)):
                pc._backup_before_box_change()
                pc._backup_before_box_change()
            files = list((path / "saves").glob("*before-box-change.sav"))
            self.assertEqual(len(files), 2)
            for file in files:
                self.assertEqual(file.read_bytes(), original.read_bytes())

    def test_only_answer_the_extra_overwrite_prompt(self):
        def found(*args):
            yield
            return True

        for overwrite in (True, False):
            with (
                patch.object(pc, "_choose_box_in_list", return_value=()),
                patch.object(pc, "_wait_for_any_text", found),
                patch.object(pc, "select_menu_entry", return_value=()),
                patch.object(pc, "answer_yes_no", return_value=()) as answer,
                patch.object(pc, "is_yes_no_menu_visible", side_effect=[True, True, False]),
                patch.object(pc, "screen_text_contains", return_value=overwrite),
                patch.object(pc, "get_current_box_number", return_value=2),
                patch.object(pc, "is_text_prompt_visible", return_value=False),
            ):
                list(pc._switch_box_gen2(2))
                self.assertEqual(answer.call_count, 2 if overwrite else 1)

    def test_reset_trip_opt_in_and_battle_handling(self):
        self.assertFalse(Battle().switch_box_before_resets)
        for mode in (Gen2SoftResetsMode(), Gen2RockSmashMode()):

            def trip(**kwargs):
                self.assertTrue(kwargs["before_reset"])
                self.assertTrue(mode.handles_full_box)
                self.assertEqual(mode.on_battle_started(SimpleNamespace(is_of_interest=False)), BattleAction.RunAway)
                yield

            with (
                patch.object(resets, "context", SimpleNamespace(config=SimpleNamespace(battle=Battle()))),
                patch.object(resets, "ensure_box_space", side_effect=trip) as switch,
                patch.object(resets, "has_space_for_pokemon", return_value=False),
                patch.object(resets, "assert_space_for_pokemon", side_effect=BotModeError("Full")) as check,
                patch.object(resets, "soft_reset_to_overworld", return_value=()) as load,
                patch.object(resets, "get_current_position", return_value=((1, 1), (2, 3))) as position,
                patch.object(resets, "get_facing_direction", return_value=Direction.Up),
            ):
                with self.assertRaisesRegex(BotModeError, "Full"):
                    list(mode.load_reset_target())
                switch.assert_not_called()
                mode = type(mode)()
                resets.context.config.battle = Battle(switch_box_before_resets=True)
                check.side_effect = None
                load.reset_mock()
                list(mode.load_reset_target())
                self.assertEqual(load.call_count, 2)
                self.assertFalse(mode.handles_full_box)
                list(mode.load_reset_target())
                switch.assert_called_once()
                self.assertEqual(load.call_count, 3)
                position.return_value = ((1, 1), (2, 4))
                with self.assertRaisesRegex(BotModeError, "position"):
                    list(mode.load_reset_target())
