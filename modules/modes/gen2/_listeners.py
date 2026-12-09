"""
Bot listeners for Gen 2 (Crystal).

For now this only contains the battle listener, which detects wild encounters, checks
them for shininess (via DVs) and runs away from anything that should not be kept.
"""

import csv
import time
from typing import Generator

from modules.console import console
from modules.clock_gen2 import get_game_time, get_time_of_day, set_time_of_day
from modules.context import context
from modules.memory import GameState
from modules.modes._interface import BotListener, BotMode, FrameInfo
from modules.pokemon_gen2 import BATTLE_TYPES, BATTLE_TYPE_FORCE_SHINY, PokemonGen2, get_battle_type, get_wild_opponent
from ._util import get_battle_menu_cursor, get_battle_mode, press_and_wait, screen_contains_text, wait_frames

BATTLE_MODE_WILD = 1
BATTLE_MODE_TRAINER = 2


class Gen2EncounterLog:
    """
    Very small stand-in for the Gen 3 stats database: counts encounters for this session and
    appends every wild encounter to `profiles/<profile>/gen2_encounters.csv`.
    """

    fields = [
        "timestamp",
        "species_id",
        "species",
        "level",
        "gender",
        "shiny",
        "dv_hp",
        "dv_attack",
        "dv_defense",
        "dv_speed",
        "dv_special",
        "shiny_distance",
        "held_item",
        "battle_type",
        "map_group",
        "map_number",
    ]

    def __init__(self):
        self.total_encounters = 0
        self.shiny_encounters = 0
        self.species_counts: dict[str, int] = {}
        self._path = context.profile.path / "gen2_encounters.csv" if context.profile is not None else None

    def log(self, pokemon: PokemonGen2, battle_type: int) -> None:
        from modules.memory import read_symbol

        self.total_encounters += 1
        if pokemon.is_shiny:
            self.shiny_encounters += 1
        self.species_counts[pokemon.species_name_for_stats] = (
            self.species_counts.get(pokemon.species_name_for_stats, 0) + 1
        )

        if self._path is None:
            return
        write_header = not self._path.exists()
        with open(self._path, "a", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=self.fields)
            if write_header:
                writer.writeheader()
            writer.writerow(
                {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "species_id": pokemon.species,
                    "species": pokemon.species_name_for_stats,
                    "level": pokemon.level,
                    "gender": pokemon.gender or "",
                    "shiny": int(pokemon.is_shiny),
                    "dv_hp": pokemon.dvs.hp,
                    "dv_attack": pokemon.dvs.attack,
                    "dv_defense": pokemon.dvs.defense,
                    "dv_speed": pokemon.dvs.speed,
                    "dv_special": pokemon.dvs.special,
                    "shiny_distance": pokemon.dvs.shiny_distance,
                    "held_item": pokemon.held_item,
                    "battle_type": BATTLE_TYPES.get(battle_type, str(battle_type)),
                    "map_group": read_symbol("wMapGroup", size=1)[0],
                    "map_number": read_symbol("wMapNumber", size=1)[0],
                }
            )


