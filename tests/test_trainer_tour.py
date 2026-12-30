"""The trainer tour of 'Start the Game' (Crystal): whom it fights, when it trains and heals, numbers and shopping."""

import errno
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import NewGame, Rematch
from modules.modes import BotModeError
from modules.modes.gen2 import _navigation, _trainer_tour
from modules.modes.gen2._trainer_tour import MAX_FAILURES, TOUR_TRAINERS, TrainerTour, turn_on_rematch_round

JOEY, MIKEY = TOUR_TRAINERS[:2]
JOEY_PHONE_ID = 15
WADE_PHONE_ID = 16
MOM, ELM = 1, 4


def lead(level=20, hp_percentage=100.0, status=0):
    return SimpleNamespace(level=level, hp_percentage=hp_percentage, status=status, index=0)


class TourTestCase(unittest.TestCase):
    def setUp(self):
        self.lead = lead()
        self.beaten = set()
        self.phone = [MOM, ELM]
        self.money = 0
        self.balls = 5
        self.items = {}
        self.context = SimpleNamespace(config=SimpleNamespace(new_game=NewGame(), rematch=Rematch()))
        self.train = mock.Mock(side_effect=lambda level: iter(()))
        for name, replacement in {
            "context": self.context,
            "console": mock.Mock(),
            "get_event_flag": lambda flag: flag in self.beaten,
            "get_lead": lambda: self.lead,
            "lead_needs_healing": lambda: False,
            "has_phone": lambda: True,
            "read_phone_list": lambda: self.phone,
            "inventory": lambda: self.items,
            "read_money": lambda: self.money,
            "count_all_balls": lambda: self.balls,
            "count_poke_balls": lambda: self.balls,
            "map_name_for_key": str,
            "play_through_script": self.nothing,
            "answer_yes_while_talking": self.nothing,
            "navigate_to": self.nothing,
            "talk_to_object": self.nothing,
        }.items():
            patch = mock.patch.object(_trainer_tour, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)
        self.tour = TrainerTour(self.train)

    @staticmethod
    def nothing(*_, **__):
        return
        yield

    def beat_everyone(self):
        self.beaten = {trainer.beaten_flag for trainer in TOUR_TRAINERS}

    def step_name(self):
        step = self.tour.next_step()
        return None if step is None else step.__name__


class TestNextStep(TourTestCase):
    def test_fights_the_first_trainer_who_is_left(self):
        self.assertEqual(self.step_name(), "_fight")
        self.assertIs(self.tour._next_opponent(), JOEY)

    def test_trains_until_a_few_levels_above_the_trainer(self):
        self.lead = lead(level=JOEY.level + 2)
        self.tour.next_step()
        self.train.assert_called_once_with(JOEY.level + 3)
        self.train.reset_mock()
        self.lead = lead(level=JOEY.level + 3)
        self.tour.next_step()
        self.train.assert_not_called()

    def test_heals_before_a_battle_when_hurt_or_poisoned(self):
        for weak_lead in (lead(hp_percentage=49), lead(status=8)):
            with self.subTest(lead=weak_lead):
                self.lead = weak_lead
                self.assertEqual(self.step_name(), "heal_in_pokemon_center")

    def test_buys_one_antidote_while_wade_is_ahead(self):
        self.money = 3000
        self.assertEqual(self.step_name(), "_buy_antidote")
        with mock.patch.object(_trainer_tour, "walk_to_mart", side_effect=BotModeError("no way")):
            list(self.tour.next_step())
        self.assertEqual(self.step_name(), "_fight")

    def test_no_antidote_once_wade_is_beaten_or_with_one_in_the_bag(self):
        self.money = 3000
        self.items = {_trainer_tour.ANTIDOTE: 1}
        self.assertEqual(self.step_name(), "_fight")
        self.items = {}
        self.beaten = {"EVENT_BEAT_BUG_CATCHER_WADE"}
        self.phone.append(WADE_PHONE_ID)
        self.assertEqual(self.step_name(), "_fight")

    def test_poison_is_cured_with_the_antidote(self):
        self.lead = lead(status=8)
        self.items = {_trainer_tour.ANTIDOTE: 1}
        self.assertEqual(self.step_name(), "_cure")

    def test_gets_the_number_right_after_the_battle(self):
        self.beaten = {JOEY.beaten_flag}
        self.assertEqual(self.step_name(), "_get_number")
        self.phone.append(JOEY_PHONE_ID)
        self.assertEqual(self.step_name(), "_fight")

    def test_a_full_phone_is_left_alone(self):
        self.beaten = {JOEY.beaten_flag}
        self.phone = list(range(20, 30))
        self.assertEqual(self.step_name(), "_fight")

    def test_shops_once_and_then_it_is_over(self):
        self.beat_everyone()
        self.phone += [JOEY_PHONE_ID, WADE_PHONE_ID]
        self.money = 199
        self.assertIsNone(self.tour.next_step())
        self.money = 3000
        self.assertEqual(self.step_name(), "_shop")
        with mock.patch.object(_trainer_tour, "buy_poke_balls", side_effect=BotModeError("closed")):
            list(self.tour.next_step())
        self.assertIsNone(self.tour.next_step())

    def test_phone_only_stops_after_wade(self):
        self.context.config.new_game = NewGame(trainers_before_hunt="phone")
        self.assertEqual(_trainer_tour.tour_trainers()[-1].name, "Bug Catcher Wade")
        self.assertEqual(len(_trainer_tour.tour_trainers()), 4)


