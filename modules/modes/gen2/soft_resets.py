from typing import Generator, TYPE_CHECKING

from modules.battle_state import EncounterType
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.memory import game_has_started
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen1 import get_party_gen1
from modules.pokemon_gen2 import get_party_gen2
from ._soft_reset import mash_button, soft_reset_to_overworld
from ._stats_screen import check_gift_on_stats_screen
from ._storage import (
    PARTY_SIZE,
    active_box_records,
    assert_space_for_pokemon,
    get_current_box_count,
    get_new_box_pokemon,
    get_party_count,
)
from ._util import get_battle_mode, get_gen1_facing_direction, turn_gen1_player

if TYPE_CHECKING:
    from modules.pokemon import Pokemon

# How long to keep pressing A after loading the save before giving up. Most events start
# within a few seconds; this leaves room for longer dialogue before a gift or battle.
MAX_FRAMES_UNTIL_SOMETHING_HAPPENS = 60 * 60
# Gen 1 gifts tend to come after more dialogue (the Yellow starter takes about 50 seconds.)
MAX_FRAMES_UNTIL_SOMETHING_HAPPENS_GEN1 = 2 * 60 * 60

# See `_check_gift_pokemon()`.
MAX_FRAMES_UNTIL_GIFT_IS_COMPLETE = 120
# Gen 1 adds the Pokémon to the party list, then shows 'X received Y!' and only fills in its
# data once that text has been confirmed. B is pressed meanwhile, which also answers NO if
# the game asks for a nickname.
MAX_FRAMES_UNTIL_GIFT_IS_COMPLETE_GEN1 = 20 * 60
FRAMES_GIFT_DATA_MUST_BE_UNCHANGED = 10


class Gen2SoftResetsMode(BotMode):
    """
    Soft resets for a gift Pokémon (starters, the Odd Egg, ...) or a stationary Pokémon
    (Sudowoodo, Lapras, Snorlax, Suicune, Ho-Oh, Lugia, ...) in Pokémon Crystal, Gold and Silver.

    Save the game right in front of the Pokémon (or the person giving it away), facing it,
    so that pressing A repeatedly gets to the Pokémon. (In Gen 1, which turns the player
    around when loading a save, start the mode while still facing it.) Each reset continues from the save,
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
        # Gen 1 always faces the player down after loading a save (see `MainMenu` in
        # pokeyellow), so the direction the player faces now is turned to after every reset.
        facing_direction = get_gen1_facing_direction() if context.rom.is_gen1 else None

        while context.bot_mode != "Manual":
            yield from soft_reset_to_overworld()
            if facing_direction is not None:
                yield from turn_gen1_player(facing_direction)

            assert_space_for_pokemon(in_saved_game=True)
            party_count_after_loading = get_party_count()
            box_count_after_loading = get_current_box_count()
            previous_box = active_box_records() if party_count_after_loading == PARTY_SIZE else ()
            self._battle_encounter_handled = False

            frame = 0
            while True:
                frame += 1
                max_frames = (
                    MAX_FRAMES_UNTIL_SOMETHING_HAPPENS_GEN1
                    if context.rom.is_gen1
                    else MAX_FRAMES_UNTIL_SOMETHING_HAPPENS
                )
                if frame > max_frames:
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
                    yield from self._check_gift_pokemon(in_box=False)
                    break

                if get_current_box_count() > box_count_after_loading:
                    # The party was full, so the gift went to the PC ('X was sent to BILL's PC.')
                    context.emulator.reset_held_buttons()
                    yield from self._check_gift_pokemon(in_box=True, previous_box=previous_box)
                    break

                mash_button("A", frame)
                yield

    @staticmethod
    def _check_gift_pokemon(in_box: bool, previous_box: tuple[bytes, ...] = ()) -> Generator:
        gift = yield from read_gift_pokemon_when_complete(in_box, previous_box)
        if gift is None:
            raise BotModeError(
                "Could not identify the received Pokémon. Check the party or PC in Manual before resetting."
            )
        if not in_box and not context.rom.is_gen1 and not gift.is_egg:
            yield from check_gift_on_stats_screen(get_party_count() - 1, gift.is_shiny)
        encounter = EncounterInfo.create(gift, EncounterType.Gift)
        # This logs the encounter and, if it is shiny (or matches a custom filter), creates a
        # save state and switches to manual mode, which ends this mode.
        handle_encounter(encounter, disable_auto_catch=True, do_not_log_battle_action=True)


def read_gift_pokemon_when_complete(
    in_box: bool, previous_box: tuple[bytes, ...] = ()
) -> Generator[None, None, "Pokemon | None"]:
    """
    Waits for a Pokémon that has just been added to the party (or, with `in_box`, to the current PC
    box) to be complete, and returns it.

    The game increases the party/box count before it fills in the Pokémon's data, and calculating
    the stats takes more than a frame. So this waits until the data has stopped changing (and, for
    the party, until the stats are filled in.)

    :return: The Pokémon, or `None` if its data did not turn out valid.
    """

    def read_gift():
        if in_box:
            return get_new_box_pokemon(previous_box)
        party = get_party_gen1() if context.rom.is_gen1 else get_party_gen2()
        return party[-1] if party else None

    is_gen1 = context.rom.is_gen1
    previous_data = None
    unchanged_frames = 0
    max_frames = MAX_FRAMES_UNTIL_GIFT_IS_COMPLETE_GEN1 if is_gen1 else MAX_FRAMES_UNTIL_GIFT_IS_COMPLETE
    for frame in range(max_frames):
        if is_gen1:
            mash_button("B", frame)
        yield
        gift = read_gift()
        if gift is None:
            previous_data = None
            unchanged_frames = 0
            continue
        data = gift.data
        stats_complete = gift.is_valid and (
            in_box or (gift.stats is not None and min(gift.stats.__dict__.values()) > 0)
        )
        unchanged_frames = unchanged_frames + 1 if data == previous_data else 0
        previous_data = data
        if stats_complete and unchanged_frames >= FRAMES_GIFT_DATA_MUST_BE_UNCHANGED:
            context.emulator.reset_held_buttons()
            return gift
    context.emulator.reset_held_buttons()
    return None
