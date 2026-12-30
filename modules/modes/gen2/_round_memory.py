"""
What the rematch round has to remember when the bot is restarted: which round of the day it has made, whom it has
called, whom it leaves alone for now and when it may try to shop again.

It is kept together with the noted positions of the game (see `modules/recovery.py`), so that the two always fit: after a
crash in the middle of a round, the game goes on at the hunting spot, before the round, with the money and the flags of
that time. The round is then made again. Its game flags, bag and money say what there is left to do.
"""

import time
from dataclasses import dataclass, field

from modules.context import context
from modules.recovery import running_recovery

CONTEXT_KEY = "rematch_round"
# After a round has been cut short this often, the bot waits for the next one.
MAX_ATTEMPTS = 3
SECONDS_UNTIL_ANOTHER_TRY = 6 * 60 * 60

# A round is identified by the game's day counter and the minute of the day that it was due.
Slot = tuple[int, int]


@dataclass
class RoundMemory:
    # The latest round that was made.
    made: Slot | None = None
    # How often in a row the bot has left its spot without coming back, for which round, and when the last time was.
    attempts: int = 0
    slot: Slot | None = None
    started_at: float = 0
    # Trainers called today, as (day, name): a call is not repeated even if it did not work. This is
    # the day counter and not the weekday, as each trainer is only ever called on the same weekday.
    called: set[tuple[int, str]] = field(default_factory=set)
    # (trainer or tree name, "rematch"/"gift"/"register"/"fruit") pairs that are skipped until the game
    # clears that flag (or until the next day, for "register" and "fruit"), after a lost battle, a full bag, or a
    # visit that did not work out.
    skipped: set[tuple[str, str]] = field(default_factory=set)
    skipped_until_next_day: int | None = None
    # How often in a row buying Poké Balls did not work, and when to try it again (as a Unix time.)
    failed_purchases: int = 0
    shop_again_at: float = 0
    # Whether the user knows already that the balls run out.
    has_warned: bool = False

    @property
    def is_under_way(self) -> bool:
        """:return: Whether the bot has left for a round and has not come back. After a start: it was cut short."""
        return self.attempts > 0

    def was_made(self, slot: Slot) -> bool:
        return self.made == slot

    def has_given_up(self, slot: Slot | None) -> bool:
        """
        :param slot: The latest round that was due, or `None` if there was none yet today.
        :return: Whether the bot should not leave its spot at all for now, not even to shop, because its last rounds
                 were all cut short. It waits for the next round, or for a few hours if the game's clock stands still.
        """
        return self.attempts >= MAX_ATTEMPTS and self._is_same_try(slot)

    def _is_same_try(self, slot: Slot | None) -> bool:
        # The computer's clock may have been set back.
        return self.slot == slot and 0 <= time.time() - self.started_at < SECONDS_UNTIL_ANOTHER_TRY

    def start(self, slot: Slot | None) -> None:
        """Call this before the bot leaves its spot. For `slot`, see `has_given_up()`."""
        self.attempts = self.attempts + 1 if self._is_same_try(slot) else 1
        self.slot, self.started_at = slot, time.time()
        self.save()

    def finish(self) -> None:
        """Call this once the bot is back at its spot."""
        self.attempts = 0
        self.made = self.slot
        self.save()

    def save(self) -> None:
        """Hands it to the next position that is noted."""
        recovery = running_recovery()
        if recovery is not None:
            recovery.context = {**recovery.context, CONTEXT_KEY: self._as_json()}

    @classmethod
    def load(cls) -> "RoundMemory":
        """:return: What was remembered for this profile and position, or an empty memory."""
        recovery = running_recovery()
        content = recovery.context.get(CONTEXT_KEY) if recovery is not None else None
        try:
            return cls._from_json(content)
        except (KeyError, TypeError, ValueError):
            # Nothing was remembered, or by another version of the bot.
            return cls()

    def _as_json(self) -> dict:
        return {
            "profile": context.profile.path.name,
            "made": self.made,
            "attempts": self.attempts,
            "slot": self.slot,
            "started_at": self.started_at,
            "called": sorted(self.called),
            "skipped": sorted(self.skipped),
            "skipped_until_next_day": self.skipped_until_next_day,
            "failed_purchases": self.failed_purchases,
            "shop_again_at": self.shop_again_at,
            "has_warned": self.has_warned,
        }

    @classmethod
    def _from_json(cls, content: dict) -> "RoundMemory":
        if content["profile"] != context.profile.path.name:
            raise ValueError("another profile")
        weekday = content["skipped_until_next_day"]
        return cls(
            made=_slot_from_json(content["made"]),
            attempts=int(content["attempts"]),
            slot=_slot_from_json(content["slot"]),
            started_at=float(content["started_at"]),
            called={(int(day), str(name)) for day, name in content["called"]},
            skipped={(str(name), str(what)) for name, what in content["skipped"]},
            skipped_until_next_day=None if weekday is None else int(weekday),
            failed_purchases=int(content["failed_purchases"]),
            shop_again_at=float(content["shop_again_at"]),
            has_warned=content["has_warned"] is True,
        )


def _slot_from_json(value: list | None) -> Slot | None:
    return None if value is None else (int(value[0]), int(value[1]))
