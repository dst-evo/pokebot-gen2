import random
import unittest
from contextlib import contextmanager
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
            ctx.emulator.create_save_state.assert_not_called()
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

    @contextmanager
    def hunt(self, mode, setups, *, saved=True, mid_attempt=False, same_game=True, started=True, battle=0):
        """
        Runs the mode without a game. Each entry of `setups` is what one attempt ends with: an error
        during the setup, or whether the Mew was shiny (and caught.) Yields the context mock and a list
        of what the mode did.
        """
        done = []
        outcomes = iter(setups)
        current = []

        def reset():
            done.append("reset")
            mode._repeat = False
            yield

        def set_up():
            current[:] = [next(outcomes)]
            yield
            if isinstance(current[0], Exception):
                raise current[0]

        def meet_mew():
            done.append("mew")
            mode.on_battle_started(self.encounter(current[0]))
            if current[0]:
                mode.on_battle_ended(BattleOutcome.Caught)
            yield

        def prepare():
            done.append("save")
            yield

        with (
            patch.object(mew, "context") as ctx,
            patch.object(mew, "handle_encounter", return_value=BattleAction.Catch),
            patch.object(mew, "game_has_started", return_value=started),
            patch("modules.modes.gen2._util.game_has_started", return_value=started),
            patch.object(mew, "get_battle_mode", return_value=battle),
            patch.object(mew, "_battle_is_pending", return_value=mid_attempt),
            patch.object(mew, "get_event_flag", return_value=False),
            patch.object(mew, "is_saved_before_glitch", return_value=saved),
            patch.object(mew, "_is_same_game_as_saved", return_value=same_game),
            patch.object(mode, "_prepare_save", prepare),
            patch.object(mode, "_load_save", reset),
            patch.object(mode, "_set_up_glitch", set_up),
            patch.object(mode, "_meet_mew", meet_mew),
        ):
            yield ctx, done

    def test_repeats_the_whole_setup_from_the_save_until_shiny(self):
        mode = mew.Gen1MewGlitchMode()
        with self.hunt(mode, [False, False, True]) as (ctx, done):
            list(mode.run())
            self.assertEqual(done, ["save"] + ["reset", "mew"] * 3)
            ctx.emulator.create_save_state.assert_not_called()
            ctx.emulator.load_save_state.assert_not_called()
            ctx.set_manual_mode.assert_called_once_with(notify=False)

    def test_failed_setup_starts_over_but_not_forever(self):
        mode = mew.Gen1MewGlitchMode()
        error = BotModeError("Lost a trainer battle")
        with self.hunt(mode, [error] * 4 + [False] + [error, True]) as (_, done):
            list(mode.run())
            self.assertEqual(done.count("reset"), 7)
        mode = mew.Gen1MewGlitchMode()
        with self.hunt(mode, [error] * 10) as (_, done), self.assertRaisesRegex(BotModeError, "Lost"):
            list(mode.run())
        self.assertEqual(done.count("reset"), mew.MAX_FAILED_SETUPS)

    def test_restart_during_an_attempt_uses_the_existing_save(self):
        for kwargs in ({"mid_attempt": True}, {"started": False}):
            with self.subTest(**kwargs):
                mode = mew.Gen1MewGlitchMode()
                with self.hunt(mode, [True], **kwargs) as (_, done):
                    list(mode.run())
                    self.assertEqual(done, ["reset", "mew"])

    def test_never_resets_without_the_right_save_or_with_an_unsaved_catch(self):
        for kwargs, message in [
            ({"saved": False}, "no in-game save"),
            ({"same_game": False}, "differ from the save"),
            ({"saved": False, "started": False}, "No save is loaded"),
        ]:
            with self.subTest(**kwargs):
                mode = mew.Gen1MewGlitchMode()
                with self.hunt(mode, [True], mid_attempt=True, **kwargs) as (_, done):
                    with self.assertRaisesRegex(BotModeError, message):
                        list(mode.run())
                    self.assertEqual(done, [])

    def test_other_pokemon_are_never_taken_for_mew_or_caught_during_an_attempt(self):
        mode = mew.Gen1MewGlitchMode()
        encounter = self.encounter(True)
        encounter.pokemon.internal_species_id = 22
        encounter.is_of_interest = True
        self.assertIsNone(mode.on_battle_started(encounter))
        mode.on_battle_ended(BattleOutcome.Caught)
        self.assertFalse(mode._caught)
        mode.starts_over_after_loss = True
        with patch.object(mew, "handle_encounter") as handle:
            mode.on_battle_started(encounter)
            handle.assert_called_once_with(encounter, disable_auto_catch=True)

    def test_restart_in_a_trainer_battle_that_is_lost_starts_over(self):
        mode = mew.Gen1MewGlitchMode()
        with self.hunt(mode, [True], mid_attempt=True, battle=2) as (_, done):
            run = mode.run()
            next(run)
            # `_trainer_battle.py` reads this when only a Pokémon without attacks is left.
            self.assertTrue(mode.starts_over_after_loss)
            mode.on_trainer_battle_ended(BattleOutcome.Lost)
            list(run)
            self.assertEqual(done, ["reset", "mew"])

    def test_restart_in_a_battle_without_the_right_save_never_starts_over(self):
        for kwargs in ({"saved": False}, {"same_game": False}):
            with self.subTest(**kwargs):
                mode = mew.Gen1MewGlitchMode()
                with self.hunt(mode, [True], mid_attempt=True, battle=2, **kwargs) as (_, done):
                    run = mode.run()
                    next(run)
                    self.assertFalse(mode.starts_over_after_loss)
                    mode.on_trainer_battle_ended(BattleOutcome.Lost)
                    with self.assertRaises(BotModeError):
                        list(run)
                    self.assertEqual(done, [])

    def test_catch_that_the_listener_missed_after_a_restart_is_never_reset(self):
        mode = mew.Gen1MewGlitchMode()
        with self.hunt(mode, [True], mid_attempt=True, battle=1) as (_, done):
            run = mode.run()
            next(run)
            # The ball closes and the battle ends, but `on_battle_ended()` is never called.
            mew._is_same_game_as_saved.return_value = False
            mew.get_battle_mode.return_value = 0
            with self.assertRaisesRegex(BotModeError, "differ from the save"):
                list(run)
            self.assertEqual(done, [])

    @staticmethod
    def pokemon_block(capacity, length, mons):
        """A party or box of (species, trainer ID, DVs, HP) as the game stores it."""
        data = bytearray(capacity + 2 + capacity * length)
        data[0] = len(mons)
        for index, (species, trainer, dvs, hp) in enumerate(mons):
            start = capacity + 2 + index * length
            data[start] = species
            data[start + 2] = hp
            data[start + 12 : start + 14] = trainer.to_bytes(2, "big")
            data[start + 27 : start + 29] = dvs.to_bytes(2, "big")
        return data

    def is_same_game(self, party, box, player=1234):
        saved_party = [(28, 1234, 0x9A9A, 140), (148, 1234, 0x1234, 30)]
        memory = {
            "wPartyDataStart": self.pokemon_block(6, 44, party),
            "wBoxDataStart": self.pokemon_block(20, 33, box),
            "sPartyData": self.pokemon_block(6, 44, saved_party),
            "sCurBoxData": self.pokemon_block(20, 33, [(36, 1234, 0x5555, 20)]),
            "wPlayerID": player.to_bytes(2, "big"),
        }
        with (
            patch.object(mew, "read_symbol", side_effect=lambda name, offset=0, size=1: memory[name][offset:][:size]),
            patch.object(mew, "_read_saved", side_effect=lambda _, offset: (1234).to_bytes(2, "big")[offset]),
        ):
            return mew._is_same_game_as_saved()

    def test_compares_trainer_and_pokemon_with_the_save(self):
        lead, abra, boxed = (28, 1234, 0x9A9A, 140), (148, 1234, 0x1234, 30), (36, 1234, 0x5555, 20)
        self.assertTrue(self.is_same_game([lead, abra], [boxed]))
        # A battle changes HP. The order and the place don't matter.
        self.assertTrue(self.is_same_game([abra, (28, 1234, 0x9A9A, 1)], [boxed]))
        self.assertTrue(self.is_same_game([lead, boxed], [abra]))
        for name, party, box, player in [
            ("additional", [lead, abra, (21, 1234, 0xAAAA, 25)], [boxed], 1234),
            ("shiny Mew instead of Abra", [lead, (21, 1234, 0xAAAA, 25)], [boxed], 1234),
            ("shiny Mew instead of the boxed one", [lead, abra], [(21, 1234, 0xAAAA, 25)], 1234),
            ("other species only", [lead, (21, 1234, 0x1234, 30)], [boxed], 1234),
            ("other original trainer", [lead, (148, 99, 0x1234, 30)], [boxed], 1234),
            ("other DVs", [lead, (148, 1234, 0xAAAA, 30)], [boxed], 1234),
            ("missing", [lead], [boxed], 1234),
            ("other player", [lead, abra], [boxed], 1235),
        ]:
            with self.subTest(name):
                self.assertFalse(self.is_same_game(party, box, player))

    def test_loss_ends_the_setup(self):
        mode = mew.Gen1MewGlitchMode()
        steps = mode._stop_after_loss(iter([None] * 5))
        next(steps)
        mode.on_trainer_battle_ended(BattleOutcome.Won)
        next(steps)
        mode.on_trainer_battle_ended(BattleOutcome.Lost)
        with self.assertRaisesRegex(BotModeError, "Lost"):
            next(steps)

    def test_reads_position_and_trainers_from_the_save(self):
        addresses = {"wMainDataStart": 100, "wCurMap": 103, "wXCoord": 106, "wYCoord": 105, "wEventFlags": 110}
        flags = {mew.COOLTRAINER: (1, 2), mew.YOUNGSTER: (3, 0)}
        saved = bytearray(20)
        saved[3], saved[5], saved[6] = 35, 15, 5
        with (
            patch.object(mew, "get_symbol", side_effect=lambda name: (addresses[name], 1)),
            patch.object(mew, "get_event_flag_offset", side_effect=flags.get),
            patch.object(mew, "read_symbol", side_effect=lambda _, offset, size: saved[offset : offset + size]),
        ):
            self.assertTrue(mew.is_saved_before_glitch())
            for index, value in [(3, 36), (5, 16), (6, 6), (11, 1 << 2), (13, 1)]:
                before, saved[index] = saved[index], value
                self.assertFalse(mew.is_saved_before_glitch(), index)
                saved[index] = before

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
