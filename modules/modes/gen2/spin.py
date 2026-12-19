from typing import Callable, Generator

from modules.context import context
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BotMode, BotModeError
from modules.map_gb import get_current_position
from ._navigation import navigate_to_location
from ._pokecenter import change_box_at_pc
from ._rematch import UsesRematchRound
from ._storage import has_space_for_pokemon
from ._util import (
    assert_game_has_started,
    get_battle_mode,
    get_player_coordinates,
    get_surrounding_collisions,
    is_script_running,
    tile_can_have_encounters,
    wait_until_overworld_control,
)

OPPOSITE_DIRECTION = {"Left": "Right", "Right": "Left", "Up": "Down", "Down": "Up"}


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
    trainers who called for a rematch and to buy Poké Balls, then comes back.
    """

    @staticmethod
    def name() -> str:
        return "Spin"

    # When the party and the PC box are full, this mode walks to a PC to switch boxes.
    handles_full_box = True

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if read_symbol("wPartyCount", size=1)[0] == 0:
            raise BotModeError("You need at least one Pokémon in your party to hunt for wild encounters.")

        yield from self._wait_until_player_can_move()
        spot_map, spot_coordinates = get_current_position()
        self.rematch_round.set_up(spot_map)

        while True:
            if self.rematch_round.wants_to_start():
                yield from self.run_rematch_round(spot_map, spot_coordinates)

            if not has_space_for_pokemon():
                # Walk to a Pokémon Center's PC, switch to a box with space and come back.
                yield from change_box_at_pc()
                yield from navigate_to_location(spot_map, spot_coordinates)
                yield from self._wait_until_player_can_move()

            collisions = get_surrounding_collisions()
            if not tile_can_have_encounters(collisions["Current"]):
                raise BotModeError("Please stand in tall grass (or inside a cave) before starting this mode.")

            candidates = [
                direction
                for direction in ("Left", "Right", "Up", "Down")
                if tile_can_have_encounters(collisions[direction])
            ]
            if len(candidates) == 0:
                raise BotModeError("There is no other grass tile next to the player to walk back and forth on.")

            yield from walk_back_and_forth(candidates, stop_condition=self._should_leave_spot)

    def _should_leave_spot(self) -> bool:
        return not has_space_for_pokemon() or self.rematch_round.wants_to_start()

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
