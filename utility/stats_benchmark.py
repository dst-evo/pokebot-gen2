"""
Measures how long the bot waits for its stats database, and how much it writes to the disk, with
different SQLite settings. It only works on databases it makes itself, in a new temporary folder that
is removed at the end. No profile is opened.

Point `--directory` at the disk to measure, such as the Raspberry Pi's SD card, and stop the bot first:

    python utility/stats_benchmark.py --directory . --writes 300

Each write is one encounter and then its outcome, as in the Spin mode.
"""

import argparse
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.battle_state import BattleOutcome, EncounterType
from modules.context import context
from modules.encounter import EncounterInfo, EncounterValue
from modules.pokemon_gen2 import PokemonGen2
from modules.stats import StatsDatabase

FIRST_ENCOUNTER = datetime(2026, 1, 1, tzinfo=timezone.utc)
SPECIES = (16, 19, 21, 41, 60, 74, 129, 161, 163, 165, 167, 187, 194)
READER = """
import sqlite3, sys, time
while True:
    connection = sqlite3.connect(sys.argv[1], uri=True, timeout=2)
    try:
        for start in range(0, 200000, 5000):
            connection.execute("SELECT * FROM encounters WHERE encounter_id > ? LIMIT 5000", (start,)).fetchall()
    except sqlite3.OperationalError:
        pass
    connection.close()
    time.sleep(0.5)
"""

SCHEMAS: dict[str, tuple[str, ...]] = {
    "current": (),
    "integer key": ("rebuild",),
    "personality index": ("CREATE INDEX benchmark_personality ON encounters (personality_value)",),
    "game index": ("CREATE INDEX benchmark_game ON encounters (game, encounter_id)",),
    "species index": ("CREATE INDEX benchmark_species ON encounters (game, species_id)",),
    "no roamer index": ("DROP INDEX encounters_roamers",),
}


@dataclass(frozen=True)
class Result:
    name: str
    milliseconds: list[float]
    kilobytes_per_encounter: float | None
    megabytes: float
    largest_wal_kilobytes: float

    def __str__(self) -> str:
        cuts = statistics.quantiles(self.milliseconds, n=100)
        written = "?" if self.kilobytes_per_encounter is None else f"{self.kilobytes_per_encounter:.0f}"
        return (
            f"{self.name:<32} {cuts[49]:8.2f} {cuts[94]:8.2f} {cuts[98]:8.2f} {max(self.milliseconds):8.2f} "
            f"{written:>8} {self.megabytes:8.1f} {self.largest_wal_kilobytes:8.0f}"
        )


def random_pokemon(generator: random.Random) -> PokemonGen2:
    data = bytearray(48)
    data[0x00] = generator.choice(SPECIES)
    data[0x15:0x17] = generator.randbytes(2)
    data[0x1F] = generator.randint(2, 20)
    return PokemonGen2.from_party_struct(bytes(data))


def open_database(directory: Path) -> StatsDatabase:
    rom = SimpleNamespace(game_code="BYT", short_game_name="Crystal")
    return StatsDatabase(SimpleNamespace(path=directory, rom=rom))


def make_reference_database(directory: Path, encounters: int) -> Path:
    """A database with one open phase and `encounters` rows, inserted directly to save time."""
    generator = random.Random(1)
    directory.mkdir()
    database = open_database(directory)
    log_encounter(database, generator, FIRST_ENCOUNTER)

    def rows():
        for number in range(2, encounters + 1):
            pokemon = random_pokemon(generator)
            moment = str(FIRST_ENCOUNTER + timedelta(seconds=12 * number, microseconds=generator.randrange(10**6)))
            place = ("ROUTE_29", "12:7", "Spin", "land", BattleOutcome.RanAway.value, pokemon.data, "Crystal")
            yield number, pokemon.species_id, pokemon.personality_value, moment, *place

    connection = database._connection
    connection.executemany(
        "INSERT INTO encounters (encounter_id, species_id, personality_value, shiny_phase_id, encounter_time, map, "
        "coordinates, bot_mode, type, outcome, data, game) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows(),
    )
    connection.commit()
    connection.close()
    return directory / "stats.db"


def rebuild_with_integer_key(connection: sqlite3.Connection) -> None:
    (table,) = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'encounters'").fetchone()
    indexes = connection.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'encounters' AND type = 'index' AND sql IS NOT NULL"
    ).fetchall()
    connection.execute("ALTER TABLE encounters RENAME TO encounters_old")
    connection.execute(table.replace("encounter_id INT UNSIGNED PRIMARY KEY", "encounter_id INTEGER PRIMARY KEY"))
    connection.execute("INSERT INTO encounters SELECT * FROM encounters_old ORDER BY encounter_id")
    connection.execute("DROP TABLE encounters_old")
    for (sql,) in indexes:
        connection.execute(sql)


