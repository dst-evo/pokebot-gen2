import importlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING

from modules.battle_state import EncounterType, BattleOutcome
from modules.console import console, format_hunt_status, print_stats, print_stats_gen2
from modules.context import context
from modules.files import save_pk1, save_pk2, save_pk3, make_string_safe_for_file_name
from modules.memory import get_game_state, GameState
from modules.modes import BattleAction
from modules.plugins import plugin_judge_encounter, plugin_logging_encounter
from modules.recovery import running_recovery
from modules.roms import ROMLanguage
from modules.runtime import get_sprites_path

if TYPE_CHECKING:
    from modules.map_gen2 import Gen2MapLocation
    from modules.pokemon import Pokemon
    from modules.stats import Encounter

# How often the bot prints one line about the hunt when `log_encounters_to_console` is off.
HUNT_STATUS_INTERVAL_IN_SECONDS = 30 * 60
_last_hunt_status: float | None = None


@dataclass
class EncounterInfo:
    pokemon: "Pokemon"
    encounter_time: "datetime"
    type: "EncounterType"
    value: "EncounterValue | None"
    map: "Gen2MapLocation | None"
    coordinates: tuple[int, int] | None
    bot_mode: str
    catch_filters_result: str | None
    battle_action: "BattleAction | None" = None
    battle_outcome: "BattleOutcome | None" = None
    gif_path: Path | None = None
    # Always `None`: the Gen 3 trading cards are gone. Kept so that older plugins still work.
    tcg_card_path: Path | None = None
    export_filename: str | None = None
    is_repeat: bool = False
    logged_encounter: "Encounter | None" = None
    # Set for a Pokémon that must not be lost or counted twice after a crash (see `modules/recovery.py`.)
    recovery_id: str | None = None

    @classmethod
    def create(cls, pokemon: "Pokemon", type: "EncounterType | None" = None) -> "EncounterInfo":
        repeat = is_repeat_encounter(pokemon)
        previous = context.stats.last_encounter if repeat else None
        # A stateful filter can change its answer. Preserve a pending match across restarts.
        prior_match = previous.matching_custom_catch_filters if previous else None
        if prior_match in ("0", False):
            prior_match = None
        catch_filters_result = prior_match or run_custom_catch_filters(pokemon) or None

        if context.rom.is_gen1:
            from modules.map_gen1 import get_current_map, get_player_coordinates
            from modules.pokemon_gen1 import get_gen1_encounter_type as get_gb_encounter_type
        else:
            from modules.map_gen2 import get_current_map, get_player_coordinates
            from modules.pokemon_gen2 import get_gen2_encounter_type as get_gb_encounter_type

        encounter_type = type if type is not None else get_gb_encounter_type()
        return cls(
            pokemon=pokemon,
            encounter_time=datetime.now(timezone.utc),
            type=encounter_type,
            value=judge_encounter(pokemon, catch_filters_result or False, encounter_type),
            is_repeat=repeat,
            logged_encounter=previous,
            map=get_current_map(),
            coordinates=get_player_coordinates(),
            bot_mode=context.bot_mode,
            catch_filters_result=catch_filters_result,
        )

    @property
    def is_shiny(self) -> bool:
        return self.pokemon.is_shiny

    @property
    def is_of_interest(self) -> bool:
        return self.value.is_of_interest


def run_custom_catch_filters(pokemon: "Pokemon") -> str | bool:
    if context.custom_catch_filters is None:
        if (context.profile.path / "customcatchfilters.py").is_file():
            module = importlib.import_module(".customcatchfilters", f"profiles.{context.profile.path.name}")
            context.custom_catch_filters = module.custom_catch_filters
        else:
            from profiles.customcatchfilters import custom_catch_filters

            context.custom_catch_filters = custom_catch_filters

    result = context.custom_catch_filters(pokemon) or plugin_judge_encounter(pokemon)
    if result is True:
        result = "Matched a custom catch filter"
    return result


