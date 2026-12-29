"""
A second Pokémon for the starter (Crystal, `catch_pidgey` in `rematch.yml`): while the Spin mode hunts, it
catches the first Pidgey it meets and levels it up to the strongest other party member (or to `pidgey_level`.)

With only one Pokémon, poison (Bug Catcher Wade has a Weedle) can end a rematch round with a blackout, which
costs half the money. With a second one standing, the starter can faint without that.

While it trains, the Pidgey is the first in the party and fights the wild Pokémon that the hunt would run away
from. Before a rematch round, and once it has caught up, the strongest one leads again.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo, EncounterValue, handle_encounter
from modules.gb_info import get_wild_encounters_for_gb_map
from modules.map_gb import MapKey
from modules.memory import read_symbol
from modules.modes._interface import BattleAction, BotModeError
from modules.pokemon_gen2 import DVs
from ._fly import swap_with_lead
from ._mart import count_poke_balls
from ._party import PartyMon, get_lead, get_party, is_usable_damaging_move
from ._pokecenter import heal_in_pokemon_center

PIDGEY = "Pidgey"
PIDGEY_LINE = {16: PIDGEY, 17: "Pidgeotto", 18: "Pidgeot"}
MAX_PARTY_SIZE = 6
# A Pidgey is only worth a few plain Poké Balls, and the hunt must keep some for a shiny.
MIN_BALLS_TO_CATCH = 10
BALLS_PER_PIDGEY = 5
# It trains where no wild Pokémon is further above its own level than this, and never fights one that is.
MAX_LEVELS_ABOVE = 2
# Below this HP percentage (or with a status problem) it is healed before it fights on.
MIN_HP_PERCENTAGE = 50


def find_partner(party: list[PartyMon], shiny_indexes: set[int]) -> PartyMon | None:
    """:return: The Pidgey to train. A shiny one is part of the collection and is left alone."""
    return next(
        (mon for mon in party if not mon.is_egg and mon.species in PIDGEY_LINE and mon.index not in shiny_indexes),
        None,
    )


def find_strongest(party: list[PartyMon], partner: PartyMon) -> PartyMon | None:
    others = [mon for mon in party if not mon.is_egg and mon.index != partner.index]
    # Among equals not another Pidgey: the two would take turns as the one in training.
    return max(others, key=lambda mon: (mon.level, mon.species not in PIDGEY_LINE), default=None)


def get_target_level(strongest: PartyMon) -> int:
    return min(strongest.level, context.config.rematch.pidgey_level)


def is_fit(mon: PartyMon) -> bool:
    return mon.hp_percentage >= MIN_HP_PERCENTAGE and mon.status == 0 and mon.has_usable_damaging_move()


def _shiny_indexes() -> set[int]:
    data = read_symbol("wPartyMons", size=0x30 * MAX_PARTY_SIZE)
    return {i for i in range(MAX_PARTY_SIZE) if DVs.from_bytes(data[i * 0x30 + 0x15 : i * 0x30 + 0x17]).is_shiny}


def _find_pair() -> tuple[PartyMon, PartyMon] | None:
    """:return: The Pidgey and the strongest other party member, if there are both."""
    party = get_party()
    partner = find_partner(party, _shiny_indexes())
    strongest = find_strongest(party, partner) if partner is not None else None
    return (partner, strongest) if strongest is not None else None


def _find_trainee() -> tuple[PartyMon, PartyMon] | None:
    """:return: As `_find_pair()`, but nothing if the user does not want that Pokémon (`avoided_pokemon`.)"""
    pair = _find_pair()
    avoided = context.config.battle.avoided_pokemon
    if pair is None or PIDGEY in avoided or PIDGEY_LINE[pair[0].species] in avoided:
        return None
    return pair


def _change_lead(mon: PartyMon, message: str) -> Generator[None, None, bool]:
    """:return: Whether it worked. If not, that is not worth stopping the hunt for."""
    console.print(f"[cyan]{message}[/]")
    try:
        yield from swap_with_lead(mon.index)
    except BotModeError as error:
        console.print(f"[yellow]{error} The order of the party stays as it is.[/]")
        return False
    return True


def _pidgey_leads_a_stronger_one(partner: PartyMon, strongest: PartyMon) -> bool:
    if get_lead().index != partner.index:
        return False
    if strongest.species in PIDGEY_LINE:
        # After a swap this one would be the Pidgey that leads, so with equal levels it would never end.
        return partner.level < strongest.level
    return partner.level <= strongest.level


def let_strongest_lead() -> Generator[None, None, bool]:
    """
    Puts the strongest one first if a Pidgey in training leads the party. This is for the rounds of all hunting
    modes, as Spin may have been stopped while it was training.

    :return: False if it should have been done, but did not work.
    """
    pair = _find_pair() if context.config.rematch.catch_pidgey else None
    if pair is None or not _pidgey_leads_a_stronger_one(*pair):
        return True
    return (yield from _change_lead(pair[1], "The strongest Pokémon leads the party again."))


class Partner:
    def __init__(self):
        self._enabled = False
        self._spot_map: MapKey | None = None
        # The highest level in the grass and the time of day it is for: the game has a list for each.
        self._highest_wild_level = 0
        self._levels_are_for: int | None = None

    def set_up(self, spot_map: MapKey, rounds_are_on: bool) -> None:
        """
        :param rounds_are_on: Whether the rematch round could be set up. It checks that this is Crystal and that
                              a Pokémon Center can be reached, which the training needs as well.
        """
        self._enabled = rounds_are_on and context.config.rematch.catch_pidgey
        if not self._enabled:
            return
        self._spot_map = spot_map
        self._levels_are_for = None
        if PIDGEY in context.config.battle.avoided_pokemon:
            return
        partner = find_partner(get_party(), _shiny_indexes())
        if partner is None and len(get_party()) < MAX_PARTY_SIZE:
            console.print("[cyan]The first Pidgey that shows up (not at night) will be caught as a second Pokémon.[/]")

    def _get_highest_wild_level(self) -> int:
        time_of_day = read_symbol("wTimeOfDay", size=1)[0]
        if self._levels_are_for != time_of_day:
            encounters, _ = get_wild_encounters_for_gb_map(self._spot_map)
            self._highest_wild_level = max((wild.max_level for wild in encounters.land_encounters), default=0)
            self._levels_are_for = time_of_day
        return self._highest_wild_level

    def _should_train(self, partner: PartyMon, strongest: PartyMon) -> bool:
        return (
            partner.level < get_target_level(strongest)
            and self._get_highest_wild_level() <= partner.level + MAX_LEVELS_ABOVE
            and any(is_usable_damaging_move(move) for move in partner.moves if move != 0)
        )

    # ---- between battles ----

    def next_step(self) -> Generator | None:
        """:return: What to do before the hunt goes on: heal the Pidgey, or change who leads the party."""
        pair = _find_trainee() if self._enabled else None
        if pair is None:
            return None
        partner, strongest = pair
        lead = get_lead()
        if not self._should_train(partner, strongest):
            return self._stop_training() if _pidgey_leads_a_stronger_one(partner, strongest) else None
        if not is_fit(partner):
            return heal_in_pokemon_center()
        if lead.index != partner.index:
            return self._start_training(partner, strongest)
        return None

    def _start_training(self, partner: PartyMon, strongest: PartyMon) -> Generator:
        message = f"Training Pidgey from level {partner.level} to {get_target_level(strongest)}."
        self._enabled = yield from _change_lead(partner, message)

    def _stop_training(self) -> Generator:
        self._enabled = yield from let_strongest_lead()

    @property
    def is_learning_a_move(self) -> bool:
        """:return: Whether the Pokémon that grew a level is the Pidgey in training (not e.g. the starter.)"""
        pair = _find_trainee() if self._enabled else None
        if pair is None or get_lead().index != pair[0].index:
            return False
        return read_symbol("wCurPartyMon", size=1)[0] == pair[0].index

    # ---- battles ----

    def on_wild_battle(self, encounter: EncounterInfo) -> BattleAction | None:
        """:return: What to do in a wild battle, or `None` to leave it to the hunt."""
        if not self._enabled:
            return None
        party = get_party()
        if find_partner(party, _shiny_indexes()) is None:
            is_wanted = encounter.pokemon.species.name == PIDGEY and len(party) < MAX_PARTY_SIZE
            if not is_wanted or count_poke_balls() < MIN_BALLS_TO_CATCH:
                return None
            if encounter.value is not EncounterValue.Trash or PIDGEY in context.config.battle.avoided_pokemon:
                # A shiny, a filter match or something the user does not want: that is up to the hunt.
                return None
            handle_encounter(encounter)
            return BattleAction.Catch
        pair = _find_trainee()
        if pair is None or not self._should_train(*pair):
            return None
        partner, _ = pair
        if encounter.pokemon.level > partner.level + MAX_LEVELS_ABOVE:
            # The list does not have everything that can show up, e.g. swarms.
            return None
        if get_lead().index != partner.index or not is_fit(partner):
            return None
        return handle_encounter(encounter, enable_auto_battle=True)
