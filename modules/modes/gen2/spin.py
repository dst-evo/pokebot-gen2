from typing import Callable, Generator

from modules.context import context
from modules.encounter import EncounterInfo
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.map_gb import get_current_position
from modules.gb_info import get_wild_encounters_for_gb_map
from ._fly import select_field_move, travel_to_location
from ._partner import BALLS_PER_PIDGEY, Partner
from ._party import get_party
from ._pokecenter import ensure_box_space
from ._rematch import UsesRematchRound
from ._rest import Rest
from ._storage import has_space_for_pokemon
from ._util import (
    WATER_COLLISIONS,
    assert_game_has_started,
    get_battle_mode,
    get_player_coordinates,
    get_surrounding_collisions,
    is_script_running,
    tile_can_have_encounters,
    wait_until_overworld_control,
)

OPPOSITE_DIRECTION = {"Left": "Right", "Right": "Left", "Up": "Down", "Down": "Up"}


SWEET_SCENT = 230


def sweet_scent_user(method: str, collision: int, can_walk: bool) -> int | None:
    """Return the party index for a field move, or None to walk."""
    if method == "spin":
        return None
    if context.rom.is_gen1:
        if method == "sweet_scent":
            raise BotModeError("Sweet Scent is only available in Gen 2.")
        return None
    water = collision in WATER_COLLISIONS
    encounters, _ = get_wild_encounters_for_gb_map(get_current_position()[0])
    rate = encounters.surf_encounter_rate if water else encounters.land_encounter_rate
    if not rate or not (water or tile_can_have_encounters(collision)):
        raise BotModeError("Stand on a tile with wild encounters before using Spin.")
    # At 25/256 the two means are close and walking has the lower median (see todo.md).
    if method == "fastest" and can_walk and rate >= 25:
        return None
    for mon in get_party():
        if not mon.is_egg and not mon.has_fainted and SWEET_SCENT in mon.moves:
            return mon.index
    if method == "sweet_scent" or not can_walk:
        raise BotModeError("Bring a conscious Pokémon that knows Sweet Scent.")
    return None


def use_sweet_scent(user: int) -> Generator:
    # The field move helper reads the game's remembered cursor before moving it.
    if not (yield from select_field_move("SWEET SCENT", user)):
        raise BotModeError("Could not select Sweet Scent in the party menu.")
    for frame in range(1000):
        if get_battle_mode():
            return
        if frame % 3 == 0:
            context.emulator.press_button("B")
        yield
    raise BotModeError("Sweet Scent did not start a wild battle. Check the tile and the party.")


def walk_back_and_forth(candidates: list[str], stop_condition: Callable[[], bool] | None = None) -> Generator:
    """
    Walks back and forth between the current tile and the neighbouring tile in the direction
    `candidates[0]` (switching to the next candidate if that turns out to be blocked), until
    `stop_condition` returns True.
    """
    candidates = list(candidates)
    # The player is kept walking by holding a direction. Gen 2 only updates the player's
    # coordinates once a step is complete and decides whether to take the next step right
    # after that, so switching the held direction as soon as the coordinates change makes
    # the player walk back and forth without stopping.
    direction = candidates[0]
    failed_attempts = 0
    while stop_condition is None or not stop_condition():
        yield from Gen2SpinMode._wait_until_player_can_move()
        if stop_condition is not None and stop_condition():
            break
        moved = yield from Gen2SpinMode._walk_until_step_completes(direction)
        if moved:
            failed_attempts = 0
            direction = OPPOSITE_DIRECTION[direction]
        elif get_battle_mode() == 0 and not is_script_running():
            # Something is in the way (an NPC, or the tile was not walkable after all.)
            # Try the next candidate direction.
            failed_attempts += 1
            if failed_attempts > 8:
                context.emulator.reset_held_buttons()
                raise BotModeError("The player seems to be stuck and cannot walk back and forth.")
            candidates.append(candidates.pop(0))
            direction = candidates[0]
    context.emulator.reset_held_buttons()


