"""Contains modes of operation for the bot."""

from typing import TYPE_CHECKING, Type

# Bot modes and plugins import all of these from here.
from ._interface import BattleAction, BotListener, BotMode, BotModeError, FrameInfo, StuckError  # noqa: F401
from ..plugins import plugin_get_additional_bot_listeners, plugin_get_additional_bot_modes

if TYPE_CHECKING:
    from modules.roms import ROM


# The Gen 3 bot modes and listeners from upstream (40Cakes/pokebot-gen3) have been removed
# from this fork. Only the Game Boy ones (Gen 2 and Gen 1) in `modules/modes/gen2/` are offered.


def get_bot_modes() -> list[Type[BotMode]]:
    from modules.context import context
    from .gen2 import get_gb_bot_modes, get_gen2_bot_modes

    modes = get_gb_bot_modes(context.rom) if context.rom is not None else get_gen2_bot_modes()
    return [*modes, *plugin_get_additional_bot_modes()]


def get_bot_mode_names() -> list[str]:
    result = ["Manual"]
    result.extend(mode.name() for mode in get_bot_modes())
    return result


def get_bot_mode_by_name(name: str) -> Type[BotMode] | None:
    return next((mode for mode in get_bot_modes() if mode.name() == name), None)


def get_bot_listeners(rom: "ROM") -> list[BotListener]:
    from .gen2 import get_gb_bot_listeners

    return [*get_gb_bot_listeners(rom), *plugin_get_additional_bot_listeners()]
