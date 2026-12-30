🏠 [Wiki Home](../Readme.md)

# 🔎 Bot Modes

Pick a mode from the mode menu below the game screen, or start with `--bot-mode "<name>"`. The modes can only be
picked once a save is loaded.

| Mode            | Crystal, Gold, Silver | Yellow, Red, Blue |
|-----------------|:---------------------:|:-----------------:|
| Manual          | ✅ | ✅ |
| Spin            | ✅ | ✅ |
| Training        | ✅ | ✅ |
| Soft Resets     | ✅ | ✅ |
| Catch and Check Stats | ❌ | ✅ |
| Mew Glitch | ❌ | ✅ |
| Fishing         | ✅ | ✅ |
| Headbutt        | ✅ | ❌ (no Headbutt trees in Gen 1) |
| Rock Smash      | ✅ | ❌ (no Rock Smash in Gen 1) |
| Breeding | ✅ | ❌ |
| Safari Zone | ❌ | ✅ |
| Bug-Catching Contest | ✅ | ❌ |
| Celebi          | Crystal 1.0 and 1.1 (English) | ❌ |
| Money Maker     | Crystal only | ❌ |
| Start the Game  | Crystal only | ❌ |

## What every mode does

- **Wild battles:** the bot reads the wild Pokémon's DVs when the battle starts and logs the encounter. A
  non-shiny is run from (Training fights it instead). RUN is chosen until the bot gets away, so lead with a
  Pokémon that is faster than the wild Pokémon. If the lead faints on the way, `faint_action` in `battle.yml`
  decides. When the game insists on another Pokémon, the bot sends out any other one that has not fainted and runs
  again. A trapped Pokémon (Wrap, Mean Look) attacks until it can leave, but never a shiny one.
- **Getting stuck:** if a battle or a wait shows nothing new for a minute of game time, the bot switches to Manual
  mode and says what it was doing and what is on the screen. It never resets the game or leaves a battle for that.
