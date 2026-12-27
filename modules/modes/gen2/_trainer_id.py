"""
Starting a new game of Pokémon Crystal with a chosen trainer ID (`trainer_id` in `new_game.yml`.)

A few frames after NEW GAME is chosen, long before the first question, the game copies `hRandomSub` and,
a frame later, `hRandomAdd` into `wPlayerID` (see `_ResetWRAM` in pokecrystal's
`engine/menus/intro_menu.asm`.) Both change on every frame, but only depend on when that frame is. So
while the main menu is open, the emulator tries out which ID a press of A would give and goes back,
and the bot presses A once it is the right one.

The menu only reads the buttons on every fourth frame, so the presses on the frames up to the next one all
give the same ID and are tried out only once.
"""

from typing import Generator, NamedTuple

from modules.context import context
from modules.memory import read_symbol
from ._util import tap_and_wait

# How long A is held. The main menu does not read the joypad on every frame.
PRESS_FRAMES = 4
# NEW GAME picks the player ID a few frames after it is chosen, long before the first question.
FRAMES_UNTIL_PLAYER_ID = 30

# This many frames have 16,384 different presses. Measured on Crystal 1.0, they gave about 14,500 different IDs
# (22% of all), with slightly fewer new ones the longer it went on. Another reset (at another time) gives other
# IDs: four of them reached 63% together, as many as if each picked its 22% at random.
FRAMES_PER_MENU_VISIT = 0x10000
# At 22% each, all of these miss the ID about once in 20,000 searches, so then something else is wrong.
MAX_MENU_VISITS = 40
FRAMES_BETWEEN_MESSAGES = 256


def read_trainer_id() -> int:
    return int.from_bytes(read_symbol("wPlayerID", size=2), "big")


class NewGamePreview(NamedTuple):
    # `None` if no ID was picked.
    trainer_id: int | None
    # For how many more frames a press of A gives the same ID, as the menu has not read the buttons yet.
    frames_with_same_result: int


def preview_new_game() -> NewGamePreview:
    """
    :return: What a press of A would give now, with the cursor on NEW GAME. The emulator is back where it
             was afterwards.
    """
    emulator = context.emulator
    frames_until_noticed = None
    with emulator.peek_frame(0):
        for frame in range(PRESS_FRAMES + FRAMES_UNTIL_PLAYER_ID):
            emulator.run_peeked_frame("A" if frame < PRESS_FRAMES else None)
            if frames_until_noticed is None and any(read_symbol("wMenuJoypad", size=1)):
                frames_until_noticed = frame
            # The secret ID comes right after the player ID, and all of this is zero until then.
            if any(read_symbol("wSecretID", size=2)):
                return NewGamePreview(read_trainer_id(), frames_until_noticed or 0)
    return NewGamePreview(None, 0)


def choose_new_game_with_trainer_id(trainer_id: int) -> Generator[None, None, bool]:
    """
    Waits in the main menu, with the cursor on NEW GAME, for the frame that gives this trainer ID and
    presses A.

    :return: Whether A was pressed. If not, the ID did not come up and the game should be reset.
    """
    next_preview = 0
    for frame in range(FRAMES_PER_MENU_VISIT):
        if frame % FRAMES_BETWEEN_MESSAGES == 0:
            context.message = f"Waiting for trainer ID {trainer_id:05}: {frame:,} frames in this menu..."
        if frame == next_preview:
            preview = preview_new_game()
            if preview.trainer_id == trainer_id:
                context.message = ""
                yield from tap_and_wait("A", FRAMES_UNTIL_PLAYER_ID, hold_frames=PRESS_FRAMES)
                return True
            next_preview += 1 + preview.frames_with_same_result
        yield
    context.message = ""
    return False
