import os
import sqlite3
import tempfile
import threading
import time
from collections import deque
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Callable, Iterable, Iterator, Optional

from modules.battle_state import BattleOutcome, EncounterType
from modules.console import console
from modules.context import context
from modules.fishing import FishingAttempt, FishingResult
from modules.items import Item, get_item_by_index
from modules.stats_trainer_log import TRAINER_LOG_TABLES, TrainerLog, is_layout_outdated, rebuild_trainer_log
from modules.pokemon import Pokemon, get_species_by_index, Species, get_unown_letter_by_index, get_unown_index_by_letter
from modules.recovery_files import COUNTED_CATCH_KEY
from modules.shutdown import FatalError, is_stop_requested
from modules.stats_time import as_utc, from_database, with_stored_times

if TYPE_CHECKING:
    from modules.encounter import EncounterInfo
    from modules.profiles import Profile
    from modules.recovery_files import OpenEncounter


current_schema_version = 7

# How many seconds to wait for another program that is writing to the database.
LOCK_TIMEOUT = 30
LOCK_TIMEOUT_PER_TRY = 1

# Older versions recorded a roamer's type without populating `is_roamer`. SQLite only uses the index
# below for queries that contain exactly this condition, so it can't have a `?` for the type.
_IS_ROAMER = f"(is_roamer = 1 OR type = '{EncounterType.Roamer.value}')"

# How long a web request waits while the bot (or another one) is committing to the database.
READ_TIMEOUT_IN_SECONDS = 5


def pokemon_from_stored_data(data: bytes) -> "Pokemon":
    """
    Restores a Pokémon from the `data` column of the encounters table. Gen 2 Pokémon are
    stored as 48-byte party structs, Gen 3 Pokémon as 80/100 bytes, so the length tells
    them apart.
    """
    if len(data) == 48:
        from modules.pokemon_gen2 import PokemonGen2

        return PokemonGen2.from_party_struct(data)
    return Pokemon(data)


# Shinies of these types are the player's right away. Every other one has to be caught.
_OBTAINED_WITHOUT_BATTLE = (EncounterType.Gift.value, EncounterType.Hatched.value, EncounterType.Egg.value)


def _summary_key(pokemon: "Pokemon") -> int:
    """
    The key of a Pokémon's entry in the encounter summaries. Unown have one entry per letter,
    keyed `20100 + letter index`; every other species is keyed by its species index.
    """
    if pokemon.species.name == "Unown":
        return 20100 + get_unown_index_by_letter(pokemon.unown_letter)
    else:
        return pokemon.species.index


class StatsDatabaseSchemaTooNew(Exception):
    pass


class BaseData:
    key: str
    value: str | None


@dataclass
class SpeciesRecord:
    value: int
    species: "Species"
    species_form: str | None = None

    @classmethod
    def from_row_values(cls, value, species_id) -> "SpeciesRecord | None":
        if not species_id:
            return None
        elif species_id >= 20100 and species_id < 20200:
            return cls(value, get_species_by_index(201), get_unown_letter_by_index(species_id - 20100))
        else:
            return cls(value, get_species_by_index(species_id))

    @classmethod
    def create(cls, value, pokemon: "Pokemon") -> "SpeciesRecord":
        if pokemon.species.name == "Unown":
            return cls(value, pokemon.species, pokemon.unown_letter)
        else:
            return cls(value, pokemon.species)

    def __int__(self):
        return self.value

    def __eq__(self, value):
        return self.value == value if isinstance(value, (int, float)) else NotImplemented

    def __ne__(self, value):
        return self.value != value if isinstance(value, (int, float)) else NotImplemented

    def __gt__(self, value):
        return self.value > value if isinstance(value, (int, float)) else NotImplemented

    def __ge__(self, value):
        return self.value >= value if isinstance(value, (int, float)) else NotImplemented

    def __lt__(self, value):
        return self.value < value if isinstance(value, (int, float)) else NotImplemented

    def __le__(self, value):
        return self.value <= value if isinstance(value, (int, float)) else NotImplemented

    def __iadd__(self, value):
        if isinstance(value, int):
            self.value += value
            return self
        else:
            return NotImplemented

    def is_same_species(self, pokemon: "Pokemon") -> bool:
        return pokemon.species.index == self.species.index and (
            pokemon.species.name != "Unown" or pokemon.unown_letter == self.species_form
        )

    def copy(self) -> "SpeciesRecord":
        return SpeciesRecord(self.value, self.species, self.species_form)

    @property
    def species_id_for_database(self) -> int:
        if self.species.name == "Unown" and self.species_form is not None:
            return 20100 + get_unown_index_by_letter(self.species_form)
        else:
            return self.species.index

    @property
    def species_name(self) -> str:
        if self.species.name == "Unown" and self.species_form is not None:
            return f"{self.species.name} ({self.species_form})"
        else:
            return self.species.name

    def to_dict(self) -> dict:
        return {
            "value": self.value,
            "species_name": self.species_name,
        }


@dataclass
class Encounter:
    encounter_id: int | None
    shiny_phase_id: int
    matching_custom_catch_filters: str | None
    encounter_time: datetime
    map: str | None
    coordinates: str | None
    bot_mode: str
    type: EncounterType | None
    outcome: BattleOutcome | None
    pokemon: "Pokemon"

    @classmethod
    def from_row_data(cls, row: list | tuple) -> "Encounter":
        return Encounter(
            encounter_id=row[0],
            shiny_phase_id=row[3],
            matching_custom_catch_filters=None if row[6] in ("0", "", 0) else row[6],
            encounter_time=from_database(row[7]),
            map=row[8],
            coordinates=row[9],
            bot_mode=row[10],
            type=EncounterType(row[11]) if row[11] else None,
            outcome=BattleOutcome(row[12]) if row[12] else None,
            pokemon=pokemon_from_stored_data(row[13]),
        )

    @property
    def species_id(self) -> int:
        return self.pokemon.species.index

    @property
    def species_name(self) -> str:
        return self.pokemon.species_name_for_stats

    @property
    def is_shiny(self) -> bool:
        return self.pokemon.is_shiny

    @property
    def iv_sum(self) -> int:
        return self.pokemon.ivs.sum()

    @property
    def shiny_value(self) -> int:
        return self.pokemon.shiny_value

    @property
    def data(self) -> bytes:
        return self.pokemon.data

    def to_dict(self) -> dict:
        return {
            "encounter_id": self.encounter_id,
            "shiny_phase_id": self.shiny_phase_id,
            "matching_custom_catch_filters": self.matching_custom_catch_filters,
            "encounter_time": self.encounter_time.isoformat(),
            "map": self.map,
            "coordinates": self.coordinates,
            "bot_mode": self.bot_mode,
            "type": self.type.value if self.type else None,
            "outcome": self.outcome.name if self.outcome is not None else None,
            "pokemon": self.pokemon.to_dict(),
        }


@dataclass
class ShinyPhase:
    shiny_phase_id: int
    start_time: datetime
    end_time: datetime | None = None
    shiny_encounter: Encounter | None = None
    encounters: int = 0
    anti_shiny_encounters: int = 0
    highest_iv_sum: SpeciesRecord | None = None
    lowest_iv_sum: SpeciesRecord | None = None
    highest_sv: SpeciesRecord | None = None
    lowest_sv: SpeciesRecord | None = None
    longest_streak: SpeciesRecord | None = None
    current_streak: SpeciesRecord | None = None
    fishing_attempts: int = 0
    successful_fishing_attempts: int = 0
    longest_unsuccessful_fishing_streak: int = 0
    current_unsuccessful_fishing_streak: int = 0
    pokenav_calls: int = 0

    snapshot_total_encounters: int | None = None
    snapshot_total_shiny_encounters: int | None = None
    snapshot_species_encounters: int | None = None
    snapshot_species_shiny_encounters: int | None = None

    @classmethod
    def from_row_data(cls, row: list | tuple, shiny_encounter: Encounter | None) -> "ShinyPhase":
        return ShinyPhase(
            row[0],
            from_database(row[1]),
            from_database(row[2]) if row[2] is not None else None,
            shiny_encounter,
            row[4],
            row[5],
            SpeciesRecord.from_row_values(row[6], row[7]),
            SpeciesRecord.from_row_values(row[8], row[9]),
            SpeciesRecord.from_row_values(row[10], row[11]),
            SpeciesRecord.from_row_values(row[12], row[13]),
            SpeciesRecord.from_row_values(row[14], row[15]),
            SpeciesRecord.from_row_values(row[16], row[17]),
            row[18],
            row[19],
            row[20],
            row[21],
            row[22],
            row[23],
            row[24],
            row[25],
            row[26],
        )

    @classmethod
    def create(cls, shiny_phase_id: int, start_time: datetime) -> "ShinyPhase":
        return cls(shiny_phase_id=shiny_phase_id, start_time=start_time)

    def update(self, encounter: Encounter):
        self.encounters += 1

        if self.highest_iv_sum is None or self.highest_iv_sum < encounter.iv_sum:
            self.highest_iv_sum = SpeciesRecord.create(encounter.iv_sum, encounter.pokemon)

        if self.lowest_iv_sum is None or self.lowest_iv_sum > encounter.iv_sum:
            self.lowest_iv_sum = SpeciesRecord.create(encounter.iv_sum, encounter.pokemon)

        if not encounter.is_shiny:
            if self.highest_sv is None or self.highest_sv < encounter.shiny_value:
                self.highest_sv = SpeciesRecord.create(encounter.shiny_value, encounter.pokemon)

            if self.lowest_sv is None or self.lowest_sv > encounter.shiny_value:
                self.lowest_sv = SpeciesRecord.create(encounter.shiny_value, encounter.pokemon)

        if encounter.pokemon.is_anti_shiny:
            self.anti_shiny_encounters += 1

        if self.current_streak is None or not self.current_streak.is_same_species(encounter.pokemon):
            self.current_streak = SpeciesRecord.create(1, encounter.pokemon)
        else:
            self.current_streak += 1

        if self.longest_streak is None or self.current_streak.value > self.longest_streak.value:
            self.longest_streak = self.current_streak.copy()

    def update_fishing_attempt(self, attempt: FishingAttempt):
        self.fishing_attempts += 1
        if attempt.result is not FishingResult.Encounter:
            self.current_unsuccessful_fishing_streak += 1
            if self.current_unsuccessful_fishing_streak > self.longest_unsuccessful_fishing_streak:
                self.longest_unsuccessful_fishing_streak = self.current_unsuccessful_fishing_streak
        else:
            self.successful_fishing_attempts += 1
            self.current_unsuccessful_fishing_streak = 0

    def update_snapshot(self, encounter_summaries: dict[int, "EncounterSummary"]):
        self.snapshot_total_encounters = 0
        self.snapshot_total_shiny_encounters = 0
        for species_id in encounter_summaries:
            encounter_summary = encounter_summaries[species_id]
            self.snapshot_total_encounters += encounter_summary.total_encounters
            self.snapshot_total_shiny_encounters += encounter_summary.shiny_encounters
            if encounter_summaries[species_id].is_same_species(self.shiny_encounter.pokemon):
                self.snapshot_species_encounters = encounter_summary.total_encounters
                self.snapshot_species_shiny_encounters = encounter_summary.shiny_encounters

    def to_dict(self) -> dict:
        return {
            "phase": {
                "shiny_phase_id": self.shiny_phase_id,
                "start_time": self.start_time.isoformat(),
                "end_time": self.end_time.isoformat() if self.end_time is not None else None,
                "encounters": self.encounters,
                "anti_shiny_encounters": self.anti_shiny_encounters,
                "highest_iv_sum": self.highest_iv_sum.to_dict() if self.highest_iv_sum is not None else None,
                "lowest_iv_sum": self.lowest_iv_sum.to_dict() if self.lowest_iv_sum is not None else None,
                "highest_sv": self.highest_sv.to_dict() if self.highest_sv is not None else None,
                "lowest_sv": self.lowest_sv.to_dict() if self.lowest_sv is not None else None,
                "longest_streak": self.longest_streak.to_dict() if self.longest_streak is not None else None,
                "current_streak": self.current_streak.to_dict() if self.current_streak is not None else None,
                "fishing_attempts": self.fishing_attempts,
                "successful_fishing_attempts": self.successful_fishing_attempts,
                "longest_unsuccessful_fishing_streak": self.longest_unsuccessful_fishing_streak,
                "current_unsuccessful_fishing_streak": self.current_unsuccessful_fishing_streak,
                "pokenav_calls": self.pokenav_calls,
            },
            "snapshot": {
                "total_encounters": self.snapshot_total_encounters,
                "total_shiny_encounters": self.snapshot_total_shiny_encounters,
                "species_encounters": self.snapshot_species_encounters,
                "species_shiny_encounters": self.snapshot_species_shiny_encounters,
            },
            "shiny_encounter": self.shiny_encounter.to_dict() if self.shiny_encounter is not None else None,
        }


