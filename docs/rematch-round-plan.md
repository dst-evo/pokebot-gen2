# Rematch round: earning money for Poké Balls while hunting (Crystal)

A shiny living Oak challenge stays before Falkner for a long time, and Gen 2 has no Pickup, so
Poké Balls run out. Before the first badge the only repeatable income is phone rematches. This
plan adds a **rematch round** to the hunting modes. When it is on, the bot:

1. lets trainers phone it while it hunts (the game clock has to run);
2. leaves the hunting spot when a registered trainer is ready for a rematch, or when Poké Balls run low;
3. checks the party before each fight and heals at a Pokémon Center when needed;
4. fights every ready trainer;
5. buys Poké Balls at the closest Mart;
6. leaves Mom alone (she keeps saving her 25%; the bot never deposits or withdraws);
7. walks back to the exact spot (and facing) it was hunting at, and carries on.

Game facts below come from the pret/pokecrystal disassembly (file names relative to it).
Code references are to this repository. Things that still need checking on the ROM are listed
at the end.

---

## 1. How the game decides who is ready

### Phone calls (`engine/phone/phone.asm`, `engine/overworld/time.asm`)

- After a call, the game waits **20 minutes of game time**. Then, on each overworld check, there is a
  **50 % chance** of a call. Each time that check comes up empty the wait restarts shorter:
  10, then 5, then 3 minutes (`NextCallReceiveDelay.ReceiveCallDelays: db 20, 10, 5, 3`).
  So while the clock runs and the player keeps walking, a call comes about every half hour.
- The caller is a random contact from `wPhoneList` that is **not on the map the player is on**
  (`GetAvailableCallers`). Joey, Wade, Alan and Erin can all call at any time of day
  (`data/phone/phone_contacts.asm`: `ANYTIME`).
- No calls on maps without phone service (`GetMapPhoneService`, the `TRUE` in `data/maps/maps.asm`).
  Before Falkner that is **Dark Cave** and the **Ruins of Alph chambers**. Routes, Violet City,
  Sprout Tower and the Ruins of Alph outside have service.
- **A stopped clock means no calls at all.** The call timer counts real game minutes, and
  `clock_gen2.set_time_of_day()` stops the RTC (`rtc.use_fixed`) for every setting but `real`.
  A stopped clock also means no new day, so no weekday events either.

### Which trainer asks for a battle

| Trainer | Phone ID | Map (key) | Object at | Asks to battle when calling | Guaranteed if you call them |
|---|---|---|---|---|---|
| Youngster Joey | 15 | Route 30 (26, 1) | (2, 28) | 2 of 3 calls | Monday, day |
| Bug Catcher Wade | 16 | Route 31 (26, 2) | (21, 13) | **never before Goldenrod** (only berries, P5 each) | — (Tuesday night is berries) |
| Schoolboy Alan | 24 | Route 36 (10, 3) | (31, 14) | 1 of 3 calls (also a Fire Stone) | Wednesday, day |
| Picnicker Erin | 36 | Route 46 (5, 9) | (2, 13) | 2 of 3 calls | Saturday, night |

Wade's call script (`engine/phone/scripts/wade.asm`) only offers a battle once
`ENGINE_FLYPOINT_GOLDENROD` is set, so before Falkner he never becomes ready. He stays in the table
for later.

Phone IDs are `PHONE_*` from `constants/phone_constants.asm`; map keys are (group, number) from
`constants/map_constants.asm`; object coordinates are the `object_event`s in `maps/*.asm`, which is
what `GbMap.objects` returns.

### The "ready" flags (`data/events/engine_flags.asm`)

