"""
Starting a new game with a chosen trainer ID. The emulator tests run a tiny ROM, written here, that rolls the
ID like Pokémon Crystal does: the same RNG in VBlank, a menu that reads A on every other frame, and the player
ID from the RNG a few frames later.
"""

import gc
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from modules.config.schemas_v1 import NewGame
from modules.modes import BotModeError
from modules.modes.gen2 import _story_save, _trainer_id, _util, start_the_game
from modules.modes.gen2.start_the_game import Gen2StartTheGameMode
from modules.save_state_file import emulator_state
from tests.test_emulation_speed import FAKE_SOUNDDEVICE, NINTENDO_LOGO
from tests.test_smoke import requires_libmgba

ADDRESSES = {"wPlayerID": 0xD47B, "wSecretID": 0xD84A, "wMenuJoypad": 0xCF73}
RANDOM = bytes.fromhex("F004 47 F0E1 88 E0E1 F004 47 F0E2 98 E0E2")  # `Random` in pokecrystal's home/random.asm
DELAY_FRAME = bytes.fromhex("CD0002")  # call $0200


def result(value=None):
    yield
    return value


def menu_rom() -> bytes:
    rom = bytearray(0x8000)
    rom[0x40:0x43] = bytes.fromhex("C38000")  # VBlank: jp $0080
    vblank = b"\xf5\xc5" + RANDOM + bytes.fromhex("3E01 E080 C1 F1 D9")  # ..., [$FF80] = 1, reti
    rom[0x80 : 0x80 + len(vblank)] = vblank
    rom[0x100:0x104] = bytes.fromhex("00C35001")
    rom[0x104:0x134] = NINTENDO_LOGO
    rom[0x134:0x13F] = b"IDTEST\x00\x00\x00\x00\x00"
    rom[0x147], rom[0x149] = 0x1B, 0x03  # MBC5 with 32 KB of battery-backed RAM
    code = bytes.fromhex("F3 31FEDF AF E0E1 E0E2")  # di, sp, clear the RNG
    code += bytes.fromhex("217BD4 010004 AF 22 0B 78 B1 20F9")  # clear $D47B to $D87A
    code += bytes.fromhex("3E01 E0FF AF E00F FB")  # VBlank interrupt, ei
    code += bytes.fromhex("3E10 E000")  # select the A/B/Start/Select buttons
    # Every other frame: is A pressed? Like Crystal, the menu notes that in `wMenuJoypad`.
    menu = DELAY_FRAME * 2 + bytes.fromhex("F000 2F E601 EA73CF")
    code += menu + bytes([0x28, 0x100 - len(menu) - 2])  # jr z, menu
    code += DELAY_FRAME * 6
    code += bytes.fromhex("F0E2 EA7BD4") + DELAY_FRAME + bytes.fromhex("F0E1 EA7CD4")
    code += bytes.fromhex("3E0A EA0000 3E55 EA00A0")  # the game also clears parts of its battery: [$A000] = $55
    code += RANDOM + bytes.fromhex("EA4AD8") + DELAY_FRAME + RANDOM + bytes.fromhex("EA4BD8")
    code += bytes.fromhex("F004 EA01A0 18F9")  # and goes on writing to it: [$A001] = [rDIV], forever
    rom[0x150 : 0x150 + len(code)] = code
    delay_frame = bytes.fromhex("AF E080 76 00 F080 A7 28FA C9")
    rom[0x200 : 0x200 + len(delay_frame)] = delay_frame
    return bytes(rom)


class TestSetting(unittest.TestCase):
    def test_any_trainer_id_or_none(self):
        self.assertIsNone(NewGame().trainer_id)
        for trainer_id in (None, 0, 777, 65535):
            self.assertEqual(NewGame(trainer_id=trainer_id).trainer_id, trainer_id)

    def test_ids_that_do_not_exist(self):
        for trainer_id in (-1, 65536, "any"):
            with self.subTest(trainer_id), self.assertRaises(ValidationError):
                NewGame(trainer_id=trainer_id)

    def test_booleans_are_not_trainer_ids(self):
        for value in (False, True):
            with self.subTest(value), self.assertRaisesRegex(ValidationError, "leave it empty"):
                NewGame(trainer_id=value)

    def test_values_in_the_file(self):
        from modules.config import load_config_file

        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "new_game.yml"
            for text, expected in (("0", 0), ("1", 1), ("777", 777), ("", None)):
                with self.subTest(text):
                    file.write_text(f"trainer_id: {text}\n", encoding="utf-8")
                    self.assertEqual(load_config_file(file, NewGame, strict=True).trainer_id, expected)
            for text in ("false", "true", "off", "on", "no", "yes"):
                with self.subTest(text), self.assertRaises(Exception):
                    file.write_text(f"trainer_id: {text}\n", encoding="utf-8")
                    load_config_file(file, NewGame, strict=True)

    def test_the_template_is_valid(self):
        from modules.config import load_config_file

        template = Path(start_the_game.__file__).parents[2] / "config" / "templates" / "new_game.yml"
        self.assertIsNone(load_config_file(template, NewGame, strict=True).trainer_id)