class Gen2BattleListener(BotListener):
    def __init__(self):
        self._in_battle = False
        self._handled_start_of_battle = False
        if not hasattr(context, "gen2_encounter_log") or context.gen2_encounter_log is None:
            context.gen2_encounter_log = Gen2EncounterLog()

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        battle_mode = get_battle_mode()

        if not self._in_battle and battle_mode != 0:
            self._in_battle = True
            self._handled_start_of_battle = False

        elif self._in_battle and battle_mode == 0:
            self._in_battle = False
            self._handled_start_of_battle = False

        # The opponent's data (`wEnemyMon`) is generated before the battle intro. Once the
        # 'Wild X appeared!' text (or, failing that, the battle menu) is on screen, it is
        # definitely complete. In case of a shiny, the sparkle animation has played by then.
        elif (
            self._in_battle
            and not self._handled_start_of_battle
            and (screen_contains_text("appeared!", from_row=12) or get_battle_menu_cursor() is not None)
        ):
            self._handled_start_of_battle = True
            if battle_mode == BATTLE_MODE_WILD:
                self._handle_wild_encounter()
            elif context.bot_mode != "Manual":
                context.message = "A trainer battle started, which the Gen 2 bot cannot handle yet."
                console.print("[yellow]Trainer battle detected, switching to manual mode.[/]")
                context.set_manual_mode()

    def _handle_wild_encounter(self) -> None:
        opponent = get_wild_opponent()
        battle_type = get_battle_type()
        encounter_log: Gen2EncounterLog = context.gen2_encounter_log
        encounter_log.log(opponent, battle_type)

        shiny_marker = "[bold yellow]✨ SHINY ✨[/] " if opponent.is_shiny else ""
        console.print(
            f"{shiny_marker}Encounter #{encounter_log.total_encounters}: [cyan]{opponent}[/] | "
            f"DVs: {opponent.dvs} | {encounter_log.shiny_encounters} shiny so far"
        )

        if opponent.is_shiny:
            if battle_type == BATTLE_TYPE_FORCE_SHINY:
                console.print("[yellow]This is a guaranteed shiny (e.g. the Red Gyarados).[/]")
            context.message = f"Shiny {opponent.species_name_for_stats} found! ({opponent.dvs})"
            if context.bot_mode != "Manual":
                context.emulator.create_save_state("shiny")
                context.set_manual_mode()
            return

        if context.bot_mode != "Manual":
            context.controller_stack.append(run_away_from_wild_battle())


class Gen2ClockListener(BotListener):
    """
    Applies the `gen2_time_of_day` setting from `clock.yml` once the player is in the overworld,
    and again whenever the setting changes.

    Bot listeners are recreated when the emulator is reset, so this also runs after every soft
    reset. With a stopped clock that changes nothing, because the game reads the same time.
    """

    # The game reads the RTC on its own schedule, so the result is checked a little later.
    FRAMES_UNTIL_CHECK = 120
    MAX_ATTEMPTS = 3

    def __init__(self):
        self._applied_setting: str | None = None
        self._frames_until_check: int | None = None
        self._attempts = 0

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        setting = context.config.clock.gen2_time_of_day
        if frame.game_state != GameState.OVERWORLD:
            return

        if setting != self._applied_setting:
            set_time_of_day(setting)
            self._applied_setting = setting
            self._attempts = 1
            self._frames_until_check = self.FRAMES_UNTIL_CHECK if setting != "real" else None
            return

        if self._frames_until_check is None:
            return
        self._frames_until_check -= 1
        if self._frames_until_check > 0:
            return

        hours, minutes = get_game_time()
        if get_time_of_day(hours) == setting:
            self._frames_until_check = None
            console.print(f"[cyan]Clock stopped at {hours:02d}:{minutes:02d} ({setting}).[/]")
        elif self._attempts < self.MAX_ATTEMPTS:
            # mGBA's RTC and the game's clock can be off by a bit; adjust from the new reading.
            set_time_of_day(setting)
            self._attempts += 1
            self._frames_until_check = self.FRAMES_UNTIL_CHECK
        else:
            self._frames_until_check = None
            console.print(f"[yellow]Could not move the clock to the {setting}, it shows {hours:02d}:{minutes:02d}.[/]")


def run_away_from_wild_battle() -> Generator:
    """
    Selects RUN in the battle menu until the battle is over. Text boxes ('Wild X appeared!',
    'Got away safely!', 'Can't escape!') are confirmed by pressing B.
    """
    context.emulator.reset_held_buttons()
    while get_battle_mode() != 0:
        cursor = get_battle_menu_cursor()
        if cursor is None:
            yield from press_and_wait("B", 1)
        elif cursor == "RUN":
            yield from press_and_wait("A", 4)
        elif cursor in ("FIGHT", "PKMN"):
            yield from press_and_wait("Down", 2)
        else:
            yield from press_and_wait("Right", 2)
    yield from wait_frames(1)
