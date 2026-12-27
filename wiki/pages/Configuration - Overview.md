🏠 [Wiki Home](../Readme.md)

# 🛠 Configuration Overview

Everything that belongs to a profile lives in its folder, `profiles/<profile name>/`, which the bot creates with
the profile:

| File or folder          | What it is |
|-------------------------|------------|
| `metadata.yml`          | Which ROM the profile uses |
| `current_save.sav`      | The in-game save |
| `current_state.ss1`     | The save state the bot loads on start |
| `last_run.json`         | Mode and speed for the next resumed launch. The dashboard can change them while the bot is offline. |
| `start_the_game_*.txt`  | Crystal introduction, story and starter hunt checkpoints. Keep these together with the matching save and state. |
| `backups/`              | Verified [database backups](Customisation%20-%20Statistics%20Database.md#automatic-backups-before-upgrades), [pre-replacement backups](Bot%20Modes.md#intentionally-replacing-a-game) and copies of unreadable states |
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
| `breeding.yml`          | [Breeding](Bot%20Modes.md#breeding-gen-2) (Gen 2): `method` and the party slot of `second_parent`. |
| `safari.yml`            | [Safari Zone](Bot%20Modes.md#safari-zone-gen-1) (Gen 1): `area`, `keep_money` and `minimum_balls`. |
| `bug_contest.yml`       | [Bug-Catching Contest](Bot%20Modes.md#bug-catching-contest-gen-2) (Gen 2): `strategy` and `freeze_clock`. |
| `money_maker.yml`       | [Money Maker](Bot%20Modes.md#money-maker-crystal) run limits, healing and shopping in Crystal. |
| `rematch.yml`           | [Rematch Round](Configuration%20-%20Rematch%20Round.md) (Crystal only) |
| `logging.yml`           | [Console, Logging and Image Config](Console,%20Logging%20and%20Image%20Config.md) |
| `discord.yml`           | [Discord](Configuration%20-%20Discord.md) |
| `catch_block.yml`       | [Catch Block List](Configuration%20-%20Catch%20Block%20List.md) |
| `customcatchfilters.py` | [Custom Catch Filters](Configuration%20-%20Custom%20Catch%20Filters.md) |
| `cheats.yml`            | [Cheats](Configuration%20-%20Cheats.md) |
| `http.yml`              | [HTTP Server](Configuration%20-%20HTTP%20Server.md) |
| `obs.yml`               | [OBS](Configuration%20-%20OBS.md) |
| `new_game.yml`          | Used by the [Start the Game mode](Bot%20Modes.md#-start-the-game-crystal) (Crystal): names, gender, trainer ID, starter, shiny starter, training level, which trainers to beat first, where to hunt and what to do then. |
| `battle.yml`            | Catching, trainer battles and [Training](Bot%20Modes.md#%EF%B8%8F-training). See [below](#battleyml). `auto_catch` (default `true`): in a wild battle, throw the best Poké Ball in the bag (Ultra, Great, Poké Ball, then the Gen 2 Apricorn balls; never a Master Ball) at a shiny or a custom filter match until it is caught, then keep going; switches to Manual mode when it runs out of balls. With `false`, the bot switches to Manual mode. `save_after_catching` saves the game from the start menu after each catch. Soft Resets and Rock Smash always switch to Manual mode. The bot reads both again at each shiny, so a change needs no restart. |

## battle.yml

These settings are also on the dashboard's [Settings page](Encounter%20Dashboard.md#settings-page-dashboardsettings),
except `banned_moves`.

| Setting | Default | What it does |
|---------|---------|--------------|
| `auto_catch` | `true` | Catch shinies and custom filter matches, or switch to Manual mode. |
| `save_after_catching` | `false` | Save the game from the start menu after each catch. |
| `weaken_before_catching` | `true` | [Weaken the Pokémon](Bot%20Modes.md#what-every-mode-does) with False Swipe (Gen 2) and sleep moves, or also paralysis in Gen 1, before throwing balls. |
| `switch_to_weaken` | `false` | Allow one switch to a teammate that knows these moves. The wild Pokémon gets a free turn. |
| `encounter_method` | `spin` | How [Spin](Bot%20Modes.md#-spin) finds wild Pokémon: `spin` (walk), `sweet_scent` (Gen 2) or `fastest`. |
| `switch_box_before_resets` | `false` | Let Soft Resets and Rock Smash make one trip to a PC when the party and the box are full. |
| `trainer_battles` | `stop` | Trainers met in Spin, Training, Fishing and Headbutt: `stop` (Manual mode) or `fight`. |
| `trainer_healing_items` | `except_rematches` | When trainer battles use healing items from the bag: `always`, `except_rematches` or `never`. |
| `hp_threshold` | `20` | HP percentage below which the bot heals or, before a catch, stops weakening. |
| `training_strategy` | `lead` | Which Pokémon [Training](Bot%20Modes.md#%EF%B8%8F-training) uses: `lead` or `lowest_level`. |
| `switch_strategy` | `first_available` | Who replaces a Pokémon that fainted or has no attacks left: `first_available` or `lowest_level`. |
| `new_move`, `stop_evolution`, `faint_action`, `lead_cannot_battle_action`, `banned_moves` | | See [Training](Bot%20Modes.md#%EF%B8%8F-training). |
