"""
Tests for copying the stats while the bot writes to them (modules/web/live_database_copy.py).

Run with: python -m unittest tests.test_live_database_copy
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.web import live_database_copy
from modules.web.live_database_copy import DatabaseTooBusy, copy_live_database


class TestLiveDatabaseCopy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.target = Path(folder.name) / "stats.db", Path(folder.name) / "copy.db"
        # Like the bot's connection, but it doesn't wait at all if the database is locked.
        self.bot = sqlite3.connect(self.source, timeout=0)
        self.addCleanup(self.bot.close)
        self.bot.execute("CREATE TABLE encounters (id INTEGER PRIMARY KEY, data BLOB)")
        self.bot.execute("CREATE TABLE totals (encounters INT)")
        self.bot.execute("INSERT INTO totals VALUES (0)")
        for _ in range(400):
            self.write()
        patcher = mock.patch.object(live_database_copy, "PAGES_PER_STEP", 50)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.steps = 0

    def write(self) -> None:
        with self.bot:
            self.bot.execute("INSERT INTO encounters (data) VALUES (randomblob(4000))")
            self.bot.execute("UPDATE totals SET encounters = encounters + 1")

    def copied(self) -> tuple[int, int]:
        copy = sqlite3.connect(self.target)
        try:
            self.assertEqual("ok", copy.execute("PRAGMA integrity_check").fetchone()[0])
            return copy.execute("SELECT (SELECT COUNT(*) FROM encounters), encounters FROM totals").fetchone()
        finally:
            copy.close()

    def test_the_bot_can_write_at_any_time_and_the_copy_is_consistent(self):
        def write_sometimes():
            self.steps += 1
            if self.steps in (3, 6, 11):
                self.write()  # Fails if the copy keeps the database locked.

        copy_live_database(self.source, self.target, write_sometimes)
        self.assertGreater(self.steps, 11)
        self.assertEqual((403, 403), self.copied())

    def test_it_gives_up_when_the_bot_never_stops_writing(self):
        with mock.patch.object(live_database_copy, "GIVE_UP_AFTER_SECONDS", 0.2):
            with self.assertRaises(DatabaseTooBusy):
                copy_live_database(self.source, self.target, self.write)

    def test_it_can_be_cancelled(self):
        def cancel():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            copy_live_database(self.source, self.target, cancel)
        self.write()


if __name__ == "__main__":
    unittest.main()
