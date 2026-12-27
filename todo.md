# Todo List

## Pending Tasks

### Bot Modes

- [x] Run an unattended Spin rematch on English Crystal Rev 1 with the Silver Cave save.
      Repeat with `utility/check_late_game.py`. See plan 017 for fixture details.
- [ ] Repeat rematches in Fishing, Training and Headbutt and exercise a full overnight session.
- [x] Offer `training_strategy: lowest_level` to share Training battles across eligible party members.
- [x] Mew Glitch in Gen 1: a bot mode that performs the Gen 1 Mew glitch
- [x] Trade over an emulated link cable (`trade.py`): a Gen 1 and a Gen 2 core in one process swap a party member
      through the Time Capsule and both saves are checked. Yellow, Red and Blue to Crystal completed.
- [ ] Verify Time Capsule trades into Gold and Silver

### Sweet Scent benchmark

Crystal, 200 encounters per map and method. Frames from overworld control to the wild battle
flag, including menu and animation time, excluding the battle and escape.

| Map | Land rate | Walking mean / median | Sweet Scent mean / median |
| --- | --- | --- | --- |
| Sprout Tower 2F | 5/256 | 1064.55 / 805.5 | 360.55 / 362 |
| Silver Cave Outside | 25/256 | 401.67 / 350 | 387.16 / 387 |

Sweet Scent was much faster at the lower rate. At 25/256 the means were close and the median
favoured walking. Spin defaults to walking. The fastest setting prefers Sweet Scent below 25/256.

### Streaming

- [ ] The game's sound on the stream (at 1× speed; the stream has a silent track now)
- [ ] The stream's state and a start/stop button on the dashboard's Settings page (the bot's API has
      `GET`/`POST /stream_output`)
- [ ] Reconnect the OBS plugin when OBS starts after the bot

### Game Boy support

- [x] Recognise roaming Raikou and Entei on English Crystal Rev 1. Export the first encounter per species.
- [x] Verified English Crystal, Gold and Silver revision 0 in mGBA on Route 29 with prepared roamer entries.
      Wild battles reported type 0 and all eight roaming species/game combinations reported type 5.
      After a first-turn Poké Ball, fleeing opponents returned result 2 and hunting continued.
- [x] Read the player avatar and stream changes in both generations. Checked walking, cycling and surfing
      in Yellow and Crystal with prepared emulator states.
- [x] Deliver Game Boy battle start, wild visibility and outcome events to plugins and capture shiny intros.
- [ ] Verify the GIF recorder on a live Gen 1 shiny and exercise opt-in notifications on test endpoints.

### Gen 3 cleanup (rest of `docs/dashboard-tasks.md` task 20)

- [ ] Remove the Gen 3 core that the Game Boy code still imports classes from: `map.py` (object events,
      map headers; keep `WildEncounter*` and `_calculate_effective_encounters`, which `gb_info` uses),
      `map_data.py` (`MapRSE`/`MapFRLG`), `battle_state.py`, `tasks.py`, the save-block readers in
      `memory.py`, `items.py` and `pokemon_storage.py`, and the Gen 3 `Pokemon` structure in `pokemon.py`
- [ ] Then drop `ROM.is_rse`, `is_frlg` and the other Gen 3 checks (they are always false: GBA ROMs are refused)

### Repository

- [ ] Delete the branches of merged pull requests
- [ ] Real screenshots in the README
- [x] Keep this repository private and publish `main` without the private parts to the public repository (see `.github/public-branch/README.md`)
- [ ] Publish a first release (push a `v*` tag; see `.github/workflows/release-when-tag-pushed.yml`)

## Completed Tasks

- [x] Change list of Valid Roms from Gen 3 to Gen 2
- [x] Try and run a Pokemon Crystal Rom (Phase 0)
- [x] Spin mode for Crystal: walk in grass, run from non-shinies (Phase 1)
- [x] Gen 1 (Red, Blue, Yellow) and Gold/Silver support
- [x] Encounter dashboard: profiles, settings, play page, history, shinies and guide pages
- [x] Dashboard review (`docs/dashboard-tasks.md` tasks 1-19 and 21): profile switching keeps each profile's
      mode and speed, restarts answer before they happen, Host/Origin checks and optional login, role checks,
      bot modes per game, headless start without a terminal, release workflow, no polling in hidden tabs,
      private live-view folder
- [x] Second dashboard review (`docs/dashboard-tasks.md` tasks 22-28): one page width and titles, a one-line
      status bar, the bot's HTTP server on by default with a switch on Settings, forms for the block list, Discord,
      training battles and time of day (YAML under Advanced), Profiles on phones, Gen 3 settings removed
- [x] Third dashboard review, as a user (`docs/dashboard-tasks.md` tasks 29-37): starts before the bot made
      `stats.db`, every encounter logged by default (switch on Settings), "Bot offline" explained, pages at
      `/dashboard/...`, Guide parts in the address, Log out, one meaning for the dots, clickable encounters,
      Play's Take control under the picture, another profile's settings editable, one restart bar, unsaved-changes warning
- [x] Removed the Gen 3 trading cards, debug tabs/editors, roamer, daycare, berry tree and Pokéblock code;
      GBA ROMs are refused
- [x] `tests/test_updater.py` uses unittest, so CI runs it; the whole suite passes on Windows too
