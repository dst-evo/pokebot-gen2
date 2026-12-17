"""
Smoke tests: every module imports and the bot's command line starts. These do not need a
ROM, but they do need libmgba-py (in `mgba/`), PortAudio and Tk, as the bot itself does.

Without libmgba-py they are skipped, except on CI (where the `CI` environment variable is set.)

Run with: python -m unittest tests.test_smoke
"""

import importlib
import importlib.util
import os
import pkgutil
import subprocess
import sys
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).parent.parent

# Modules that need optional packages, which are not in `requirements.py`.
OPTIONAL_MODULES = {"modules.gui.glfw": "glfw"}


def libmgba_is_available() -> bool:
    try:
        import mgba.core  # noqa: F401
    except Exception:
        return False
    return True


requires_libmgba = unittest.skipUnless(
    libmgba_is_available() or os.environ.get("CI"), "libmgba-py is not installed (see `requirements.py`)"
)


@requires_libmgba
class TestImports(unittest.TestCase):
    def test_libmgba_has_the_game_boy_core(self):
        import mgba.core
        import mgba.gb  # noqa: F401

        self.assertTrue(hasattr(mgba.core, "load_path"))

    def test_all_modules_import(self):
        import modules

        for module in pkgutil.walk_packages(modules.__path__, "modules."):
            optional_dependency = OPTIONAL_MODULES.get(module.name)
            if optional_dependency is not None and importlib.util.find_spec(optional_dependency) is None:
                continue
            with self.subTest(module=module.name):
                importlib.import_module(module.name)

    def test_bot_modes_are_registered(self):
        from modules.modes import get_bot_mode_names

        names = get_bot_mode_names()
        self.assertIn("Manual", names)
        self.assertGreater(len(names), 1)


@requires_libmgba
class TestCommandLine(unittest.TestCase):
    def run_script(self, *arguments: str) -> subprocess.CompletedProcess:
        # `pokebot.py` checks the requirements on its first start, which installs packages.
        # Pretend that this has already happened, as CI has installed them.
        from requirements import get_requirements_hash

        marker = REPOSITORY_ROOT / ".last-requirements-check"
        previous = marker.read_text() if marker.is_file() else None
        marker.write_text(get_requirements_hash())
        try:
            return subprocess.run(
                [sys.executable, *arguments],
                cwd=REPOSITORY_ROOT,
                capture_output=True,
                text=True,
                timeout=120,
                stdin=subprocess.DEVNULL,
            )
        finally:
            if previous is None:
                marker.unlink()
            else:
                marker.write_text(previous)

    def test_pokebot_help(self):
        result = self.run_script("pokebot.py", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--headless", result.stdout)
        self.assertIn("Soft Resets", result.stdout)

    def test_headless_with_a_profile_that_does_not_exist(self):
        result = self.run_script("pokebot.py", "no-such-profile-xyz", "--headless")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("There is no profile called 'no-such-profile-xyz'", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        result = self.run_script("pokebot.py", "--headless")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--headless needs the name of a profile", result.stderr)

    def test_dashboard_help(self):
        result = self.run_script("dashboard.py", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--database", result.stdout)


if __name__ == "__main__":
    unittest.main()
