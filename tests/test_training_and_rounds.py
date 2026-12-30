"""Training rotation, healing, PC rollover and interruptions at rematch boundaries."""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import Battle
from modules.modes import BattleAction, BotModeError
from modules.modes.gen2 import _battle, _pokecenter, _rematch, _storage, training


def finished(value=None):
    yield
    return value


def member(index, level, *, egg=False, hp=100, pp=True):
    return SimpleNamespace(
        index=index,
        level=level,
        is_egg=egg,
        has_fainted=hp == 0,
        hp_percentage=hp,
        current_hp=hp,
        has_usable_damaging_move=lambda: pp,
    )


class TestTraining(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(training, "context", mock.Mock()))
        training.context.config.battle = Battle()
        self.party = [
            member(0, 30),
            member(1, 2, egg=True),
            member(2, 3, hp=0),
            member(3, 4, pp=False),
            member(4, 5, hp=20),
            member(5, 5),
        ]
        self.enterContext(mock.patch.object(training, "get_party", return_value=self.party))

    def test_opt_in_and_eligibility(self):
        mode = training.Gen2TrainingMode()
        with (
            mock.patch.object(training, "handle_encounter", return_value=BattleAction.Fight) as action,
            mock.patch.object(training, "lead_needs_healing", return_value=False),
        ):
            training.context.config.battle = Battle(switch_strategy="lowest_level")
            mode.on_battle_started(mock.Mock())
            self.assertIsNone(mode.training_target)
            training.context.config.battle = Battle(training_strategy="lowest_level")
            mode.on_battle_started(mock.Mock())
            self.assertEqual(mode.training_target, 4)
            self.party[4].hp_percentage = 19
            mode.on_battle_started(mock.Mock())
            self.assertEqual(mode.training_target, 5)
            action.return_value = BattleAction.Catch
            self.assertEqual(mode.on_battle_started(mock.Mock()), BattleAction.Catch)
            self.assertIsNone(mode.training_target)

    def test_exhausted_party_heals_then_returns_to_exact_spot(self):
        training.context.config.battle = Battle(training_strategy="lowest_level")
        self.party[:] = [member(0, 30, pp=False)]
        mode = training.Gen2TrainingMode()
        mode._rematch_round = mock.Mock()
        mode.rematch_round.set_up.return_value = ()
        mode.rematch_round.wants_to_start.return_value = False
        spot = ((19, 2), (19, 20))
        events = []

        def heal():
            events.append("heal")
            self.party[0] = member(0, 30)
            yield

        def travel(*args):
            events.append(args)
            yield

        for name, value in dict(
            assert_game_has_started=lambda name: None,
            wait_until_player_can_move=finished,
            get_current_position=lambda: spot,
            get_surrounding_collisions=lambda: dict.fromkeys(("Current", "Left", "Right", "Up", "Down"), 24),
            tile_can_have_encounters=lambda _: True,
            assert_pokemon_center_is_reachable=lambda: iter(()),
            get_gb_map=lambda _: mock.Mock(),
            heal_in_pokemon_center=heal,
            has_space_for_pokemon=lambda: True,
            travel_to_location=travel,
        ).items():
            self.enterContext(mock.patch.object(training, name, value))
        controller = mode.run()
        for _ in range(3):
            next(controller)
        self.assertEqual(events, ["heal", spot])

    def test_party_submenu_can_appear_after_the_first_fifteen_frames(self):
        with (
            mock.patch.object(_battle, "context", mock.Mock(rom=SimpleNamespace(is_gen1=False))),
            mock.patch.object(_battle, "_get_party_nicknames", return_value=["Trainee"]),
            mock.patch.object(_battle, "find_text_on_screen", side_effect=[(3, 1), None, None, None, (13, 12)]),
            mock.patch.object(_battle, "move_cursor_to_row", return_value=finished(True)),
            mock.patch.object(_battle, "press_and_wait", return_value=finished()),
            mock.patch.object(_battle, "wait_frames", side_effect=lambda _: finished()),
            mock.patch.object(_battle, "select_menu_entry", return_value=finished(True)) as select,
        ):
            list(_battle._choose_party_member(0))
            select.assert_called_once_with("SWITCH")

    def test_switch_once_and_ignore_type_box_above_move_list(self):
        with (
            mock.patch.object(_battle, "context", mock.Mock()),
            mock.patch.object(_battle, "get_battle_mode", side_effect=[1, 1, 1, 0]),
            mock.patch.object(_battle, "get_battle_menu_cursor", return_value="FIGHT"),
            mock.patch.object(_battle, "_get_current_battle_mon_index", return_value=0),
            mock.patch.object(_battle, "_select_battle_menu_option", side_effect=lambda _: finished(True)) as select,
            mock.patch.object(_battle, "_choose_party_member", return_value=finished(True)) as choose,
            mock.patch.object(_battle, "_decide_turn", return_value="fight"),
            mock.patch.object(_battle, "choose_best_move", return_value=0),
            mock.patch.object(_battle, "_battle_mon_move_names", return_value=["PSYCHIC"]),
            mock.patch.object(
                _battle, "find_text_on_screen", side_effect=lambda name, row: (5, 13) if row >= 12 else (1, 9)
            ),
            mock.patch.object(_battle, "get_cursor_row_for_column", side_effect=[13, None]),
            mock.patch.object(_battle, "move_cursor_to_row", return_value=finished(True)) as cursor,
            mock.patch.object(_battle, "press_and_wait", return_value=finished()),
            mock.patch.object(_battle, "handle_after_battle", return_value=finished()),
        ):
            list(_battle.fight_wild_battle(4))
            self.assertEqual(select.call_args_list, [mock.call("PKMN"), mock.call("FIGHT")])
            choose.assert_called_once_with(4)
            cursor.assert_called_once_with(13, 5)