- **Shinies and custom filter matches:** the bot makes a save state, writes a `.pk2` file (`.pk1` in Gen 1, see
  [logging](Console,%20Logging%20and%20Image%20Config.md)), then catches it: it throws the best Poké Ball in the
  bag (never a Master Ball) until the Pokémon is caught, answers NO to the nickname question, sends out the next
  Pokémon if the one in battle faints, and goes on hunting. It switches to Manual mode if it runs out of balls or
  the Pokémon gets away. With `auto_catch: false` in [`battle.yml`](Configuration%20-%20Overview.md) (or **Stop**
  on the dashboard's Settings page) it switches to Manual mode right away, and you catch it yourself. Soft
  Resets and Rock Smash always switch to Manual mode, since the next reset would lose the Pokémon. Celebi also
  switches to Manual mode after the catch.
- **Weakening before catching** is on by default. The bot tries False Swipe up to twice in Gen 2 and
  non-damaging sleep moves up to three times. Gen 1 can also use paralysis. It throws immediately against
  roamers, opponents with escape or recoil moves, or when the lead is below `hp_threshold`. A Level Ball
  ignores HP. Set `weaken_before_catching: false` to always throw immediately. With `switch_to_weaken: true`
  the bot may switch once to use these moves, giving the opponent a free turn.
- **Roamers** use the same catch and block settings. English Crystal revisions 0 and 1 support roaming
  Raikou and Entei. English Gold and Silver revision 0 also support roaming Suicune. The rule only applies
  to a roaming battle, so the scripted Suicune at Tin Tower is excluded. With auto-catch on, the bot throws
  a ball on the first turn. If an ordinary roamer flees, the bot logs the escape and continues hunting.
  Shiny encounters keep their usual priority and stop in Manual on escape.
- **Trainer battles** pause in Manual by default. With `trainer_battles: fight` in `battle.yml`, Spin,
  Training, Fishing and Headbutt fight trainers they meet. The bot estimates damage, uses healing items
  below `hp_threshold`, and switches for stronger matchups. A loss costs money. After a loss the bot
  heals and tries to walk back. Start the Game, Money Maker, the Mew Glitch setup and active rematch rounds
  always fight.
  `trainer_healing_items` decides when items from the bag are used: `except_rematches` (default) saves them
  during rematch rounds, `always` uses them there too, and `never` keeps them in every trainer battle.
- **After a catch**, if `save_after_catching` is on and the save cannot be confirmed, the bot pauses in Manual
  and tries to create a `CatchRecovery` state. Save manually before continuing. If the state also failed,
  keep the emulator open.
- **Storage space** matters when both the party and the active box are full. Spin, Training, Fishing and
  Headbutt walk to a Pokémon Center PC, switch to the first box with room and return to the hunting spot.
  Fishing and Headbutt face the water or tree again. Safari Zone and Bug-Catching Contest change the box
  before a visit or contest. Changing boxes saves the game at the PC. If all boxes
  are full or the bot cannot plan a round trip on foot, it stops before leaving.
- **Soft Resets and Rock Smash** stop by default if the save has no room. Set
  `switch_box_before_resets: true` in `battle.yml` to allow one PC trip before hunting. The bot keeps a
  `_before-box-change.sav` backup in the profile's `saves` folder, returns to the target, saves again and
  checks the position and direction after reloading. If the trip is interrupted, check the save in Manual
  before restarting. In Gen 1, start while facing the target so the bot knows which way to turn after loading.

## 🔧 Manual

The bot doesn't press anything. You play, and the bot still logs wild encounters and counts them in the stats.

Press `Tab` to switch between Manual and the last mode you used.

## 🔄 Spin

**Setup:** stand in tall grass or in a cave, with at least one Pokémon in the party.

Gen 1 and Gen 2 only roll for a wild encounter after the player completes a step onto an encounter tile, so turning
on the spot (as in the Gen 3 bot) does nothing. This mode walks back and forth between two neighbouring
encounter tiles by default.

In Gen 2, set `encounter_method` in `battle.yml` or under Battle in Settings. The default is `spin`.
Choose `sweet_scent` to use the field move every time. Stand on a tile with wild encounters and
bring a conscious Pokémon that knows Sweet Scent. Field use costs no PP. With `fastest`, the bot uses
the move when available below a rate of 25/256 or when there is no adjacent encounter tile.
At Sprout Tower 2F the move averaged 361 frames per encounter versus 1,065 walking. At Silver
Cave Outside the means were close. Gen 1 always walks with `fastest`.

The bot goes to the closest Pokémon Center and comes back when the lead has fainted, drops below `hp_threshold`, has a
status problem or runs out of PP for its attacks. If there is no way there and back on foot, it goes on for as long as
another Pokémon is fit, and then stops in Manual mode. After a lost battle it walks back to the spot.

## 🏋️ Training

**Setup:** stand in tall grass or in a cave from which a Pokémon Center can be reached on foot, with the Pokémon
you want to train first in the party. Then start the mode.

By default, Training fights with the lead. Choose **Lowest eligible level** in Settings or set
`training_strategy: lowest_level` in `battle.yml` to switch once at the beginning of each ordinary wild fight.
Ties follow party order. Eggs, fainted Pokémon, teammates below the HP threshold and those with no allowed
attacking move with PP are skipped. Switching uses a turn. The party order stays unchanged.

Each turn the bot picks the attacking move that should do the most
damage, from its power, accuracy, same-type bonus and type effectiveness (Gen 1's own move types and type chart
are used in Gen 1).

When the lead needs healing (or, with `lowest_level`, no teammate is eligible), the bot walks to the closest Pokémon Center (around grass where it can), lets the nurse heal the party and
walks back to the spot where the mode was started. If the party blacks out, it walks back from wherever the game
puts the player.

Shinies, verified roamers and custom filter matches still use the catch settings. Choose a path to the
Pokémon Center away from trainers. By default, trainer battles outside a rematch round pause in Manual.

These [`battle.yml`](Configuration%20-%20Overview.md) settings apply:

| Setting                     | Default | What it does in Training                                                                 |
|-----------------------------|---------|------------------------------------------------------------------------------------------|
| `hp_threshold` | `20` | With `lead`, walk to the Pokémon Center when the lead's HP drops below this percentage. With `lowest_level`, the least HP a teammate needs to be trained. |
| `training_strategy` | `lead` | Train the lead or choose `lowest_level` at the start of a wild fight. |
| `switch_strategy` | `first_available` | When a replacement is needed, use the first available teammate or `lowest_level`. |
| `new_move`                  | `stop`  | A Pokémon wants to learn a fifth move: `stop` (Manual mode), `cancel` (don't learn it), `learn_best` (replace the weakest move if the new one hits harder). |
| `stop_evolution`            | `true`  | Cancel evolutions (by pressing B) or let them happen.                                    |
| `faint_action`              | `flee`  | The Pokémon in battle fainted: `flee`, `rotate` (send out the next Pokémon that can fight) or `stop`. |
| `lead_cannot_battle_action` | `flee`  | The Pokémon in battle has no usable attacking move left: `flee`, `rotate` or `stop`.     |
| `banned_moves`              |         | Moves the bot never picks (two-turn moves, self-destructing moves, ...).                 |

**Walking:** the route is worked out from the game's own map data (map connections, doors, ledges), so this works
on any route next to a Pokémon Center without a list of maps. NPCs that are in the way are walked around.

## 🔁 Soft Resets

**Setup:** save the game right in front of the Pokémon or the person giving it away, facing them, so that
pressing A leads to the Pokémon. Then start the mode.

Each round, the bot resets the game, loads the save, and presses A until a battle starts or a Pokémon joins the
party (or the PC box, if the party is full). It checks the Pokémon and resets again if it isn't shiny.

A gift Pokémon only shows that it is shiny on its stats screen, so in Gen 2 the bot does what a player would
before resetting: it declines the nickname, lets the person finish talking, and opens START → POKéMON → the new
Pokémon → STATS for a moment. Whether it is shiny is still read from its DVs in memory. Eggs, gifts sent to the PC
and Gen 1 (which has no shinies on screen) are checked in memory right away. Start the Game does the same with the
starter when `shiny_starter` is on.

| Game       | Gifts                                    | Stationary Pokémon                                     |
|------------|------------------------------------------|--------------------------------------------------------|
| Crystal    | Starters, Odd Egg, Eevee, ...            | Sudowoodo, Lapras, Snorlax, Suicune, Ho-Oh, Lugia, ... |
| Gold / Silver | Starters, Togepi Egg, Eevee, ...      | Sudowoodo, Lapras, Snorlax, Ho-Oh, Lugia, ...          |
| Yellow     | Pikachu, Bulbasaur, Charmander, Squirtle | Articuno, Zapdos, Moltres, Mewtwo, Snorlax, ...        |
| Red / Blue | Starters                                 | Articuno, Zapdos, Moltres, Mewtwo, Snorlax, ...        |

**Varied resets.** The Gen 2 random number generator has only two bytes of state and is mixed with a hardware
counter, so plain resets with the same timing give the same few hundred DV spreads over and over. After each reset
the bot waits a random 1 to 6 seconds on the title screen, then a random 0 to 255 frames in the overworld, and then
waits until the RNG is in a state that no earlier reset has used. The used states are kept in the profile's
`soft_reset_frames.bin`. Once almost all 65,536 states have been used, the list starts over.

**Gen 1:** Gen 1 turns the player to face down after loading a save. The bot remembers which way the player faced
when the mode started and turns back that way after each reset. Gen 1 gifts take longer to reach (the Yellow
starter takes about 50 seconds), so the bot waits longer there before it gives up.

**Disk space:** the game writes the save file on every reset, and the bot keeps a copy of each in the profile's
`saves/` folder. Only the 25 newest copies are kept.

## ✅ Catch and Check Stats (Gen 1)

For the Gen 1 legendaries that Gen 2 doesn't have (Articuno, Zapdos, Moltres, Mewtwo), hunted the way a player
would to trade a shiny to Gen 2. Gen 1 has no shinies, but a Pokémon keeps its DVs when it goes through the Time
Capsule, and Gen 2 decides shininess from the DVs alone. A player can't see the DVs, only the stats, so this mode
works them out from the stats screen.

**Setup:** save the game right in front of the Pokémon, facing it, with a free party slot and a ball in the bag
(a Master Ball is best: a reset gives it back every time).

Each round, the bot resets the game, presses A until the battle starts and throws balls until the Pokémon is caught:
the Master Ball if there is one, else the best ball. If the lead faints, the balls run out or 100 balls miss, it
resets. Stat changes in the battle (Amnesia, Agility, paralysis) don't matter: when a ball catches the Pokémon, the
game recalculates its stats from its DVs before it joins the party (`ItemUseBall` in pokered). Once caught, the bot
opens START → POKéMON → the new Pokémon → STATS, shows both pages, and works out the DVs from HP, Attack, Defense,
Speed and Special with the stat formula. For a freshly caught Pokémon that is exact from level 50 on.

If the DVs would be shiny in Gen 2 (Defense, Speed and Special 10; Attack 2, 3, 6, 7, 10, 11, 14 or 15), the bot
saves the game, makes a save state and switches to Manual, ready for the
[trade to Gen 2](Time%20Capsule.md). Otherwise it resets. The stats are
read from the party data, which is what the screen shows; the DVs the game keeps are only used to check the result.
If the two disagree, the bot stops rather than risk resetting a shiny.

Resets are varied like in Soft Resets.

## Mew Glitch (Gen 1)

Start in Cerulean City or on Route 24 in Red, Blue or Yellow. Leave the Cooltrainer west of Nugget Bridge and the
Route 25 Youngster with the level 17 Slowpoke unbeaten. The mode checks both trainers before walking.

- Heal at the Cerulean City Pokémon Center so Teleport takes you back there. Bring a conscious Pokémon that knows Teleport.
- Bring a team that can beat the trainers along the way. The bot avoids Psychic and Aurora Beam because they can change
  the values that determine which Pokémon appears and at what level.
- Bring plenty of balls other than Master Balls and make room in the party or the active PC box.

The hunt works like on a real Game Boy: the bot only uses the game's own save and never loads an emulator save state.

1. The bot beats the other trainers on the way, heals the party in Cerulean City if needed and stands one tile outside the
   Cooltrainer's view. There it **saves in the game. This overwrites your existing in-game save.**
2. It resets and continues from that save, steps into the Cooltrainer's view, opens START on that step and uses Teleport.
3. It walks back across Nugget Bridge, beats the Youngster and checks that Slowpoke left the values for a level 7 Mew.
4. Returning to Route 24 opens START automatically. Closing the menu starts the battle with Mew.
5. If the Mew is not shiny, the bot logs it and starts again at step 2. A reset loses the glitch, so the setup has to be
   repeated every time. One attempt takes about two minutes at normal speed.

A lost battle or a failed setup also starts again from the save. After five failures in a row the bot switches to Manual.
If the bot is stopped during an attempt, select **Mew Glitch** again: it continues from the same save. It only resets if
the trainer and all Pokémon in the party and the active box match that save, so an unsaved Pokémon is not lost.
A Pokémon that would learn a fifth move in the Slowpoke battle pauses every attempt unless `new_move` is set to `cancel`
or `learn_best`.

Gen 1 has no shiny animation. Once Mew's DVs qualify as shiny in Gen 2, the bot follows the normal catch settings.
Custom catch filters don't apply to this hunt.
If `auto_catch` is off or Mew is on your catch block list, the bot switches to Manual. After a successful catch,
`save_after_catching` determines whether the bot writes an in-game save.

## 🎣 Fishing

**Setup:** stand facing water, with at least one Pokémon in the party and a rod in the bag.

- **Gen 2:** the bot uses the rod registered to Select. If none is registered, it registers the best rod you own.
- **Gen 1:** items can't be registered, so the bot moves the best rod to the top of the bag and casts it through
  the START menu each time.

Wild Pokémon are handled like in Spin.

## 🌳 Headbutt (Gen 2)

**Setup:** stand facing a tree that can be headbutted. A Pokémon in the party must know Headbutt.

The bot headbutts the tree over and over. Whether a tree drops Pokémon at all (10%, 50% or 80% of the time) depends
on the tree and your Trainer ID, so try another tree if nothing falls out. The bot stops after 100 headbutts in a row without a Pokémon.

## 🪨 Rock Smash (Gen 2)

**Setup:** save the game facing a breakable rock on a map with Rock Smash encounters: Cianwood City, Route 40, the
Violet City entrance of Dark Cave, or Slowpoke Well B1F.

Each round, the bot smashes the rock (a battle follows 40% of the time) and then soft resets to get the rock back,
with the same RNG handling as Soft Resets. It stops if no Pokémon appears after 30 rocks in a row.

## Breeding (Gen 2)

Leave one parent at the Day-Care. In Crystal, collect the Odd Egg first. Save facing the other
attendant with no eggs in your party and another healthy teammate. In `breeding.yml`, choose
`second_parent` by its party slot (1 to 6). The deposit frees a slot for the egg.

The default `method: check_at_drop_off` reloads the save between rolls. The bot saves a shiny roll
before collecting it, then verifies the hatch and saves again. With `method: hatch_all`, the bot
keeps both parents at the Day-Care, hatches every egg and deposits ordinary hatchlings at the PC.
Leave a clear path to Goldenrod and space in the PC. Stop in Manual to withdraw your parents.

At the start, the console shows the odds for this pair, which depend on the parents' DVs. If the pair
can't produce a shiny egg, the mode stops and suggests a shiny Ditto. The hunt is for shiny eggs only, so
custom catch filters don't apply. It ends in Manual once a shiny has hatched. The bot also makes a
**ShinyEgg** and a **ShinyHatch** save state on the way.

## Safari Zone (Gen 1)

Start in Fuchsia City or just inside the Safari gate. Set `area` in `safari.yml` to
`center`, `east`, `north` or `west`. The bot reads the encounter table from your game,
walks between adjacent grass tiles and pays ¥500 for each visit. It leaves early below
`minimum_balls` (10 by default) and stops before spending below `keep_money` (¥5,000 by default).

**About four out of five rare shinies can escape.** You cannot weaken them here. The bot throws
only Safari Balls at matches, runs from other encounters, and keeps hunting after an escape.
The game limits steps, so keep an eye on the cost of repeated visits.

## Bug-Catching Contest (Gen 2)

Start beside the officer at either National Park gate. At Route 35 stand to his right. At Route 36
enter from the park through the upper door and stand directly below him. Save before entering.
The first Pokémon must be able to battle. Leave a free party or box slot for the catch.

The contest runs once on Tuesdays, Thursdays and Saturdays. It allows 20 Park Balls and 20 minutes.
The `freeze_clock` option in `bug_contest.yml` is off by default. Enabling it advances the emulator
to the next contest day if necessary and holds the clock during the hunt. This can affect daily events.
The existing `clock.yml` setting applies again when the mode ends.

- `shiny` runs from ordinary encounters. Shiny and filter matches follow your auto-catch setting.
- `prize` also uses Park Balls on improvements worth at least 340 points and aims for 360.
  In the last two minutes it accepts any improvement. A shiny takes
  priority over points. The Sun Stone depends on the other contestants' scores.

The bot throws Park Balls without weakening. It ends the contest for a match or a high score,
waits for judging and checks the original team and the new Pokémon's species and DVs. It saves
in-game only after confirming the catch. With no catch it stops without saving or resetting.

## Celebi (Crystal)

The GS Ball event that leads to Celebi only ran in Japan, but the English games still contain it. This mode
switches it on, plays it and hunts a shiny Celebi. It only uses button presses, in-game saves and resets, so
everything also works on a real Game Boy. It needs English Crystal 1.0 or 1.1. The bot checks the version and
refuses others.

**Bring:**

- a Spearow at any level and one more healthy Pokémon. Nobody in the party may hold mail.
- a Pokémon that knows Cut, and the Hive Badge. Fly is optional but saves a lot of walking.
- Poké Balls other than Master Balls (about 20 or more, Celebi is hard to catch), and a free party or box slot.
- box 12, 13 or 14 empty and **never used**. An emptied box still holds an old nickname and doesn't work.

Slowpoke Well has to be cleared, or Kurt won't help. Start where the bot can walk or fly to Goldenrod City.

1. **Backup.** The bot saves in-game and copies the battery save into the profile's `saves` folder (its name contains
   `celebi-glitch`).
2. **Glitch.** At the PC on the upper floor of the Pokémon Center, it gives boxes 1 to 11 and one empty box names that
   the game can be tricked into running as a program. It resets while the PC saves to make a damaged copy of a
   Pokémon, and listing that copy starts the program, which switches on the event. The steps are the same in 1.0 and 1.1.
3. **Event.** It receives the GS Ball, then releases the copy and restores your box names, active box and party
   order. If it can't confirm that the original is still in your party, it releases nothing and stops in Manual.
4. **Kurt.** He needs until the next day. The bot waits for midnight on the game's clock, so `gen2_time_of_day` in
   `clock.yml` has to be `real`. You can stop the bot and start the mode again the next day.
5. **Hunt.** The bot saves in front of the shrine in Ilex Forest, inserts the GS Ball and resets until Celebi is shiny.

You can stop at any point. When started again, the mode reads from the game how far the event is and continues there.

An attempt takes about 45 seconds at normal speed, so expect about 80 per hour. A shiny is 1 in 8,192, which is around
100 hours on average at normal speed. Shinies and custom filter matches follow your normal catch settings, and the
bot switches to Manual after the catch. **The game hands out the GS Ball only once per save.** Celebi is gone once its battle is over and you save.

## Money Maker (Crystal)

Start at the Indigo Plateau Pokémon Center or just outside it. Bring a party that can beat all five
trainers, preferably level 50 or higher. For the return trip you need Surf, Fly, the Fog and Storm Badges,
and a previous visit to Indigo Plateau.

**The Hall of Fame saves the game automatically.** Money Maker makes and verifies a backup of the battery
save in the profile's `saves` folder before it starts. Losing costs half your money. The mode heals at
the Center, stocks up, handles the rival if present, and uses medicine between rooms. After Lance, it
continues the saved game, surfs east from New Bark Town to Route 27 and flies back. You can also start
in a League room, New Bark Town or on Route 27. A restart begins a new session with fresh counters.

Set limits on the dashboard's Settings page or in `money_maker.yml`. The Live page shows runs, wins,
losses, net earnings after shopping and losses, and the net rate per real hour.

| Setting | Default | Effect |
| --- | ---: | --- |
| `target_money` | 0 | Stop at this balance, up to 999,999. |
| `max_runs` | 0 | Stop after this many attempts, including losses. |
| `max_losses_in_a_row` | 3 | Stop after repeated losses. A League win resets the streak. |
| `heal_below_percent` | 50 | Heal below this HP percentage between rooms. |
| `healing_items` | 10 | Number of Hyper Potions to carry. |
| `revives` | 5 | Number of Revives to carry. |
| `keep_money` | 20000 | Minimum balance to keep when shopping. |

A stop limit of 0 disables that limit. During battles, `hp_threshold` and `new_move` in `battle.yml`
still apply. For uninterrupted runs, choose how to handle new moves before starting.

## 🎬 Start the Game (Crystal)

**Use a fresh Crystal profile.** Choose the names and starter in
[`new_game.yml`](../../modules/config/templates/new_game.yml), copied to `profiles/` on first start.
Opening the profile once and stopping on the title screen is fine. Crystal writes some data during
boot and the bot can leave a `current_state.ss1` even before you start a game.

### Can I continue an existing run?

| Where you stopped | What happens on the next launch |
|---|---|
| Before NEW GAME | A blank battery and a recognised pre-game state allow a fresh start. |
| During the introduction | The bot checks the trainer ID and secret ID it recorded when it selected NEW GAME. Starting the introduction yourself can leave a game the bot cannot verify. |
| During the early story | The trainer and save must match the bot's checkpoint. A badge or a map outside the opening route stops the mode. |
| During a starter hunt | The bot looks for a matching saved hunt and uses CONTINUE. A missing CONTINUE stops the run. If a starter was already received, a possible match or an unreadable gift pauses in Manual for inspection. |

Choosing this mode in the dashboard or using `--resume` only sets the launch preference. The same
progress checks apply on the desktop, in the dashboard and in headless mode. If the bot refuses to
start, read its message on the [Play page](Encounter%20Dashboard.md#play-page-dashboardplay).
Continue in Manual to inspect the game, or create a new profile.

If mGBA rejects `current_state.ss1` on startup, the bot keeps a copy in
`backups/unreadable_states/` before shutdown can replace the original. That copy stays out of the
Play page's newest-state list. Keep it in case a compatible version of mGBA can open it.

### Intentionally replacing a game

**Only use this command if you want to start over.** Replace `MyCrystal` with the profile name.

```shell
python pokebot.py MyCrystal --bot-mode "Start the Game" --replace-save
```

Before opening mGBA the launcher copies and verifies the existing `current_save.sav`, `current_state.ss1`
and `start_the_game_*.txt` markers under `profiles/MyCrystal/backups/before_new_game_*/`.
It skips loading the old state. Permission applies to this launch only and cannot be combined with
`--resume`. A Crystal battery of unexpected size also triggers a backup before mGBA can resize it.

To restore a backup, stop the bot, set aside the newer battery, state and markers, then copy the
backed-up files back together. A leftover `current_state.ss1` takes priority over a restored battery.

### What the mode does

The bot plays the start of the game until you can catch Pokémon:

1. Starts a **new game**, picks boy or girl, sets the clock to this computer's time and **names the player**.
   Prof. Oak's and Mom's questions are answered.
2. Walks to Prof. Elm's lab and **picks the starter**. With `shiny_starter: true` it saves in front of the Poké
   Ball first and soft resets until the starter is shiny or matches a
   [custom catch filter](Configuration%20-%20Custom%20Catch%20Filters.md), with the same RNG handling as Soft
   Resets.
3. Walks to Mr. Pokémon's house and **gets the Mystery Egg** (which also heals the party).
4. **Trains the starter** to `starter_level` in the grass on Route 30 just north of Cherrygrove City, healing at
   the Pokémon Center when it's low on HP. The two tiles where the rival waits are avoided until then.
5. Heals and **fights the rival**. Losing is fine, the game goes on either way.
6. Walks back to New Bark Town, **names the rival** when the police officer in Elm's lab asks for the thief's name,
   **brings the egg to Prof. Elm** and gets the Poké Balls from his aide.
7. On Route 29, answers NO when the man there offers the **catching tutorial**.
8. **Beats the first trainers and gets their phone numbers** before any hunting, then buys Poké Balls with the money
   (see [Trainers first](#trainers-first)).
9. Walks to the grass next to Cherrygrove City (`catching_route`: Route 29 or Route 30), **saves** and starts **Spin**
   there with the [rematch round](#-rematch-round-crystal) turned on (or switches to Manual with `then: Manual`).

Wild Pokémon on the way are run from, unless they are shiny or match a custom catch filter: those are caught
with the Poké Balls once there are any (before that, or with `auto_catch: false`, the bot switches to Manual
mode). Phone calls and other texts are confirmed.

**How long it takes:** without the shiny starter, the whole run takes about 120,000 frames (about 33 minutes at
1×), and about 20 minutes more with `trainers_before_hunt: all`. A shiny starter is 1 in 8,192 per reset, and a reset takes about 2,100 frames (35 seconds at 1×), so it takes
thousands of resets on average: start it well ahead of time, or set `shiny_starter: false` for a stream that
should start right away.

| Setting               | Default     | What it does |
|-----------------------|-------------|--------------|
| `player_name`         | `GOLD`      | The player's name. Up to 7 characters: letters, spaces and `- ? ! / . , × ( ) : ; [ ]`. |
| `rival_name`          | `SILVER`    | The rival's name, same rules. |
| `player_gender`       | `boy`       | `boy` or `girl`. |
| `daylight_saving_time`| `false`     | The answer to Mom's question. It doesn't change the clock. |
| `trainer_id`          | empty       | Start with this trainer ID, 0 to 65535 without leading zeros (`777` for 00777). Empty takes the first one that comes. See below. |
| `starter`             | `Cyndaquil` | `Cyndaquil`, `Totodile` or `Chikorita`. |
| `shiny_starter`       | `true`      | Soft reset until the starter is shiny or matches a custom catch filter. |
| `starter_level`       | `7`         | Train the starter to this level before the rival battle. |
| `trainers_before_hunt`| `phone`     | Which trainers to beat before the hunt: `phone`, `all` or `none`. See below. |
| `catching_route`      | `Route 29`  | `Route 29` or `Route 30`, the grass next to Cherrygrove City. |
| `then`                | `Spin`      | `Spin` or `Manual`, once the bot is in the grass. |

**Choosing the trainer ID:** Crystal picks the ID from its random number generator a few frames after NEW GAME is
chosen. With `trainer_id` set, the bot stays in the main menu and tries out which ID a press of A would give, using an
emulator state in memory. The menu reads the buttons on every fourth frame, so it does that once for every four frames.
It presses A for real once it is the right one, so the ID comes from the game itself and nothing in its memory is
changed.

Each round in the menu lasts up to 65,536 frames (18 minutes at 1×) and reaches about 22% of all IDs, measured on
Crystal 1.0. If the ID did not come up, the bot resets and tries again with a timing it has not used in this search.
The search ends in the fifth round on average, after about 75 minutes of game time at 1×. One in twenty takes more than
12 rounds (3½ hours), so run it unthrottled. After 40 rounds, the bot gives up.

The ID decides which trees are good for Headbutt and which numbers win the Lucky Number Show. It has no effect on
shinies. To turn the search off, leave `trainer_id` empty: `false` or `off` is refused.

### Trainers first

| `trainers_before_hunt` | Trainers | Prize money |
|---|---|---|
| `phone` | Joey, Mikey and Don on Route 30, Wade on Route 31. Joey and Wade give their numbers. | ₽208 |
| `all` | Also the seven in Sprout Tower and the two in Violet City's gym. | ₽1,808 |
| `none` | Nobody. The hunt starts with Prof. Elm's five Poké Balls. | – |

Once Mom calls on Route 31 and the bot agrees to her saving money, she keeps a quarter of each prize (her savings buy
the Moon Stone later on). Most of the money for the first Poké Balls is the ₽3,000 you start with, so the bot takes
care not to black out, which costs half of it:

- The starter is trained to three levels above each trainer's strongest Pokémon, and two levels more after each loss.
  After three failed attempts the bot goes on without that trainer.
- It heals when the starter is below half of its HP or has a status problem.
- It buys an Antidote before Wade, whose Weedle can poison the starter.

Afterwards it buys Poké Balls up to `poke_balls_target` in [`rematch.yml`](Configuration%20-%20Rematch%20Round.md),
and turns the rematch round on in the profile's own `rematch.yml` (other profiles keep their setting).

Falkner is not fought, so a Professor Oak Challenge stays possible. Until he is beaten, Joey and Wade are the only
trainers in reach who fight rematches, and they pay just ₽64 and ₽32 each time.

A level-up move never pauses this mode: with `new_move: stop`, it picks moves like `learn_best`.

## 📞 Rematch round (Crystal)

Turn on `enable` in [`rematch.yml`](Configuration%20-%20Rematch%20Round.md) and Spin, Training, Fishing and
Headbutt earn the money for Poké Balls with phone rematches: they call registered trainers on their weekly slot, leave
their spot four times a day (5:45, 11:45, 17:45 and 23:45) to fight those who are waiting, pick berries, pick up
evolution stones, ask beaten trainers for their numbers and buy Poké Balls. Then they go back (flying if a party Pokémon
knows Fly) and carry on. Spin also catches a Pidgey and trains it to the level of your strongest Pokémon.

## 🕐 Time of day

Some Gen 2 Pokémon only appear in the morning, during the day or at night. Set `gen2_time_of_day` in
[`clock.yml`](Configuration%20-%20Clock.md) to fix the game's clock to one time of day, so you can hunt them at any
hour.
