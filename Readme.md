# PokéBot Gen2 (libmgba)
[![Python 3.14](wiki/images/badge_python.svg)](https://www.python.org/downloads/release/python-3149/) [![Code Formatting](wiki/images/badge_black.svg)](https://github.com/psf/black)

**PokéBot Gen2** is a shiny hunting bot for **Pokémon Crystal** (and **Yellow, Red and Blue**), written in Python, that runs `libmgba` and the mGBA
Python bindings under the hood. It is a port of [40Cakes' PokéBot Gen3](https://github.com/40Cakes/pokebot-gen3) to
the Game Boy Color: the emulator, GUI, profiles, stats database, Discord webhooks and HTTP API come from the Gen 3
bot, and the game-specific parts (memory layout, battles, encounters, bot modes) have been rewritten for Crystal.

It can run on a desktop with the usual GUI, or headless around the clock on a Raspberry Pi, with a live encounter
dashboard you can open from any device on your network.

# 🎮 Supported games

| Game                        | Status       |
|-----------------------------|--------------|
| Pokémon Crystal 1.0 (US/EU) | ✅ Supported |
| Pokémon Crystal 1.1 (US/EU) | ✅ Supported |
| Pokémon Crystal (Australia) | ✅ Supported |
| Pokémon Yellow (US/EU)      | ✅ Supported |
| Pokémon Red / Blue (US/EU)  | ✅ Supported |
| Pokémon Gold / Silver       | ❌ Recognised, but not supported yet (no symbol tables) |

Only known-good dumps are accepted (see `GB_ROMS` in [`modules/roms.py`](modules/roms.py)). If you don't have one,
you can build a byte-identical Crystal ROM from the pret disassembly: see
[Building a clean Pokémon Crystal ROM](docs/building-crystal-rom.md) and
[Building clean Yellow, Red and Blue ROMs](docs/building-gen1-roms.md). Put the `.gbc` file in `roms/`.

Gen 3 games are no longer supported: their bot modes, battle handling, symbol tables, tests and wiki pages have been
removed (see [What was removed from upstream](#-what-was-removed-from-upstream)).

# 🔎 Bot modes

| Mode            | What it does |
|-----------------|--------------|
| **Spin**        | Walks back and forth between two encounter tiles in grass or a cave. Crystal only rolls for an encounter after a completed step, so unlike Gen 3 it can't just turn on the spot. Runs from anything that isn't shiny. |
| **Soft Resets** | Save in front of a gift Pokémon or the person giving it (starters, Odd Egg, ...) or a stationary Pokémon (Sudowoodo, Lapras, Snorlax, Suicune, Ho-Oh, Lugia, ...), facing it. The bot loads the save, presses A until a battle starts or a Pokémon joins the party, checks it and resets. |
| **Fishing**     | Stand facing water. Uses the rod registered to Select, or registers the best rod you own. |
| **Headbutt**    | Headbutts the tree in front of the player over and over. |
| **Rock Smash**  | Save facing a breakable rock on a map with Rock Smash encounters (Cianwood City, Route 40, Dark Cave, Slowpoke Well B1F). Smashes it, then soft resets to get the rock back. |
| **Manual**      | You play, the bot watches and logs encounters. |

The Gen 3 modes from upstream (Static Soft Resets, Starters, Sweet Scent, Daycare, Safari, ...) have been removed.
The bot does not fight trainer battles: move to the hunting spot yourself.

The modes check that there is room in the party or the current PC box for a caught or received Pokémon, and stop
with a message if there isn't.

# 🟡 Gen 1 (Yellow, Red, Blue)

Crystal can't complete the National Dex: the Kanto starters, Articuno, Zapdos, Moltres and Mewtwo are only in the
Gen 1 games. Yellow gives you all three starters.

- **Shiny in Crystal.** Gen 1 has no shinies, but a Pokémon keeps its DVs when it is moved to Gen 2, and Gen 2
  decides shininess from the DVs alone. So the bot treats a Gen 1 Pokémon whose DVs would be shiny in Crystal as a
  shiny (same 1 in 8192 odds), stops, makes a save state and exports a `.pk2` of the Pokémon as it will be in
  Gen 2. PKHeX can import that file straight into a Crystal save; a Time Capsule trade works too.
- **Modes:** Spin, Soft Resets and Fishing. Gen 1 has no Headbutt or Rock Smash. Soft Resets: save facing the
  Pokémon or the person giving it, and start the mode while still facing it (Gen 1 turns the player to face down
  when loading a save, so the bot turns back.) Fishing uses the best rod in the bag and moves it to the top of the
  bag, because Gen 1 can't register items to Select. No time of day, because Gen 1 has no clock.
- **One database for both games (optional).** Set `shared_stats_database` in the Gen 1 profile's `logging.yml` to
  the name of your Crystal profile, and its encounters go into the Crystal profile's `stats.db`: one dashboard,
  combined totals. Every encounter records which game it came from, and each game keeps its own shiny phase. Both
  bots can run at the same time.
- Encounters are stored by National Dex number, so Gen 1 encounters show the same (Crystal) sprites.

# ✨ Gen 2 features

- **Shinies by DVs.** Gen 2 has no personality value: a Pokémon is shiny when its Defense, Speed and Special DVs
  are 10 and its Attack DV is 2, 3, 6, 7, 10, 11, 14 or 15 (1 in 8192). The bot reads the DVs, logs every encounter
  with its DVs to the profile's `stats.db`, and tracks the DV sum and how close each encounter was to shiny.
- **Soft-reset RNG fix.** Crystal's RNG state is only two bytes, and after the title screen the game falls back
  into step, so resetting with a fixed timing gave the same few hundred DV spreads over and over. The Soft Resets
  and Rock Smash modes now wait a random 0 to 255 frames in the overworld, then wait until the RNG is in a state
  that no earlier reset has used, so each reset gives different DVs.
- **Time of day lock.** Set `gen2_time_of_day` in `profiles/clock.yml` to `morning`, `day` or `night` and the bot
  moves Crystal's clock forward to 7:00, 14:00 or 22:00 and stops it there. Morning-only and night-only Pokémon can
  then be hunted at any hour. `real` (the default) leaves the clock alone.
- **PKHeX files.** Shinies and other Pokémon you choose in `profiles/logging.yml` (`save_pk2`) are saved as `.pk2`
  files that PKHeX can import.
- **Discord webhooks.** Shiny notifications show a DV table instead of nature and IVs. The stream overlay has not
  been ported yet.
- **HTTP API.** The party, opponent and event stream endpoints return Gen 2 data. Player, map and Pokédex data
  return `null` until they are ported.

# 📊 Live encounter dashboard

A web page that updates as encounters happen: encounters per hour (with a 24-hour chart), the current shiny phase
and the chance a shiny would have shown up by now, totals per species, DV records and near misses, the last 25
encounters with their DVs, and the shiny log. It only ever reads `stats.db`.

- **In the bot:** enable the HTTP server (`enable: true` in `profiles/http.yml`) and open
  `http://127.0.0.1:8888/dashboard` while the bot runs.
- **Standalone:** `python dashboard.py <profile name>` starts a read-only server on `http://127.0.0.1:8889/`. It
  works whether or not the bot is running. Add `--host 0.0.0.0` to open it from your phone or other devices on
  your network, and `--port` / `--no-browser` as needed.

For per-encounter charts and DV records, turn on `log_encounters` in `profiles/logging.yml`. See the
[Encounter Dashboard](wiki/pages/Encounter%20Dashboard.md) wiki page for details.

# 🍓 Running 24/7 on a Raspberry Pi

The bot runs headless on a Raspberry Pi (64-bit Raspberry Pi OS or Debian, tested on a Pi 3 with about 1 GB of
RAM). The scripts are in [`pi/`](pi/):

1. Clone the repository on the Pi and copy your profile (with its save file) into `profiles/`.
2. **Build mGBA and libmgba-py from source.** There is no prebuilt libmgba-py for ARM Linux, so run
   `./pi/build-libmgba.sh` once as your normal user. It builds mGBA 0.10.2 without any GUI or optional libraries and
   puts the bindings in `mgba/`. This needs no root and takes about 15 to 20 minutes on a Pi 3.
3. **Install and start the services** with `./pi/update.sh`. It pulls the newest version, creates `.venv`, installs
   the Python packages (and Tk), and installs two systemd services that start at boot:
   - `pokebot.service`: the bot, headless, without audio or video. Edit the profile, bot mode and emulation speed
     in [`pi/pokebot.service`](pi/pokebot.service) (by default `--bot-mode "Soft Resets" --emulation-speed 8`).
   - `pokebot-dashboard.service`: the standalone dashboard on port **251**, reachable from your network at
     `http://<pi address>:251/`.
4. Run `./pi/update.sh` again whenever you want to update the bot or after changing a service file.

The bot writes a save state when the service stops, so a restart picks up where it left off.

**Disk space:** Crystal writes the save game on every soft reset, and the bot copies each save into the profile's
`saves/` folder. To keep a long run from filling the SD card, only the **25 newest save backups** are kept. Save
states in `states/`, including the ones made for shiny encounters, are **never deleted**.

Without the Pi scripts you can still run the bot headless anywhere with
`python pokebot.py <profile name> --headless --no-audio --no-video`.

# ❓ Getting started on a desktop

1. Install Python 3.11 or newer (3.14 recommended).
2. Put a supported Crystal ROM in `roms/`.
3. Run `python pokebot.py`. On the first start it installs the Python packages it needs and downloads libmgba-py
   (Windows, macOS and x86-64 Linux), then asks you to create a profile.
4. Load your save, pick a bot mode from the menu, and let it run.

The [wiki](wiki/Readme.md) is inherited from the Gen 3 bot. The pages about Gen 3 modes and games have been removed;
the rest (installation, key mappings, profiles, Discord, the HTTP server, the statistics database) still applies,
although some screenshots show Gen 3 games.

# 🧹 What was removed from upstream

To keep the fork small and focused on Crystal, these Gen 3-only parts of upstream were deleted:

- the Gen 3 bot modes and listeners in `modules/modes/` (including `modules/modes/util/`), and the Gen 3 battle
  handling (`battle_handler.py`, `battle_strategies/`, Safari and Pokéblock helpers, naming-screen keyboard, PC
  and mart navigation, `save_data.py`)
- the Gen 3 symbol tables and patches, event flag and event var lists, and the FRLG Safari catch strategies in
  `modules/data/`
- the Gen 3 end-to-end tests and their save states in `tests/`
- the wiki pages for Gen 3 modes, games and the upstream stream, and the images only they used

Shared modules that contain both Gen 2 and Gen 3 branches (`memory.py`, `pokemon.py`, `map.py`, `encounter.py`, the
GUI, the HTTP server, ...) were left as they are, so upstream changes to them still merge cleanly. When merging
upstream, git reports files that upstream changed but this fork deleted as "deleted by us" conflicts; keep them
deleted with `git rm`. A new Gen 3 mode or data file that upstream adds can be deleted the same way.

# ❤ Attributions

This project is a fork of [**PokéBot Gen3**](https://github.com/40Cakes/pokebot-gen3) by 40Cakes and its
contributors. Nearly everything that isn't Crystal-specific is their work. Please support the original project and
its [Discord](https://discord.com/invite/UtxR3cazUa) and [24/7 stream](https://www.youtube.com/@40_Cakes/streams),
but don't take Gen 2 questions there.

Core functionality:

- [mGBA](https://github.com/mgba-emu/mgba)
- [libmgba-py](https://github.com/hanzi/libmgba-py/)

Decompiled symbol tables and game data:

- [Pokémon Crystal disassembly](https://github.com/pret/pokecrystal)
- [Pokémon Emerald](https://github.com/pret/pokeemerald), [Ruby and Sapphire](https://github.com/pret/pokeruby) and
  [FireRed and LeafGreen](https://github.com/pret/pokefirered) decompilations (source of the species, move and item
  data inherited from upstream)

Other awesome PokéBot projects:

- [PokéBot NDS](https://github.com/wyanido/pokebot-nds/)
