"""
Tests for how the fight log gets into the stats database: in the background, whatever happens to the database, and
the upgrade to schema version 7. These do not need a ROM.

Run with: python -m unittest tests.test_trainer_log_storage
"""

import sqlite3
import time
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest import mock

from modules import load_position, shutdown, stats_background_writer
from modules.battle_state import BattleOutcome
from modules.stats import StatsDatabase, current_schema_version
from modules.stats_trainer_log import TRAINER_LOG_TABLES, is_layout_outdated
from tests.test_trainer_log import WithDatabase

# The tables as the first two versions of the log made them, before any release.
WITHOUT_PROFILE = """
    CREATE TABLE rematch_rounds (round_id INTEGER PRIMARY KEY, game TEXT NOT NULL, start_time DATETIME NOT NULL,
        end_time DATETIME DEFAULT NULL, game_time TEXT NOT NULL, slot TEXT DEFAULT NULL, reason TEXT NOT NULL,
        result TEXT DEFAULT NULL, bot_mode TEXT, money_before INTEGER NOT NULL, money_after INTEGER DEFAULT NULL,
        balls_before INTEGER NOT NULL, balls_after INTEGER DEFAULT NULL);
    CREATE TABLE rematch_round_events (event_id INTEGER PRIMARY KEY, round_id INTEGER NOT NULL,
        event_time DATETIME NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
    CREATE TABLE trainer_fights (fight_id INTEGER PRIMARY KEY, round_id INTEGER DEFAULT NULL, game TEXT NOT NULL,
        start_time DATETIME NOT NULL, end_time DATETIME NOT NULL, trainer TEXT NOT NULL, map TEXT, bot_mode TEXT,
        outcome INTEGER NOT NULL, prize_money INTEGER NOT NULL);
    CREATE INDEX trainer_fights_round_id ON trainer_fights (round_id);
"""
WITH_PROFILE = WITHOUT_PROFILE.replace("game TEXT NOT NULL", "profile TEXT NOT NULL, game TEXT NOT NULL").replace(
    "prize_money INTEGER NOT NULL", "prize_money INTEGER NOT NULL, may_be_undone INTEGER NOT NULL DEFAULT 0"
)
WITH_ATTEMPTS = WITH_PROFILE.replace("prize_money INTEGER NOT NULL", "prize_money INTEGER DEFAULT NULL")


