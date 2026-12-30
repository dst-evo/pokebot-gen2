"""
Going on after a crash: whatever moment the bot dies at, a caught Pokémon must be in the game and in the stats exactly
once, and contradicting files must never be used without asking.

The game is a fake one, whose party is in its state and whose PC box is in its save (as in the real games.)
"""

import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules import recovery as recovery_module, recovery_files, save_backups
from modules.background_writer import BackgroundWriter
from modules.battle_state import BattleOutcome, EncounterType
from modules.battery_save import CRYSTAL_GAME_DATA, SRAM_SIZE, battery_digest, saved_game_digest
from modules.recovery import Recovery, StartingPosition, choose_starting_position, put_battery_back
from modules.recovery_files import Position, RecoveryError, RecoveryFiles
from tests.gen2_fixtures import SENTRET, SHINY_DV_BYTES, make_pokemon
from tests.test_stats_database import log_encounters

BOX_OFFSET = 0x4000


class ProcessDies(BaseException):
    """Not an `Exception`, so that no error handler gets to see it."""


class DiesAtStep:
    """Counts the steps that change something on the disk, and ends the process before or after one of them."""

    def __init__(self, step: int | None = None):
        self.step = step
        self.count = 0

    def reached(self) -> None:
        self.count += 1
        if self.count == self.step:
            raise ProcessDies

    def around(self, function):
        def wrapper(*args, **kwargs):
            self.reached()
            result = function(*args, **kwargs)
            self.reached()
            return result

        return wrapper


class FakeGame:
    def __init__(self, profile: Path, state: bytes | None):
        self.save_path = profile / "current_save.sav"
        save = bytearray(self.save_path.read_bytes())
        self.saves = save[CRYSTAL_GAME_DATA[0]]
        self.saved_party = save[CRYSTAL_GAME_DATA[0] + 1]
        # Without a state, CONTINUE on the title screen loads the saved game.
        self.party, self.in_battle = json.loads(state) if state is not None else (self.saved_party, False)

    @property
    def caught(self) -> int:
        return self.party + self.save_path.read_bytes()[BOX_OFFSET]

    def _write(self, offset: int, values: bytes) -> None:
        with self.save_path.open("r+b") as file:
            file.seek(offset)
            file.write(values)

    def catch(self, in_box: bool) -> None:
        if in_box:
            # The games put a Pokémon into the box right away, not only when the player saves.
            self._write(BOX_OFFSET, bytes([self.save_path.read_bytes()[BOX_OFFSET] + 1]))
        else:
            self.party += 1
        self.in_battle = False

    def save_in_game(self) -> None:
        self.saves += 1
        self._write(CRYSTAL_GAME_DATA[0], bytes([self.saves, self.party]))

    def capture(self) -> Position:
        return Position(json.dumps([self.party, self.in_battle]).encode(), self.save_path.read_bytes()[:SRAM_SIZE])


class RecoveryTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "rom.gbc").write_bytes(b"the ROM")
        self.path = root / "profile"
        self.path.mkdir()
        rom = SimpleNamespace(is_gen1=False, is_crystal=True, file=root / "rom.gbc")
        self.profile = SimpleNamespace(path=self.path, rom=rom)
        # With 48 bytes of clock data, as mGBA writes it.
        (self.path / "current_save.sav").write_bytes(bytes(SRAM_SIZE) + b"c" * 48)
        self.databases = []
        self.addCleanup(self._close_databases)
        for patch in (
            mock.patch("modules.context.context.emulator", None),
            mock.patch.object(recovery_module, "console"),
            log_encounters(False),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _close_databases(self):
        for database in self.databases:
            database._connection.close()
        self.databases.clear()

    def start(self):
        """:return: The game, its recovery and the stats, as after a start of the bot."""
        from modules.stats import StatsDatabase

        self._close_databases()
        position = choose_starting_position(self.profile)
        if position.save is not None:
            put_battery_back(self.profile, position.save)
        game = FakeGame(self.path, position.state)
        writer = BackgroundWriter("test", mock.Mock(side_effect=AssertionError))
        self.addCleanup(writer.close)
        recovery = Recovery(self.profile, game.capture, writer, position)
        stats = StatsDatabase(SimpleNamespace(path=self.path))
        self.databases.append(stats)
        recovery.reconcile(stats)
        return game, recovery, stats

    def encounter(self, shiny: bool = True):
        from modules.encounter import EncounterInfo, EncounterValue

        return EncounterInfo(
            pokemon=make_pokemon(SENTRET, SHINY_DV_BYTES if shiny else b"\x12\x34"),
            encounter_time=datetime.now(timezone.utc),
            type=EncounterType.Land,
            value=EncounterValue.Shiny if shiny else EncounterValue.Trash,
            map=SimpleNamespace(name="ROUTE_29"),
            coordinates=(12, 7),
            bot_mode="Spin",
            catch_filters_result=None,
        )

    @staticmethod
    def catches(stats) -> int:
        return sum(summary.catches for summary in stats._encounter_summaries.values())

    def assert_no_leftovers(self):
        # Two positions of two files each and the manifest. A crash can leave the files of a third one.
        self.assertLessEqual(len(list((self.path / "recovery").iterdir())), 7)


class TestDyingDuringACatch(RecoveryTestCase):
    """The whole catch, with the bot dying before and after every write, swap and commit."""

    def catch(self, game, recovery, stats, shiny, in_box, saves, encounter=None):
        if encounter is None:
            encounter = self.encounter(shiny)
            game.in_battle = True
            stats.log_encounter(encounter, finish_phase=True)
        recovery.on_encounter_started(encounter)
        game.catch(in_box)
        self.finish(game, recovery, stats, encounter, saves)

    def finish(self, game, recovery, stats, encounter, saves):
        recovery.on_encounter_ended(encounter, BattleOutcome.Caught, needs_save=saves)
        stats.log_end_of_battle(BattleOutcome.Caught, encounter)
        recovery.on_encounter_recorded()
        if saves:
            self.save(game, recovery)

    def save(self, game, recovery):
        self.steps.reached()
        game.save_in_game()
        self.steps.reached()
        recovery.on_game_saved()
        recovery._note_position(wait=True)

    def run_until_the_end(self, step, **options) -> bool:
        """:return: Whether the bot died."""
        from modules.stats import StatsDatabase

        self.steps = DiesAtStep()
        game, recovery, stats = self.start()
        recovery.note_position()
        self.steps.step = step
        with (
            mock.patch.object(
                recovery_files, "write_atomically", side_effect=self.steps.around(recovery_files.write_atomically)
            ),
            mock.patch.object(
                StatsDatabase, "_commit", autospec=True, side_effect=self.steps.around(StatsDatabase._commit)
            ),
        ):
            try:
                self.catch(game, recovery, stats, **options)
            except ProcessDies:
                return True
        return False

    def check(self, **options):
        for step in range(1, 200):
            with self.subTest(step=step, **options):
                died = self.run_until_the_end(step, **options)
                self.steps.step = None
                game, recovery, stats = self.start()
                self.assertEqual(game.caught, self.catches(stats))
                self.assert_no_leftovers()
                if recovery.problem is not None:
                    # Only in between the save and the next note. The saved game has the Pokémon, and nothing is lost.
                    self.assertEqual(game.caught, 1)
                    self.assertTrue(options["saves"])
                elif recovery.encounter is not None and recovery.encounter.stage == "open":
                    self.assertTrue(game.in_battle)
                    self.assertEqual(game.caught, 0)
                    # Finishing the battle after the restart counts it once, too.
                    encounter = self.encounter(options["shiny"])
                    encounter.is_repeat, encounter.logged_encounter = True, stats.last_encounter
                    if encounter.logged_encounter is not None:
                        self.catch(game, recovery, stats, **options, encounter=encounter)
                        self.assertEqual((game.caught, self.catches(stats)), (1, 1))
                elif recovery.save_is_missing:
                    self.assertEqual(game.caught, 1)
                    self.save(game, recovery)
                    self.assertFalse(recovery.save_is_missing)
                    game, recovery, stats = self.start()
                    self.assertIsNone(recovery.problem)
                    self.assertEqual((game.caught, self.catches(stats)), (1, 1))
                if not died:
                    self.assertEqual(game.caught, 1)
                    return
            self._start_over()
        self.fail("The catch never ended.")

    def _start_over(self):
        self._close_databases()
        (self.path / "stats.db").unlink(missing_ok=True)
        for file in (self.path / "recovery").iterdir():
            file.unlink()
        (self.path / "current_save.sav").write_bytes(bytes(SRAM_SIZE) + b"c" * 48)

    def test_into_the_party(self):
        self.check(shiny=True, in_box=False, saves=False)

    def test_into_the_party_with_a_save_afterwards(self):
        self.check(shiny=True, in_box=False, saves=True)

    def test_into_the_box_with_a_full_party(self):
        self.check(shiny=True, in_box=True, saves=False)

    def test_into_the_box_with_a_save_afterwards(self):
        self.check(shiny=True, in_box=True, saves=True)

    def test_a_pokemon_without_a_row_in_the_stats(self):
        self.check(shiny=False, in_box=True, saves=False)

    def test_an_outcome_is_only_applied_once(self):
        game, recovery, stats = self.start()
        for shiny in (True, False):
            encounter = self.encounter(shiny)
            stats.log_encounter(encounter, finish_phase=True)
            recovery.on_encounter_started(encounter)
            recovery.on_encounter_ended(encounter, BattleOutcome.Caught, needs_save=False)
            ended = recovery.encounter
            before = self.catches(stats)
            self.assertTrue(stats.log_recovered_outcome(ended))
            self.assertFalse(stats.log_recovered_outcome(ended))
            self.assertEqual(self.catches(stats), before + 1)
            recovery.on_encounter_recorded()

    def fail_writes(self, failing: range, **options):
        """Runs a whole catch while the disk refuses some of the writes. :return: What a new start finds."""
        game, recovery, stats = self.start()
        recovery.note_position()
        real, calls = recovery_files.write_atomically, []

        def write(path, content):
            calls.append(path)
            if len(calls) in failing:
                raise OSError("No space left on device")
            real(path, content)

        with mock.patch.object(recovery_files, "write_atomically", side_effect=write):
            self.catch(game, recovery, stats, **options)
        self.assertEqual(self.catches(stats), 1)
        return self.start()

    def test_writes_that_fail_do_not_lead_to_a_second_catch(self):
        """The bot goes on after each of them, but dies soon after the catch."""
        for options in (
            {"shiny": True, "in_box": False, "saves": False},
            {"shiny": True, "in_box": True, "saves": True},
            {"shiny": False, "in_box": False, "saves": False},
        ):
            self.steps = DiesAtStep()
            for first in range(1, 15):
                for how_many in (1, 2, 3, 100):
                    with self.subTest(first=first, how_many=how_many, **options):
                        game, recovery, stats = self.fail_writes(range(first, first + how_many), **options)
                        self.assertFalse(game.in_battle)
                        self.assertEqual(self.catches(stats), 1)
                        if recovery.problem is None:
                            self.assertEqual(game.caught, 1)
                    self._start_over()

    def test_the_position_is_noted_again_soon_after_a_failure(self):
        for first in (4, 5, 6):
            with self.subTest(first=first):
                self.steps = DiesAtStep()
                game, recovery, stats = self.start()
                recovery.note_position()
                real, calls = recovery_files.write_atomically, []

                def write(path, content):
                    calls.append(path)
                    if len(calls) == first:
                        raise OSError("No space left on device")
                    real(path, content)

                with mock.patch.object(recovery_files, "write_atomically", side_effect=write):
                    self.catch(game, recovery, stats, shiny=True, in_box=False, saves=False)
                recovery.on_frame(lambda: True, self.fail)
                self.assertTrue(recovery._writer.flush(5))
                game, recovery, stats = self.start()
                self.assertIsNone(recovery.problem)
                self.assertEqual((game.caught, self.catches(stats)), (1, 1))
            self._start_over()

    def test_battles_that_were_not_a_catch_need_no_decision(self):
        game, recovery, stats = self.start()
        self.steps = DiesAtStep()
        self.catch(game, recovery, stats, shiny=True, in_box=False, saves=False)
        for logged in (True, False):
            encounter = self.encounter(logged)
            stats.log_encounter(encounter, finish_phase=True)
            recovery.on_encounter_started(encounter)
            recovery.on_encounter_ended(encounter, BattleOutcome.RanAway, needs_save=False)
            stats.log_end_of_battle(BattleOutcome.RanAway, encounter)
            recovery.on_encounter_recorded()
            recovery.note_position()
        for _ in range(2):
            game, recovery, stats = self.start()
            self.assertIsNone(recovery.problem)
            recovery.note_position()
        # Also if the notes are gone and start anew.
        for file in (self.path / "recovery").iterdir():
            file.unlink()
        _, recovery, _ = self.start()
        recovery.note_position()
        self.assertIsNone(self.start()[1].problem)

    def test_a_battle_that_the_stats_know_the_end_of_is_not_repeated(self):
        """If the disk refused the note after the battle, but the stats could still be written."""
        game, recovery, stats = self.start()
        encounter = self.encounter()
        game.in_battle = True
        stats.log_encounter(encounter, finish_phase=True)
        recovery.on_encounter_started(encounter)
        game.catch(in_box=False)
        with mock.patch.object(recovery_files, "write_atomically", side_effect=OSError("No space left on device")):
            self.finish(game, recovery, stats, encounter, saves=False)
        game, recovery, stats = self.start()
        self.assertIn("already have the end of the battle", recovery.problem)
        self.assertFalse(game.in_battle)
        self.assertEqual(self.catches(stats), 1)
        # The files are still there for the user, and only copied once however often the bot is started.
        self.start()
        (copy,) = (self.path / "backups").iterdir()
        self.assertTrue((copy / "manifest.json").is_file())


class TestStartingPosition(RecoveryTestCase):
    def note(self, count: int = 1):
        game, recovery, _ = self.start()
        for _ in range(count):
            game.party += 1
            self.assertTrue(recovery.note_position())
        return game, recovery

    def party(self) -> int | None:
        position = choose_starting_position(self.profile)
        return json.loads(position.state)[0] if position.state is not None else None

    def generation_files(self, suffix: str) -> list[Path]:
        return sorted((self.path / "recovery").glob(f"*{suffix}"))

    def test_a_profile_from_an_older_version(self):
        self.assertEqual(choose_starting_position(self.profile), StartingPosition())
        (self.path / "current_state.ss1").write_bytes(b"[3, false]")
        self.assertEqual(self.party(), 3)

    def test_the_newest_of_two_positions_is_used(self):
        self.note(5)
        self.assertEqual(self.party(), 5)
        self.assertEqual(len(self.generation_files(".state")), 2)
        self.assert_no_leftovers()

    def test_a_state_that_somebody_put_there_wins(self):
        self.note()
        (self.path / "current_state.ss1").write_bytes(b"[9, false]")
        self.assertEqual(self.party(), 9)
        self.assertIsNone(choose_starting_position(self.profile).problem)

    def test_a_removed_state_means_starting_from_the_save(self):
        (self.path / "current_state.ss1").write_bytes(b"[1, false]")
        self.note()
        self.assertEqual(self.party(), 2)
        (self.path / "current_state.ss1").unlink()
        self.assertIsNone(self.party())

    def test_the_save_goes_back_together_with_the_state(self):
        game, _ = self.note()
        noted = (self.path / "current_save.sav").read_bytes()
        game.catch(in_box=True)
        position = choose_starting_position(self.profile)
        self.assertIsNone(position.problem)
        self.assertEqual(position.save, noted[:SRAM_SIZE])
        put_battery_back(self.profile, position.save)
        self.assertEqual((self.path / "current_save.sav").read_bytes(), noted)
        # What was there instead is kept, outside the rotation.
        (kept,) = (self.path / "saves").glob("*_before-recovery.sav")
        self.assertEqual(kept.read_bytes()[BOX_OFFSET], 1)

    def test_a_newer_save_in_the_game_wins_and_the_user_is_asked(self):
        game, _ = self.note()
        game.save_in_game()
        position = choose_starting_position(self.profile)
        self.assertIn("saved after", position.problem)
        self.assertIsNone(position.state)
        self.assertIsNone(position.save)

    def test_a_damaged_position_falls_back_to_the_one_before(self):
        self.note(2)
        self.generation_files(".state")[-1].write_bytes(b"half")
        self.assertEqual(self.party(), 1)
        self.generation_files(".state")[0].unlink()
        self.assertIn("could not be read", choose_starting_position(self.profile).problem)

    def test_a_damaged_position_does_not_fall_back_across_a_catch(self):
        game, recovery, stats = self.start()
        recovery.note_position()
        encounter = self.encounter()
        stats.log_encounter(encounter, finish_phase=True)
        game.catch(in_box=False)
        recovery.on_encounter_ended(encounter, BattleOutcome.Caught, needs_save=False)
        stats.log_end_of_battle(BattleOutcome.Caught, encounter)
        recovery.on_encounter_recorded()
        self.generation_files(".state")[-1].write_bytes(b"half")
        position = choose_starting_position(self.profile)
        self.assertIsNone(position.state)
        self.assertIsNotNone(position.problem)

    def test_a_damaged_manifest_asks_the_user(self):
        self.note()
        for content in ("{", "[]", '{"version": 1, "generations": []}', '{"version": 2, "generations": [{}]}'):
            with self.subTest(content=content):
                (self.path / "recovery" / "manifest.json").write_text(content)
                self.assertIsNotNone(choose_starting_position(self.profile).problem)

    def test_another_rom_asks_the_user(self):
        self.note()
        self.profile.rom.file.write_bytes(b"another ROM")
        self.assertIn("another ROM", choose_starting_position(self.profile).problem)

    def test_a_failed_write_leaves_the_last_position(self):
        game, recovery = self.note()
        for failing_call in (1, 2, 3):
            with self.subTest(failing_call=failing_call):
                real, calls = recovery_files.write_atomically, []

                def write(path, content):
                    calls.append(path)
                    if len(calls) == failing_call:
                        raise OSError("No space left on device")
                    real(path, content)

                game.party = 7
                with mock.patch.object(recovery_files, "write_atomically", side_effect=write):
                    self.assertFalse(recovery.note_position())
                self.assertEqual(self.party(), 1)
        self.assertTrue(recovery.note_position())
        self.assertEqual(self.party(), 7)
        self.assert_no_leftovers()

    def test_an_unknown_encounter_stage_is_damage(self):
        _, recovery = self.note()
        encounter = self.encounter()
        recovery.on_encounter_started(encounter)
        manifest = self.path / "recovery" / "manifest.json"
        manifest.write_text(manifest.read_text().replace('"open"', '"else"'))
        with self.assertRaises(RecoveryError):
            RecoveryFiles(self.path).generations()


class TestCheckpoints(RecoveryTestCase):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        patch = mock.patch.object(recovery_module.time, "monotonic", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)
        self.game, self.recovery, _ = self.start()
        self.warn = mock.Mock()

    def frame(self, seconds: float, safe: bool = True) -> int:
        """:return: How many positions have been noted so far."""
        self.now += seconds
        self.recovery.on_frame(lambda: safe, self.warn)
        self.recovery._writer.flush(5)
        return self.recovery._generations[0].number if self.recovery._generations else 0

    def test_every_three_minutes(self):
        self.assertEqual([self.frame(60) for _ in range(7)], [1, 1, 1, 2, 2, 2, 3])
        self.warn.assert_not_called()

    def test_waits_for_a_safe_moment_and_warns_once(self):
        self.assertEqual([self.frame(100, safe=False) for _ in range(5)], [0] * 5)
        self.warn.assert_called_once()
        self.assertEqual(self.recovery.seconds_since_checkpoint, 500)
        self.assertEqual(self.frame(1), 1)
        self.assertEqual(self.recovery.seconds_since_checkpoint, 0)

    def test_right_after_a_save_in_the_game(self):
        self.recovery._is_due = False
        self.recovery.on_game_saved()
        self.assertEqual(self.frame(0, safe=False), 0)
        self.assertEqual(self.frame(0), 1)
        self.assertEqual(self.frame(0), 1)


class TestListeners(RecoveryTestCase):
    """What the battle listener and the recovery listener make of it."""

    def setUp(self):
        from modules.context import context
        from modules.modes.gen2 import _listeners

        super().setUp()
        self.listeners, self.bot = _listeners, context
        self.battle_mode, self.can_move = 0, True
        game, self.recovery, self.stats = self.start()
        config = context.config.battle.model_copy(update={"save_after_catching": True})
        for patch in (
            mock.patch.object(_listeners, "running_recovery", lambda: self.recovery),
            mock.patch.object(_listeners, "get_battle_mode", lambda: self.battle_mode),
            mock.patch.object(_listeners, "player_can_move", lambda: self.can_move),
            mock.patch.object(context, "stats", self.stats),
            mock.patch.object(context, "_current_bot_mode", "Spin"),
            mock.patch.object(context, "controller_stack", []),
            mock.patch.object(context.config, "battle", config),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def end_battle(self, outcome, shiny=True, action=None):
        from modules.modes import BattleAction

        listener = self.listeners.Gen2BattleListener()
        listener._encounter = self.encounter(shiny)
        listener._action = action or BattleAction.Catch
        listener._battle_owner = "Spin"
        self.stats.log_encounter(listener._encounter, finish_phase=True)
        if shiny:
            self.recovery.on_encounter_started(listener._encounter)
        listener._log_end_of_battle(outcome)

    def test_a_catch_waits_for_the_save(self):
        self.end_battle(BattleOutcome.Caught)
        self.assertEqual(self.recovery.encounter.stage, "recorded")
        self.assertEqual(self.catches(self.stats), 1)

    def test_a_catch_by_hand_does_not_wait_for_a_save(self):
        self.bot._current_bot_mode = "Manual"
        self.end_battle(BattleOutcome.Caught)
        self.assertIsNone(self.recovery.encounter)
        self.assertIsNone(RecoveryFiles(self.path).generations()[0].encounter)

    def test_a_shiny_that_got_away_is_over_too(self):
        self.end_battle(BattleOutcome.OpponentFled)
        self.assertIsNone(self.recovery.encounter)
        self.assertIsNone(choose_starting_position(self.profile).problem)

    def test_ordinary_battles_write_nothing(self):
        from modules.modes import BattleAction

        self.end_battle(BattleOutcome.RanAway, shiny=False, action=BattleAction.RunAway)
        self.assertEqual(RecoveryFiles(self.path).generations(), [])

    def test_the_position_is_only_noted_where_the_mode_can_start_again(self):
        listener, mode = self.listeners.Gen2RecoveryListener(), mock.Mock(can_resume_from_here=False)
        listener.handle_frame(mode, None)
        mode.can_resume_from_here = True
        self.can_move = False
        listener.handle_frame(mode, None)
        self.recovery._writer.flush(5)
        self.assertEqual(self.recovery._generations, [])
        self.can_move = True
        listener.handle_frame(mode, None)
        self.recovery._writer.flush(5)
        self.assertEqual(len(self.recovery._generations), 1)

    def test_the_missing_save_is_made_up_for_once_and_not_in_manual_mode(self):
        listener = self.listeners.Gen2RecoveryListener()
        self.recovery.save_is_missing = True
        self.bot._current_bot_mode = "Manual"
        listener.handle_frame(None, None)
        self.assertEqual(self.bot.controller_stack, [])
        self.bot._current_bot_mode = "Spin"
        for _ in range(2):
            listener.handle_frame(None, None)
        self.assertEqual([entry.__name__ for entry in self.bot.controller_stack], ["finish_interrupted_catch"])

    def test_a_finished_battle_in_the_first_state_is_a_repeat(self):
        from modules.encounter import is_repeat_encounter

        self.end_battle(BattleOutcome.Caught)
        pokemon = make_pokemon(SENTRET, SHINY_DV_BYTES)
        with mock.patch("modules.encounter.running_recovery", lambda: self.recovery):
            self.recovery.may_replay_a_battle = True
            self.assertTrue(is_repeat_encounter(pokemon))
            self.listeners.Gen2RecoveryListener().handle_frame(None, None)
            self.assertFalse(is_repeat_encounter(pokemon))

    def test_modes_that_leave_their_spot_only_resume_there(self):
        from modules.modes.gen2 import _rematch
        from modules.modes.gen2.spin import Gen2SpinMode

        mode = Gen2SpinMode()
        self.assertTrue(mode.can_resume_from_here)
        mode.hunting_spot = ((24, 3), (10, 10))
        for position, expected in (
            (((24, 3), (10, 11)), True),
            (((24, 3), (12, 10)), False),
            (((1, 1), (10, 10)), False),
        ):
            node = SimpleNamespace(map=position[0], coordinates=position[1])
            with self.subTest(position=position), mock.patch.object(_rematch, "current_node", return_value=node):
                self.assertEqual(mode.can_resume_from_here, expected)


class TestSaveBackups(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.saves = Path(directory.name) / "saves"

    def test_only_unlabelled_copies_rotate(self):
        save_backups.write_labelled_copy(self.saves, b"labelled", "_before-load")
        with mock.patch.object(save_backups, "SAVE_BACKUPS_TO_KEEP", 2):
            for number in range(4):
                save_backups.write_save_backup(self.saves, bytes([number]))
        contents = [file.read_bytes() for file in self.saves.iterdir()]
        self.assertCountEqual(contents, [b"labelled", b"\x02", b"\x03"])

    def test_a_slow_disk_keeps_the_order_and_the_newest(self):
        may_go_on, done, errors = threading.Event(), [], []
        writer = BackgroundWriter("test", lambda kind, error: errors.append((kind, str(error))), limit=3)
        writer.submit("backup", lambda: (may_go_on.wait(5), done.append("first")))
        while writer._jobs:
            time.sleep(0.001)
        started = time.monotonic()
        for number in range(10):
            writer.submit("backup", lambda number=number: done.append(number))
        self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(writer.flush(0.01))
        may_go_on.set()
        self.assertTrue(writer.flush(5))
        self.assertEqual(done, ["first", 7, 8, 9])
        self.assertEqual(writer.dropped, 7)

        def fail():
            raise OSError("No space left on device")

        writer.submit("backup", fail)
        writer.submit("backup", lambda: done.append("after"))
        self.assertTrue(writer.close())
        self.assertEqual(errors, [("backup", "No space left on device")])
        self.assertEqual(done[-1], "after")

    def test_digests_ignore_what_is_not_progress(self):
        rom = SimpleNamespace(is_gen1=False, is_crystal=True)
        save = bytearray(SRAM_SIZE + 48)
        saved_game, battery = saved_game_digest(save, rom), battery_digest(save, rom)
        save[0x100] = save[SRAM_SIZE + 5] = 1  # Working memory and the clock.
        self.assertEqual((saved_game_digest(save, rom), battery_digest(save, rom)), (saved_game, battery))
        save[BOX_OFFSET] = 1
        self.assertEqual(saved_game_digest(save, rom), saved_game)
        self.assertNotEqual(battery_digest(save, rom), battery)
        save[CRYSTAL_GAME_DATA[0]] = 1
        self.assertNotEqual(saved_game_digest(save, rom), saved_game)


if __name__ == "__main__":
    unittest.main()
