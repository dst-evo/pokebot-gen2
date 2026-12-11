"""
Data for the live encounter dashboard (`/dashboard`).

Everything here reads the profile's `stats.db` through its own **read-only** SQLite
connection (`mode=ro`), so the dashboard can never change the database, and it does not
touch the connection that the bot itself uses for writing.

The same code backs two ways of opening the dashboard:

- the bot's own HTTP server (`/dashboard`, data at `/dashboard_data`), and
- `dashboard.py` in the repository root, a small standalone server that works without the
  bot (or the bot's HTTP server) running.

Totals per species and the shiny phase come from the `encounter_summaries` and
`shiny_phases` tables. Encounters per hour, DV records and the list of recent encounters
come from the `encounters` table, which only has a row for every encounter if
`log_encounters` is enabled in `logging.yml`.

Databases from schema v4 on have a `game` column in `encounters` and `shiny_phases`, because a
Gen 1 profile can write into a Gen 2 profile's database (`shared_stats_database` in
`logging.yml`). Then every game has its own open shiny phase, so the dashboard shows one game at
a time (`game=...`), while the per-species totals in `encounter_summaries` stay combined.
Older databases have no such column, and everything works as before.

DV records are worked out from the stored Pokémon data here, rather than taken from the
records the bot keeps in `shiny_phases` / `encounter_summaries`, because the bot's own
records may still hold DV sums from before the DV sum fix (which counted Special twice.)
"""

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from modules.battle_state import BattleOutcome

# Gen 2 shiny odds: Def, Spe and Spc DV must be 10 (1/16 each), and Atk one of 8 values (1/2).
SHINY_ODDS = 8192

RECENT_ENCOUNTERS = 25
RATE_SAMPLE_SIZE = 100
HISTORY_HOURS = 24
LOAD_CHUNK_SIZE = 5000
# The history page's hourly series covers at most this many days (the rest is summed up by day.)
HISTORY_HOURLY_DAYS = 120

HIDDEN_POWER_TYPES = [
    "Fighting",
    "Flying",
    "Poison",
    "Ground",
    "Rock",
    "Bug",
    "Ghost",
    "Steel",
    "Fire",
    "Water",
    "Grass",
    "Electric",
    "Psychic",
    "Ice",
    "Dragon",
    "Dark",
]


@dataclass(frozen=True)
class _EncounterRow:
    """The few values of an encounter that the aggregates need, kept in memory."""

    encounter_id: int
    shiny_phase_id: int
    timestamp: float
    species_name: str
    dv_sum: int
    shiny_value: int
    dvs_off: int
    is_shiny: bool
    dvs: tuple[int, int, int, int, int]
    game: str | None = None


def _parse_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _decode(data: bytes):
    """Restores the Pokémon from the `data` column, or `None` if that is not possible."""
    from modules.stats import pokemon_from_stored_data

    try:
        pokemon = pokemon_from_stored_data(data)
    except Exception:
        return None
    if not hasattr(pokemon, "dvs"):
        # Gen 3 data (there are no DVs to show, and decoding more would need the ROM.)
        return None
    return pokemon


def _dvs_tuple(pokemon) -> tuple[int, int, int, int, int]:
    dvs = pokemon.dvs
    return dvs.hp, dvs.attack, dvs.defense, dvs.speed, dvs.special


def _record(row: _EncounterRow | None) -> dict | None:
    if row is None:
        return None
    hp, attack, defense, speed, special = row.dvs
    return {
        "encounter_id": row.encounter_id,
        "time": datetime.fromtimestamp(row.timestamp, timezone.utc).isoformat(),
        "species_name": row.species_name,
        "dv_sum": row.dv_sum,
        "shiny_value": row.shiny_value,
        "dvs_off": row.dvs_off,
        "dvs": {"hp": hp, "attack": attack, "defense": defense, "speed": speed, "special": special},
    }


def _chance_of_shiny_within(encounters: int) -> float:
    """Chance that at least one shiny shows up within this many encounters."""
    return 1 - ((SHINY_ODDS - 1) / SHINY_ODDS) ** encounters


