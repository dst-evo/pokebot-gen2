"""Writes that must never cost the previous version of a file, whatever goes wrong during them."""

import errno
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import durable_files
from modules.durable_files import _temporary_name, remove_leftovers, write_atomically
from modules.files import write_file


class TestWriteAtomically(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.file = self.directory / "current_state.ss1"

    def _names(self) -> list[str]:
        return sorted(path.name for path in self.directory.iterdir())

    def test_creates_and_replaces_text_and_bytes(self):
        write_atomically(self.file, "Pokémon\n")
        self.assertEqual(self.file.read_bytes(), "Pokémon\n".encode("utf-8"))
        write_atomically(self.file, b"\x00\xff")
        self.assertEqual(self.file.read_bytes(), b"\x00\xff")
        self.assertEqual(self._names(), [self.file.name])

    @unittest.skipIf(os.name == "nt", "Windows has no such permissions")
    def test_keeps_the_permissions_of_the_file(self):
        self.file.write_text("old")
        self.file.chmod(0o600)
        write_atomically(self.file, "new")
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_a_failure_at_any_step_leaves_the_old_file_and_no_leftovers(self):
        disk_full = OSError(errno.ENOSPC, "No space left on device")
        for step in ("os.fsync", "shutil.copymode", "os.replace"):
            with self.subTest(step=step):
                self.file.write_text("old")
                with patch(f"modules.durable_files.{step}", side_effect=disk_full), self.assertRaises(OSError):
                    write_atomically(self.file, "new")
                self.assertEqual(self.file.read_text(), "old")
                self.assertEqual(self._names(), [self.file.name])

    def test_a_failed_clean_up_does_not_hide_why_the_write_failed(self):
        with (
            patch("modules.durable_files.os.replace", side_effect=OSError(errno.ENOSPC, "disk full")),
            patch.object(Path, "unlink", side_effect=OSError(errno.EIO, "clean-up failed")),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            write_atomically(self.file, "new")

    def test_concurrent_writers_do_not_mix_or_lose_a_write(self):
        contents = [bytes([number]) * 50_000 for number in range(8)]
        errors = []

        def write(content: bytes) -> None:
            try:
                for _ in range(5):
                    write_atomically(self.file, content)
            except OSError as error:
                errors.append(error)

        threads = [threading.Thread(target=write, args=(content,)) for content in contents]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertIn(self.file.read_bytes(), contents)
        self.assertEqual(self._names(), [self.file.name])
        self.assertEqual(len(durable_files._target_locks), 0)

    def test_only_old_temporary_files_are_leftovers(self):
        old, fresh = self.directory / _temporary_name("a.json"), self.directory / _temporary_name("b.json")
        foreign = [self.directory / name for name in (".unrelated.tmp", ".notes.2.tmp", ".a.json.1.x.tmp")]
        for file in (old, fresh, self.file, *foreign):
            file.write_text("x")
        two_hours_ago = time.time() - 2 * 60 * 60
        for file in (old, self.file, *foreign):
            os.utime(file, (two_hours_ago, two_hours_ago))
        remove_leftovers(self.directory)
        self.assertEqual(self._names(), sorted(file.name for file in (fresh, self.file, *foreign)))


class TestWriteFile(unittest.TestCase):
    def test_creates_the_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "new" / "flags.txt"
            self.assertTrue(write_file(file, "a\n"))
            self.assertEqual(file.read_text(), "a\n")

    def test_a_failure_is_reported_and_printed(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("modules.durable_files.os.replace", side_effect=OSError("disk full")),
            patch("modules.files.console.print") as printed,
        ):
            file = Path(directory) / "flags.txt"
            self.assertFalse(write_file(file, "a\n"))
            self.assertIn("flags.txt: disk full", printed.call_args.args[0])
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
