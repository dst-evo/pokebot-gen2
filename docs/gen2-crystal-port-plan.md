# Porting the bot from Gen 3 to Pokémon Crystal (Gen 2)

This document lists everything in the codebase that is specific to the Gen 3 GBA games and what
Pokémon Crystal needs instead. It is ordered by priority: **Phase 0** gets the bot to boot a
Crystal profile, **Phase 1** gets a basic shiny-hunting loop (wild encounter, check shiny, run
away / soft reset) working, **Phase 2** covers bot modes, and **Phase 3** is the long tail
(maps, overlay, debug tools).

Rough scale for orientation: the bot's core (`modules/`) is about 22k lines of Python, and almost
all game logic is written against Gen 3 concepts (the `gMain.callback2` state machine, the task
system, the script engine, encrypted 100-byte Pokémon structs, save blocks). A realistic port
keeps the infrastructure (GUI, emulator wrapper, bot-mode framework, stats DB, plugins,
Discord/OBS, web server) and rewrites the game-facing layer behind it.

Verified facts are marked with the file they came from. Claims about Crystal's internals come
from the pret/pokecrystal disassembly and symbol files; addresses quoted below are from
`pokecrystal11.sym` (Crystal 1.1, English) and should always be looked up via symbols, never
hard-coded.

---

## Status

- **Phase 0 (boot):** done for Crystal. Profiles load, pret's `pokecrystal*.sym` files are parsed
  (`game._load_gen2_symbols`, virtual addresses `bank << 16 | address`), banked GB memory is read
  from mGBA's backing buffers (`LibmgbaEmulator._get_gb_pointer`), the screen is 160x144, and
  strings use the Gen 2 character table.
- **Phase 1 (first hunt):** the `Spin` mode works on Crystal (`modules/modes/gen2/`). Gen 2 only
  rolls for encounters after a completed step, so it walks back and forth between two grass tiles
  instead of turning. Wild encounters are read from `wEnemyMon` into `PokemonGen2`
  (`modules/pokemon_gen2.py`), shininess comes from the DVs, non-shinies are fled from via the
  battle menu (found by reading `wTilemap`), and a shiny switches the bot to Manual mode with a
  save state.
- **Stats database (1.6):** encounters and shiny phases go into `stats.db`. `PokemonGen2` uses
  `species << 24 | level << 16 | DV word` as its personality value and a 0-31 "shiny value"
  (distance from shiny DVs) in place of Gen 3's SV.
- **Discord and overlay (groundwork only):** Discord webhooks work on Gen 2 and show a DV table
  instead of IVs. Gen 3 sprites are used, since species 1-251 are the same. In the web API,
  `/party`, `/opponent` and `/encounter_log` return Gen 2 data, as do the
  `Party`, `Opponent`, `WildEncounter` and `GameState` stream events. Pokemon dicts carry
  `"generation": 2` and have `dvs`, `shiny_value` and `hidden_power` in place of nature, ability
  and IVs. `/player`, `/player_avatar`, `/map`, `/pokedex` and `/map_encounters` return null on
  Gen 2.
  Still to do:
  - Make the stream overlay (`static/stream-overlay/`) and `pokemon.d.ts` read the Gen 2 fields.
  - Use Gen 2 sprites.
  - Port player, map and Pokédex data.
- **Not started:** game-state detection beyond title/overworld/battle, trainer battles, soft
  resets, and every other mode.

---

## What already works

- **ROM detection.** `modules/roms.py` already contains a GB/GBC loader (`_load_gb_rom`), a
  hash list for Crystal (rev 0, rev 1, AU), Gold and Silver, and `is_crystal` / `is_gs` /
  `is_gen2` properties. These came from upstream; Dominic's commit `943e519` switched
  `list_available_roms()` to return Gen 2 ROMs only, so Crystal now appears in the profile
  creation screen.
- **The emulator core supports GB.** The bundled `libmgba-py` build (`hanzi/libmgba-py`
  release `0.2.0-2`, checked by downloading the Linux zip) ships `mgba/gb.py`, `mgba/sm83.py`
  and the `GB*` symbols in `_pylib.abi3.so`. `mgba.core.load_path()` returns a `GB` core object
  for `.gbc` files, so no new emulator dependency is needed.