@dataclass
class EncounterSummary:
    species: "Species"
    species_form: str | None
    total_encounters: int
    shiny_encounters: int
    catches: int
    total_highest_iv_sum: int
    total_lowest_iv_sum: int
    total_highest_sv: int
    total_lowest_sv: int
    phase_encounters: int
    phase_highest_iv_sum: int | None
    phase_lowest_iv_sum: int | None
    phase_highest_sv: int | None
    phase_lowest_sv: int | None
    last_encounter_time: datetime

    @classmethod
    def create(cls, encounter: Encounter) -> "EncounterSummary":
        """A species' first encounter. `update()` counts it, so that it follows the same rules as any later one."""
        summary = cls(
            species=encounter.pokemon.species,
            species_form=encounter.pokemon.unown_letter if encounter.pokemon.species.name == "Unown" else None,
            total_encounters=0,
            shiny_encounters=0,
            catches=0,
            total_highest_iv_sum=encounter.iv_sum,
            total_lowest_iv_sum=encounter.iv_sum,
            total_highest_sv=encounter.shiny_value,
            total_lowest_sv=encounter.shiny_value,
            phase_encounters=0,
            phase_highest_iv_sum=None,
            phase_lowest_iv_sum=None,
            phase_highest_sv=None,
            phase_lowest_sv=None,
            last_encounter_time=encounter.encounter_time,
        )
        summary.update(encounter)
        return summary

    def update(self, encounter: Encounter):
        """
        Counts an encounter. The shiny that ends a phase belongs to that phase (its encounters and IV
        records), but not to the phase's SV records: those show how close a non-shiny came.
        """
        self.total_encounters += 1
        self.last_encounter_time = encounter.encounter_time

        if self.total_highest_iv_sum < encounter.iv_sum:
            self.total_highest_iv_sum = encounter.iv_sum

        if self.total_lowest_iv_sum > encounter.iv_sum:
            self.total_lowest_iv_sum = encounter.iv_sum

        if self.total_highest_sv < encounter.shiny_value:
            self.total_highest_sv = encounter.shiny_value

        if self.total_lowest_sv > encounter.shiny_value:
            self.total_lowest_sv = encounter.shiny_value

        self.phase_encounters += 1

        if self.phase_highest_iv_sum is None or self.phase_highest_iv_sum < encounter.iv_sum:
            self.phase_highest_iv_sum = encounter.iv_sum

        if self.phase_lowest_iv_sum is None or self.phase_lowest_iv_sum > encounter.iv_sum:
            self.phase_lowest_iv_sum = encounter.iv_sum

        if not encounter.is_shiny:
            if self.phase_highest_sv is None or self.phase_highest_sv < encounter.shiny_value:
                self.phase_highest_sv = encounter.shiny_value

            if self.phase_lowest_sv is None or self.phase_lowest_sv > encounter.shiny_value:
                self.phase_lowest_sv = encounter.shiny_value
        else:
            self.shiny_encounters += 1

    def update_outcome(self, outcome: BattleOutcome) -> None:
        if outcome is BattleOutcome.Caught:
            self.catches += 1

    def is_same_species(self, pokemon: "Pokemon") -> bool:
        return pokemon.species.index == self.species.index and (
            pokemon.species.name != "Unown" or pokemon.unown_letter == self.species_form
        )

    @property
    def species_id_for_database(self) -> int:
        if self.species.name == "Unown" and self.species_form is not None:
            return 20100 + get_unown_index_by_letter(self.species_form)
        else:
            return self.species.index

    @property
    def species_name(self) -> str:
        if self.species.name == "Unown" and self.species_form is not None:
            return f"{self.species.name} ({self.species_form})"
        else:
            return self.species.name

    def to_dict(self) -> dict:
        return {
            "species_id": self.species.index,
            "species_name": self.species_name,
            "total_encounters": self.total_encounters,
            "shiny_encounters": self.shiny_encounters,
            "catches": self.catches,
            "total_highest_iv_sum": self.total_highest_iv_sum,
            "total_lowest_iv_sum": self.total_lowest_iv_sum,
            "total_highest_sv": self.total_highest_sv,
            "total_lowest_sv": self.total_lowest_sv,
            "phase_encounters": self.phase_encounters,
            "phase_highest_iv_sum": self.phase_highest_iv_sum,
            "phase_lowest_iv_sum": self.phase_lowest_iv_sum,
            "phase_highest_sv": self.phase_highest_sv,
            "phase_lowest_sv": self.phase_lowest_sv,
            "last_encounter_time": self.last_encounter_time.isoformat(),
        }


@dataclass
class EncounterTotals:
    total_encounters: int = 0
    shiny_encounters: int = 0
    catches: int = 0
    total_highest_iv_sum: SpeciesRecord | None = None
    total_lowest_iv_sum: SpeciesRecord | None = None
    total_highest_sv: SpeciesRecord | None = None
    total_lowest_sv: SpeciesRecord | None = None
    phase_encounters: int = 0
    phase_highest_iv_sum: SpeciesRecord | None = None
    phase_lowest_iv_sum: SpeciesRecord | None = None
    phase_highest_sv: SpeciesRecord | None = None
    phase_lowest_sv: SpeciesRecord | None = None

    @classmethod
    def from_summaries(cls, encounter_summaries: dict[int, "EncounterSummary"]) -> "EncounterTotals":
        totals = cls()
        for species_id in encounter_summaries:
            encounter_summary = encounter_summaries[species_id]

            totals.total_encounters += encounter_summary.total_encounters
            totals.shiny_encounters += encounter_summary.shiny_encounters
            totals.catches += encounter_summary.catches
            totals.phase_encounters += encounter_summary.phase_encounters

            values_to_total = [
                ("total_highest_iv_sum", max),
                ("total_lowest_iv_sum", min),
                ("total_highest_sv", max),
                ("total_lowest_sv", min),
                ("phase_highest_iv_sum", max),
                ("phase_lowest_iv_sum", min),
                ("phase_highest_sv", max),
                ("phase_lowest_sv", min),
            ]
            for property_name, comparison in values_to_total:
                total_value = getattr(totals, property_name)
                summary_value = getattr(encounter_summary, property_name)
                if (total_value is None and summary_value is not None) or (
                    total_value is not None
                    and summary_value is not None
                    and comparison(total_value, summary_value) != total_value
                ):
                    setattr(
                        totals,
                        property_name,
                        SpeciesRecord(summary_value, encounter_summary.species, encounter_summary.species_form),
                    )

        return totals

    def to_dict(self) -> dict:
        return {
            "total_encounters": self.total_encounters,
            "shiny_encounters": self.shiny_encounters,
            "catches": self.catches,
            "total_highest_iv_sum": self.total_highest_iv_sum.to_dict() if self.total_highest_iv_sum else None,
            "total_lowest_iv_sum": self.total_lowest_iv_sum.to_dict() if self.total_lowest_iv_sum else None,
            "total_highest_sv": self.total_highest_sv.to_dict() if self.total_highest_sv else None,
            "total_lowest_sv": self.total_lowest_sv.to_dict() if self.total_lowest_sv else None,
            "phase_encounters": self.phase_encounters,
            "phase_highest_iv_sum": self.phase_highest_iv_sum.to_dict() if self.phase_highest_iv_sum else None,
            "phase_lowest_iv_sum": self.phase_lowest_iv_sum.to_dict() if self.phase_lowest_iv_sum else None,
            "phase_highest_sv": self.phase_highest_sv.to_dict() if self.phase_highest_sv else None,
            "phase_lowest_sv": self.phase_lowest_sv.to_dict() if self.phase_lowest_sv else None,
        }


@dataclass
class PickupItem:
    item: "Item"
    times_picked_up: int = 0


