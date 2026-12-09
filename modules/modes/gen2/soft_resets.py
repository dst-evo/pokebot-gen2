from typing import Generator

from modules.battle_state import EncounterType
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.memory import game_has_started
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen2 import get_party_gen2
from ._soft_reset import get_party_count, mash_button, soft_reset_to_overworld
from ._util import get_battle_mode

# How long to keep pressing A after loading the save before giving up. Most events start
# within a few seconds; this leaves room for longer dialogue before a gift or battle.
MAX_FRAMES_UNTIL_SOMETHING_HAPPENS = 60 * 60


class Gen2SoftResetsMode(BotMode):
    """
    Soft resets for a gift Pokémon (starters, the Odd Egg, ...) or a stationary Pokémon
    (Sudowoodo, Lapras, Snorlax, Suicune, Ho-Oh, Lugia, ...) in Pokémon Crystal.

    Save the game right in front of the Pokémon (or the person giving it away), facing it,
    so that pressing A repeatedly gets to the Pokémon. Each reset continues from the save,
    presses A until either a battle starts or a Pokémon is added to the party, and checks
    whether it is shiny. If not, the game is reset.
    """

    @staticmethod
    def name() -> str:
        return "Soft Resets"

    @staticmethod
    def is_selectable() -> bool:
        return game_has_started()

    def __init__(self):
        super().__init__()
        self._battle_encounter_handled = False

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        self._battle_encounter_handled = True
        if encounter is not None and encounter.is_of_interest:
            return handle_encounter(encounter, disable_auto_catch=True)
        # The battle listener logs the encounter. Doing nothing here leaves the battle alone
        # until the mode resets the game.
        return BattleAction.CustomAction

    def run(self) -> Generator:
        while context.bot_mode != "Manual":
            yield from soft_reset_to_overworld()

            party_count_after_loading = get_party_count()
            self._battle_encounter_handled = False

            frame = 0
            while True:
                frame += 1
                if frame > MAX_FRAMES_UNTIL_SOMETHING_HAPPENS:
                    context.emulator.reset_held_buttons()
                    raise BotModeError(
                        "No battle started and no Pokémon was received. Save the game facing the "
                        "Pokémon (or the person giving it away) and start this mode again."
                    )

                if get_battle_mode() != 0:
                    # Stop pressing A so that nothing gets selected in the battle menu, and let
                    # the battle listener check the opponent.
                    context.emulator.reset_held_buttons()
                    while not self._battle_encounter_handled:
                        yield
                    break

                if get_party_count() > party_count_after_loading:
                    # The Pokémon is added to the party before the game asks for a nickname, so
                    # it can be checked right away.
                    context.emulator.reset_held_buttons()
                    yield from self._check_gift_pokemon()
                    break

                mash_button("A", frame)
                yield

    @staticmethod
    def _check_gift_pokemon() -> Generator:
        # Give the game a frame to finish writing the party struct.
        yield
        gift = get_party_gen2()[-1]
        encounter = EncounterInfo.create(gift, EncounterType.Gift)
        # This logs the encounter and, if it is shiny (or matches a custom filter), creates a
        # save state and switches to manual mode, which ends this mode.
        handle_encounter(encounter, disable_auto_catch=True, do_not_log_battle_action=True)
