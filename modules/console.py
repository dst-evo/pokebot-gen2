from typing import TYPE_CHECKING

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.theme import Theme

if TYPE_CHECKING:
    from modules.encounter import EncounterInfo
    from modules.pokemon import Pokemon
    from modules.stats import EncounterSummary, EncounterTotals, GlobalStats, SpeciesRecord

theme = Theme(
    {
        "normal": "#a8a878",
        "fire": "#f08030",
        "water": "#6890f0",
        "electric": "#f8d030",
        "grass": "#78c850",
        "ice": "#98d8d8",
        "fighting": "#c03028",
        "poison": "#a040a0",
        "ground": "#e0c068",
        "flying": "#a890f0",
        "psychic": "#f85888",
        "bug": "#a8b820",
        "rock": "#b8a038",
        "ghost": "#705898",
        "dragon": "#7038f8",
        "dark": "#705848",
        "steel": "#b8b8d0",
        # This is the '???' type, but because we cannot just use that as a colour name,
        # it has been renamed. This is done by the `Type` class' `safe_name` property.
        "unknown": "#68a090",
    }
)


def iv_value(pokemon: "Pokemon", iv_stat: str):
    iv = pokemon.ivs[iv_stat]
    result = f"[{iv_colour(iv)}]{iv}[/]"
    if iv_stat != "hp" and pokemon.nature.modifiers[iv_stat] > 1:
        result += "[default]↑[/]"
    elif iv_stat != "hp" and pokemon.nature.modifiers[iv_stat] < 1:
        result += "[default]↓[/]"
    return result


def iv_colour(value: "SpeciesRecord | int | None") -> str:
    if value is None:
        return "grey"
    elif int(value) == 31:
        return "yellow"
    elif int(value) == 0:
        return "purple"
    elif int(value) >= 26:
        return "green"
    elif int(value) <= 5:
        return "red"
    else:
        return "white"


def iv_sum_colour(value: "SpeciesRecord | int | None") -> str:
    if value is None:
        return "grey"
    elif int(value) == 186:
        return "yellow"
    elif int(value) == 0:
        return "purple"
    elif int(value) >= 140:
        return "green"
    elif int(value) <= 50:
        return "red"
    else:
        return "white"


def sv_colour(value: "SpeciesRecord | int | None") -> str:
    if value is None:
        return "grey"
    elif int(value) <= 7:
        return "yellow"
    elif int(value) >= 65528:
        return "purple"
    else:
        return "red"


def format_shiny_average(encounter_summary: "EncounterSummary | EncounterTotals") -> str:
    if encounter_summary.shiny_encounters > 0:
        return f"1/{int(encounter_summary.total_encounters / encounter_summary.shiny_encounters):,}"
    else:
        return "N/A"


def number(value) -> str:
    return f"{int(value):,}" if value is not None else "-"


def percentage(value, total) -> str:
    return f"{100*value/total:0.2f}%" if value is not None and total is not None and total > 0 else "-"