@dataclass
class GlobalStats:
    encounter_summaries: dict[int, EncounterSummary]
    pickup_items: dict[int, PickupItem]
    current_shiny_phase: ShinyPhase | None
    longest_shiny_phase: ShinyPhase | None
    shortest_shiny_phase: ShinyPhase | None

    @cached_property
    def totals(self) -> EncounterTotals:
        return EncounterTotals.from_summaries(self.encounter_summaries)

    def species(self, pokemon: Pokemon) -> EncounterSummary:
        if pokemon.species.name == "Unown":
            species_index = 20100 + get_unown_index_by_letter(pokemon.unown_letter)
        else:
            species_index = pokemon.species.index

        if species_index in self.encounter_summaries:
            return self.encounter_summaries[species_index]
        else:
            return EncounterSummary(
                species=pokemon.species,
                species_form=pokemon.unown_letter if pokemon.species.name == "Unown" else None,
                total_encounters=0,
                shiny_encounters=0,
                catches=0,
                total_highest_iv_sum=0,
                total_lowest_iv_sum=0,
                total_highest_sv=0,
                total_lowest_sv=0,
                phase_encounters=0,
                phase_highest_iv_sum=0,
                phase_lowest_iv_sum=0,
                phase_highest_sv=0,
                phase_lowest_sv=0,
                last_encounter_time=datetime.now(timezone.utc),
            )

    def to_dict(self):
        phase = (
            ShinyPhase(0, datetime.now(timezone.utc)) if self.current_shiny_phase is None else self.current_shiny_phase
        )

        longest_shiny_phase = phase if self.longest_shiny_phase is None else self.longest_shiny_phase
        shortest_shiny_phase = phase if self.shortest_shiny_phase is None else self.shortest_shiny_phase

        return {
            "pokemon": {summary.species_name: summary.to_dict() for summary in self.encounter_summaries.values()},
            "totals": self.totals.to_dict(),
            "current_phase": {
                "start_time": phase.start_time.isoformat(),
                "encounters": phase.encounters,
                "anti_shiny_encounters": phase.anti_shiny_encounters,
                "highest_iv_sum": phase.highest_iv_sum.to_dict() if phase.highest_iv_sum is not None else None,
                "lowest_iv_sum": phase.lowest_iv_sum.to_dict() if phase.lowest_iv_sum is not None else None,
                "highest_sv": phase.highest_sv.to_dict() if phase.highest_sv is not None else None,
                "lowest_sv": phase.lowest_sv.to_dict() if phase.lowest_sv is not None else None,
                "longest_streak": phase.longest_streak.to_dict() if phase.longest_streak is not None else None,
                "current_streak": phase.current_streak.to_dict() if phase.current_streak is not None else None,
                "fishing_attempts": phase.fishing_attempts,
                "successful_fishing_attempts": phase.successful_fishing_attempts,
                "longest_unsuccessful_fishing_streak": phase.longest_unsuccessful_fishing_streak,
                "current_unsuccessful_fishing_streak": phase.current_unsuccessful_fishing_streak,
                "pokenav_calls": phase.pokenav_calls,
            },
            "longest_phase": {
                "value": longest_shiny_phase.encounters,
                "species_name": (
                    longest_shiny_phase.shiny_encounter.species_name
                    if longest_shiny_phase.shiny_encounter is not None
                    else None
                ),
            },
            "shortest_phase": {
                "value": shortest_shiny_phase.encounters,
                "species_name": (
                    shortest_shiny_phase.shiny_encounter.species_name
                    if shortest_shiny_phase.shiny_encounter is not None
                    else None
                ),
            },
            "pickup_items": {entry.item.name: entry.times_picked_up for entry in self.pickup_items.values()},
        }


# Game codes (see `modules/roms.py`) to the names stored in the `game` columns.
GAME_NAMES_BY_CODE = {"BYT": "Crystal", "AAU": "Gold", "AAX": "Silver", "APS": "Yellow", "APA": "Red", "APE": "Blue"}


def get_game_name_for_stats(game_code: str, fallback: str = "") -> str:
    return GAME_NAMES_BY_CODE.get(game_code, fallback)


def _get_profile_game(profile: "Profile") -> str:
    rom = getattr(profile, "rom", None) or context.rom
    if rom is None:
        return ""
    return get_game_name_for_stats(rom.game_code, rom.short_game_name)


def get_stats_database_path(profile: "Profile") -> Path:
    """
    :return: The `stats.db` this profile writes to: its own, or the one of the profile named in
             `logging.yml`'s `shared_stats_database` (e.g. a Yellow profile sharing Crystal's.)
    """
    from modules.stats_paths import stats_database_path

    return stats_database_path(profile.path, getattr(context.config.logging, "shared_stats_database", "") or "")


def _get_database_owner_game(database_path: Path, profile: "Profile") -> str:
    """
    :return: The game of the profile that a stats database belongs to. Encounters and shiny phases
             that were recorded before the database knew about games are assigned to it.
    """
    own_game = _get_profile_game(profile)
    owner_path = database_path.parent
    if owner_path == profile.path:
        return own_game
    try:
        from modules.config import load_config_file
        from modules.config.schemas_v1 import ProfileMetadata

        metadata = load_config_file(owner_path / ProfileMetadata.filename, ProfileMetadata, strict=True)
        return get_game_name_for_stats(metadata.rom.game_code, own_game)
    except Exception:
        return own_game


