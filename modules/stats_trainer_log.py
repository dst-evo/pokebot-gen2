"""
The log of trainer battles and rematch rounds in the stats database (since schema version 7), which the
dashboard's Fights page shows.

- `rematch_rounds`: one row per rematch round (Crystal), written when it starts and completed when it ends.
- `rematch_round_events`: what a round did besides fighting (berries, gifts, phone numbers, Poké Balls), and
  what it skipped.
- `trainer_fights`: one row per trainer battle that the bot fought, in a round or outside of one. Those with
  `may_be_undone` belong to an attempt that may still end with a reset, and are not shown until it is known.

All of this is optional: the entries are written in the background (`BackgroundWriter`), and the bot goes on if that
does not work.

Several profiles can share a database, so `profile` says whose round or fight it is.

After a crash, the game goes on from an earlier position (see `modules/recovery.py`), and what the bot did since then is
undone and usually done again. So each fight and event has a number (`entry`, counted per profile), and the last one is
kept together with the position. Everything after it is removed at the next start, see `TrainerLog.follow()`.
"""

import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal

from modules.battle_state import BattleOutcome
from modules.stats_background_writer import BackgroundWriter

if TYPE_CHECKING:
    from modules.recovery import Recovery
    from modules.stats import StatsDatabase

# Why a round started: its time of day had come, there were too few Poké Balls, or too little money to buy them.
RoundReason = Literal["scheduled", "balls", "money"]
# How a round ended. "stopped": something (such as a change of the bot mode) ended it early.
RoundResult = Literal["done", "lost", "stopped"]
# "gap": log entries that could not be saved. "undone": how many fights and events a crash has undone.
RoundEvent = Literal["berry", "gift", "number", "balls", "skipped", "gap", "undone"]

# Where the number of the last entry is kept in `Recovery.context`.
CONTEXT_KEY = "fight_log"

