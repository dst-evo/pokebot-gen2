"""Local archives and disposable installations, with no installer downloads."""

import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

import installation as install
import requirements


class TestInstallation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.release = {name: 'version = "new"' for name in install.REQUIRED}
        self.release["utility/new.py"] = "pass"
        for name in install.REQUIRED:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('version = "old"')
        for name in (
            "profiles/a/current_save.sav",
            "profiles/battle.yml",
            "plugins/plugin.py",
            "roms/a.gbc",
            "config.yml",
        ):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"unchanged")
            self.release[name] = "replacement"
            self.addCleanup(lambda p=path: self.assertEqual(p.read_bytes(), b"unchanged"))

    def apply(self, files=None, package=install.APP):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            for name, content in (files if files is not None else self.release).items():
                archive.writestr(name, content)
        with ZipFile(data) as archive:
            install.install(self.root, archive, package)

    def check(self, version):
        for name in install.REQUIRED:
            self.assertEqual((self.root / name).read_text(), f'version = "{version}"')
        self.assertEqual((self.root / "utility/new.py").exists(), version == "new")

    def test_updates_replace_every_script_of_the_bot(self):
        scripts = {path.name for path in Path(install.__file__).parent.glob("*.py")}
        self.assertEqual(scripts - set(install.MANAGED[install.APP]), set())

    def test_startup_commits_and_a_second_update_works(self):
        for _ in range(2):
            self.apply()
            self.assertFalse(install.before_start(self.root))
            self.assertTrue((self.root / ".pokebot-update/old/modules/main.py").is_file())
            install.startup_succeeded(self.root)
            self.assertFalse(install.before_start(self.root))
            self.check("new")
            self.assertFalse((self.root / ".pokebot-update").exists())

    def test_help_keeps_a_staged_update_pending(self):
        self.apply()
        self.assertFalse(install.before_start(self.root, launching=False))
        self.assertFalse(install.before_start(self.root))
        install.startup_succeeded(self.root)
        self.check("new")

    def test_failed_first_launch_reverts_on_restart(self):
        self.apply()
        self.assertFalse(install.before_start(self.root))
        self.assertTrue(install.before_start(self.root))
        self.check("old")
        self.assertFalse(install.before_start(self.root))

    def test_interrupt_between_directory_moves_and_again_during_rollback(self):
        original = Path.replace

        def interrupt(path, target):
            if path.name == "modules":
                raise KeyboardInterrupt
            return original(path, target)

        with mock.patch.object(Path, "replace", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.apply()
            with self.assertRaises(KeyboardInterrupt):
                install.before_start(self.root)
        self.assertTrue(install.before_start(self.root))
        self.check("old")
        self.apply()
        self.check("new")

    def test_transient_windows_lock_during_install_and_rollback(self):
        original = Path.replace
        failures = []

        def temporarily_locked(path, target):
            if path.name == "requirements.py" and path.parent.name not in failures:
                failures.append(path.parent.name)
                error = PermissionError("temporarily locked")
                error.winerror = 5
                raise error
            return original(path, target)

        with mock.patch.object(Path, "replace", temporarily_locked):
            self.apply()
            self.check("new")
            self.assertFalse(install.before_start(self.root))
            self.assertTrue(install.before_start(self.root))
            self.check("old")
        self.assertEqual(failures, ["new", "old"])

    def test_locked_file_or_disk_full_after_first_swap_rolls_back(self):
        original = Path.replace
        locked = PermissionError("locked DLL")
        locked.winerror = 32
        for error in (locked, OSError(28, "disk full")):

            def fail(path, target):
                if path.name == "requirements.py" and path.parent.name == "new":
                    raise error
                return original(path, target)

            with mock.patch.object(Path, "replace", fail), mock.patch.object(install.time, "sleep") as sleep:
                with self.assertRaises(OSError):
                    self.apply()
                self.assertEqual(sleep.call_count, 4 if error is locked else 0)
            self.check("old")
            self.assertFalse(install.before_start(self.root))

    def test_failed_validation_or_extraction_changes_nothing(self):
        for broken in ({"modules/main.py": "bad syntax"}, {"modules/main.py": ""}):
            with self.assertRaises((SyntaxError, ValueError)):
                self.apply(self.release | broken)
            self.check("old")
        with mock.patch("installation.shutil.copyfileobj", side_effect=OSError("full")), self.assertRaises(OSError):
            self.apply()
        self.assertFalse(install.before_start(self.root))
        self.check("old")

    def test_paths_outside_the_installation_are_refused(self):
        for name in (
            "modules/../../evil.py",
            "modules/./evil.py",
            "modules//evil.py",
            "modules/..\\evil.py",
            "modules/C:evil.py",
        ):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "Invalid package path"):
                self.apply(self.release | {name: "pass"})
            self.assertFalse((self.root / ".pokebot-update").exists())
            self.check("old")
        self.assertEqual(list(self.root.parent.glob("evil.py")) + list(self.root.rglob("*evil.py")), [])

    def test_mgba_validation_in_a_fresh_interpreter(self):
        directory = self.root / "mgba"
        directory.mkdir()
        self.assertFalse(install.mgba_works(self.root))
        for name in install.MGBA_MODULES:
            (directory / (name + ".py")).write_text("pass")
        self.assertFalse(install.mgba_works(self.root))
        (directory / "__init__.py").write_text("ffi = lib = libmgba_version_string = 1")
        self.assertTrue(install.mgba_works(self.root))
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(sys.executable, 30)):
            self.assertFalse(install.mgba_works(self.root))

    def test_recheck_after_swap_and_recover_a_binding_interruption(self):
        old = self.root / "mgba/old"
        old.parent.mkdir()
        old.write_bytes(b"working")
        for result, error in ((False, RuntimeError), (KeyboardInterrupt, KeyboardInterrupt)):
            with mock.patch.object(install, "mgba_works", side_effect=[True, result]), self.assertRaises(error):
                self.apply({"mgba/core.py": "pass"}, install.LIBRARY)
            install.before_start(self.root)
            self.assertEqual(old.read_bytes(), b"working")
        with mock.patch.object(install, "mgba_works", return_value=True):
            self.apply({"mgba/core.py": "pass"}, install.LIBRARY)
        self.assertFalse(old.exists())

    def test_requirements_marker_cannot_mask_an_invalid_binding(self):
        (self.root / ".last-requirements-check").write_text(requirements.get_requirements_hash())
        with (
            mock.patch.object(requirements, "get_base_path", return_value=self.root),
            mock.patch.object(requirements, "update_requirements", return_value=False) as repair,
            mock.patch("builtins.input", side_effect=AssertionError),
        ):
            self.assertFalse(requirements.check_requirements())
            repair.assert_called_once()