def _poisson_at_least(count: int, expected: float) -> float:
    """Chance of seeing `count` or more events when `expected` are expected (Poisson.)"""
    if count <= 0:
        return 1.0
    term = math.exp(-expected)
    below = term
    for k in range(1, count):
        term *= expected / k
        below += term
    return max(0.0, 1 - below)


def _poisson_at_most(count: int, expected: float) -> float:
    """Chance of seeing `count` or fewer events when `expected` are expected (Poisson.)"""
    return 1 - _poisson_at_least(count + 1, expected)


def _records_for(rows: list[_EncounterRow]) -> dict:
    best_dv_sum = None
    worst_dv_sum = None
    closest_to_shiny = None
    near_misses = 0
    for row in rows:
        if best_dv_sum is None or row.dv_sum > best_dv_sum.dv_sum:
            best_dv_sum = row
        if worst_dv_sum is None or row.dv_sum < worst_dv_sum.dv_sum:
            worst_dv_sum = row
        if not row.is_shiny:
            if closest_to_shiny is None or row.shiny_value < closest_to_shiny.shiny_value:
                closest_to_shiny = row
            if row.dvs_off == 1:
                near_misses += 1
    return {
        "logged_encounters": len(rows),
        "best_dv_sum": _record(best_dv_sum),
        "worst_dv_sum": _record(worst_dv_sum),
        "closest_to_shiny": _record(closest_to_shiny),
        "near_misses": near_misses,
    }


