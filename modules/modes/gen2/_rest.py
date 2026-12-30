"""
Looks after the first Pokémon in the party during a hunt. It takes part in every battle that the bot runs away from,
so sooner or later an opponent, poison or a lack of PP would make running away impossible.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, MapKey, NoPathFound, get_current_position, over_frames, search_path
from modules.modes._interface import BotModeError
from ._fly import travel_to_location
from ._navigation import current_node, find_pokemon_center_destination, path_length_to
from ._party import PartyMon, get_lead, get_party, is_usable_damaging_move
from ._pokecenter import heal_in_pokemon_center


def is_worn_out(mon: PartyMon) -> bool:
    """:return: Whether it should not go on without a visit to a Pokémon Center, which would help."""
    return is_weak(mon) or mon.status != 0 or _has_run_out_of_pp(mon)


def is_weak(mon: PartyMon) -> bool:
    return mon.has_fainted or mon.hp_percentage < context.config.battle.hp_threshold


def _has_run_out_of_pp(mon: PartyMon) -> bool:
    # Some hunts are led by a Pokémon that never had an attack, which no nurse can change.
    return not mon.has_usable_damaging_move() and any(is_usable_damaging_move(move) for move in mon.moves if move != 0)


class Rest:
    def __init__(self, spot_map: MapKey, spot_coordinates: Coordinates):
        self._spot = (spot_map, spot_coordinates)
        # Only looked up once it is needed, because it takes a while.
        self._is_reachable: bool | None = None

    def is_needed(self) -> bool:
        """
        :return: Whether the hunt should be interrupted to heal the party, or for a safe stop because that is not
                 possible.
        """
        if self._is_somewhere_else():
            return True
        lead = get_lead()
        if lead is None or not is_worn_out(lead):
            return False
        return self._is_reachable is not False or self._must_stop(lead)

    def _is_somewhere_else(self) -> bool:
        """After a lost battle, the player wakes up at the last Pokémon Center. The spot itself can cross a border."""
        if get_current_position()[0] == self._spot[0]:
            return False
        return path_length_to(lambda node: (node.map, node.coordinates) == self._spot, max_cost=3) is None

    @staticmethod
    def _must_stop(lead: PartyMon) -> bool:
        """Without a Pokémon Center, the hunt goes on for as long as somebody can stand up to a wild Pokémon."""
        return is_weak(lead) and not any(not mon.is_egg and not is_worn_out(mon) for mon in get_party())

    def take(self) -> Generator:
        """
        Heals the party and goes back to the hunting spot.

        :raises BotModeError: if there is no way to a Pokémon Center and back, and going on would be dangerous.
        """
        lead = get_lead()
        if lead is not None and is_worn_out(lead):
            if not (yield from self._can_get_there_and_back()):
                if self._must_stop(lead):
                    raise BotModeError(
                        "The first Pokémon in the party is too weak to go on, and there is no way on foot to a Pokémon "
                        "Center and back. Heal it in Manual."
                    )
                console.print(
                    "[yellow]The first Pokémon in the party should be healed, but there is no way on foot to a Pokémon "
                    "Center and back. The hunt goes on for now.[/]"
                )
                return
            yield from heal_in_pokemon_center()
        yield from travel_to_location(*self._spot)

    def _can_get_there_and_back(self) -> Generator[None, None, bool]:
        if self._is_reachable is None:
            start = current_node()
            try:
                path = yield from over_frames(
                    search_path(start, find_pokemon_center_destination, avoid_encounters=True)
                )
                center = path[-1].to if path else start
                way_back = search_path(
                    center, lambda node: (node.map, node.coordinates) == self._spot, avoid_encounters=True
                )
                yield from over_frames(way_back)
                self._is_reachable = True
            except NoPathFound:
                self._is_reachable = False
        return self._is_reachable
