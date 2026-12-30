"""
How points in time are stored in the stats database: as text, in UTC, such as
`2026-12-30 07:53:12.123456+00:00`.

This is the format Python's `sqlite3` module used to write by itself, so older and newer versions of
the bot read each other's databases. Python deprecated that conversion in 3.12, so the bot does its own.
"""

from datetime import datetime, timezone


def as_utc(value: datetime) -> datetime:
    """Converts to UTC. A time without a time zone is taken as UTC, as SQLite's date functions do."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def to_database(value: datetime) -> str:
    """
    All values are in UTC, so sorting this text also sorts by time. Imported old stats can contain
    other time zones, so queries that sort them should still use SQLite's `datetime()` first.
    """
    return as_utc(value).isoformat(sep=" ")


def from_database(value: str) -> datetime:
    return as_utc(datetime.fromisoformat(value))


def with_stored_times(parameters: list | tuple) -> list:
    """The parameters of an SQL statement, with every time as the text to store."""
    return [to_database(value) if isinstance(value, datetime) else value for value in parameters]