class DashboardData:
    """
    Builds the dashboard's data from a `stats.db` file.

    Encounters are read once and then kept in memory, so each refresh only has to read the
    rows that were added since the previous one. It is safe to call `snapshot()` from
    several threads.
    """

    def __init__(self, database_path: Path, profile_name: str | None = None):
        self._database_path = Path(database_path).resolve()
        self._profile_name = profile_name
        self._lock = threading.Lock()
        self._rows: list[_EncounterRow] = []
        self._last_encounter_id: int = -1
        self._has_game_column = False
        # Last good result per (page, game), shown again while the database is locked.
        self._last_results: dict[tuple[str, str | None], dict] = {}
        self._history_keys: dict[str | None, tuple] = {}

    def _connect(self) -> sqlite3.Connection:
        uri = f"{self._database_path.as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=2, check_same_thread=False)
        connection.execute("PRAGMA query_only = ON")
        return connection

    def snapshot(self, bot_info: dict | None = None, game: str | None = None) -> dict:
        """
        :param bot_info: Extra values from the running bot (such as its own encounter rate),
                         or `None` when the dashboard runs on its own.
        :param game: Only show this game's shiny phase and encounters (in a database that several
                     games write to.) `None` picks the game of the newest encounter.
        :return: Everything the dashboard page shows, as a JSON-serialisable dict.
        """
        data = self._read(lambda connection: self._build(connection, game), ("live", game))
        data["bot"] = bot_info
        return data

    def history(self, game: str | None = None) -> dict:
        """
        :param game: Only count this game's encounters and phases. `None` counts all of them.
        :return: Everything the history page shows, as a JSON-serialisable dict. This is only
                 worked out again when there are new encounters or phases.
        """
        return self._read(lambda connection: self._build_history(connection, game), ("history", game))

    def _read(self, build, cache_key: tuple) -> dict:
        with self._lock:
            try:
                connection = self._connect()
                try:
                    data = build(connection)
                finally:
                    connection.close()
            except sqlite3.OperationalError as error:
                # Most likely the database is locked for a moment while the bot writes to it,
                # or does not exist yet. Show the previous data rather than an error.
                previous = self._last_results.get(cache_key)
                if previous is None:
                    raise
                data = dict(previous)
                data["stale"] = str(error)
            else:
                self._last_results[cache_key] = data
        return dict(data)

    def _games(self, connection: sqlite3.Connection) -> list[str]:
        if not self._has_game_column:
            return []
        return [
            row[0]
            for row in connection.execute(
                "SELECT game FROM shiny_phases WHERE game IS NOT NULL AND game != '' "
                "GROUP BY game ORDER BY MAX(shiny_phase_id) DESC"
            )
        ]

    def _game_filter(self, game: str | None, column: str = "game") -> tuple[str, tuple]:
        """An SQL condition (to put after `AND`) and its parameters, for one game or all of them."""
        if game is None or not self._has_game_column:
            return "1", ()
        return f"{column} = ?", (game,)

    def _rows_for(self, game: str | None) -> list[_EncounterRow]:
        if game is None or not self._has_game_column:
            return self._rows
        return [row for row in self._rows if row.game == game]

    def _load_new_encounters(self, connection: sqlite3.Connection) -> None:
        self._has_game_column = any(
            row[1] == "game" for row in connection.execute("PRAGMA table_info(encounters)")
        ) and any(row[1] == "game" for row in connection.execute("PRAGMA table_info(shiny_phases)"))
        game_column = "game" if self._has_game_column else "NULL"
        newest = connection.execute("SELECT MAX(encounter_id), COUNT(*) FROM encounters").fetchone()
        newest_id = newest[0] if newest[0] is not None else -1
        if newest_id < self._last_encounter_id or newest[1] < len(self._rows):
            # Rows have been removed (e.g. the profile's stats were reset), so start over.
            self._rows = []
            self._last_encounter_id = -1

        # Read in chunks, so that the bot never has to wait long for the read lock to be released.
        while True:
            chunk = connection.execute(
                f"""
                SELECT encounter_id, shiny_phase_id, encounter_time, data, {game_column}
                FROM encounters
                WHERE encounter_id > ?
                ORDER BY encounter_id ASC
                LIMIT ?
                """,
                (self._last_encounter_id, LOAD_CHUNK_SIZE),
            ).fetchall()
            for encounter_id, shiny_phase_id, encounter_time, data, game in chunk:
                self._last_encounter_id = encounter_id
                pokemon = _decode(data)
                if pokemon is None:
                    continue
                self._rows.append(
                    _EncounterRow(
                        encounter_id=encounter_id,
                        shiny_phase_id=shiny_phase_id,
                        timestamp=_parse_time(encounter_time).timestamp(),
                        species_name=pokemon.species_name_for_stats,
                        dv_sum=pokemon.dvs.sum,
                        shiny_value=pokemon.dvs.shiny_value,
                        dvs_off=pokemon.dvs.shiny_distance,
                        is_shiny=pokemon.is_shiny,
                        dvs=_dvs_tuple(pokemon),
                        game=game,
                    )
                )
            if len(chunk) < LOAD_CHUNK_SIZE:
                break

    def _build(self, connection: sqlite3.Connection, game: str | None) -> dict:
        self._load_new_encounters(connection)
        now = time.time()

        games = self._games(connection)
        if game not in games:
            game = None
        if game is None and len(games) > 1:
            # Several games share this database: show the one that encountered something last.
            newest = next((row.game for row in reversed(self._rows) if row.game), None)
            game = newest or games[0]
        if len(games) <= 1:
            game = None
        rows = self._rows_for(game)

        phase = self._current_phase(connection, game)
        phase_rows = self._rows_of_phase(phase, rows)

        species = self._species(connection, rows, phase_rows)
        total_encounters = sum(entry["total_encounters"] for entry in species)
        total_shinies = sum(entry["shiny_encounters"] for entry in species)
        total_catches = sum(entry["catches"] for entry in species)

        if phase is not None:
            phase_encounters = phase["encounters"]
            phase["shiny_chance_so_far"] = _chance_of_shiny_within(phase_encounters)
            phase["records"] = _records_for(phase_rows)

        last_timestamp = rows[-1].timestamp if rows else None

        return {
            "generated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "profile": self._profile_name,
            "games": games,
            "game": game,
            "shiny_odds": SHINY_ODDS,
            "totals": {
                "encounters": total_encounters,
                "shiny_encounters": total_shinies,
                "catches": total_catches,
                "species_seen": len(species),
                "logged_encounters": len(rows),
                "last_encounter_time": (
                    datetime.fromtimestamp(last_timestamp, timezone.utc).isoformat() if last_timestamp else None
                ),
            },
            "rate": self._rate(rows, now),
            "phase": phase,
            "species": species,
            "recent": self._recent(connection, game),
            "shiny_log": self._shiny_log(connection, game),
        }

    def _current_phase(self, connection: sqlite3.Connection, game: str | None) -> dict | None:
        condition, parameters = self._game_filter(game)
        row = connection.execute(
            f"""
            SELECT shiny_phase_id, start_time, encounters,
                   longest_streak, longest_streak_species, current_streak, current_streak_species
            FROM shiny_phases
            WHERE end_time IS NULL AND {condition}
            ORDER BY shiny_phase_id DESC
            LIMIT 1
            """,
            parameters,
        ).fetchone()
        if row is None:
            return None
        names = self._species_names(connection)
        return {
            "shiny_phase_id": row[0],
            "start_time": _iso(_parse_time(row[1])),
            "encounters": row[2] or 0,
            "longest_streak": (
                {"value": row[3], "species_name": names.get(row[4], f"#{row[4]}")} if row[3] and row[4] else None
            ),
            "current_streak": (
                {"value": row[5], "species_name": names.get(row[6], f"#{row[6]}")} if row[5] and row[6] else None
            ),
        }

    @staticmethod
    def _species_names(connection: sqlite3.Connection) -> dict[int, str]:
        return {
            row[0]: row[1] for row in connection.execute("SELECT species_id, species_name FROM encounter_summaries")
        }

    @staticmethod
    def _rows_of_phase(phase: dict | None, rows: list[_EncounterRow]) -> list[_EncounterRow]:
        if phase is None:
            return []
        start = datetime.fromisoformat(phase["start_time"]).timestamp()
        phase_rows = []
        # A phase's encounters are always the newest ones, so walk back from the end.
        for row in reversed(rows):
            if row.shiny_phase_id != phase["shiny_phase_id"]:
                break
            # `start_time` moves forward when the current phase is cleared.
            if row.timestamp >= start:
                phase_rows.append(row)
        phase_rows.reverse()
        return phase_rows

    @staticmethod
    def _species(
        connection: sqlite3.Connection, all_rows: list[_EncounterRow], phase_rows: list[_EncounterRow]
    ) -> list[dict]:
        best_by_species: dict[str, dict] = {}
        for rows, prefix in ((all_rows, "total"), (phase_rows, "phase")):
            for row in rows:
                entry = best_by_species.setdefault(row.species_name, {})
                key = f"{prefix}_best_dv_sum"
                if entry.get(key) is None or row.dv_sum > entry[key]:
                    entry[key] = row.dv_sum
                if not row.is_shiny:
                    key = f"{prefix}_closest_to_shiny"
                    if entry.get(key) is None or row.shiny_value < entry[key]:
                        entry[key] = row.shiny_value

        species = []
        for row in connection.execute("""
            SELECT species_id, species_name, total_encounters, shiny_encounters, catches,
                   phase_encounters, last_encounter_time
            FROM encounter_summaries
            ORDER BY total_encounters DESC
            """):
            records = best_by_species.get(row[1], {})
            species.append(
                {
                    "species_id": row[0],
                    "species_name": row[1],
                    "total_encounters": row[2] or 0,
                    "shiny_encounters": row[3] or 0,
                    "catches": row[4] or 0,
                    "phase_encounters": row[5] or 0,
                    "last_encounter_time": _iso(_parse_time(row[6])),
                    "total_best_dv_sum": records.get("total_best_dv_sum"),
                    "phase_best_dv_sum": records.get("phase_best_dv_sum"),
                    "total_closest_to_shiny": records.get("total_closest_to_shiny"),
                    "phase_closest_to_shiny": records.get("phase_closest_to_shiny"),
                }
            )
        return species

    @staticmethod
    def _rate(rows: list[_EncounterRow], now: float) -> dict:
        sample = rows[-RATE_SAMPLE_SIZE:]
        encounters_per_hour = None
        if len(sample) > 1 and sample[-1].timestamp > sample[0].timestamp:
            encounters_per_hour = round(3600 * (len(sample) - 1) / (sample[-1].timestamp - sample[0].timestamp))

        # Encounters per clock hour for the last 24 hours (the current hour is the last bucket.)
        current_hour = int(now // 3600) * 3600
        first_hour = current_hour - (HISTORY_HOURS - 1) * 3600
        buckets = [0] * HISTORY_HOURS
        last_hour = 0
        for row in reversed(rows):
            if row.timestamp < first_hour:
                break
            index = int((row.timestamp - first_hour) // 3600)
            if 0 <= index < HISTORY_HOURS:
                buckets[index] += 1
            if row.timestamp >= now - 3600:
                last_hour += 1

        return {
            "encounters_per_hour": encounters_per_hour,
            "sample_size": len(sample),
            "last_60_minutes": last_hour,
            "hourly": [
                {"hour_start": datetime.fromtimestamp(first_hour + 3600 * i, timezone.utc).isoformat(), "count": count}
                for i, count in enumerate(buckets)
            ],
        }

    def _recent(self, connection: sqlite3.Connection, game: str | None) -> list[dict]:
        condition, parameters = self._game_filter(game)
        result = []
        for (
            encounter_id,
            shiny_phase_id,
            encounter_time,
            map_name,
            bot_mode,
            encounter_type,
            outcome,
            data,
        ) in connection.execute(
            f"""
                SELECT encounter_id, shiny_phase_id, encounter_time, map, bot_mode, type, outcome, data
                FROM encounters
                WHERE {condition}
                ORDER BY encounter_id DESC
                LIMIT ?
                """,
            (*parameters, RECENT_ENCOUNTERS),
        ):
            pokemon = _decode(data)
            if pokemon is None:
                continue
            hp, attack, defense, speed, special = _dvs_tuple(pokemon)
            try:
                outcome_name = BattleOutcome(outcome).name if outcome is not None else None
            except ValueError:
                outcome_name = str(outcome)
            result.append(
                {
                    "encounter_id": encounter_id,
                    "shiny_phase_id": shiny_phase_id,
                    "time": _iso(_parse_time(encounter_time)),
                    "map": map_name,
                    "bot_mode": bot_mode,
                    "type": encounter_type,
                    "outcome": outcome_name,
                    "species_name": pokemon.species_name_for_stats,
                    "level": pokemon.level,
                    "gender": pokemon.gender,
                    "is_shiny": pokemon.is_shiny,
                    "dvs": {"hp": hp, "attack": attack, "defense": defense, "speed": speed, "special": special},
                    "dv_sum": pokemon.dvs.sum,
                    "shiny_value": pokemon.dvs.shiny_value,
                    "dvs_off": pokemon.dvs.shiny_distance,
                    "hidden_power": pokemon.dvs.hidden_power_type,
                }
            )
        return result

    def _shiny_log(self, connection: sqlite3.Connection, game: str | None) -> list[dict]:
        condition, parameters = self._game_filter(game, "p.game")
        result = []
        for phase_id, start_time, end_time, encounters, data in connection.execute(
            f"""
            SELECT p.shiny_phase_id, p.start_time, p.end_time, p.encounters, e.data
            FROM shiny_phases p
            LEFT JOIN encounters e ON e.encounter_id = p.shiny_encounter_id
            WHERE p.end_time IS NOT NULL AND {condition}
            ORDER BY p.end_time DESC
            LIMIT 10
            """,
            parameters,
        ):
            pokemon = _decode(data) if data is not None else None
            result.append(
                {
                    "shiny_phase_id": phase_id,
                    "start_time": _iso(_parse_time(start_time)),
                    "end_time": _iso(_parse_time(end_time)),
                    "encounters": encounters,
                    "species_name": pokemon.species_name_for_stats if pokemon is not None else None,
                    "level": pokemon.level if pokemon is not None else None,
                    "dv_sum": pokemon.dvs.sum if pokemon is not None else None,
                }
            )
        return result

    def _build_history(self, connection: sqlite3.Connection, game: str | None) -> dict:
        self._load_new_encounters(connection)
        games = self._games(connection)
        if game not in games:
            game = None
        condition, parameters = self._game_filter(game)
        phase_state = connection.execute(
            "SELECT COUNT(*), MAX(shiny_phase_id), SUM(encounters), COUNT(end_time) FROM shiny_phases "
            f"WHERE {condition}",
            parameters,
        ).fetchone()
        summary_state = connection.execute(
            "SELECT SUM(total_encounters), SUM(shiny_encounters) FROM encounter_summaries"
        ).fetchone()
        key = (self._last_encounter_id, len(self._rows), tuple(phase_state), tuple(summary_state), tuple(games))
        previous = self._last_results.get(("history", game))
        if key == self._history_keys.get(game) and previous is not None and "stale" not in previous:
            return previous

        now = time.time()
        rows = self._rows_for(game)
        if game is None:
            total_encounters = summary_state[0] or 0
            total_shinies = summary_state[1] or 0
        else:
            # `encounter_summaries` has no game column. Each shiny ends that game's phase, so the
            # phases hold the same numbers for one game.
            total_encounters = phase_state[2] or 0
            total_shinies = phase_state[3] or 0
        expected_shinies = total_encounters / SHINY_ODDS

        history = {
            "generated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "profile": self._profile_name,
            "games": games,
            "game": game,
            "shiny_odds": SHINY_ODDS,
            "logged_encounters": len(rows),
            "first_encounter_time": (
                datetime.fromtimestamp(rows[0].timestamp, timezone.utc).isoformat() if rows else None
            ),
            "last_encounter_time": (
                datetime.fromtimestamp(rows[-1].timestamp, timezone.utc).isoformat() if rows else None
            ),
            "hourly": self._hourly_history(rows),
            "dvs": self._dv_distribution(rows),
            "phases": self._phase_history(connection, now, game),
            "records": _records_for(rows),
            "odds": {
                "encounters": total_encounters,
                "shinies": total_shinies,
                "expected_shinies": expected_shinies,
                "chance_at_least_this_many": _poisson_at_least(total_shinies, expected_shinies),
                "chance_at_most_this_many": _poisson_at_most(total_shinies, expected_shinies),
            },
        }
        self._history_keys[game] = key
        return history

    @staticmethod
    def _hourly_history(rows: list[_EncounterRow]) -> dict:
        """Encounters per clock hour, from the first logged encounter (or the last
        `HISTORY_HOURLY_DAYS` days) up to the newest one."""
        if not rows:
            return {"start": None, "counts": [], "truncated": False}
        last_hour = int(rows[-1].timestamp // 3600) * 3600
        first_hour = int(rows[0].timestamp // 3600) * 3600
        earliest_allowed = last_hour - (HISTORY_HOURLY_DAYS * 24 - 1) * 3600
        truncated = first_hour < earliest_allowed
        first_hour = max(first_hour, earliest_allowed)
        counts = [0] * ((last_hour - first_hour) // 3600 + 1)
        for row in reversed(rows):
            if row.timestamp < first_hour:
                break
            counts[int((row.timestamp - first_hour) // 3600)] += 1
        return {
            "start": datetime.fromtimestamp(first_hour, timezone.utc).isoformat(),
            "counts": counts,
            "truncated": truncated,
        }

    @staticmethod
    def _dv_distribution(rows: list[_EncounterRow]) -> dict:
        per_stat = [[0] * 16 for _ in range(5)]
        dv_sums = [0] * 76
        shiny_distance = [0] * 5
        hidden_power = [0] * 16
        for row in rows:
            for index, value in enumerate(row.dvs):
                per_stat[index][value] += 1
            dv_sums[row.dv_sum] += 1
            shiny_distance[min(4, max(0, row.dvs_off))] += 1
            attack, defense = row.dvs[1], row.dvs[2]
            hidden_power[((attack & 0b11) << 2) | (defense & 0b11)] += 1

        return {
            "count": len(rows),
            "per_stat": dict(zip(("hp", "attack", "defense", "speed", "special"), per_stat)),
            "dv_sum": dv_sums,
            "dv_sum_expected": _DV_SUM_PROBABILITIES,
            "shiny_distance": shiny_distance,
            "shiny_distance_expected": _SHINY_DISTANCE_PROBABILITIES,
            "hidden_power": [{"type": name, "count": count} for name, count in zip(HIDDEN_POWER_TYPES, hidden_power)],
        }

    def _phase_history(self, connection: sqlite3.Connection, now: float, game: str | None) -> dict:
        condition, parameters = self._game_filter(game, "p.game")
        game_column = "p.game" if self._has_game_column else "NULL"
        phases = []
        for phase_id, start_time, end_time, encounters, data, phase_game in connection.execute(
            f"""
            SELECT p.shiny_phase_id, p.start_time, p.end_time, p.encounters, e.data, {game_column}
            FROM shiny_phases p
            LEFT JOIN encounters e ON e.encounter_id = p.shiny_encounter_id
            WHERE {condition}
            ORDER BY p.shiny_phase_id ASC
            """,
            parameters,
        ):
            pokemon = _decode(data) if data is not None else None
            start = _parse_time(start_time)
            end = _parse_time(end_time)
            encounters = encounters or 0
            duration = ((end.timestamp() if end else now) - start.timestamp()) if start else None
            phases.append(
                {
                    "shiny_phase_id": phase_id,
                    "game": phase_game,
                    "start_time": _iso(start),
                    "end_time": _iso(end),
                    "encounters": encounters,
                    "duration_seconds": duration,
                    "species_name": pokemon.species_name_for_stats if pokemon is not None else None,
                    "dv_sum": pokemon.dvs.sum if pokemon is not None else None,
                    # How likely it was to find a shiny within this many encounters: low is lucky.
                    "chance_within": _chance_of_shiny_within(encounters),
                }
            )

        finished = sorted(phase["encounters"] for phase in phases if phase["end_time"] is not None)
        summary = None
        if finished:
            middle = len(finished) // 2
            median = finished[middle] if len(finished) % 2 else (finished[middle - 1] + finished[middle]) / 2
            summary = {
                "finished": len(finished),
                "average": sum(finished) / len(finished),
                "median": median,
                "shortest": finished[0],
                "longest": finished[-1],
            }
        return {
            "list": phases,
            "summary": summary,
            # Half of all phases end within this many encounters.
            "expected_median": math.log(0.5) / math.log((SHINY_ODDS - 1) / SHINY_ODDS),
        }


def _dv_sum_probabilities() -> list[float]:
    """Chance of each DV sum (0-75) if all five DVs are independent and uniform 0-15."""
    probabilities = [1.0]
    for _ in range(5):
        next_probabilities = [0.0] * (len(probabilities) + 15)
        for total, chance in enumerate(probabilities):
            for value in range(16):
                next_probabilities[total + value] += chance / 16
        probabilities = next_probabilities
    return probabilities


def _shiny_distance_probabilities() -> list[float]:
    """Chance of being 0-4 DVs away from shiny: Def, Spe and Spc must be 10 (1/16 each), and
    Atk one of 8 values (1/2)."""
    chances = [1 / 2, 1 / 16, 1 / 16, 1 / 16]
    probabilities = [1.0]
    for chance in chances:
        next_probabilities = [0.0] * (len(probabilities) + 1)
        for off, probability in enumerate(probabilities):
            next_probabilities[off] += probability * chance
            next_probabilities[off + 1] += probability * (1 - chance)
        probabilities = next_probabilities
    return probabilities


_DV_SUM_PROBABILITIES = _dv_sum_probabilities()
_SHINY_DISTANCE_PROBABILITIES = _shiny_distance_probabilities()


def about_info(profile: str, served_by: str, control_available: bool | None = None) -> dict:
    """What the dashboard's About page shows."""
    import platform

    from modules.version import pokebot_name, pokebot_version

    return {
        "name": pokebot_name,
        "version": pokebot_version,
        "profile": profile,
        "served_by": served_by,
        "control_available": control_available,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}".strip(),
    }
