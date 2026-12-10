# Gen 1 (Pokémon Yellow, then Red/Blue) support: plan

Status: implemented on `feature/gen1-yellow` (PR 19), 2026-12-10. Phases 0-3 and 2b are done and were tested
in the emulator with ROMs built from pret (Yellow: Spin on Route 1, Soft Resets on the starter Pikachu, Fishing with
all three rods, a forced Crystal-shiny; Red: Soft Resets on the starter; Blue: boot.) The notes below are the
original plan.

## Why

Crystal alone cannot complete the National Dex. Bulbasaur, Charmander and Squirtle (and their evolutions),
Articuno, Zapdos, Moltres and Mewtwo are not obtainable in Crystal but are in Yellow, which gives all three Kanto
starters as gifts. (Mew is in neither without an event or glitch.)

Gen 1 has no shinies, but a Gen 1 Pokémon's DVs are kept when it moves to Gen 2, and Gen 2 decides shininess from
the DVs alone. So a Gen 1 Pokémon whose DVs pass Crystal's check (Defense, Speed and Special 10, Attack 2/3/6/7/10/11/14/15)
**becomes shiny in Crystal**. The odds are the same 1/8192. The bot treats those as its shiny targets.

## What Gen 1 shares with the Crystal port (and what can be reused)

Checked against pret/pokeyellow (master) and its `symbols` branch.

| Area | Gen 1 (Yellow) | Reuse? |
| --- | --- | --- |
| Emulator core | Game Boy, same mGBA GB core. Yellow is GBC-enhanced and runs in GBC mode. | As is |
| Symbols | pret publishes `pokeyellow.sym` on its `symbols` branch, same RGBDS `bank:addr label` format | `_load_gen2_symbols()` as is |
| RNG | `Random_` is identical to Crystal's: `hRandomAdd`/`hRandomSub` driven by `rDIV` | Soft reset RNG dedupe + random delays as is |
| DVs | Same 2-byte layout, same HP DV rule | `DVs` class as is (shiny check = "Crystal shiny") |
| Text | Same 20x18 tilemap (`wTileMap`, lower-case M) and nearly the same charmap | Tilemap helpers with a symbol-name switch |
| Battle flag | `wIsInBattle` (0 none, 1 wild, 2 trainer, -1 lost) instead of `wBattleMode` | Small adapter |
| Opponent | `wEnemyMon` battle struct, `wEnemyMonDVs` | New reader, same idea |
| Party / box | `wPartyMons` (44-byte party_struct), current box in `wBoxCount`/`wBoxMons` (33-byte box_struct) | New struct parser |
| Map | `wCurMap` (one byte, no groups), names via `MapHeaderPointers` labels | New small `map_gen1.py` |
| Clock | No RTC, no time of day | Clock listener off for Gen 1 |

What is really different:

* **Species IDs.** Gen 1 uses internal indices (Rhydon = 1, with MissingNo gaps). They must be converted to National Dex
  numbers via the `PokedexOrder` table in the ROM before anything touches stats, sprites or Discord.
* **Struct contents.** No held item (that byte is the catch rate, which becomes the held item on transfer), no
  friendship, Pokérus or caught data, and a single Special stat.
* **Has the game started?** Crystal checks `wMapGroup != 0`, but Pallet Town is map 0 in Gen 1, so Gen 1 needs another
  signal (for example the save-loaded/`wStatusFlags` bits or the title screen state). To be worked out on the emulator.
* **Battle menu text.** `FIGHT  PkMn / ITEM  RUN` instead of `PACK`. Battle intro texts to be confirmed.
* **Encounter types.** No Headbutt or Rock Smash. Fishing has Old/Good/Super Rod. `wBattleType` has Old Man, Safari,
  and Yellow's Pikachu battle.

## Bot modes for Gen 1

| Mode | Gen 1 | Notes |
| --- | --- | --- |
| Spin | Yes | Same logic, Gen 1 grass/cave collision tables |
| Soft Resets | Yes | Kanto starters (Yellow: Bulbasaur/Charmander/Squirtle gifts), Eevee, Lapras, Hitmonlee/chan, fossils, Magikarp, Snorlax, Articuno/Zapdos/Moltres, Mewtwo, Game Corner prizes |
| Fishing | Yes | Old/Good/Super Rod |
| Headbutt, Rock Smash | No | Not in Gen 1, hidden from the mode list |
| Safari Zone | Later | Gen 1 Safari has no run-on-sight shortcut; optional follow-up |

Trainer battles stay manual, as for Crystal.

## Getting the Pokémon into Crystal

The bot cannot link two emulators. Proposed route: when a target is caught, the bot already makes a save state and
(for Crystal) exports a `.pk2`. For Gen 1 it exports a `.pk1`, which PKHeX can import into a Gen 1 save or move into
the Crystal save (PKHeX keeps the DVs, so the Pokémon shows up shiny). Trading on real hardware or another emulator via the Time
Capsule also works and needs nothing from the bot.

## Phases

**Phase 0: Boot Yellow.** ROM detection (`POKEMON YELLOW` header, `is_gen1`/`is_yellow`, plus a shared `is_gb`),
known-good hashes for a ROM built from pret/pokeyellow, `pokeyellow.sym` in `modules/data/symbols`, profile creation
allowed for Yellow, a `docs/building-yellow-rom.md` like the Crystal one.

**Phase 1: Read the game.** `pokemon_gen1.py` (box/party/battle structs, internal-index to dex conversion,
Crystal-shiny flag, "gender in Crystal" from the Attack DV), Gen 1 game state and `game_has_started()`, `map_gen1.py`,
party and current box reading. Encounters show up in the console, stats DB and dashboard with the Crystal shiny flag.

**Phase 2: Bot modes.** Gen 1 battle listener (detect wild battle, log, run away), Spin, Soft Resets, Fishing.
Mode list per generation. `.pk1` export.

**Phase 3: Red and Blue.** Same labels with different addresses: add `pokered.sym`/`pokeblue.sym`, ROM detection and
hashes, and test the modes. Expected to be small once Yellow works.

Generalising `is_gen2` checks: most of them really mean "Game Boy game" and become `is_gb`; the Crystal-only ones
(RTC, Headbutt, Rock Smash) stay `is_gen2`.

## Decisions (Dominic, 2026-12-10)

* **Sprites:** Gen 1 encounters use the Gen 2 (Crystal) sprites by dex number, shiny sprite for Crystal-shiny ones.
* **Profile and database:** Yellow always has its own profile (a profile is one ROM, one save and one save state).
  A per-profile toggle decides whether its encounters go to its own `stats.db` (default) or to the Crystal profile's.

## Phase 2b: shared stats database toggle

Setting in the Gen 1 profile, e.g. `stats.shared_database_profile: <crystal profile>` (empty = own database).

The stats code assumes one bot per database: it loads the next encounter ID, the per-species summaries and the current
shiny phase at startup and keeps updating them in memory. Two bots writing to one file at the same time would reuse
encounter IDs and overwrite each other's summaries. So the toggle needs:

1. A `game` column on encounters, summaries and shiny phases (schema migration; existing rows are Crystal).
2. Encounter IDs and summary counters read and updated inside one write transaction (SQLite WAL mode plus a busy
   timeout) instead of from startup caches.
3. Shiny phases per game, so a Crystal shiny does not end the Yellow phase (and vice versa).
4. Dashboard: a game filter and a combined view (the dashboard thread owns the UI part).

## Open questions

1. Running Crystal and Yellow side by side on the Pi (about 900 MB RAM) needs a test.
2. PR 18 (Gen 3 removal) is open; this branch will be rebased onto it once it merges.