def is_repeat_encounter(pokemon: "Pokemon") -> bool:
    # An encounter is a repeat if it is the same Pokémon as the previous encounter of this game. This also
    # covers the first encounter after a start: `last_encounter` is then loaded from the stats database, so
    # reloading a save state from a shiny encounter does not count that shiny twice.
    # (The whole database is not searched: in Gen 2 the personality value is only species, level and DVs,
    # so an earlier shiny with the same DVs would make a new shiny look like a repeat.)
    # If the bot has just been started or a save state has been loaded, the battle in it can also be one that the
    # stats already know the end of.
    recovery = running_recovery()
    return (
        context.stats.last_encounter is not None
        and (context.stats.last_encounter.outcome is None or (recovery is not None and recovery.may_replay_a_battle))
        and context.stats.last_encounter.pokemon.personality_value == pokemon.personality_value
    )


def _save_pokemon_file(pokemon: "Pokemon") -> str | None:
    if context.rom.is_gen1:
        # Gen 1 Pokémon are exported as they are in the Gen 1 game. PKHeX can import a .pk1
        # into a Gen 1 save, or convert it for a Crystal save.
        return save_pk1(pokemon)
    elif context.rom.is_gb:
        return save_pk2(pokemon)
    else:
        save_pk3(pokemon)


class EncounterValue(Enum):
    Shiny = auto()
    ShinyOnBlockList = auto()
    Roamer = auto()
    RoamerOnBlockList = auto()
    CustomFilterMatch = auto()
    RepeatEncounter = auto()
    Trash = auto()

    @property
    def is_of_interest(self):
        return self in (EncounterValue.Shiny, EncounterValue.CustomFilterMatch, EncounterValue.Roamer)


# Only enable revisions with observed roaming battles (wBattleType 5).
_ENGLISH_ROAMERS = {
    ("PM_CRYSTAL", 0): (243, 244),
    ("PM_CRYSTAL", 1): (243, 244),
    ("POKEMON_GLD", 0): (243, 244, 245),
    ("POKEMON_SLV", 0): (243, 244, 245),
}


def is_verified_roamer(pokemon: "Pokemon", encounter_type: EncounterType | None) -> bool:
    rom = context.rom
    if encounter_type is not EncounterType.Roamer or rom is None or rom.language != ROMLanguage.English:
        return False
    return pokemon.species_id in _ENGLISH_ROAMERS.get((rom.game_title, rom.revision), ())


def judge_encounter(
    pokemon: "Pokemon", filter_result: str | bool | None = None, encounter_type: EncounterType | None = None
) -> EncounterValue:
    """
    Checks whether an encountered Pokémon matches any of the criteria that makes it
    eligible for catching (is shiny, matches custom catch filter, ...)

    :param pokemon: The Pokémon that has been encountered.
    :param filter_result: A match or False if already evaluated. None evaluates it on demand.
    :return: The perceived 'value' of the encounter.
    """

    if pokemon.is_shiny or is_verified_roamer(pokemon, encounter_type):
        try:
            context.config.reload_file("catch_block")
        except Exception:
            console.print("[yellow]catch_block.yml could not be read again, keeping the last valid block list.[/]")
        block_list = context.config.catch_block.block_list
        if pokemon.species_name_for_stats in block_list or pokemon.species.name in block_list:
            return EncounterValue.ShinyOnBlockList if pokemon.is_shiny else EncounterValue.RoamerOnBlockList
        return EncounterValue.Shiny if pokemon.is_shiny else EncounterValue.Roamer

    if filter_result is None:
        filter_result = run_custom_catch_filters(pokemon)
    if filter_result:
        return EncounterValue.CustomFilterMatch

    return EncounterValue.Trash


def _print_hunt_status_if_due(encounter_info: EncounterInfo) -> None:
    global _last_hunt_status
    now = time.monotonic()
    if _last_hunt_status is not None and now - _last_hunt_status < HUNT_STATUS_INTERVAL_IN_SECONDS:
        return
    _last_hunt_status = now
    # No markup and no line breaks, so that it stays one line in a log file.
    status = format_hunt_status(context.stats.get_global_stats(), encounter_info, context.stats.encounter_rate)
    console.print(status, markup=False, highlight=False, soft_wrap=True)


