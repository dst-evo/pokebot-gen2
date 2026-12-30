"""
Notices when the bot runs but does not get anywhere, such as when it presses A at the same prompt forever, and
decides whether a hunt can simply be started again after an error.
"""

import time
from collections import deque
from typing import TYPE_CHECKING, Callable

from modules.console import console
from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import StuckError

if TYPE_CHECKING:
    from modules.modes import BotMode

# In emulated frames, i.e. ten minutes at 1x speed. The bot's own waits end much earlier.
FRAMES_UNTIL_STUCK = 36_000
# Not a round number, so that it does not always hit the same moment of something that repeats.
FRAMES_BETWEEN_LOOKS = 47

SECONDS_UNTIL_RESUMED = 60

MAX_RETRIES = 3
SECONDS_TO_REMEMBER_RETRIES = 3600


class HuntMonitor:
    def __init__(self, look: Callable[[], tuple[object, object]] | None = None):
        """:param look: Returns where the player is, and everything else that can be seen of the game."""
        self._look = look or _look_at_game
        self._frames = 0
        self._place: object = None
        self._seen: set[int] = set()
        self._last_progress = 0
        self._mode: str | None = None
        self._hunting_since = 0.0
        self._has_resumed = False
        self._retries: deque[float] = deque()

    def on_frame(self, mode: "BotMode | None") -> None:
        """
        :raises StuckError: if nothing new has happened for a long time.
        """
        if context.bot_mode != self._mode:
            self._mode = context.bot_mode
            self._hunting_since = time.monotonic()
            self._has_resumed = False
            self._start_again()
        if self._mode == "Manual":
            return
        self._frames += 1
        if self._frames % FRAMES_BETWEEN_LOOKS != 0:
            return
        if not self._has_resumed and time.monotonic() - self._hunting_since >= SECONDS_UNTIL_RESUMED:
            self._has_resumed = True
            context.on_hunt_resumed()
        if self._has_progress() or getattr(mode, "is_waiting", False) is True:
            self._last_progress = self._frames
        elif self._frames - self._last_progress >= FRAMES_UNTIL_STUCK:
            self._start_again()
            raise StuckError(
                f"The game has not got any further for {FRAMES_UNTIL_STUCK / 3600:.0f} minutes of game time in "
                f"{self._mode} mode. Look at the screen and finish what is open in Manual."
            )

    def _start_again(self) -> None:
        self._frames = self._last_progress = 0
        self._place = None
        self._seen = set()

    def _has_progress(self) -> bool:
        """
        Whether the player has moved or turned, or the game shows something that it has not shown at this place yet.
        So a menu that opens and closes in turns is not progress. That there are no encounters is not a problem either.
        """
        place, view = self._look()
        if place != self._place:
            self._place = place
            self._seen = {hash(view)}
            return True
        if hash(view) in self._seen:
            return False
        self._seen.add(hash(view))
        return True

    def may_try_again(self, mode: "BotMode | None") -> bool:
        """
        After an error: whether the mode can start from the beginning, because it allows that and the player stands
        free at the hunting spot without anything open. It is only true a few times per hour.
        """
        if context.bot_mode == "Manual" or getattr(mode, "may_restart_after_error", False) is not True:
            return False
        now = time.monotonic()
        while self._retries and now - self._retries[0] > SECONDS_TO_REMEMBER_RETRIES:
            self._retries.popleft()
        if len(self._retries) >= MAX_RETRIES or not _is_at_safe_spot(mode):
            return False
        self._retries.append(now)
        console.print(f"[yellow]Starting {context.bot_mode} again (try {len(self._retries)} of {MAX_RETRIES}).[/]")
        return True


def _look_at_game() -> tuple[object, object]:
    from modules.modes.gen2._util import get_battle_mode, get_player_coordinates

    facing = "wSpritePlayerStateData1FacingDirection" if context.rom.is_gen1 else "wPlayerDirection"
    place = (*get_player_coordinates(), bytes(read_symbol(facing, size=1)), get_battle_mode() != 0)
    encounters = context.stats.get_global_stats().totals.total_encounters if context.stats is not None else 0
    return (place, encounters), bytes(read_symbol("wTilemap", size=20 * 18))


def _is_at_safe_spot(mode: "BotMode") -> bool:
    from modules.modes.gen2._navigation import player_can_move
    from modules.modes.gen2._util import get_battle_mode
    from modules.recovery import running_recovery

    try:
        recovery = running_recovery()
        return (
            get_battle_mode() == 0
            and player_can_move()
            and mode.can_resume_from_here is True
            and (recovery is None or recovery.encounter is None)
        )
    except Exception:
        # Whatever has caused the error may be the reason for this one, too.
        return False
