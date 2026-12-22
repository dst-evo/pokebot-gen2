import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from modules.battle_state import BattleOutcome
from modules.modes import BattleAction, BotModeError
from modules.modes.gen2 import _trainer_battle, mew_glitch as mew
from modules.modes.gen2._party import PartyMon


class TestMewGlitch(unittest.TestCase):
    lead = PartyMon(0, 84, 40, 100, 100, 0, (100, 85, 0, 0), (5, 15, 0, 0), False)

    def requirements(self, **kwargs):
        args = dict(cooltrainer=False, youngster=False, center=3, teleport_slot=0, balls=True, space=True)
        args.update(kwargs)
        mew.check_requirements(**args)

    def test_requirements(self):
        self.requirements()
        for key, value, message in [
            ("cooltrainer", True, "Cooltrainer"),
            ("youngster", True, "Youngster"),
            ("center", 1, "Cerulean"),
            ("teleport_slot", None, "Teleport"),
            ("balls", False, "Ball"),
            ("space", False, "space"),
        ]:
            with self.subTest(key=key), self.assertRaisesRegex(BotModeError, message):
                self.requirements(**{key: value})

    def test_validate_both_bytes(self):
        mew.check_trigger(21, 7)
        for species, level in [(21, 6), (20, 7), (205, 2)]:
            with self.assertRaisesRegex(BotModeError, "21 and 7"):
                mew.check_trigger(species, level)

    def test_each_delay_advances_the_menu_clock(self):
        rng = random.Random(1)
        delays = [mew.next_delay(rng) for _ in range(50)]
        self.assertTrue(all(0 < frames <= 60 for frames in delays))
        self.assertGreater(len(set(delays)), 10)

    def test_failed_first_step_never_commits_the_trainer(self):
        mode = mew.Gen1MewGlitchMode()
        with (
            patch.object(mew, "context") as ctx,
            patch.object(mew, "get_current_map_key", return_value=mew.ROUTE_24),
            patch.object(mew, "get_battle_mode", return_value=0),
            patch.object(mew, "get_current_position", return_value=(mew.ROUTE_24, (5, 15))),
            patch.object(mew, "get_party", return_value=[self.lead]),
        ):
            with self.assertRaises(BotModeError):
                list(mode._escape())
            ctx.emulator.create_save_state.assert_called_once_with("BeforeMewGlitch")
            ctx.emulator.reset_held_buttons.assert_called()
            self.assertFalse(mode.fights_trainer_battles)

    def test_bad_trainer_bytes_reject_resume(self):
        with (
            patch.object(mew, "get_current_map_key", return_value=mew.ROUTE_24),
            patch.object(mew, "find_text_on_screen", return_value=(12, 2)),
            patch.object(mew, "read_symbol", side_effect=[bytes([1]), bytes([205, 2]), bytes([1]), bytes([21, 7])]),
        ):
            self.assertFalse(mew.at_mew_menu())
            self.assertTrue(mew.at_mew_menu())

    def test_resume_rolls_checkpoint_forward_and_stops_on_catch(self):
        mode = mew.Gen1MewGlitchMode()
        with (
            patch.object(mew, "context") as ctx,
            patch.object(mew, "assert_game_has_started"),
            patch.object(mew, "get_battle_mode", return_value=0),
            patch.object(mew, "at_mew_menu", return_value=True),
            patch.object(mew, "has_ball", return_value=True),
            patch.object(mew, "has_space_for_pokemon", return_value=True),
            patch.object(mew, "wait_frames", return_value=[]),
            patch.object(mew, "tap_and_wait", return_value=[]),
        ):
            ctx.emulator.get_save_state.side_effect = [b"first", b"second", b"third"]
            hunt = mode.run()
            for state in [b"first", b"second"]:
                next(hunt)
                mode.on_battle_started(self.encounter(False))
                next(hunt)
                ctx.emulator.load_save_state.assert_called_with(state)
            next(hunt)
            mode.on_battle_ended(BattleOutcome.Caught)
            with self.assertRaises(StopIteration):
                next(hunt)
            self.assertEqual(ctx.emulator.load_save_state.call_count, 2)
            self.assertEqual(ctx.state_cache.reset.call_count, 2)
            ctx.emulator.create_save_state.assert_called_once_with("MewMenu")
            ctx.set_manual_mode.assert_called_once_with(notify=False)

    @staticmethod
    def encounter(shiny):
        return SimpleNamespace(pokemon=SimpleNamespace(internal_species_id=21, level=7), is_shiny=shiny)

    def test_blocked_shiny_stays_in_manual(self):
        mode = mew.Gen1MewGlitchMode()
        mode.hunting = True
        with (
            patch.object(mew, "context") as ctx,
            patch.object(mew, "handle_encounter", return_value=BattleAction.RunAway),
        ):
            self.assertEqual(mode.on_battle_started(self.encounter(True)), BattleAction.CustomAction)
            ctx.set_manual_mode.assert_called_once()
            self.assertFalse(mode._repeat)

    def test_only_non_shiny_mew_repeats(self):
        mode = mew.Gen1MewGlitchMode()
        mode.hunting = True
        encounter = self.encounter(False)
        self.assertEqual(mode.on_battle_started(encounter), BattleAction.CustomAction)
        self.assertEqual(encounter.battle_outcome, BattleOutcome.Forfeited)
        encounter.is_shiny = True
        with patch.object(mew, "handle_encounter", return_value=BattleAction.Catch) as handle:
            self.assertEqual(mode.on_battle_started(encounter), BattleAction.Catch)
            handle.assert_called_once_with(encounter)
        encounter.pokemon.internal_species_id = 22
        with self.assertRaisesRegex(BotModeError, "Mew"):
            mode.on_battle_started(encounter)

    def test_damaging_secondary_effects_are_excluded(self):
        mon = PartyMon(0, 84, 40, 100, 100, 0, (62, 94, 0, 0), (10, 10, 0, 0), False)
        with (
            patch.object(_trainer_battle, "context") as ctx,
            patch.object(_trainer_battle.battle, "_get_types", return_value=(0, 0)),
            patch.object(_trainer_battle.battle, "_get_disabled_move_id", return_value=None),
            patch.object(_trainer_battle, "get_move_score", return_value=0) as score,
        ):
            ctx.bot_mode_instance = mew.Gen1MewGlitchMode()
            _trainer_battle._option(mon, True)
            score.assert_not_called()
            ctx.bot_mode_instance = None
            _trainer_battle._option(mon, True)
            self.assertEqual(score.call_count, 2)
