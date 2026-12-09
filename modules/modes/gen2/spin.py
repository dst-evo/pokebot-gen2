from typing import Generator

from modules.context import context
from modules.memory import GameState, game_has_started, get_game_state, read_symbol
from modules.modes._interface import BotMode, BotModeError
from ._storage import assert_space_for_pokemon
from ._util import (
    get_battle_mode,
    get_player_coordinates,
    get_surrounding_collisions,
    is_script_running,
    tile_can_have_encounters,
)

OPPOSITE_DIRECTION = {"Left": "Right", "Right": "Left", "Up": "Down", "Down": "Up"}


class Gen2SpinMode(BotMode):
    """
    Wild encounter hunting in grass (or caves) for Gen 2.

    In Gen 3, turning on the spot is enough to trigger wild encounters. Gen 2 only rolls for
    an encounter once the player has completed a step onto an encounter tile (see `PlayerEvents`
    / `CheckTileEvent` in pokecrystal's `engine/overworld/events.asm`), so this mode walks back
    and forth between two neighbouring encounter tiles instead.

    It keeps the name 'Spin' because it fills the same role as the Gen 3 mode.
    """

    @staticmethod
    def name() -> str:
        return "Spin"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def run(self) -> Generator:
        if read_symbol("wPartyCount", size=1)[0] == 0:
            raise BotModeError("You need at least one Pokémon in your party to hunt for wild encounters.")
        assert_space_for_pokemon()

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

        # The player is kept walking by holding a direction. Gen 2 only updates the player's
        # coordinates once a step is complete and decides whether to take the next step right
        # after that, so switching the held direction as soon as the coordinates change makes
        # the player walk back and forth without stopping.
        direction = candidates[0]
        failed_attempts = 0
        while True:
            yield from self._wait_until_player_can_move()
            moved = yield from self._walk_until_step_completes(direction)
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

    @staticmethod
    def _wait_until_player_can_move() -> Generator:
        while get_game_state() != GameState.OVERWORLD or get_battle_mode() != 0 or is_script_running():
            context.emulator.reset_held_buttons()
            yield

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
