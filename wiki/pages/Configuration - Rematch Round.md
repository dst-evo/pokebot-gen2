🏠 [Wiki Home](../Readme.md)

# 📞 Rematch Round Config

[`profiles/rematch.yml`](../../modules/config/templates/rematch.yml)

**Pokémon Crystal only.** Gen 2 has no Pickup, so a long hunt runs out of Poké Balls. Trainers whose numbers are in
your phone can be fought again every day, and that prize money buys more balls. The rematch round does this for you
while you hunt, and only as much as you need: it fights for money while you are short of it.

It works with **Spin**, **Training**, **Fishing** and **Headbutt**. [Start the Game](Bot%20Modes.md#trainers-first)
collects the first two numbers and turns the round on for its profile.

## When the bot needs money

Money is only spent on Poké Balls. The bot counts the balls you have plus the balls your money buys (P200 each):

- fewer than `poke_balls_target`: the bot is **short of money** and fights rematches;
- fewer than `poke_balls_minimum`: it is **urgent**, and the bot goes at once instead of waiting for the evening.

## What the bot does

While the mode hunts, the bot checks after every step (or cast, or headbutt):

1. **Calls trainers.** Every trainer has one weekly slot (see [the trainers](#the-trainers)): calling them on that
   weekday at that time of day sets up a rematch for the rest of the day. While short of money, the bot calls the
   registered trainers in their slot through the Pokégear, right where it hunts.
2. **Leaves the spot from 22:00 on** (the game takes the offers back at midnight) when one of these is waiting:
   a rematch (while short of money), an evolution stone, or a beaten trainer worth adding to the phone. When it is
   urgent, it goes at any hour. It also goes to buy balls when fewer than `poke_balls_minimum` are left and the money
   buys at least one.
3. **Visits the trainers, best first:** prize money (or a stone) per step. Before each one it heals at the closest
   Pokémon Center if the first Pokémon in the party needs it. A trainer with both a rematch and a stone is talked to
   twice. It stops fighting once the money is enough.
4. **Buys Poké Balls** at the closest Poké Mart, up to `poke_balls_target`, as far as the money goes.
5. **Goes back** to the spot (and, for Fishing and Headbutt, faces the water or the tree again).

Trainers further away from the spot than `max_walk_steps` steps are left alone.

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
- **A trainer the bot can't reach** is skipped for the day. The bot doesn't use Surf, Cut, Rock Smash or Strength,
  so those obstacles count as walls, and Sudowoodo too while it's still there.
- **A trainer who doesn't give their number** is asked again the next day.
- **No Poké Mart reachable**, or a Mart visit that buys nothing: no more ball shopping until the mode is started
  again.
- **No Pokémon Center reachable:** the round is turned off for this run.
- The round doesn't use healing items from the bag unless `trainer_healing_items: always` is set in `battle.yml`.
- Outside the round, hunting modes follow `trainer_battles` in `battle.yml`. The default is to pause in Manual.

## The clock and phone service

Nothing happens on the phone while the game's clock is stopped: set `gen2_time_of_day: real` in
[`clock.yml`](Configuration%20-%20Clock.md). With a fixed time of day, the round only buys balls.

There's no phone service in Dark Cave and the Ruins of Alph chambers, so the bot can't call from there (trainers
who are waiting are still visited).

## Settings

| Setting              | Default | What it does |
|----------------------|---------|--------------|
| `enable`             | `false` | Do rematch rounds. |
| `poke_balls_minimum` | `10`    | Buy balls when fewer than this are left. Below this many balls plus what the money buys, the bot goes at once (0 to 99). |
| `poke_balls_target`  | `50`    | Buy Poké Balls up to this many on every round. Below this many balls plus what the money buys, the bot fights rematches (1 to 99, and at least `poke_balls_minimum`). |
| `max_walk_steps`     | `150`   | Leave trainers alone who are further than this many steps from the spot (a flight counts as 30; 10 to 2000). |

The settings can also be changed on the dashboard's Settings page. They're used from the bot's next start.
