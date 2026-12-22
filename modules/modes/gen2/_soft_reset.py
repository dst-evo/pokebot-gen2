import random
from typing import Generator

from modules.context import context
from modules.files import get_rng_state_history, save_rng_state_history
from modules.map_gb import Coordinates, Direction, MapKey, get_current_position
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BotModeError
from ._navigation import get_facing_direction
from ._pokecenter import ensure_box_space
from ._storage import assert_space_for_pokemon, has_space_for_pokemon
from ._util import get_battle_mode, is_script_running, player_is_standing_still, turn_gen1_player, wait_frames

# Crystal's RNG state is two bytes (`hRandomAdd`, `hRandomSub`), so there are only 65,536 of
# them. Once most have been seen, waiting for an unseen one takes longer and longer, so the
# history starts over (see `wait_for_unique_rng_state()`.)
RNG_STATE_COUNT = 0x10000
MAX_RNG_HISTORY_SIZE = RNG_STATE_COUNT * 15 // 16

# Crystal's `Random` adds/subtracts the divider register (which counts CPU cycles) to/from its
# state, and two calls in a row (like the ones that pick DVs) see almost the same divider value.
# So the DVs depend on both the RNG state and how many cycles have passed since the reset. The
# divider moves by about 18.3 per frame, so a random wait of up to 255 frames in the overworld
# makes every divider value about equally likely.
MAX_RANDOM_OVERWORLD_DELAY = 255

# The intro and title screen take about 10 seconds. If the game has not loaded the save by
# then, it is most likely sitting in the main menu without a save game (only NEW GAME.)
MAX_FRAMES_UNTIL_SAVE_IS_LOADED = 60 * 60


class ResetHunt:
    """Only the first load may start a PC trip. Never reset from a menu or an unconfirmed save."""

    handles_full_box = False
    _reset_target: tuple[tuple[MapKey, Coordinates], Direction] | None = None

    def load_reset_target(self, facing_direction: str | None = None) -> Generator:
        while True:
            yield from soft_reset_to_overworld()
            location = get_current_position()
            if self._reset_target is not None and location != self._reset_target[0]:
                raise BotModeError("The loaded position changed. Check the saved target in Manual.")
            if facing_direction is not None:
                # Gen 1 always faces down after loading, even when saved facing a target.
                yield from turn_gen1_player(facing_direction)
                if get_current_position() != location or get_facing_direction().name != facing_direction:
                    raise BotModeError("Could not face the target from the saved position.")
            position = (location, get_facing_direction())
            if self._reset_target is not None:
                if position != self._reset_target:
                    raise BotModeError("The loaded position or direction changed. Check the saved target in Manual.")
                break
            self._reset_target = position
            if has_space_for_pokemon() or not context.config.battle.switch_box_before_resets:
                break
            self.handles_full_box = True
            try:
                yield from ensure_box_space(before_reset=True)
            finally:
                self.handles_full_box = False
            # Load the new save to verify the target and storage before pressing A.
        assert_space_for_pokemon(in_saved_game=True)


def mash_button(button: str, frame: int) -> None:
    """
    Gen 2 reacts to a button being newly pressed, so holding it does not advance text. This
    presses the button on every third frame and releases it in between.

    Some menus (the main menu, for one) only look at the joypad every other frame, so a
    pattern with an even period could keep missing them. A period of 3 makes the presses
    land on both even and odd frames.
    """
    if frame % 3 == 0:
        context.emulator.press_button(button)


def soft_reset_to_overworld() -> Generator:
    """
    Resets the game, waits a random amount of time and then continues from the saved game.

    Crystal's random number generator is reseeded from the hardware divider register, which
    keeps running all the time. Waiting a random number of frames on the title screen means
    the save is loaded (and everything after it happens) at a different point in time, which
    gives a different result each reset.

    Ends once the save has been loaded and the player is in the overworld. If the game shows
    a message after loading (e.g. the clock has been reset), that is not dismissed here.
    """
    context.emulator.reset_held_buttons()
    context.emulator.reset()
    yield

    # Do not press anything during the first part of the intro, so that the random delay
    # actually shifts when the title screen is left.
    yield from wait_frames(random.randint(60, 360))

    yield from continue_saved_game()

    # See `wait_for_unique_rng_state()`.
    yield from wait_frames(random.randint(0, MAX_RANDOM_OVERWORLD_DELAY))
    yield from wait_for_unique_rng_state()


def continue_saved_game() -> Generator:
    """Continue from the title screen, including after the Hall of Fame's automatic reset."""
    frame = 0
    while not game_has_started():
        frame += 1
        if frame > MAX_FRAMES_UNTIL_SAVE_IS_LOADED:
            raise BotModeError("Could not load the saved game after resetting. Is there a save?")
        # A skips the intro, leaves the title screen, picks CONTINUE and confirms the
        # player summary in the main menu.
        mash_button("A", frame)
        yield

    # `game_has_started()` becomes true as soon as the save is loaded, which happens while the
    # 'continue' summary is still on screen. The overworld is ready once the screen has faded in
    # and nothing is running.
    frame = 0
    while not (get_battle_mode() == 0 and not is_script_running() and player_is_standing_still()):
        frame += 1
        if frame > MAX_FRAMES_UNTIL_SAVE_IS_LOADED:
            raise BotModeError("Could not return to the overworld after continuing.")
        mash_button("A", frame)
        yield
    yield from wait_frames(5)


def get_rng_state() -> int:
    return int.from_bytes(read_symbol("hRandomAdd", size=1) + read_symbol("hRandomSub", size=1), "big")


def wait_for_unique_rng_state() -> Generator:
    """
    Waits in the overworld until the RNG is in a state that no earlier reset has started from.

    Everything the emulator does follows from the buttons it is given, so a reset only gives a
    different result if the timing of the inputs is different. A random delay on the title
    screen alone only gives a few hundred different timings, and many soft resets ended up with
    the same DVs. The game updates its RNG state from the divider register in every frame, so
    waiting one more frame moves it to a new state.

    This is the same approach as `wait_for_unique_rng_value()` in Gen 3: the states that resets
    started from are stored in the profile's `soft_reset_frames.json`, and the bot waits until
    the current state is not one of them.
    """
    rng_history = get_rng_state_history()
    if len(rng_history) >= MAX_RNG_HISTORY_SIZE:
        rng_history = set()

    context.message = "Waiting for a unique frame before continuing..."
    rng_state = get_rng_state()
    while rng_state in rng_history:
        yield
        rng_state = get_rng_state()
    context.message = ""

    rng_history.add(rng_state)
    save_rng_state_history(rng_history)
