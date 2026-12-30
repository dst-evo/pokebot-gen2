🏠 [Wiki Home](../Readme.md)

# 📞 Rematch Round Config

[`profiles/rematch.yml`](../../modules/config/templates/rematch.yml)

**Pokémon Crystal only.** Gen 2 has no Pickup, so a long hunt runs out of Poké Balls. Trainers whose numbers are in
your phone can be fought again every day, and that prize money buys more balls. The rematch round does this for you
while you hunt, picks berries on the way and trains a second Pokémon.

It works with **Spin**, **Training**, **Fishing** and **Headbutt**. [Start the Game](Bot%20Modes.md#trainers-first)
collects the first two numbers and turns the round on for its profile.

## When the bot goes

`rounds_per_day` rounds are spread evenly over the day, the last one at 23:45, shortly before the game takes all offers
back at midnight. With the default of 4 they are at **5:45, 11:45, 17:45 and 23:45** on the game's clock.

The bot only leaves its spot if something within reach is ready: a trainer who waits for a rematch, an evolution stone,
a beaten trainer whose number is worth having, or a tree with a berry. If nothing is ready, it keeps hunting and goes
as soon as something is, but at most once per round time. When you start the bot, a round that was due today and has not
been made yet is made right away if something is ready. The bot remembers its rounds, calls and skipped trainers over a
restart. A round that was cut short, for example by a crash, is made again. After three in a row, the bot stays at its spot until
the next round time, also if the balls run out.

Two things don't wait for the next round:

- **Few balls:** with fewer than `poke_balls_minimum` balls and the money for at least one, it goes shopping.
- **Few balls and no money:** if the balls plus what the money buys (P200 each) are fewer than `poke_balls_minimum`, it
  goes to trainers who are waiting at once.

The dashboard's [Fights page](Encounter%20Dashboard.md#fights-page-dashboardfights) lists every round the bot made.

## What the bot does

1. **Calls trainers.** Every trainer has one weekly slot (see [the trainers](#the-trainers)): calling them on that
   weekday at that time of day sets up a rematch for the rest of the day. The bot calls the registered trainers in
   their slot through the Pokégear, right where it hunts.
2. **Visits the trainers who are waiting, best first:** prize money (or a stone) per step. Before each one it heals at
   the closest Pokémon Center if the first Pokémon in the party needs it. A trainer with both a rematch and a stone is
   talked to twice.
3. **Picks the berries that are ready**, on the way and after the trainers.
4. **Buys Poké Balls** at the closest Poké Mart, up to `poke_balls_target`, as far as the money goes.
5. **Goes back** to the spot (and, for Fishing and Headbutt, faces the water or the tree again).

Trainers and trees further away from the spot than `max_walk_steps` steps are left alone. So are places the story has
not opened yet: south of Violet City, Route 32 stays closed until you have the Zephyr Badge and the egg from Prof.
Elm's aide. The bot notices by itself when this changes while it hunts: a trainer you have beaten in the meantime, a new
phone number, a way that has opened, a new town to fly to or a changed setting.

### Berries

A tree gives one berry (or Apricorn) a day, and all trees are ready again after midnight. So with four rounds a day,
the first one picks them and the others don't stop at the trees. From the grass next to Cherrygrove City, four trees are
within the default 150 steps: one on Route 29, two on Route 30 and one on Route 31. Turn it off with
`pick_berries: false`.

### A Pidgey as second Pokémon

With only one Pokémon, poison (Wade has a Weedle) can end in a blackout, which costs half your money. So while **Spin**
hunts:

- It catches the first Pidgey it meets if you don't have one, there's room in the party and you have at least 10
  plain Poké Balls. It throws 5 of those at most (never better ones), then waits for the next one. Pidgey don't appear
  at night. A shiny one is kept for your collection and doesn't count.
- It puts the Pidgey first and fights with it until it has the level of your strongest Pokémon, healing it in between.
  Around Cherrygrove City this takes about 20 to 45 minutes at 1x. It does the same again when it has fallen behind.
- With `pidgey_level`, it stops at that level already. Then your strongest Pokémon leads again and the bot runs away
  from wild Pokémon as usual. `starter_level` (`new_game.yml`) is only for the starter.
- It only trains where wild Pokémon are at most 2 levels above it at that time of day, and runs away from any single
  one that is stronger. For rounds, the strongest Pokémon goes first again.
- `new_move: stop` (`battle.yml`) doesn't stop the bot for the Pidgey, it learns the better moves by itself.
- With Pidgey in `avoided_pokemon` (`battle.yml`), the bot neither catches nor trains one. If one with a lower level
  leads your party, the strongest Pokémon still takes its place for rounds.

Turn it off with `catch_pidgey: false`.

### Poison

With another Pokémon standing, poison is ignored. If the poisoned one is the only one standing, the bot uses a
PSNCureBerry or an Antidote from the bag, or walks to the closest Pokémon Center if you have neither.

### Fly

With the Storm Badge and a party Pokémon that already knows Fly, the bot flies to a visited town when flying and
walking from there is quicker than walking all the way (a flight counts as 30 steps). That makes trainers in reach
that are far away on foot. The bot never teaches Fly itself. Fly only reaches the fly points of the region you are in.

### Phone contacts

The phone holds 10 numbers, and Mom and Elm take two of them.

- When a trainer you have beaten isn't in the phone, the bot asks for their number (it talks to them and says yes).
- When the phone is full, a new trainer replaces the registered one with the least prize money per step, if they are
  clearly better (25 % more).
- **Alan (Fire Stone), Dana (Thunderstone), Gina (Leaf Stone) and Tully (Water Stone) always keep their place**, and
  get one before anybody else. Their stones are picked up whenever one is ready.
- Bill, Buena and the trainers who only give items (Beverly, Derek, Kenji, Irwin) are never deleted.

Mom isn't touched: if she's saving money, she keeps her 25% of each prize.

## The trainers

A trainer's team gets stronger (and pays more) with each won rematch, but only once the story has got far enough: a
town in "Next teams after" means you have visited it (its fly point is set). Prize money is 4 × the class's base
reward × the level of the trainer's last Pokémon.

| Trainer | Where | Call on | Next teams after | Prize per team (P) | Gift |
|---|---|---|---|---|---|
| Schoolboy Jack | National Park | Monday morning | Olivine, Radio Tower, Elite Four, Power Plant | 480 / 544 / 992 / 1056 / 1184 | — |
| Sailor Huey | Olivine Lighthouse 2F | Wednesday night | Radio Tower, Elite Four, Power Plant | 720 / 1120 / 1360 / 1520 | — |
| Cooltrainer Gaven | Route 26 | Thursday morning | Elite Four, Power Plant | 1536 / 1680 / 1872 | — |
| Cooltrainer Beth | Route 26 | Friday day | Elite Four, Power Plant | 1728 / 1872 / 2064 | — |
| Bird Keeper Jose | Route 27 | Saturday night | Elite Four, Power Plant | 816 / 864 / 960 | Star Piece |
| Cooltrainer Reena | Route 27 | Sunday morning | Elite Four, Power Plant | 1488 / 1632 / 1824 | — |
| Youngster Joey | Route 30 | Monday day | Goldenrod, Olivine, Radio Tower, Elite Four | 64 / 240 / 336 / 480 / 592 | — |
| Bug Catcher Wade | Route 31 | Tuesday night | Goldenrod, Mahogany, Radio Tower, Elite Four | 32 / 144 / 224 / 384 / 544 | Berry |
| Fisher Ralph | Route 32 | Wednesday morning | Ecruteak, Lake of Rage, Elite Four, Power Plant | 400 / 680 / 760 / 1280 / 1560 | — |
| Picnicker Liz | Route 32 | Thursday day | Ecruteak, Rocket Hideout, Radio Tower, Elite Four | 180 / 300 / 420 / 520 / 640 | — |
| Hiker Anthony | Route 33 | Friday night | Olivine, Radio Tower, Elite Four, Power Plant | 352 / 576 / 928 / 1024 / 1088 | — |
| Camper Todd | Route 34 | Saturday morning | Cianwood, Blackthorn, Elite Four, Power Plant | 280 / 460 / 520 / 640 / 680 | — |
| Picnicker Gina | Route 34 | Sunday day | Mahogany, Radio Tower, Elite Four, Power Plant | 240 / 340 / 580 / 640 / 760 | Leaf Stone (always kept in the phone) |
| Bug Catcher Arnie | Route 35 | Tuesday morning | Lake of Rage, Blackthorn, Elite Four, Power Plant | 240 / 304 / 448 / 576 / 640 | — |
| Schoolboy Alan | Route 36 | Wednesday day | Olivine, Blackthorn, Elite Four, Power Plant | 512 / 544 / 800 / 960 / 1120 | Fire Stone (always kept in the phone) |
| Lass Dana | Route 38 | Thursday night | Cianwood, Radio Tower, Elite Four, Power Plant | 432 / 504 / 696 / 768 / 864 | Thunderstone (always kept in the phone) |
| Schoolboy Chad | Route 38 | Friday morning | Mahogany, Radio Tower, Elite Four, Power Plant | 608 / 608 / 992 / 1088 / 1216 | — |
| Fisher Tully | Route 42 | Sunday night | Rocket Hideout, Elite Four, Power Plant | 720 / 920 / 1280 / 1480 | Water Stone (always kept in the phone) |
| Pokemaniac Brent | Route 43 | Monday morning | Rocket Hideout, Elite Four, Power Plant | 1140 / 1500 / 2160 / 2460 | — |
| Picnicker Tiffany | Route 43 | Tuesday day | Radio Tower, Elite Four, Power Plant | 400 / 620 / 740 / 860 | Pink Bow |
| Bird Keeper Vance | Route 44 | Wednesday night | Elite Four, Power Plant | 600 / 768 / 912 | — |
| Fisher Wilton | Route 44 | Thursday morning | Elite Four, Power Plant | 1000 / 1280 / 1520 | item |
| Hiker Parry | Route 45 | Friday day | Elite Four, Power Plant | 928 / 1056 / 1216 | — |
| Picnicker Erin | Route 46 | Saturday night | Elite Four, Power Plant | 320 / 640 / 720 | — |

Before Falkner only Joey and Wade can be reached on foot: Alan stands behind Sudowoodo, and Erin is on the part of Route 46
that is reached from Route 45 or through Dark Cave.

## When things go wrong

- **A lost rematch:** the game sends you to the last Pokémon Center and takes half your money. The bot skips that
  trainer until midnight and ends the round (after buying balls).
- **A full bag:** the stone stays with the trainer, and the bot says so in the console and on the dashboard. It tries
  again the next day.
- **A full bag** also leaves the berry on the tree until the next day.
- **A trainer the bot can't reach** is skipped for the day. The bot doesn't use Surf, Cut, Rock Smash or Strength,
  so those obstacles count as walls, and Sudowoodo too while it's still there.
- **A trainer who doesn't give their number** is asked again the next day.
- **Buying balls did not work:** the bot says why, hunts on and tries it again after 10 minutes, then after 30 minutes,
  2 hours and 6 hours. It doesn't walk to the Mart without money or without room in the bag.
- **The balls run out:** when fewer than `poke_balls_minimum` are left and the bot can't get more, it says so once, on
  the dashboard and on Discord if the messages for a stopped bot are turned on there.
- **No Poké Mart or no Pokémon Center reachable:** no balls are bought, or no rounds are made, until there is a way.
- Apart from curing poison (see above), the round doesn't use healing items from the bag unless `trainer_healing_items: always` is set in `battle.yml`.
- Outside the round, hunting modes follow `trainer_battles` in `battle.yml`. The default is to pause in Manual.

## The clock and phone service

Nothing happens on the phone while the game's clock is stopped: set `gen2_time_of_day: real` in
[`clock.yml`](Configuration%20-%20Clock.md). With a fixed time of day, there are no scheduled rounds and the
bot only leaves to buy balls.

There's no phone service in Dark Cave and the Ruins of Alph chambers, so the bot can't call from there (trainers
who are waiting are still visited).

## Settings

| Setting              | Default | What it does |
|----------------------|---------|--------------|
| `enable`             | `false` | Do rematch rounds. |
| `poke_balls_minimum` | `10`    | Buy balls when fewer than this are left. Below this many balls plus what the money buys, the bot goes at once (0 to 99). |
| `poke_balls_target`  | `50`    | Buy Poké Balls up to this many on every round (1 to 99, and at least `poke_balls_minimum`). |
| `max_walk_steps`     | `150`   | Leave trainers and trees alone that are further than this many steps from the spot (a flight counts as 30; 10 to 2000). |
| `rounds_per_day`     | `4`     | How many rounds a day, evenly spread, the last at 23:45 (1 to 12). |
| `pick_berries`       | `true`  | Pick the berries that are ready during a round. |
| `catch_pidgey`       | `true`  | Spin catches a Pidgey and trains it to the level of your strongest Pokémon. |
| `pidgey_level`       | `100`   | Stop training the Pidgey at this level, even if your strongest Pokémon has a higher one (2 to 100). |

The settings can also be changed on the dashboard's Settings page. They're used from the bot's next start.
