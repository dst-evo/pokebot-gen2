import argparse
import json
import sqlite3
from contextlib import closing
import sys
from datetime import datetime
from rich.progress import Progress
from pathlib import Path
from typing import Never
from zipfile import ZipFile, ZIP_DEFLATED

sys.path.append(str(Path(__file__).parent.parent))

from modules.console import console
from modules.battle_state import BattleOutcome
from modules.game import set_rom
from modules.modes import get_bot_mode_names
from modules.profiles import ProfileRomMissing, load_profile_by_name
from modules.runtime import get_base_path
from modules.stats import Encounter
from modules.stats_paths import stats_database_path
from modules.web.dashboard import DashboardData, _generation_of
from modules.version import pokebot_name, pokebot_version


def fail(error_message: str, exit_code: int = 1, extra_content: str | None = None) -> Never:
    console.file = console.stderr
    console.print(f"[white on red]{error_message}[/]")
    if extra_content is not None:
        console.line()
        console.print(extra_content)
    sys.exit(exit_code)


def selection(args) -> tuple[str, list]:
    where_clause = []
    where_parameters = []

    if args.map is not None:
        # Game Boy maps are stored by name (as the dashboard shows them); compared case-insensitively.
        map_where_clause = []
        for map_name in args.map:
            map_where_clause.append("UPPER(map) = ?")
            where_parameters.append(map_name.upper())

        if len(map_where_clause) > 0:
            where_clause.append(f"({' OR '.join(map_where_clause)})")

    def normalise_bot_mode_name(name: str) -> str:
        return name.replace(" ", "").replace("(", "").replace(")", "").replace("-", "").lower()

    available_bot_modes = dict()
    for bot_mode_name in get_bot_mode_names():
        key = normalise_bot_mode_name(bot_mode_name)
        available_bot_modes[key] = bot_mode_name

    if args.bot_mode is not None:
        bot_mode_where_clause = []

        for bot_mode in args.bot_mode:
            key = normalise_bot_mode_name(bot_mode)
            if key not in available_bot_modes:
                fail(
                    f"Bot mode `{bot_mode}` does not exist.",
                    extra_content="Available bot modes are:\n\n"
                    + "\n".join(f" * {name}" for name in get_bot_mode_names()),
                )
            else:
                bot_mode_where_clause.append(f"bot_mode = ?")
                where_parameters.append(available_bot_modes[key])

        if len(bot_mode_where_clause) > 0:
            where_clause.append(f"({' OR '.join(bot_mode_where_clause)})")

    if args.outcome:
        where_clause.append("outcome IN (" + ", ".join("?" for _ in args.outcome) + ")")
        where_parameters.extend(BattleOutcome[name].value for name in args.outcome)

    for value, operator in ((args.from_date, ">="), (args.to_date, "<=")):
        if value is None:
            continue
        if value.isdecimal():
            where_clause.append(f"encounter_id {operator} ?")
            where_parameters.append(int(value))
        else:
            try:
                boundary = datetime.fromisoformat(value)
            except ValueError:
                fail(f"Expected an encounter ID or ISO date, got `{value}`.")
            if operator == "<=" and value == boundary.date().isoformat():
                # A date without a time includes the whole last day, even fractional seconds.
                where_clause.append("julianday(encounter_time) < julianday(?, '+1 day')")
            else:
                where_clause.append(f"julianday(encounter_time) {operator} julianday(?)")
            where_parameters.append(boundary.isoformat())

    custom = "matching_custom_catch_filters IS NOT NULL AND matching_custom_catch_filters NOT IN ('', '0')"
    # Older rows recorded the encounter type without setting the boolean flag.
    roamer = "(is_roamer = 1 OR type = 'roamer')"
    filters = {
        "shiny": "is_shiny = 1",
        "roamer": roamer,
        "custom_catch_filter": custom,
        "of_interest": f"(is_shiny = 1 OR {roamer} OR ({custom}))",
    }
    if args.filter in filters:
        where_clause.append(filters[args.filter])
    return " AND ".join(where_clause) or "1", where_parameters


