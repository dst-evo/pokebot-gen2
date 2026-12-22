"""
Runs pokebot.py itself, in a disposable folder and with stand-ins for everything it starts: when an
update counts as successful, and that `--replace-save` copies the game before the emulator opens it.

Run with: python -m unittest tests.test_launcher
"""

import io
import json
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock
from zipfile import ZipFile

import installation
import updater

LAUNCHER = Path(__file__).parent.parent / "pokebot.py"


class Closed(Exception):
    """The user closed the window that asks for a profile."""


class TestLauncher(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copy(LAUNCHER, self.root / "pokebot.py")
        (self.root / ".git").mkdir()  # Skips the update check.
        self.profiles = self.root / "profiles"
        self.profile_path = self.profiles / "red"
        self.profile_path.mkdir(parents=True)
        (self.profile_path / "metadata.yml").write_text("")
        self.save = self.profile_path / "current_save.sav"
        self.save.write_bytes(b"original")
        self.profile = SimpleNamespace(
            path=self.profile_path, rom=SimpleNamespace(is_crystal=True, game_name="Crystal")
        )
        self.context = SimpleNamespace(emulator=None, config=mock.Mock(), save_last_run=mock.Mock())
        self.emulator = mock.Mock()
        self.gui = mock.Mock()
        self.main_loop = mock.Mock()

    def launch(self, *arguments):
        stubs = {
            "requirements": {"check_requirements": mock.Mock()},
            "modules.runtime": {"get_base_path": lambda: self.root},
            "modules.debug": {"debug": mock.Mock()},
            "modules.context": {"context": self.context},
            "modules.console": {"console": mock.Mock()},
            "modules.exceptions_hook": {"register_exception_hook": mock.Mock()},
            "modules.game": {"set_rom": mock.Mock()},
            "modules.libmgba": {"LibmgbaEmulator": self.emulator},
            "modules.main": {"main_loop": self.main_loop},
            "modules.modes": {
                "get_bot_mode_names": lambda: ["Manual", "Spin", "Start the Game"],
                "__path__": sys.modules["modules.modes"].__path__,
            },
            "modules.modes._interface": {"BotModeError": RuntimeError},
            "modules.modes.gen2": {"__path__": [str(LAUNCHER.parent / "modules/modes/gen2")]},
            "modules.plugins": {"load_plugins": mock.Mock()},
            "modules.profiles": {
                "PROFILES_DIRECTORY": self.profiles,
                "Profile": object,
                "load_profile_by_name": lambda name: self.profile,
            },
            "modules.gui": {"PokebotGui": lambda *args, **kwargs: self.gui, "__path__": []},
            "modules.gui.headless": {"PokebotHeadless": lambda *args: self.gui},
        }
        modules = {}
        for name, attributes in stubs.items():
            modules[name] = ModuleType(name)
            vars(modules[name]).update(attributes)
        with (
            mock.patch.dict(sys.modules, modules),
            mock.patch.object(sys, "argv", ["pokebot.py", *arguments]),
            mock.patch("signal.signal"),
            mock.patch("atexit.register"),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            sys.modules.pop("modules.modes.gen2._story_save", None)
            runpy.run_path(str(self.root / "pokebot.py"), run_name="__main__")

    def stage_update(self):
        journal = self.root / ".pokebot-update"
        journal.mkdir()
        (journal / "old").mkdir()
        (journal / "originals.json").write_text("{}")
        (journal / "phase").write_text("ready")
        return journal

    def test_an_update_is_confirmed_before_a_profile_is_chosen(self):
        self.gui.run_profile_selection.side_effect = Closed
        journal = self.stage_update()
        with self.assertRaises(Closed):
            self.launch()
        self.assertFalse(journal.exists())
        self.assertFalse(installation.before_start(self.root))

    def test_a_mistyped_argument_does_not_undo_an_update(self):
        journal = self.stage_update()
        with self.assertRaises(SystemExit):
            self.launch("missing", "--headless")
        self.assertFalse(journal.exists())

    def test_code_that_does_not_load_leaves_the_update_to_be_undone(self):
        journal = self.stage_update()
        with mock.patch.object(installation, "startup_succeeded") as succeeded:
            with mock.patch("argparse.ArgumentParser.parse_args", side_effect=ImportError), self.assertRaises(
                ImportError
            ):
                self.launch("red")
            succeeded.assert_not_called()
        self.assertEqual((journal / "phase").read_text(), "starting")

    def test_replacing_a_save_copies_it_before_the_emulator_opens_it(self):
        def open_emulator(profile, on_frame, load_current_state):
            (backup,) = (self.profile_path / "backups").iterdir()
            self.assertEqual((backup / "current_save.sav").read_bytes(), b"original")
            self.assertFalse(load_current_state)
            return mock.Mock()

        self.emulator.side_effect = open_emulator
        self.launch("red", "--bot-mode", "Start the Game", "--replace-save")
        self.emulator.assert_called_once()
        self.main_loop.assert_called_once()
        self.assertTrue(self.context.replace_save_once)

    def test_a_failed_copy_never_opens_the_emulator(self):
        with mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")), self.assertRaises(SystemExit):
            self.launch("red", "--bot-mode", "Start the Game", "--replace-save")
        self.emulator.assert_not_called()
        self.assertEqual(self.save.read_bytes(), b"original")

    def test_replacing_a_save_has_to_be_asked_for_precisely(self):
        story = ("--bot-mode", "Start the Game")
        for arguments in ((*story,), ("red",), ("red", "--bot-mode", "Spin"), ("red", *story, "--resume")):
            with self.subTest(arguments), self.assertRaises(SystemExit):
                self.launch(*arguments, "--replace-save")
        self.profile.rom.is_crystal = False
        with self.assertRaises(SystemExit):
            self.launch("red", *story, "--replace-save")
        self.emulator.assert_not_called()

    def test_only_a_run_that_stopped_in_start_the_game_is_known_to_be_its_own(self):
        self.save.write_bytes(bytes(32768))
        for last_mode, arguments, expected in (
            ("Start the Game", ("--resume",), True),
            ("Start the Game", ("--bot-mode", "Start the Game"), True),
            ("Start the Game", ("--bot-mode", "Spin"), False),
            ("Manual", ("--bot-mode", "Start the Game"), False),
        ):
            (self.profile_path / "last_run.json").write_text(json.dumps({"bot_mode": last_mode, "emulation_speed": 1}))
            with self.subTest(last_mode, arguments=arguments):
                self.launch("red", *arguments)
                self.assertIs(self.context.resume_story_once, expected)


class TestExtractUpdate(unittest.TestCase):
    def test_a_download_is_staged_and_a_broken_one_changes_nothing(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "pokebot.py").write_text("old = 1")
        release = mock.Mock(download_filename="update.zip")
        with mock.patch.object(updater, "get_base_path", return_value=root), mock.patch.object(updater, "console"):
            (root / "update.zip").write_bytes(b"not a zip")
            self.assertFalse(updater.extract_update_file(release))
            self.assertEqual((root / "pokebot.py").read_text(), "old = 1")

            with ZipFile(root / "update.zip", "w") as archive:
                for name in installation.REQUIRED:
                    archive.writestr(name, "new = 1")
            self.assertTrue(updater.extract_update_file(release))
        self.assertEqual((root / "pokebot.py").read_text(), "new = 1")
        self.assertEqual((root / ".pokebot-update/old/pokebot.py").read_text(), "old = 1")


if __name__ == "__main__":
    unittest.main()
