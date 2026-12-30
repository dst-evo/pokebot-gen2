"""
Bot modes and listeners for Game Boy games: Generation 2 (Pokémon Crystal, Gold and Silver) and
Generation 1 (Pokémon Yellow, Red and Blue.)

The Gen 3 modes in `modules/modes/` rely on Gen 3 engine structures (tasks, callbacks,
script contexts, save blocks) and cannot run on a Game Boy game, so these get their own list.
Gen 1 and Gen 2 share most of their engine (the same RNG, DVs, text and tile map), so the
modes here handle both, and only the ones that exist in Gen 1 are offered there.
"""

from typing import Type, TYPE_CHECKING

if TYPE_CHECKING:
    from modules.modes._interface import BotListener, BotMode
    from modules.roms import ROM


def get_gen2_bot_modes() -> list[Type["BotMode"]]:
    from .bug_contest import BugContestMode
    from .breeding import BreedingMode
    from .celebi import CelebiMode
    from .fishing import Gen2FishingMode
    from .headbutt import Gen2HeadbuttMode
    from .money_maker import MoneyMakerMode
    from .rock_smash import Gen2RockSmashMode
    from .soft_resets import Gen2SoftResetsMode
    from .spin import Gen2SpinMode
    from .start_the_game import Gen2StartTheGameMode
    from .training import Gen2TrainingMode

    return [
        BugContestMode,
        BreedingMode,
        Gen2SpinMode,
        Gen2TrainingMode,
        Gen2SoftResetsMode,
        Gen2FishingMode,
        Gen2HeadbuttMode,
        Gen2RockSmashMode,
        CelebiMode,
        MoneyMakerMode,
        Gen2StartTheGameMode,
    ]


# Modes that only Crystal has (they follow its story.)
CRYSTAL_ONLY_BOT_MODES = ("Start the Game", "Money Maker", "Celebi")


def get_gen1_bot_modes() -> list[Type["BotMode"]]:
    from .safari import SafariMode
    from .catch_and_check import Gen1CatchAndCheckMode
    from .fishing_gen1 import Gen1FishingMode
    from .mew_glitch import Gen1MewGlitchMode
    from .soft_resets import Gen2SoftResetsMode
    from .spin import Gen2SpinMode
    from .training import Gen2TrainingMode

    return [
        SafariMode,
        Gen2SpinMode,
        Gen2TrainingMode,
        Gen2SoftResetsMode,
        Gen1CatchAndCheckMode,
        Gen1MewGlitchMode,
        Gen1FishingMode,
    ]


def get_gb_bot_modes(rom: "ROM") -> list[Type["BotMode"]]:
    if rom.is_gen1:
        return get_gen1_bot_modes()
    if rom.is_crystal:
        return get_gen2_bot_modes()
    return [mode for mode in get_gen2_bot_modes() if mode.name() not in CRYSTAL_ONLY_BOT_MODES]


def get_gb_bot_listeners(rom: "ROM") -> list["BotListener"]:
    from ._listeners import Gen2BattleListener, Gen2ClockListener, Gen2RecoveryListener

    if rom.is_gen1:
        # Gen 1 cartridges have no real-time clock.
        return [Gen2BattleListener(), Gen2RecoveryListener()]
    return [Gen2BattleListener(), Gen2ClockListener(), Gen2RecoveryListener()]
