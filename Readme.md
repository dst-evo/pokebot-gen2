# PokéBot Gen2 (libmgba)
[![Python 3.14](wiki/images/badge_python.svg)](https://www.python.org/downloads/release/python-3149/) [![Code Formatting](wiki/images/badge_black.svg)](https://github.com/psf/black)

**PokéBot Gen2** is a shiny hunting bot for **Pokémon Crystal**, **Gold** and **Silver**, plus **Yellow, Red and Blue**. It is written in
Python and runs the games in `libmgba`, the mGBA emulator library. It's built on
[40Cakes' PokéBot](https://github.com/40Cakes/pokebot-gen3) and brings it to the Game Boy and Game Boy Color.

<!-- IMAGE PLACEHOLDER: hero image. Save as wiki/images/readme/hero.png, then replace this block with:
![PokéBot Gen2](wiki/images/readme/hero.png) -->
> 📷 **Image placeholder:** main window running Crystal, with the encounter log.

## 📑 Contents

- [Highlights](#-highlights)
- [Supported games](#-supported-games)
- [Bot modes](#-bot-modes)
- [How shinies work in Gen 1 and Gen 2](#-how-shinies-work-in-gen-1-and-gen-2)
- [Encounter dashboard](#-encounter-dashboard)
- [Getting started](#-getting-started)
- [Streaming to YouTube and Twitch](#-streaming-to-youtube-and-twitch)
- [Configuration reference](#%EF%B8%8F-configuration-reference)
- [Development](#-development)
- [Feature status](#-feature-status)
- [Attributions](#-attributions)

## ✨ Highlights

- 🎮 **Crystal, Gold, Silver, Yellow, Red and Blue.** Use the Gen 1 games for the Kanto starters and legendaries that Crystal doesn't have.
- 🔎 **Bot modes** include Bug-Catching Contest, Safari Zone, Breeding, Spin, Training, Soft Resets, Catch and Check Stats, Mew Glitch, Fishing, Headbutt, Rock Smash, Celebi, Money Maker, Start the Game and Manual.
- 🎲 **Varied soft resets.** Each reset gets a fresh RNG state, so DVs don't repeat.
- 🕐 **Time-of-day lock.** Hunt morning-only or night-only Pokémon at any hour.
- 🥅 **Automatic catching.** The bot can weaken a shiny with False Swipe and sleep moves before it throws, handles
  roaming Pokémon, and changes PC boxes when they fill up.
- ⚔️ **Trainer battles.** Let hunting modes fight the trainers they meet with the whole party, or stop for you.
- 🔁 **Time Capsule trades.** `trade.py` moves a shiny from a Gen 1 save to a Gen 2 save and checks both saves
  before it installs them. [More](wiki/pages/Time%20Capsule.md)
- 📺 **Stream overlay** for OBS with the party, live DVs, logs and route encounters.
- 📊 **Live dashboard.** A dark-themed web page with live stats, history charts and a shiny Pokédex with `.pk1`/`.pk2` export.
- 🎮 **Play in the browser.** Watch the game live and take over with on-screen buttons or your keyboard, then hand
  control back to the bot.
- 🛠️ **Settings in the browser.** Edit the config files, pick the profile, mode and speed, and restart the bot from
  the dashboard's Settings page. Every config is checked before it's saved, and the old version is backed up.
- 🔴 **Streams to YouTube and Twitch by itself**, with the stream overlay: no OBS needed, headless too.
- 💾 **`.pk2` / `.pk1` export** for PKHeX, Discord webhooks and an HTTP API.
- 🖼️ **Crystal sprites** everywhere: GUI, Discord, dashboard and notifications.

## 🎮 Supported games

| Game                        | Generation | Status                                   |
|-----------------------------|:----------:|------------------------------------------|
| Pokémon Crystal 1.0 (US/EU) | 2          | ✅ Supported                              |
| Pokémon Crystal 1.1 (US/EU) | 2          | ✅ Supported                              |
| Pokémon Crystal (Australia) | 2          | ✅ Supported                              |
| Pokémon Yellow (US/EU)      | 1          | ✅ Supported                              |
| Pokémon Red / Blue (US/EU)  | 1          | ✅ Supported                              |
| Pokémon Gold (US/EU)        | 2          | ✅ Supported                              |
| Pokémon Silver (US/EU)      | 2          | ✅ Supported                              |

- Only known-good dumps are accepted (see `GB_ROMS` in [`modules/roms.py`](modules/roms.py)).
- No dump? Build a byte-identical ROM from the pret disassemblies:
  - [Building a clean Pokémon Crystal ROM](docs/building-crystal-rom.md)
  - [Building clean Gold and Silver ROMs](docs/building-gold-silver-roms.md)
  - [Building clean Yellow, Red and Blue ROMs](docs/building-gen1-roms.md)
- Put the `.gbc` / `.gb` file in `roms/`.

## 🔎 Bot modes

| Mode            | Gen 2   | Gen 1 | How to set it up | What the bot does |
|-----------------|:-------:|:-----:|------------------|-------------------|
| **Spin**        | ✅ | ✅ | Stand in grass or a cave. | Walks back and forth between two encounter tiles and runs from non-shinies. In Gen 2 it can use Sweet Scent instead (`encounter_method` in `battle.yml`). |
| **Training**    | ✅ | ✅ | Stand in grass near a Pokémon Center, with the Pokémon to train first in the party. | Trains the lead by default. Set `training_strategy: lowest_level` to spread experience across eligible teammates. When it's low on HP (`hp_threshold`), fainted or out of PP, walks to the closest Pokémon Center, heals and walks back. Shinies still stop the bot. |
| **Soft Resets** | ✅ | ✅ | Save facing a gift Pokémon, the person giving it, or a stationary Pokémon. | Loads the save, presses A until a battle starts or a Pokémon joins the party, checks it, then resets. |
| **Catch and Check Stats** | ❌ | ✅ | Save facing a Gen 1 legendary, with a free party slot and a ball (best: a Master Ball). | Catches it, opens its stats screen, works out the DVs from the stats and resets unless it would be shiny in Gen 2. [More](wiki/pages/Bot%20Modes.md#-catch-and-check-stats-gen-1) |
| **Mew Glitch** | ❌ | ✅ | Start in Cerulean City or on Route 24 with Teleport and both target trainers unbeaten. | Sets up the Route 24 glitch, saves in the game before the glitch, then resets and repeats the whole setup until the level 7 Mew has shiny DVs. No emulator save states. [More](wiki/pages/Bot%20Modes.md#mew-glitch-gen-1) |
| **Fishing**     | ✅ | ✅ | Stand facing water. | Casts the best rod you own over and over. |
| **Headbutt**    | ✅ | ❌ | Stand facing a tree. | Headbutts the tree over and over. |
| **Rock Smash**  | ✅ | ❌ | Save facing a breakable rock on a map with Rock Smash encounters. | Smashes the rock, then soft resets to get it back. |
| **Breeding** | ✅ | ❌ | Save facing the free Day-Care attendant on Route 34 with one parent already deposited. | Checks egg DVs when dropping off the second parent, then collects and hatches the shiny egg. [More](wiki/pages/Bot%20Modes.md#breeding-gen-2) |
| **Safari Zone** | ❌ | ✅ | Start in Fuchsia City or at the Safari gate. Each visit costs ¥500. Rare shinies often flee. | Hunts in the chosen area, throws only Safari Balls and pays for another visit when needed. [More](wiki/pages/Bot%20Modes.md#safari-zone-gen-1) |
| **Bug-Catching Contest** | ✅ | ❌ | Stand beside the National Park officer with a healthy lead and room for a catch. | Hunts a shiny or competes for a prize, verifies the team after judging and saves the catch. [More](wiki/pages/Bot%20Modes.md#bug-catching-contest-gen-2) |
| **Celebi** | Crystal 1.0/1.1 | ❌ | Bring a Spearow, a Pokémon with Cut and Poké Balls. Box 12, 13 or 14 must be empty and never used. | Switches on the GS Ball event with a PC glitch, brings the ball to Kurt, then resets in front of the shrine until Celebi is shiny. No save states. [More](wiki/pages/Bot%20Modes.md#celebi-crystal) |
| **Money Maker** | Crystal | ❌ | Start at Indigo Plateau with Surf, Fly and a strong party. | Repeats the Elite Four, buys medicine, and returns after wins or losses. The Hall of Fame saves automatically. [More](wiki/pages/Bot%20Modes.md#money-maker-crystal) |
| **Start the Game** | Crystal | ❌ | **Use a fresh profile.** Replacing a save overwrites the old game. Set names and starter in `new_game.yml`. | Starts a new game, names the player and rival, picks the starter (soft resetting for a shiny), gets the Mystery Egg, trains to level 7, fights the rival, brings the egg to Prof. Elm, skips the catching tutorial, beats the first trainers and gets their phone numbers, buys Poké Balls, then saves and starts Spin next to Cherrygrove City. [More](wiki/pages/Bot%20Modes.md#-start-the-game-crystal) |
| **Manual**      | ✅ | ✅ | Play yourself. | Watches and logs encounters. |

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/bot-modes.png, then replace this block with:
![Bot mode menu](wiki/images/readme/bot-modes.png) -->
> 📷 **Image placeholder:** the bot mode menu.

**Good Soft Resets targets**

| Game       | Gifts                                    | Stationary Pokémon                                     |
|------------|------------------------------------------|--------------------------------------------------------|
| Crystal    | Starters, Odd Egg, Eevee, ...            | Sudowoodo, Lapras, Snorlax, Suicune, Ho-Oh, Lugia, ... |
| Gold / Silver | Starters, Togepi Egg, Eevee, ...      | Sudowoodo, Lapras, Snorlax, Ho-Oh, Lugia, ...          |
| Yellow     | Pikachu, Bulbasaur, Charmander, Squirtle | Articuno, Zapdos, Moltres, Mewtwo, Snorlax, ...        |
| Red / Blue | Starters                                 | Articuno, Zapdos, Moltres, Mewtwo, Snorlax, ...        |

**Good to know**

- **Spin:** Gen 1 and Gen 2 only roll for an encounter after a completed step, so the bot walks back and forth
  instead of turning on the spot.
- **Soft Resets** and **Rock Smash** wait a random 0 to 255 frames after each reset, then wait until the RNG is in a
  state no earlier reset has used. Crystal's RNG is only two bytes and falls back into step after the title screen,
  so without this the same few hundred DV spreads came up again and again.
- **Fishing:** in Gen 2 the bot uses the rod registered to Select, or registers the best one. Gen 1 can't
  register items, so the bot moves the best rod to the top of the bag.
- **Gen 1 Soft Resets:** Gen 1 turns the player to face down when loading, so the bot turns back to the saved
  direction.
- **Space check:** if the party and the current PC box are both full, Spin, Training, Fishing, Headbutt, Safari Zone
  and the Bug-Catching Contest walk to a Pokémon Center PC, switch to the first box with space (the game saves, as
  it does on any box change) and go back. Soft Resets and Rock Smash only do this with
  `switch_box_before_resets: true`. Other modes that need the space stop with a message.
- **Before catching**, the bot tries False Swipe and sleep moves when that is safe. Set
  `weaken_before_catching: false` in `battle.yml` to throw right away.
- **Training settings** live in `battle.yml`: `hp_threshold`, `faint_action`, `lead_cannot_battle_action`,
  `new_move` (`stop`, `cancel` or `learn_best`; the default `stop` pauses at every fifth move), `stop_evolution`
  and `banned_moves`. Training defaults to the lead. The optional `lowest_level` training strategy switches once
  at the start of ordinary wild battles. `switch_strategy` controls replacements after a faint or exhausted moves.
- **Trainer battles** are automated during Start the Game, Money Maker, Celebi, the Mew Glitch setup and active Crystal
  rematch rounds. Spin, Training, Fishing and Headbutt pause in Manual by default. Set `trainer_battles: fight` in
  `battle.yml` to let them battle with the whole party.
- **Roaming Raikou and Entei** use the catch settings in English Crystal revisions 0 and 1 and English Gold
  and Silver revision 0. Gold and Silver also include roaming Suicune. Scripted encounters are excluded.
  The catch block list applies to roamers and shinies.
- **If saving after a catch fails**, the bot stops in Manual and tries to keep a `CatchRecovery` state.
  Save in-game before restarting. Keep the emulator open if the recovery write also failed.

### Save protection and updates

Start the Game pauses on existing or uncertain progress. Use a fresh profile. See the
[one-run replacement and restore instructions](wiki/pages/Bot%20Modes.md#-start-the-game-crystal)
before deliberately replacing a Crystal save.

For zip installations the updater checks the staged release before replacing packaged files. Leave
`.pokebot-update` in place until the next launch succeeds. If installation or the first startup is interrupted,
close other bot instances and run `python pokebot.py` again to restore the previous files. After a locked-file
or disk-space error, close the process using the files or free space first. The updater leaves profiles,
ROMs, local plugins and configuration in place. Python packages installed by pip belong to the environment
and are outside this rollback.

## 🌟 How shinies work in Gen 1 and Gen 2

Gen 2 has no personality value. Shininess comes from the four DVs alone:

| DV      | Shiny values                 |
|---------|------------------------------|
| Attack  | 2, 3, 6, 7, 10, 11, 14 or 15 |
| Defense | 10                           |
| Speed   | 10                           |
| Special | 10                           |

- **Odds:** 1 in 8192.
- **Logging:** the bot logs every encounter with its DVs, DV sum and "DVs away from shiny".
- **Gen 1:** Gen 1 has no shinies, but DVs carry over when a Pokémon is moved to Gen 2. The bot treats a Gen 1
  Pokémon as shiny if its DVs would be shiny in Crystal.
- **When it finds one:** the bot stops, makes a save state and writes a PKHeX file of the Pokémon: a `.pk2` in
  Crystal, a `.pk1` in Gen 1. A `.pk1` keeps the DVs, so PKHeX can import it into a Gen 1 save or move it into a
  Crystal save, where it shows up shiny. To trade it in-game, see [Time Capsule](wiki/pages/Time%20Capsule.md) for the standalone
  `trade.py` command. It runs on copies by default.

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/shiny-found.png, then replace this block with:
![Shiny found](wiki/images/readme/shiny-found.png) -->
> 📷 **Image placeholder:** a shiny encounter in Crystal, with the bot's DV readout.

## 📊 Encounter dashboard

A web page that shows the bot's stats as they happen. It only reads `stats.db` and never writes to it.
Changes (Settings, Profiles) go through a small separate helper, `control.py`.
The menu button (☰, top left) opens the pages. All pages, and the bot's own web UI at `/`, use the same dark
palette.

| Menu         | Page         | URL                   | What it shows |
|--------------|--------------|-----------------------|---------------|
| **Profiles** | **Profiles** | `/dashboard/profiles` | All profiles (game, last played, save backups, states, size): make one active (restarts the bot), download saves and states, load an earlier save backup, state or uploaded file, duplicate, rename, delete (moved to `profiles/_trash/`, can be restored), and create a new profile from a ROM, a `.sav` or a save state |
| **Data**     | **Live**     | `/dashboard`          | Encounters per hour (with a 24 h chart), the current phase and the odds a shiny would have shown up by now, totals per species, DV records and near misses **for the current phase**, the last 25 encounters, and the shiny log. During Money Maker, also its runs, wins, losses and earnings |
| **Data**     | **History**  | `/dashboard/history`  | Shinies found vs. expected (luck), phase length distribution, activity heatmap (weekday × hour), DV distributions vs. random, Hidden Power types, **all-time DV records**, and a table of all shiny phases |
| **Data**     | **Shinies**  | `/dashboard/shinies`  | A shiny Pokédex of all 251 Pokémon (greyed out until caught shiny): first caught, where, DVs, and every shiny with a `.pk1`/`.pk2` export |
| **Data**     | **Fights**   | `/dashboard/fights`   | The rematch rounds the bot made (when, why, each fight with its prize, berries, gifts, money and balls before and after) and every trainer battle it fought |
| **Data**     | **Trainer**  | `/dashboard/trainer`  | The running game: trainer card, badges, party, bag, and the Pokégear phone contacts with their rematch and gift flags |
| **Data**     | **Guide**    | `/dashboard/guide`    | A Professor Oak Challenge walkthrough for Crystal that follows your badges and Pokédex |
| **Bot**      | **Play**     | `/dashboard/play`     | Live video of the game, on-screen Game Boy buttons and keyboard controls (your `keys.yml` mapping), take control / hand back, and the bot mode and speed, changed live |
| **Bot**      | **Settings** | `/dashboard/settings` | The services (state, restart / stop / start, last log lines), the run options (profile, bot mode, speed; saved for the next start or applied live) and an editor for the YAML config files |
| **Bot**      | **About**    | `/dashboard/about`    | Version, profile, Python and system, and credits |

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/dashboard-live.png and dashboard-history.png, then replace this block with:
| Live | History |
|:----:|:-------:|
| ![Live page](wiki/images/readme/dashboard-live.png) | ![History page](wiki/images/readme/dashboard-history.png) |
-->
> 📷 **Image placeholders:** the Live page and the History page, side by side.

**Two ways to open it**

| Option         | How                                                           | Address                           | Notes |
|----------------|---------------------------------------------------------------|-----------------------------------|-------|
| **In the bot** | On by default (`enable: true` under `http_server` in `profiles/http.yml`) | `http://127.0.0.1:8888/dashboard` | Updates instantly. The bot's HTTP server can also control the bot, so keep it on `127.0.0.1`. Its Settings page is read-only. |
| **Standalone** | `python dashboard.py <profile name>`                          | `http://127.0.0.1:8889/`          | Read-only. Works whether or not the bot is running. |

Options for `dashboard.py`:

| Option         | Default     | Purpose |
|----------------|-------------|---------|
| `--host`       | `127.0.0.1` | `0.0.0.0` makes the dashboard reachable from your phone or other devices on your network |
| `--port`       | `8889`      | Port to listen on |
| `--database`   | profile's configured database | Override the local or shared `stats.db` |
| `--no-browser` | off         | Don't open a browser tab |
| `--password-file` | `profiles/_dashboard_password` | If this file holds a password, the dashboard asks for it (once a week per browser). Without it, anyone who can reach the dashboard can use it. |
| `--allowed-host` | none      | A host name the dashboard is opened with, besides IP addresses, `localhost` and the machine's name (e.g. behind a reverse proxy). Other names are refused (DNS rebinding). Repeatable. |
| `--control`    | none        | Where the control helper listens (`unix:/path/to/socket` or `http://127.0.0.1:<port>`). Without it, the Settings page can't change anything. |
| `--bot-api`    | from `http.yml` | Where the bot's HTTP server listens, for the Play page's buttons and live mode/speed changes. By default taken from `http_server` in the profile's `http.yml`, if it is enabled. |

**Settings page**

- The dashboard itself never writes anything. The Settings page's changes go through a separate **control helper**
  (`python control.py <profile> --socket <path>`), which can only write in `profiles/` and only do the actions
  listed above.
- **Config files:** shared files in `profiles/`, or a profile's own copy in `profiles/<profile>/`. Each file is
  checked against the bot's own rules before saving, so a typo can't stop the bot from starting. The old version
  goes to `profiles/_config-backups/` (newest 20 per file), and any backup can be loaded back.
  `customcatchfilters.py` can't be edited there, on purpose.
- **Profiles** are switched on the Profiles page, and the **bot mode and speed** on the Play page. Both are saved to
  `profiles/_service.env`, which the Raspberry Pi services read on start.
- The bot reads its config when it starts, so restart it after saving.

**Play page**

- **Video:** turn it on in the Settings page's **Video** card (it saves `live_view` to `http.yml`), or set
  `live_view.enable: true` in `profiles/http.yml` yourself, and restart the bot. The bot only takes screenshots
  while the Play page is open, at up to `live_view.fps` frames per second (default 2, up to 30; 10-15 feels good for
  playing), and only sends a frame when the picture changed. This works headless and without the HTTP server.
- **Buttons and keyboard:** need the bot's HTTP server (`http_server.enable: true`, on `127.0.0.1`). **Take control**
  switches the bot to Manual at 1× (the buttons only work in Manual mode), **Hand back** returns to the mode and speed
  it had before (the bot remembers them, so it works from any device). **Bot mode and speed** change the running bot,
  or, while it is off, what it starts with. The keyboard uses the `gb:` keys from `keys.yml`, as in the bot's own window.
- The dashboard only passes a few of the bot's API calls on (reading the state, `/emulator` and `/input`).

**Extras**

- **Several games, one database:** when Crystal and Gen 1 profiles share a `stats.db`, both pages get a game picker.
- **Full charts:** per-encounter charts and DV records need `log_encounters: true` in `profiles/logging.yml` (the default; a switch on the Settings page).

More detail: [Encounter Dashboard](wiki/pages/Encounter%20Dashboard.md) on the wiki.

## ❓ Getting started

1. Install **Python 3.11 or newer** (3.14 recommended).
2. Put a supported ROM in `roms/`.
3. Run `python pokebot.py`.
   - On first start it installs the Python packages it needs and downloads libmgba-py (Windows, macOS, x86-64
     Linux).
   - Then it asks you to create a profile.
4. Load your save, pick a bot mode, and let it run.

**Command-line options**

| Option                    | Purpose |
|---------------------------|---------|
| `<profile name>`          | Start this profile directly |
| `-m`, `--bot-mode "Spin"` | Mode to start in (default: Manual) |
| `-s`, `--emulation-speed` | `0` (unthrottled), `1`, `2`, `3`, `4`, `8`, `16` or `32` |
| `-hl`, `--headless`       | No GUI, console only |
| `-nv`, `--no-video`       | Start with video off |
| `-na`, `--no-audio`       | Start with audio off |
| `-d`, `--debug`           | Extra debug menu |

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/profile-select.png, then replace this block with:
![Profile selection](wiki/images/readme/profile-select.png) -->
> 📷 **Image placeholder:** the profile selection screen.

> Headless on any machine: `python pokebot.py <profile name> --headless --no-audio --no-video`.

## 🔴 Streaming to YouTube and Twitch

The bot can stream to YouTube, Twitch or both at once through [ffmpeg](https://ffmpeg.org/), without OBS.

- It shows the game with the same [stream overlay](wiki/pages/Configuration%20-%20OBS.md#stream-overlay) as in OBS,
  which a headless Chromium renders. Without the overlay, the game sits on a colour or a picture.
- The stream keeps its pace whatever the bot does (8× speed, loading a save state), and when you take control on
  the Play page, viewers see you play.
- If the connection breaks, the bot connects again. With two destinations, the other one goes on.
- To check that your computer is fast enough, record into a file first.
- The stream keys live in files of their own, never in a `.yml` file or the bot's messages.
- The game's sound is streamed on Linux and macOS, not on Windows.

Setup: [Streaming to YouTube and Twitch](wiki/pages/Streaming%20to%20YouTube%20and%20Twitch.md) on the wiki.

## ⚙️ Configuration reference

Profile settings live in `profiles/*.yml`. These are the ones added or changed for this fork:

| File          | Setting                             | Values                            | Purpose |
|---------------|-------------------------------------|-----------------------------------|---------|
| `clock.yml`   | `gen2_time_of_day`                  | `real`, `morning`, `day`, `night` | Gen 2 only. Moves the clock to 7:00, 14:00 or 22:00 and stops it there. `real` leaves it alone. |
| `logging.yml` | `save_pk2`                          | `shiny`, `custom`, ...            | Which Pokémon to export as `.pk2` files (`.pk1` in Gen 1) |
| `logging.yml` | `log_encounters`                    | `true` / `false`                  | Log every encounter, not only shinies (default `true`; needed for the full dashboard) |
| `logging.yml` | `shared_stats_database`             | a profile name, or `""`           | Write into another profile's `stats.db`, for example a Yellow profile writing into the Crystal one. Each game keeps its own phase. |
| `http.yml`    | `http_server.enable`                | `true` / `false`                  | The bot's HTTP server and `/dashboard` (port 8888) |
| `http.yml`    | `live_view.enable`, `live_view.fps` | `false`, `2`                      | Live video on the dashboard |
| `battle.yml`  | `auto_catch`, `save_after_catching` | `true`, `false`                   | Catch a shiny with Poké Balls and keep hunting (and save the game after), or stop in Manual mode. Also on the dashboard's Settings page |
| `battle.yml`  | `weaken_before_catching`, `switch_to_weaken` | `true`, `false`         | Use False Swipe and sleep moves before throwing balls, and whether one switch is allowed for it |
| `battle.yml`  | `encounter_method`                  | `spin`, `sweet_scent`, `fastest`  | How Spin finds wild Pokémon (Sweet Scent in Gen 2 only) |
| `battle.yml`  | `trainer_battles`, `trainer_healing_items` | `stop` / `fight`; `except_rematches`, `always`, `never` | Whether hunting modes fight trainers, and when trainer battles use healing items |
| `battle.yml`  | `switch_box_before_resets`          | `false`                           | Let Soft Resets and Rock Smash change a full PC box first |
| `battle.yml`  | `hp_threshold`, `new_move`, `faint_action`, ... | `20`, `stop`, `flee`, ...         | Training and trainer battles: when to heal, what to do with new moves, fainting and evolution |
| `breeding.yml` | `method`, `second_parent`          | `check_at_drop_off` / `hatch_all`, `1` to `6` | [Breeding](wiki/pages/Bot%20Modes.md#breeding-gen-2) |
| `safari.yml`  | `area`, `keep_money`, `minimum_balls` | `center`, `5000`, `10`          | [Safari Zone](wiki/pages/Bot%20Modes.md#safari-zone-gen-1) |
| `bug_contest.yml` | `strategy`, `freeze_clock`      | `shiny` / `prize`, `false`        | [Bug-Catching Contest](wiki/pages/Bot%20Modes.md#bug-catching-contest-gen-2) |
| `money_maker.yml` | `target_money`, `max_runs`, `max_losses_in_a_row`, ... | `0`, `0`, `3`, ... | [Money Maker](wiki/pages/Bot%20Modes.md#money-maker-crystal) stop limits, healing and shopping |
| `rematch.yml` | `enable`, `poke_balls_target`, ...  | `false`, `50`, ...                | [Rematch round](wiki/pages/Configuration%20-%20Rematch%20Round.md) (Crystal): earn Poké Ball money, pick berries and train a Pidgey while hunting |
| `discord.yml` | (webhooks)                          |                                   | Shiny notifications show a DV table instead of nature and IVs |
| `stream.yml`  | `enable`, `destinations`, `overlay`, `resolution`, ... | `false`, `youtube`, `true`, `1080p` | The bot's own stream through ffmpeg. See [Streaming to YouTube and Twitch](wiki/pages/Streaming%20to%20YouTube%20and%20Twitch.md). |
| `_service.env` | `POKEBOT_PROFILE`, `POKEBOT_MODE`, `POKEBOT_SPEED` | profile, mode, speed  | Written by the dashboard's Settings page. A service that runs the bot (for example on a Raspberry Pi) can start it with these. |

The rest of the configuration (key mappings, Discord, OBS, streaming, cheats, catch filters, plugins) is described in
the [wiki](wiki/Readme.md).

## 🧪 Development

- **CI:** GitHub Actions runs Black (`--line-length 120`) and the test suite on Python 3.11, 3.13 and 3.14
  (`.github/workflows/ci.yml`).
- **Tests:** none of them need a ROM. Run them with `python -m unittest discover -s tests -t .`.

| Test file                                        | Covers |
|--------------------------------------------------|--------|
| `test_gen2_pokemon.py`, `test_gen2_dvs.py`       | All 65,536 DV combinations, Unown letters, Hidden Power, gender, struct parsing |
| `test_gen2_game_data.py`                         | Every symbol the Gen 2 code uses exists in every Crystal, Gold and Silver symbol file |
| `test_gen1.py`                                   | Gen 1 Pokémon structs and the conversion to Gen 2 |
| `test_stats_database.py`, `test_stats_shared.py` | Stats database with Gen 2 encounters, and shared databases |
| `test_dashboard.py`, `test_http_dashboard.py`    | Dashboard data, history and both web servers |
| `test_stream_overlay.py`                         | OBS Browser Source and Yellow, Gold and Crystal data fixtures (adapter tests use Node.js 22 or newer) |
| `test_auto_catch.py`, `test_weaken.py`, `test_trainer_battle.py` | Catching, weakening before a catch, and trainer battles |
| `test_breeding.py`, `test_safari.py`, `test_bug_contest.py`, `test_mew_glitch.py`, `test_money_maker.py`, `test_sweet_scent.py` | The rules and decisions of these modes |
| `test_pc_return.py`                              | Changing PC boxes and returning to the hunting spot |
| `test_time_capsule.py`                           | Trades: link cable, save checks, backups and rollback |
| `test_durable_files.py`                          | Replacing files: disk full, failed swaps, two writers at once, leftovers of a crash |
| `test_recovery.py`                               | Going on after a crash: dying at every write of a catch, damaged or contradicting files, save backups |
| `test_rng_history.py`                            | The used RNG states of soft resets: small writes, the old file, a half written end, starting over |
| `test_discord.py`, `test_obs.py`                 | Discord messages (order, failures, rate limits, urgent ones first), Rich Presence and OBS after a restart |
| `test_alerts.py`                                | Alerts after a stop, the watchdog, noticing a hunt that does not get anywhere, and starting a mode again after an error |
| `test_shutdown.py`                              | How the bot ends: fatal errors, stuck threads, repeated signals, a locked stats database, output that nobody reads |
| `test_control.py`                                | Control helper: config validation and backups, run options, service allowlist, and the dashboard-to-helper path |
| `test_gb_pathfinding.py`                         | Path finding across maps (walls, connections, doors, ledges, grass avoidance) for Training and box switching |
| `test_stream_output.py`, `test_stream_overlay_pictures.py` | The bot's own stream: the ffmpeg command, stream keys, restarts, the HTTP API, and short runs of the real ffmpeg and Chromium |
| `test_rematch_recovery.py`                      | Rematch rounds after a failed purchase, when trainers come within or out of reach, and after a restart |
| `test_stuck_battles.py`                         | Failed escapes, forced replacements, trapped Pokémon, time limits for battles and waits, PC box choice, healing in Spin |
| `test_smoke.py`                                  | Every module imports, and `--help` runs for both entry points |

- **Sprites:** [`utility/generate_crystal_sprites.py`](utility/generate_crystal_sprites.py) regenerates all Pokémon
  sprites from a [pret/pokecrystal](https://github.com/pret/pokecrystal) checkout.

## 🧩 Feature status

| Area             | State |
|------------------|-------|
| Discord webhooks | ✅ Shiny notifications with a DV table |
| HTTP API         | ✅ Party, opponent, player, player avatar, Pokédex, items, PC boxes, event flags, map, map encounters and the event stream work. See [HTTP Server](wiki/pages/Configuration%20-%20HTTP%20Server.md). |
| Stream overlay   | ✅ Gen 1 and 2 [OBS Browser Source](wiki/pages/Configuration%20-%20OBS.md#stream-overlay) with the encounter list, last shinies, DVs, phase and lifetime statistics |
| Streaming        | ✅ To YouTube and Twitch through ffmpeg, with the stream overlay (`stream.yml`). No game sound. |
| Plugins          | ✅ Battle start, encounter and outcome events. Evolution, egg, pickup and whiteout events aren't called yet. See [Plugins](wiki/pages/Customisation%20-%20Plugins.md). |
| Time Capsule trades | ✅ Yellow, Red and Blue to Crystal. Gold and Silver use the same code but haven't been tested end to end. |

## ❤ Attributions

This is a fork of [**40Cakes' PokéBot**](https://github.com/40Cakes/pokebot-gen3) and builds on the work of its contributors.
Nearly everything that isn't game-specific is their work. Please support the original project, its
[Discord](https://discord.com/invite/UtxR3cazUa) and its [24/7 stream](https://www.youtube.com/@40_Cakes/streams),
but please don't take Gen 1 or Gen 2 questions there.

| Used for                                    | Project |
|---------------------------------------------|---------|
| Emulation                                   | [mGBA](https://github.com/mgba-emu/mgba), [libmgba-py](https://github.com/hanzi/libmgba-py/) |
| Symbols, sprites                            | [pret/pokecrystal](https://github.com/pret/pokecrystal), [pret/pokegold](https://github.com/pret/pokegold), [pret/pokeyellow](https://github.com/pret/pokeyellow), [pret/pokered](https://github.com/pret/pokered) |
| Species, move and item data                 | [pret/pokeemerald](https://github.com/pret/pokeemerald), [pret/pokeruby](https://github.com/pret/pokeruby), [pret/pokefirered](https://github.com/pret/pokefirered) |
| Other PokéBots                              | [PokéBot NDS](https://github.com/wyanido/pokebot-nds/) |
