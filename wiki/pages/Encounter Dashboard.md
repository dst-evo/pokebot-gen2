🏠 [`pokebot-gen3` Wiki Home](../Readme.md)

# 📊 Encounter Dashboard

A web page that shows what the bot has encountered. It has two pages, with links between them
at the top, and an optional live video of the game screen.

## Live page (`/dashboard`)

Updated as encounters happen:

- encounters per hour (current rate, last 60 minutes, and a chart of the last 24 hours)
- the current shiny phase: encounters, how long it has been running, the current streak, and
  the chance that a shiny (1/8192) would have shown up by now
- totals per species, with the best DV sum and closest-to-shiny value per species
- DV records for this phase and all time: best and worst DV sum, closest to shiny, and near
  misses (only one DV off shiny)
- the last 25 encounters with their DVs (DVs that match a shiny combination are highlighted)
- the shiny log
- optionally, a live view of the game screen (see [Live video](#live-video) below)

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
- a table of all shiny phases, with how much of the odds each one used up (low is lucky)

The detailed hourly data covers the last 120 days; older encounters still count everywhere else.

## Several games in one database

A Gen 1 profile (e.g. Yellow) can write into a Crystal profile's `stats.db`
(`shared_stats_database` in `logging.yml`). Each game then has its own shiny phase, so a game
picker appears next to the page links as soon as the database holds more than one game:

- Live page: shows one game at a time. Left alone, it follows the game with the newest
  encounter; the bot's own `/dashboard` shows the bot's own game.
- History page: all games together, or one of them.

The choice is kept in the URL (`/dashboard?game=Yellow`) and remembered per browser. The
per-species totals stay combined for all games, because the database keeps them that way.

## Live video

The live page has a **Show video** button. It is off by default, and the choice is remembered
per browser. To make it work, turn it on in the bot's `http.yml` and restart the bot:

```yaml
live_view:
  enable: true
  fps: 2
```

This works with both ways of opening the dashboard, and with the bot's HTTP server turned off,
`--headless` and `--no-video`. The bot only takes a screenshot while a dashboard page has the
video turned on (checked once per frame interval, through a small file in the system's temporary
directory), and never more often than `fps` per second, so it costs nothing while nobody
watches. A frame is a small PNG (about 2-3 KB). The page asks for one every second by default;
the drop-down next to the video changes that, but the bot's `fps` is the upper limit.

On a Raspberry Pi, 1-2 frames per second are plenty. The bot and a standalone dashboard must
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

## Running on a Raspberry Pi

**The standalone dashboard** runs on a Raspberry Pi (64-bit Raspberry Pi OS) without changes.
It does not need libmgba, only Python 3.11+ and these packages:

```
python3 -m venv .venv
.venv/bin/pip install "aiohttp~=3.13" "confz~=2.1" "numpy>=2.4,<2.6" "ruamel.yaml~=0.19.1" "rich~=15.0" "PyYAML~=6.0" "Pillow~=12.0" "cffi~=2.0"
.venv/bin/python dashboard.py <profile name> --host 0.0.0.0
```

It needs the profile's `stats.db` on the Pi, so this fits when the bot also runs on the Pi.
Do not point it at a `stats.db` on a network share while the bot writes to it from another
computer: SQLite's locking does not work reliably over network file systems. If the bot runs on
your PC, run the dashboard on the PC with `--host 0.0.0.0` instead, and open it from the Pi (or
any other device) in a browser.

[`pi/update.sh`](../../pi/update.sh), run on the Pi, installs the
packages and a systemd service (`pi/pokebot-dashboard.service`, port 251).

**The bot itself** needs libmgba-py, and its prebuilt releases (0.2.0) only cover Windows,
macOS and x86-64 Ubuntu, not ARM Linux. `requirements.py` downloads the Ubuntu build on any
Linux, which will not load on a Pi. To run the bot on a Pi you would have to build
[libmgba-py](https://github.com/hanzi/libmgba-py) from source on the Pi and put the result in
the `mgba/` directory. Then run the bot without a GUI:

```
python pokebot.py <profile name> --headless
```

To start the dashboard when the Pi boots, a systemd service like this one works
(change the user and paths):

```ini
# /etc/systemd/system/pokebot-dashboard.service
[Unit]
Description=Pokebot encounter dashboard
After=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/pokebot-gen2
ExecStart=/home/pi/pokebot-gen2/.venv/bin/python dashboard.py <profile name> --host 0.0.0.0 --no-browser
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl enable --now pokebot-dashboard
```
