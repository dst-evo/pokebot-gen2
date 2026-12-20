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
| Fishing         | ✅ | ✅ |
| Headbutt        | ✅ | ❌ (no Headbutt trees in Gen 1) |
| Rock Smash      | ✅ | ❌ (no Rock Smash in Gen 1) |
| Start the Game  | Crystal only | ❌ |

## What every mode does

- **Wild battles:** the bot reads the wild Pokémon's DVs when the battle starts and logs the encounter. A
  non-shiny is run from (Training fights it instead). RUN is chosen until the bot gets away, so lead with a
  Pokémon that is faster than the wild Pokémon.
- **Shinies and custom filter matches:** the bot makes a save state, writes a `.pk2` file (`.pk1` in Gen 1, see
  [logging](Console,%20Logging%20and%20Image%20Config.md)), then catches it: it throws the best Poké Ball in the
  bag (never a Master Ball) until the Pokémon is caught, answers NO to the nickname question, sends out the next
  Pokémon if the one in battle faints, and goes on hunting. It switches to Manual mode if it runs out of balls or
  the Pokémon gets away. With `auto_catch: false` in [`battle.yml`](Configuration%20-%20Overview.md) (or **Stop**
  on the dashboard's Settings page) it switches to Manual mode right away, and you catch it yourself. Soft
  Resets and Rock Smash always switch to Manual mode, since the next reset would lose the Pokémon.
- **Trainer battles:** not handled. The bot switches to Manual mode. Only Start the Game fights them (the rival
  battle), with the lead's strongest move.
- **Space:** the bot checks that the party or the current PC box has room after every wild battle, after every
  soft reset, and when Spin or Headbutt starts. If both are full, the game would not let you catch or receive
  anything. Spin and Training then walk to the closest Pokémon Center, switch to the first PC box with space
  (which saves the game, as it always does when you change boxes) and walk back. The other modes stop with a
  message: switch to a box with space yourself.

## 🔧 Manual

The bot doesn't press anything. You play, and the bot still logs wild encounters and counts them in the stats.

Press `Tab` to switch between Manual and the last mode you used.

## 🔄 Spin

**Setup:** stand in tall grass or in a cave, with at least one Pokémon in the party.

Gen 1 and Gen 2 only roll for a wild encounter after the player completes a step onto an encounter tile, so turning
on the spot (as in the Gen 3 bot) does nothing. This mode walks back and forth between two neighbouring
encounter tiles instead. It keeps the name Spin because it does the same job.

## 🏋️ Training

**Setup:** stand in tall grass or in a cave from which a Pokémon Center can be reached on foot, with the Pokémon
you want to train first in the party. Then start the mode.

The bot walks back and forth like Spin, but fights the wild Pokémon with the first Pokémon in the party (the
counterpart of the Gen 3 bot's Level Grind mode). Each turn it picks the attacking move that should do the most
damage, from its power, accuracy, same-type bonus and type effectiveness (Gen 1's own move types and type chart
are used in Gen 1).

When the first Pokémon is below `hp_threshold` percent of its HP, has fainted or has no PP left for its attacking
moves, the bot walks to the closest Pokémon Center (around grass where it can), lets the nurse heal the party and
walks back to the spot where the mode was started. If the party blacks out, it walks back from wherever the game
puts the player.

Shinies and custom filter matches are not fought: the bot catches them (or switches to Manual mode with
`auto_catch: false`), as in every other mode. Trainer
battles are not handled either, so pick a spot where no trainer can see the path to the Pokémon Center.

These [`battle.yml`](Configuration%20-%20Overview.md) settings apply:

| Setting                     | Default | What it does in Training                                                                 |
|-----------------------------|---------|------------------------------------------------------------------------------------------|
| `hp_threshold`              | `20`    | Go and heal once the first Pokémon has less than this percentage of its HP.              |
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
`soft_reset_frames.json`. Once almost all 65,536 states have been used, the list starts over.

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
saves the game, makes a save state and switches to Manual, ready for the trade. Otherwise it resets. The stats are
read from the party data, which is what the screen shows; the DVs the game keeps are only used to check the result.
If the two disagree, the bot stops rather than risk resetting a shiny.

Resets are varied like in Soft Resets.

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

## 🎬 Start the Game (Crystal)

**Setup:** a Crystal profile, and the names and starter in [`new_game.yml`](../../modules/config/templates/new_game.yml)
(copied to `profiles/` on the first start). No save is needed: the bot starts a new game. A save file that is
already in the profile is overwritten when the bot saves for the first time.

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
7. On Route 29, answers NO when the man there offers the **catching tutorial**, then walks to the grass next to
   Cherrygrove City (`catching_route`: Route 29 or Route 30), **saves** and starts **Spin** there (or switches to
   Manual with `then: Manual`).

Wild Pokémon on the way are run from, unless they are shiny or match a custom catch filter: those are caught
with the Poké Balls once there are any (before that, or with `auto_catch: false`, the bot switches to Manual
mode). Phone calls and other texts are confirmed.

**Stopping and going on:** every step is worked out from the game's progress, so you can stop the bot, load a save
or a save state from anywhere in between, and start the mode again: it goes on with the next step. While it is
soft resetting for the starter, it keeps a `start_the_game_soft_resets.txt` file in the profile, so that a restart
loads the save in front of the Poké Ball instead of starting another new game.

**How long it takes:** without the shiny starter, the whole run takes about 150,000 frames (about 40 minutes at
1×). A shiny starter is 1 in 8,192 per reset, and a reset takes about 2,100 frames (35 seconds at 1×), so it takes
thousands of resets on average: start it well ahead of time, or set `shiny_starter: false` for a stream that
should start right away.

| Setting               | Default     | What it does |
|-----------------------|-------------|--------------|
| `player_name`         | `GOLD`      | The player's name. Up to 7 characters: letters, spaces and `- ? ! / . , × ( ) : ; [ ]`. |
| `rival_name`          | `SILVER`    | The rival's name, same rules. |
| `player_gender`       | `boy`       | `boy` or `girl`. |
| `daylight_saving_time`| `false`     | The answer to Mom's question. It doesn't change the clock. |
| `starter`             | `Cyndaquil` | `Cyndaquil`, `Totodile` or `Chikorita`. |
| `shiny_starter`       | `true`      | Soft reset until the starter is shiny or matches a custom catch filter. |
| `starter_level`       | `7`         | Train the starter to this level before the rival battle. |
| `catching_route`      | `Route 29`  | `Route 29` or `Route 30`, the grass next to Cherrygrove City. |
| `then`                | `Spin`      | `Spin` or `Manual`, once the bot is in the grass. |

## 📞 Rematch round (Crystal)

Turn on `enable` in [`rematch.yml`](Configuration%20-%20Rematch%20Round.md) and Spin, Training, Fishing and
Headbutt earn the money for Poké Balls with phone rematches: they call registered trainers on their weekly slot, leave
their spot from 22:00 on to fight them, pick up evolution stones, ask beaten trainers for their numbers and buy Poké
Balls. Then they go back (flying if a party Pokémon knows Fly) and carry on.

## 🕐 Time of day

Some Gen 2 Pokémon only appear in the morning, during the day or at night. Set `gen2_time_of_day` in
[`clock.yml`](Configuration%20-%20Clock.md) to fix the game's clock to one time of day, so you can hunt them at any
hour.
