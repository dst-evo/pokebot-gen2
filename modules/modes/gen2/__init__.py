"""
Bot modes and listeners for Generation 2 games (currently Pokémon Crystal only.)

The Gen 3 modes in `modules/modes/` rely on Gen 3 engine structures (tasks, callbacks,
script contexts, save blocks) and cannot run on a Gen 2 game, so Gen 2 gets its own list.
"""

from typing import Type, TYPE_CHECKING

if TYPE_CHECKING:
    from modules.modes._interface import BotListener, BotMode


def get_gen2_bot_modes() -> list[Type["BotMode"]]:
    from .fishing import Gen2FishingMode
    from .headbutt import Gen2HeadbuttMode
    from .rock_smash import Gen2RockSmashMode
    from .soft_resets import Gen2SoftResetsMode
    from .spin import Gen2SpinMode

    return [Gen2SpinMode, Gen2SoftResetsMode, Gen2FishingMode, Gen2HeadbuttMode, Gen2RockSmashMode]


def get_gen2_bot_listeners() -> list["BotListener"]:
    from ._listeners import Gen2BattleListener, Gen2ClockListener

    return [Gen2BattleListener(), Gen2ClockListener()]
