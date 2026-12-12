🏠 [Wiki Home](../Readme.md)

# 📊 Encounter Dashboard

A web page that shows what the bot has encountered, and lets you watch and play the game. All its pages (and the bot's own web UI at `/`) use the same dark palette; there is no light theme.
The menu button (☰, top left) opens the pages:

- **Profiles**: [create, duplicate, rename, delete and switch profiles](#profiles-page-dashboardprofiles)
- **Data**: the [Live](#live-page-dashboard), [History](#history-page-dashboardhistory),
  [Shinies](#shinies-page-dashboardshinies) and [Guide](#guide-page-dashboardguide) pages
- **Bot**: [Play](#play-page-dashboardplay) (live video, buttons and keyboard),
  [Settings](#settings-page-dashboardsettings) and About
- **Settings**: edit the bot's config files, its run options, and restart it (see [Settings](#settings-page-dashboardsettings))
- **About**: version, profile and credits

## Status bar

A bar at the top of every page (it stays there while you scroll) shows:

- the bot's **mode** and **speed**, from the bot's HTTP API (`Not reachable` if the bot isn't running or
  its `http_server` is off; hover it for the bot's current message)
- the **last encounter**: Pokémon, level, how long ago and where (hover it for the encounter number,
  DV sum and the length of the shiny phase). It turns yellow after 10 minutes without an encounter.
- on the right, what the page itself has to say: the shiny phase and encounter rate on Live, when the
  data was updated on History, how many shiny species you have on Shinies, whether you or the bot has
  the buttons on Play, the helper's state on Settings, and the version on About

It is updated every 5 seconds while the page is open.

## Live page (`/dashboard`)

Updated as encounters happen:

- encounters per hour (current rate, last 60 minutes, and a chart of the last 24 hours)
- the current shiny phase: encounters, how long it has been running, the current streak, and
  the chance that a shiny (1/8192) would have shown up by now
- totals per species, with the best DV sum and closest-to-shiny value per species
- DV records for the current shiny phase (since the last shiny): best and worst DV sum, closest
  to shiny, and near misses (only one DV off shiny). The all-time records are on the History page.
- the last 25 encounters with their DVs (DVs that match a shiny combination are highlighted)
- the shiny log

## History page (`/dashboard/history`)

Statistics over everything the bot has logged, refreshed every 30 seconds:

- shinies found against the number expected at 1/8192, and how lucky or unlucky that is
- finished shiny phases: how many, and their median, shortest and longest length
- the share of hours with encounters, and the encounter rate while the bot runs
- encounters per hour (last 48 hours) or per day (last 30 days, or all)
- the length of every shiny phase, against the 5,678 encounters within which half of all
  phases end
- a weekday and hour heatmap of when the bot runs, in the browser's time zone
- DV distributions: each DV, the DV sum, how many DVs away from shiny, and Hidden Power types,
  each against what random DVs would give (a dashed line), which shows at a glance if
  something about the DVs is off
- all-time DV records: best and worst DV sum, closest to shiny, and near misses, from every
  logged encounter
- a table of all shiny phases, with how much of the odds each one used up (low is lucky)

The detailed hourly data covers the last 120 days; older encounters still count everywhere else.

## Shinies page (`/dashboard/shinies`)

A shiny Pokédex: all 251 Pokémon, with the ones you have not caught shiny yet greyed out.

- **Pokémon**: Pokédex number, name and sprite (the shiny sprite once caught)
- **First caught**, **Location caught** and **DVs** of the first shiny of that Pokémon you got
  (caught, received as a gift or hatched)
- **Shinies**: how many you have; shinies that ran away or fainted are counted as "missed".
  Click it for the list of all of them (level, gender, when, where, game, bot mode, DVs, DV sum,
  Hidden Power, moves), each with an **Export** button:
  - Gen 2 games: the `.pk2` file the bot saved when it found the shiny, or else a `.pk2` made from
    the stats database (with the player name read from the profile's save).
  - Gen 1 games: the `.pk1` file the bot saved. If there is none, a `.pk2` of the Pokémon as it
    is once moved to Gen 2.
- Search by name or number, and show all, only caught or only missing Pokémon.

A Gen 1 Pokémon counts as shiny if it is shiny once moved to Gen 2 (see
[Shinies in Gen 1 and Gen 2](Shinies%20in%20Gen%201%20and%20Gen%202.md)). For a database of only
Gen 1 games (or with a Gen 1 game picked), the count is out of 151, and #152–251 are hidden
(a button shows them). The shinies come from the stats database, which always keeps shiny
encounters, even with `log_encounters` off.

## Guide page (`/dashboard/guide`)

A walkthrough for a Professor Oak Challenge in Pokémon Crystal (catch and evolve everything you can
before each badge), summarised from
[Mewlax's guide](https://docs.google.com/document/d/1Np4qpfwQ_84w2jY5h8KPeIMJzxY-FOuV9SgSPexS70g/edit).
It has 10 parts, one per badge (then the Elite Four and Kanto). Each part lists its places in order,
with the Pokémon to catch there, how each one evolves, the time of day it appears and short notes.

The top card shows the **current step**: the part comes from your badges, and the step is the first
place in that part with something still to do: a Pokémon not yet owned in the Pokédex, or a story
step not done yet (such as getting HM Surf). It lists what is left there. It also shows how many
Pokémon you own against the guide's count for the end of the part, the map you're on and the time
of day. Places from earlier parts that still have something to do are listed as **left behind**.

The progress needs the bot's HTTP server (`http.yml`) and a Gen 2 game; Gold and Silver work too,
but the guide follows Crystal. Without it, the page still shows the guide. The guide's text is
`modules/web/static/guides/crystal-oak-challenge.json`, and the bot's `/guide` endpoint gives the
progress.

## Settings page (`/dashboard/settings`)

- **Services**: the state of the bot, the dashboard and the control helper, with buttons to
  restart them (and to stop and start the bot), and their last 200 log lines. Other pages link to a
  service's log as `/dashboard/settings?log=<service>`.
- **Profile**: which profile this page changes. Profiles are switched on the Profiles page, and the
  bot mode and speed are set on the Play page.
- **When the bot finds a shiny**: catch it and keep hunting (optionally saving the game after each
  catch), or stop and switch to Manual mode. Saved as `auto_catch` and `save_after_catching` in
  `battle.yml` (the profile's own file if it has one), with a backup like any other save. The bot
  uses them from the next shiny on, without a restart.
- **Video**: turns the Play page's picture on or off, and sets its frames per second (`live_view` in
  `http.yml`, see [Video](#video)).
- **Config files**: the bot's YAML files (`battle.yml`, `discord.yml`, `http.yml`, ...), shared in
  `profiles/` or the profile's own copy in `profiles/<profile>/` (which replaces the shared one).
  Before saving, the file is checked against the same rules the bot uses, so a typo can't stop the
  bot from starting. The old version goes to `profiles/_config-backups/` (the newest 20 per file),
  and any backup can be loaded back into the editor. Python files (`customcatchfilters.py`) can't
  be edited here, on purpose.
  A file copied from an older version of the bot can lack newer settings (such as `live_view` in
  `http.yml`); the bot then uses their defaults. The editor says which ones are missing and can add
  them, with their comments and defaults from the current template.

The bot reads its config when it starts, so restart it after saving (the page offers to).

The dashboard itself never changes anything: it only reads. The Settings page's changes go through
a separate small program, the **control helper** (`control.py`), which listens on a Unix socket that
only the bot's user can open, and does only the things above.
Without it, the Settings page says that it can't change anything. To try it on a PC:

```
python control.py <profile> --port 8890
python dashboard.py <profile> --control http://127.0.0.1:8890
```

(Anything on that PC can reach a port, so use the Unix socket, `--socket`, for anything that runs
for longer.) The bot's own `/dashboard` has the menu too, but its Settings page is read-only.

## Profiles page (`/dashboard/profiles`)

Every profile in `profiles/`, with its game, when it was last played, its save backups and states,
and its size. **Active** marks the profile the bot starts with.

- **Make active**: the bot starts with this profile from now on. A profile that ran before carries on
  with the bot mode and speed it left off with; a new one gets the bot's current ones (or Manual, if
  its game doesn't have that mode). The bot, the dashboard and the control helper restart, and the
  page reloads once all three are back with the new profile. If one doesn't come back within two
  minutes, the page says which, with a link to its log.
- **Files**: the current save game and save state, the save backups (the bot keeps the newest 25)
  and the states, each to download.
  - **Load** a save backup or a state, or a `.sav` or mGBA save state from your computer, to make it
    the profile's current save game or state (for example to go back to an earlier save). What it
    replaces is kept: the save game as `saves/<time>_before-load.sav` and the state as
    `states/before-load_<time>.ss1`. A save game only counts when there is no state, so loading one
    also moves the current state there; the bot then starts on the title screen of that save.
    A save state must belong to the profile's ROM. Not possible while the bot runs that profile,
    because the bot writes its state when it stops: stop it on the Settings page first.
- **Duplicate**: a copy with the save, states, save backups and the profile's own config files,
  with or without the stats database.
- **Rename**.
- **Delete**: moves the profile to `profiles/_trash/`, with everything in it. Nothing is erased:
  **Deleted profiles** at the bottom of the page restores it. To free the space, remove the folder
  in `profiles/_trash/` yourself. You have to type the profile's name to confirm.
- **New profile**: a name and one of the ROMs in `roms/`. Start a new game, or upload a save game
  (`.sav`) or an mGBA save state (`.ss0`–`.ss9`, or a `.ss1` from another profile). A save state
  must belong to the chosen ROM.

The active profile (and the one the bot runs right now) can't be renamed or deleted; make another
one active first. The same goes for a profile whose stats database another profile writes into
(`shared_stats_database` in `logging.yml`). Profile names have no spaces.

Like the Settings page, this page changes things through the control helper (see
[Settings](#settings-page-dashboardsettings)); without it, it only says so.

## Several games in one database

A Gen 1 profile (e.g. Yellow) can write into a Crystal profile's `stats.db`
(`shared_stats_database` in `logging.yml`). Each game then has its own shiny phase, so a game
picker appears next to the page title as soon as the database holds more than one game:

- Live page: shows one game at a time. Left alone, it follows the game with the newest
  encounter; the bot's own `/dashboard` shows the bot's own game.
- History page: all games together, or one of them.

The choice is kept in the URL (`/dashboard?game=Yellow`) and remembered per browser. The
per-species totals stay combined for all games, because the database keeps them that way.

## Play page (`/dashboard/play`)

Watch the game and play it yourself:

- **Video** of the game screen, as large as fits in whole-pixel steps, so it stays sharp.
- **On-screen buttons** (D-pad, A, B, Start, Select), which also work with touch on a phone, several at once.
- **Keyboard**: the `gba:` keys from [`keys.yml`](Configuration%20-%20Key%20Mappings.md), the same as in the
  bot's own window (by default arrow keys, X = A, Z = B, Enter = Start, Backspace = Select).
- **Play from savestate** offers the newest save state in the profile's `states/` directory and the newest one
  the bot made for a shiny encounter, each with its picture and time. **Play** loads it and switches the bot to
  Manual at 1× (**Hand back to the bot** returns to the mode it had). Where the game was is saved as a new save
  state first (`..._BeforeLoad.ss1`), so it becomes the last savestate and nothing is lost; no save state is deleted.
- **Take control** switches the bot to Manual at 1× speed (the bot only takes button presses in Manual mode).
  **Hand back to the bot** returns to the mode and speed it had before. The bot remembers them, so this also works
  from another device.
- **Bot mode and speed**: the one place to change them. While the bot runs, they change right away, and the bot
  carries on with them after a restart. While it doesn't (or its HTTP server can't be reached), they are saved for
  its next start (`profiles/_service.env` and the profile's `last_run.json`).

The buttons, and the mode and speed, need the bot's [HTTP server](Configuration%20-%20HTTP%20Server.md)
(`http_server.enable: true`, on `127.0.0.1`). The standalone dashboard finds it through the profile's `http.yml`
(or `--bot-api`), and passes only a few of its calls on: reading the bot's state, `/emulator` (mode and speed),
`/input` (buttons) and `/save_states` (listing and loading the two save states above). The rest of the bot's API can't be reached through the dashboard.

### Video

Turn it on in the **Video** card on the Settings page: it saves `live_view` to the `http.yml` the bot uses
(the profile's own, or the shared one), with a backup like any other save, and offers to restart the
bot, which is when the change takes effect. Or set it in `http.yml` yourself:

```yaml
live_view:
  enable: true
  fps: 15
```

This works with both ways of opening the dashboard, and with the bot's HTTP server turned off,
`--headless` and `--no-video`. The bot only takes a screenshot while the Play page is open
(checked once per frame interval, through a small file in the system's temporary directory), and
never more often than `fps` per second (up to 30), so it costs nothing while nobody watches.

It is built to send as little as possible:

- The bot only encodes and writes a frame when the screen has changed.
- The page gets the frames over **one** long-lived connection, and a frame is only sent when it
  differs from the last one. A frame is a small PNG (about 2-3 KB), so even 15 frames per second of
  constant movement is about 40 KB/s, and a still screen sends nearly nothing.
- The frames are drawn at the Game Boy's own 160 × 144 pixels and scaled up by the browser.
- The video stops while the tab is in the background.
- If something between the browser and the dashboard holds the stream back, the page notices and
  asks for single frames instead.

The page looks for new frames as often as the bot writes them (`fps`).

**Why not WebRTC?** The bot's HTTP server can stream with [WebRTC](Configuration%20-%20HTTP%20Server.md#webrtc),
but that needs the extra `aiortc` package, encodes video all the time, and sends it over its own UDP
connection, which doesn't pass through the dashboard. For a 160 × 144 screen, the PNG stream above is
smaller and simpler.

For watching only, 1-2 frames per second are plenty; for playing, 10-15. The bot and a standalone dashboard must
run as the same user (or at least share the temporary directory, so no `PrivateTmp=` in the
systemd services) for the frames to reach the dashboard.

The dashboard only **reads** the profile's `stats.db`, through a read-only SQLite connection.
It never writes to it.

Encounters per hour, DV records and the recent encounters list come from the `encounters`
table, which only has a row for every encounter if `log_encounters` is enabled in
[`logging.yml`](Console,%20Logging%20and%20Image%20Config.md). Totals and the shiny phase work either way.

## Opening it

There are two ways. Both show the same page.

### 1. From the bot's HTTP server

If the [HTTP server](Configuration%20-%20HTTP%20Server.md) is enabled in `profiles/http.yml`,
the dashboard is at [http://127.0.0.1:8888/dashboard](http://127.0.0.1:8888/dashboard) while
the bot runs. It updates right away on every encounter (through the bot's event stream).

### 2. Standalone

```
python dashboard.py <profile name>
```

This starts a small web server just for the dashboard on
[http://127.0.0.1:8889/](http://127.0.0.1:8889/) and opens it in your browser. It works while
the bot runs (it checks for new encounters every 3 seconds), while the bot is stopped, and with
the bot's HTTP server turned off.

Options:

- `--port 8889`: the port to listen on
- `--host 127.0.0.1`: the address to listen on (see below)
- `--database path/to/stats.db`: read another `stats.db` file than the profile's own
- `--no-browser`: do not open a browser
- `--control unix:/path/to/socket` (or `http://127.0.0.1:<port>`): where the
  [control helper](#settings-page-dashboardsettings) listens; without it, the Settings page can't change anything
- `--allowed-host <name>`: a name the dashboard is opened with, besides IP addresses, `localhost` and the
  machine's own name (for example the name of a reverse proxy in front of it). Requests for other names are
  refused, so that a web page can't reach the dashboard through a name of its own (DNS rebinding). Repeat for more.
- `--bot-api http://127.0.0.1:8888`: where the bot's HTTP server listens, for the [Play page](#play-page-dashboardplay)
  and live mode and speed changes. By default taken from the profile's `http.yml`, if `http_server` is enabled

## Opening it from other devices (phone, Raspberry Pi, ...)

By default, both servers only listen on `127.0.0.1`, so only the computer they run on can open
the dashboard. To open it from other devices on your local network:

- Standalone: `python dashboard.py <profile name> --host 0.0.0.0`, then open
  `http://<IP of that computer>:8889/` on the other device.
- Bot's HTTP server: set `ip: 0.0.0.0` in `profiles/http.yml`. Note that the bot's HTTP server
  can also control the bot (inputs, emulator settings), and it has no password, so anyone on
  your network could use that. The standalone dashboard is read-only, which makes it the better
  choice to share on the network.

Your firewall may ask whether to allow Python to accept connections the first time.

Opened to the network, anyone there can use the standalone dashboard, including its Settings, Profiles and
Play pages (when the control helper and the bot's HTTP server are set up). To ask for a password first, write
one into `profiles/_dashboard_password` on the computer the dashboard runs on:

```
echo 'a long password' > profiles/_dashboard_password
```

The dashboard then shows a login page, and remembers each browser that logged in for a year (in a cookie that
holds no password). Changing the file logs everyone out; removing it turns the login off. Neither needs a restart.
`--password-file` uses another file.

## Running it on another computer

The standalone dashboard doesn't need libmgba, only Python 3.11+ and the bot's Python packages, so it also runs on
a Pi (or any other computer) that doesn't run the bot. It needs the profile's `stats.db` on the same machine, though.
Don't point it at a `stats.db` on a network share while the bot writes to it from another computer: SQLite's
locking doesn't work reliably over network file systems. If the bot runs on your PC, run the dashboard on the PC with
`--host 0.0.0.0` and open it from the other device in a browser.