- **RTC control exists.** `mgba/core.py` exposes `use_real_time`, `use_fixed`,
  `use_simulated_time` and `advance_time`, which work for the MBC3 clock Crystal uses.

---

## Phase 0: make a Crystal profile boot

These are hard blockers: the bot crashes or refuses to start until each is fixed.

### 0.1 Profile loading still rejects Gen 2 (`modules/profiles.py:69`)

```python
if rom.is_gen2:
    raise RuntimeError("Only Generation 3 games are supported")
```

Dominic's change made Crystal selectable, but loading the profile afterwards hits this check.
Invert it (reject `is_gen3`, or drop the check).

### 0.2 All GB ROMs share one game code (`modules/roms.py:276`)

`_load_gb_rom` hard-codes `game_code="GBCR"` for Crystal, Gold and Silver. Profiles match ROMs
by `game_code + revision + language` (`profiles.py:72-78`), and `game.set_rom()` picks symbol
files by game code, so the three games are indistinguishable. Give each a distinct code, e.g.
derive it from the header: the 4 bytes at `0x13F` read as `maker_code` are actually the
manufacturer/game code (`BYTE` for Crystal, `AAUE`/`AAXE` for Gold/Silver).

### 0.3 Symbol loading (`modules/game.py`)

- `set_rom()` has no case for Gen 2, so no symbols load and the first `read_symbol()` crashes.
- pret's Gen 2 symbol files use RGBDS format, `BB:AAAA Label` (bank:address), with **no size
  column**. `_load_symbols()` expects `address type size label`. Write a second parser that:
  - parses bank and address,
  - computes each symbol's size as the distance to the next symbol in the same section
    (WRAM/SRAM/HRAM labels are contiguous enough for this),
  - handles several labels sharing one address (`wEnemyMon` and `wEnemyMonSpecies` are both
    `01:d206`); the reverse lookup should prefer the outer label.
- Add sym files to `modules/data/symbols/`: `pokecrystal.sym` (rev 0), `pokecrystal11.sym`
  (rev 1), `pokecrystal_au.sym` from `https://raw.githubusercontent.com/pret/pokecrystal/symbols/`
  (all three URLs return 200), and later `pokegold.sym` / `pokesilver.sym` from pret/pokegold.
  Update `fetch_symbols.py`.
- The language patch mechanism (`patches/language/*.yml`) can stay unused at first (English only).

### 0.4 Memory access (`modules/libmgba.py`, `modules/memory.py`)

`read_bytes` / `write_bytes` only understand GBA addresses (`0x02xxxxxx` EWRAM, `0x03xxxxxx`
IWRAM, `0x08xxxxxx` ROM) and reach into `self._core._native.memory.wram/iwram/rom`.
The GB memory map is completely different and **banked**:

| GB range | Contents | Banking |
|---|---|---|
| `0000-3FFF` | ROM bank 0 | fixed |
| `4000-7FFF` | ROM bank N | MBC3, `memory.currentBank` |
| `A000-BFFF` | Cartridge SRAM (boxes, save) | 4 banks, `memory.sramCurrentBank` |
| `C000-CFFF` | WRAM bank 0 | fixed |
| `D000-DFFF` | WRAM bank N (party, map, flags, battle) | 1-7 on CGB, `memory.wramCurrentBank` |
| `FF80-FFFE` | HRAM (`hJoyPressed` etc.) | fixed |

Recommendation: encode symbols as a virtual address `(bank << 16) | address` and read straight
from the backing buffers (`memory.wram + bank*0x1000`, `memory.sram + bank*0x2000`,
`memory.rom + bank*0x4000`) instead of the CPU-visible bus, so reads never depend on which bank
happens to be mapped in that frame. Crystal keeps almost everything the bot needs in WRAM bank 1,
but the field names (`wramBank`, `wramCurrentBank`, `sramBank`, `sramCurrentBank`,
`currentBank`) are all present in the compiled bindings.

Also in `memory.py`:
- `unpack_uint16/32` are little-endian. **Gen 2 Pokémon data is big-endian** (EXP, stats, HP,
  OT ID, stat EXP); only pointers are little-endian. Add BE helpers and use them in the new
  data classes.
- `get_callback_for_pointer_symbol()` checks GBA address ranges and 4-byte pointers; GB pointers
  are 2 bytes plus a separate bank byte.
