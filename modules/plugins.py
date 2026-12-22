import inspect
from types import GeneratorType
from typing import TYPE_CHECKING, Iterable, Generator

from modules.battle_state import BattleOutcome
from modules.context import context
from modules.plugin_interface import BotPlugin
from modules.runtime import get_base_path

if TYPE_CHECKING:
    from modules.encounter import EncounterInfo
    from modules.pokemon import Pokemon
    from modules.items import Item
    from modules.modes import BotMode, BotListener
    from modules.profiles import Profile


plugins: list[BotPlugin] = []


def load_plugins():
    plugins_dir = get_base_path() / "plugins"
    if not plugins_dir.exists():
        return

    for file in plugins_dir.iterdir():
        if file.name.endswith(".py"):
            module_name = file.name[:-3]
            imported_module = __import__(f"plugins.{module_name}")
            classes = list(
                filter(
                    lambda c: issubclass(c[1], BotPlugin) and c[1] is not BotPlugin,
                    inspect.getmembers(getattr(imported_module, module_name), inspect.isclass),
                )
            )

            if len(classes) == 0:
                raise RuntimeError(f"Could not load plugin `{file.name}`: It did not contain any plugin class.")

            for class_name, plugin_class in classes:
                plugins.append(plugin_class())


def load_built_in_plugins():
    # This plugin needs to be loaded first so that is executed first. That's because it is supposed
    # to set the `gif_path` property on wild encounters so that other plugins can use it.
    if context.config.logging.shiny_gifs:
        from modules.built_in_plugins.generate_encounter_media import GenerateEncounterMediaPlugin

        plugins.insert(0, GenerateEncounterMediaPlugin())

    if context.config.obs.screenshot or context.config.obs.replay_buffer:
        from modules.built_in_plugins.obs import OBSPlugin

        plugins.insert(1, OBSPlugin())

    if context.config.discord.is_anything_enabled():
        from modules.built_in_plugins.discord_integration import DiscordPlugin

        plugins.insert(1, DiscordPlugin())


def is_plugin_loaded(plugin_class: type[BotPlugin]) -> bool:
    for plugin in plugins:
        if isinstance(plugin, plugin_class):
            return True
    return False


def get_plugin_instance(plugin_class: type[BotPlugin]) -> BotPlugin | None:
    for plugin in plugins:
        if isinstance(plugin, plugin_class):
            return plugin
    return None


def plugin_get_additional_bot_modes() -> Iterable["type[BotMode]"]:
    for plugin in plugins:
        yield from plugin.get_additional_bot_modes()


def plugin_get_additional_bot_listeners() -> Iterable["BotListener"]:
    for plugin in plugins:
        yield from plugin.get_additional_bot_listeners()


def plugin_profile_loaded(profile: "Profile") -> None:
    for plugin in plugins:
        plugin.on_profile_loaded(profile)


def _notify(event: str, *args, may_wait: bool = True) -> Generator:
    """
    Calls an event of every plugin. An observer failure must not undo a logged encounter or skip
    the next observer. A `BotModeError` is a plugin's request to stop the bot, so it is raised
    again once every plugin has been called.

    :param may_wait: Whether plugins can delay the bot by yielding. If not, or in manual mode, a
                     plugin's generator only runs up to its first `yield`.
    """
    from modules.console import console
    from modules.modes._interface import BotModeError

    stop_request: BotModeError | None = None
    for plugin in plugins:
        waiting = False
        try:
            result = getattr(plugin, event)(*args)
            if isinstance(result, GeneratorType):
                if may_wait and context.bot_mode != "Manual":
                    waiting = True
                    yield from result
                else:
                    next(result, None)
                    result.close()
        except BotModeError as error:
            stop_request = stop_request or error
        except Exception as error:
            console.print(f"Plugin {type(plugin).__name__}.{event} failed. {error}", markup=False)
            console.print_exception()
            if waiting and context.emulator is not None:
                # It may have failed between pressing a button and releasing it.
                context.emulator.reset_held_buttons()
    if stop_request is not None:
        raise stop_request


def _notify_now(event: str, *args) -> None:
    for _ in _notify(event, *args, may_wait=False):
        pass


def plugin_config_reloaded() -> None:
    _notify_now("on_config_reload")


def plugin_battle_started(encounter: "EncounterInfo | None") -> Generator:
    yield from _notify("on_battle_started", encounter)


def plugin_wild_encounter_visible(encounter: "EncounterInfo") -> Generator:
    yield from _notify("on_wild_encounter_visible", encounter)


def plugin_battle_ended(outcome: "BattleOutcome") -> Generator:
    yield from _notify("on_battle_ended", outcome)


def plugin_logging_encounter(encounter: "EncounterInfo") -> None:
    _notify_now("on_logging_encounter", encounter)


def plugin_pokemon_evolved(evolved_pokemon: "Pokemon") -> Generator:
    for plugin in plugins:
        result = plugin.on_pokemon_evolved(evolved_pokemon)
        if isinstance(result, GeneratorType):
            yield from result


def plugin_egg_starting_to_hatch(hatching_pokemon: "EncounterInfo") -> Generator:
    for plugin in plugins:
        result = plugin.on_egg_starting_to_hatch(hatching_pokemon)
        if isinstance(result, GeneratorType):
            yield from result


def plugin_egg_hatched(hatched_pokemon: "EncounterInfo") -> Generator[None, None, bool]:
    do_not_switch_to_manual = False
    for plugin in plugins:
        result = plugin.on_egg_hatched(hatched_pokemon)
        if isinstance(result, GeneratorType):
            return_value = yield from result
            if return_value is True:
                do_not_switch_to_manual = True
        elif result is True:
            do_not_switch_to_manual = True
    return do_not_switch_to_manual


def plugin_picked_up_items(list_of_items: list["Item"]) -> Generator:
    for plugin in plugins:
        result = plugin.on_picked_up_items(list_of_items)
        if isinstance(result, GeneratorType):
            yield from result


def plugin_whiteout() -> Generator:
    for plugin in plugins:
        result = plugin.on_whiteout()
        if isinstance(result, GeneratorType):
            yield from result


def plugin_judge_encounter(pokemon: "Pokemon") -> str | bool:
    for plugin in plugins:
        judgement = plugin.on_judge_encounter(pokemon)
        if judgement is not False:
            return judgement

    return False


def plugin_should_nickname_pokemon(encounter: "EncounterInfo") -> str | None:
    for plugin in plugins:
        nickname = plugin.on_should_nickname_pokemon(encounter)
        if nickname:
            return nickname

    return None