class TestFailures(TourTestCase):
    def lose(self):
        def lost_on_the_way(*_, **__):
            self.tour.on_trainer_battle_ended(BattleOutcome.Lost)
            return
            yield

        with mock.patch.object(_trainer_tour, "navigate_to", lost_on_the_way):
            list(self.tour._fight(JOEY))

    def test_trains_further_after_a_loss_and_gives_up_in_the_end(self):
        level = self.tour.required_level(JOEY)
        self.lose()
        self.assertGreater(self.tour.required_level(JOEY), level)
        for _ in range(MAX_FAILURES - 1):
            self.lose()
        self.assertIs(self.tour._next_opponent(), MIKEY)

    def test_turning_back_to_heal_is_not_a_failure(self):
        self.lead = lead(hp_percentage=10)
        list(self.tour._fight(JOEY))
        self.assertEqual(self.tour._failures, {})

    def test_a_trainer_who_cannot_be_reached_does_not_stop_the_tour(self):
        with mock.patch.object(_trainer_tour, "navigate_to", side_effect=BotModeError("stuck")):
            for _ in range(MAX_FAILURES):
                list(self.tour._fight(JOEY))
        self.assertIs(self.tour._next_opponent(), MIKEY)

    def test_a_trainer_who_keeps_their_number_does_not_stop_the_tour(self):
        self.beaten = {JOEY.beaten_flag}
        for _ in range(MAX_FAILURES):
            list(self.tour.next_step())
        self.assertEqual(self.step_name(), "_fight")


class TestTurnOnRematchRound(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.shared = Path(directory.name) / "rematch.yml"
        self.own = Path(directory.name) / "crystal" / "rematch.yml"
        self.own.parent.mkdir()
        self.context = SimpleNamespace(
            config=SimpleNamespace(rematch=Rematch()), profile=SimpleNamespace(path=self.own.parent)
        )
        for name, replacement in {"context": self.context, "console": mock.Mock()}.items():
            patch = mock.patch.object(_trainer_tour, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def test_only_changes_this_profile_and_keeps_the_other_settings(self):
        text = "# A comment\nenable: false\npoke_balls_target: 70\n"
        self.shared.write_text(text, encoding="utf-8")
        turn_on_rematch_round()
        self.assertTrue(self.context.config.rematch.enable)
        self.assertEqual(self.shared.read_text(encoding="utf-8"), text)
        self.assertEqual(self.own.read_text(encoding="utf-8"), text.replace("false", "true"))

    def test_without_any_file(self):
        turn_on_rematch_round()
        self.assertEqual(self.own.read_text(encoding="utf-8"), "enable: true\n")

    def test_nothing_to_do_when_it_is_on(self):
        self.context.config.rematch = Rematch(enable=True)
        turn_on_rematch_round()
        self.assertFalse(self.own.exists())

    def test_a_file_that_cannot_be_written_only_lasts_until_a_restart(self):
        self.own.mkdir()
        turn_on_rematch_round()
        self.assertTrue(self.context.config.rematch.enable)

    def test_a_full_disk_keeps_the_existing_settings(self):
        text = "enable: false\npoke_balls_target: 70\nmax_walk_steps: 333\n"
        self.own.write_text(text, encoding="utf-8")
        real_open = open

        def open_on_a_full_disk(file, mode="r", *args, **kwargs):
            opened = real_open(file, mode, *args, **kwargs)
            if "w" in mode or "x" in mode:
                opened.write = mock.Mock(side_effect=OSError(errno.ENOSPC, "No space left on device"))
            return opened

        with mock.patch("builtins.open", open_on_a_full_disk), mock.patch("io.open", open_on_a_full_disk):
            turn_on_rematch_round()
        self.assertEqual(self.own.read_text(encoding="utf-8"), text)
        self.assertEqual([path.name for path in self.own.parent.iterdir() if path.suffix == ".tmp"], [])
        self.assertTrue(self.context.config.rematch.enable)


class TestObjectPosition(unittest.TestCase):
    MAP = (26, 1)

    def position(self, structs: bytes, current_map=MAP):
        gb_map = SimpleNamespace(objects=[(5, 26, 1), (2, 28, 39)])
        with (
            mock.patch.object(_navigation, "context", SimpleNamespace(rom=SimpleNamespace(is_crystal=True))),
            mock.patch.object(_navigation, "get_current_position", lambda: (current_map, (5, 28))),
            mock.patch.object(_navigation, "get_gb_map", lambda _: gb_map),
            mock.patch.object(_navigation, "read_symbol", lambda *_, **__: structs),
        ):
            return _navigation.get_object_position(self.MAP, (2, 28))

    @staticmethod
    def structs(object_index: int, x: int, y: int) -> bytes:
        data = bytearray(40 * 13)
        data[40], data[41], data[40 + 0x10], data[40 + 0x11] = 39, object_index, x + 4, y + 4
        return bytes(data)

    def test_a_trainer_who_walked_up_to_the_player(self):
        self.assertEqual(self.position(self.structs(2, 4, 28)), (4, 28))

    def test_out_of_sight_or_on_another_map(self):
        self.assertEqual(self.position(self.structs(1, 9, 9)), (2, 28))
        self.assertEqual(self.position(self.structs(2, 4, 28), current_map=(26, 2)), (2, 28))


if __name__ == "__main__":
    unittest.main()