class TestRoundRecovery(unittest.TestCase):
    def test_added_box_slot_can_be_first_or_last_and_must_be_complete(self):
        before = (bytes([143]) * 32, bytes([245]) * 32)
        added = bytes([114]) * 32
        with (
            mock.patch.object(_storage, "context", mock.Mock(rom=SimpleNamespace(is_gen1=False))),
            mock.patch.object(_storage, "active_box_records") as records,
            mock.patch.object(_storage, "read_symbol", return_value=bytes(11)),
            mock.patch("modules.game.decode_string", return_value="Tangela"),
            mock.patch.object(_storage.PokemonGen2, "from_party_struct", side_effect=lambda data, nickname: data),
        ):
            for records.return_value in ((added, *before), (*before, added)):
                self.assertEqual(_storage.get_new_box_pokemon(before), added)
            records.return_value = (added, before[0], bytes(32))
            self.assertIsNone(_storage.get_new_box_pokemon(before))

    def test_unreadable_gift_must_not_trigger_another_reset(self):
        from modules.modes.gen2 import soft_resets

        with (
            mock.patch.object(soft_resets, "read_gift_pokemon_when_complete", return_value=finished(None)),
            self.assertRaisesRegex(BotModeError, "Manual"),
        ):
            list(soft_resets.Gen2SoftResetsMode._check_gift_pokemon(in_box=True))

    def test_full_party_and_box_rollover_or_no_space(self):
        with (
            mock.patch.object(_storage, "get_party_count", return_value=6),
            mock.patch.object(_storage, "get_current_box_count", return_value=20),
            mock.patch.object(_pokecenter, "get_box_counts", return_value=[20, 20, 19]) as boxes,
            mock.patch.object(_pokecenter, "get_current_box_number", side_effect=[1, 1, 3]),
            mock.patch.object(_pokecenter, "navigate_to", return_value=finished()),
            mock.patch.object(_pokecenter, "face_direction", return_value=finished()),
            mock.patch.object(_pokecenter, "_leave_pc", return_value=finished()),
            mock.patch.object(_pokecenter, "_switch_box", return_value=finished()) as switch,
        ):
            self.assertFalse(_storage.has_space_for_pokemon())
            list(_pokecenter.change_box_at_pc())
            switch.assert_called_once_with(3)
            boxes.return_value = [20] * 14
            with self.assertRaisesRegex(BotModeError, "full"):
                next(_pokecenter.change_box_at_pc())

    def test_lost_rematch_or_full_gift_bag_is_skipped(self):
        trainer = next(t for t in _rematch.REMATCH_TRAINERS if t.short_name == "Alan")
        rr = _rematch.RematchRound()
        with (
            mock.patch.object(_rematch, "read_rematch_flags", return_value=bytes(4)),
            mock.patch.object(_rematch, "read_phone_item_flags", return_value=b"\xff" * 4),
            mock.patch.object(_rematch, "context", mock.Mock()) as ctx,
            mock.patch.object(rr, "_go_and_talk", side_effect=lambda *_: finished()),
            mock.patch.object(_rematch, "wait_until_player_can_move", side_effect=finished) as wait,
        ):
            list(rr._visit(_rematch.Visit(trainer, False, True)))
            self.assertIn((trainer.name, "gift"), rr.memory.skipped)
            self.assertIn("bag is full", ctx.message)

            def loss():
                rr._last_outcome = BattleOutcome.Lost
                yield

            wait.side_effect = loss
            list(rr._visit(_rematch.Visit(trainer, True, False)))
            self.assertIn((trainer.name, "rematch"), rr.memory.skipped)

    def test_a_round_collects_everything_in_reach(self):
        rr = _rematch.RematchRound()
        trainer = next(t for t in _rematch.REMATCH_TRAINERS if t.short_name == "Alan")
        far_away = next(t for t in _rematch.REMATCH_TRAINERS if t.short_name == "Tully")
        tree = _rematch.FRUIT_TREES[0]
        rr._costs_from_spot = {"Alan": 40, "Tully": None}
        visits = [_rematch.Visit(trainer, True, True), _rematch.Visit(far_away, True, True)]
        with (
            mock.patch.object(rr, "pending_visits", return_value=visits),
            mock.patch.object(rr, "planned_contacts", return_value=[]),
            mock.patch.object(rr, "ripe_trees", return_value=[tree]),
            mock.patch.object(_rematch, "rematch_payout", return_value=180),
        ):
            self.assertEqual(rr._candidate_visits(), [(visits[0], 180 + 2100), (tree, 5)])

    def test_cancel_phone_or_travel_unwinds_the_round(self):
        def visit():
            return mock.Mock()
            yield

        for phone in (False, True):
            rr = _rematch.RematchRound()
            with (
                mock.patch.object(rr, "_make_calls", return_value=finished() if phone else iter(())),
                mock.patch.object(rr, "_round_reason", return_value="scheduled"),
                mock.patch.object(rr, "_best_visit", side_effect=visit),
                mock.patch.object(rr, "_scheduled_round", return_value=None),
                mock.patch.object(rr, "_log_start"),
                mock.patch.object(_rematch.context, "stats", mock.Mock()),
                mock.patch.object(_rematch, "let_strongest_lead", return_value=iter(())),
                mock.patch.object(_rematch, "wait_until_player_can_move", return_value=iter(())),
                mock.patch.object(rr, "_care_for_party", return_value=iter(())),
                mock.patch.object(rr, "_visit", return_value=finished()),
                mock.patch.object(rr._shopping, "shop") as shop,
            ):
                turn = rr.run()
                next(turn)
                self.assertTrue(rr.running)
                turn.close()
                self.assertFalse(rr.running)
                shop.assert_not_called()
