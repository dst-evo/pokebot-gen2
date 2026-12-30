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
a time (`game=...`), while the per-species totals in `encounter_summaries` stay combined. Each
species' count for the phase is the game's own, if all of the phase's encounters were logged.
Older databases have no such column, and everything works as before.

DV records are worked out from the stored Pokémon data here, rather than taken from the
records the bot keeps in `shiny_phases` / `encounter_summaries`, because the bot's own
records may still hold DV sums from before the DV sum fix (which counted Special twice.)
"""

import math
import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from modules.battle_types import BattleOutcome
from modules.stats_time import from_database
from modules.web.dashboard_fights import FightsMixin

if TYPE_CHECKING:
    from aiohttp import web

    from modules.pokemon_gen2 import DVs

# Gen 2 shiny odds: Def, Spe and Spc DV must be 10 (1/16 each), and Atk one of 8 values (1/2).
SHINY_ODDS = 8192

RECENT_ENCOUNTERS = 25
RATE_SAMPLE_SIZE = 100
HISTORY_HOURS = 24
LOAD_CHUNK_SIZE = 5000
# The length of a Gen 2 Pokémon in the `data` column (`party_struct`.)
GEN2_DATA_LENGTH = 48
# The history page's hourly series covers at most this many days (the rest is summed up by day.)
HISTORY_HOURLY_DAYS = 120
# The history page's phase length distribution: this many encounters per bar, and this many bars
# before the last one, which takes all longer phases (about 5% of them, if luck is average.)
PHASE_LENGTH_BIN_SIZE = 2000
PHASE_LENGTH_BINS = 12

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


class _EncounterRow(NamedTuple):
    """The few values of an encounter that the aggregates need. (A tuple, as the first load makes so many.)"""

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
    return from_database(value)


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


def _phase_length_distribution(lengths: list[int]) -> list[dict]:
    """
    How many finished phases ended within each range of encounters, and the share of phases expected
    to end there at the shiny odds. The last range has no end (`to` is None.)
    """
    counts = [0] * (PHASE_LENGTH_BINS + 1)
    for length in lengths:
        counts[min(max(length - 1, 0) // PHASE_LENGTH_BIN_SIZE, PHASE_LENGTH_BINS)] += 1

    distribution = []
    for index, count in enumerate(counts):
        before = index * PHASE_LENGTH_BIN_SIZE
        end = before + PHASE_LENGTH_BIN_SIZE if index < PHASE_LENGTH_BINS else None
        chance_by_end = _chance_of_shiny_within(end) if end is not None else 1
        distribution.append(
            {
                "from": before + 1,
                "to": end,
                "count": count,
                "expected": chance_by_end - _chance_of_shiny_within(before),
            }
        )
    return distribution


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


@lru_cache(maxsize=256)
def _species_name(species_id: int) -> str:
    from modules.pokemon import get_species_by_national_dex

    return get_species_by_national_dex(species_id).name


def _name_and_dvs(data: bytes) -> "tuple[str, DVs] | None":
    """
    The species' name and the DVs of a stored Pokémon, or `None` if it can't be read. The first load reads
    every encounter there ever was, so this doesn't restore the whole Pokémon (as `_decode()` does) if
    it doesn't have to.
    """
    from modules.pokemon_gen2 import SPECIES_UNOWN, DVs

    if len(data) == GEN2_DATA_LENGTH and 1 <= data[0] <= ALL_SPECIES and data[0] != SPECIES_UNOWN:
        # See `PokemonGen2.from_party_struct()`.
        return _species_name(data[0]), DVs.from_bytes(data[0x15:0x17])
    pokemon = _decode(data)
    return None if pokemon is None else (pokemon.species_name_for_stats, pokemon.dvs)


def _row_from(encounter_id: int, shiny_phase_id: int, encounter_time: str, data: bytes, game: str | None):
    """The values of one `encounters` row that the pages need, or `None` if its Pokémon can't be read."""
    name_and_dvs = _name_and_dvs(data)
    if name_and_dvs is None:
        return None
    species_name, dvs = name_and_dvs
    values = (dvs.hp, dvs.attack, dvs.defense, dvs.speed, dvs.special)
    dvs_off = dvs.shiny_distance
    return _EncounterRow(
        encounter_id=encounter_id,
        shiny_phase_id=shiny_phase_id,
        timestamp=_parse_time(encounter_time).timestamp(),
        species_name=species_name,
        dv_sum=sum(values),
        shiny_value=dvs.shiny_value,
        dvs_off=dvs_off,
        is_shiny=dvs_off == 0,
        dvs=values,
        game=game,
    )