def print_stats(stats: "GlobalStats", encounter: "EncounterInfo") -> None:
    pokemon = encounter.pokemon
    type_colour = pokemon.species.types[0].safe_name.lower()
    if pokemon.gender is not None and not pokemon.species.name.startswith("Nidoran"):
        gender_code = "♂" if pokemon.gender == "male" else "♀"
        gender_label = "[cyan]Male ♂[/]" if pokemon.gender == "male" else "[pink]Female ♀[/]"
    else:
        gender_code = ""
        gender_label = "-"
    rich_name = f"[{type_colour}][bold]{pokemon.species_name_for_stats}{gender_code}[/bold][/{type_colour}]"

    # General Information table
    pokemon_table = Table(show_header=False, border_style="#888888")
    pokemon_table.add_column("Key", justify="right", width=12)
    pokemon_table.add_column("Value", justify="left", width=15)

    pokemon_table.add_row("[bold]PID[/]", f"{pokemon.personality_value:08X}")
    pokemon_table.add_row("[bold]Level[/]", str(pokemon.level))
    pokemon_table.add_row("[bold]Gender[/]", gender_label)
    pokemon_table.add_row("[bold]Item[/]", "-" if pokemon.held_item is None else pokemon.held_item.name)
    pokemon_table.add_row("[bold]Nature[/]", pokemon.nature.name)
    pokemon_table.add_row("[bold]Ability[/]", pokemon.ability.name)
    pokemon_table.add_row(
        "[bold]Hidden Power[/]",
        f"[{pokemon.hidden_power_type.name.lower()}]{pokemon.hidden_power_type.name} ({pokemon.hidden_power_damage})[/]",
    )
    pokemon_table.add_row("[bold]Shiny Value[/]", f"[{sv_colour(pokemon.shiny_value)}]{pokemon.shiny_value:,}[/]")
    if pokemon.species.name == "Wurmple":
        pokemon_table.add_row("[bold]Evolution[/]", pokemon.wurmple_evolution.title())

    # IVs table
    iv_table = Table(title="IVs", border_style="#888888")
    iv_table.add_column("HP", justify="center", style=iv_colour(pokemon.ivs.hp), width=5)
    iv_table.add_column("ATK", justify="center", style=iv_colour(pokemon.ivs.attack), width=5)
    iv_table.add_column("DEF", justify="center", style=iv_colour(pokemon.ivs.defence), width=5)
    iv_table.add_column("SPATK", justify="center", style=iv_colour(pokemon.ivs.special_attack), width=5)
    iv_table.add_column("SPDEF", justify="center", style=iv_colour(pokemon.ivs.special_defence), width=5)
    iv_table.add_column("SPD", justify="center", style=iv_colour(pokemon.ivs.speed), width=5)
    iv_table.add_column("Total", justify="right", style=iv_sum_colour(pokemon.ivs.sum()), width=5)

    iv_table.add_row(
        iv_value(pokemon, "hp"),
        iv_value(pokemon, "attack"),
        iv_value(pokemon, "defence"),
        iv_value(pokemon, "special_attack"),
        iv_value(pokemon, "special_defence"),
        iv_value(pokemon, "speed"),
        f"[bold {iv_sum_colour(pokemon.ivs.sum())}]{pokemon.ivs.sum()}[/]",
    )

    # Moves
    move_list = []
    for learned_move in pokemon.moves:
        if learned_move is not None:
            move = learned_move.move
            move_list.append(f"[{move.type.safe_name.lower()}]{move.name}[/]")
    move_list = f"\n[bold]Moves:[/] {', '.join(move_list)}"

    # EV Yield
    ev_yields = []
    for stat in ("hp", "attack", "defence", "speed", "special_attack", "special_defence"):
        if pokemon.species.ev_yield[stat] > 0:
            stat_name = "HP" if stat == "hp" else stat.replace("_", " ").title()
            ev_yields.append(f"{pokemon.species.ev_yield[stat]} {stat_name}")
    ev_yields = f"[bold]EV Yield:[/] {', '.join(ev_yields)}"

    # Statistics table
    stats_table = Table(title="Statistics", border_style="#888888")
    stats_table.add_column("", justify="left", width=10)
    stats_table.add_column("Phase IV Records", justify="center", width=10)
    stats_table.add_column("Phase SV Records", justify="center", width=15)
    stats_table.add_column("Phase Encounters", justify="right", width=10)
    stats_table.add_column("Phase %", justify="right", width=10)
    stats_table.add_column("Shiny Encounters", justify="right", width=10)
    stats_table.add_column("Total Encounters", justify="right", width=10)
    stats_table.add_column("Shiny Average", justify="right", width=10)

    encounter_summaries: list["EncounterSummary"] = list(
        filter(lambda e: e.phase_encounters > 0, stats.encounter_summaries.values())
    )
    encounter_summaries.sort(key=lambda e: e.species_name)
    for summary in encounter_summaries:
        stats_table.add_row(
            summary.species_name,
            f"[red]{number(summary.phase_lowest_iv_sum)}[/] / [green]{number(summary.phase_highest_iv_sum)}",
            f"[green]{number(summary.phase_lowest_sv)}[/] / [{sv_colour(summary.phase_highest_sv)}]{number(summary.phase_highest_sv)}",
            f"{number(summary.phase_encounters)}",
            f"{percentage(summary.phase_encounters, stats.totals.phase_encounters)}",
            f"{number(summary.shiny_encounters)}",
            f"{number(summary.total_encounters)}",
            format_shiny_average(summary),
        )
    stats_table.add_row(
        "[bold yellow]Total",
        f"[red]{number(stats.totals.phase_lowest_iv_sum)}[/] / [green]{number(stats.totals.phase_highest_iv_sum)}",
        f"[green]{number(stats.totals.phase_lowest_sv)}[/] / [{sv_colour(stats.totals.phase_highest_sv)}]{number(stats.totals.phase_highest_sv)}",
        f"[bold yellow]{number(stats.totals.phase_encounters)}",
        "[bold yellow]100%",
        f"[bold yellow]{number(stats.totals.shiny_encounters)}",
        f"[bold yellow]{number(stats.totals.total_encounters)}",
        format_shiny_average(stats.totals),
    )

    grid = Table.grid(expand=True)
    grid.add_column()
    grid.add_column()
    grid.add_row(pokemon_table, Group(iv_table, move_list, ev_yields))

    map_name = encounter.map.pretty_name if encounter.map is not None else pokemon.location_met
    console.print(
        Panel.fit(
            Group(grid, "\n", stats_table),
            border_style=type_colour,
            title=f"{rich_name} [default]{encounter.type.verb} at [bold]{map_name}[/bold][/default]",
        )
    )