- `get_save_block()` / `write_to_save_block()` / `get_encryption_key()` / `decrypt16/32` are Gen 3
  save-block concepts with no Gen 2 equivalent; Crystal reads straight from WRAM symbols.

### 0.5 Other GBA-only calls in `modules/libmgba.py`

- `set_video_enabled()` writes `renderer.disableBG[0..3]`, `disableWIN[0..1]`, `disableOBJWIN`,
  which are GBA renderer fields. The GB renderer struct has different fields; guard by platform.
- `read_save_data()` calls `lib.GBASavedataClone`. For GB, copy `memory.sram` (`sramSize`).
- `input_map` contains `L` and `R` (`0x100`, `0x200`); the GB has neither. Remove them from the
  input map, `keys.yml` (`gba:` section) and any mode that presses L/R (the `L=A` option and
  Emerald's quick menu).
- The `mgba.gba.GBAMemory` type hint and `self._gba_audio` naming are cosmetic, but audio itself
  should work (GB and GBA both run at ~59.7275 Hz, so `SAMPLE_RATE_MULTIPLIER` is still right).

### 0.6 Screen size is hard-coded to 240x160

`modules/gui/glfw.py:16-17`, `modules/gui/emulator_screen.py:40-44`,
`modules/gui/load_state_window.py:94`, `modules/gui/debug_tabs.py:1221`. The GB screen is 160x144.
Read the size from `emulator.get_image_dimensions()` everywhere instead.

### 0.7 Text encoding (`modules/game.py`)

`decode_string` / `encode_string` and both character tables are the Gen 3 encoding (`0xFF`
terminator, `0xFE` newline, `0xFD`/`0xFC` control codes). Gen 2 uses a different table:
`0x50` terminator, `0x80-0x99` = `A-Z`, `0xA0-0xB9` = `a-z`, `0xF6-0xFF` = `0-9`, `0x7F` space,
`0x4E`/`0x4F`/`0x51`/`0x55` line/paragraph controls, plus control codes like `<PLAYER>` (`0x52`).
Names are 11 bytes in Crystal (10 characters + terminator). Add a `gen2` character table and pick
it in `set_rom()`.

### 0.8 Game-has-started and game-state detection

`game_has_started()` reads `sPlayTimeCounterState` and `gObjectEvents`; `get_game_state()` maps
the symbol name of `gMain.callback2` to a `GameState`. **Crystal has no `gMain`, no `callback2`.**
This is the biggest architectural difference, covered in 1.3; for Phase 0 a stub that returns
`OVERWORLD` once `wMapGroup` is non-zero lets the GUI and Manual mode run.

---

## Phase 1: a working shiny-hunting loop

### 1.1 The Pokémon data class (`modules/pokemon.py`)

`Pokemon` assumes the Gen 3 100-byte (party) / 80-byte (box) struct, encrypted with
`PID ^ OTID` and shuffled by `PID % 24`. Gen 2 is a different, unencrypted format:

- **Party struct, 48 bytes** (`party_struct` in pokecrystal `macros/ram.asm`): species, item,
  4 moves, OT ID (BE), EXP (3 bytes BE), 5× stat EXP (HP/Atk/Def/Spe/Spc, 2 bytes BE each),
  DVs (2 bytes), PP×4 (top 2 bits = PP Ups), friendship, Pokérus, caught data (2 bytes, Crystal
  only: time of day, level, OT gender, location), level, then status, unused, HP, max HP and
  stats (all BE).
- **Box struct, 32 bytes**: the first 32 bytes of the above.
- **Nicknames and OT names are not in the struct.** They live in parallel arrays
  (`wPartyMonNicknames`, `wPartyMonOTs`, 11 bytes each). Species also has a separate list
  (`wPartySpecies`, `0xFF`-terminated, `0xFD` = egg).

What disappears or changes in the class:

| Gen 3 property | Gen 2 |
|---|---|
| `personality_value` | does not exist (see 1.6) |
| `ivs` (0-31, 6 stats) | **DVs** (0-15): Atk, Def, Spe, Spc; HP DV is derived from their low bits |
| `evs` | **stat experience** (0-65535, 5 stats, Special shared) |
| `nature`, `ability`, `contest_conditions`, `markings`, ribbons, `game_of_origin`, `language` | do not exist |
| `gender` | derived: Atk DV ≤ species gender threshold → female |
| `is_shiny` / `shiny_value` | Def = Spe = Spc = 10 and Atk ∈ {2,3,6,7,10,11,14,15} (1/8192) |
| `unown_letter` | derived from the middle two bits of each DV |
| `hidden_power_type/damage` | Gen 2 formula from DVs (differs from Gen 3) |
| `stats` calculation | `((Base + DV) * 2 + floor(ceil(sqrt(StatExp)) / 4)) * L / 100 + 5` (+L+5 for HP) |
| `is_egg` | species list byte `0xFD`, not a flag in the struct |
| `to_pk3()` | done: `PokemonGen2.to_pk2()` and `files.save_pk2()` (config section `save_pk2`) |
| `wurmple_evolution`, `pokeblock_preferences` | remove |

Recommendation: make `Pokemon` an interface and add a `PokemonGen2` implementation rather than
editing the Gen 3 class in place; the rest of the bot (encounter logging, stats, Discord, web API)
mostly talks to `species`, `level`, `is_shiny`, `ivs`, `nickname`, so a thin common interface
keeps those working. `ivs` can map to DVs with a documented 0-15 range; anything that sums IVs
(the "IV sum" in stats and the overlay) needs its max changed from 186 to 60 (or 75 with HP).

### 1.2 Game data JSON (`modules/data/*.json`)

- `species.json`: index = national dex number in Gen 2 (Gen 3 uses a shuffled internal index
  with Hoenn mons from 277). Base stats for 1-251 did not change between Gen 2 and 3 and can be
  reused, but `abilities`, `hoenn_dex_number`, `safari_zone_flee_probability`, held items and
  learnsets must be replaced. Add the gender threshold in Gen 2 form.
- `items.json`: Gen 2 item IDs are entirely different (and there are only 256). Regenerate from
  pokecrystal `constants/item_constants.asm` and `data/items/attributes.asm`; add the Gen 2
  pockets (Items, Balls, Key Items, TM/HM, where TM/HM is a count array, not a list).
- `moves.json`: IDs 1-251 match, but check power/accuracy/PP/effects against pokecrystal
  `data/moves/moves.asm` and drop 252-354.
- `types.json`: Gen 2 has the same 17 types but different internal indices (`Bird`/`???` slot,
  Fire starts at 20). Physical/special is still by type.
- `natures.json`, `abilities.json`, `frlg_safari_catch_strategies/`, `keyboard.json` (naming
  screen layout), `event_flags/`, `event_vars/`: Gen 3 only. Crystal needs its own event-flag
  list (from `constants/event_flags.asm`, stored as a bitfield at `wEventFlags`) and has no
  event-var table.
- `modules/data/extract.py` and `get_pret_maps.py` build these from pret Gen 3 sources; write
  Gen 2 equivalents against pret/pokecrystal.

### 1.3 Game state, tasks and scripts: replacing the core state machine

Gen 3 game-state detection is built on three engine features that Crystal does not have:

1. **`gMain.callback2`** (`memory.py:get_game_state`), mapped from symbol names such as
   `CB2_OVERWORLD`, `BATTLEMAINCB2`, `CB2_BAGMENURUN`.
2. **The task system** (`modules/tasks.py`, `gTasks`), used for `task_is_active("Task_Fishing")`,
   `Task_BattleStart`, `ExecuteMatchCall` and many more.
3. **The script engine context** (`get_global_script_context()`, `script_is_active(...)`), used
   by the trainer-approach, egg-hatch, repel, poison, whiteout listeners and many modes.

About 50 call sites in `_listeners.py`, 47 in `menuing.py`, 41 in `pc_interaction.py`, 31 in
`higher_level_actions.py` and 29 in `menu_parsers.py` rely on these.

Crystal equivalents, in order of usefulness:

- **WRAM flags.** `wBattleMode` (0 none, 1 wild, 2 trainer), `wBattleType` (normal, shiny
  Gyarados, roaming, Suicune, Celebi, Bug Contest, etc.), `wBattleResult`, `wMapGroup` /
  `wMapNumber`, `wPlayerState` (walking/biking/surfing), `wStatusFlags`, `hJoyPressed`,
  `wScriptRunning` / `wScriptMode`, the window/menu stack and `wTextboxFlags`.
- **The script engine.** Crystal does run event scripts: `wScriptBank` + `wScriptPos` give the
  current script pointer, which can be resolved against the sym file exactly like Gen 3 script
  symbols. That makes a `script_is_active()` replacement feasible.
- **Program counter sampling.** For states without a flag (title screen, menus, naming screen,
  evolution, egg hatch), read the SM83 PC and current ROM bank each frame and resolve it with
  `get_symbol_name_before()`. This mirrors what the bot already does with `callback2` and is
  available through `mgba.sm83.SM83Core` (`core.cpu.pc`).

Recommendation: keep the `GameState` enum and `FrameInfo` API, and implement a Gen 2
`get_game_state()` that combines `wBattleMode` with PC sampling. Delete `QUEST_LOG`,
`POKE_STORAGE`-style Gen 3 states that don't apply. Then rewrite listeners against it.

### 1.4 Encounter detection and the battle listener (`modules/modes/_listeners.py`)

`BattleListener` triggers on `GameState.BATTLE*` or `Task_BattleStart`, then reads the opponent
from `gEnemyParty`. For Crystal:

- Battle start = `wBattleMode` goes non-zero.
- The wild Pokémon is in `wEnemyMon` (`01:d206`, a `battle_struct`); DVs at `wEnemyMonDVs`
  (`01:d20c`). They are generated in `LoadEnemyMon` before the battle intro plays, so shininess
  can be judged before the sparkle animation.
- The full struct for logging is `wOTPartyMon1` for trainers; for wild mons the bot needs to
  assemble a `PokemonGen2` from `wEnemyMon` + `wTempWildMonSpecies` + level.
- `wBattleType == BATTLETYPE_FORCESHINY` (Red Gyarados) is always shiny; tag it so stats don't
  count it as a natural shiny.
- Battle end = `wBattleMode` back to 0 and the overworld script has resumed.
- Remove the Emerald-only `TryDoEventsBeforeFirstTurn`, underwater, Safari and Pokénav paths.

### 1.5 Battle menus and running away

`battle_menuing.py`, `battle_action_selection.py`, `battle_handler.py`, `battle_state.py`
(`gBattleMons`, `gBattleTypeFlags`, `gActionSelectionCursor`…) and `menuing.py` all read Gen 3
battle structures and assume the Gen 3 menu layout. Crystal's battle menu is
`FIGHT PKMN / PACK RUN` (Gen 3 is `FIGHT BAG / POKéMON RUN`), so cursor positions differ, and
cursor state comes from WRAM variables such as `wBattleMenuCursorPosition`. The run-away strategy is
the first thing to get working; catching, level-up handling and move replacement can follow.

### 1.6 Repeat-encounter detection and the stats database (`modules/encounter.py`, `modules/stats.py`)

The bot uses `personality_value` (32-bit, effectively unique) to recognise the same Pokémon
across frames and in the DB (`is_repeat_encounter`, `has_encounter_with_personality_value`,
the `encounters.personality_value` column, `_query_single_shiny_phase`). Gen 2 only has 16 bits
of DVs, so collisions are common. Options: drop PID-based de-duplication and rely on the battle
listener firing once per `wBattleMode` transition, or build a synthetic key from
`(species, level, DVs, frame count)`. The `data BLOB` column will hold 48-byte Gen 2 structs; bump
the schema version so Gen 3 databases are never mixed in.

"Shiny value" (`shiny_value`, highest/lowest SV records) is a Gen 3 PID concept. Replace it with
a "distance to shiny DVs" metric or remove it from stats, Discord messages and the overlay.

### 1.7 Soft resets and RTC

- Soft reset in Gen 2 is **A + B + Select + Start** (Gen 3 is the same combo, but check
  `modules/modes/util/soft_reset.py`, which waits on Gen 3 title/intro callbacks and the
  continue menu layout).
- Crystal's RNG (`hRandomAdd`/`hRandomSub`) is driven by the divider register, so resets with
  varying delays give different DVs; the existing random-delay approach is fine.
- **The clock matters in Crystal**: time of day changes wild encounters, and some statics are
  day-specific (Lapras on Fridays). `modules/clock.py` is Gen 3 RTC code. Use
  `use_simulated_time()` so fast-forward advances game time consistently, and expose a "fix the
  time to X" option for hunts that need a fixed time slot. Save states include RTC state.

### 1.8 Party, items, player (`pokemon_party.py`, `items.py`, `player.py`)

- Party: `wPartyCount`, `wPartySpecies`, `wPartyMon1..6`, `wPartyMonOTs`, `wPartyMonNicknames`.
- Bag: `wNumItems`/`wItems`, `wNumBalls`/`wBalls`, `wNumKeyItems`/`wKeyItems`, `wTMsHMs`
  (quantity array), `wNumPCItems`/`wPCItems`. Gen 3 reads encrypted quantities from save blocks.
- Player: `wPlayerName`, `wPlayerID`, `wMoney` (3 bytes, big-endian), `wJohtoBadges`,
  `wKantoBadges`, `wPlayerGender` (Crystal), `wMapGroup`, `wMapNumber`, `wXCoord`, `wYCoord`,
  `wPlayerDirection`, `wPlayerState`.
- Pokédex: `wPokedexCaught` / `wPokedexSeen` (251-bit bitfields).

### 1.9 Sprites and media

`modules/sprites.py`, `game_sprites.py`, `built_in_plugins/generate_encounter_media.py` and the
web overlay use Gen 3 sprites (and shiny variants) for 386 species. A Gen 2 port needs Gen 2
front sprites (normal + shiny palettes) for 251 species, plus Unown letters. Gen 3 sprites for
1-251 can be used as an interim fallback.

---

## Phase 2: bot modes

Every mode in `modules/modes/` is written for Hoenn or Kanto maps and Gen 3 menus. Suggested
triage for Crystal:

**Port first (generic, high value)**
- `spin.py` (wild encounters by spinning in grass) and `bunny_hop.py` (currently `is_rse`; Crystal
  has no Acro Bike, so drop it).
- `fishing.py`: Crystal has Old/Good/Super Rod. Gen 3 uses `Task_Fishing`; Crystal needs the
  fishing script / `wFishing...` state instead.
- `sweet_scent.py`: Sweet Scent works in the overworld in Gen 2.
- `static_soft_resets.py`: for Crystal statics: Sudowoodo, Suicune (Tin Tower), Lugia, Ho-Oh,
  Snorlax, Lapras (Union Cave, Fridays), the three Electrode, Red Gyarados (already shiny),
  Celebi (GS Ball event, Japanese VC / event only).
- `static_gift_resets.py` / `starters.py`: Cyndaquil/Totodile/Chikorita at Elm's lab, Eevee (Bill),
  Dratini (Dragon's Den), Tyrogue, Togepi egg, Shuckle, the Odd Egg (high shiny rate,
  about 14% in Crystal).
- `daycare.py`: **important in Gen 2**, because breeding with a shiny parent gives a 1/64 shiny
  chance through DV inheritance (the "shiny Ditto" method). Crystal data: `wDayCareMan`,
  `wDayCareLady`, `wBreedMon1`, `wBreedMon2`, `wStepsToEgg`. Egg hatching replaces
  `EggHatchListener`'s Gen 3 scripts.
- `rock_smash.py`: Crystal has Rock Smash (Route 36, Cianwood, Dark Cave); port with new map data.
- `roamer_reset.py` / `roamer_reencounter.py`: Crystal has Raikou and Entei (`wRoamMon1/2`,
  Suicune is static in Crystal; in Gold/Silver all three roam). Verify when their DVs are
  rolled before designing the reset loop.
- `level_grind.py`, `ev_train.py` (becomes stat-EXP training), `item_steal.py` (Thief exists in Gen 2).

**New Crystal-only modes worth adding**
- Headbutt trees (many species are tree-exclusive in Gen 2).
- Bug-Catching Contest (National Park, Park Balls, `BATTLETYPE_CONTEST`).

**Remove (Gen 3 only)**
- `berry_blend.py`, `feebas.py`, `kecleon.py`, `nugget_bridge.py` (FRLG), `game_corner.py`
  (FRLG layout; Goldenrod Game Corner could be redone later), `puzzle_solver.py`,
  `safari.py` and `safari_strategy.py` (the Gen 2 Safari Zone is closed), `sudowoodo.py`
  (Battle Frontier version; the Crystal Sudowoodo is a normal static), `pokeblock_feeder.py`,
  `berry_trees.py` / `berry_tree_interaction.py` (Gen 2 berry trees are different: one berry a
  day per tree), `tcg_card.py` if it depends on Gen 3 data.

**Listeners** (`get_bot_listeners`): keep Battle, Whiteout, TrainerApproach (rewrite), Repel
(rewrite), Poison (rewrite), EggHatch (rewrite), Fishing (rewrite). Drop Pokénav and Safari Zone.
Crystal has a phone, so a `PhoneCallListener` replacing `PokenavListener` is needed for trainers
and Elm/Mom calling mid-route.

`modules/modes/_asserts.py` and `modes/util/*` (walking, map, pokecenter_loop, pc_interaction,
items, soft_reset) are shared helpers; they need Gen 2 rewrites before most modes above work.

---

## Phase 3: maps, storage, overlay, tools and tests

- **Maps and pathfinding** (`map.py` 2.3k lines, `map_data.py` 1.6k, `map_path.py` ~950,
  `region_map.py`): built on Gen 3 map layouts, metatile behaviours, `MapRSE`/`MapFRLG` enums,
  and object events. Crystal uses map groups/numbers, 2×2 blocks of tiles, collision from
  tileset collision tables (`wTilePermissions`, `wPlayerTileCollision`) and `wObjectStructs` /
  `wMapObjects` for NPCs. Generate a `MapCrystal` enum and wild encounter tables (with morning /
  day / night slots) from pokecrystal `maps/` and `data/wild/`. This is the largest single piece
  of work, but only modes that walk somewhere need it; spinning, fishing in place and soft resets
  don't.
- **PC storage** (`pokemon_storage.py`, `pokemon_storage_navigaton.py`, `player_pc_navigaton.py`):
  In Crystal only the current box is in SRAM (`sBox`, bank 1) and other boxes in SRAM banks 2-3;
  box names at `wBoxNames`, current box at `wCurBox`. Reading needs the banked SRAM access from 0.4.
- **Save import** (`save_data.py`, `save_import.py`): Gen 3 save sections and checksums. Gen 2
  saves are a flat SRAM image with two checksummed copies of the main data. Rewrite or disable.
- **Debug GUI** (`gui/debug_tabs.py`, `debug_edit_party.py`, `debug_edit_item_bag.py`,
  `debug_edit_pokedex.py`, `debug_utilities.py`): all show Gen 3 fields (tasks, callbacks,
  natures, EVs). Disable the tabs that depend on missing systems until rewritten.
- **Web API and stream overlay** (`modules/web/`, `static/stream-overlay/`): API docs and
  TypeScript types (`pokemon.d.ts`) include nature, ability, PID, EVs; the overlay has a Hoenn
  gym checklist, route encounter tables and an IV-sum display tuned for 0-31.
- **Config** (`modules/config/templates/`): `keys.yml` (remove L/R), `battle.yml` (Gen 3 move
  names such as Nature Power), `catch_block.yml` and `customcatchfilters.py` examples that filter
  on nature/IVs.
- **Cheats** (`cheats.yml` / cheat-based modes): any Gen 3 address patches must be removed.
- **Tests** (`tests/`): fixtures are Emerald/Ruby/FireRed save states. Add Crystal states for
  boot, an overworld spin, a wild battle and a soft reset, and gate Gen 3 tests out.
- **Docs** (`wiki/`, `Readme.md`): update supported games and remove Gen 3 mode pages.

---

## Suggested order of work

1. Phase 0 items 0.1-0.7 together, ending with: create a Crystal profile, boot it, play in
   Manual mode, with the debug tab showing party names decoded correctly.
2. `PokemonGen2` data class + species/move/item/type data (1.1, 1.2) with unit tests using known
   DVs (for example a shiny Red Gyarados: Atk 14, Def/Spe/Spc 10).
3. Minimal `get_game_state()` + battle listener (1.3, 1.4) so encounters are logged and shinies
   stop the bot.
4. Run-away + spin mode (1.5, Phase 2) as the first end-to-end hunt.
5. Soft-reset + static/gift modes, RTC handling (1.7).
6. Stats DB changes (1.6), sprites, Discord/OBS messages.
7. Daycare / breeding mode, fishing, headbutt.
8. Maps, storage, overlay, debug tools.

Since Gen 3 support is being removed in this fork, an alternative to adding parallel Gen 2
implementations everywhere is to delete Gen 3 modes and data up front, which shrinks the surface
a lot. Keeping a thin `ROM.is_gen2` switch in shared code (GUI, emulator wrapper, stats) is still
worthwhile so upstream 40cakes fixes in those areas can keep being merged.