@dataclass
class _Records:
    """DV records of a set of encounters, added up one by one."""

    count: int = 0
    best_dv_sum: _EncounterRow | None = None
    worst_dv_sum: _EncounterRow | None = None
    closest_to_shiny: _EncounterRow | None = None
    near_misses: int = 0
    # The oldest encounter time in here (to tell whether a cleared phase has to be read again.)
    earliest_timestamp: float | None = None
    # Species name -> [best DV sum, closest to shiny (of the non-shinies), encounters]
    species: dict[str, list] = field(default_factory=dict)

    def add(self, row: _EncounterRow) -> None:
        self.count += 1
        if self.earliest_timestamp is None or row.timestamp < self.earliest_timestamp:
            self.earliest_timestamp = row.timestamp
        if self.best_dv_sum is None or row.dv_sum > self.best_dv_sum.dv_sum:
            self.best_dv_sum = row
        if self.worst_dv_sum is None or row.dv_sum < self.worst_dv_sum.dv_sum:
            self.worst_dv_sum = row
        if not row.is_shiny:
            if self.closest_to_shiny is None or row.shiny_value < self.closest_to_shiny.shiny_value:
                self.closest_to_shiny = row
            if row.dvs_off == 1:
                self.near_misses += 1

        best = self.species.setdefault(row.species_name, [None, None, 0])
        if best[0] is None or row.dv_sum > best[0]:
            best[0] = row.dv_sum
        if not row.is_shiny and (best[1] is None or row.shiny_value < best[1]):
            best[1] = row.shiny_value
        best[2] += 1

    def to_dict(self) -> dict:
        return {
            "logged_encounters": self.count,
            "best_dv_sum": _record(self.best_dv_sum),
            "worst_dv_sum": _record(self.worst_dv_sum),
            "closest_to_shiny": _record(self.closest_to_shiny),
            "near_misses": self.near_misses,
        }


