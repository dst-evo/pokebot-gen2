🏠 [Wiki Home](../Readme.md)

# 🧩 Plugins

If you know Python and want to change what the bot does, write a plugin.

Plugins are small scripts that the bot calls on certain events. See
[modules/plugin_interface.py](../../modules/plugin_interface.py) for all the methods a plugin can implement.


## Creating a plugin

Create a `.py` file directly in the `plugins/` folder (not in a subfolder). In it, create a class that inherits from
`BotPlugin`:

```python
from modules.plugin_interface import BotPlugin

class MyFirstPlugin(BotPlugin):
    pass
```

This doesn't do anything yet. Override the methods of `BotPlugin` that you need.


## Which events fire in the Game Boy games

The plugin interface comes from the Gen 3 bot, and the Game Boy code only calls part of it so far:

| Method | Called in Gen 1/2 |
|--------|:-----------------:|
| `get_additional_bot_modes()`, `get_additional_bot_listeners()` | ✅ |
| `on_profile_loaded()`, `on_config_reload()` | ✅ |
| `on_judge_encounter()` (return a message to stop for a Pokémon, like a custom catch filter) | ✅ |
| `on_logging_encounter()` (every logged encounter, with its DVs) | ✅ |
| `on_battle_started()`, `on_wild_encounter_visible()`, `on_battle_ended()` | ✅ |
| `on_pokemon_evolved()`, `on_egg_starting_to_hatch()`, `on_egg_hatched()` | ❌ |
| `on_whiteout()`, `on_picked_up_items()`, `on_should_nickname_pokemon()` | ❌ |

For a wild battle the bot checks the profile catch filter first. If it has no match, the bot asks
`on_judge_encounter()`. Once the intro or menu confirms the opponent, the listener calls `on_battle_started(encounter)`
and `on_wild_encounter_visible(encounter)`. It commits the encounter before `on_logging_encounter()`.
Trainer battles pass `None` to the start hook and skip wild and logging hooks. Gifts use the logging hook.

Use `on_battle_ended(outcome)` to detect `BattleOutcome.Caught` after the party or box count increases.
Reloading the same unfinished wild encounter suppresses duplicate start, visible and logging notifications.
The pending record can still receive its outcome when the battle finishes. Completed records allow a new match.

Keep logging and reload callbacks synchronous. A generator returned by a battle callback can delay automation.
Logging proceeds immediately even if a callback yields. In logging and reload callbacks, and in Manual mode, a
generator only runs up to its first `yield`. Switching to Manual cancels pending generator steps.
A failing battle, logging or reload observer is reported to the console and the next observer can run. Raise
`BotModeError` to stop the bot in Manual on purpose. It takes effect after every plugin has been called.

In `on_logging_encounter()`, `encounter.pokemon` is a `PokemonGen2` (or `PokemonGen1`), with the properties listed
on the [custom catch filters](Configuration%20-%20Custom%20Catch%20Filters.md#writing-filters-for-gen-1-and-gen-2)
page.


## Why a plugin and not an edit to the bot's code?

Git ignores the `plugins/` folder, so your plugins survive `git pull`. Changes to the bot's own files can clash with
updates.


## Example plugins

Some of the bot's own features are plugins: the Discord messages, OBS, and the shiny GIFs and cards. They are in
[modules/built_in_plugins/](../../modules/built_in_plugins/).