def log_encounter(encounter_info: EncounterInfo) -> None:
    pokemon = encounter_info.pokemon

    # Avoid double-logging an encounter.
    if encounter_info.is_repeat:
        return

    context.stats.is_first_encounter = False

    log_entry = context.stats.log_encounter(encounter_info, finish_phase=True)
    try:
        if context.config.logging.log_encounters_to_console:
            if context.rom.is_gb:
                print_stats_gen2(context.stats.get_global_stats(), encounter_info)
            else:
                print_stats(context.stats.get_global_stats(), encounter_info)
        else:
            _print_hunt_status_if_due(encounter_info)
        plugin_logging_encounter(encounter_info)
    finally:
        if encounter_info.is_shiny:
            context.stats.reset_shiny_phase(log_entry)

    # Generate the bot message shown below the video
    if context.rom.is_gb:
        fun_facts = [
            *(["Shiny\xa0in\xa0Crystal!"] if context.rom.is_gen1 and pokemon.is_shiny else []),
            f"DVs:\xa0{pokemon.dvs.attack}/{pokemon.dvs.defense}/{pokemon.dvs.speed}/{pokemon.dvs.special}",
            f"Item:\xa0{pokemon.held_item.name if pokemon.held_item is not None else '-'}",
            f"Hidden\xa0Power:\xa0{pokemon.dvs.hidden_power_type}",
            f"Shiny\xa0distance:\xa0{pokemon.shiny_value}",
        ]
    else:
        fun_facts = [
            f"Nature:\xa0{pokemon.nature.name}",
            f"Ability:\xa0{pokemon.ability.name}",
            f"Item:\xa0{pokemon.held_item.name if pokemon.held_item is not None else '-'}",
            f"IV\xa0sum:\xa0{pokemon.ivs.sum()}",
            f"SV:\xa0{pokemon.shiny_value:,}",
        ]

    species_name = pokemon.species.name
    if pokemon.is_shiny:
        species_name = f"Shiny {species_name}"
    if not pokemon.species.name.startswith("Nidoran"):
        if pokemon.gender == "male":
            species_name += " ♂"
        elif pokemon.gender == "female":
            species_name += " ♀"
    if pokemon.species.name == "Unown":
        species_name += f" ({pokemon.unown_letter})"
    if pokemon.species.name == "Wurmple" and not context.rom.is_gb:
        fun_facts.append(f"Evo: {pokemon.wurmple_evolution.title()}")

    match encounter_info.battle_action:
        case BattleAction.Catch:
            message_action = ", catching..."
        case BattleAction.CustomAction:
            message_action = ", switched to manual mode so you can catch it."
        case BattleAction.Fight:
            message_action = ", FIGHT!"
        case BattleAction.RunAway:
            message_action = ", running away..."
        case _:
            message_action = "."

    context.message = f"{encounter_info.type.verb.title()} {species_name}{message_action}\n\n{' | '.join(fun_facts)}"


