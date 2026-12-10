# PokéBot Gen2 (libmgba)
[![Python 3.14](wiki/images/badge_python.svg)](https://www.python.org/downloads/release/python-3149/) [![Code Formatting](wiki/images/badge_black.svg)](https://github.com/psf/black)

**PokéBot Gen2** is a shiny hunting bot for **Pokémon Crystal**, **Gold** and **Silver**, plus **Yellow, Red and Blue**. It is written in
Python and runs the games in `libmgba`, the mGBA emulator library. It's a port of
[40Cakes' PokéBot Gen3](https://github.com/40Cakes/pokebot-gen3) to the Game Boy and Game Boy Color.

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
- [Running 24/7 on a Raspberry Pi](#-running-247-on-a-raspberry-pi)
- [Configuration reference](#%EF%B8%8F-configuration-reference)
- [Development](#-development)
- [Differences from upstream](#-differences-from-upstream)
- [Attributions](#-attributions)

## ✨ Highlights

- 🎮 **Crystal, Gold, Silver, Yellow, Red and Blue.** Use the Gen 1 games for the Kanto starters and legendaries that Crystal doesn't have.
- 🔎 **Six bot modes:** Spin, Soft Resets, Fishing, Headbutt, Rock Smash and Manual.
- 🎲 **Varied soft resets.** Each reset gets a fresh RNG state, so DVs don't repeat.
- 🕐 **Time-of-day lock.** Hunt morning-only or night-only Pokémon at any hour.
- 📊 **Live dashboard.** A web page with live stats, history charts and optional live video, viewable from any device on your network.
- 🍓 **Runs 24/7 on a Raspberry Pi** as headless services.
- 💾 **`.pk2` export** for PKHeX, Discord webhooks and the upstream HTTP API.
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
| Ruby, Sapphire, Emerald, FireRed, LeafGreen | 3 | ❌ Removed (use [upstream](https://github.com/40Cakes/pokebot-gen3)) |

- Only known-good dumps are accepted (see `GB_ROMS` in [`modules/roms.py`](modules/roms.py)).
- No dump? Build a byte-identical ROM from the pret disassemblies:
  - [Building a clean Pokémon Crystal ROM](docs/building-crystal-rom.md)
  - [Building clean Gold and Silver ROMs](docs/building-gold-silver-roms.md)
  - [Building clean Yellow, Red and Blue ROMs](docs/building-gen1-roms.md)
- Put the `.gbc` / `.gb` file in `roms/`.

## 🔎 Bot modes

| Mode            | Gen 2   | Gen 1 | How to set it up | What the bot does |
|-----------------|:-------:|:-----:|------------------|-------------------|
| **Spin**        | ✅ | ✅ | Stand in grass or a cave. | Walks back and forth between two encounter tiles and runs from non-shinies. |
| **Soft Resets** | ✅ | ✅ | Save facing a gift Pokémon, the person giving it, or a stationary Pokémon. | Loads the save, presses A until a battle starts or a Pokémon joins the party, checks it, then resets. |
| **Fishing**     | ✅ | ✅ | Stand facing water. | Casts the best rod you own over and over. |
| **Headbutt**    | ✅ | ❌ | Stand facing a tree. | Headbutts the tree over and over. |
| **Rock Smash**  | ✅ | ❌ | Save facing a breakable rock on a map with Rock Smash encounters. | Smashes the rock, then soft resets to get it back. |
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

- **Spin:** Gen 1 and Gen 2 only roll for an encounter after a completed step, so the bot walks instead of turning
  on the spot like it does in Gen 3.
- **Soft Resets** and **Rock Smash** wait a random 0 to 255 frames after each reset, then wait until the RNG is in a
  state no earlier reset has used. Crystal's RNG is only two bytes and falls back into step after the title screen,
  so without this the same few hundred DV spreads came up again and again.
- **Fishing:** in Gen 2 the bot uses the rod registered to Select, or registers the best one. Gen 1 can't
  register items, so the bot moves the best rod to the top of the bag.
- **Gen 1 Soft Resets:** Gen 1 turns the player to face down when loading, so the bot turns back to the saved
  direction.
- **Space check:** every mode checks that the party or the current PC box has room, and stops with a message if not.
- **Trainers:** the bot doesn't fight trainer battles. Walk to the hunting spot yourself.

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
- **When it finds one:** the bot stops, makes a save state and writes a `.pk2` file of the Pokémon as it will be in
  Gen 2. PKHeX can import it into a Crystal save, or you can use the Time Capsule.

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/shiny-found.png, then replace this block with:
![Shiny found](wiki/images/readme/shiny-found.png) -->
> 📷 **Image placeholder:** a shiny encounter in Crystal, with the bot's DV readout.

## 📊 Encounter dashboard

A web page that shows the bot's stats as they happen. It only reads `stats.db` and never writes to it.

| Page        | URL                  | What it shows |
|-------------|----------------------|---------------|
| **Live**    | `/dashboard`         | Encounters per hour (with a 24 h chart), the current phase and the odds a shiny would have shown up by now, totals per species, DV records and near misses, the last 25 encounters, the shiny log, and optional live video |
| **History** | `/dashboard/history` | Shinies found vs. expected (luck), phase lengths, activity heatmap (weekday × hour), DV distributions vs. random, Hidden Power types, and a table of all shiny phases |

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/dashboard-live.png and dashboard-history.png, then replace this block with:
| Live | History |
|:----:|:-------:|
| ![Live page](wiki/images/readme/dashboard-live.png) | ![History page](wiki/images/readme/dashboard-history.png) |
-->
> 📷 **Image placeholders:** the Live page and the History page, side by side.

**Two ways to open it**

| Option         | How                                                           | Address                           | Notes |
|----------------|---------------------------------------------------------------|-----------------------------------|-------|
| **In the bot** | Set `enable: true` under `http_server` in `profiles/http.yml` | `http://127.0.0.1:8888/dashboard` | Updates instantly. The bot's HTTP server can also control the bot, so keep it on `127.0.0.1`. |
| **Standalone** | `python dashboard.py <profile name>`                          | `http://127.0.0.1:8889/`          | Read-only. Works whether or not the bot is running. |

Options for `dashboard.py`:

| Option         | Default     | Purpose |
|----------------|-------------|---------|
| `--host`       | `127.0.0.1` | `0.0.0.0` makes the dashboard reachable from your phone or other devices on your network |
| `--port`       | `8889`      | Port to listen on |
| `--database`   | profile's   | Read a different `stats.db` |
| `--no-browser` | off         | Don't open a browser tab |

**Extras**

- **Live video:** set `live_view.enable: true` in `profiles/http.yml`, then click **Show video**. The bot only takes
  screenshots while someone is watching, at up to `live_view.fps` frames per second (default 2). This works
  headless and without the HTTP server.
- **Several games, one database:** when Crystal and Gen 1 profiles share a `stats.db`, both pages get a game picker.
- **Full charts:** per-encounter charts and DV records need `log_encounters: true` in `profiles/logging.yml`.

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

## 🍓 Running 24/7 on a Raspberry Pi

Tested on a Raspberry Pi 3 (about 1 GB RAM) with 64-bit Raspberry Pi OS / Debian.

**Setup**

| Step | Command | What it does |
|:----:|---------|--------------|
| 1 | `git clone` the repo and copy your profile into `profiles/` | Gets the bot and your save onto the Pi |
| 2 | `./pi/build-libmgba.sh` | Builds mGBA 0.10.2 and libmgba-py from source into `mgba/`. ARM Linux has no prebuilt libmgba-py. No root needed, and it takes about 15 to 20 minutes on a Pi 3. |
| 3 | `./pi/update.sh` | Pulls the newest version, sets up `.venv` and the packages (including Tk), and installs and restarts both services |
| 4 | `./pi/update.sh` again | Run it again after each update or after you edit a service file |

**Services**

| Service                     | What it runs | Change it in |
|-----------------------------|--------------|--------------|
| `pokebot.service`           | The bot, headless, no audio or video. By default Soft Resets at 8× speed. | [`pi/pokebot.service`](pi/pokebot.service): profile, mode and speed |
| `pokebot-dashboard.service` | The standalone dashboard on **port 251**: `http://<pi address>:251/` | [`pi/pokebot-dashboard.service`](pi/pokebot-dashboard.service) |

**Disk space**

- Crystal writes the save on every soft reset, and the bot copies each one to the profile's `saves/` folder.
- Only the **25 newest save backups** are kept, so long runs don't fill the SD card.
- Save states in `states/` (including the ones made for shinies) are **never deleted**.
- The bot writes a save state when the service stops, so a restart picks up where it left off.

<!-- IMAGE PLACEHOLDER: Save as wiki/images/readme/pi-setup.jpg, then replace this block with:
![Raspberry Pi running the bot](wiki/images/readme/pi-setup.jpg) -->
> 📷 **Image placeholder:** the Pi running the bot, or the dashboard on a phone.

> Not on a Pi? `python pokebot.py <profile name> --headless --no-audio --no-video` runs headless on any machine.

## ⚙️ Configuration reference

Profile settings live in `profiles/*.yml`. These are the ones added or changed for this fork:

| File          | Setting                             | Values                            | Purpose |
|---------------|-------------------------------------|-----------------------------------|---------|
| `clock.yml`   | `gen2_time_of_day`                  | `real`, `morning`, `day`, `night` | Gen 2 only. Moves the clock to 7:00, 14:00 or 22:00 and stops it there. `real` leaves it alone. |
| `logging.yml` | `save_pk2`                          | `shiny`, `custom`, ...            | Which Pokémon to export as `.pk2` files |
| `logging.yml` | `log_encounters`                    | `true` / `false`                  | Log every encounter, not only shinies (needed for the full dashboard) |
| `logging.yml` | `shared_stats_database`             | a profile name, or `""`           | Write into another profile's `stats.db`, for example a Yellow profile writing into the Crystal one. Each game keeps its own phase. |
| `http.yml`    | `http_server.enable`                | `true` / `false`                  | The bot's HTTP server and `/dashboard` (port 8888) |
| `http.yml`    | `live_view.enable`, `live_view.fps` | `false`, `2`                      | Live video on the dashboard |
| `discord.yml` | (webhooks)                          |                                   | Shiny notifications show a DV table instead of nature and IVs |

The rest of the configuration (key mappings, Discord, OBS, cheats, catch filters, plugins) works as in upstream. See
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
| `test_smoke.py`                                  | Every module imports, and `--help` runs for both entry points |

- **Sprites:** [`utility/generate_crystal_sprites.py`](utility/generate_crystal_sprites.py) regenerates all Pokémon
  sprites from a [pret/pokecrystal](https://github.com/pret/pokecrystal) checkout.

## 🧹 Differences from upstream

**Added**

- Gen 1 and Gen 2 support: memory, battles, encounters, modes, symbol tables
- Encounter dashboard, Raspberry Pi scripts, CI and ROM-free tests
- Crystal sprites (all 251 species plus Unown A–Z, normal and shiny) and Johto badges

**Ported, with parts still missing**

| Area             | State |
|------------------|-------|
| Discord webhooks | ✅ Gen 2 data (DV table) |
| HTTP API         | ⚠️ Party, opponent and event stream work. Player, map and Pokédex return `null`. |
| Stream overlay   | ❌ Not ported yet |

**Removed (Gen 3 only)**

- The 23 Gen 3 bot modes and the Gen 3 battle handling
- Gen 3 symbol tables, event flags and vars, and the FRLG Safari data
- Gen 3 end-to-end tests and their save states
- Wiki pages about Gen 3 modes and games

**Merging upstream**

- Shared modules (`memory.py`, `pokemon.py`, `map.py`, `encounter.py`, the GUI, the HTTP server, ...) keep their
  Gen 3 branches, so upstream changes still merge cleanly.
- Files that upstream changes but this fork deleted show up as "deleted by us" conflicts. Keep them deleted with
  `git rm`, and delete any new Gen 3 mode or data file upstream adds.

## ❤ Attributions

This is a fork of [**PokéBot Gen3**](https://github.com/40Cakes/pokebot-gen3) by 40Cakes and its contributors.
Nearly everything that isn't game-specific is their work. Please support the original project, its
[Discord](https://discord.com/invite/UtxR3cazUa) and its [24/7 stream](https://www.youtube.com/@40_Cakes/streams),
but please don't take Gen 1 or Gen 2 questions there.

| Used for                                    | Project |
|---------------------------------------------|---------|
| Emulation                                   | [mGBA](https://github.com/mgba-emu/mgba), [libmgba-py](https://github.com/hanzi/libmgba-py/) |
| Symbols, sprites                            | [pret/pokecrystal](https://github.com/pret/pokecrystal), [pret/pokegold](https://github.com/pret/pokegold), [pret/pokeyellow](https://github.com/pret/pokeyellow), [pret/pokered](https://github.com/pret/pokered) |
| Species, move and item data (from upstream) | [pret/pokeemerald](https://github.com/pret/pokeemerald), [pret/pokeruby](https://github.com/pret/pokeruby), [pret/pokefirered](https://github.com/pret/pokefirered) |
| Other PokéBots                              | [PokéBot NDS](https://github.com/wyanido/pokebot-nds/) |
