import subprocess
import sys
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).parent.parent

# Imports the stats and dashboard code with libmgba, sounddevice and the GUI made unavailable.
SCRIPT = """
import importlib.abc, sys

class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in ("mgba", "sounddevice") or name.startswith(("modules.libmgba", "modules.gui")):
            raise ImportError("blocked " + name)

sys.meta_path.insert(0, Block())
import modules.encounter, modules.stats, modules.web.dashboard
"""


class TestImportsWithoutEmulator(unittest.TestCase):
    def test_stats_and_dashboard_need_neither_libmgba_nor_audio(self):
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT], cwd=REPOSITORY_ROOT, capture_output=True, text=True, timeout=60
        )
        self.assertEqual(0, result.returncode, result.stderr)


if __name__ == "__main__":
    unittest.main()