@dataclass
class _EncounterTotals:
    """
    What the pages need from all logged encounters (of one game, or of all of them), added up as the
    encounters are read, so that no encounter has to stay in memory: with `log_encounters` on, a
    database can hold millions of them, far more than a Raspberry Pi's memory could keep.
    """

    count: int = 0
    first_timestamp: float | None = None
    last_timestamp: float | None = None
    # Encounters per clock hour (start of the hour -> count), for the newest HISTORY_HOURLY_DAYS days.
    hourly: dict[int, int] = field(default_factory=dict)
    newest_hour: int | None = None
    per_stat: list[list[int]] = field(default_factory=lambda: [[0] * 16 for _ in range(5)])
    dv_sums: list[int] = field(default_factory=lambda: [0] * 76)
    shiny_distance: list[int] = field(default_factory=lambda: [0] * 5)
    hidden_power: list[int] = field(default_factory=lambda: [0] * 16)
    records: _Records = field(default_factory=_Records)
    # Times of the newest encounters, for the encounter rate, and of those in the newest hour.
    rate_sample: deque = field(default_factory=lambda: deque(maxlen=RATE_SAMPLE_SIZE))
    last_hour: deque = field(default_factory=deque)
    # Records of the newest shiny phase's encounters, from `phase_start` on once the phase has been
    # cleared (which moves its start time forward.)
    phase_id: int | None = None
    phase_start: float | None = None
    phase_records: _Records = field(default_factory=_Records)
    shiny_encounter_ids: list[int] = field(default_factory=list)

    def add(self, row: _EncounterRow) -> None:
        self.count += 1
        if self.first_timestamp is None:
            self.first_timestamp = row.timestamp
        self.last_timestamp = row.timestamp

        hour = int(row.timestamp // 3600) * 3600
        if self.newest_hour is None or hour > self.newest_hour:
            self.newest_hour = hour
            earliest = hour - (HISTORY_HOURLY_DAYS * 24 - 1) * 3600
            for old_hour in [key for key in self.hourly if key < earliest]:
                del self.hourly[old_hour]
        if hour >= self.newest_hour - (HISTORY_HOURLY_DAYS * 24 - 1) * 3600:
            self.hourly[hour] = self.hourly.get(hour, 0) + 1

        for index, value in enumerate(row.dvs):
            self.per_stat[index][value] += 1
        self.dv_sums[row.dv_sum] += 1
        self.shiny_distance[min(4, max(0, row.dvs_off))] += 1
        attack, defense = row.dvs[1], row.dvs[2]
        self.hidden_power[((attack & 0b11) << 2) | (defense & 0b11)] += 1

        self.records.add(row)
        if row.is_shiny:
            self.shiny_encounter_ids.append(row.encounter_id)

        self.rate_sample.append(row.timestamp)
        self.last_hour.append(row.timestamp)
        while self.last_hour[0] < row.timestamp - 3600:
            self.last_hour.popleft()

        # Phases only ever move on, so a new phase ID means the old phase is over.
        if row.shiny_phase_id != self.phase_id:
            self.phase_id = row.shiny_phase_id
            self.phase_start = None
            self.phase_records = _Records()
        if self.phase_start is None or row.timestamp >= self.phase_start:
            self.phase_records.add(row)


# --- Shinies page ----------------------------------------------------------------------------

# Games whose Pokédex ends at Mew. Their "shinies" are Pokémon that will be shiny once moved to Gen 2.
GEN1_GAMES = ("Yellow", "Red", "Blue")
GEN1_SPECIES = 151
ALL_SPECIES = 251

# Where the player's name is in a save file (`.sav`): SRAM bank 1 starts at 0x2000. Crystal, Gold
# and Silver keep `wPlayerName` right after the options, the check byte and the 2-byte player ID
# (sGameData = $A009); Gen 1 keeps `sPlayerName` at $A598 (pret's `ram/sram.asm`).
SAVE_PLAYER_NAME_OFFSET = {1: 0x2598, 2: 0x200B}
SAVE_NAME_LENGTH = 11


def _generation_of(game: str | None) -> int:
    return 1 if game in GEN1_GAMES else 2


def _profile_game(profile_path: Path) -> str | None:
    """The game a profile plays (`Crystal`, `Yellow`, ...), from its `metadata.yml`."""
    from ruamel.yaml import YAML

    from modules.stats import get_game_name_for_stats

    try:
        metadata = YAML(typ="safe").load((profile_path / "metadata.yml").read_text(encoding="utf-8"))
        return get_game_name_for_stats(metadata["rom"]["game_code"]) or None
    except Exception:
        return None


def _encode_gb_name(name: str) -> bytes:
    """A name in the Game Boy character set, padded with $50 to 11 bytes (as in `.pk1`/`.pk2` files)."""
    from modules.game import _get_gen2_character_table

    table = _get_gen2_character_table()
    encoded = bytes(table.index(c) for c in name if c and c in table)[:10]
    return (encoded + b"\x50" * SAVE_NAME_LENGTH)[:SAVE_NAME_LENGTH]


class ShinyExportError(Exception):
    pass


class EncounterFiles:
    """Find the exact file saved with a row. Legacy filenames alone do not identify a Pokémon."""

    def __init__(self, connection: sqlite3.Connection, profiles: list[Path]):
        self.names = {}
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='encounter_exports'").fetchone():
            self.names = dict(connection.execute("SELECT encounter_id, filename FROM encounter_exports"))
        self.by_name = {}
        self.legacy = {}
        for profile in profiles:
            try:
                files = list((profile / "pokemon").glob("*.pk[12]"))
            except OSError:
                continue
            for file in files:
                self.by_name.setdefault(file.name, file)
                match = _EXPORTED_FILE.match(file.name)
                if match:
                    key = (int(match["dex"]), match["dvs"].upper(), match["ext"].lower())
                    self.legacy.setdefault(key, []).append(file)

    def lookup(self, encounter_id: int, pokemon, extension: str) -> Path | None:
        if encounter_id in self.names:
            candidate = self.by_name.get(self.names[encounter_id])
            candidates = [candidate] if candidate and candidate.suffix == "." + extension else []
        else:
            candidates = self.legacy.get((pokemon.species_id, _dv_hex(pokemon), extension), [])
        matches = []
        for file in candidates:
            try:
                content = file.read_bytes()
                if extension == "pk2":
                    if len(content) == 73 and content[3:51] == pokemon.data:
                        matches.append(file)
                elif len(content) == 69:
                    from modules.pokemon_gen1 import PokemonGen1

                    original = PokemonGen1.from_party_struct(content[3:47])
                    # Wild Gen 1 records gain EXP on export and have no Gen 2 friendship field.
                    if (original.species_id, original.dvs, original.level, original.move_ids, original.ot_id) == (
                        pokemon.species_id,
                        pokemon.dvs,
                        pokemon.level,
                        pokemon.move_ids,
                        pokemon.ot_id,
                    ):
                        matches.append(file)
            except (OSError, ValueError, KeyError):
                continue
        return matches[0] if len(matches) == 1 else None


class ShiniesMixin:
    """The dashboard's Shinies page: every shiny in the stats database, by Pokédex number."""

    _database_path: Path
    _profile_name: str | None

    @property
    def _profiles_path(self) -> Path:
        return self._database_path.parent.parent

    def _other_profiles(self) -> list[Path]:
        """The other profiles next to the database's own one (folders with a `metadata.yml`)."""
        own = self._database_path.parent
        result = []
        try:
            entries = sorted(self._profiles_path.iterdir())
        except OSError:
            return []
        for entry in entries:
            if entry == own or entry.name.startswith(("_", ".")):
                continue
            try:
                if (entry / "metadata.yml").is_file():
                    result.append(entry)
            except OSError:
                # e.g. a folder of another user in the same parent directory.
                continue
        return result

    def _owner_game(self) -> str | None:
        """The game of the profile the database belongs to (for rows without a `game` value.)"""
        return _profile_game(self._database_path.parent)

    def _shiny_rows(self, connection: sqlite3.Connection, game: str | None, encounter_id: int | None = None):
        self._load_new_encounters(connection)
        ids = list(self._totals_for(game).shiny_encounter_ids)
        if encounter_id is not None:
            ids = [i for i in ids if i == encounter_id]
        game_column = "game" if self._has_game_column else "NULL"
        result = []
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ", ".join("?" * len(chunk))
            result.extend(
                connection.execute(
                    f"""
                    SELECT encounter_id, encounter_time, map, bot_mode, type, outcome, data, {game_column}
                    FROM encounters WHERE encounter_id IN ({placeholders})
                    ORDER BY encounter_id ASC
                    """,
                    chunk,
                ).fetchall()
            )
        return result

    def shinies(self, game: str | None = None) -> dict:
        """
        :param game: Only list this game's shinies. `None` lists those of every game.
        :return: Everything the Shinies page shows: one entry per Pokédex number (1-251), each
                 with all its shiny encounters.
        """
        return self._read(lambda connection: self._build_shinies(connection, game), ("shinies", game))

    def _build_shinies(self, connection: sqlite3.Connection, game: str | None) -> dict:
        from modules.pokemon import get_species_by_national_dex

        self._load_new_encounters(connection)
        games = self._games(connection)
        if game not in games:
            game = None
        owner_game = self._owner_game()
        files = self.exported_files(connection)

        by_species: dict[int, list[dict]] = {}
        for (
            encounter_id,
            encounter_time,
            map_name,
            bot_mode,
            encounter_type,
            outcome,
            data,
            row_game,
        ) in self._shiny_rows(connection, game):
            pokemon = _decode(data)
            if pokemon is None:
                continue
            row_game = row_game or owner_game
            generation = _generation_of(row_game)
            try:
                outcome_name = BattleOutcome(outcome).name if outcome is not None else None
            except ValueError:
                outcome_name = str(outcome)
            # A shiny the player has: caught, or a gift/egg (they have no battle outcome.) Breeding
            # logs a shiny egg when its DVs are rolled, then saves the game and hatches it.
            obtained = outcome_name == "Caught" or encounter_type in ("gift", "hatched", "egg")
            hp, attack, defense, speed, special = _dvs_tuple(pokemon)
            try:
                moves = pokemon.move_names
            except Exception:
                moves = []
            extension = "pk1" if generation == 1 else "pk2"
            saved_file = files.lookup(encounter_id, pokemon, extension)
            by_species.setdefault(pokemon.species_id, []).append(
                {
                    "encounter_id": encounter_id,
                    "time": _iso(_parse_time(encounter_time)),
                    "map": map_name,
                    "bot_mode": bot_mode,
                    "type": encounter_type,
                    "outcome": outcome_name,
                    "obtained": obtained,
                    "game": row_game or None,
                    "generation": generation,
                    "species_name": pokemon.species_name_for_stats,
                    "level": pokemon.level,
                    "gender": pokemon.gender,
                    "moves": moves,
                    "dvs": {"hp": hp, "attack": attack, "defense": defense, "speed": speed, "special": special},
                    "dv_sum": pokemon.dvs.sum,
                    "hidden_power": pokemon.dvs.hidden_power_type,
                    # What the export button gives: the file the bot saved when it found this shiny,
                    # or else a .pk2 made from the database (for Gen 1 Pokémon, as it is in Gen 2.)
                    "export": {
                        "format": extension,
                        "saved_file": saved_file.name if saved_file else None,
                        "built_format": "pk2",
                    },
                }
            )

        # Which Pokémon these games have: only a database of Gen 1 games stops at Mew.
        shown_games = [game] if game else (games or ([owner_game] if owner_game else []))
        species_limit = GEN1_SPECIES if shown_games and all(g in GEN1_GAMES for g in shown_games) else ALL_SPECIES

        species = []
        for dex_number in range(1, ALL_SPECIES + 1):
            try:
                name = get_species_by_national_dex(dex_number).name
            except Exception:
                name = f"#{dex_number}"
            shinies = by_species.get(dex_number, [])
            caught = [s for s in shinies if s["obtained"]]
            first = caught[0] if caught else None
            species.append(
                {
                    "dex_number": dex_number,
                    "name": name,
                    "in_game": dex_number <= species_limit,
                    "caught": len(caught),
                    "seen": len(shinies),
                    "first_caught": first,
                    "shinies": shinies,
                }
            )

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "profile": self._profile_name,
            "games": games,
            "game": game,
            "species_limit": species_limit,
            "totals": {
                "species_caught": sum(1 for s in species if s["caught"] and s["in_game"]),
                "species_in_game": species_limit,
                "shinies_caught": sum(s["caught"] for s in species),
                "shinies_seen": sum(s["seen"] for s in species),
            },
            "logged_encounters": self._totals[None].count,
            "species": species,
        }

    def exported_files(self, connection: sqlite3.Connection) -> EncounterFiles:
        return EncounterFiles(connection, [self._database_path.parent] + self._other_profiles())

    def shiny_export(self, encounter_id: int, built: bool = False) -> tuple[str, bytes]:
        """
        :param built: Make a .pk2 from the database even if the bot saved a file for this shiny.
        :return: File name and content of the .pk1/.pk2 file for one shiny encounter.
        """
        with self._lock:
            connection = self._connect()
            try:
                rows = self._shiny_rows(connection, None, encounter_id)
                files = None if built else self.exported_files(connection)
            finally:
                connection.close()
        if not rows:
            raise ShinyExportError("There is no shiny encounter with this number.")
        _, _, _, _, _, _, data, row_game = rows[0]
        pokemon = _decode(data)
        if pokemon is None:
            raise ShinyExportError("This encounter's Pokémon data cannot be read.")
        row_game = row_game or self._owner_game()
        generation = _generation_of(row_game)
        extension = "pk1" if generation == 1 else "pk2"

        if files is not None:
            saved_file = files.lookup(encounter_id, pokemon, extension)
            if saved_file is not None:
                return saved_file.name, saved_file.read_bytes()

        return self.build_pk2(pokemon, row_game)

    def build_pk2(self, pokemon, row_game: str | None) -> tuple[str, bytes]:
        row_game = row_game or self._owner_game()
        generation = _generation_of(row_game)
        from modules.files import make_string_safe_for_file_name

        name = (
            f"{pokemon.species_id}{' ★' if pokemon.is_shiny else ''} - {make_string_safe_for_file_name(pokemon.species_name_for_stats)} "
            f"[{pokemon.dvs.sum}] - {_dv_hex(pokemon)}.pk2"
        )
        content = pokemon.to_pk2_with_names(
            self._player_name_bytes(row_game, generation), _encode_gb_name(pokemon.species_name.upper())
        )
        return name, content

    def _player_name_bytes(self, game: str | None, generation: int) -> bytes:
        """The Original Trainer's name, read from the save of a profile that plays `game`."""
        for profile_path in [self._database_path.parent] + self._other_profiles():
            if _profile_game(profile_path) != game:
                continue
            save = profile_path / "current_save.sav"
            try:
                with open(save, "rb") as handle:
                    handle.seek(SAVE_PLAYER_NAME_OFFSET[generation])
                    name = handle.read(SAVE_NAME_LENGTH)
            except OSError:
                continue
            if len(name) == SAVE_NAME_LENGTH and 0x80 <= name[0] < 0xF0 and 0x50 in name:
                end = name.index(0x50)
                return (name[:end] + b"\x50" * SAVE_NAME_LENGTH)[:SAVE_NAME_LENGTH]
        return _encode_gb_name("PKMN")