def handle_encounter(
    encounter_info: EncounterInfo,
    disable_auto_catch: bool = False,
    enable_auto_battle: bool = False,
    do_not_log_battle_action: bool = False,
    do_not_switch_to_manual: bool = False,
) -> BattleAction:
    pokemon = encounter_info.pokemon
    repeat_encounter = encounter_info.is_repeat

    alert = None
    match encounter_info.value:
        case EncounterValue.Shiny:
            if not repeat_encounter:
                console.print(f"[bold yellow]Shiny {pokemon.species.name} found![/]")
                alert = "Shiny found!", f"Found a ✨shiny {pokemon.species.name}✨! 🥳"
                if context.config.logging.save_pk2.shiny:
                    encounter_info.export_filename = _save_pokemon_file(pokemon)
            is_of_interest = True

        case EncounterValue.CustomFilterMatch:
            if not repeat_encounter:
                filter_result = encounter_info.catch_filters_result
                console.print(f"[pink green]Custom filter triggered for {pokemon.species.name}: '{filter_result}'[/]")
                alert = "Custom filter triggered!", f"Found a {pokemon.species.name} that matched one of your filters."
                if context.config.logging.save_pk2.custom:
                    encounter_info.export_filename = _save_pokemon_file(pokemon)
            is_of_interest = True

        case EncounterValue.Roamer:
            if not repeat_encounter:
                console.print(f"[pink yellow]Roaming {pokemon.species.name} found![/]")
                alert = "Roaming Pokémon found!", f"Encountered a roaming {pokemon.species.name}."
            is_of_interest = True

        case EncounterValue.ShinyOnBlockList:
            if not repeat_encounter:
                console.print(
                    f"[bold yellow]{pokemon.species.name} is on the catch block list, skipping encounter...[/]"
                )
                if context.config.logging.save_pk2.shiny:
                    encounter_info.export_filename = _save_pokemon_file(pokemon)
            is_of_interest = False

        case EncounterValue.RoamerOnBlockList:
            if not repeat_encounter:
                console.print(
                    f"[bold yellow]{pokemon.species.name} is on the catch block list, skipping encounter...[/]"
                )
            is_of_interest = False

        case EncounterValue.Trash | _:
            alert = None
            is_of_interest = False

    if (
        not repeat_encounter
        and encounter_info.type is EncounterType.Roamer
        and is_verified_roamer(pokemon, encounter_info.type)
        and not encounter_info.export_filename
        and context.config.logging.save_pk2.roamer
        and not context.stats.has_seen_roamer(pokemon.species_id)
    ):
        encounter_info.export_filename = _save_pokemon_file(pokemon)

    if alert is not None:
        alert_icon = (
            get_sprites_path()
            / "pokemon"
            / f"{'shiny' if pokemon.is_shiny else 'normal'}"
            / f"{make_string_safe_for_file_name(pokemon.species.name)}.png"
        )
        # Imported here: `modules.gui` loads libmgba and sounddevice, which the stats and dashboard
        # code (and their tests) should not need.
        from modules.gui.desktop_notification import desktop_notification

        desktop_notification(title=alert[0], message=alert[1], icon=alert_icon)

    battle_is_active = get_game_state() in (GameState.BATTLE, GameState.BATTLE_STARTING, GameState.BATTLE_ENDING)

    # battle.yml is read again first, so that a change of `auto_catch` on the dashboard's
    # Settings page counts without a restart.
    if is_of_interest and not repeat_encounter:
        try:
            context.config.reload_file("battle")
        except Exception:
            console.print("[yellow]battle.yml could not be read again, keeping the last valid settings.[/]")

    if is_of_interest:
        if not repeat_encounter and not context.testing:
            filename_suffix = (
                f"{encounter_info.value.name}_{make_string_safe_for_file_name(pokemon.species_name_for_stats)}"
            )
            if context.config.logging.create_save_state_for_shiny:
                context.emulator.create_save_state(suffix=filename_suffix)

        # Replaying an interrupted catch without its original controller is unsafe.
        if not repeat_encounter and context.config.battle.auto_catch and not disable_auto_catch and battle_is_active:
            encounter_info.battle_action = BattleAction.Catch
        else:
            if repeat_encounter:
                context.message = f"Restored {pokemon.species.name} encounter. Finish the battle in Manual."
            if not do_not_switch_to_manual:
                context.set_manual_mode(
                    notify=not repeat_encounter,
                    reason=f"{alert[0]} {alert[1]}" if alert is not None and not repeat_encounter else None,
                )
            encounter_info.battle_action = BattleAction.CustomAction
    elif encounter_info.value in (EncounterValue.ShinyOnBlockList, EncounterValue.RoamerOnBlockList):
        # Also when training: these are skipped, not fought.
        encounter_info.battle_action = BattleAction.RunAway
    elif encounter_info.pokemon.species.name in context.config.battle.avoided_pokemon:
        encounter_info.battle_action = BattleAction.RunAway
    elif enable_auto_battle:
        encounter_info.battle_action = BattleAction.Fight
    else:
        encounter_info.battle_action = BattleAction.RunAway

    if do_not_log_battle_action:
        encounter_info.battle_action = None

    # During battles the logging is done by `BattleListener` once the encounter is
    # actually visible (rather than at the start of the battle.)
    if not battle_is_active:
        log_encounter(encounter_info)

    return encounter_info.battle_action
