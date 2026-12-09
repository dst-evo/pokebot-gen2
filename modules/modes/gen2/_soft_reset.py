import random
from typing import Generator

from modules.context import context
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BotModeError
from ._util import get_battle_mode, is_script_running, player_is_standing_still, wait_frames

# The intro and title screen take about 10 seconds. If the game has not loaded the save by
# then, it is most likely sitting in the main menu without a save game (only NEW GAME.)
MAX_FRAMES_UNTIL_SAVE_IS_LOADED = 60 * 60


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
        mash_button("A", frame)
        yield
    yield from wait_frames(5)


def get_party_count() -> int:
    return read_symbol("wPartyCount", size=1)[0]
