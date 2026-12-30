from typing import Generator

from modules.context import context
from modules.map_gb import Direction, get_current_position
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BotMode, BotModeError
from modules.pokemon_gen2 import get_party_gen2
from ._pokecenter import ensure_box_space
from ._soft_reset import mash_button
from ._rematch import UsesRematchRound
from ._util import (
    assert_game_has_started,
    get_battle_mode,
    get_surrounding_collisions,
    is_phone_call_active,
    is_script_running,
    wait_until_overworld_control,
)

MOVE_HEADBUTT = 0x1D
# `COLL_HEADBUTT_TREE` in pokecrystal's `constants/collision_constants.asm`.
COLLISION_HEADBUTT_TREE = 0x15

# Every tree has at least a 10% chance of an encounter (see `GetTreeMon` in pokecrystal's
# `engine/events/treemons.asm`), so this many misses in a row means the map has no tree
# Pokémon at all.
MAX_HEADBUTTS_WITHOUT_ENCOUNTER = 100

# `wPlayerDirection` (masked with $0C) to the names used by `get_surrounding_collisions()`.
FACING_DIRECTIONS = {0x00: "Down", 0x04: "Up", 0x08: "Left", 0x0C: "Right"}


def get_facing_direction() -> str:
    return FACING_DIRECTIONS[read_symbol("wPlayerDirection", size=1)[0] & 0x0C]


def party_knows_move(move_id: int) -> bool:
    # `is_egg` is only set on party Pokémon once the notifications groundwork is merged.
    return any(move_id in pokemon.move_ids and not getattr(pokemon, "is_egg", False) for pokemon in get_party_gen2())


class Gen2HeadbuttMode(UsesRematchRound, BotMode):
    """
    Headbutts the tree in front of the player over and over.

    In Crystal, how likely a tree is to have a Pokémon depends on the tree's position and the
    player's Trainer ID (10%, 50% or 80%), but a tree can be headbutted any number of times.
    Wild Pokémon are handled by the battle listener (non-shinies are run from).

    With the rematch round turned on (`rematch.yml`, Crystal only), it leaves the tree to fight
    trainers who called for a rematch and to buy Poké Balls, then comes back and faces it again.
    """

    may_restart_after_error = True

    handles_full_box = True

    @staticmethod
    def name() -> str:
        return "Headbutt"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if not party_knows_move(MOVE_HEADBUTT):
            raise BotModeError("None of your party Pokémon knows Headbutt.")

        yield from self._wait_until_player_can_move()
        if get_surrounding_collisions()[get_facing_direction()] != COLLISION_HEADBUTT_TREE:
            raise BotModeError("The player needs to face a tree that can be headbutted.")
        spot_map, spot_coordinates = self.hunting_spot = get_current_position()
        facing = Direction[get_facing_direction()]
        yield from self.rematch_round.set_up(spot_map)

        headbutts_without_encounter = 0
        while True:
            yield from self._wait_until_player_can_move()
            if self.rematch_round.wants_to_start():
                yield from self.run_rematch_round(spot_map, spot_coordinates, facing)
            yield from ensure_box_space()
            had_encounter = yield from self._headbutt_once()
            if had_encounter is None:
                continue
            if had_encounter:
                headbutts_without_encounter = 0
            else:
                headbutts_without_encounter += 1
                if headbutts_without_encounter >= MAX_HEADBUTTS_WITHOUT_ENCOUNTER:
                    raise BotModeError(
                        f"Headbutted {MAX_HEADBUTTS_WITHOUT_ENCOUNTER} times without an encounter. "
                        "There seem to be no Pokémon in the trees on this map."
                    )

    @staticmethod
    def _wait_until_player_can_move() -> Generator:
        yield from wait_until_overworld_control()

    @staticmethod
    def _headbutt_once() -> Generator:
        """
        Presses A in front of the tree. That asks 'Want to HEADBUTT it?' with YES selected,
        so pressing A again headbutts. A battle (handled by the battle listener) or 'Nope.
        Nothing...' follows.

        :return: Whether a battle started, or `None` if a phone call came in before the headbutt.
        """
        frame = 0
        while not is_script_running():
            frame += 1
            if frame > 60:
                raise BotModeError("Pressing A in front of the tree did nothing.")
            mash_button("A", frame)
            yield
        if is_phone_call_active():
            yield from wait_until_overworld_control()
            return None

        frame = 0
        while is_script_running() and get_battle_mode() == 0:
            frame += 1
            mash_button("A", frame)
            yield
        context.emulator.reset_held_buttons()
        return get_battle_mode() != 0