def dv_colour(value: int | None) -> str:
    if value is None:
        return "grey"
    elif value == 15:
        return "yellow"
    elif value == 0:
        return "purple"
    elif value >= 12:
        return "green"
    elif value <= 3:
        return "red"
    else:
        return "white"


def shiny_distance_colour(value: "SpeciesRecord | int | None") -> str:
    if value is None:
        return "grey"
    elif int(value) == 0:
        return "yellow"
    elif int(value) <= 3:
        return "green"
    else:
        return "white"


def print_stats_gen2(stats: "GlobalStats", encounter: "EncounterInfo") -> None:
    """
    Gen 2 version of `print_stats()`: DVs instead of IVs, no nature/ability/EVs, and
    'shiny distance' (0 = shiny) instead of the Gen 3 shiny value.
    """
    pokemon = encounter.pokemon
    type_colour = pokemon.species.types[0].safe_name.lower()
    if pokemon.gender is not None and not pokemon.species.name.startswith("Nidoran"):
        gender_code = "♂" if pokemon.gender == "male" else "♀"
        gender_label = "[cyan]Male ♂[/]" if pokemon.gender == "male" else "[pink]Female ♀[/]"
    else:
        gender_code = ""
        gender_label = "-"
    rich_name = f"[{type_colour}][bold]{pokemon.species_name_for_stats}{gender_code}[/bold][/{type_colour}]"

    pokemon_table = Table(show_header=False, border_style="#888888")
    pokemon_table.add_column("Key", justify="right", width=14)
    pokemon_table.add_column("Value", justify="left", width=15)
    pokemon_table.add_row("[bold]Level[/]", str(pokemon.level))
    pokemon_table.add_row("[bold]Gender[/]", gender_label)
    pokemon_table.add_row("[bold]Item[/]", "-" if pokemon.held_item is None else pokemon.held_item.name)
    pokemon_table.add_row(
        "[bold]Hidden Power[/]",
        f"[{pokemon.dvs.hidden_power_type.lower()}]{pokemon.dvs.hidden_power_type} ({pokemon.dvs.hidden_power_damage})[/]",
    )
    pokemon_table.add_row(
        "[bold]Shiny distance[/]",
        f"[{shiny_distance_colour(pokemon.shiny_value)}]{pokemon.shiny_value}[/]",
    )

    dv_table = Table(title="DVs", border_style="#888888")
    for label, value in (
        ("HP", pokemon.dvs.hp),
        ("ATK", pokemon.dvs.attack),
        ("DEF", pokemon.dvs.defense),
        ("SPD", pokemon.dvs.speed),
        ("SPC", pokemon.dvs.special),
    ):
        dv_table.add_column(label, justify="center", style=dv_colour(value), width=5)
    dv_table.add_column("Total", justify="right", width=5)
    dv_table.add_row(
        *(
            f"[{dv_colour(value)}]{value}[/]"
            for value in (
                pokemon.dvs.hp,
                pokemon.dvs.attack,
                pokemon.dvs.defense,
                pokemon.dvs.speed,
                pokemon.dvs.special,
            )
        ),
        f"[bold]{pokemon.dvs.sum}[/]",
    )

    move_list = f"\n[bold]Moves:[/] {', '.join(pokemon.move_names)}"

    stats_table = Table(title="Statistics", border_style="#888888")
    stats_table.add_column("", justify="left", width=10)
    stats_table.add_column("Phase Shiny Distance", justify="center", width=10)
    stats_table.add_column("Phase Encounters", justify="right", width=10)
    stats_table.add_column("Phase %", justify="right", width=10)
    stats_table.add_column("Shiny Encounters", justify="right", width=10)
    stats_table.add_column("Total Encounters", justify="right", width=10)
    stats_table.add_column("Shiny Average", justify="right", width=10)

    encounter_summaries: list["EncounterSummary"] = list(
        filter(lambda e: e.phase_encounters > 0, stats.encounter_summaries.values())
    )
    encounter_summaries.sort(key=lambda e: e.species_name)
    for summary in encounter_summaries:
        stats_table.add_row(
            summary.species_name,
            f"[{shiny_distance_colour(summary.phase_lowest_sv)}]{number(summary.phase_lowest_sv)}[/]",
            f"{number(summary.phase_encounters)}",
            f"{percentage(summary.phase_encounters, stats.totals.phase_encounters)}",
            f"{number(summary.shiny_encounters)}",
            f"{number(summary.total_encounters)}",
            format_shiny_average(summary),
        )
    stats_table.add_row(
        "[bold yellow]Total",
        f"[{shiny_distance_colour(stats.totals.phase_lowest_sv)}]{number(stats.totals.phase_lowest_sv)}[/]",
        f"[bold yellow]{number(stats.totals.phase_encounters)}",
        "[bold yellow]100%",
        f"[bold yellow]{number(stats.totals.shiny_encounters)}",
        f"[bold yellow]{number(stats.totals.total_encounters)}",
        format_shiny_average(stats.totals),
    )

    grid = Table.grid(expand=True)
    grid.add_column()
    grid.add_column()
    grid.add_row(pokemon_table, Group(dv_table, move_list))

    map_name = encounter.map.pretty_name if encounter.map is not None else "?"
    console.print(
        Panel.fit(
            Group(grid, "\n", stats_table),
            border_style=type_colour,
            title=f"{rich_name} [default]{encounter.type.verb} at [bold]{map_name}[/bold][/default]",
        )
    )


def format_hunt_status(stats: "GlobalStats", encounter: "EncounterInfo", encounters_per_hour: int) -> str:
    """One line on how the hunt is going, for when not every encounter is printed."""
    phase = stats.current_shiny_phase
    map_name = encounter.map.pretty_name if encounter.map is not None else "?"
    # The rate is only known from the second encounter on.
    rate = f", {encounters_per_hour:,} per hour" if encounters_per_hour > 0 else ""
    return (
        f"{encounter.bot_mode} at {map_name}: {phase.encounters if phase is not None else 0:,} encounters this phase, "
        f"{stats.totals.total_encounters:,} in total, {stats.totals.shiny_encounters:,} shiny{rate}"
    )


console = Console(theme=theme)


def print_if_possible(message: str) -> None:
    """
    For messages while something important goes on that must not be cut short, e.g. because the terminal is gone.
    Rich ends the program if nobody reads its output any more.
    """
    try:
        console.print(message)
    except (OSError, ValueError, SystemExit):
        pass