_EXPORTED_FILE = re.compile(r"^(?P<dex>\d+) ★ - .* - (?P<dvs>[0-9A-Fa-f]{4})\.(?P<ext>pk[12])$")


def _dv_hex(pokemon) -> str:
    return pokemon.data[0x15:0x17].hex().upper()


# How long an answer is given again while the database hasn't changed. Some values depend on the
# time (encounters per hour, how long a phase has lasted), so they are worked out again now and then.
UNCHANGED_RESULT_MAX_AGE_SECONDS = 30


# The tables the dashboard reads, as the oldest database schema has them, for a profile whose
# bot hasn't created its `stats.db` yet.
_EMPTY_DATABASE_SCHEMA = """
    CREATE TABLE encounter_summaries (species_id INT, species_name TEXT, total_encounters INT,
        shiny_encounters INT, catches INT, phase_encounters INT, last_encounter_time DATETIME);
    CREATE TABLE shiny_phases (shiny_phase_id INT, start_time DATETIME, end_time DATETIME,
        shiny_encounter_id INT, encounters INT, longest_streak INT, longest_streak_species INT,
        current_streak INT, current_streak_species INT);
    CREATE TABLE encounters (encounter_id INT PRIMARY KEY, shiny_phase_id INT, encounter_time DATETIME,
        map TEXT, bot_mode TEXT, type TEXT, outcome INT, data BLOB);
"""


