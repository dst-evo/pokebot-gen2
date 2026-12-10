🏠 [Wiki Home](../Readme.md)

# 🍓 Running on a Raspberry Pi

The bot can run 24/7 on a Raspberry Pi as a headless service, with the
[encounter dashboard](Encounter%20Dashboard.md) as a second service that you open from any device on your network.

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

3. **Set the profile, mode and speed.** Edit `ExecStart` in [`pi/pokebot.service`](../../pi/pokebot.service).
   The default is:

   ```
   pokebot.py testing --headless --bot-mode "Soft Resets" --emulation-speed 8 --no-audio --no-video
   ```

   Replace `testing` with your profile's name, in this file and in
   [`pi/pokebot-dashboard.service`](../../pi/pokebot-dashboard.service).

4. **Install and start.**

   ```
   ./pi/update.sh
   ```

   It pulls the newest version, installs Tk if it's missing, creates `.venv` with the bot's packages, installs
   both systemd services (with your user and folder filled in) and restarts them.

Run `./pi/update.sh` again after every update, and after you edit a service file.

## The two services

| Service                     | What it runs |
|-----------------------------|--------------|
| `pokebot.service`           | The bot, headless, without audio or video. It restarts if it crashes. |
| `pokebot-dashboard.service` | The standalone dashboard on **127.0.0.1:251**, opened through the login portal at `https://pk2db.dst-evo.ch` (sandboxed, read-only) |

Useful commands:

```
systemctl status pokebot pokebot-dashboard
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

To watch the game on the dashboard, set `live_view.enable: true` in the profile's `http.yml` and run
`./pi/update.sh` (or restart the bot). 1 or 2 frames per second are plenty on a Pi. Both services run as the same
user and share `/tmp`, which the live video needs.

## Not on a Pi?

The same command runs headless on any machine:

```
python pokebot.py <profile name> --headless --no-audio --no-video --bot-mode "Soft Resets"
```