class WithLock(WithDatabase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(stats_background_writer, "RETRY_DELAY_SECONDS", 0.05)
        patch.start()
        self.addCleanup(patch.stop)

    def lock(self) -> sqlite3.Connection:
        """Another program that keeps the database to itself."""
        connection = sqlite3.connect(self.stats.database_path, isolation_level=None)
        self.addCleanup(connection.close)
        connection.execute("BEGIN IMMEDIATE")
        return connection


class TestBackgroundWriter(WithLock):
    def log_a_round(self) -> None:
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        log.log_event("berry", "Berry (Route 29)")
        log.log_fight(self.fight(round_=log.current_round), BattleOutcome.Won, 1064)
        log.finish_round("done", 1064, 12)

    def test_a_locked_database_does_not_hold_up_the_bot(self):
        other = self.lock()
        start = time.monotonic()
        self.log_a_round()
        self.log_a_round()
        self.assertLess(time.monotonic() - start, 1)
        self.assertFalse(self.stats.trainer_log.flush(0.2))

        other.rollback()
        rounds = self.dashboard()["rounds"]
        self.assertEqual([entry["result"] for entry in rounds], ["done", "done"])
        for entry in rounds:
            self.assertEqual([fight["trainer"] for fight in entry["fights"]], ["Youngster Joey"])
            self.assertEqual([event["kind"] for event in entry["events"]], ["berry"])

    def test_encounter_statistics_are_not_affected(self):
        self.stats.set_data("before", "1")
        for number in range(20):
            self.log_a_round()
            self.stats.set_data(f"key {number}", str(number))
        self.assertEqual(len(self.dashboard()["rounds"]), 20)
        reopened = self.open_database()
        self.assertEqual([reopened.get_data(f"key {number}") for number in range(20)], [str(n) for n in range(20)])

    def test_a_full_queue_reports_the_gap(self):
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        self.assertTrue(log.flush())
        other = self.lock()
        with mock.patch.object(stats_background_writer, "MAX_WAITING_JOBS", 2):
            for number in range(5):
                log.log_event("berry", str(number))
        other.rollback()
        (entry,) = self.dashboard()["rounds"]
        self.assertEqual(
            [(event["kind"], event["text"]) for event in entry["events"]],
            [("berry", "0"), ("berry", "1"), ("gap", "3")],
        )

    def test_an_entry_that_cannot_be_written_does_not_take_the_others_with_it(self):
        other = self.lock()
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        log._submit("INSERT INTO no_such_table VALUES (1)")
        log.log_event("berry", "Berry")
        other.rollback()
        self.assertTrue(log.flush())
        log.finish_round("done", 1000, 12)
        (entry,) = self.dashboard()["rounds"]
        self.assertEqual((entry["result"], {event["kind"] for event in entry["events"]}), ("done", {"berry", "gap"}))

    def test_a_round_that_got_lost_does_not_take_its_fights_with_it(self):
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", None, None, 12)  # `money_before` is NOT NULL.
        log.log_event("berry", "Berry")
        log.log_fight(self.fight(round_=log.current_round), BattleOutcome.Won, 1064)
        log.finish_round("done", 1000, 12)
        data = self.dashboard()
        self.assertEqual((data["rounds"], [fight["round_id"] for fight in data["fights"]]), ([], [None]))

    def test_a_gap_after_a_round_does_not_count_for_it(self):
        self.log_a_round()
        self.assertTrue(self.stats.trainer_log.flush())
        other = self.lock()
        with mock.patch.object(stats_background_writer, "MAX_WAITING_JOBS", 1):
            for _ in range(3):
                self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        other.rollback()
        data = self.dashboard()
        self.assertEqual([event["kind"] for event in data["rounds"][0]["events"]], ["berry"])
        self.assertEqual(len(data["fights"]), 2)

    def test_a_round_whose_end_got_lost_is_stopped_by_the_next_one(self):
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        self.assertTrue(log.flush())
        with mock.patch.object(stats_background_writer, "MAX_WAITING_JOBS", 0):
            log.finish_round("done", 1000, 12)
        log.start_round("scheduled", "23:45", "23:46", "Spin", 1000, 12)
        self.assertEqual([entry["result"] for entry in self.dashboard()["rounds"]], [None, "stopped"])

    def test_resets_are_not_forgotten_when_the_queue_is_full(self):
        other = self.lock()
        with mock.patch.object(stats_background_writer, "MAX_WAITING_JOBS", 1):
            self.stats.trainer_log.log_fight(self.fight(may_be_undone=True), BattleOutcome.Won, 1064)
            self.stats.trainer_log.drop_attempt_fights()
            self.stats.trainer_log.keep_attempt_fights()
        other.rollback()
        self.assertEqual(self.dashboard()["fights"], [])

    def test_closing_during_a_round(self):
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        log._writer.close()
        log.finish_round("stopped")  # Too late, but not an error.
        self.assertIsNone(self.dashboard()["rounds"][0]["result"])
        self.open_database()
        self.assertEqual(self.dashboard()["rounds"][0]["result"], "stopped")

    def test_closing_does_not_wait_for_a_lock_forever(self):
        other = self.lock()
        self.log_a_round()
        start = time.monotonic()
        self.stats.trainer_log._writer.close(timeout=0.2)
        self.assertLess(time.monotonic() - start, 1)
        # The writer goes on trying. Windows can't delete the database while it has it open.
        other.rollback()
        self.assertTrue(self.stats.trainer_log.flush())

    def test_an_unknown_prize(self):
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, None)
        self.stats.trainer_log.log_fight(self.fight(money_before=None), BattleOutcome.Won, 1064)
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        data = self.dashboard()
        self.assertEqual([fight["prize_money"] for fight in data["fights"]], [64, None, None])
        self.assertEqual((data["totals"]["won"], data["totals"]["prize_money"]), (3, 64))


