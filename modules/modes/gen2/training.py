"""
Training (level grinding) for Gen 1 and Gen 2, the counterpart of the Gen 3 bot's 'Level Grind'
mode.

Stand in grass (or a cave) and start the mode. The bot walks back and forth there and fights the
wild Pokémon it meets with the first Pokémon in the party. When that Pokémon is low on HP (below
`hp_threshold` in `battle.yml`), has fainted or has run out of PP for its attacking moves, the
bot walks to the closest Pokémon Center, heals the party and walks back to the spot where the
mode was started.

Shiny Pokémon and Pokémon matching a custom catch filter are not fought: the bot switches to
manual mode for them, as in the other modes.

If the party and the active PC box are both full (so a shiny could not be caught), the bot
switches to a PC box with space at the Pokémon Center's PC (which saves the game) before
going back.

With the rematch round turned on (`rematch.yml`, Crystal only), it also leaves the spot to fight
trainers who called for a rematch and to buy Poké Balls.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.map_gb import get_current_position, get_gb_map
from modules.memory import game_has_started
from modules.modes._interface import BattleAction, BotMode, BotModeError
from ._fly import travel_to_location
from ._navigation import assert_pokemon_center_is_reachable, wait_until_player_can_move
from ._party import get_party, lead_needs_healing
from ._pokecenter import ensure_box_space, heal_in_pokemon_center
from ._rematch import UsesRematchRound
from ._storage import has_space_for_pokemon
from ._util import assert_game_has_started, get_surrounding_collisions, tile_can_have_encounters
from .spin import walk_back_and_forth


def training_target() -> int | None:
    """Eligible wild-battle trainee, with party order breaking level ties."""
    eligible = (
        mon
        for mon in get_party()
        if not mon.is_egg
        and not mon.has_fainted
        and mon.hp_percentage >= context.config.battle.hp_threshold
        and mon.has_usable_damaging_move()
    )
    target = min(eligible, key=lambda mon: (mon.level, mon.index), default=None)
    return None if target is None else target.index


def needs_training_heal() -> bool:
    if context.config.battle.training_strategy == "lowest_level":
        return training_target() is None
    return lead_needs_healing()


class Gen2TrainingMode(UsesRematchRound, BotMode):
    # When the party and the PC box are full, this mode walks to a PC to switch boxes.
    handles_full_box = True

    @staticmethod
    def name() -> str:
        return "Training"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def __init__(self):
        super().__init__()
        self._needs_healing = False
        self.training_target = None

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if encounter is None:
            return None
        action = handle_encounter(encounter, enable_auto_battle=True)
        self.training_target = None
        if action is BattleAction.Fight:
            if self._needs_healing or needs_training_heal():
                return BattleAction.RunAway
            if context.config.battle.training_strategy == "lowest_level":
                self.training_target = training_target()
        return action

    def on_battle_ended(self, outcome) -> None:
        if needs_training_heal():
            self._needs_healing = True

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        party = [mon for mon in get_party() if not mon.is_egg]
        if len(party) == 0:
            raise BotModeError("You need at least one Pokémon in your party to train.")
        if (
            context.config.battle.training_strategy == "lead"
            and not party[0].has_usable_damaging_move()
            and party[0].current_hp > 0
        ):
            raise BotModeError(
                "The first Pokémon in your party has no attacking move that the bot may use "
                "(see `banned_moves` in `battle.yml`.)"
            )

        yield from wait_until_player_can_move()
        spot_map, spot_coordinates = self.hunting_spot = get_current_position()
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
        yield from assert_pokemon_center_is_reachable()

        console.print(f"[cyan]Training at {get_gb_map(spot_map).name} {spot_coordinates}.[/]")
        self._needs_healing = needs_training_heal()
        yield from self.rematch_round.set_up(spot_map)

        while True:
            if self.rematch_round.wants_to_start():
                # The round heals the party if needed, and the loop walks back to the spot.
                yield from self.rematch_round.run()
                self._needs_healing = False
            if self._needs_healing or needs_training_heal():
                yield from heal_in_pokemon_center()
                if needs_training_heal():
                    raise BotModeError("No eligible trainee after healing. Check the party and banned moves.")
                self._needs_healing = False
            if not has_space_for_pokemon():
                yield from ensure_box_space((spot_map, spot_coordinates))
            else:
                yield from travel_to_location(spot_map, spot_coordinates)
            self.rematch_round.finish()
            yield from walk_back_and_forth(candidates, stop_condition=self._should_leave_spot)

    def _should_leave_spot(self) -> bool:
        return self._needs_healing or not has_space_for_pokemon() or self.rematch_round.wants_to_start()
