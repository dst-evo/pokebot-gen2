# Todo List

## Pending Tasks

### Bot Modes

- [ ] Train Party: spread Training mode levels across the whole party, not just the first Pokémon
- [ ] Mew Glitch in Gen 1: a bot mode that performs the Gen 1 Mew glitch

### Game Boy support

- [ ] Recognise the Gen 2 roamers (Raikou, Entei, Suicune), so `logging.save_pk2.roamer` does something
- [ ] Read the player avatar in Gen 1/2: `get_player_avatar` returns `None`, so `/player_avatar` is empty.
      (`get_pokedex` and `get_player` return `None` too, but the HTTP API reads the Pokédex, the player and
      the map through `gb_info` instead.)
- [ ] Shiny GIFs in Gen 1/2 (the battle events the GIF plugin hooks into aren't sent there)

### Gen 3 cleanup (rest of `docs/dashboard-tasks.md` task 20)

- [ ] Remove the Gen 3 core that the Game Boy code still imports classes from: `map.py` (object events,
      map headers; keep `WildEncounter*` and `_calculate_effective_encounters`, which `gb_info` uses),
      `map_data.py` (`MapRSE`/`MapFRLG`), `battle_state.py`, `tasks.py`, the save-block readers in
      `memory.py`, `items.py` and `pokemon_storage.py`, and the Gen 3 `Pokemon` structure in `pokemon.py`
- [ ] Then drop `ROM.is_rse`, `is_frlg` and the other Gen 3 checks (they are always false: GBA ROMs are refused)

### Repository

- [ ] Delete the branches of merged pull requests
- [ ] Real screenshots in the README
- [ ] Decide what the `public` branch is for, now that the repository is public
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
- [x] Removed the Gen 3 trading cards, debug tabs/editors, roamer, daycare, berry tree and Pokéblock code;
      GBA ROMs are refused
- [x] `tests/test_updater.py` uses unittest, so CI runs it; the whole suite passes on Windows too