@requires_libmgba
class TestWaitingForTheFrame(unittest.TestCase):
    def setUp(self):
        from modules import libmgba

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        work = Path(directory.name)
        (work / "test.gb").write_bytes(menu_rom())
        profile = types.SimpleNamespace(rom=types.SimpleNamespace(file=work / "test.gb"), path=work)
        with mock.patch.object(libmgba, "sounddevice", FAKE_SOUNDDEVICE), mock.patch.object(libmgba, "console"):
            self.emulator = libmgba.LibmgbaEmulator(profile, lambda: None, is_test_run=True)
        self.addCleanup(self._free_emulator)
        self.emulator.set_throttle(False)
        self.context = SimpleNamespace(emulator=self.emulator, message="")
        self.enterContext(mock.patch.object(_trainer_id, "context", self.context))
        self.enterContext(mock.patch.object(_util, "context", self.context))
        self.enterContext(mock.patch.object(_trainer_id, "read_symbol", self._read_symbol))

    def _free_emulator(self):
        del self.emulator, self.context
        gc.collect()

    def _read_symbol(self, name: str, size: int) -> bytes:
        return self.emulator.read_bytes(ADDRESSES[name], size)

    def _run(self, frames: int) -> None:
        for _ in range(frames):
            self.emulator.run_single_frame()

    def _press_a_after(self, frames: int) -> int:
        self.emulator.reset()
        self._run(frames)
        for _ in _util.tap_and_wait("A", _trainer_id.FRAMES_UNTIL_PLAYER_ID, _trainer_id.PRESS_FRAMES):
            self.emulator.run_single_frame()
        return _trainer_id.read_trainer_id()

    def _choose(self, trainer_id: int) -> tuple[bool, int]:
        frames = 0
        generator = _trainer_id.choose_new_game_with_trainer_id(trainer_id)
        while True:
            try:
                next(generator)
            except StopIteration as stop:
                return stop.value, frames
            self.emulator.run_single_frame()
            frames += 1

    def test_the_preview_is_what_pressing_a_gives(self):
        ids = set()
        for frames in range(20, 60):
            expected = self._press_a_after(frames)
            self.emulator.reset()
            self._run(frames)
            state = self.emulator.get_save_state()
            self.assertEqual(_trainer_id.preview_new_game().trainer_id, expected)
            self.assertEqual(self.emulator.get_save_state(), state)
            ids.add(expected)
        self.assertGreater(len(ids), 15)

    def test_a_is_pressed_on_the_frame_that_gives_the_id(self):
        target = self._press_a_after(500)
        self.emulator.reset()
        self._run(20)
        pressed, frames = self._choose(target)
        self.assertTrue(pressed)
        self.assertLessEqual(frames, 480 + _trainer_id.PRESS_FRAMES + _trainer_id.FRAMES_UNTIL_PLAYER_ID)
        self.assertEqual(_trainer_id.read_trainer_id(), target)
        self.assertEqual(self.context.message, "")

    def test_an_id_that_does_not_come_up_leaves_the_menu_alone(self):
        self._run(20)
        with mock.patch.object(_trainer_id, "FRAMES_PER_MENU_VISIT", 50):
            self.assertEqual(self._choose(-1), (False, 50))
        self.assertEqual(_trainer_id.read_trainer_id(), 0)

    def test_previews_do_not_change_the_battery(self):
        self._run(20)
        battery = self.emulator.read_save_data()
        self.assertEqual(len(battery), 32768)
        with self.emulator.peek_frame(0):
            for frame in range(30):
                self.emulator.run_peeked_frame("A" if frame < 4 else None)
            self.assertEqual(self.emulator.read_save_data()[0], 0x55)
        self.assertEqual(self.emulator.read_save_data(), battery)

    def test_stopping_the_bot_during_a_preview_saves_the_main_menu(self):
        for video_enabled in (True, False):
            with self.subTest(video_enabled=video_enabled):
                self._stop_during_a_preview(video_enabled)

    def _stop_during_a_preview(self, video_enabled: bool) -> None:
        from modules import libmgba

        self.emulator.reset()
        self.emulator.set_video_enabled(video_enabled)
        self._run(20)
        state, battery = self.emulator.get_save_state(), self.emulator.read_save_data()
        self.emulator._profile_lock = mock.Mock(closed=False)
        with mock.patch.object(libmgba, "console"), self.emulator.peek_frame(0):
            for frame in range(30):
                self.emulator.run_peeked_frame("A" if frame < 4 else None)
            # SIGTERM ends the process from here, without leaving the block.
            self.emulator.shutdown()
            self.assertEqual(self.emulator.read_save_data(), battery)
            self.assertEqual(self.emulator.get_save_state(), state)
        saved = (self.emulator._profile.path / "current_state.ss1").read_bytes()
        self.assertEqual(emulator_state(saved), state)

    def test_screenshots_without_video_do_not_change_the_battery(self):
        self._press_a_after(20)  # The game now writes to its battery all the time.
        self.emulator.set_video_enabled(False)
        state, battery = self.emulator.get_save_state(), self.emulator.read_save_data()
        self.emulator.get_screenshot()
        self.assertEqual(self.emulator.read_save_data(), battery)
        self.assertEqual(self.emulator.get_save_state(), state)
        self.assertFalse(self.emulator.get_video_enabled())

    def test_no_id_without_a_new_game(self):
        with mock.patch.object(_trainer_id, "FRAMES_UNTIL_PLAYER_ID", 0):
            self.assertIsNone(_trainer_id.preview_new_game().trainer_id)

    def test_skipped_frames_would_have_given_the_same_id(self):
        self._run(20)
        frames_skipped = 0
        for _ in range(20):
            preview = _trainer_id.preview_new_game()
            for _ in range(preview.frames_with_same_result):
                self.emulator.run_single_frame()
                frames_skipped += 1
                self.assertEqual(_trainer_id.preview_new_game().trainer_id, preview.trainer_id)
            self.emulator.run_single_frame()
        self.assertGreater(frames_skipped, 15)

    def test_previews_only_once_for_each_time_the_menu_reads_the_buttons(self):
        self._run(20)
        with (
            mock.patch.object(_trainer_id, "FRAMES_PER_MENU_VISIT", 100),
            mock.patch.object(_trainer_id, "preview_new_game", wraps=_trainer_id.preview_new_game) as preview,
        ):
            self.assertEqual(self._choose(-1), (False, 100))
        self.assertLessEqual(preview.call_count, 51)


