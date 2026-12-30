🏠 [Wiki Home](../Readme.md)

# 📊 Encounter Dashboard

A web page that shows what the bot has encountered, and lets you watch and play the game. All its pages (and the bot's own web UI at `/`) use the same dark palette; there is no light theme.
The menu button (☰, top left) opens the pages:

- **Data**: the [Live](#live-page-dashboard), [History](#history-page-dashboardhistory),
  [Shinies](#shinies-page-dashboardshinies), [Fights](#fights-page-dashboardfights), Trainer and [Guide](#guide-page-dashboardguide) pages
- **Bot**: [Play](#play-page-dashboardplay) (live video, buttons and keyboard, mode and speed)
- **Setup**: [Profiles](#profiles-page-dashboardprofiles) (create, duplicate, rename, delete and switch profiles),
  [Settings](#settings-page-dashboardsettings) (the bot's settings and config files, restarting it) and About
  (version, profile and credits)

Every page's title says which profile it shows (`Live · crystal`).

## Status bar

A bar at the top of every page (it stays there while you scroll) shows:

- the bot's **mode** and **speed**, from the bot's HTTP API (hover it for the bot's current message).
  `Bot offline` when the bot doesn't answer (it isn't running or is still starting), `Bot API off` when the
  dashboard was started while its HTTP server was off; both link to the Settings page, and the tooltip says more.
- the **last encounter**: Pokémon, level, how long ago and where (hover it for the encounter number,
  DV sum and the length of the shiny phase). It turns yellow after 5 minutes without an encounter.
- on the right, one short line from the page itself: when its data was last updated, or what is wrong
  (hover it for the details). Play says whether you or the bot has the buttons, Profiles which profile
  is active, and About the version.

On a phone, the last encounter is left out (the Live page shows it).

The coloured dots mean the same on every page (hover one, or see the About page): **green** working and
up to date, **yellow** waiting (the bot is in Manual mode, no encounter for 5 minutes) or showing what was
there before (the database was busy), **red** something is wrong.

Each page has its own address (`/dashboard/history`, ...), which stays in the address bar. With a password
(see [Opening it from other devices](#opening-it-from-other-devices-phone-raspberry-pi-)), the menu has
**Log out**.

It is updated every 5 seconds while the page is open.

## Live page (`/dashboard`)

Updated as encounters happen:

- encounters per hour (current rate, last 60 minutes, and a chart of the last 24 hours)
- the current shiny phase: encounters, how long it has been running, the current streak, and
  the chance that a shiny (1/8192) would have shown up by now
- DV records for the current shiny phase (since the last shiny): best and worst DV sum, closest
  to shiny, and near misses (only one DV off shiny). The all-time records are on the History page.
- the species encountered in the current shiny phase, the most frequent first: how many, their share of the
  phase, the best DV sum and closest-to-shiny value (this phase / all time), when last seen, and the
  encounters and shinies over all phases. It is empty after a shiny, until the next encounter.
- the last 25 encounters with their DVs (DVs that match a shiny combination are highlighted). Click one for
  everything about it: DVs, how far from shiny, Hidden Power, moves, where and how it ended.
- the shiny log
- while [Money Maker](Bot%20Modes.md#money-maker-crystal) runs: its runs, wins and losses, net earnings and net money
  per hour

## History page (`/dashboard/history`)

Statistics over everything the bot has logged, refreshed every 30 seconds:

- shinies found against the number expected at 1/8192, and how lucky or unlucky that is
- finished shiny phases: how many, and their median, shortest and longest length
- the share of hours with encounters, and the encounter rate while the bot runs
- encounters per hour (last 48 hours) or per day (last 30 days, or all)
- the distribution of shiny phase lengths: how many finished phases took up to 2,000 encounters,
  2,001 to 4,000, and so on, against what 1/8192 odds would give (a dashed line), with a mark for
  where the current phase is now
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
  (caught, received as a gift or hatched). A shiny egg from Breeding counts as soon as its DVs are rolled.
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

## Fights page (`/dashboard/fights`)

What the bot fought, newest first.

- **Rematch rounds** (Crystal, see [Rematch Round](Configuration%20-%20Rematch%20Round.md)), by day. Each one shows
  the scheduled time it was for (such as `17:45 round`) or why else the bot went (few Poké Balls, little money), when
  it started and how long it took, every fight with its result and prize, the berries, gifts, phone numbers and Poké
  Balls it brought, what was skipped and why, and the money and balls before and after.
  - **done**: the round got to its end. **lost a fight**: the bot ends a round after a lost fight.
  - **cut short**: the bot mode was changed, the bot was closed, or it stopped with a problem during the round.
  - A scheduled time at which nothing was waiting has no entry, because the bot doesn't leave its spot then.
- **All trainer fights**: every trainer battle the bot fought, in a round or not (for example in Start the Game or
  Money Maker). Battles that start while the bot is in Manual are not logged, but one the bot started and you finished
  is. Those of a Mew Glitch attempt appear once Mew has been caught; if the bot undoes the attempt with a reset, they
  are left out.

After a crash, the game goes on from a position a few minutes earlier. What the bot did since then is taken out of the
log, as it does it again. The round it was on stays as **cut short**, and **Undone by a crash** says how many entries
were taken out.

If several profiles share a stats database, each round and fight shows its profile, and a second menu next to the
game's picks one of them.

The log is optional for the bot. It is written in the background, so a locked database or a slow disk does not hold up
a battle. **Not saved** in a round says how many entries got lost, and a prize is **unknown** if the bot could not read
the money.

Prize money is what reached your wallet, so without the share Mom saves. The page shows the newest 100 rounds and 300
fights; the totals at the top count all of them. The log starts with the first bot start after the update to a version
that has it.

## Guide page (`/dashboard/guide`)

A walkthrough for a Professor Oak Challenge in Pokémon Crystal (catch and evolve everything you can
before each badge), summarised from
[Mewlax's guide](https://docs.google.com/document/d/1Np4qpfwQ_84w2jY5h8KPeIMJzxY-FOuV9SgSPexS70g/edit).
It has 10 parts, one per badge (then the Elite Four and Kanto). Each part lists its places in order,
with the Pokémon to catch there, how each one evolves, the time of day it appears and short notes.

You can read the walkthrough without a running bot. For live progress, enable the
[HTTP server](Configuration%20-%20HTTP%20Server.md) and load a Gen 2 game. Gold and Silver use
the Crystal route, so some encounters and story events differ.

Your badges and Elite Four progress determine the **part**. The top card selects the **current step**.

1. Finish story tasks, catches and breeding in that part, including any required shinies.
2. Evolve the Pokémon still missing from the Pokédex.
3. Check **Left behind** for unfinished work in earlier parts. The guide returns to catches first,
   then evolutions, before suggesting the next badge or declaring the challenge complete.

At 205/206, for example, a missing shiny Pidgey sends you from part 10 back to Route 29 in part 1.
Click the step title or **Back to the current step** to open that section. You can also bookmark a
part such as `/dashboard/guide#part-3`. **You are here** follows the map you're standing on.

### Shiny living dex

The **Pokédex (owned)** counter tracks species your game has registered. The **Shiny living dex**
counter tracks how many required stages you can cover with the shinies you hold now. It reads the
party, all 14 PC boxes and both Day-Care slots. Eggs count once they hatch. A ★ marks a species
you hold. The [overlay](Configuration%20-%20OBS.md#what-viewers-see) uses the same **Needed** counts.

Each stage needs a separate shiny. A spare can cover a later stage, even before you evolve it.

| Shinies you hold | More shiny Pidgey needed | Why |
|---|---:|---|
| None | 3 | Keep one Pidgey, evolve one into Pidgeotto and one into Pidgeot. |
| Two Pidgey | 1 | The spare covers Pidgeotto. |
| Two Pidgeot | 2 | You still need Pidgey and Pidgeotto. |
| Two Pidgey and a Pidgeot | 0 | Evolve one Pidgey into Pidgeotto. |

The target changes as new ways to catch or breed Pokémon become available.

- **Starter and Togepi.** Before the Day-Care opens in part 3 you get one of each.
  If you kept a non-shiny one, the guide defers that shiny requirement until breeding opens.
- **Moon Stone.** In part 3, Wigglytuff, Nidoqueen and Nidoking are alternatives. All three
  appear while the choice is open, but only one counts towards the total. A spare shiny
  Jigglypuff covers Wigglytuff. The other two requests disappear, so you can move on to
  evolving at 109/109. Part 5 brings the other two stones.
- **Trades and babies.** In-game trades have fixed DVs. Hunt Onix from part 2, Machop from
  part 4, Voltorb from part 5 and Doduo or Dodrio from part 8. Breed Aerodactyl with Ditto.
  For Pichu, breed one shiny and catch the Pikachu needed for the later stages.
- **Optional Pokémon.** Celebi can appear as needed without counting towards the 206 required
  species or blocking completion.

The [guide data](../../modules/web/static/guides/crystal-oak-challenge.json) defines the route.
The [guide API](Configuration%20-%20HTTP%20Server.md#guide-progress) supplies the current step and counts.

## Settings page (`/dashboard/settings`)

- Under the title: which profile this page changes. Profiles are switched on the Profiles page, and the
  bot mode and speed are set on the Play page. `/dashboard/settings?profile=<name>` (the **Settings** button on
  the Profiles page) changes another profile's settings without switching to it; the bot uses them when it
  starts with that profile. A change to a shared file (in `profiles/`) applies to every profile without its own.
- **When the bot finds a shiny**: catch it and keep hunting (optionally saving the game after each
  catch), or stop and switch to Manual mode. Saved as `auto_catch` and `save_after_catching` in
  `battle.yml` (the profile's own file if it has one), with a backup like any other save. The bot
  uses them from the next shiny on, without a restart.
- **Bot API**: turns the bot's HTTP server on or off (`http_server` in `http.yml`, on by default). The Play,
  Trainer and Guide pages and the status bar's mode and speed need it. It is used once the bot and then
  the dashboard have restarted; the page offers to do both.
- **Video**: turns the Play page's picture on or off, and sets its frames per second (`live_view` in
  `http.yml`, see [Video](#video)).
- **Catch block list**: shinies of these Pokémon are not caught (`catch_block.yml`). Used from the next
  encounter on.
- **Discord**: the webhook URL, a message for each shiny, and whom it pings (`discord.yml`). The other
  messages are in the config file.
- **Training and reset hunts** (`battle.yml`): when to go and heal, a fifth move, a fainted Pokémon, no attacking
  move left, evolutions and which Pokémon to train. Also whether to fight trainers and use healing items, how Spin
  finds wild Pokémon, weakening before a catch, and changing a full PC box before Soft Resets or Rock Smash.
- **Breeding**, **Safari Zone**, **Bug-Catching Contest** and **Money Maker**: the settings of these
  [bot modes](Bot%20Modes.md) (`breeding.yml`, `safari.yml`, `bug_contest.yml` and `money_maker.yml`).
- **Time of day**: Pokémon Crystal's clock: real time, or always morning, day or night (`clock.yml`).
- **Statistics**: whether every encounter is logged, or only shinies (`log_encounters` in `logging.yml`, on by
  default). The Live and History pages' charts, DV records and recent encounters need it.

  Each of these forms changes only its own settings, in the file the bot uses (the profile's own if it has
  one), and keeps the rest of the file and its comments. It is checked and backed up like any other save.
- A warning when OBS is used (screenshots or the replay buffer) with the example password `password`.
- **Services** (only where there is systemd, such as the Raspberry Pi): the state of the bot, the dashboard and the
  control helper, with buttons to restart them (and to stop and start the bot), and their last 200 log lines.
  Other pages link to a service's log as `/dashboard/settings?log=<service>`.
- **Advanced: config files** (folded): the bot's YAML files (`battle.yml`, `discord.yml`, `http.yml`, ...), shared in
  `profiles/` or the profile's own copy in `profiles/<profile>/` (which replaces the shared one).
  Before saving, the file is checked against the same rules the bot uses, so a typo can't stop the
  bot from starting. The old version goes to `profiles/_config-backups/` (the newest 20 per file),
  and any backup can be loaded back into the editor. Python files (`customcatchfilters.py`) can't
  be edited here, on purpose.
  A file copied from an older version of the bot can lack newer settings (such as `live_view` in
  `http.yml`); the bot then uses their defaults. The editor says which ones are missing and can add
  them, with their comments and defaults from the current template.

The bot reads its config when it starts (the shiny choice and the catch block list apply at once). Once
something else was saved, a bar at the bottom of the page offers to restart the bot. Leaving the page with changes that aren't saved asks first.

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

- **Make active**: the bot starts with this profile from now on. Not possible while its ROM is missing
  from `roms/`. A profile that ran before carries on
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
- **Settings**: the profile's settings, on the Settings page (see above).
- **Duplicate**: a copy with the save, states, save backups and the profile's own config files,
  with an independent database. Choose whether to copy the source's current stats, including shared stats,
  or start empty. To share again, set `shared_stats_database` on the copy.
- **Rename**.
- **Delete**: moves the profile to `profiles/_trash/`, with everything in it and the backups of its config files. Nothing is erased:
  **Deleted profiles** at the bottom of the page restores it. To free the space, remove the folder
  in `profiles/_trash/` yourself. You have to type the profile's name to confirm.
- **New profile**: a name and one of the ROMs in `roms/`. Start a new game, or upload a save game
  (`.sav`) or an mGBA save state (`.ss0`–`.ss9`, or a `.ss1` from another profile). A save state
  must belong to the chosen ROM.

The active profile (and the one the bot runs right now) can't be renamed or deleted; make another
one active first. The same goes for a profile whose stats database another profile writes into
(`shared_stats_database` in `logging.yml`). Profile names have no spaces. The page keeps itself up to date.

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
- **Keyboard**: the `gb:` keys from [`keys.yml`](Configuration%20-%20Key%20Mappings.md), the same as in the
  bot's own window (by default arrow keys, X = A, Z = B, Enter = Start, Backspace = Select).
- **Play from savestate** offers the newest save state in the profile's `states/` directory and the newest one
  the bot made for a shiny encounter, each with its picture and time. **Play** loads it and switches the bot to
  Manual at 1× (**Hand back to the bot** returns to the mode it had). Where the game was is saved as a new save
  state first (`..._BeforeLoad.ss1`), so it becomes the last savestate and nothing is lost; no save state is deleted.
- **Take control** (right under the picture) switches the bot to Manual at 1× speed (the bot only takes button
  presses in Manual mode). In its place, **Hand back to the bot** then returns to the mode and speed it had before. The bot remembers them, so this also works
  from another device.
- **Bot mode and speed**: the one place to change them. While the bot runs, they change right away, and the bot
  carries on with them after a restart. While it doesn't (or its HTTP server can't be reached), they are saved for
  its next start (`profiles/_service.env` and the profile's `last_run.json`).
- **Why did the bot return to Manual?** Check the warning under **Mode & speed** for the bot's
  last message. This also works when a mode selected offline refuses to start. For example,
  [Start the Game](Bot%20Modes.md#can-i-continue-an-existing-run) may have found an unfamiliar
  save. Choosing Manual here, taking control or loading a state is an intentional handover.
  A switch made on another device can also appear here.

The buttons, and the mode and speed, need the bot's [HTTP server](Configuration%20-%20HTTP%20Server.md)
(`http_server.enable: true`, on `127.0.0.1`). The standalone dashboard finds it through the profile's `http.yml`
(or `--bot-api`) and follows changes of it, so it needs no restart after them. It checks that the bot there runs the
same profile, and passes only a few of its calls on: reading the bot's state, `/emulator` (mode and speed),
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
table, which only has a row for every encounter while `log_encounters` is on in
[`logging.yml`](Console,%20Logging%20and%20Image%20Config.md) (the default; the switch is under Statistics on the
Settings page). Totals and the shiny phase work either way.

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
the bot's HTTP server turned off. For a new profile, it starts before the bot has created the stats
database (`stats.db`): the pages say so, and fill in once the bot has started.

Options:

- `--port 8889`: the port to listen on
- `--host 127.0.0.1`: the address to listen on (see below)
- `--database path/to/stats.db` overrides the local or shared database selected by `logging.yml`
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

The dashboard then shows a login page, and remembers each browser that logged in for a week (in a cookie that
holds no password). After five wrong passwords, it asks to wait before the next try. Changing the file logs everyone out; removing it turns the login off. Neither needs a restart.
`--password-file` uses another file.

## Running it on another computer

The standalone dashboard doesn't need libmgba, only Python 3.11+ and the bot's Python packages, so it also runs on
a Pi (or any other computer) that doesn't run the bot. It needs the profile's `stats.db` on the same machine, though.
Don't point it at a `stats.db` on a network share while the bot writes to it from another computer: SQLite's
locking doesn't work reliably over network file systems. If the bot runs on your PC, run the dashboard on the PC with
`--host 0.0.0.0` and open it from the other device in a browser.