class StatsDatabase:
    def __init__(self, profile: "Profile"):
        self.encounter_rate: int = 0
        self.encounter_rate_at_1x: float = 0.0
        self.is_first_encounter: bool = True

        # The `game` column tells encounters and shiny phases of different games apart when
        # several profiles (e.g. Crystal and Yellow) share one database.
        self.game: str = _get_profile_game(profile)
        self.profile_name: str = profile.path.name
        self.database_path = get_stats_database_path(profile)
        self.is_shared = self.database_path.parent != profile.path
        self._profile_name = profile.path.name

        # Another bot can be writing to the same database, so wait for it rather than failing.
        #
        # This keeps SQLite's default rollback journal on purpose. A write-ahead log needs about a
        # quarter of the disk syncs, but SQLite deletes its `-wal` and `-shm` files when the bot stops,
        # and a dashboard that may only read this folder then cannot open the database any more.
        # `utility/stats_benchmark.py` compares the two.
        self._connection = sqlite3.connect(self.database_path, check_same_thread=False, timeout=LOCK_TIMEOUT)
        # This cursor is only for writes (see `_execute_write()`.) Read queries must use
        # `self._connection.execute()`, which creates a new cursor each time, because they
        # can come from other threads (such as the HTTP server.) Sharing a cursor between
        # threads is unsafe: one thread's `execute()` can finalise the statement that
        # another thread is still iterating over, which crashes the interpreter.
        self._cursor = self._connection.cursor()
        self._lock = threading.Lock()

        db_schema_version = self._get_schema_version()
        if db_schema_version < current_schema_version:
            try:
                migrated_from_version = self._update_schema(
                    db_schema_version, _get_database_owner_game(self.database_path, profile)
                )
            except BaseException:
                self._connection.close()
                raise
            if migrated_from_version == 0 and (profile.path / "stats").is_dir():
                self._migrate_old_stats(profile)
                self._migrate_phase_species()
                self._commit()
        elif db_schema_version > current_schema_version:
            # Close it, so the file isn't kept open (on Windows, it couldn't be moved or deleted.)
            self._connection.close()
            raise StatsDatabaseSchemaTooNew(
                f"The profile's stats database schema has version {db_schema_version}, but this version of the bot only supports version {current_schema_version}. Cannot load stats."
            )

        if is_layout_outdated(self._connection):
            try:
                self._repair_trainer_log()
            except BaseException:
                self._connection.close()
                raise
        self._update_indexes()

        self._data_version = self._get_data_version()
        self.last_encounter: Encounter | None = self._get_last_encounter()
        self.last_fishing_attempt: Optional[FishingAttempt] = None
        self.last_shiny_species_phase_encounters: int | None = None

        self.current_shiny_phase: ShinyPhase | None = self._get_current_shiny_phase()
        self._shortest_shiny_phase: ShinyPhase | None = self._get_shortest_shiny_phase()
        self._longest_shiny_phase: ShinyPhase | None = self._get_longest_shiny_phase()
        self._next_encounter_id: int = self._get_next_encounter_id()
        self._encounter_summaries: dict[int, EncounterSummary] = self._get_encounter_summaries()
        self._pickup_items: dict[int, PickupItem] = self._get_pickup_items()
        self._base_data: dict[str, str | None] = self._get_base_data()
        self.trainer_log = TrainerLog(self)

        # Normally, the encounter rate is calculated based on the previous 100 encounters. Which
        # is accurate enough to get a rough idea of how fast things are going, and it means that
        # a long break in between encounters (due to changing modes, playing manually etc.) will
        # be flushed out reasonably soon.
        # But when trying to measure a more accurate encounters/hr for a given route, we need a
        # larger sample size because the encounter rate can fluctuate quite a bit in some modes.
        #
        # So rather than constantly having to edit this file, this allows setting the environment
        # variable `POKEBOT_ENCOUNTER_BENCHMARK` to anything but an empty string in order to
        # increase the sample size to 1,000.
        encounter_buffer_size = 1000 if os.getenv("POKEBOT_ENCOUNTER_BENCHMARK", "") != "" else 100
        self._encounter_timestamps: deque[float] = deque(maxlen=encounter_buffer_size)
        self._encounter_frames: deque[int] = deque(maxlen=encounter_buffer_size)

    def set_data(self, key: str, value: str | None):
        self._execute_write("REPLACE INTO base_data (data_key, value) VALUES (?, ?)", (key, value))
        self._base_data[key] = value
        self._commit()

    def get_data(self, key: str) -> str | None:
        return self._base_data[key] if key in self._base_data else None

    def log_encounter(self, encounter_info: "EncounterInfo", *, finish_phase: bool = False) -> Encounter:
        encounter_time_in_utc = as_utc(encounter_info.encounter_time)

        self._update_encounter_rates()
        self._begin_write()
        try:
            encounter = self._log_encounter_in_transaction(encounter_info, encounter_time_in_utc)
            if finish_phase and encounter.is_shiny:
                # Another writer must never see this shiny's phase as open. Keep its snapshot
                # in memory until the console and notification plugins have read it.
                self._close_phase(encounter)
            if encounter_info.battle_outcome is not None:
                self._store_outcome(encounter, encounter_info.battle_outcome)
            self._commit()
        except Exception:
            self._connection.rollback()
            self._data_version = -1
            self.last_encounter = self._get_last_encounter()
            raise

        encounter.outcome = encounter_info.battle_outcome
        encounter_info.logged_encounter = encounter
        return encounter

    def _log_encounter_in_transaction(
        self, encounter_info: "EncounterInfo", encounter_time_in_utc: datetime
    ) -> Encounter:
        if self.current_shiny_phase is None:
            shiny_phase_id = self._get_next_shiny_phase_id()
            self.current_shiny_phase = ShinyPhase.create(shiny_phase_id, encounter_time_in_utc)
            self._insert_shiny_phase(self.current_shiny_phase)

        encounter = Encounter(
            encounter_id=self._next_encounter_id,
            shiny_phase_id=self.current_shiny_phase.shiny_phase_id,
            matching_custom_catch_filters=encounter_info.catch_filters_result or None,
            encounter_time=encounter_time_in_utc,
            map=encounter_info.map.name,
            coordinates=f"{encounter_info.coordinates[0]}:{encounter_info.coordinates[1]}",
            bot_mode=encounter_info.bot_mode,
            type=encounter_info.type,
            outcome=None,
            pokemon=encounter_info.pokemon,
        )

        self.last_encounter = encounter
        if (
            context.config.logging.log_encounters
            or encounter_info.is_of_interest
            or encounter.is_shiny
            or encounter.type is EncounterType.Roamer
        ):
            self._ensure_unused_encounter_id(encounter)
            self._insert_encounter(encounter)
            if encounter_info.export_filename:
                self._execute_write(
                    "INSERT INTO encounter_exports (encounter_id, filename) VALUES (?, ?)",
                    (encounter.encounter_id, encounter_info.export_filename),
                )
        else:
            # There is no row to update. Another writer may take this number.
            encounter.encounter_id = None
        self.current_shiny_phase.update(encounter)
        self._update_shiny_phase(self.current_shiny_phase)

        species_index = _summary_key(encounter.pokemon)
        if species_index not in self._encounter_summaries:
            self._encounter_summaries[species_index] = EncounterSummary.create(encounter)
        else:
            self._encounter_summaries[species_index].update(encounter)

        summary = self._encounter_summaries[species_index]
        self._insert_or_update_encounter_summary(summary)
        self._save_phase_species(encounter.shiny_phase_id, summary)
        self._next_encounter_id += 1
        return encounter

    def clear_current_shiny_phase(self):
        """
        This will clear all the stats for the current shiny phase WITHOUT marking it
        as completed. This can be used to make it start again from a clean 0 encounters
        in case there have been some bogus encounters from walking around or something
        like that.

        It will not affect total numbers.
        """

        self._begin_write()
        if self.current_shiny_phase is None:
            self._commit()
            return

        self.current_shiny_phase.start_time = datetime.now(timezone.utc)
        self.current_shiny_phase.shiny_encounter = None
        self.current_shiny_phase.encounters = 0
        self.current_shiny_phase.anti_shiny_encounters = 0
        self.current_shiny_phase.highest_iv_sum = None
        self.current_shiny_phase.lowest_iv_sum = None
        self.current_shiny_phase.highest_sv = None
        self.current_shiny_phase.lowest_sv = None
        self.current_shiny_phase.longest_streak = None
        self.current_shiny_phase.current_streak = None
        self.current_shiny_phase.fishing_attempts = 0
        self.current_shiny_phase.successful_fishing_attempts = 0
        self.current_shiny_phase.longest_unsuccessful_fishing_streak = 0
        self.current_shiny_phase.current_unsuccessful_fishing_streak = 0
        self.current_shiny_phase.pokenav_calls = 0
        self._update_shiny_phase(self.current_shiny_phase)

        self._execute_write(
            """
            UPDATE shiny_phases
            SET start_time = ?
            WHERE shiny_phase_id = ?
            """,
            (self.current_shiny_phase.start_time, self.current_shiny_phase.shiny_phase_id),
        )

        self._execute_write(
            "DELETE FROM phase_species WHERE shiny_phase_id = ?", (self.current_shiny_phase.shiny_phase_id,)
        )
        self._execute_write("""
            UPDATE encounter_summaries
            SET phase_encounters = 0,
                phase_highest_iv_sum = NULL,
                phase_lowest_iv_sum = NULL,
                phase_highest_sv = NULL,
                phase_lowest_sv = NULL
            """)

        for index in self._encounter_summaries:
            summary = self._encounter_summaries[index]
            summary.phase_encounters = 0
            summary.phase_highest_iv_sum = None
            summary.phase_lowest_iv_sum = None
            summary.phase_highest_sv = None
            summary.phase_lowest_sv = None

        self._commit()

    def _close_phase(self, encounter: Encounter) -> None:
        self.current_shiny_phase.shiny_encounter = encounter
        self.current_shiny_phase.end_time = encounter.encounter_time
        self.current_shiny_phase.update_snapshot(self._encounter_summaries)
        self._update_shiny_phase(self.current_shiny_phase)
        self._reset_phase_in_database(encounter)

    def reset_shiny_phase(self, encounter: Encounter) -> None:
        """Retire a completed snapshot after logging, or explicitly close a phase."""
        if self.current_shiny_phase is None or self.current_shiny_phase.shiny_phase_id != encounter.shiny_phase_id:
            return
        if self.current_shiny_phase.end_time is None:
            self._begin_write()
            if self.current_shiny_phase is None or self.current_shiny_phase.shiny_phase_id != encounter.shiny_phase_id:
                self._commit()
                return
            self._close_phase(encounter)
            self._commit()
        if (
            self._shortest_shiny_phase is None
            or self.current_shiny_phase.encounters < self._shortest_shiny_phase.encounters
        ):
            self._shortest_shiny_phase = self.current_shiny_phase
        if (
            self._longest_shiny_phase is None
            or self.current_shiny_phase.encounters > self._longest_shiny_phase.encounters
        ):
            self._longest_shiny_phase = self.current_shiny_phase
        self.current_shiny_phase = None
        for species_id in self._encounter_summaries:
            if self._encounter_summaries[species_id].is_same_species(encounter.pokemon):
                self.last_shiny_species_phase_encounters = self._encounter_summaries[species_id].phase_encounters

            encounter_summary = self._encounter_summaries[species_id]
            encounter_summary.phase_encounters = 0
            encounter_summary.phase_highest_iv_sum = None
            encounter_summary.phase_lowest_iv_sum = None
            encounter_summary.phase_highest_sv = None
            encounter_summary.phase_lowest_sv = None

    def log_end_of_battle(self, battle_outcome: "BattleOutcome", encounter_info: "EncounterInfo"):
        encounter = encounter_info.logged_encounter
        if encounter is None or encounter.outcome is not None:
            return
        if encounter.encounter_id is None and battle_outcome is not BattleOutcome.Caught:
            # This encounter has no row, and only catches are counted. So there is nothing to store,
            # and no reason to wait for the database.
            encounter.outcome = battle_outcome
            return
        self._begin_write()
        try:
            is_stored = self._store_outcome(encounter, battle_outcome)
            if is_stored and battle_outcome is BattleOutcome.Caught and encounter_info.recovery_id is not None:
                self._note_counted_catch(encounter_info.recovery_id)
            self._commit()
        except Exception:
            self._connection.rollback()
            self._data_version = -1
            raise
        if is_stored:
            encounter.outcome = battle_outcome

    def _store_outcome(self, encounter: Encounter, battle_outcome: BattleOutcome) -> bool:
        """
        Call this inside a write transaction.

        :return: False if the encounter's row already has an outcome or is gone. Then nothing is counted.
        """
        if encounter.encounter_id is not None:
            result = self._connection.execute(
                "UPDATE encounters SET outcome = ? WHERE encounter_id = ? AND shiny_phase_id = ? AND outcome IS NULL",
                (battle_outcome.value, encounter.encounter_id, encounter.shiny_phase_id),
            )
            if not result.rowcount:
                return False
        if battle_outcome is BattleOutcome.Caught:
            summary = self._encounter_summaries[_summary_key(encounter.pokemon)]
            summary.update_outcome(battle_outcome)
            self._insert_or_update_encounter_summary(summary)
        return True

    def log_recovered_outcome(self, encounter: "OpenEncounter") -> bool:
        """
        Logs how a battle ended that the bot crashed after, unless that has been logged already.

        :return: Whether it was missing.
        """
        outcome = BattleOutcome(encounter.outcome)
        self._begin_write()
        try:
            if encounter.encounter_id is not None:
                result = self._connection.execute(
                    "UPDATE encounters SET outcome = ? WHERE encounter_id = ? AND outcome IS NULL",
                    (outcome.value, encounter.encounter_id),
                )
                was_missing = result.rowcount > 0
                if was_missing and outcome is BattleOutcome.Caught:
                    self._note_counted_catch(encounter.id)
            else:
                was_missing = outcome is BattleOutcome.Caught and self._note_counted_catch(encounter.id)
            summary = self._encounter_summaries.get(encounter.summary_key)
            if was_missing and outcome is BattleOutcome.Caught and summary is not None:
                summary.update_outcome(outcome)
                self._insert_or_update_encounter_summary(summary)
            self._commit()
        except Exception:
            self._connection.rollback()
            self._data_version = -1
            raise
        if was_missing and self.last_encounter is not None and encounter.encounter_id is not None:
            if self.last_encounter.encounter_id == encounter.encounter_id:
                self.last_encounter.outcome = outcome
        return was_missing

    def last_counted_catch(self) -> str | None:
        """:return: The recovery ID of the last catch of this profile, or `None` if there was none."""
        return self._base_data.get(COUNTED_CATCH_KEY + self._profile_name)

    def _note_counted_catch(self, recovery_id: str) -> bool:
        """
        Remembers which catch was counted last. One without a row of its own only changes a total, and after a crash,
        this also shows whether the noted position of the game is from before a catch.

        :return: Whether it had not been counted yet.
        """
        key = COUNTED_CATCH_KEY + self._profile_name
        if self._base_data.get(key) == recovery_id:
            return False
        self._execute_write("REPLACE INTO base_data (data_key, value) VALUES (?, ?)", (key, recovery_id))
        self._base_data[key] = recovery_id
        return True

    def log_pickup_items(self, picked_up_items: list["Item"]) -> None:
        if not picked_up_items:
            return
        # Take the write lock before reading the totals, so that another bot's items are not overwritten.
        self._begin_write()
        try:
            for item in picked_up_items:
                previous = self._pickup_items.get(item.index, PickupItem(item))
                self._pickup_items[item.index] = PickupItem(item, previous.times_picked_up + 1)
            for item_index in {item.index for item in picked_up_items}:
                self._insert_or_update_pickup_item(self._pickup_items[item_index])
            self._commit()
        except Exception:
            self._connection.rollback()
            self._data_version = -1
            raise

    def log_fishing_attempt(self, attempt: FishingAttempt):
        self._begin_write()
        self.last_fishing_attempt = attempt
        if self.current_shiny_phase is not None:
            self.current_shiny_phase.update_fishing_attempt(attempt)
            self._update_shiny_phase(self.current_shiny_phase)
        self._commit()
        context.message = f"Fishing attempt with {attempt.rod.name} and result {attempt.result.name}"

    def log_pokenav_call(self):
        self._begin_write()
        if self.current_shiny_phase is not None:
            self.current_shiny_phase.pokenav_calls += 1
            self._update_shiny_phase(self.current_shiny_phase)
        self._commit()

    def get_global_stats(self) -> GlobalStats:
        return GlobalStats(
            self._encounter_summaries,
            self._pickup_items,
            self.current_shiny_phase,
            self._longest_shiny_phase,
            self._shortest_shiny_phase,
        )

    def get_stats_snapshot(self) -> dict:
        """
        The global stats together with the shiny totals, both as of the same moment. In a shared
        database, this includes what the other game has written since this one's last encounter.

        Like everything that writes to the database, this must run in the main thread.
        """
        with self._lock:
            self._connection.execute("BEGIN")
        try:
            # The first read inside a transaction fixes what all of its reads see.
            self._reload_if_changed()
            return {**self.get_global_stats().to_dict(), "shiny_totals": self.get_shiny_totals()}
        finally:
            # There is nothing to undo, and a rollback could disturb reads by the HTTP server's threads.
            self._connection.commit()

    def get_encounter_log(self, *, current_game_only: bool = False) -> list[Encounter]:
        """
        The 10 newest logged encounters, in a shared database optionally only this game's.

        Safe to call from any thread, see `_open_for_reading()`.
        """
        where_clause, parameters = ("game = ?", [self.game]) if current_game_only else (None, None)
        with self._open_for_reading() as connection:
            return list(self.query_encounters(where_clause, parameters, connection=connection))

    def get_shiny_totals(self) -> dict:
        """
        When the first phase started, and how many shinies of each species were obtained or missed.
        Unlike `get_shiny_log()`, this covers every completed phase (of all games in the database.)

        A shiny without an outcome is in neither count, because its battle is still running.
        """
        first_phase = self._connection.execute(
            "SELECT start_time FROM shiny_phases ORDER BY datetime(start_time) LIMIT 1"
        ).fetchone()
        rows = self._connection.execute("""
            SELECT encounters.species_id, encounters.type, encounters.outcome, COUNT(*)
            FROM shiny_phases
            JOIN encounters ON encounters.encounter_id = shiny_phases.shiny_encounter_id
                AND encounters.shiny_phase_id = shiny_phases.shiny_phase_id
            WHERE shiny_phases.end_time IS NOT NULL
            GROUP BY encounters.species_id, encounters.type, encounters.outcome
            """)

        species = {}
        for species_id, encounter_type, outcome, number in rows:
            # Unown can be stored with one ID per letter.
            index = 201 if 20100 <= species_id < 20200 else species_id
            name = get_species_by_index(index).name
            entry = species.get(name, {"index": index, "obtained": 0, "missed": 0})
            if outcome == BattleOutcome.Caught.value or encounter_type in _OBTAINED_WITHOUT_BATTLE:
                entry = {**entry, "obtained": entry["obtained"] + number}
            elif outcome:
                entry = {**entry, "missed": entry["missed"] + number}
            species[name] = entry

        return {
            "first_phase_start": from_database(first_phase[0]).isoformat() if first_phase else None,
            "species": species,
        }

    def get_shiny_phase_by_shiny(self, shiny_pokemon: Pokemon) -> ShinyPhase | None:
        return self._query_single_shiny_phase("encounters.personality_value = ?", (shiny_pokemon.personality_value,))

    def get_shiny_log(self) -> list[ShinyPhase]:
        """
        The 10 newest completed shiny phases.

        Safe to call from any thread, see `_open_for_reading()`.
        """
        order = "end_time IS NOT NULL ORDER BY datetime(end_time) DESC, end_time DESC"
        with self._open_for_reading() as connection:
            return list(self._query_shiny_phases(order, connection=connection))

    @contextmanager
    def _open_for_reading(self) -> Iterator[sqlite3.Connection]:
        """
        A separate read-only connection for the HTTP server's threads. It only sees what has been
        committed, never a write that the bot's own connection is in the middle of.

        Keep it open for short queries only: without a write-ahead log, the bot cannot commit while
        another connection reads.
        """
        uri = f"{self.database_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=READ_TIMEOUT_IN_SECONDS)) as connection:
            connection.execute("PRAGMA query_only = ON")
            yield connection

    def has_encounter_with_personality_value(self, personality_value: int) -> bool:
        return self.count_encounters("personality_value = ?", [personality_value]) > 0

    def query_encounters(
        self,
        where_clause: str | None = None,
        parameters: tuple | list | None = None,
        limit: int | None = 10,
        offset: int = 0,
        connection: sqlite3.Connection | None = None,
    ) -> Iterable[Encounter]:
        result = (connection or self._connection).execute(
            f"""
            SELECT
                encounter_id,
                species_id,
                personality_value,
                shiny_phase_id,
                is_shiny,
                is_roamer,
                matching_custom_catch_filters,
                encounter_time,
                map,
                coordinates,
                bot_mode,
                type,
                outcome,
                data
            FROM encounters
            {f'WHERE {where_clause}' if where_clause is not None else ''}
            ORDER BY encounter_id DESC
            {f'LIMIT {limit} OFFSET {offset}' if limit is not None else ''}
            """,
            [] if parameters is None else parameters,
        )
        for row in result:
            yield Encounter.from_row_data(row)

    def has_seen_roamer(self, species_id: int) -> bool:
        return (
            self._connection.execute(
                f"SELECT 1 FROM encounters WHERE game = ? AND species_id = ? AND {_IS_ROAMER} LIMIT 1",
                (self.game, species_id),
            ).fetchone()
            is not None
        )

    def count_encounters(self, where_clause: str | None = None, parameters: tuple | list | None = None) -> int:
        result = self._connection.execute(
            f"""
            SELECT COUNT(*)
            FROM encounters
            {f'WHERE {where_clause}' if where_clause is not None else ''}
            """,
            [] if parameters is None else parameters,
        )

        return int(result.fetchone()[0])

    def _update_encounter_rates(self) -> None:
        self._encounter_timestamps.append(time.time())
        self._encounter_frames.append(context.frame)

        number_of_encounters = len(self._encounter_timestamps)
        if number_of_encounters > 1:
            first_recorded_timestamp = self._encounter_timestamps[0]
            last_recorded_timestamp = self._encounter_timestamps[-1]
            timestamp_diff = last_recorded_timestamp - first_recorded_timestamp
            average_time_per_encounter = timestamp_diff / (number_of_encounters - 1)
            if average_time_per_encounter > 0:
                self.encounter_rate = int(3600 / average_time_per_encounter)
            else:
                self.encounter_rate = 0

        number_of_encounters = len(self._encounter_frames)
        if number_of_encounters > 1:
            first_recorded_frame = self._encounter_frames[0]
            last_recorded_frame = self._encounter_frames[-1]
            frame_diff = last_recorded_frame - first_recorded_frame
            average_frames_per_encounter = frame_diff / (number_of_encounters - 1)
            average_seconds_per_encounter = average_frames_per_encounter / 59.727500569606
            if average_seconds_per_encounter > 0:
                self.encounter_rate_at_1x = round(3600 / average_seconds_per_encounter, 1)
            else:
                self.encounter_rate_at_1x = 0

    def _get_data_version(self) -> int:
        return int(self._connection.execute("PRAGMA data_version").fetchone()[0])

    def _begin_write(self) -> None:
        """
        Starts a write transaction and, if another bot has written to the database since this one
        last looked (a shared database), reloads what this class keeps in memory.

        `BEGIN IMMEDIATE` takes the database's write lock right away, so no other bot can change
        anything between reloading and writing. `PRAGMA data_version` only changes when another
        connection has committed something, so a database that only this bot uses never reloads.
        """
        self._begin_transaction()
        self._reload_if_changed()

    def _begin_transaction(self) -> None:
        with self._lock:
            if not self._connection.in_transaction:
                self._wait_for_lock(lambda: self._connection.execute("BEGIN IMMEDIATE"))

    def _reload_if_changed(self) -> None:
        """
        Reloads what this class keeps in memory if another connection has written to the database.
        Call it inside a transaction, so that nothing can change while it reads.
        """
        data_version = self._get_data_version()
        if data_version == self._data_version:
            return
        self.current_shiny_phase = self._get_current_shiny_phase()
        self._encounter_summaries = self._get_encounter_summaries()
        self._pickup_items = self._get_pickup_items()
        self._next_encounter_id = max(self._next_encounter_id, self._get_next_encounter_id())
        self._shortest_shiny_phase = self._get_shortest_shiny_phase()
        self._longest_shiny_phase = self._get_longest_shiny_phase()
        # Last, so that a failed reload is tried again.
        self._data_version = data_version

    def _ensure_unused_encounter_id(self, encounter: Encounter) -> None:
        # Not every encounter is stored, so the next ID in memory can be behind what another bot
        # sharing this database has stored in the meantime.
        next_free_id = self._get_next_encounter_id()
        if encounter.encounter_id < next_free_id:
            encounter.encounter_id = next_free_id
            self._next_encounter_id = next_free_id

    def _get_next_encounter_id(self) -> int:
        result = self._connection.execute(
            "SELECT encounter_id FROM encounters ORDER BY encounter_id DESC LIMIT 1"
        ).fetchone()
        if result is None:
            return 1
        else:
            return int(result[0]) + 1

    def _get_current_shiny_phase(self) -> ShinyPhase | None:
        return self._query_single_shiny_phase(
            "end_time IS NULL AND shiny_phases.game = ? ORDER BY shiny_phases.shiny_phase_id DESC", (self.game,)
        )

    def _get_shiny_phase_by_id(self, shiny_phase_id: int) -> ShinyPhase | None:
        return self._query_single_shiny_phase("shiny_phases.shiny_phase_id = ?", (shiny_phase_id,))

    def _get_shortest_shiny_phase(self) -> ShinyPhase | None:
        return self._query_single_shiny_phase("end_time IS NOT NULL ORDER BY encounters ASC")

    def _get_longest_shiny_phase(self) -> ShinyPhase | None:
        return self._query_single_shiny_phase("end_time IS NOT NULL ORDER BY encounters DESC")

    def _query_shiny_phases(
        self,
        where_clause: str,
        parameters: tuple | list | None = None,
        limit: int | None = 10,
        offset: int = 0,
        connection: sqlite3.Connection | None = None,
    ) -> Iterable[ShinyPhase]:
        result = (connection or self._connection).execute(
            f"""
            SELECT
                shiny_phases.shiny_phase_id,
                shiny_phases.start_time,
                shiny_phases.end_time,
                shiny_phases.shiny_encounter_id,
                shiny_phases.encounters,
                shiny_phases.anti_shiny_encounters,
                shiny_phases.highest_iv_sum,
                shiny_phases.highest_iv_sum_species,
                shiny_phases.lowest_iv_sum,
                shiny_phases.lowest_iv_sum_species,
                shiny_phases.highest_sv,
                shiny_phases.highest_sv_species,
                shiny_phases.lowest_sv,
                shiny_phases.lowest_sv_species,
                shiny_phases.longest_streak,
                shiny_phases.longest_streak_species,
                shiny_phases.current_streak,
                shiny_phases.current_streak_species,
                shiny_phases.fishing_attempts,
                shiny_phases.successful_fishing_attempts,
                shiny_phases.longest_unsuccessful_fishing_streak,
                shiny_phases.current_unsuccessful_fishing_streak,
                shiny_phases.pokenav_calls,
                shiny_phases.snapshot_total_encounters,
                shiny_phases.snapshot_total_shiny_encounters,
                shiny_phases.snapshot_species_encounters,
                shiny_phases.snapshot_species_shiny_encounters,
                
                encounters.encounter_id,
                encounters.species_id,
                encounters.personality_value,
                encounters.shiny_phase_id,
                encounters.is_shiny,
                encounters.is_roamer,
                encounters.matching_custom_catch_filters,
                encounters.encounter_time,
                encounters.map,
                encounters.coordinates,
                encounters.bot_mode,
                encounters.type,
                encounters.outcome,
                encounters.data
            FROM shiny_phases
            LEFT JOIN encounters ON encounters.encounter_id = shiny_phases.shiny_encounter_id
                AND encounters.shiny_phase_id = shiny_phases.shiny_phase_id
            {f'WHERE {where_clause}' if where_clause is not None else ''}
            {f'LIMIT {limit} OFFSET {offset}' if limit is not None else ''}
            """,
            [] if parameters is None else parameters,
        )

        for row in result:
            if row[27] is not None:
                encounter = Encounter.from_row_data(row[27:])
            else:
                encounter = None

            yield ShinyPhase.from_row_data(row[:27], encounter)

    def _query_single_shiny_phase(self, where_clause: str, parameters: tuple | None = None) -> ShinyPhase | None:
        result = list(self._query_shiny_phases(where_clause, parameters, limit=1))
        return result[0] if len(result) > 0 else None

    def _get_next_shiny_phase_id(self) -> int:
        result = self._connection.execute(
            "SELECT shiny_phase_id FROM shiny_phases ORDER BY shiny_phase_id DESC LIMIT 1"
        ).fetchone()
        if result is None:
            return 1
        else:
            return int(result[0]) + 1

    def _get_encounter_summaries(self) -> dict[int, EncounterSummary]:
        phase = getattr(self, "current_shiny_phase", None)
        result = self._connection.execute(
            """
            SELECT
                s.species_id,
                species_name,
                total_encounters,
                shiny_encounters,
                catches,
                total_highest_iv_sum,
                total_lowest_iv_sum,
                total_highest_sv,
                total_lowest_sv,
                COALESCE(p.phase_encounters, 0),
                p.phase_highest_iv_sum,
                p.phase_lowest_iv_sum,
                p.phase_highest_sv,
                p.phase_lowest_sv,
                last_encounter_time
            FROM encounter_summaries s
            LEFT JOIN phase_species p ON p.species_id = s.species_id AND p.shiny_phase_id = ?
            ORDER BY s.species_id
            """,
            (phase.shiny_phase_id if phase else None,),
        )

        encounter_summaries = {}
        for row in result:
            species_id = int(row[0])
            species_form = None
            if species_id >= 20100 and species_id < 20200:
                species_form = get_unown_letter_by_index(species_id - 20100)

            encounter_summaries[species_id] = EncounterSummary(
                species=get_species_by_index(species_id),
                species_form=species_form,
                total_encounters=int(row[2]),
                shiny_encounters=int(row[3]),
                catches=int(row[4]),
                total_highest_iv_sum=int(row[5]),
                total_lowest_iv_sum=int(row[6]),
                total_highest_sv=int(row[7]),
                total_lowest_sv=int(row[8]),
                phase_encounters=int(row[9]),
                phase_highest_iv_sum=int(row[10]) if row[10] is not None else None,
                phase_lowest_iv_sum=int(row[11]) if row[11] is not None else None,
                phase_highest_sv=int(row[12]) if row[12] is not None else None,
                phase_lowest_sv=int(row[13]) if row[13] is not None else None,
                last_encounter_time=from_database(row[14]),
            )

        return encounter_summaries

    def _get_pickup_items(self) -> dict[int, PickupItem]:
        pickup_items = {}
        result = self._connection.execute(
            "SELECT item_id, item_name, times_picked_up FROM pickup_items ORDER BY item_id"
        )
        for row in result:
            pickup_items[int(row[0])] = PickupItem(get_item_by_index(int(row[0])), int(row[2]))
        return pickup_items

    def _get_base_data(self) -> dict[str, str | None]:
        data_list = {}
        result = self._connection.execute("SELECT data_key, value FROM base_data ORDER BY data_key")
        for row in result:
            data_list[row[0]] = row[1]
        return data_list

    def _get_last_encounter(self) -> Encounter | None:
        result = list(self.query_encounters("game = ?", [self.game], limit=1))
        if len(result) == 0:
            return None
        else:
            return result[0]

    def _insert_encounter(self, encounter: Encounter) -> None:
        self._execute_write(
            """
            INSERT INTO encounters
                (encounter_id, species_id, personality_value, shiny_phase_id, is_shiny, is_roamer, matching_custom_catch_filters, encounter_time, map, coordinates, bot_mode, type, outcome, data, game)
            VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                encounter.encounter_id,
                encounter.species_id,
                encounter.pokemon.personality_value,
                encounter.shiny_phase_id,
                encounter.is_shiny,
                encounter.type is EncounterType.Roamer,
                encounter.matching_custom_catch_filters,
                encounter.encounter_time,
                encounter.map,
                encounter.coordinates,
                encounter.bot_mode,
                encounter.type.value if encounter.type else None,
                None,
                encounter.data,
                self.game,
            ),
        )

    def _insert_shiny_phase(self, shiny_phase: ShinyPhase) -> None:
        self._execute_write(
            "INSERT INTO shiny_phases (shiny_phase_id, start_time, game) VALUES (?, ?, ?)",
            (shiny_phase.shiny_phase_id, shiny_phase.start_time, self.game),
        )

    def _update_shiny_phase(self, shiny_phase: ShinyPhase) -> None:
        self._execute_write(
            """
            UPDATE shiny_phases
            SET encounters = ?,
                anti_shiny_encounters = ?,
                highest_iv_sum = ?,
                highest_iv_sum_species = ?,
                lowest_iv_sum = ?,
                lowest_iv_sum_species = ?,
                highest_sv = ?,
                highest_sv_species = ?,
                lowest_sv = ?,
                lowest_sv_species = ?,
                longest_streak = ?,
                longest_streak_species = ?,
                current_streak = ?,
                current_streak_species = ?,
                fishing_attempts = ?,
                successful_fishing_attempts = ?,
                longest_unsuccessful_fishing_streak = ?,
                current_unsuccessful_fishing_streak = ?,
                pokenav_calls = ?,
                snapshot_total_encounters = ?,
                snapshot_total_shiny_encounters = ?,
                snapshot_species_encounters = ?,
                snapshot_species_shiny_encounters = ?
            WHERE shiny_phase_id = ?
            """,
            (
                shiny_phase.encounters,
                shiny_phase.anti_shiny_encounters,
                shiny_phase.highest_iv_sum.value if shiny_phase.highest_iv_sum is not None else None,
                shiny_phase.highest_iv_sum.species_id_for_database if shiny_phase.highest_iv_sum is not None else None,
                shiny_phase.lowest_iv_sum.value if shiny_phase.lowest_iv_sum is not None else None,
                shiny_phase.lowest_iv_sum.species_id_for_database if shiny_phase.lowest_iv_sum is not None else None,
                shiny_phase.highest_sv.value if shiny_phase.highest_sv is not None else None,
                shiny_phase.highest_sv.species_id_for_database if shiny_phase.highest_sv is not None else None,
                shiny_phase.lowest_sv.value if shiny_phase.lowest_sv is not None else None,
                shiny_phase.lowest_sv.species_id_for_database if shiny_phase.lowest_sv is not None else None,
                shiny_phase.longest_streak.value if shiny_phase.longest_streak is not None else None,
                shiny_phase.longest_streak.species_id_for_database if shiny_phase.longest_streak is not None else None,
                shiny_phase.current_streak.value if shiny_phase.current_streak is not None else None,
                shiny_phase.current_streak.species_id_for_database if shiny_phase.current_streak is not None else None,
                shiny_phase.fishing_attempts,
                shiny_phase.successful_fishing_attempts,
                shiny_phase.longest_unsuccessful_fishing_streak,
                shiny_phase.current_unsuccessful_fishing_streak,
                shiny_phase.pokenav_calls,
                shiny_phase.snapshot_total_encounters,
                shiny_phase.snapshot_total_shiny_encounters,
                shiny_phase.snapshot_species_encounters,
                shiny_phase.snapshot_species_shiny_encounters,
                shiny_phase.shiny_phase_id,
            ),
        )

    def _reset_phase_in_database(self, encounter: Encounter) -> None:
        """
        Resets phase-specific information for `shiny_phases` and `encounter_summaries` table.
        :param encounter: Shiny encounter that ended the phase.
        """

        self._execute_write(
            "UPDATE shiny_phases SET end_time = ?, shiny_encounter_id = ? WHERE shiny_phase_id = ?",
            (encounter.encounter_time, encounter.encounter_id, self.current_shiny_phase.shiny_phase_id),
        )

        self._execute_write("""
            UPDATE encounter_summaries
               SET phase_encounters = 0,
                   phase_highest_iv_sum = NULL,
                   phase_lowest_iv_sum = NULL,
                   phase_highest_sv = NULL,
                   phase_lowest_sv = NULL
            """)

    def _save_phase_species(self, phase_id: int, summary: EncounterSummary) -> None:
        self._execute_write(
            """REPLACE INTO phase_species
               (shiny_phase_id, species_id, phase_encounters, phase_highest_iv_sum, phase_lowest_iv_sum,
                phase_highest_sv, phase_lowest_sv) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                phase_id,
                summary.species_id_for_database,
                summary.phase_encounters,
                summary.phase_highest_iv_sum,
                summary.phase_lowest_iv_sum,
                summary.phase_highest_sv,
                summary.phase_lowest_sv,
            ),
        )

    def _insert_or_update_encounter_summary(self, encounter_summary: EncounterSummary) -> None:
        if encounter_summary.species is None:
            raise RuntimeError("Cannot save an encounter summary that is not associated to a species.")

        self._execute_write(
            """
            REPLACE INTO encounter_summaries
                (species_id, species_name, total_encounters, shiny_encounters, catches, total_highest_iv_sum, total_lowest_iv_sum, total_highest_sv, total_lowest_sv, phase_encounters, phase_highest_iv_sum, phase_lowest_iv_sum, phase_highest_sv, phase_lowest_sv, last_encounter_time)
            VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                encounter_summary.species_id_for_database,
                encounter_summary.species_name,
                encounter_summary.total_encounters,
                encounter_summary.shiny_encounters,
                encounter_summary.catches,
                encounter_summary.total_highest_iv_sum,
                encounter_summary.total_lowest_iv_sum,
                encounter_summary.total_highest_sv,
                encounter_summary.total_lowest_sv,
                encounter_summary.phase_encounters,
                encounter_summary.phase_highest_iv_sum,
                encounter_summary.phase_lowest_iv_sum,
                encounter_summary.phase_highest_sv,
                encounter_summary.phase_lowest_sv,
                encounter_summary.last_encounter_time,
            ),
        )

    def _insert_or_update_pickup_item(self, pickup_item: PickupItem) -> None:
        self._execute_write(
            "REPLACE INTO pickup_items (item_id, item_name, times_picked_up) VALUES (?, ?, ?)",
            (pickup_item.item.index, pickup_item.item.name, pickup_item.times_picked_up),
        )

    def _execute_write(self, query: str, parameters: list | tuple = ()):
        parameters = with_stored_times(parameters)
        with self._lock:
            try:
                self._cursor.execute(query, parameters)
            except (sqlite3.OperationalError, sqlite3.IntegrityError) as exception:
                self._handle_sqlite_error(exception)
                raise

    def _commit(self) -> None:
        self._wait_for_lock(self._connection.commit)

    def _wait_for_lock(self, action: Callable[[], object]) -> None:
        """
        Tries again for as long as another process keeps the database locked, up to `LOCK_TIMEOUT` seconds. SQLite
        only waits for `LOCK_TIMEOUT_PER_TRY` at a time, because nothing else can happen in this thread meanwhile,
        not even that the bot notices that it should stop.
        """
        deadline = time.monotonic() + LOCK_TIMEOUT
        self._connection.execute(f"PRAGMA busy_timeout = {LOCK_TIMEOUT_PER_TRY * 1000}")
        try:
            while True:
                try:
                    action()
                    return
                except sqlite3.OperationalError as exception:
                    is_busy = exception.sqlite_errorname.startswith("SQLITE_BUSY")
                    if not is_busy or time.monotonic() >= deadline or is_stop_requested():
                        self._handle_sqlite_error(exception)
                        raise
        finally:
            self._connection.execute(f"PRAGMA busy_timeout = {LOCK_TIMEOUT * 1000}")

    def roll_back(self) -> None:
        """For the end of the bot: undoes what has only been written halfway."""
        self._connection.rollback()

    def _handle_sqlite_error(self, exception: sqlite3.OperationalError | sqlite3.IntegrityError) -> None:
        if exception.sqlite_errorname.startswith("SQLITE_BUSY"):
            console.print(
                "\n[bold red]Error: Stats database is locked[/]\n\n"
                "[red]We could not write to the statistics database because it is being used by another process.\n"
                "This might be because you are running the bot multiple times with the same profile, or because you "
                "have opened `stats.db` in a database editing tool.\n\n"
                "[bold]Close all instances of the bot and all associated terminal windows and close any tool that you "
                "have opened `stats.db` with and try again.[/bold]\n\n"
                "As a last resort, restarting your computer might help.[/]"
            )
            raise FatalError("The stats database is locked by another program.") from exception
        elif exception.sqlite_errorname == "SQLITE_CONSTRAINT_PRIMARYKEY" and "encounters.encounter_id" in str(
            exception
        ):
            console.print(
                "\n[bold red]Error: Could not write encounter to stats database.[/]\n\n"
                "[red]We could not log this encounter to the statistics database because the encounter ID we chose "
                "has already been used. This probably means that you ran multiple instances of this profile at the "
                "same time.\n\n"
                "[bold]Close all instances of the bot and try again.[/bold]\n\n"
                f"Original error: {str(exception)}[/]"
            )
            raise FatalError("The next encounter ID in the stats database is already taken.") from exception

    def _migrate_old_stats(self, profile: "Profile") -> None:
        """
        Checks whether the profile has legacy stats files (`stats/totals.json` and `stats/shiny_log.json`)
        and migrates them to the new database schema as best it can.

        :param profile: Currently loaded profile
        """

        from modules.stats_migrate import migrate_file_based_stats_to_sqlite

        migrate_file_based_stats_to_sqlite(
            profile,
            self._insert_encounter,
            self._insert_shiny_phase,
            self._update_shiny_phase,
            self._insert_or_update_encounter_summary,
            self._get_encounter_summaries,
            self.query_encounters,
            self._query_shiny_phases,
            self._execute_write,
            self._connection.commit,
        )

    def _get_schema_version(self) -> int:
        """
        :return: The version number of the database schema, or 0 if this is a new database.
        """
        result = self._connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'")
        if result.fetchone() is None:
            return 0

        result = self._connection.execute("SELECT version FROM schema_version").fetchone()
        if result is None:
            return 0

        return int(result[0])

    def _update_indexes(self) -> None:
        """
        Adds and removes indexes of the `encounters` table. They only change how fast queries are, not
        what is stored, so this needs no new schema version: older bots can still use the database.
        """
        names = {row[0] for row in self._connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        if "encounters_roamers" in names and "encounters_personality_value" not in names:
            return
        self._begin_transaction()
        try:
            # Only roamers are in this index, so no other encounter has to update it.
            self._execute_write(
                f"CREATE INDEX IF NOT EXISTS encounters_roamers ON encounters (game, species_id) WHERE {_IS_ROAMER}"
            )
            # No query of the bot or the dashboard used this one, but every encounter had to update it.
            self._execute_write("DROP INDEX IF EXISTS encounters_personality_value")
            self._commit()
        except BaseException:
            self._connection.rollback()
            raise

    def _backup_before_migration(self, version: int) -> Path:
        """Save a verified, standalone copy of the last committed schema before changing it."""
        directory = self.database_path.parent / "backups"
        stem = f"stats_v{version}_{datetime.now():%Y-%m-%d_%H-%M-%S}"
        try:
            directory.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=directory, prefix=".stats-backup-") as staging:
                temporary = Path(staging) / "stats.db"
                # The migration connection holds BEGIN IMMEDIATE. Using that connection as the
                # backup source would wait on its own write transaction. A separate reader sees
                # all committed pages, including those still in the write-ahead log.
                source_uri = self.database_path.resolve().as_uri() + "?mode=ro"
                with (
                    closing(sqlite3.connect(source_uri, uri=True, timeout=30)) as source,
                    closing(sqlite3.connect(temporary)) as backup,
                ):
                    source.backup(backup)
                    backup.execute("PRAGMA journal_mode=DELETE").fetchone()
                    if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                        raise sqlite3.DatabaseError("The backup failed SQLite's consistency check.")
                    if backup.execute("SELECT version FROM schema_version").fetchone() != (version,):
                        raise sqlite3.DatabaseError("The backup has an unexpected schema version.")

                # A failed migration can be retried within the same second. Preserve both copies.
                destination = directory / f"{stem}.db"
                sequence = 0
                while destination.exists():
                    sequence += 1
                    destination = directory / f"{stem}_{sequence}.db"
                temporary.rename(destination)
                return destination
        except (OSError, sqlite3.Error) as error:
            raise RuntimeError(
                f"Could not back up {self.database_path} to {directory}. "
                f"The statistics upgrade was cancelled. {error}"
            ) from error

    def _repair_trainer_log(self) -> None:
        """
        The fight log changed while it was being tested, without a new schema version, as no released bot had it.
        Such a database would otherwise fail with 'no such column'.
        """
        self._begin_transaction()
        try:
            # Another bot may have done it while this one was waiting for the lock.
            if is_layout_outdated(self._connection):
                backup = self._backup_before_migration(current_schema_version)
                console.print(f"Repairing the fight log. Statistics database backed up to {backup}", markup=False)
                rebuild_trainer_log(self._connection, self.database_path.parent.name)
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    def _migrate_phase_species(self) -> None:
        # Old summaries were global. Only a single game's totals can be copied safely.
        phases = self._connection.execute(
            "SELECT shiny_phase_id, start_time FROM shiny_phases WHERE end_time IS NULL"
        ).fetchall()
        if not phases:
            return
        if (
            len(phases) == 1
            and self._connection.execute("SELECT COUNT(DISTINCT game) FROM shiny_phases").fetchone()[0] <= 1
        ):
            self._execute_write(
                """
                INSERT OR REPLACE INTO phase_species
                SELECT ?, species_id, phase_encounters, phase_highest_iv_sum, phase_lowest_iv_sum,
                       phase_highest_sv, phase_lowest_sv FROM encounter_summaries WHERE phase_encounters > 0
                """,
                (phases[0][0],),
            )
            return
        # Mixed games can only recover the encounters actually logged. Leave lifetime totals untouched.
        for phase_id, start in phases:
            summaries = {}
            for entry in self.query_encounters(
                "shiny_phase_id = ? AND julianday(encounter_time) >= julianday(?)", (phase_id, start), limit=None
            ):
                key = _summary_key(entry.pokemon)
                if key not in summaries:
                    summaries[key] = EncounterSummary.create(entry)
                else:
                    summaries[key].update(entry)
            for summary in summaries.values():
                self._save_phase_species(phase_id, summary)

    def _update_schema(self, from_schema_version: int, owner_game: str = "") -> int:
        """
        Updates the database schema to the current version.

        This function should contain blocks like

        ```python
            if from_schema_version <= 3:
                self._cursor.execute(...)
        ```

        and these blocks should be sorted by the `from_schema_version` value they check
        for, with the smallest number first.

        This means that even from an empty/non-existent database or any older version,
        an up-to-date schema can be created.

        :param from_schema_version: Version number of the database schema as it
                                    currently exists in the database (0 means there is
                                    no database.)
        :param owner_game: Game of the profile the database belongs to, for rows recorded
                           before the database had a `game` column.
        :return: The version the schema was actually updated from. It is read again once the
                 database is locked, so it can differ from `from_schema_version` if another bot
                 updated the schema in the meantime.
        """

        # Everything happens in one transaction, so that a migration that is interrupted (the bot
        # being stopped, a power loss) leaves the database as it was and simply runs again on the
        # next start. Python's `sqlite3` does not start a transaction by itself before `CREATE` or
        # `ALTER TABLE`, so without this each of those would be committed on its own. Never use
        # `executescript()` here: it commits whatever transaction is open first.
        #
        # `BEGIN IMMEDIATE` also takes the write lock, so that two bots sharing a database (see
        # `shared_stats_database` in logging.yml) cannot both run the migration.
        self._begin_transaction()

        try:
            # Another bot may have updated the schema while this one was waiting for the lock.
            from_schema_version = self._get_schema_version()
            if from_schema_version >= current_schema_version:
                self._connection.commit()
                return from_schema_version

            if from_schema_version > 0:
                backup = self._backup_before_migration(from_schema_version)
                console.print(f"Statistics database backed up to {backup}", markup=False)
            else:
                self._execute_write("CREATE TABLE schema_version (version INT UNSIGNED)")

                self._execute_write(dedent("""
                        CREATE TABLE base_data (
                            data_key INT UNSIGNED PRIMARY KEY,
                            value TEXT DEFAULT NULL
                        )
                        """))

                self._execute_write(dedent("""
                        CREATE TABLE encounter_summaries (
                            species_id INT UNSIGNED PRIMARY KEY,
                            species_name TEXT NOT NULL,
                            total_encounters INT UNSIGNED,
                            shiny_encounters INT UNSIGNED,
                            catches INT UNSIGNED,
                            total_highest_iv_sum INT UNSIGNED,
                            total_lowest_iv_sum INT UNSIGNED,
                            total_highest_sv INT UNSIGNED,
                            total_lowest_sv INT UNSIGNED,
                            phase_encounters INT UNSIGNED,
                            phase_highest_iv_sum INT UNSIGNED DEFAULT NULL,
                            phase_lowest_iv_sum INT UNSIGNED DEFAULT NULL,
                            phase_highest_sv INT UNSIGNED DEFAULT NULL,
                            phase_lowest_sv INT UNSIGNED DEFAULT NULL,
                            last_encounter_time DATETIME
                        )
                        """))

                self._execute_write(dedent("""
                        CREATE TABLE shiny_phases (
                            shiny_phase_id INT UNSIGNED PRIMARY KEY,
                            start_time DATETIME NOT NULL,
                            end_time DATETIME DEFAULT NULL,
                            shiny_encounter_id INT UNSIGNED DEFAULT NULL,
                            encounters INT UNSIGNED DEFAULT 0,
                            highest_iv_sum INT UNSIGNED DEFAULT NULL,
                            highest_iv_sum_species INT UNSIGNED DEFAULT NULL,
                            lowest_iv_sum INT UNSIGNED DEFAULT NULL,
                            lowest_iv_sum_species INT UNSIGNED DEFAULT NULL,
                            highest_sv INT UNSIGNED DEFAULT NULL,
                            highest_sv_species INT UNSIGNED DEFAULT NULL,
                            lowest_sv INT UNSIGNED DEFAULT NULL,
                            lowest_sv_species INT UNSIGNED DEFAULT NULL,
                            longest_streak INT UNSIGNED DEFAULT 0,
                            longest_streak_species INT UNSIGNED DEFAULT NULL,
                            current_streak INT UNSIGNED DEFAULT 0,
                            current_streak_species INT UNSIGNED DEFAULT NULL,
                            fishing_attempts INT UNSIGNED DEFAULT 0,
                            successful_fishing_attempts INT UNSIGNED DEFAULT 0,
                            longest_unsuccessful_fishing_streak INT UNSIGNED DEFAULT 0,
                            current_unsuccessful_fishing_streak INT UNSIGNED DEFAULT 0,
                            snapshot_total_encounters INT UNSIGNED DEFAULT NULL,
                            snapshot_total_shiny_encounters INT UNSIGNED DEFAULT NULL,
                            snapshot_species_encounters INT UNSIGNED DEFAULT NULL,
                            snapshot_species_shiny_encounters INT UNSIGNED DEFAULT NULL
                        )
                        """))

                self._execute_write(dedent("""
                        CREATE TABLE encounters (
                            encounter_id INT UNSIGNED PRIMARY KEY,
                            species_id INT UNSIGNED NOT NULL,
                            personality_value INT UNSIGNED NOT NULL,
                            shiny_phase_id INT UNSIGNED NOT NULL,
                            is_shiny INT UNSIGNED DEFAULT 0,
                            is_roamer INT UNSIGNED DEFAULT 0,
                            matching_custom_catch_filters TEXT DEFAULT NULL,
                            encounter_time DATETIME NOT NULL,
                            map TEXT,
                            coordinates TEXT,
                            bot_mode TEXT,
                            type TEXT DEFAULT NULL,
                            outcome INT UNSIGNED DEFAULT NULL,
                            data BLOB NOT NULL
                        )
                        """))

                self._execute_write(dedent("""
                        CREATE TABLE pickup_items (
                            item_id INT UNSIGNED PRIMARY KEY,
                            item_name TEXT NOT NULL,
                            times_picked_up INT NOT NULL DEFAULT 0
                        )
                        """))

            if from_schema_version <= 1:
                self._execute_write(dedent("""
                        ALTER TABLE shiny_phases
                            ADD pokenav_calls INT UNSIGNED DEFAULT 0
                        """))

                self._execute_write(dedent("""
                        DROP TABLE base_data
                        """))

                self._execute_write(dedent("""
                        CREATE TABLE base_data (
                            data_key TEXT PRIMARY KEY,
                            value TEXT DEFAULT NULL
                        )
                        """))

            if from_schema_version <= 2:
                self._execute_write(dedent("""
                    ALTER TABLE shiny_phases
                        ADD anti_shiny_encounters INT UNSIGNED DEFAULT 0
                    """))

            if from_schema_version <= 3:
                # Several profiles (e.g. Crystal and Yellow) can share a database, see
                # `shared_stats_database` in logging.yml.
                self._execute_write("ALTER TABLE encounters ADD game TEXT DEFAULT NULL")
                self._execute_write("ALTER TABLE shiny_phases ADD game TEXT DEFAULT NULL")
                self._execute_write("UPDATE encounters SET game = ? WHERE game IS NULL", (owner_game,))
                self._execute_write("UPDATE shiny_phases SET game = ? WHERE game IS NULL", (owner_game,))

            if from_schema_version <= 4:
                self._execute_write(
                    "CREATE INDEX IF NOT EXISTS encounters_shiny_phase_id ON encounters (shiny_phase_id)"
                )

            if from_schema_version <= 5:
                self._execute_write("""
                    CREATE TABLE IF NOT EXISTS encounter_exports (
                        encounter_id INTEGER PRIMARY KEY, filename TEXT NOT NULL)
                    """)
                self._execute_write("""
                    CREATE TABLE IF NOT EXISTS phase_species (
                        shiny_phase_id INTEGER NOT NULL, species_id INTEGER NOT NULL, phase_encounters INTEGER NOT NULL,
                        phase_highest_iv_sum INTEGER, phase_lowest_iv_sum INTEGER, phase_highest_sv INTEGER,
                        phase_lowest_sv INTEGER, PRIMARY KEY (shiny_phase_id, species_id))
                    """)
                self._migrate_phase_species()
                # Earlier partial logs could refer to a missing row or a reused ID.
                self._execute_write("""
                    UPDATE shiny_phases SET shiny_encounter_id = NULL
                    WHERE shiny_encounter_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM encounters e WHERE e.encounter_id = shiny_phases.shiny_encounter_id
                        AND e.shiny_phase_id = shiny_phases.shiny_phase_id AND e.is_shiny = 1
                        AND e.game IS shiny_phases.game)
                    """)
                self._execute_write(
                    "UPDATE encounters SET matching_custom_catch_filters = NULL WHERE matching_custom_catch_filters IN ('0', '')"
                )

            if from_schema_version <= 6:
                for statement in TRAINER_LOG_TABLES:
                    self._execute_write(statement)

            self._execute_write("DELETE FROM schema_version")
            self._execute_write("INSERT INTO schema_version VALUES (?)", (current_schema_version,))
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

        return from_schema_version