class DashboardData(ShiniesMixin, FightsMixin):
    """
    Builds the dashboard's data from a `stats.db` file.

    Encounters are read once and added up (see `_EncounterTotals`), so each refresh only has to
    read the rows that were added since the previous one. While the database file hasn't changed, each
    answer is given again without asking the database at all (for up to
    UNCHANGED_RESULT_MAX_AGE_SECONDS), so that pages open in several tabs, polling every few
    seconds, don't slow down the bot on a Raspberry Pi. It is safe to call `snapshot()` from
    several threads.
    """

    def __init__(self, database_path: Path, profile_name: str | None = None):
        self._database_path = Path(database_path).resolve()
        self._profile_name = profile_name
        self._lock = threading.Lock()
        # The status bar doesn't need what the other pages have added up, so it has a lock of its own and
        # goes on while they load the encounters for the first time.
        self._status_lock = threading.Lock()
        # Totals of all games (key `None`) and of each game.
        self._totals: dict[str | None, _EncounterTotals] = {None: _EncounterTotals()}
        self._newest_game: str | None = None
        self._last_encounter_id: int = -1
        # Tells whether that encounter is still the same one.
        self._last_encounter_time: str | None = None
        self._has_game_column = False
        # Last good result per (page, game), shown again while the database is locked.
        self._last_results: dict[tuple[str, str | None], dict] = {}
        # When each of them was worked out, and what the database files looked like then.
        self._result_versions: dict[tuple[str, str | None], tuple[float, tuple]] = {}
        self._history_keys: dict[str | None, tuple] = {}

    @property
    def database_exists(self) -> bool:
        return self._database_path.is_file()

    def _connect(self) -> sqlite3.Connection:
        if not self.database_exists:
            # The bot creates the database at its first start. Until then, the pages show an
            # empty one (and the next request after it was created reads the real one.)
            connection = sqlite3.connect(":memory:", check_same_thread=False)
            connection.executescript(_EMPTY_DATABASE_SCHEMA)
            return connection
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

    def status(self, game: str | None = None) -> dict:
        """
        What the status bar at the top of every dashboard page shows from the stats database: the
        newest encounter and how long the current shiny phase is. This is cheap (two small queries),
        so the pages can ask for it every few seconds.

        :param game: Only look at this game's encounters (in a database that several games write
                     to.) `None` takes the newest encounter of any game.
        """
        return self._read(lambda connection: self._build_status(connection, game), ("status", game), self._status_lock)

    def _build_status(self, connection: sqlite3.Connection, game: str | None) -> dict:
        self._detect_game_column(connection)
        if game is not None and game not in self._games(connection):
            game = None
        condition, parameters = self._game_filter(game)
        game_column = "game" if self._has_game_column else "NULL"
        last = None
        for (
            encounter_id,
            encounter_time,
            map_name,
            bot_mode,
            encounter_type,
            outcome,
            data,
            row_game,
        ) in connection.execute(
            f"""
            SELECT encounter_id, encounter_time, map, bot_mode, type, outcome, data, {game_column}
            FROM encounters
            WHERE {condition}
            ORDER BY encounter_id DESC
            LIMIT 5
            """,
            parameters,
        ):
            pokemon = _decode(data)
            if pokemon is None:
                continue
            try:
                outcome_name = BattleOutcome(outcome).name if outcome is not None else None
            except ValueError:
                outcome_name = str(outcome)
            last = {
                "encounter_id": encounter_id,
                "time": _iso(_parse_time(encounter_time)),
                "map": map_name,
                "bot_mode": bot_mode,
                "type": encounter_type,
                "outcome": outcome_name,
                "game": row_game or None,
                "species_name": pokemon.species_name_for_stats,
                "level": pokemon.level,
                "gender": pokemon.gender,
                "is_shiny": pokemon.is_shiny,
                "dv_sum": pokemon.dvs.sum,
                "shiny_value": pokemon.dvs.shiny_value,
            }
            break
        # In a shared database, the phase that goes with the newest encounter is that game's phase.
        phase_game = game if game is not None else (last["game"] if last and self._has_game_column else None)
        phase = self._current_phase(connection, phase_game)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "profile": self._profile_name,
            "game": phase_game,
            "last_encounter": last,
            "phase_encounters": phase["encounters"] if phase else None,
        }

    def history(self, game: str | None = None) -> dict:
        """
        :param game: Only count this game's encounters and phases. `None` counts all of them.
        :return: Everything the history page shows, as a JSON-serialisable dict. This is only
                 worked out again when there are new encounters or phases.
        """
        return self._read(lambda connection: self._build_history(connection, game), ("history", game))

    def _database_version(self) -> tuple:
        """
        Changes whenever the bot writes to the database. The bot commits to the database file itself. The
        -wal file only matters if someone turned on SQLite's write-ahead log for this database. (`PRAGMA data_version` would need one connection kept
        open all the time; this server opens one per request.)
        """
        version = []
        for suffix in ("", "-wal"):
            try:
                stat = Path(f"{self._database_path}{suffix}").stat()
                version.append((stat.st_mtime_ns, stat.st_size))
            except OSError:
                version.append(None)
        return tuple(version)

    def _read(self, build, cache_key: tuple, lock: "threading.Lock | None" = None) -> dict:
        with lock or self._lock:
            version = self._database_version()
            previous = self._last_results.get(cache_key)
            built = self._result_versions.get(cache_key)
            if (
                previous is not None
                and "stale" not in previous
                and built is not None
                and built[1] == version
                and time.monotonic() - built[0] < UNCHANGED_RESULT_MAX_AGE_SECONDS
            ):
                return dict(previous)
            try:
                connection = self._connect()
                try:
                    data = build(connection)
                finally:
                    connection.close()
                if not self.database_exists:
                    data["no_database"] = True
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
                self._result_versions[cache_key] = (time.monotonic(), version)
        return dict(data)

    def _detect_game_column(self, connection: sqlite3.Connection) -> None:
        self._has_game_column = any(
            row[1] == "game" for row in connection.execute("PRAGMA table_info(encounters)")
        ) and any(row[1] == "game" for row in connection.execute("PRAGMA table_info(shiny_phases)"))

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

    def _totals_for(self, game: str | None) -> _EncounterTotals:
        if game is None or not self._has_game_column:
            return self._totals[None]
        return self._totals.get(game) or _EncounterTotals()

    def _load_new_encounters(self, connection: sqlite3.Connection) -> None:
        self._detect_game_column(connection)
        game_column = "game" if self._has_game_column else "NULL"
        if self._last_encounter_id >= 0:
            last_seen = connection.execute(
                "SELECT encounter_time FROM encounters WHERE encounter_id = ?", (self._last_encounter_id,)
            ).fetchone()
            if last_seen is None or last_seen[0] != self._last_encounter_time:
                # Rows have been removed (e.g. the profile's stats were reset), or it's another database now
                # (e.g. a restored backup, which may have grown past that number since), so start over.
                self._totals = {None: _EncounterTotals()}
                self._newest_game = None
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
                self._last_encounter_time = encounter_time
                row = _row_from(encounter_id, shiny_phase_id, encounter_time, data, game)
                if row is None:
                    continue
                self._totals[None].add(row)
                if game:
                    self._totals.setdefault(game, _EncounterTotals()).add(row)
                    self._newest_game = game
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
            game = self._newest_game or games[0]
        if len(games) <= 1:
            game = None
        totals = self._totals_for(game)

        phase = self._current_phase(connection, game)
        phase_records = self._phase_records(connection, phase, totals)

        species = self._species(connection, phase, totals, phase_records)
        total_encounters = sum(entry["total_encounters"] for entry in species)
        total_shinies = sum(entry["shiny_encounters"] for entry in species)
        total_catches = sum(entry["catches"] for entry in species)

        if phase is not None:
            phase_encounters = phase["encounters"]
            phase["shiny_chance_so_far"] = _chance_of_shiny_within(phase_encounters)
            phase["records"] = phase_records.to_dict()

        last_timestamp = totals.last_timestamp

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
                "logged_encounters": totals.count,
                "last_encounter_time": (
                    datetime.fromtimestamp(last_timestamp, timezone.utc).isoformat() if last_timestamp else None
                ),
            },
            "rate": self._rate(totals, now),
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

    def _phase_records(self, connection: sqlite3.Connection, phase: dict | None, totals: _EncounterTotals) -> _Records:
        """Records of the current phase's encounters, from its (possibly moved) start time on."""
        if phase is None or totals.phase_id != phase["shiny_phase_id"]:
            return _Records()
        start = datetime.fromisoformat(phase["start_time"]).timestamp()
        records = totals.phase_records
        if (totals.phase_start is None or totals.phase_start < start) and (
            records.earliest_timestamp is not None and records.earliest_timestamp < start
        ):
            # `start_time` moves forward when the current phase is cleared: read the phase's
            # encounters again, from the new start on. This only happens once per clearing.
            records = _Records()
            game_column = "game" if self._has_game_column else "NULL"
            for encounter_id, shiny_phase_id, encounter_time, data, game in connection.execute(
                f"""
                SELECT encounter_id, shiny_phase_id, encounter_time, data, {game_column}
                FROM encounters
                WHERE shiny_phase_id = ? AND encounter_id <= ?
                ORDER BY encounter_id ASC
                """,
                (phase["shiny_phase_id"], self._last_encounter_id),
            ):
                row = _row_from(encounter_id, shiny_phase_id, encounter_time, data, game)
                if row is not None and row.timestamp >= start:
                    records.add(row)
            totals.phase_records = records
            totals.phase_start = start
        return records

    @staticmethod
    def _species(
        connection: sqlite3.Connection, phase: dict | None, totals: _EncounterTotals, phase_records: _Records
    ) -> list[dict]:
        # The counts in `encounter_summaries` mix the phases of all games that share the database, so
        # the phase's own encounters are counted instead. They are only incomplete when some weren't
        # logged (`log_encounters` off). Without an open phase (right after a shiny), there are none.
        all_logged = phase is None or phase_records.count >= phase["encounters"]
        phase_counts = None
        if (
            not all_logged
            and connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='phase_species'").fetchone()
        ):
            phase_counts = dict(
                connection.execute(
                    "SELECT species_id, phase_encounters FROM phase_species WHERE shiny_phase_id = ?",
                    (phase["shiny_phase_id"],),
                )
            )
        best_by_species: dict[str, dict] = {}
        for records, prefix in ((totals.records, "total"), (phase_records, "phase")):
            for species_name, (best_dv_sum, closest_to_shiny, encounters) in records.species.items():
                entry = best_by_species.setdefault(species_name, {})
                entry[f"{prefix}_best_dv_sum"] = best_dv_sum
                entry[f"{prefix}_closest_to_shiny"] = closest_to_shiny
                entry[f"{prefix}_logged"] = encounters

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
                    "phase_encounters": (
                        records.get("phase_logged", 0)
                        if all_logged
                        else (phase_counts.get(row[0], 0) if phase_counts is not None else row[5] or 0)
                    ),
                    "last_encounter_time": _iso(_parse_time(row[6])),
                    "total_best_dv_sum": records.get("total_best_dv_sum"),
                    "phase_best_dv_sum": records.get("phase_best_dv_sum"),
                    "total_closest_to_shiny": records.get("total_closest_to_shiny"),
                    "phase_closest_to_shiny": records.get("phase_closest_to_shiny"),
                }
            )
        return species

    @staticmethod
    def _rate(totals: _EncounterTotals, now: float) -> dict:
        sample = totals.rate_sample
        encounters_per_hour = None
        if len(sample) > 1 and sample[-1] > sample[0]:
            encounters_per_hour = round(3600 * (len(sample) - 1) / (sample[-1] - sample[0]))

        # Encounters per clock hour for the last 24 hours (the current hour is the last bucket.)
        current_hour = int(now // 3600) * 3600
        first_hour = current_hour - (HISTORY_HOURS - 1) * 3600
        buckets = [totals.hourly.get(first_hour + 3600 * index, 0) for index in range(HISTORY_HOURS)]
        last_hour = sum(1 for timestamp in totals.last_hour if timestamp >= now - 3600)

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
            try:
                moves = pokemon.move_names
            except Exception:
                moves = []
            result.append(
                {
                    "encounter_id": encounter_id,
                    "shiny_phase_id": shiny_phase_id,
                    "moves": moves,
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
            LEFT JOIN encounters e ON e.encounter_id = p.shiny_encounter_id AND e.shiny_phase_id = p.shiny_phase_id
            WHERE p.end_time IS NOT NULL AND {condition}
            ORDER BY datetime(p.end_time) DESC, p.end_time DESC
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
        key = (
            self._last_encounter_id,
            self._totals[None].count,
            tuple(phase_state),
            tuple(summary_state),
            tuple(games),
        )
        previous = self._last_results.get(("history", game))
        if key == self._history_keys.get(game) and previous is not None and "stale" not in previous:
            return previous

        now = time.time()
        totals = self._totals_for(game)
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
            "logged_encounters": totals.count,
            "first_encounter_time": (
                datetime.fromtimestamp(totals.first_timestamp, timezone.utc).isoformat() if totals.count else None
            ),
            "last_encounter_time": (
                datetime.fromtimestamp(totals.last_timestamp, timezone.utc).isoformat() if totals.count else None
            ),
            "hourly": self._hourly_history(totals),
            "dvs": self._dv_distribution(totals),
            "phases": self._phase_history(connection, now, game),
            "records": totals.records.to_dict(),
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
    def _hourly_history(totals: _EncounterTotals) -> dict:
        """Encounters per clock hour, from the first logged encounter (or the last
        `HISTORY_HOURLY_DAYS` days) up to the newest one."""
        if totals.count == 0:
            return {"start": None, "counts": [], "truncated": False}
        last_hour = int(totals.last_timestamp // 3600) * 3600
        first_hour = int(totals.first_timestamp // 3600) * 3600
        earliest_allowed = last_hour - (HISTORY_HOURLY_DAYS * 24 - 1) * 3600
        truncated = first_hour < earliest_allowed
        first_hour = max(first_hour, earliest_allowed)
        counts = [totals.hourly.get(hour, 0) for hour in range(first_hour, last_hour + 1, 3600)]
        return {
            "start": datetime.fromtimestamp(first_hour, timezone.utc).isoformat(),
            "counts": counts,
            "truncated": truncated,
        }

    @staticmethod
    def _dv_distribution(totals: _EncounterTotals) -> dict:
        return {
            "count": totals.count,
            "per_stat": dict(zip(("hp", "attack", "defense", "speed", "special"), [list(s) for s in totals.per_stat])),
            "dv_sum": list(totals.dv_sums),
            "dv_sum_expected": _DV_SUM_PROBABILITIES,
            "shiny_distance": list(totals.shiny_distance),
            "shiny_distance_expected": _SHINY_DISTANCE_PROBABILITIES,
            "hidden_power": [
                {"type": name, "count": count} for name, count in zip(HIDDEN_POWER_TYPES, totals.hidden_power)
            ],
        }

    def _phase_history(self, connection: sqlite3.Connection, now: float, game: str | None) -> dict:
        condition, parameters = self._game_filter(game, "p.game")
        game_column = "p.game" if self._has_game_column else "NULL"
        phases = []
        for phase_id, start_time, end_time, encounters, data, phase_game in connection.execute(
            f"""
            SELECT p.shiny_phase_id, p.start_time, p.end_time, p.encounters, e.data, {game_column}
            FROM shiny_phases p
            LEFT JOIN encounters e ON e.encounter_id = p.shiny_encounter_id AND e.shiny_phase_id = p.shiny_phase_id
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
            "length_distribution": _phase_length_distribution(finished),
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


def shiny_export_response(dashboard_data: "DashboardData", query) -> "web.Response":
    """The answer to `/dashboard_shiny_export?encounter=<id>[&built=1]`: a .pk1/.pk2 file to download."""
    from urllib.parse import quote

    from aiohttp import web

    try:
        encounter_id = int(query.get("encounter", ""))
    except ValueError:
        return web.json_response({"ok": False, "error": "Which encounter? (?encounter=<number>)"}, status=400)
    try:
        name, content = dashboard_data.shiny_export(encounter_id, built=query.get("built") == "1")
    except ShinyExportError as error:
        return web.json_response({"ok": False, "error": str(error)}, status=404)
    return web.Response(
        body=content,
        content_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
        },
    )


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


# The dashboard's pages and the addresses they are opened at (the menu links to these). The files
# are in modules/web/static/; their old addresses there (/static/dashboard-history.html) lead here.
DASHBOARD_PAGES = {
    "/dashboard": "dashboard.html",
    "/dashboard/history": "dashboard-history.html",
    "/dashboard/shinies": "dashboard-shinies.html",
    "/dashboard/fights": "dashboard-fights.html",
    "/dashboard/trainer": "dashboard-trainer.html",
    "/dashboard/guide": "dashboard-guide.html",
    "/dashboard/play": "dashboard-play.html",
    "/dashboard/profiles": "dashboard-profiles.html",
    "/dashboard/settings": "dashboard-settings.html",
    "/dashboard/about": "dashboard-about.html",
}


def add_dashboard_pages(routes, static_path: Path) -> None:
    """
    Serves each dashboard page at its own address (DASHBOARD_PAGES), and sends the page's file name
    under /static/ there, keeping the query (such as `?game=Yellow`). Add these before the
    `/static` folder itself, so they win over it.
    """
    from aiohttp import web

    def page(file: Path):
        async def handler(request: web.Request):
            # Always asked again, so an update of the bot is seen at once.
            return web.FileResponse(file, headers={"Cache-Control": "no-cache"})

        return handler

    def redirect(path: str):
        async def handler(request: web.Request):
            query = f"?{request.query_string}" if request.query_string else ""
            raise web.HTTPFound(location=f"{path}{query}")

        return handler

    for path, file_name in DASHBOARD_PAGES.items():
        routes.get(path)(page(static_path / file_name))
        routes.get(f"/static/{file_name}")(redirect(path))
