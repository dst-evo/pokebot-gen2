"""Story entry and post-catch save failure regressions. All files are disposable."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.config.schemas_v1 import NewGame
from modules.modes import BotModeError
from modules.modes.gen2 import _battle, _catch, _save, _story_save, start_the_game
from modules.modes.gen2.start_the_game import Gen2StartTheGameMode

# `wGameData` of a game with the player ID "AB" and the secret ID $0102.
PLAYER_DATA = b"AB" + bytes(0x3CD) + b"\x01\x02" + bytes(0xB7A - 0x3D1)


class TestNewGameGuard(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.profile = Path(work.name)
        self.battery = bytearray(32768)
        self.battery[0x2009:0x200B] = b"AB"
        emulator = mock.Mock(initial_save_size=32816, state_load_failed=False)
        emulator.read_save_data.return_value = self.battery
        self.ctx = SimpleNamespace(
            rom=SimpleNamespace(is_crystal=True),
            profile=SimpleNamespace(path=self.profile),
            emulator=emulator,
            replace_save_once=False,
            config=SimpleNamespace(new_game=NewGame()),
        )
        self.enterContext(mock.patch.object(start_the_game, "context", self.ctx))
        self.started = self.enterContext(mock.patch.object(start_the_game, "game_has_started", return_value=False))
        # What the player data in WRAM holds on the title screen.
        self.memory = self.enterContext(mock.patch.object(start_the_game, "read_symbol", return_value=bytes(0xB7A)))

    def test_blank_batteries_can_start(self):
        for data in (b"", bytes(32768), b"\xff" * 32768, bytes(32768) + b"x" * 48):
            self.ctx.emulator.read_save_data.return_value = data
            Gen2StartTheGameMode().on_start()

    def test_what_crystal_writes_before_the_first_save_is_not_progress(self):
        booted = bytearray(b"\xff" * 32768 + b"x" * 48)
        # Crystal clears its scratch area each time it boots.
        booted[0x0000:0x0020] = bytes(32)
        # NEW GAME clears the mail, the Mystery Gift, the lucky number, the box and the GS Ball flag.
        unsaved_game = booted.copy()
        for start, end in ((0x0600, 0x071A), (0x0834, 0x0A0B), (0x0BE2, 0x0BE3), (0x0C68, 0x0C6B)):
            unsaved_game[start:end] = bytes(end - start)
        unsaved_game[0x2D10] = unsaved_game[0x3E3C] = 0
        for data in (booted, unsaved_game):
            self.ctx.emulator.read_save_data.return_value = bytes(data)
            self.assertFalse(self.resume(False))
            self.assertFalse(self.resume(True, own_game=True))
            # A game that somebody else started is still not replaced.
            with self.assertRaises(BotModeError):
                self.resume(True)

    def test_any_saved_data_is_progress(self):
        # Options, player, box, Hall of Fame, the backup save, and the other PC boxes.
        for offset in (0x2000, 0x2009, 0x2D0F, 0x2D26, 0x32C0, 0x1200, 0x1F0F, 0x4000, 0x7FFF):
            data = bytearray(b"\xff" * 32768)
            data[offset] = 1
            self.ctx.emulator.read_save_data.return_value = bytes(data)
            with self.subTest(offset=hex(offset)), self.assertRaises(BotModeError):
                self.resume(False)

    def test_a_state_from_before_the_game_started_can_be_replaced(self):
        def state(player_data: bytes = b"", version: int = 3, size: int = 0x11800) -> bytes:
            content = bytearray(size)
            content[0:4] = bytes((version, 0x00, 0x40, 0x00))
            content[0x587B : 0x587B + len(player_data)] = player_data
            return bytes(content)

        self.ctx.emulator.read_save_data.return_value = b"\xff" * 32768
        path = self.profile / "current_state.ss1"
        # The title screen, and the first moments after power-on, before Crystal has cleared the memory.
        for content in (state(), state(b"\x00\xff" * 0x5BD)):
            path.write_bytes(content)
            self.assertFalse(self.resume(False))
        refused = {
            "in the introduction, with a player ID but no map": state(b"\xfb\xc8"),
            "on a map": state(bytes(0x83A) + b"\x18"),
            "newer version": state(version=4),
            "invalid version": state(version=255),
            "older version": state(version=2),
            "wrong size": state(size=0x11000),
            "no version": bytes(0x11800),
            "damaged picture": b"\x89PNG\r\n\x1a\n",
            "empty": b"",
        }
        for reason, content in refused.items():
            path.write_bytes(content)
            with self.subTest(reason), self.assertRaises(BotModeError):
                self.resume(False)

    def test_a_state_that_could_not_be_loaded_blocks_a_new_game(self):
        self.ctx.emulator.read_save_data.return_value = b"\xff" * 32768
        self.ctx.emulator.state_load_failed = True
        for own_game in (False, True):
            with self.assertRaisesRegex(BotModeError, "could not be loaded"):
                self.resume(False, own_game=own_game)

    def test_only_the_bots_own_introduction_is_restarted(self):
        self.ctx.emulator.read_save_data.return_value = b"\xff" * 32768
        (self.profile / "current_state.ss1").write_bytes(b"the introduction")
        self.memory.return_value = PLAYER_DATA
        marker = self.profile / _story_save.NEW_GAME_MARKER
        # No record, another player ID, another secret ID, and a damaged record.
        for record in (None, "41430102", "41420103", ""):
            if record is not None:
                marker.write_text(record)
            with self.subTest(record), self.assertRaises(BotModeError):
                Gen2StartTheGameMode().on_start()
        marker.write_text("41420102")
        Gen2StartTheGameMode().on_start()

    def test_the_mode_chosen_for_the_next_start_does_not_authorise_anything(self):
        from modules.last_run import save_last_run

        # What the dashboard writes when a mode is picked while the bot is off.
        save_last_run(self.profile, "Start the Game", 1)
        self.ctx.emulator.read_save_data.return_value = b"\xff" * 32768
        self.memory.return_value = PLAYER_DATA
        for started in (False, True):
            self.started.return_value = started
            with (
                mock.patch.object(Gen2StartTheGameMode, "_check_game_is_at_the_start"),
                self.assertRaises(BotModeError),
            ):
                Gen2StartTheGameMode().on_start()

    def test_choosing_new_game_records_the_player(self):
        self.memory.return_value = PLAYER_DATA
        with (
            mock.patch.object(start_the_game, "find_text_on_screen", return_value=(1, 2)),
            mock.patch.object(start_the_game, "get_cursor_row_for_column", return_value=2),
            mock.patch.object(start_the_game, "wait_frames", side_effect=result),
            mock.patch.object(start_the_game, "play_through_script", side_effect=result),
            mock.patch.object(start_the_game, "select_menu_entry", side_effect=lambda entry: result(True)),
        ):
            list(Gen2StartTheGameMode()._start_or_continue_game())
        self.assertTrue(_story_save.is_own_new_game(self.profile, PLAYER_DATA))

    def test_progress_and_uncertain_files_stop_before_any_input(self):
        for data in (self.battery, b"\xff" * 2048, bytes(32768)):
            self.ctx.emulator.read_save_data.return_value = data
            if len(data) == 32768 and not any(data):
                (self.profile / "current_state.ss1").write_bytes(b"state only")
            with self.assertRaises(BotModeError):
                next(Gen2StartTheGameMode().run())
        self.ctx.emulator.reset.assert_not_called()
        self.ctx.emulator.press_button.assert_not_called()

    def test_truncation_before_mgba_resized_an_empty_looking_file(self):
        data = b"\xff" * 32
        path = self.profile / "current_save.sav"
        path.write_bytes(data)
        self.assertTrue(_story_save.has_unexpected_battery_size(self.profile))
        backup = _story_save.backup_before_new_game(self.profile)
        path.write_bytes(bytes(32768))
        self.assertEqual((backup / path.name).read_bytes(), data)
        self.ctx.emulator.initial_save_size = 32
        self.ctx.emulator.read_save_data.return_value = bytes(32768)
        with self.assertRaises(BotModeError):
            Gen2StartTheGameMode().on_start()

    def test_only_a_matching_checkpoint_can_resume_story_or_starter(self):
        sig = _story_save.checkpoint(self.battery, b"AB")
        (self.profile / _story_save.STORY_MARKER).write_text(sig)
        (self.profile / _story_save.STARTER_MARKER).write_text(sig)
        mode = Gen2StartTheGameMode()
        mode.on_start()
        self.assertTrue(mode._resume_starter)
        self.started.return_value = True
        with (
            mock.patch.object(Gen2StartTheGameMode, "_check_game_is_at_the_start"),
            mock.patch.object(start_the_game, "read_symbol", side_effect=lambda name, size: PLAYER_DATA[:size]),
        ):
            Gen2StartTheGameMode().on_start()
            self.battery[0x2010] ^= 1
            with self.assertRaises(BotModeError):
                Gen2StartTheGameMode().on_start()
        self.started.return_value = False
        with self.assertRaises(BotModeError):
            Gen2StartTheGameMode().on_start()

    def resume(self, started: bool, own_game: bool = False) -> bool:
        self.started.return_value = started
        marker = self.profile / _story_save.NEW_GAME_MARKER
        marker.write_text("41420102" if own_game else "00000000")
        # The bot's own game can be in the introduction, too, before `game_has_started()`.
        self.memory.return_value = PLAYER_DATA if started or own_game else bytes(0xB7A)
        mode = Gen2StartTheGameMode()
        with mock.patch.object(Gen2StartTheGameMode, "_check_game_is_at_the_start"):
            mode.on_start()
        return mode._resume_starter

    def test_a_starter_hunt_from_an_older_version_continues(self):
        marker = self.profile / _story_save.STARTER_MARKER
        marker.write_text("Soft resetting for a shiny Cyndaquil.\n")
        for started in (False, True):
            self.assertTrue(self.resume(started))
        self.battery[0x2009:0x200B] = b"XY"
        with self.assertRaises(BotModeError):
            self.resume(True)
        # Without a save there is nothing to continue, and a new game must not start either.
        self.ctx.emulator.read_save_data.return_value = bytes(32768)
        with self.assertRaises(BotModeError):
            self.resume(False)
        self.ctx.emulator.read_save_data.return_value = self.battery
        marker.write_text("something else")
        with self.assertRaises(BotModeError):
            self.resume(False)

    def test_a_story_without_a_marker_only_continues_if_the_bot_started_it(self):
        (self.profile / "current_state.ss1").write_bytes(b"state")
        for data in (self.battery, bytes(32768)):
            self.ctx.emulator.read_save_data.return_value = data
            with self.assertRaises(BotModeError):
                self.resume(True)
            self.assertFalse(self.resume(True, own_game=True))
        # Stopped during the intro of a new game.
        self.assertFalse(self.resume(False, own_game=True))
        # A save of another player, or an outdated marker, is still uncertain progress.
        self.ctx.emulator.read_save_data.return_value = self.battery
        with self.assertRaises(BotModeError):
            self.resume(False, own_game=True)
        self.battery[0x2009:0x200B] = b"XY"
        with self.assertRaises(BotModeError):
            self.resume(True, own_game=True)
        self.battery[0x2009:0x200B] = b"AB"
        (self.profile / _story_save.STORY_MARKER).write_text("outdated")
        with self.assertRaises(BotModeError):
            self.resume(True, own_game=True)

    def test_a_save_after_a_catch_refreshes_the_restart_checkpoint(self):
        with mock.patch.object(start_the_game, "read_symbol", side_effect=lambda name, size: PLAYER_DATA[:size]):
            Gen2StartTheGameMode().on_game_saved()
        self.assertFalse(self.resume(True))

    def test_another_mode_withdraws_the_permission_to_replace_a_save(self):
        from modules.context import BotContext

        ctx = BotContext("Start the Game")
        ctx.replace_save_once = True
        ctx.bot_mode = "Start the Game"
        self.assertTrue(ctx.replace_save_once)
        ctx.bot_mode = "Spin"
        self.assertFalse(ctx.replace_save_once)

    def test_main_menu_continues_a_hunt_and_never_falls_back_to_a_new_game(self):
        def choose(resume_starter, entries):
            mode = Gen2StartTheGameMode()
            mode._resume_starter = resume_starter
            chosen = []

            def select(entry):
                chosen.append(entry)
                yield
                return True

            with (
                mock.patch.object(
                    start_the_game, "find_text_on_screen", side_effect=lambda text: (1, 2) if text in entries else None
                ),
                mock.patch.object(start_the_game, "get_cursor_row_for_column", return_value=2),
                mock.patch.object(start_the_game, "wait_frames", side_effect=result),
                mock.patch.object(start_the_game, "play_through_script", side_effect=result),
                mock.patch.object(start_the_game, "select_menu_entry", side_effect=select),
            ):
                try:
                    list(mode._start_or_continue_game())
                except BotModeError:
                    chosen.append("stopped")
            return chosen

        self.assertEqual(choose(True, ("CONTINUE", "NEW GAME")), ["CONTINUE"])
        self.assertEqual(choose(True, ("NEW GAME",)), ["stopped"])
        self.assertEqual(choose(False, ("NEW GAME",)), ["NEW GAME"])

    def test_successful_story_save_refreshes_the_restart_checkpoint(self):
        mode = Gen2StartTheGameMode()
        self.started.return_value = True
        with (
            mock.patch.object(Gen2StartTheGameMode, "_check_game_is_at_the_start"),
            mock.patch.object(start_the_game, "read_symbol", side_effect=lambda name, size: PLAYER_DATA[:size]),
            mock.patch.object(start_the_game, "play_through_script", side_effect=result),
            mock.patch.object(start_the_game, "save_game", return_value=result(True)),
        ):
            mode._remember_progress()
            self.battery[0x2010] ^= 1
            list(mode._save())
            resumed = Gen2StartTheGameMode()
            resumed.on_start()
            self.assertFalse(resumed._resume_starter)

    def test_interrupted_attempt_protects_a_match_and_retries_an_ordinary_starter(self):
        self.ctx.config = mock.Mock()
        self.ctx.config.new_game.shiny_starter = True
        mode = Gen2StartTheGameMode()
        with (
            mock.patch.object(start_the_game, "get_current_position", return_value=(start_the_game.ELMS_LAB, (0, 0))),
            mock.patch.object(start_the_game, "get_party_count", return_value=1),
            mock.patch.object(
                start_the_game, "read_gift_pokemon_when_complete", side_effect=lambda **kwargs: result(object())
            ),
            mock.patch.object(start_the_game.EncounterInfo, "create") as create,
            mock.patch.object(start_the_game, "soft_reset_to_overworld", return_value=iter(())) as reset,
        ):
            create.return_value.is_of_interest = True
            with self.assertRaises(BotModeError):
                list(mode._resume_interrupted_attempt())
            reset.assert_not_called()
            create.return_value.is_of_interest = False
            list(mode._resume_interrupted_attempt())
            reset.assert_called_once()

    def test_replacement_keeps_both_originals_and_is_consumed_once(self):
        for name in ("current_save.sav", "current_state.ss1"):
            (self.profile / name).write_bytes(name.encode())
        backup = _story_save.backup_before_new_game(self.profile)
        self.ctx.replace_save_once = True
        Gen2StartTheGameMode().on_start()
        for name in ("current_save.sav", "current_state.ss1"):
            self.assertEqual((backup / name).read_bytes(), name.encode())
        with self.assertRaises(BotModeError):
            Gen2StartTheGameMode().on_start()

    def test_backup_error_refuses_replacement(self):
        (self.profile / "current_save.sav").write_bytes(b"original")
        with mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")), self.assertRaises(OSError):
            _story_save.backup_before_new_game(self.profile)
        self.assertEqual((self.profile / "current_save.sav").read_bytes(), b"original")


def result(value=None):
    yield
    return value


class TestPostCatchRecovery(unittest.TestCase):
    def setUp(self):
        self.ctx = mock.Mock()
        self.ctx.config.battle.save_after_catching = True
        for module in (_catch, _save):
            self.enterContext(mock.patch.object(module, "context", self.ctx))
        self.enterContext(mock.patch.object(_battle, "handle_after_battle", side_effect=result))

        self.ctx.bot_mode = "Spin"
        self.ctx.bot_mode_instance.handles_full_box = False
        self.space = self.enterContext(mock.patch.object(_catch, "has_space_for_pokemon", return_value=True))

    def check_recovery(self):
        list(_catch._after_catch())
        self.ctx.emulator.create_save_state.assert_called_once_with("CatchRecovery")
        self.ctx.set_manual_mode.assert_called_once()
        self.ctx.emulator.reset.assert_not_called()
        self.assertIn("unconfirmed", self.ctx.message)

    def test_cannot_open_menu(self):
        with mock.patch.object(_save, "player_can_move", return_value=False):
            self.check_recovery()

    def test_missing_save_and_interrupted_confirmation(self):
        for found in (False, True):
            self.ctx.reset_mock()
            with (
                mock.patch.object(_save, "player_can_move", return_value=True),
                mock.patch.object(_save, "tap_and_wait", return_value=result()),
                mock.patch.object(_save, "select_menu_entry", return_value=result(found)),
                mock.patch.object(_save, "find_text_on_screen", return_value=None),
                mock.patch.object(_save, "is_yes_no_menu_visible", return_value=False),
                mock.patch.object(_save, "is_text_prompt_visible", return_value=False),
            ):
                self.check_recovery()

    def test_both_writes_fail(self):
        self.ctx.emulator.create_save_state.side_effect = OSError("disk full")
        with mock.patch.object(_save, "save_game", side_effect=TimeoutError()):
            self.check_recovery()
        self.assertIn("disk full", self.ctx.message)

    def test_success_and_disabled_setting(self):
        with mock.patch.object(_save, "save_game", return_value=result(True)) as save:
            list(_catch._after_catch())
            self.ctx.config.battle.save_after_catching = False
            list(_catch._after_catch())
            save.assert_called_once()
        self.ctx.bot_mode_instance.on_game_saved.assert_called_once()
        self.ctx.emulator.create_save_state.assert_not_called()
        self.ctx.set_manual_mode.assert_not_called()

    def test_full_storage_stops_only_after_saving(self):
        def save():
            self.ctx.set_manual_mode.assert_not_called()
            yield
            return True

        self.space.return_value = False
        with mock.patch.object(_save, "save_game", side_effect=save) as saved:
            list(_catch._after_catch())
            saved.assert_called_once()
            self.ctx.set_manual_mode.assert_called_once()
            self.assertIn("full", self.ctx.message)
            self.ctx.set_manual_mode.reset_mock()
            self.ctx.bot_mode_instance.handles_full_box = True
            list(_catch._after_catch())
            self.ctx.set_manual_mode.assert_not_called()

    def test_a_fled_roamer_does_not_stop_the_bot(self):
        from modules.modes.gen2 import _listeners

        # The two upper bits of wBattleResult are flags.
        for may_flee, battle_result, stops in ((True, 0x42, False), (False, 2, True), (True, 1, True), (True, 0, True)):
            self.ctx.set_manual_mode.reset_mock()
            with (
                mock.patch.object(_catch, "get_battle_mode", return_value=0),
                mock.patch.object(_catch, "get_party_count", return_value=1),
                mock.patch.object(_catch, "get_current_box_count", return_value=0),
                mock.patch.object(_listeners, "read_symbol", return_value=bytes([battle_result])),
            ):
                list(_catch.catch_wild_battle(may_flee=may_flee))
            self.assertEqual(self.ctx.set_manual_mode.called, stops, (may_flee, battle_result))

    def test_a_limited_catch_only_uses_plain_poke_balls(self):
        from modules.modes.gen2 import _listeners

        ultra, poke = (0, 0x02, 5), (1, _catch.POKE_BALL, 9)
        self.ctx.config.battle.weaken_before_catching = False
        for bag, thrown_from in (([ultra, poke], [1, 1]), ([ultra], [])):
            thrown = []

            def throw(position):
                thrown.append(position)
                balls.return_value = [ultra, (1, _catch.POKE_BALL, 9 - len(thrown))]
                yield
                return True

            def run_away():
                battle.return_value = 0
                yield

            with (
                mock.patch.object(_catch, "get_balls", return_value=bag) as balls,
                mock.patch.object(_catch, "get_battle_mode", return_value=1) as battle,
                mock.patch.object(_catch, "get_battle_menu_cursor", return_value="FIGHT"),
                mock.patch.object(_catch, "has_space_for_pokemon", return_value=True),
                mock.patch.object(_catch, "get_party_count", return_value=1),
                mock.patch.object(_catch, "get_current_box_count", return_value=0),
                mock.patch.object(_catch, "_throw_ball", throw),
                mock.patch.object(_listeners, "run_away_from_wild_battle", side_effect=run_away) as ran,
            ):
                gave_up = mock.Mock()
                list(_catch.catch_wild_battle(max_balls=2, on_give_up=gave_up))
            gave_up.assert_called_once_with()
            self.assertEqual(thrown, thrown_from)
            ran.assert_called_once()
            self.ctx.set_manual_mode.assert_not_called()