def log_encounter(database: StatsDatabase, generator: random.Random, moment: datetime) -> None:
    pokemon = random_pokemon(generator)
    while pokemon.is_shiny:
        pokemon = random_pokemon(generator)
    info = EncounterInfo(
        pokemon=pokemon,
        encounter_time=moment,
        type=EncounterType.Land,
        value=EncounterValue.Trash,
        map=SimpleNamespace(name="ROUTE_29"),
        coordinates=(12, 7),
        bot_mode="Spin",
        catch_filters_result=None,
    )
    database.log_encounter(info, finish_phase=True)
    database.log_end_of_battle(BattleOutcome.RanAway, info)


def bytes_written() -> int | None:
    """What this process handed to the disk so far (Linux only), without the file system's own overhead."""
    try:
        lines = Path("/proc/self/io").read_text().splitlines()
    except OSError:
        return None
    return int(next(line for line in lines if line.startswith("write_bytes")).split()[1])


def measure(name: str, source: Path, directory: Path, journal: str, schema: str, writes: int, reader: bool) -> Result:
    directory.mkdir()
    path = Path(shutil.copy(source, directory / "stats.db"))
    database = open_database(directory)
    with closing(sqlite3.connect(path)) as connection:
        for statement in SCHEMAS[schema]:
            rebuild_with_integer_key(connection) if statement == "rebuild" else connection.execute(statement)
        connection.commit()
        # Every copy, so that the schemas are compared in the same condition.
        connection.execute("VACUUM")
    connection = database._connection
    connection.execute(f"PRAGMA journal_mode={journal}").fetchone()
    connection.execute("PRAGMA synchronous=FULL")

    process = None
    if reader:
        process = subprocess.Popen([sys.executable, "-c", READER, f"{path.as_uri()}?mode=ro"])
        time.sleep(0.5)
    generator = random.Random(2)
    durations = []
    wal_sizes = [0]
    before = bytes_written()
    try:
        for number in range(writes):
            start = time.perf_counter()
            log_encounter(database, generator, FIRST_ENCOUNTER + timedelta(days=100, seconds=12 * number))
            durations.append((time.perf_counter() - start) * 1000)
            wal = Path(f"{path}-wal")
            wal_sizes.append(wal.stat().st_size if wal.exists() else 0)
    finally:
        if process is not None:
            process.terminate()
            process.wait()
        connection.close()
    after = bytes_written()
    with closing(sqlite3.connect(path)) as check:
        if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError(f"{name}: SQLite's integrity check failed.")
    written = None if before is None or after is None else (after - before) / 1024 / writes
    return Result(name, durations, written, path.stat().st_size / 1024 / 1024, max(wal_sizes) / 1024)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--directory", type=Path, default=Path("."), help="A folder on the disk to measure.")
    parser.add_argument("--encounters", type=int, default=200_000, help="Rows in the database beforehand.")
    parser.add_argument("--writes", type=int, default=300, help="Encounters to log for each setting.")
    parser.add_argument("--reader", action="store_true", help="Let a second process read the whole log meanwhile.")
    args = parser.parse_args()
    if args.writes < 2 or args.encounters < 1:
        parser.error("--writes must be at least 2 and --encounters at least 1.")

    context.config.logging = context.config.logging.model_copy(
        update={"log_encounters": True, "shared_stats_database": ""}
    )
    cases: list[tuple[str, str]] = [(journal, "current") for journal in ("delete", "truncate", "persist", "wal")]
    cases += [("delete", schema) for schema in SCHEMAS if schema != "current"]
    print(f"SQLite {sqlite3.sqlite_version}, {args.encounters} encounters stored, {args.writes} logged per line")
    print(
        f"{'':<32} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8} {'max ms':>8} {'KB each':>8} {'MB file':>8} {'KB WAL':>8}"
    )
    with tempfile.TemporaryDirectory(dir=args.directory, prefix="stats-benchmark-") as temporary:
        root = Path(temporary).resolve()
        source = make_reference_database(root / "source", args.encounters)
        for number, (journal, schema) in enumerate(cases):
            directory = root / str(number)
            print(
                measure(f"{journal}, {schema}", source, directory, journal, schema, args.writes, args.reader),
                flush=True,
            )
            shutil.rmtree(directory)


if __name__ == "__main__":
    main()
