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
| Fishing         | ✅ | ✅ |
| Headbutt        | ✅ | ❌ (no Headbutt trees in Gen 1) |
| Rock Smash      | ✅ | ❌ (no Rock Smash in Gen 1) |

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
- **Trainer battles:** not handled. The bot switches to Manual mode.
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

## 🕐 Time of day

Some Gen 2 Pokémon only appear in the morning, during the day or at night. Set `gen2_time_of_day` in
[`clock.yml`](Configuration%20-%20Clock.md) to fix the game's clock to one time of day, so you can hunt them at any
hour.
