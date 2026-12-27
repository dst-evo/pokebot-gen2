🏠 [Wiki Home](../Readme.md)

# ❓ Getting Started

## Supported operating systems

<img src="../images/os_windows.png" alt="Windows" style="max-width: 80px"> <img src="../images/os_apple.png" alt="MacOS" style="max-width: 80px"> <img src="../images/os_ubuntu.png" alt="Ubuntu" style="max-width: 80px"> <img src="../images/os_debian.png" alt="Debian" style="max-width: 80px">

- **Windows** (64-bit)
- **macOS**, Apple Silicon or Intel (see [macOS Installation](MacOS%20Installation.md))
- **Linux on x86-64.** The bot downloads the Ubuntu build of libmgba-py, which is tested on Ubuntu 23.04 to 26.04.
  Other distributions ask for confirmation first.
- **Raspberry Pi and other ARM Linux.** There is no prebuilt libmgba-py, so it has to be built once from source.

## Requirements

- **Python 3.11 to 3.14**, 64-bit. 3.14 is recommended.
  - Windows: the [64-bit installer](https://www.python.org/downloads/windows/). Tick `Add Python to PATH`.
  - macOS: the [universal2 installer](https://www.python.org/downloads/macos/) or `brew install python@3.14`, plus
    mGBA 0.10 (`brew install mgba`, needs [Homebrew](https://brew.sh/)).
  - Linux: your distribution's `python3`, plus Tk and the libraries libmgba-py needs:

    ```
    sudo apt install python3-tk libmgba0.10t64 libportaudio2
    ```

    On older releases the mGBA package is called `libmgba0.10`.
- **A supported ROM.** Only known-good dumps are accepted:

  | Game | Generation | Notes |
  |------|:----------:|-------|
  | Pokémon Crystal 1.0 and 1.1 (US/EU), Crystal (Australia) | 2 | All Gen 2 modes (Celebi only in 1.0 and 1.1) |
  | Pokémon Yellow (US/EU) | 1 | All Gen 1 modes |
  | Pokémon Red and Blue (US/EU) | 1 | All Gen 1 modes |
  | Pokémon Gold and Silver (US/EU) | 2 | All Gen 2 modes except Celebi, Money Maker and Start the Game |

  The [bot modes](Bot%20Modes.md) page lists the modes for each game.

  If you don't have a dump, you can build a byte-identical ROM from the pret disassemblies:
  [Crystal](../../docs/building-crystal-rom.md), [Gold and Silver](../../docs/building-gold-silver-roms.md),
  [Yellow, Red and Blue](../../docs/building-gen1-roms.md).

## Download the bot

Either download `pokebot-gen2-<version>.zip` from the
[latest release](https://github.com/dst-evo/pokebot-gen2/releases/latest) and extract it into a new folder, or clone the
repository with git, so you always get the newest changes with `git pull`:

```
git clone https://github.com/dst-evo/pokebot-gen2.git
```

[GitHub Desktop](https://desktop.github.com/) works too: **Clone a repository from the Internet...**, then
**Fetch origin** and **Pull origin** to update.

In a folder without `.git`, the built-in updater looks for releases of this bot and offers to install them. See
[Save protection and updates](../../Readme.md#save-protection-and-updates). It never installs the Gen 3 bot.

Back up your `profiles/` folder before you update.

### Optional

- [Windows Terminal](https://github.com/microsoft/terminal/releases), for colours and emoji in the console.
- [Notepad++](https://notepad-plus-plus.org/) or any editor with YAML highlighting, for the `.yml` config files.
- A virtual environment (`python -m venv .venv`). Inside one, the bot installs its packages without asking.

## Run the bot

1. Put your `.gbc` or `.gb` ROM in the `roms/` folder.
2. Run `python pokebot.py`.
   - On first start it checks and installs the Python packages it needs, and downloads libmgba-py into `mgba/`.
   - Then it asks you to create a profile: give it a name and pick the game.
3. Load your save (see below), stand where you want to hunt, and pick a [bot mode](Bot%20Modes.md).

The default keys are on the [key mappings](Configuration%20-%20Key%20Mappings.md) page.

**Things to know before you start**

- The bot runs from every wild Pokémon that isn't shiny, and keeps choosing RUN until it gets away. Each failed
  escape gives the wild Pokémon a free attack, so lead with a Pokémon that is faster than anything on the route.
- Trainer battles pause hunting by default. To fight trainers on the way, set `trainer_battles: fight`
  in `battle.yml`. Bring healing items and a party that can win.
- When it finds a shiny in a wild battle, it throws Poké Balls until it is caught and keeps hunting. Bring
  enough balls: without any, it switches to Manual mode. To catch shinies yourself, set `auto_catch: false` in
  `battle.yml` or pick **Stop** on the dashboard's Settings page.
- Keep room in your party or the current PC box. Every mode checks this and stops if both are full.

## Import a save

You can import a raw `.sav` file or an mGBA save state (`.ss0` to `.ss9`).

- To make a save state in mGBA, load your game and use **File** > **Save State File...** > **Save**.
- Run `python pokebot.py`, type a profile name, pick the game and click **Load Existing Save**.
- Pick the file. A save state must belong to the chosen game. The bot creates the profile in `profiles/<name>/` and
  starts it.

The dashboard's [Profiles page](Encounter%20Dashboard.md#profiles-page-dashboardprofiles) can create a profile from
the same files.

## Command-line options

```
python pokebot.py [profile] [options]

  profile                   Start this profile directly, without the profile selection screen
  -m, --bot-mode MODE       Mode to start in, e.g. "Soft Resets" (default: Manual)
  -s, --emulation-speed N   0 (unthrottled), 1, 2, 3, 4, 8, 16 or 32 (default: 1)
  -r, --resume              Start with the mode and speed this profile last ran with (if known)
      --replace-save        Allow a named Crystal profile to start over once with -m "Start the Game"
  -hl, --headless           No window, console only
  -nv, --no-video           Start with video output off
  -na, --no-audio           Start with audio off
  -nt, --no-theme           Turn off the GUI theme
  -gl, --use-opengl         Render the video with OpenGL
  -t, --always-on-top       Keep the window on top of other windows
  -d, --debug               Add the debug menu and debug tabs
```

For a new Crystal game, start with a fresh profile. Read the
[save protection and recovery instructions](Bot%20Modes.md#-start-the-game-crystal)
before using `--replace-save`. It cannot be combined with `--resume`.

This example starts a headless hunt at 8× speed.

```
python pokebot.py crystal --headless --no-audio --no-video --bot-mode "Soft Resets" --emulation-speed 8
```

The bot remembers the mode and speed it last ran with in each profile (`profiles/<profile>/last_run.json`,
updated whenever either changes, also when the bot switches to Manual by itself). With `--resume` it starts
with those again, and `--bot-mode` and `--emulation-speed` are only used when the profile has none yet.

## Debug mode

`--debug` adds a **Debug** menu and an **Emulator** tab next to the game screen. The tab shows the inputs, frame
counts, the encounter rate and the game's real-time clock; the menu moves that clock by an hour or a day, and saves
a state together with the save game. (The Gen 3 bot's other debug tabs, editors and cheats read and wrote Gen 3
memory structures, so they have been removed.)

Set the environment variable `POKEBOT_UNTHEMED=1` (or pass `--no-theme`) if the GUI theme makes debug mode slow.