class TestCrash(WithDatabase):
    """The game goes on from an earlier position, so what the bot did after it is undone."""

    def setUp(self):
        super().setUp()
        self.recovery = SimpleNamespace(context={"something": "else"})
        self.stats.trainer_log.follow(self.recovery)

    def log_a_fight(self, trainer: str, database: StatsDatabase | None = None) -> None:
        log = (database or self.stats).trainer_log
        log.log_fight(self.fight(trainer, round_=log.current_round), BattleOutcome.Won, 1064)

    def crash(self, position: dict) -> StatsDatabase:
        self.assertTrue(self.stats.trainer_log.flush())
        self.stats = self.open_database()
        self.recovery = SimpleNamespace(context=position)
        self.stats.trainer_log.follow(self.recovery)
        return self.stats

    def trainers(self) -> list[str]:
        return [fight["trainer"] for fight in self.dashboard()["fights"]]

    def test_in_the_middle_of_a_round(self):
        self.log_a_fight("before")
        self.stats.trainer_log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        position = self.recovery.context
        self.log_a_fight("undone")
        self.stats.trainer_log.log_event("berry", "Berry (Route 29)")
        self.crash(position)
        self.assertEqual(self.trainers(), ["before"])
        (entry,) = self.dashboard()["rounds"]
        self.assertEqual((entry["result"], entry["fights"]), ("stopped", []))
        self.assertEqual([(event["kind"], event["text"]) for event in entry["events"]], [("undone", "2")])

        # The repeated round counts, also after the next crash.
        self.stats.trainer_log.start_round("scheduled", "17:45", "17:47", "Spin", 1000, 12)
        self.log_a_fight("again")
        self.crash(self.recovery.context)
        self.assertEqual(self.trainers(), ["again", "before"])
        self.assertEqual(self.dashboard()["totals"]["prize_money"], 128)

    def test_after_a_round_on_the_way_back(self):
        self.stats.trainer_log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        position = self.recovery.context
        self.log_a_fight("undone")
        self.stats.trainer_log.finish_round("done", 1064, 12)
        self.crash(position)
        (entry,) = self.dashboard()["rounds"]
        self.assertEqual((entry["result"], entry["money_after"], entry["balls_after"]), ("stopped", None, None))

    def test_nothing_is_undone_after_a_normal_stop(self):
        self.log_a_fight("kept")
        self.crash({})
        self.assertEqual(self.trainers(), ["kept"])
        # Counting goes on after it.
        position = self.recovery.context
        self.log_a_fight("undone")
        self.crash(position)
        self.assertEqual(self.trainers(), ["kept"])

    def test_the_last_entries_before_the_crash_were_never_written(self):
        position = {"fight_log": 7}
        self.crash(position)
        self.log_a_fight("new")
        self.crash(self.recovery.context)
        self.assertEqual(self.trainers(), ["new"])

    def test_other_profiles_keep_their_fights(self):
        other = self.open_shared_database("crystal2", self.profile.rom)
        position = self.recovery.context
        for trainer in ("other 1", "other 2"):
            self.log_a_fight(trainer, other)
        self.log_a_fight("undone")
        self.crash(position)
        self.assertEqual(sorted(self.trainers()), ["other 1", "other 2"])

    def test_after_the_user_has_loaded_a_position(self):
        self.log_a_fight("kept")
        recovery = mock.Mock(context=self.recovery.context)
        recovery.forget_encounter = lambda: setattr(recovery, "context", {})
        self.stats.trainer_log.follow(recovery)
        noted = []
        emulator = mock.Mock(store_current_state=lambda: noted.append(recovery.context))
        fake = mock.Mock(emulator=emulator, stats=self.stats, rom=self.profile.rom)
        with (
            mock.patch.multiple(load_position, context=fake, running_recovery=lambda: recovery),
            mock.patch("modules.modes.get_bot_listeners", return_value=[]),
        ):
            load_position.load_position(mock.Mock())
        self.log_a_fight("undone")
        self.crash(noted[0])
        self.assertEqual(self.trainers(), ["kept"])

    def test_the_context_of_others_is_kept(self):
        self.assertEqual(self.recovery.context, {"something": "else", "fight_log": 0})


class TestShutdown(WithDatabase):
    def test_the_end_of_the_bot_waits_for_the_log(self):
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        shutdown.stop_workers()
        self.assertTrue(self.stats.trainer_log._writer._closing)
        self.assertEqual(len(self.dashboard()["fights"]), 1)


class TestProfiles(WithDatabase):
    def test_two_profiles_with_the_same_game(self):
        other = self.open_shared_database("crystal2", self.profile.rom)
        for database, trainer, prize in ((self.stats, "Joey", 64), (other, "Wade", 32)):
            log = database.trainer_log
            log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
            log.log_event("berry", trainer)
            log.log_fight(self.fight(trainer, round_=log.current_round), BattleOutcome.Won, 1000 + prize)
            log.finish_round("done", 1000 + prize, 12)

        everything = self.dashboard()
        self.assertEqual((everything["profiles"], everything["selected_profile"]), (["crystal", "crystal2"], None))
        self.assertEqual({fight["trainer"]: fight["profile"] for fight in everything["fights"]}["Wade"], "crystal2")
        self.assertEqual(everything["totals"]["prize_money"], 96)

        for profile, trainer, prize in (("crystal", "Joey", 64), ("crystal2", "Wade", 32)):
            data = self.dashboard("Crystal", profile)
            self.assertEqual(data["selected_profile"], profile)
            self.assertEqual([fight["trainer"] for fight in data["fights"]], [trainer])
            (entry,) = data["rounds"]
            self.assertEqual((entry["profile"], entry["events"][0]["text"]), (profile, trainer))
            self.assertEqual(data["totals"], {"rounds": 1, "won": 1, "lost": 0, "prize_money": prize})

    def test_a_profile_that_has_logged_nothing(self):
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        data = self.dashboard(profile="crystal2")
        self.assertEqual((data["fights"], data["totals"]["won"]), ([], 0))
        self.assertEqual((data["profiles"], data["selected_profile"]), (["crystal", "crystal2"], "crystal2"))

    def test_attempts_are_settled_with_the_index(self):
        for query in (
            "UPDATE trainer_fights SET may_be_undone = 0 WHERE may_be_undone = 1 AND profile = ?",
            "SELECT 1 FROM trainer_fights WHERE may_be_undone = 1 AND profile = ?",
        ):
            plan = self.stats._connection.execute(f"EXPLAIN QUERY PLAN {query}", ("crystal",)).fetchall()
            self.assertIn("trainer_fights_may_be_undone", plan[0][3])


