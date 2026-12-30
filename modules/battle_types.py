"""
How a battle ended, and how an encounter came about.

On its own, so that whoever only needs these two (the stats and the dashboard, above all) doesn't load
what reads battles from a running Gen 3 game (modules/battle_state.py), and with that the emulator's
helpers.
"""

from enum import Enum


class BattleOutcome(Enum):
    InProgress = 0
    Won = 1
    Lost = 2
    Draw = 3
    RanAway = 4
    PlayerTeleported = 5
    OpponentFled = 6
    Caught = 7
    NoSafariBallsLeft = 8
    Forfeited = 9
    OpponentTeleported = 10
    LinkBattleRanAway = 128


class EncounterType(Enum):
    Trainer = "trainer"
    Tutorial = "tutorial"
    Roamer = "roamer"
    Static = "static"
    Land = "land"
    Surfing = "surfing"
    FishingWithOldRod = "fishing_old_rod"
    FishingWithGoodRod = "fishing_good_rod"
    FishingWithSuperRod = "fishing_super_rod"
    RockSmash = "rock_smash"
    Headbutt = "headbutt"
    Egg = "egg"
    Hatched = "hatched"
    Gift = "gift"

    @property
    def is_wild(self) -> bool:
        return self is not EncounterType.Trainer and self is not EncounterType.Tutorial

    @property
    def is_fishing(self) -> bool:
        return self in (
            EncounterType.FishingWithOldRod,
            EncounterType.FishingWithGoodRod,
            EncounterType.FishingWithSuperRod,
        )

    @property
    def verb(self) -> str:
        if self is EncounterType.Egg:
            return "rolled"
        elif self is EncounterType.Hatched:
            return "hatched"
        elif self is EncounterType.Gift:
            return "received"
        else:
            return "encountered"
