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
    from .fishing import Gen2FishingMode
    from .headbutt import Gen2HeadbuttMode
    from .rock_smash import Gen2RockSmashMode
    from .soft_resets import Gen2SoftResetsMode
    from .spin import Gen2SpinMode
    from .training import Gen2TrainingMode

    return [Gen2SpinMode, Gen2TrainingMode, Gen2SoftResetsMode, Gen2FishingMode, Gen2HeadbuttMode, Gen2RockSmashMode]


def get_gen1_bot_modes() -> list[Type["BotMode"]]:
    from .fishing_gen1 import Gen1FishingMode
    from .soft_resets import Gen2SoftResetsMode
    from .spin import Gen2SpinMode
    from .training import Gen2TrainingMode

    return [Gen2SpinMode, Gen2TrainingMode, Gen2SoftResetsMode, Gen1FishingMode]


def get_gb_bot_modes(rom: "ROM") -> list[Type["BotMode"]]:
    return get_gen1_bot_modes() if rom.is_gen1 else get_gen2_bot_modes()


def get_gb_bot_listeners(rom: "ROM") -> list["BotListener"]:
    from ._listeners import Gen2BattleListener, Gen2ClockListener

    if rom.is_gen1:
        # Gen 1 cartridges have no real-time clock.
        return [Gen2BattleListener()]
    return [Gen2BattleListener(), Gen2ClockListener()]
