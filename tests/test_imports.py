"""
Tests that the standalone programs only load what they need, and that names stay where plugins import them from.

Run with: python -m unittest tests.test_imports
"""

import subprocess
import sys
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).parent.parent


def modules_loaded_by(program: str) -> set[str]:
    code = f"import sys, {program}; print('\\n'.join(sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], cwd=REPOSITORY_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return set(result.stdout.split())


class TestImports(unittest.TestCase):
    def test_the_dashboard_and_the_control_helper_start_without_the_emulators_helpers(self):
        for program in ("dashboard", "control"):
            with self.subTest(program=program):
                loaded = modules_loaded_by(program)
                self.assertEqual(
                    set(),
                    loaded & {"mgba", "numpy", "tkinter", "modules.battle_state", "modules.pokemon", "modules.map"},
                )

    def test_plugins_still_find_the_battle_types_at_their_old_place(self):
        from modules import battle_state, battle_types

        self.assertIs(battle_types.BattleOutcome, battle_state.BattleOutcome)
        self.assertIs(battle_types.EncounterType, battle_state.EncounterType)


if __name__ == "__main__":
    unittest.main()