TRAINER_LOG_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS rematch_rounds (
        round_id INTEGER PRIMARY KEY,
        profile TEXT NOT NULL,
        game TEXT NOT NULL,
        start_time DATETIME NOT NULL,
        end_time DATETIME DEFAULT NULL,
        game_time TEXT NOT NULL,
        slot TEXT DEFAULT NULL,
        reason TEXT NOT NULL,
        result TEXT DEFAULT NULL,
        bot_mode TEXT,
        money_before INTEGER NOT NULL,
        money_after INTEGER DEFAULT NULL,
        balls_before INTEGER NOT NULL,
        balls_after INTEGER DEFAULT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rematch_round_events (
        event_id INTEGER PRIMARY KEY,
        round_id INTEGER NOT NULL,
        event_time DATETIME NOT NULL,
        kind TEXT NOT NULL,
        text TEXT NOT NULL,
        entry INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS rematch_round_events_round_id ON rematch_round_events (round_id)",
    """
    CREATE TABLE IF NOT EXISTS trainer_fights (
        fight_id INTEGER PRIMARY KEY,
        round_id INTEGER DEFAULT NULL,
        profile TEXT NOT NULL,
        game TEXT NOT NULL,
        start_time DATETIME NOT NULL,
        end_time DATETIME NOT NULL,
        trainer TEXT NOT NULL,
        map TEXT,
        bot_mode TEXT,
        outcome INTEGER NOT NULL,
        prize_money INTEGER DEFAULT NULL,
        may_be_undone INTEGER NOT NULL DEFAULT 0,
        entry INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS trainer_fights_round_id ON trainer_fights (round_id)",
    # There are never more than a few of them, but each reset of a Mew Glitch attempt looks for them.
    """
    CREATE INDEX IF NOT EXISTS trainer_fights_may_be_undone ON trainer_fights (profile) WHERE may_be_undone = 1
    """,
)
_STOP_UNFINISHED_ROUNDS = "UPDATE rematch_rounds SET result = 'stopped' WHERE result IS NULL AND profile = ?"
_ROUNDS_OF_PROFILE = "round_id IN (SELECT round_id FROM rematch_rounds WHERE profile = ?)"
_TABLE_NAMES = ("rematch_rounds", "rematch_round_events", "trainer_fights")


def _describe(connection: sqlite3.Connection) -> dict[str, tuple]:
    """:return: The columns of each table and the definition of each index of the log."""
    columns = {
        table: tuple(
            (name, column_type, not_null)
            for _, name, column_type, not_null, _, _ in connection.execute(f"PRAGMA table_info({table})")
        )
        for table in _TABLE_NAMES
    }
    indexes = connection.execute(
        f"SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL AND tbl_name IN {_TABLE_NAMES}"
    )
    return {**columns, **{name: () for (name,) in indexes}}


def _expected_layout() -> dict[str, tuple]:
    with closing(sqlite3.connect(":memory:")) as connection:
        for statement in TRAINER_LOG_TABLES:
            connection.execute(statement)
        return _describe(connection)


def is_layout_outdated(connection: sqlite3.Connection) -> bool:
    """:return: Whether the log's tables are those of a test version from before it was released."""
    layout = _describe(connection)
    # An index that the user has added does not matter.
    return any(layout.get(name) != expected for name, expected in _expected_layout().items())


def rebuild_trainer_log(connection: sqlite3.Connection, owner_profile: str) -> None:
    """
    Brings tables of a test version up to date and keeps their rows. Call this inside a transaction.

    :param owner_profile: Whose rows they are if the table did not store the profile yet.
    """
    outdated = [
        table
        for table, columns in _describe(connection).items()
        if table in _TABLE_NAMES and columns and columns != _expected_layout()[table]
    ]
    for table in outdated:
        for (index,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL AND tbl_name = ?", (table,)
        ).fetchall():
            connection.execute(f"DROP INDEX {index}")
        connection.execute(f"ALTER TABLE {table} RENAME TO old_{table}")
    for statement in TRAINER_LOG_TABLES:
        connection.execute(statement)
    for table in outdated:
        old = [row[1] for row in connection.execute(f"PRAGMA table_info(old_{table})")]
        new = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
        shared = ", ".join(column for column in new if column in old)
        if "profile" in new and "profile" not in old:
            connection.execute(
                f"INSERT INTO {table} (profile, {shared}) SELECT ?, {shared} FROM old_{table}", (owner_profile,)
            )
        else:
            connection.execute(f"INSERT INTO {table} ({shared}) SELECT {shared} FROM old_{table}")
        connection.execute(f"DROP TABLE old_{table}")


class LoggedRound:
    """A round, before and after it has its row in the database."""

    # Set by the thread that writes, before it gets to anything else that belongs to the round.
    row_id: int | None = None


@dataclass(frozen=True)
class TrainerFight:
    """What is known about a trainer battle when it starts."""

    trainer: str
    map: str
    bot_mode: str
    # `None` if it could not be read.
    money_before: int | None
    round: LoggedRound | None
    start_time: datetime
    # Whether it is part of an attempt that the bot undoes with a reset if it does not work out (Mew Glitch.)
    may_be_undone: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TrainerLog:
    """
    Used as `context.stats.trainer_log`, from the main thread. Nothing here waits for the database or raises an
    error if it cannot be written to.
    """

    def __init__(self, database: "StatsDatabase"):
        self._profile = database.profile_name
        self._game = database.game
        # The round that is going on, or `None`.
        self.current_round: LoggedRound | None = None
        # The round that the writing thread, which is the only one that uses this, has got to.
        self._written_round: LoggedRound | None = None
        self._writer = BackgroundWriter(database.database_path, "fight log", self._record_loss)
        self._stop_unfinished_rounds(database._connection)
        self._last_entry = self._read_last_entry(database._connection)
        self._recovery: "Recovery | None" = None

    def _read_last_entry(self, connection: sqlite3.Connection) -> int:
        fights = connection.execute("SELECT MAX(entry) FROM trainer_fights WHERE profile = ?", (self._profile,))
        events = connection.execute(
            f"SELECT MAX(entry) FROM rematch_round_events WHERE {_ROUNDS_OF_PROFILE}", (self._profile,)
        )
        return max(fights.fetchone()[0] or 0, events.fetchone()[0] or 0)

    def follow(self, recovery: "Recovery") -> None:
        """
        Call this once at the start. If the game goes on from a position from before a crash, this removes what the bot
        did after it. From then on, each new position remembers the last entry.
        """
        self._recovery = recovery
        # It is only there after a crash.
        last_valid_entry = recovery.context.get(CONTEXT_KEY)
        if isinstance(last_valid_entry, int):
            if self._last_entry > last_valid_entry:
                self._undo_entries_after(last_valid_entry)
                # The next position no longer says that they have to go. Nothing is being hunted yet, so waiting is fine.
                self.flush()
            # The last ones may never have been written, and a number must not be used twice.
            self._last_entry = max(self._last_entry, last_valid_entry)
        self.remember_last_entry()

    def _undo_entries_after(self, last_valid_entry: int) -> None:
        def write(connection: sqlite3.Connection) -> None:
            undone_fights = connection.execute(
                "DELETE FROM trainer_fights WHERE profile = ? AND entry > ? RETURNING round_id",
                (self._profile, last_valid_entry),
            ).fetchall()
            undone_events = connection.execute(
                f"DELETE FROM rematch_round_events WHERE {_ROUNDS_OF_PROFILE} AND entry > ? RETURNING round_id",
                (self._profile, last_valid_entry),
            ).fetchall()
            counts = Counter(round_id for (round_id,) in undone_fights + undone_events if round_id is not None)
            for round_id, count in counts.items():
                # The rounds themselves stay, as they are what the bot did. The money and balls were taken back, too.
                connection.execute(
                    "UPDATE rematch_rounds SET result = 'stopped', money_after = NULL, balls_after = NULL "
                    "WHERE round_id = ?",
                    (round_id,),
                )
                connection.execute(
                    "INSERT INTO rematch_round_events (round_id, event_time, kind, text) VALUES (?, ?, 'undone', ?)",
                    (round_id, _now().isoformat(), str(count)),
                )

        self._writer.submit(write, required=True)

    def _next_entry(self) -> int:
        self._last_entry += 1
        self.remember_last_entry()
        return self._last_entry

    def remember_last_entry(self) -> None:
        """Keeps the number with the next position. Call this after the recovery's context has been emptied."""
        if self._recovery is not None:
            # A new object, as the last position may still be on its way to the disk with the old one.
            self._recovery.context = {**self._recovery.context, CONTEXT_KEY: self._last_entry}

    def _stop_unfinished_rounds(self, connection: sqlite3.Connection) -> None:
        """A round without an end was cut off when the bot was closed (or crashed) during it."""
        # Only this profile's: another one that shares the database can be on a round right now.
        unfinished = "SELECT 1 FROM rematch_rounds WHERE result IS NULL AND profile = ?"
        if connection.execute(unfinished, (self._profile,)).fetchone() is not None:
            self._submit(_STOP_UNFINISHED_ROUNDS, self._profile)

    def _submit(self, query: str, *parameters) -> None:
        self._writer.submit(lambda connection: connection.execute(query, parameters), required=True)

    def _record_loss(self, connection: sqlite3.Connection, count: int) -> None:
        # Outside a round, only the console mentions it.
        round_ = self._written_round
        if round_ is not None:
            connection.execute(
                "INSERT INTO rematch_round_events (round_id, event_time, kind, text) VALUES (?, ?, 'gap', ?)",
                (round_.row_id, _now().isoformat(), str(count)),
            )

    def flush(self, timeout: float = 5.0) -> bool:
        """:return: Whether everything logged so far has been written in time."""
        return self._writer.flush(timeout)

    def start_round(
        self, reason: RoundReason, slot: str | None, game_time: str, bot_mode: str, money: int, balls: int
    ) -> None:
        """
        :param slot: The time of day of the scheduled round that this one counts as, if any.
        :param game_time: What the game's clock shows.
        """
        round_ = LoggedRound()
        row = (self._profile, self._game, _now().isoformat(), game_time, slot, reason, bot_mode, money, balls)

        def write(connection: sqlite3.Connection) -> None:
            self._written_round = None
            # In case the end of the last one got lost.
            connection.execute(_STOP_UNFINISHED_ROUNDS, (self._profile,))
            round_.row_id = connection.execute(
                "INSERT INTO rematch_rounds "
                "(profile, game, start_time, game_time, slot, reason, bot_mode, money_before, balls_before) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            ).lastrowid
            self._written_round = round_

        self.current_round = round_
        self._writer.submit(write)

    def finish_round(self, result: RoundResult, money: int | None = None, balls: int | None = None) -> None:
        round_, self.current_round = self.current_round, None
        end_time = _now().isoformat()

        def write(connection: sqlite3.Connection) -> None:
            connection.execute(
                "UPDATE rematch_rounds SET end_time = ?, result = ?, money_after = ?, balls_after = ? "
                "WHERE round_id = ?",
                (end_time, result, money, balls, round_.row_id),
            )
            self._written_round = None

        self._writer.submit(write)

    def log_event(self, kind: RoundEvent, text: str) -> None:
        round_, event_time, entry = self.current_round, _now().isoformat(), self._next_entry()

        def write(connection: sqlite3.Connection) -> None:
            if round_.row_id is not None:
                connection.execute(
                    "INSERT INTO rematch_round_events (round_id, event_time, kind, text, entry) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (round_.row_id, event_time, kind, text, entry),
                )

        self._writer.submit(write)

    def log_fight(self, fight: TrainerFight, outcome: BattleOutcome, money_after: int | None) -> None:
        """:param money_after: The money right after the battle (Mom's share of the prize is already gone.)"""
        if outcome is not BattleOutcome.Won:
            prize_money = 0
        elif fight.money_before is None or money_after is None:
            prize_money = None
        else:
            prize_money = max(0, money_after - fight.money_before)
        row = (
            self._profile,
            self._game,
            fight.start_time.isoformat(),
            _now().isoformat(),
            fight.trainer,
            fight.map,
            fight.bot_mode,
            outcome.value,
            prize_money,
            fight.may_be_undone,
            self._next_entry(),
        )
        self._writer.submit(
            lambda connection: connection.execute(
                "INSERT INTO trainer_fights (round_id, profile, game, start_time, end_time, trainer, map, bot_mode, "
                "outcome, prize_money, may_be_undone, entry) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fight.round.row_id if fight.round is not None else None, *row),
            )
        )

    def keep_attempt_fights(self) -> None:
        """Call this once the attempt that the last fights belong to has worked out, so no reset undoes them."""
        self._submit(
            "UPDATE trainer_fights SET may_be_undone = 0 WHERE may_be_undone = 1 AND profile = ?", self._profile
        )

    def drop_attempt_fights(self) -> None:
        """Call this once a reset has undone the fights of the last attempt."""
        self._submit("DELETE FROM trainer_fights WHERE may_be_undone = 1 AND profile = ?", self._profile)
