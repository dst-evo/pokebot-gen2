"""
Runs the stats database benchmark on a tiny database. It does not need a ROM.

Run with: python -m unittest tests.test_stats_benchmark
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "utility" / "stats_benchmark.py"


class TestStatsBenchmark(unittest.TestCase):
    def test_measures_every_setting_and_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--directory", directory, "--encounters", "50", "--writes", "3"],
                capture_output=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for journal in ("delete", "truncate", "persist", "wal"):
                self.assertIn(f"{journal}, current", result.stdout)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