class TestUpgrade(WithDatabase):
    def replace_log(self, version: int, script: str = "") -> None:
        connection = self.stats._connection
        for table in ("rematch_rounds", "rematch_round_events", "trainer_fights"):
            connection.execute(f"DROP TABLE {table}")
        connection.executescript(script)
        connection.execute("UPDATE schema_version SET version = ?", (version,))
        connection.commit()

    def backups(self, version: int) -> list:
        return list((self.profile.path / "backups").glob(f"stats_v{version}_*.db"))

    def test_a_new_database_needs_no_repair(self):
        self.assertFalse(is_layout_outdated(self.stats._connection))
        self.stats._connection.execute("CREATE INDEX added_by_the_user ON trainer_fights (trainer)")
        self.open_database()
        self.assertEqual(self.backups(current_schema_version), [])

    def test_databases_of_the_test_versions_are_repaired(self):
        for name, script, columns, values in (
            ("no profile", WITHOUT_PROFILE, "game", "'Crystal'"),
            ("profile", WITH_PROFILE, "profile, game", "'crystal', 'Crystal'"),
            ("attempts", WITH_ATTEMPTS, "profile, game", "'crystal', 'Crystal'"),
        ):
            with self.subTest(name):
                self.replace_log(current_schema_version, script)
                self.stats._connection.executescript(f"""
                    INSERT INTO rematch_rounds (round_id, {columns}, start_time, game_time, reason, result,
                        money_before, balls_before) VALUES (4, {values}, '2026-12-29', '05:45', 'balls', 'done', 1, 2);
                    INSERT INTO trainer_fights (fight_id, round_id, {columns}, start_time, end_time, trainer,
                        outcome, prize_money) VALUES (9, 4, {values}, '2026-12-29', '2026-12-29', 'Joey', 1, 64);
                    """)
                # The dashboard may be updated before the bot.
                self.assertEqual(len(self.dashboard()["fights"]), 0 if name == "no profile" else 1)
                before = len(self.backups(current_schema_version))
                repaired = self.open_database()
                self.assertFalse(is_layout_outdated(repaired._connection))
                self.assertEqual(len(self.backups(current_schema_version)), before + 1)
                repaired.trainer_log.log_fight(self.fight(), BattleOutcome.Won, None)
                data = self.dashboard()
                self.assertEqual((data["rounds"][0]["round_id"], data["rounds"][0]["profile"]), (4, "crystal"))
                self.assertEqual(data["rounds"][0]["fights"][0]["prize_money"], 64)
                self.assertEqual(data["totals"]["won"], 2)

    def test_an_interrupted_repair_changes_nothing(self):
        self.replace_log(current_schema_version, WITH_PROFILE)
        with mock.patch("modules.stats.rebuild_trainer_log", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.open_database()
        self.assertTrue(is_layout_outdated(self.stats._connection))
        self.assertFalse(is_layout_outdated(self.open_database()._connection))

    def test_an_interrupted_upgrade_changes_nothing(self):
        self.replace_log(6)
        self.stats.set_data("kept", "yes")
        broken = (*TRAINER_LOG_TABLES[:2], "CREATE TABLE broken (")
        with mock.patch("modules.stats.TRAINER_LOG_TABLES", broken), self.assertRaises(sqlite3.OperationalError):
            StatsDatabase(self.profile)
        self.assertEqual(self.stats._get_schema_version(), 6)
        tables = "SELECT COUNT(*) FROM sqlite_master WHERE name IN ('rematch_rounds', 'trainer_fights', 'broken')"
        self.assertEqual(self.stats._connection.execute(tables).fetchone(), (0,))

        upgraded = self.open_database()
        self.assertEqual((upgraded._get_schema_version(), upgraded.get_data("kept")), (current_schema_version, "yes"))

    def test_the_backup_from_before_the_upgrade_is_complete(self):
        self.replace_log(6)
        self.stats.set_data("kept", "yes")
        self.open_database()
        (backup,) = self.backups(6)
        with closing(sqlite3.connect(backup)) as connection:
            self.assertEqual(connection.execute("SELECT version FROM schema_version").fetchone(), (6,))
            self.assertEqual(connection.execute("SELECT value FROM base_data").fetchall(), [("yes",)])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone(), ("ok",))


# Only the helpers are wanted here, not to run the other module's tests again.
del WithDatabase

if __name__ == "__main__":
    unittest.main()
