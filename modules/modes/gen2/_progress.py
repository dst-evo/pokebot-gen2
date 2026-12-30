"""
Deadlines for the single steps of a bot mode, such as a battle or waiting for an encounter. A hunt may go on forever,
but none of its steps may: a prompt that the bot does not know must end in Manual mode with a message that says where.

Only emulated frames are counted, so it does not matter how fast the bot runs. A slow battle is fine for as long as
something new happens in it.
"""

from typing import Callable, Generator

from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import StuckError

FRAMES_PER_SECOND = 60

# The slowest things that belong to a battle or a script take 10 to 20 seconds without anything new to see.
MAX_FRAMES_WITHOUT_PROGRESS = 60 * FRAMES_PER_SECOND
# No battle that gets anywhere takes this long. It is for two opponents who keep healing themselves.
MAX_FRAMES_FOR_A_BATTLE = 60 * 60 * FRAMES_PER_SECOND
# Looking at the game on every frame would be a waste.
FRAMES_BETWEEN_LOOKS = 20

_CHARACTERS = {
    **{0x80 + index: chr(ord("A") + index) for index in range(26)},
    **{0xA0 + index: chr(ord("a") + index) for index in range(26)},
    **{0xF6 + index: str(index) for index in range(10)},
    **{0xE0: "'", 0xE1: "PK", 0xE2: "MN", 0xE3: "-", 0xE6: "?", 0xE7: "!", 0xE8: ".", 0xEA: "é", 0xF4: ","},
}
_SCREEN_WIDTH = 20
_SCREEN_SIZE = _SCREEN_WIDTH * 18
_TEXT_BOX_START = _SCREEN_WIDTH * 12


def look_at_screen() -> object:
    """Everything that is drawn, and where the player is."""
    position = ("wCurMap", "wXCoord", "wYCoord") if context.rom.is_gen1 else ("wMapNumber", "wXCoord", "wYCoord")
    return bytes(read_symbol("wTilemap", size=_SCREEN_SIZE)), *(read_symbol(name, size=1)[0] for name in position)


def look_at_battle() -> object:
    """
    What a turn changes: HP, status, moves and PP of both sides, the party with its experience, the items in the bag
    and how often the player has tried to run. The texts are left out, because a menu that opens and closes over and
    over does not get the battle any further.
    """
    if context.rom.is_gen1:
        parts = {
            "wPartyCount": 1,
            "wPartyMons": 0x2C * 6,
            "wPlayerMonNumber": 1,
            "wBattleMonHP": 2,
            "wBattleMonStatus": 1,
            "wBattleMonPP": 4,
            "wEnemyMonHP": 2,
            "wEnemyMonStatus": 1,
            "wEnemyMonPP": 4,
            "wNumRunAttempts": 1,
            "wNumBagItems": 41,
            "wNumSafariBalls": 1,
        }
    else:
        parts = {
            "wPartyCount": 1,
            "wPartyMons": 0x30 * 6,
            "wCurBattleMon": 1,
            "wBattleMonHP": 2,
            "wBattleMonStatus": 1,
            "wBattleMonPP": 4,
            "wEnemyMonHP": 2,
            "wEnemyMonStatus": 1,
            "wEnemyMonPP": 4,
            "wPlayerWrapCount": 1,
            "wNumFleeAttempts": 1,
            "wNumBalls": 25,
            "wNumItems": 41,
        }
    return b"".join(bytes(read_symbol(symbol, size=size)) for symbol, size in parts.items())


def get_screen_text() -> str:
    """:return: The text in the text box, or on the whole screen if there is none in it."""
    tiles = read_symbol("wTilemap", size=_SCREEN_SIZE)
    for part in (tiles[_TEXT_BOX_START:], tiles):
        text = " ".join("".join(_CHARACTERS.get(tile, " ") for tile in part).split())
        if text:
            return text
    return ""


def stuck_error(stage: str, reason: str) -> StuckError:
    context.emulator.reset_held_buttons()
    text = get_screen_text()
    screen = f"The screen says: '{text}'." if text else "There is no text on the screen."
    return StuckError(f"{context.bot_mode} got stuck while {stage}: {reason}. {screen} Finish this step in Manual.")


class Deadline:
    """Counts the frames of a step, and ends it once nothing new has happened for too long."""

    def __init__(
        self,
        stage: str,
        look: Callable[[], object] | None = None,
        *,
        frames: int = MAX_FRAMES_WITHOUT_PROGRESS,
        max_frames: int | None = None,
    ):
        """
        :param stage: What the bot is doing, for the message: 'while ...'
        :param look: Returns what counts as progress when it has a value that it did not have before in this step.
                     Without it, the step has to be over after `frames`.
        :param max_frames: How long the step may take even if something new keeps happening.
        """
        self._stage = stage
        self._look = look
        self._frames = frames
        self._max_frames = max_frames
        self._count = 0
        self._last_progress = 0
        self._seen: set[int] = set()

    def on_frame(self) -> None:
        """
        :raises StuckError: if the step does not get any further.
        """
        self._count += 1
        if self._max_frames is not None and self._count > self._max_frames:
            raise stuck_error(self._stage, f"it took over {_describe(self._max_frames)} of game time")
        if self._look is not None and self._count % FRAMES_BETWEEN_LOOKS == 0:
            view = hash(self._look())
            if view not in self._seen:
                self._seen.add(view)
                self._last_progress = self._count
        if self._count - self._last_progress > self._frames:
            raise stuck_error(self._stage, f"nothing new happened for {_describe(self._frames)} of game time")


def _describe(frames: int) -> str:
    seconds = round(frames / FRAMES_PER_SECOND)
    return f"{seconds // 60} minutes" if seconds >= 120 else f"{seconds} seconds"


def with_deadline(steps: Generator, deadline: Deadline) -> Generator:
    """Runs a controller, whose every `yield` is one frame, for as long as it gets any further."""
    try:
        while True:
            try:
                next(steps)
            except StopIteration as end:
                return end.value
            deadline.on_frame()
            yield
    finally:
        steps.close()


def battle_with_deadline(steps: Generator, stage: str) -> Generator:
    return with_deadline(steps, Deadline(stage, look_at_battle, max_frames=MAX_FRAMES_FOR_A_BATTLE))


def wait_until(is_done: Callable[[], bool], stage: str, frames: int = MAX_FRAMES_WITHOUT_PROGRESS) -> Generator:
    """
    :raises StuckError: if `is_done` still returns False after `frames`.
    """
    deadline = Deadline(stage, frames=frames)
    while not is_done():
        deadline.on_frame()
        yield
