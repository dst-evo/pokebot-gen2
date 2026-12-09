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

DV records are worked out from the stored Pokémon data here, rather than taken from the
records the bot keeps in `shiny_phases` / `encounter_summaries`, because the bot's own
records may still hold DV sums from before the DV sum fix (which counted Special twice.)
"""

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
        self._last_snapshot: dict | None = None

    def _connect(self) -> sqlite3.Connection:
        uri = f"{self._database_path.as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=2, check_same_thread=False)
        connection.execute("PRAGMA query_only = ON")
        return connection

    def snapshot(self, bot_info: dict | None = None) -> dict:
        """
        :param bot_info: Extra values from the running bot (such as its own encounter rate),
                         or `None` when the dashboard runs on its own.
        :return: Everything the dashboard page shows, as a JSON-serialisable dict.
        """
        with self._lock:
            try:
                connection = self._connect()
                try:
                    data = self._build(connection)
                finally:
                    connection.close()
            except sqlite3.OperationalError as error:
                # Most likely the database is locked for a moment while the bot writes to it,
                # or does not exist yet. Show the previous data rather than an error.
                if self._last_snapshot is None:
                    raise
                data = dict(self._last_snapshot)
                data["stale"] = str(error)
            else:
                self._last_snapshot = data
        data = dict(data)
        data["bot"] = bot_info
        return data

    def _load_new_encounters(self, connection: sqlite3.Connection) -> None:
        newest = connection.execute("SELECT MAX(encounter_id), COUNT(*) FROM encounters").fetchone()
        newest_id = newest[0] if newest[0] is not None else -1
        if newest_id < self._last_encounter_id or newest[1] < len(self._rows):
            # Rows have been removed (e.g. the profile's stats were reset), so start over.
            self._rows = []
            self._last_encounter_id = -1

        # Read in chunks, so that the bot never has to wait long for the read lock to be released.
        while True:
            chunk = connection.execute(
                """
                SELECT encounter_id, shiny_phase_id, encounter_time, data
                FROM encounters
                WHERE encounter_id > ?
                ORDER BY encounter_id ASC
                LIMIT ?
                """,
                (self._last_encounter_id, LOAD_CHUNK_SIZE),
            ).fetchall()
            for encounter_id, shiny_phase_id, encounter_time, data in chunk:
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
                    )
                )
            if len(chunk) < LOAD_CHUNK_SIZE:
                break

    def _build(self, connection: sqlite3.Connection) -> dict:
        self._load_new_encounters(connection)
        now = time.time()

        phase = self._current_phase(connection)
        phase_rows = self._rows_of_phase(phase)

        species = self._species(connection, phase_rows)
        total_encounters = sum(entry["total_encounters"] for entry in species)
        total_shinies = sum(entry["shiny_encounters"] for entry in species)
        total_catches = sum(entry["catches"] for entry in species)

        if phase is not None:
            phase_encounters = phase["encounters"]
            phase["shiny_chance_so_far"] = 1 - ((SHINY_ODDS - 1) / SHINY_ODDS) ** phase_encounters
            phase["records"] = _records_for(phase_rows)

        last_timestamp = self._rows[-1].timestamp if self._rows else None

        return {
            "generated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "profile": self._profile_name,
            "shiny_odds": SHINY_ODDS,
            "totals": {
                "encounters": total_encounters,
                "shiny_encounters": total_shinies,
                "catches": total_catches,
                "species_seen": len(species),
                "logged_encounters": len(self._rows),
                "last_encounter_time": (
                    datetime.fromtimestamp(last_timestamp, timezone.utc).isoformat() if last_timestamp else None
                ),
            },
            "rate": self._rate(now),
            "phase": phase,
            "records": _records_for(self._rows),
            "species": species,
            "recent": self._recent(connection),
            "shiny_log": self._shiny_log(connection),
        }

    def _current_phase(self, connection: sqlite3.Connection) -> dict | None:
        row = connection.execute("""
            SELECT shiny_phase_id, start_time, encounters,
                   longest_streak, longest_streak_species, current_streak, current_streak_species
            FROM shiny_phases
            WHERE end_time IS NULL
            ORDER BY shiny_phase_id DESC
            LIMIT 1
            """).fetchone()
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

    def _rows_of_phase(self, phase: dict | None) -> list[_EncounterRow]:
        if phase is None:
            return []
        start = datetime.fromisoformat(phase["start_time"]).timestamp()
        phase_rows = []
        # A phase's encounters are always the newest ones, so walk back from the end.
        for row in reversed(self._rows):
            if row.shiny_phase_id != phase["shiny_phase_id"]:
                break
            # `start_time` moves forward when the current phase is cleared.
            if row.timestamp >= start:
                phase_rows.append(row)
        phase_rows.reverse()
        return phase_rows

    def _species(self, connection: sqlite3.Connection, phase_rows: list[_EncounterRow]) -> list[dict]:
        best_by_species: dict[str, dict] = {}
        for rows, prefix in ((self._rows, "total"), (phase_rows, "phase")):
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

    def _rate(self, now: float) -> dict:
        sample = self._rows[-RATE_SAMPLE_SIZE:]
        encounters_per_hour = None
        if len(sample) > 1 and sample[-1].timestamp > sample[0].timestamp:
            encounters_per_hour = round(3600 * (len(sample) - 1) / (sample[-1].timestamp - sample[0].timestamp))

        # Encounters per clock hour for the last 24 hours (the current hour is the last bucket.)
        current_hour = int(now // 3600) * 3600
        first_hour = current_hour - (HISTORY_HOURS - 1) * 3600
        buckets = [0] * HISTORY_HOURS
        last_hour = 0
        for row in reversed(self._rows):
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

    @staticmethod
    def _recent(connection: sqlite3.Connection) -> list[dict]:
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
            """
                SELECT encounter_id, shiny_phase_id, encounter_time, map, bot_mode, type, outcome, data
                FROM encounters
                ORDER BY encounter_id DESC
                LIMIT ?
                """,
            (RECENT_ENCOUNTERS,),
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

    @staticmethod
    def _shiny_log(connection: sqlite3.Connection) -> list[dict]:
        result = []
        for phase_id, start_time, end_time, encounters, data in connection.execute("""
            SELECT p.shiny_phase_id, p.start_time, p.end_time, p.encounters, e.data
            FROM shiny_phases p
            LEFT JOIN encounters e ON e.encounter_id = p.shiny_encounter_id
            WHERE p.end_time IS NOT NULL
            ORDER BY p.end_time DESC
            LIMIT 10
            """):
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
