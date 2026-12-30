from typing import Generator

from modules.battle_state import EncounterType
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.memory import game_has_started
from modules.modes._interface import BattleAction, BotMode, BotModeError
from ._soft_reset import ResetHunt, mash_button
from ._util import assert_game_has_started, get_battle_mode, is_script_running, wait_for_battle_listener
from .headbutt import party_knows_move

MOVE_ROCK_SMASH = 0xF9

# Smashing a rock takes a few seconds (text, the screen shaking and the rock crumbling.)
MAX_FRAMES_FOR_ONE_ROCK = 30 * 60

# A smashed rock leads to a battle 40% of the time (`RockMonEncounter`), so 30 misses in a
# row (a 0.02% chance) means that something else is in front of the player.
MAX_RESETS_WITHOUT_ENCOUNTER = 30


class Gen2RockSmashMode(ResetHunt, BotMode):
    """
    Smashes a rock for a chance at a wild Pokémon, then soft resets to get the rock back.

    Save the game facing a breakable rock on a map that has Rock Smash encounters (Cianwood
    City, Route 40, the Violet City entrance of Dark Cave, Slowpoke Well B1F). Each time the
    game is reset, the rock is smashed, which leads to a battle 40% of the time.
    """

    @staticmethod
    def name() -> str:
        return "Rock Smash"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def __init__(self):
        super().__init__()
        self._battle_encounter_handled = False

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        self._battle_encounter_handled = True
        if encounter is None:
            return BattleAction.CustomAction
        # Wild encounters on the PC trip are ordinary route encounters.
        if not self.handles_full_box:
            encounter.type = EncounterType.RockSmash
        if encounter.is_of_interest:
            return handle_encounter(encounter, disable_auto_catch=True)
        if self.handles_full_box:
            return BattleAction.RunAway
        # Leave the battle alone; the game is reset afterwards.
        return BattleAction.CustomAction

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if not party_knows_move(MOVE_ROCK_SMASH):
            raise BotModeError("None of your party Pokémon knows Rock Smash.")

        resets_without_encounter = 0
        while context.bot_mode != "Manual":
            if resets_without_encounter >= MAX_RESETS_WITHOUT_ENCOUNTER:
                raise BotModeError(
                    f"No Pokémon appeared after smashing the rock {MAX_RESETS_WITHOUT_ENCOUNTER} times. Save the "
                    "game facing a breakable rock on a map with Rock Smash encounters."
                )
            resets_without_encounter += 1

            yield from self.load_reset_target()
            self._battle_encounter_handled = False

            # Talking to the rock asks 'Want to use ROCK SMASH?' with YES selected. Pressing A
            # through that ends either in a battle or with the player in control again.
            frame = 0
            script_has_started = False
            while True:
                frame += 1
                if frame > MAX_FRAMES_FOR_ONE_ROCK:
                    context.emulator.reset_held_buttons()
                    raise BotModeError("Could not smash the rock. Save the game facing a breakable rock.")

                if get_battle_mode() != 0:
                    context.emulator.reset_held_buttons()
                    yield from wait_for_battle_listener(lambda: self._battle_encounter_handled)
                    resets_without_encounter = 0
                    break

                if is_script_running():
                    script_has_started = True
                elif script_has_started:
                    # The rock is gone and no Pokémon appeared.
                    break
                elif frame > 120:
                    context.emulator.reset_held_buttons()
                    raise BotModeError("Pressing A did nothing. Save the game facing a breakable rock.")

                mash_button("A", frame)
                yield