class TestStartingTheGame(unittest.TestCase):
    """`outcomes`: for each time the main menu is opened, the ID that came of it, or `None` if A was not pressed."""

    def start(self, *outcomes: int | None) -> int:
        self.visits = 0
        self.intro_delays = []
        remaining = list(outcomes)
        current = None

        def choose(trainer_id):
            nonlocal current
            self.visits += 1
            current = remaining.pop(0)
            yield
            return current is not None

        def read_symbol(name, size):
            return current.to_bytes(2, "big") + bytes(size - 2)

        def wait_frames(frames):
            if frames != 10:  # The pause once the main menu shows.
                self.intro_delays.append(frames)
            yield

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.profile = Path(directory.name)
        fake_context = SimpleNamespace(
            emulator=mock.Mock(),
            profile=SimpleNamespace(path=self.profile),
            config=SimpleNamespace(new_game=NewGame(trainer_id=777)),
        )
        self.read_symbol = read_symbol
        with (
            mock.patch.object(start_the_game, "context", fake_context),
            mock.patch.object(start_the_game, "console"),
            mock.patch.object(start_the_game, "find_text_on_screen", return_value=(1, 2)),
            mock.patch.object(start_the_game, "get_cursor_row_for_column", return_value=2),
            mock.patch.object(start_the_game, "wait_frames", wait_frames),
            mock.patch.object(start_the_game, "move_cursor_to_row", side_effect=lambda row, column: result(True)),
            mock.patch.object(start_the_game, "play_through_script", side_effect=result) as self.introduction,
            mock.patch.object(start_the_game, "choose_new_game_with_trainer_id", choose),
            mock.patch.object(start_the_game, "read_symbol", read_symbol),
            mock.patch.object(start_the_game, "read_trainer_id", lambda: current),
        ):
            for _ in Gen2StartTheGameMode()._start_or_continue_game():
                pass
        return fake_context.emulator.reset.call_count

    def test_the_introduction_follows_once_the_id_is_right(self):
        self.assertEqual(self.start(777), 1)
        self.introduction.assert_called_once()
        player_data = self.read_symbol("wGameData", _story_save.PLAYER_DATA_SIZE)
        self.assertTrue(_story_save.is_own_new_game(self.profile, player_data))

    def test_resets_when_the_id_did_not_come_up_or_was_a_different_one(self):
        self.assertEqual(self.start(None, 778, None, 777), 4)
        self.introduction.assert_called_once()

    def test_no_reset_repeats_the_timing_of_another(self):
        with self.assertRaises(BotModeError):
            self.start(*[None] * start_the_game.MAX_MENU_VISITS)
        self.assertEqual(len(self.intro_delays), start_the_game.MAX_MENU_VISITS)
        self.assertEqual(len(set(self.intro_delays)), start_the_game.MAX_MENU_VISITS)
        # The game ignores START before this, so shorter delays all lead to the same few IDs.
        self.assertGreaterEqual(min(self.intro_delays), 240)

    def test_gives_up_in_the_end(self):
        with self.assertRaisesRegex(BotModeError, "00777"):
            self.start(*[None] * start_the_game.MAX_MENU_VISITS)
        self.assertEqual(self.visits, start_the_game.MAX_MENU_VISITS)
        self.introduction.assert_not_called()


if __name__ == "__main__":
    unittest.main()
