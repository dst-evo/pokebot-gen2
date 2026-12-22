🏠 [Wiki Home](../Readme.md)

# 🛠 Configuration Overview

Everything that belongs to a profile lives in its folder, `profiles/<profile name>/`, which the bot creates with
the profile:

| File or folder          | What it is |
|-------------------------|------------|
| `metadata.yml`          | Which ROM the profile uses |
| `current_save.sav`      | The in-game save |
| `current_state.ss1`     | The save state the bot loads on start |
| `stats.db`              | The [statistics database](Customisation%20-%20Statistics%20Database.md) |
| `saves/`                | Copies of the newest 25 in-game saves |
| `states/`               | Save states, including the ones made for shinies (never deleted) |
| `pokemon/`              | `.pk2` files (`.pk1` in Gen 1) of shinies and custom filter matches |
| `screenshots/`          | Screenshots (`F12`) and OBS screenshots |
| `soft_reset_frames.json`| RNG states that Soft Resets and Rock Smash have already used |

## Config files

The config files are copied into `profiles/` on first start. A file in `profiles/` applies to every profile. To
change a setting for one profile only, put a copy of the file into that profile's folder: it is used instead of the
one in `profiles/`.

```
├── /profiles
    │
    ├── /crystal
    │     current_save.sav
    │     current_state.ss1
    │     clock.yml            <-- used for 'crystal'
    │     discord.yml          <-- used for 'crystal'
    │
    ├── /yellow
    │     current_save.sav
    │     current_state.ss1
    │     logging.yml          <-- used for 'yellow' (e.g. to share Crystal's stats.db)
    │
    │ catch_block.yml          <-- used for all profiles
    │ cheats.yml               <-- used for all profiles
    │ customcatchfilters.py    <-- used for all profiles
    │ discord.yml              <-- used for all profiles except 'crystal'
    │ logging.yml              <-- used for all profiles except 'yellow'
    │ http.yml                 <-- used for all profiles
```

`.yml` files are checked against a schema when the bot starts. Press `Ctrl+C` in the bot window to reload them
while the bot runs. `customcatchfilters.py` needs a restart.

| File                    | Page |
|-------------------------|------|
| `keys.yml`              | [Key Mappings](Configuration%20-%20Key%20Mappings.md) |
| `clock.yml`             | [Clock](Configuration%20-%20Clock.md) (Gen 2 only) |
| `money_maker.yml`       | [Money Maker](Bot%20Modes.md#money-maker-crystal) run limits, healing and shopping in Crystal. |
| `rematch.yml`           | [Rematch Round](Configuration%20-%20Rematch%20Round.md) (Crystal only) |
| `logging.yml`           | [Console, Logging and Image Config](Console,%20Logging%20and%20Image%20Config.md) |
| `discord.yml`           | [Discord](Configuration%20-%20Discord.md) |
| `catch_block.yml`       | [Catch Block List](Configuration%20-%20Catch%20Block%20List.md) |
| `customcatchfilters.py` | [Custom Catch Filters](Configuration%20-%20Custom%20Catch%20Filters.md) |
| `cheats.yml`            | [Cheats](Configuration%20-%20Cheats.md) |
| `http.yml`              | [HTTP Server](Configuration%20-%20HTTP%20Server.md) |
| `obs.yml`               | [OBS](Configuration%20-%20OBS.md) |
| `new_game.yml`          | Used by the [Start the Game mode](Bot%20Modes.md#-start-the-game-crystal) (Crystal): names, gender, starter, shiny starter, training level, where to hunt and what to do then. |
| `battle.yml`            | Used by the [Training mode](Bot%20Modes.md#%EF%B8%8F-training) (`hp_threshold`, `new_move`, `stop_evolution`, `faint_action`, `lead_cannot_battle_action`, `banned_moves`). `auto_catch` (default `true`): in a wild battle, throw the best Poké Ball in the bag (Ultra, Great, Poké Ball, then the Gen 2 Apricorn balls; never a Master Ball) at a shiny or a custom filter match until it is caught, then keep going; switches to Manual mode when it runs out of balls. With `false`, the bot switches to Manual mode. `save_after_catching` saves the game from the start menu after each catch. Soft Resets and Rock Smash always switch to Manual mode. The bot reads both again at each shiny, so a change needs no restart. |