class Gen2SpinMode(UsesRematchRound, BotMode):
    """
    Wild encounter hunting in grass (or caves) for Gen 2.

    In Gen 3, turning on the spot is enough to trigger wild encounters. Gen 2 only rolls for
    an encounter once the player has completed a step onto an encounter tile (see `PlayerEvents`
    / `CheckTileEvent` in pokecrystal's `engine/overworld/events.asm`), so this mode walks back
    and forth between two neighbouring encounter tiles instead.

    It keeps the name 'Spin' because it fills the same role as the Gen 3 mode.

    With the rematch round turned on (`rematch.yml`, Crystal only), it leaves the spot to fight
    trainers who called for a rematch, to pick berries and to buy Poké Balls, then comes back. It
    also catches a Pidgey and trains it (see `_partner.py`.)
    """

    may_restart_after_error = True

    @staticmethod
    def name() -> str:
        return "Spin"

    # When the party and the PC box are full, this mode walks to a PC to switch boxes.
    handles_full_box = True

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def __init__(self):
        super().__init__()
        self._partner = Partner()
        self._rest: Rest | None = None
        self.catch_ball_limit: int | None = None

    @property
    def learns_moves_by_itself(self) -> bool:
        # `new_move: stop` is for the user's own Pokémon and must not end the hunt over the Pidgey.
        return self._partner.is_learning_a_move

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        self.catch_ball_limit = None
        if encounter is None or self.is_away_from_spot:
            return None
        action = self._partner.on_wild_battle(encounter)
        if action is BattleAction.Catch and not encounter.is_of_interest:
            self.catch_ball_limit = BALLS_PER_PIDGEY
        return action

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if read_symbol("wPartyCount", size=1)[0] == 0:
            raise BotModeError("You need at least one Pokémon in your party to hunt for wild encounters.")

        yield from self._wait_until_player_can_move()
        spot_map, spot_coordinates = self.hunting_spot = get_current_position()
        yield from self.rematch_round.set_up(spot_map)
        self._partner.set_up(spot_map, self.rematch_round.enabled)
        self._rest = Rest(spot_map, spot_coordinates)

        while True:
            if self.rematch_round.wants_to_start():
                yield from self.run_rematch_round(spot_map, spot_coordinates)
            elif (step := self._partner.next_step()) is not None:
                yield from step
                yield from travel_to_location(spot_map, spot_coordinates)
            elif self._rest.is_needed():
                yield from self._rest.take()

            yield from ensure_box_space((spot_map, spot_coordinates))
            yield from self._wait_until_player_can_move()

            collisions = get_surrounding_collisions()
            candidates = [
                direction
                for direction in ("Left", "Right", "Up", "Down")
                if tile_can_have_encounters(collisions[direction])
            ]
            user = sweet_scent_user(context.config.battle.encounter_method, collisions["Current"], bool(candidates))
            if user is not None:
                yield from use_sweet_scent(user)
                yield from self._wait_until_player_can_move()
                continue
            if not tile_can_have_encounters(collisions["Current"]):
                raise BotModeError("Please stand in tall grass (or inside a cave) before starting this mode.")
            if len(candidates) == 0:
                raise BotModeError("There is no other grass tile next to the player to walk back and forth on.")

            yield from walk_back_and_forth(candidates, stop_condition=self._should_leave_spot)

    def _should_leave_spot(self) -> bool:
        return (
            not has_space_for_pokemon()
            or self.rematch_round.wants_to_start()
            or self._partner.next_step() is not None
            or self._rest.is_needed()
        )

    @staticmethod
    def _wait_until_player_can_move() -> Generator:
        yield from wait_until_overworld_control()

    @staticmethod
    def _walk_until_step_completes(direction: str) -> Generator:
        """
        Holds a direction until the player's coordinates change, a battle/script starts, or
        it is clear that the player cannot move in that direction.

        :return: Whether the player completed a step.
        """
        start_position = get_player_coordinates()
        context.emulator.reset_held_buttons()
        context.emulator.hold_button(direction)
        for _ in range(40):
            yield
            if get_battle_mode() != 0 or is_script_running():
                context.emulator.reset_held_buttons()
                return False
            if get_player_coordinates() != start_position:
                return True
        context.emulator.reset_held_buttons()
        return False