A call that asks for a battle sets an engine flag in `wDailyRematchFlags` (4 bytes, bit *n* is
byte *n* // 8, bit *n* % 8):

| Trainer | Bit |
|---|---|
| Joey | 6 |
| Wade | 7 |
| Alan | 14 |
| Erin | 23 |

- The flags are **cleared at midnight** (`engine/overworld/time.asm`, the daily reset clears
  `wDailyRematchFlags` and `wDailyPhoneItemFlags`). A rematch has to be fought on the day it was offered.
- Fighting the rematch clears the flag. Another call later the same day can set it again.
- Talking to a trainer whose flag is set starts the rematch straight away
  (`.Script: checkflag ENGINE_<NAME>_READY_FOR_REMATCH` comes before anything else).
  Alan's Fire Stone and Wade's berries are given when the flag is *not* set and their item flag is.

### What a rematch pays before Falkner

The rematch tier only goes up after Goldenrod, Olivine, Mahogany or the Elite Four (the `.Fight1`+
checks in `maps/Route30.asm`, `Route31.asm`, `Route36.asm`, `Route46.asm`), so before Falkner
every rematch is the trainer's first team again. Prize money is
`4 × class base × level of the last Pokémon` (`ComputeTrainerReward` in
`engine/battle/read_trainer_party.asm`, added four times in `engine/battle/core.asm`):

| Trainer | Team | Prize | To you (Mom keeps 25 %) |
|---|---|---|---|
| Alan | Tangela 16 | P512 | P384 |
| Erin | Ponyta 16, Ponyta 16 | P320 | P240 |
| Joey | Rattata 4 | P64 | P48 |
| Wade (after Goldenrod) | Caterpie 2, Caterpie 2, Weedle 3, Caterpie 2 | P32 | P24 |

A full round with Alan, Erin and Joey is P672 in the wallet, about 3 Poké Balls (P200 each).
Losing a trainer battle blacks out: half of the wallet is lost and the player is sent to the last
Pokémon Center.

### Marts (`data/items/marts.asm`, `engine/items/mart.asm`, `engine/items/buy_sell_toss.asm`)

- Before Falkner, only Poké Balls are sold (Cherrygrove Mart after the Pokédex, Violet Mart).
  Great Balls come later.
- The clerk is the first object of the Mart, at (1, 3), facing right across the counter.
- Talking to the clerk: `Welcome! How may I help you?` → `BUY / SELL / QUIT` → item list (`CANCEL` at
  the end) → `How many?` → YES/NO price confirmation → `Here you are. Thank you!` →
  `Can I do anything else for you?` (back to the menu) → QUIT → `Please come again!`.
- `How many?`: **Up +1, Down −1, Left −10, Right +10**, up to 99 (`MAX_ITEM_STACK`). The number is in
  `wItemQuantityChange`. Buying more than the money allows gives `You don't have enough money.`;
  a full stack gives `You can't carry any more items.`

---

## 2. Settings

A new config file `rematch.yml` (schema `Rematch` in `modules/config/schemas_v1.py`, added to
`CONFIG_ATTRS` in `modules/config/__init__.py`, template in `modules/config/templates/rematch.yml`,
page `wiki/pages/Configuration - Rematch Round.md`):

```yaml
# Rematch round (Pokémon Crystal): while hunting, leave the spot to fight phone rematches and buy
# Poké Balls, then come back. Needs `gen2_time_of_day: real` in clock.yml (a stopped clock means
# no phone calls).
enable: false

# Leave the hunt to buy balls when fewer Poké Balls than this are left (and the money buys at least one).
poke_balls_minimum: 10
# On every round, buy Poké Balls up to this many (as far as the money goes). At most 99.
poke_balls_target: 50
```

Dashboard: a **Rematch round** card on the Settings page (`modules/web/static/dashboard-settings.html`)
with the on/off switch and the two numbers, wired up through a new `"rematch"` entry in
`SETTING_GROUPS` in `modules/web/control.py`, like the Time of day card. The card says that it
needs **Real time** in the Time of day card, and shows a warning when the clock setting is not
`real` while the round is on.

Mom is not a setting: the bot does not talk to her, deposit or withdraw. Her calls after trainer
battles are just confirmed.

---

## 3. What the bot does

### When to leave the spot

Checked between steps of the hunt (in the `stop_condition` of `walk_back_and_forth()`), only when
`enable` is on. A *pending visit* is a registered trainer (in `wPhoneList`) whose bit in
`wDailyRematchFlags` is set, or Alan with his Fire Stone waiting (bit 4 of `wDailyPhoneItemFlags`).
The bot leaves when:

- **two visits are pending**; or
- **one visit is pending and it is 22:00 or later** on the game clock (offers are cleared at
  midnight, so the last one of the day is not lost); or
- **balls are low:** fewer Poké Balls than `poke_balls_minimum` and the wallet holds at least P200.

Whatever started the round, every pending visit is done on it.

### The round

1. **Remember the spot:** map, coordinates and facing direction (`get_current_position()`,
   `get_facing_direction()`).
2. **For each ready trainer**, closest first (path length from `find_path`):
   1. **Ready to battle?** Same check as Training: `lead_needs_healing()` (fainted, below
      `hp_threshold`, or no usable attacking move). If so, `heal_in_pokemon_center()` first.
   2. **Walk to the trainer:** `navigate_to()` to any walkable tile next to the trainer's object,
      then `face_direction()` towards it.
   3. **Talk:** press A. If no battle starts within ~5 seconds (the flag was cleared at midnight,
      or the number isn't registered after all), confirm the text and skip the trainer.
   4. **Fight:** the battle listener fights it with `fight_wild_battle()` (the existing trainer
      battle path, because the mode reports `fights_trainer_battles` as true during the round).
   5. **After the battle:** confirm texts (`Sent some to Mom!`, Mom's call when she buys something).
      If the battle was lost (black-out), stop the round, heal, and don't try that trainer again
      today (message on the console and dashboard). Otherwise go on with the next trainer.
   6. **Alan's Fire Stone:** a ready rematch comes first when talking to him, so if his Fire Stone
      flag is still set after the battle (or he only had the stone), talk to him again to get it.
      If the bag has no room (`.BagFull`), say so and leave it. Wade's berries are ignored.
3. **Buy balls** if there are fewer than `poke_balls_target` and the wallet holds at least P200:
   walk to the closest Mart, talk to the clerk, BUY, pick POKé BALL, set
   `min(poke_balls_target − have, money // 200, 99 − have)` with Up/Down/Left/Right while reading
   `wItemQuantityChange`, confirm YES, QUIT.
4. **Heal check again** (`lead_needs_healing()`), so the hunt goes on with a party that can fight
   off whatever needs fighting on the way.
5. **Walk back** to the remembered spot with `navigate_to_location()`, face the remembered
   direction, and go on hunting.

Wild battles on the way are handled as during the hunt (run away; shinies and filter matches are
caught). A trainer who sees the player on the way (an unbeaten one) is fought too.

### What it refuses or warns about at the start

- `enable` is on but the clock is stopped: console and dashboard warning (`no phone calls while the
  game clock is stopped; set Time of day to Real time`). The round still buys balls.
- The hunting spot is on a map without phone service (Dark Cave, the Ruins chambers): warning that no
  calls can come in there. Ball buying still works.
- None of Joey, Wade, Alan or Erin is in the phone list: warning (register them by beating them and
  saying YES when they ask for your number). Ball buying still works.
- No Pokémon Center or Mart can be reached on foot from the spot: the round is switched off for
  this run, with a message (`assert_pokemon_center_is_reachable()` and the same for a Mart).

---

## 4. Code changes

### 4.1 Prerequisite: Spin must get through phone calls (`modules/modes/gen2/spin.py`)

`Gen2SpinMode._wait_until_player_can_move()` only waits while `wScriptRunning` is set; it never
presses a button. A phone call is a script with text boxes that wait for a button, so with a number
registered, Spin most likely stops for good at the first call. Fishing, Headbutt and Rock Smash mash
A while a script runs, so they get through calls already.

Use `_navigation.wait_until_player_can_move()` (which presses B on text prompts) in Spin's wait.
Watch for one thing: B must never close something it shouldn't, so it is only pressed when a text
prompt is visible, as `wait_until_player_can_move()` already does.

**Done when:** Spin keeps hunting through a phone call (tried on the ROM with Joey registered).

### 4.2 Reading the game (`modules/modes/gen2/_rematch.py`, new)

- `REMATCH_TRAINERS`: the table from section 1 (name, phone ID, flag bit, map key, object
  coordinates, prize), as data so more trainers can be added once the bot goes past Falkner.
- `get_phone_list() -> list[int]`: `wPhoneList` (10 bytes, 0 = empty).
- `get_ready_trainers() -> list[RematchTrainer]`: registered and flag set.
- `alan_has_fire_stone() -> bool`: bit 4 of `wDailyPhoneItemFlags`.
- The game time for the 22:00 rule: `clock_gen2.get_game_time()`.
- `get_money() -> int`: `wMoney` (3 bytes, big-endian), as `gb_info.py` reads it.
- `count_poke_balls() -> int`: from `_catch.get_balls()` (item 0x05).
- `map_has_phone_service(map_key) -> bool`: the upper nibble of the map header's phone/palette byte
  (`modules/map_gen2.py` already reads the header).
- `should_start_round(settings) -> bool` and `balls_to_buy(have, money, target) -> int`: pure
  functions, so they can be tested without a ROM.

### 4.3 The round (`modules/modes/gen2/_rematch.py`)

`rematch_round(settings) -> Generator`, built from what already exists:
`navigate_to()` / `navigate_to_location()` / `face_direction()` (`_navigation.py`),
`heal_in_pokemon_center()` (`_pokecenter.py`), `lead_needs_healing()` (`training.py`, move it to
`_party.py` so Spin can use it without importing Training), `fight_wild_battle()` (`_battle.py`).

A shared helper `talk_to_object(map_key, object_xy)` in `_navigation.py` (walk to a free neighbour
tile, face the object, press A), which `start_the_game.py`'s `_talk_to()` can then use too.

### 4.4 Buying (`modules/modes/gen2/_mart.py`, new)

- `find_mart_destination(node)`: a map whose name ends in `Mart` (CherrygroveMart, VioletMart, …),
  standing on the counter tile in front of the clerk (the first object; the tile to its right across
  the counter, found like `get_nurse_counter_tile()` finds the nurse's).
- `buy_items(item_name, quantity) -> Generator[None, None, int]`: the dialogue from section 1,
  driven by screen text (`select_menu_entry("BUY")`, `select_menu_entry("POKé BALL")`, …) and
  `wItemQuantityChange`; returns how many were bought (checked against the ball count afterwards).

### 4.5 Fighting trainers only during the round

The battle listener fights trainer battles when the mode's `fights_trainer_battles` is true
(`_listeners.bot_mode_fights_trainers`). Spin gets a property that is true only while the round is
running, so a trainer battle at any other time still switches to Manual mode as now.

The listener only reports wild battles to the mode (`on_battle_ended`). Add a way for the round to
learn how a trainer battle ended (win or black-out), e.g. `on_trainer_battle_ended(outcome)` on
`BotMode`, called where the listener prints `Won/Lost the trainer battle`.

### 4.6 Hooking it into the hunting modes

- **Spin** (first): `stop_condition` also returns true when `should_start_round()`; the main loop runs
  `rematch_round()` and then walks back, as it already does after a PC box change.
- **Training:** same hook (it already heals and walks back).
- **Fishing, Headbutt** (second step): remember the facing direction, run the round between
  attempts, walk back and face the water or tree again.
- Not for Soft Resets and Rock Smash (no walking hunt) or Start the Game.

### 4.7 Settings, dashboard, docs

- `Rematch` schema with `enable: bool = False`, `poke_balls_minimum: int (0–99) = 10`,
  `poke_balls_target: int (1–99) = 50`, and a check that the minimum is not above the target.
- `control.py` `SETTING_GROUPS["rematch"]` and the Settings card (section 2).
- Wiki: `Bot Modes.md` (what Spin and Training do with the round on), the new configuration page,
  and a line in `Configuration - Clock.md` that a fixed time of day stops phone calls.
- `todo.md`: the entry for this plan.

### 4.8 Tests (no ROM)

- Flag decoding: bits 6, 7, 14, 23 of a 4-byte `wDailyRematchFlags`, and the phone list filter.
- `should_start_round()`: off; on and nobody ready; ready but not registered; one ready before and
  after 22:00; two ready; the Fire Stone counting as a visit; balls below minimum with and without P200.
- `balls_to_buy()`: limited by target, by money and by the 99 stack.
- `Rematch` schema: defaults, limits, minimum above target refused.
- `control.py`: the rematch group can be read and saved (as `tests/test_control.py` does for clock).
- Battle listener: a trainer battle is fought while the round runs and switches to Manual otherwise
  (as `tests/test_start_the_game.py` tests trainer battles).

---

## 5. Order of work

1. Spin through phone calls (4.1), on its own: it is a bug fix whether or not the round is built.
2. Reading the game and the pure decision functions with tests (4.2, 4.8).
3. Settings schema, template, control helper and Settings card (4.7).
4. Talking to trainers and fighting during the round (4.3, 4.5), Spin hook (4.6).
5. Buying at the Mart (4.4).
6. Training, then Fishing and Headbutt hooks.
7. Wiki pages.

## 6. To check on the ROM

- Spin actually stops at a phone call today (4.1).
- Route 46's trainers (Erin) and Route 36's Alan can be walked to from the Violet / Route 29 side
  before Falkner (the pathfinder treats NPCs as walkable until it bumps into one).
- Which tile in front of the Mart clerk the player talks from, and that `POKé BALL` is found by
  `find_text_on_screen` in the buy list.
- That talking to a ready trainer goes straight into the battle with only the rematch text before it.
- How often calls really come while Spin runs (most of the time is spent in battles, where the
  overworld check does not run, but the game clock keeps going).

## 7. Decisions

- **Who to fight:** everyone in the table who is ready, Joey included (P48 is still money). No
  per-trainer list in `rematch.yml`.
- **When to leave:** when two visits are pending, or one from 22:00 on the game clock, or when balls
  are low (section 3). The 22:00 limit is a constant in `_rematch.py`, not a setting.
- **Gifts:** Alan's Fire Stone is picked up (sells for P1,050, or evolves Growlithe) and counts as a
  pending visit. Wade's berries (P5) are ignored.

## 8. Status

Everything in sections 4.1 to 4.8 is written, with tests that need no ROM
(`tests/test_rematch_round.py`). Section 6 has been checked on a pret-built Crystal ROM with a
late-game save (phone numbers and flags written to memory, calls forced by setting
`wReceiveCallDelay_MinsRemaining` to 0): Spin, Fishing, Training and Headbutt each ran a round
(Joey, Alan with his Fire Stone, shopping in Cherrygrove) and kept hunting through dozens of calls.

What the ROM run turned up, and how it was fixed:

- Phone calls run with `wScriptRunning` at 0 and only `wScriptMode` set, so Spin and Fishing did not
  notice them (4.1 was not enough). `is_script_running()` checks both now, `is_phone_call_active()`
  tells a call apart from the player's own scripts, and `wait_until_overworld_control()` confirms a
  call's lines with B while the text box is open (they never show a "▼").
- Fishing confirmed its texts with A, which could land on the water just after the script ended and,
  with a Surf user in the party, answer 'Want to SURF?' with YES. It uses B now.
- A single A press can go unnoticed in the overworld, so talking to a trainer or the clerk missed now
  and then (a missed second talk to Alan looked like a full bag). `start_talking()` presses A until a
  script starts.
- The Mart's item list only shows CANCEL once scrolled to its end, so it is recognised by the money
  box and its active cursor instead. 'How many?' is typed out while that cursor is still active, so
  the loop waits for it after choosing Poké Balls. 'Please come again!' has no "▼" and is closed
  with B; a purchase takes about 700 frames.
- The battle move list is drawn before it reads the joypad: A on a move that already had the cursor
  was lost, and the battle looped. `_select_move()` presses A again while the list stays open.
- A ledge jump reports the tile in between, which `_take_step()` took for walking somewhere else;
  every jump counted as a failed step, and long walks gave up. Also `find_path()` stopped at 40 maps,
  too few for Route 36 back to Route 30 (196 steps); it allows 120 now.
- Erin can't be reached before Falkner: Route 46 is only reached through Dark Cave, and two rocks
  that need Rock Smash block it. Rocks and boulders (`GEN2_OBSTACLE_SPRITES`) are walls for the
  pathfinder now, so she is skipped without walking into the cave.
- Alan can't be reached before Falkner either: he stands west of Sudowoodo on Route 36, which only
  goes away with the SquirtBottle (Goldenrod). The late-game save above had Sudowoodo gone already.
  Sudowoodo (`SPRITE_WEIRD_TREE`) and the big Snorlax are walls for the pathfinder while their
  object's event flag is clear (`GbMap.blocking_pokemon`). So before Falkner only Joey can be
  visited, and with one trainer the round goes from 22:00 on, P64 a day at most.

Where the code differs from the plan above:

- The hunting modes get the round through a mixin, `UsesRematchRound` in `_rematch.py`. It holds
  the `RematchRound`, makes `fights_trainer_battles` true only while a round runs, and passes
  `on_trainer_battle_ended()` (a new `BotMode` method, a no-op by default) on to the round.
  `run_rematch_round()` runs the round and walks back (and faces the water or tree again).
- Training runs the round from its own loop, which already walks back to the spot.
- Which visit is closest is decided by path length (`path_length_to()` in `_navigation.py`).
  A trainer who can't be reached on foot is skipped for the day.
- A visit that doesn't clear the trainer's flag (the talk didn't start the rematch) is skipped for
  the day too, so a round can't loop on it.
- Ball counts: `poke_balls_minimum` and `poke_balls_target` count every kind of ball; the 99 limit
  counts Poké Balls only (they share a bag slot).
- `tests/test_gen2_game_data.py` allows `wDailyRematchFlags` and `wDailyPhoneItemFlags` to be
  missing from Gold and Silver, as the round is Crystal-only.
