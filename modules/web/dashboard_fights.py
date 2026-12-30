"""
The data of the dashboard's Fights page (`/dashboard/fights`): the rematch rounds and trainer battles that
the bot logged (see `modules/stats_trainer_log.py`), newest first.
"""

import sqlite3
from datetime import datetime, timezone

from modules.battle_types import BattleOutcome

SHOWN_ROUNDS = 100
SHOWN_FIGHTS = 300
# Leaves out those of an attempt that is still going on, as a reset may undo them.
_SHOWN_FIGHT = "may_be_undone = 0"


class FightsMixin:
    """Part of `DashboardData`."""

    def fights(self, game: str | None = None, profile: str | None = None) -> dict:
        """
        :param game: Only this game's rounds and fights. `None` gives those of every game.
        :param profile: Only those of this profile, as several can share a database. `None` gives those of all.
        :return: Everything the Fights page shows, as a JSON-serialisable dict.
        """
        return self._read(lambda connection: self._build_fights(connection, game, profile), ("fights", game, profile))

    def _build_fights(self, connection: sqlite3.Connection, game: str | None, profile: str | None) -> dict:
        self._detect_game_column(connection)
        # Not upgraded yet if it is missing: a bot with this version has not been started since the update.
        has_log = _has_log(connection)
        games = self._games(connection)
        profiles = []
        if has_log:
            games += [name for name in _logged_values(connection, "game") if name not in games]
            profiles = _logged_values(connection, "profile")
        if profile is not None and profile not in profiles:
            # It has not logged anything yet. Showing the other profiles' fights instead would mislead.
            profiles.append(profile)
        if game not in games:
            game = None
        data = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "profile": self._profile_name,
            "games": games,
            "game": game,
            "profiles": profiles,
            "selected_profile": profile,
            "rounds": [],
            "fights": [],
            "totals": {"rounds": 0, "won": 0, "lost": 0, "prize_money": 0},
        }
        if not has_log:
            return data

        filters = {column: value for column, value in (("game", game), ("profile", profile)) if value is not None}
        condition = " AND ".join(["1", *(f"{column} = ?" for column in filters)])
        parameters = tuple(filters.values())
        rounds = _rounds(connection, condition, parameters)
        return {
            **data,
            "rounds": rounds,
            "fights": _fights(connection, condition, (*parameters, SHOWN_FIGHTS)),
            "totals": _totals(connection, condition, parameters),
        }


def _placeholders(values: list) -> str:
    return ", ".join("?" * len(values))


def _has_log(connection: sqlite3.Connection) -> bool:
    """:return: Whether the tables are there. Those of the very first test version had no `profile`."""
    columns = connection.execute("PRAGMA table_info(trainer_fights)")
    return any(name == "profile" for _, name, *_ in columns)


def _logged_values(connection: sqlite3.Connection, column: str) -> list[str]:
    """
    :param column: `game` or `profile`
    :return: Whose rounds or fights there are. A game can have some without having a shiny phase, as that only starts
             with a wild encounter.
    """
    return [
        value
        for (value,) in connection.execute(
            f"SELECT {column} FROM trainer_fights WHERE {_SHOWN_FIGHT} "
            f"UNION SELECT {column} FROM rematch_rounds ORDER BY {column}"
        )
    ]


def _rounds(connection: sqlite3.Connection, condition: str, parameters: tuple) -> list[dict]:
    rows = connection.execute(
        f"""
        SELECT round_id, profile, game, start_time, end_time, game_time, slot, reason, result, bot_mode,
               money_before, money_after, balls_before, balls_after
        FROM rematch_rounds WHERE {condition} ORDER BY round_id DESC LIMIT ?
        """,
        (*parameters, SHOWN_ROUNDS),
    )
    columns = [column[0] for column in rows.description]
    rounds = [dict(zip(columns, row)) for row in rows]
    round_ids = [entry["round_id"] for entry in rounds]

    fights: dict[int, list[dict]] = {}
    # Oldest first, in the order in which the round went.
    for fight in reversed(
        _fights(connection, f"round_id IN ({_placeholders(round_ids)})", (*round_ids, -1)) if rounds else []
    ):
        fights.setdefault(fight["round_id"], []).append(fight)
    events: dict[int, list[dict]] = {}
    for round_id, kind, text in connection.execute(
        f"""
        SELECT round_id, kind, text FROM rematch_round_events
        WHERE round_id IN ({_placeholders(round_ids)}) ORDER BY event_id
        """,
        round_ids,
    ):
        events.setdefault(round_id, []).append({"kind": kind, "text": text})
    return [
        {**entry, "fights": fights.get(entry["round_id"], []), "events": events.get(entry["round_id"], [])}
        for entry in rounds
    ]


def _fights(connection: sqlite3.Connection, condition: str, parameters: tuple) -> list[dict]:
    """:param parameters: Those of the condition, then how many fights to return at most (-1: all.)"""
    rows = connection.execute(
        f"""
        SELECT fight_id, round_id, profile, game, start_time, end_time, trainer, map, bot_mode, outcome, prize_money
        FROM trainer_fights WHERE {_SHOWN_FIGHT} AND {condition} ORDER BY fight_id DESC LIMIT ?
        """,
        parameters,
    )
    columns = [column[0] for column in rows.description]
    fights = [dict(zip(columns, row)) for row in rows]
    return [{**fight, "outcome": BattleOutcome(fight["outcome"]).name} for fight in fights]


def _totals(connection: sqlite3.Connection, condition: str, parameters: tuple) -> dict:
    won, lost, prize_money = connection.execute(
        f"""
        SELECT COALESCE(SUM(outcome = ?), 0), COALESCE(SUM(outcome != ?), 0), COALESCE(SUM(prize_money), 0)
        FROM trainer_fights WHERE {_SHOWN_FIGHT} AND {condition}
        """,
        (BattleOutcome.Won.value, BattleOutcome.Won.value, *parameters),
    ).fetchone()
    rounds = connection.execute(f"SELECT COUNT(*) FROM rematch_rounds WHERE {condition}", parameters).fetchone()[0]
    return {"rounds": rounds, "won": won, "lost": lost, "prize_money": prize_money}
