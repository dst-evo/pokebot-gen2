🏠 [Wiki Home](../Readme.md)

# 🍓 Running on a Raspberry Pi

The bot can run 24/7 on a Raspberry Pi as a headless service, with the
[encounter dashboard](Encounter%20Dashboard.md) as a second service. The dashboard is opened through a login portal,
and its Settings page can change the bot's configs, its profile, mode and speed, and restart it.

Tested on a Raspberry Pi 3 (about 1 GB RAM) with 64-bit Raspberry Pi OS / Debian 13 and Python 3.13.

## Setup

You need `git`, a C compiler and `make` (`sudo apt install git build-essential python3-venv`), and a user that may
use `sudo` for the last step.

1. **Get the bot and your profile onto the Pi.**

   ```
   git clone https://github.com/dst-evo/pokebot-gen2.git
   cd pokebot-gen2
   ```

   Copy your ROM into `roms/` and your profile folder into `profiles/`. The easiest way to make a profile is on a
   PC, then copy it over.

2. **Build libmgba-py.** There is no prebuilt libmgba-py for ARM Linux, so build it once:

   ```
   ./pi/build-libmgba.sh
   ```

   It builds mGBA 0.10.2 and the Python bindings into `mgba/`. It needs no root and takes about 15 to 20 minutes
   on a Pi 3. Its logs go to `~/libmgba-build/`.

3. **Set the profile.** The bot starts with profile `testing`, mode `Soft Resets` and speed 8 until you change
   them on the dashboard's **Settings** page (which writes them to `profiles/_service.env`). For a different
   profile from the start, replace `testing` in `Environment=` in the three `pi/*.service` files.

4. **Install and start.**

   ```
   ./pi/update.sh
   ```

   It pulls the newest version, installs Tk (and polkit) if they're missing, creates `.venv` with the bot's
   packages, installs the three systemd services and the polkit rule (with your user and folder filled in) and
   restarts them.

Run `./pi/update.sh` again after you edit a service file.

## Updating

```
cd pokebot-gen2
git pull
./pi/update.sh
```

`update.sh` pulls too, but it runs the version of itself that was there when it started. Pulling first makes sure
the newest script installs the newest service files and polkit rule. It then restarts all three services.

## The three services

| Service                     | What it runs |
|-----------------------------|--------------|
| `pokebot.service`           | The bot, headless, without audio or video. It restarts if it crashes. |
| `pokebot-dashboard.service` | The standalone dashboard on **127.0.0.1:251**, opened through the login portal at `https://pk2db.dst-evo.ch` (sandboxed, read-only) |
| `pokebot-control.service`   | The control helper behind the dashboard's Settings page (no network, only a Unix socket) |

### How the Settings page stays safe

The dashboard is the part that can be reached from the internet (through the login portal), so it
stays sandboxed and read-only: it can't write a file or run a command. Changes go to the control
helper instead, which:

- is not on the network at all (`PrivateNetwork=`); it listens on `/run/pokebot-control/control.sock`,
  which only your user can open,
- can write only in `profiles/` (the code is read-only for it too, and the rest of `/home` is hidden),
- only writes YAML config files that pass the bot's own checks, keeps a backup of each old version, and
  refuses a file that changed since you opened it,
- never runs anything from a request: no Python files, no free-form commands, and service names and
  actions come from a fixed list,
- may start, stop and restart `pokebot`, and restart `pokebot-dashboard` and itself, without `sudo`.
  The polkit rule `pi/update.sh` installs (`/etc/polkit-1/rules.d/50-pokebot-control.rules`) allows
  exactly that for your user, and nothing else.

The dashboard also refuses changes that don't come from its own page (another website can't make a
logged-in browser change settings). The login portal stays the door: anyone who can log in there can
change settings and restart the bot.

The log buttons need your user in the `adm` or `systemd-journal` group (the first user on Raspberry Pi
OS is).

Useful commands:

```
systemctl status pokebot pokebot-dashboard pokebot-control
journalctl -u pokebot -f        # the bot's console output
sudo systemctl stop pokebot     # stop hunting
```

When the service stops, the bot writes a save state first, so the next start picks up where it left off.

## Disk space

- Crystal writes the save file on every soft reset, and the bot copies each one into the profile's `saves/`
  folder. Only the **25 newest** copies are kept, so long runs don't fill the SD card.
- Save states in `states/`, including the ones made for shinies, are **never deleted**.
- With `log_encounters: true`, `stats.db` grows by about 200 bytes per encounter.

## Live video

To watch the game on the dashboard, set `live_view.enable: true` in `http.yml` (on the Settings page) and restart
the bot there. 1 or 2 frames per second are plenty on a Pi. Both services run as the same
user and share `/tmp`, which the live video needs.

## Not on a Pi?

The same command runs headless on any machine:

```
python pokebot.py <profile name> --headless --no-audio --no-video --bot-mode "Soft Resets"
```