def export(connection: sqlite3.Connection, args, profile_directory: Path, stats_file: Path) -> None:
    clause, parameters = selection(args)
    game = "game" if any(row[1] == "game" for row in connection.execute("PRAGMA table_info(encounters)")) else "NULL"
    rows = connection.execute(
        f"""SELECT encounter_id, species_id, personality_value, shiny_phase_id, is_shiny, is_roamer,
                   matching_custom_catch_filters, encounter_time, map, coordinates, bot_mode, type, outcome, data, {game}
            FROM encounters WHERE {clause} ORDER BY encounter_id DESC""",
        parameters,
    )
    if args.format in ("json", "jsonlines"):
        if args.format == "json":
            print("[", end="")
        for index, row in enumerate(rows):
            if args.format == "json" and index:
                print(",", end="")
            print(json.dumps(Encounter.from_row_data(row).to_dict()), end="\n" if args.format == "jsonlines" else "")
        if args.format == "json":
            print("]")
        return

    dashboard = DashboardData(stats_file, args.profile)
    files = dashboard.exported_files(connection) if args.format == "pk" else None
    export_file = profile_directory / f"stats_export_{datetime.now():%Y-%m-%d_%H-%M-%S-%f}.zip"
    with Progress() as progress, ZipFile(export_file, "x", compression=ZIP_DEFLATED) as archive:
        task = progress.add_task("Writing Pokémon to ZIP file...", total=None)
        for row in rows:
            entry = Encounter.from_row_data(row)
            if len(entry.data) != 48:
                raise ValueError(f"Encounter {entry.encounter_id} has no Game Boy party record.")
            extension = "pk1" if _generation_of(row[14]) == 1 else "pk2"
            saved = files.lookup(entry.encounter_id, entry.pokemon, extension) if files else None
            if saved:
                name, content = saved.name, saved.read_bytes()
            else:
                name, content = dashboard.build_pk2(entry.pokemon, row[14])
            archive.writestr(f"{entry.encounter_id} - {name}", content)
            progress.update(task, advance=1)
    console.print(f"[green]Export written to [bold]{export_file}[/bold][/green]")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=f"{pokebot_name} {pokebot_version} Stats Exporter")
    parser.add_argument(
        "--format",
        action="store",
        dest="format",
        choices={"json", "jsonlines", "pk", "pk2"},
        default="json",
        help="Use pk for original .pk1/.pk2 files when available, or pk2 to rebuild all Game Boy records as .pk2.",
    )
    parser.add_argument(
        "--from",
        action="store",
        dest="from_date",
        help="Include encounters starting at this ISO date, timestamp or encounter ID (inclusive).",
    )
    parser.add_argument(
        "--to",
        action="store",
        dest="to_date",
        help="Include encounters through this timestamp or ID. A date like 2025-03-01 includes the full UTC day.",
    )
    parser.add_argument(
        "--map",
        action="append",
        dest="map",
        help="Only export encounters from a particular map, by the name the dashboard shows (case is ignored). This can be used multiple times.",
    )
    parser.add_argument(
        "--bot-mode",
        action="append",
        dest="bot_mode",
        help="Only export encounters generated by a particular bot mode. This can be used multiple times. (In order to specify a bot mode containing spaces, either wrap it in quotes or simply omit the spaces.)",
    )
    parser.add_argument(
        "--outcome",
        action="append",
        dest="outcome",
        choices=[outcome.name for outcome in BattleOutcome],
        help="Only export encounters with a particular outcome. This can be used multiple times.",
    )
    parser.add_argument(
        "--filter",
        action="store",
        dest="filter",
        choices={"shiny", "custom_catch_filter", "roamer", "of_interest", "all"},
        default="of_interest",
        help="Only export encounters that match a particular type. The default (`of_interest`) will filter all shinies, roamers, and custom catch filter matches.",
    )
    parser.add_argument(
        action="store",
        dest="profile",
        help="Name of the profile from which to extract the stats. This profile must have had at least one encounter.",
    )
    args = parser.parse_args()

    profile_directory = get_base_path() / "profiles" / args.profile
    if not profile_directory.exists() or not profile_directory.is_dir():
        fail(f"Profile `{args.profile}` does not exist.")

    try:
        stats_file = stats_database_path(profile_directory)
    except RuntimeError as error:
        fail(str(error))
    if not stats_file.exists() or not stats_file.is_file():
        fail(
            f"Profile `{args.profile}` does not contain a `stats.db` file. Maybe it hasn't experienced any encounters yet? Or maybe it's a very old profile that has not been converted to the new format? (Just try running the profile and generating one encounter.)",
        )

    try:
        profile = load_profile_by_name(args.profile)
    except ProfileRomMissing as error:
        fail(str(error))
    set_rom(profile.rom)

    # Exporting must not initialize or migrate the user's statistics database.
    with closing(sqlite3.connect(stats_file.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        export(connection, args, profile_directory, stats_file)
