🏠 [Wiki Home](../Readme.md)

# 📞 Rematch Round Config

[`profiles/rematch.yml`](../../modules/config/templates/rematch.yml)

**Pokémon Crystal only.** Gen 2 has no Pickup, so a long hunt runs out of Poké Balls. Trainers whose numbers you
registered call and ask for a battle, and those rematches are money you can earn again and again. The rematch round
fights them, buys Poké Balls with the prize money and goes back to hunting.

**Before Falkner, that's only Youngster Joey** (see [the trainers](#the-trainers)), which is P64 a day at most. Until
you get further, the round mostly turns the money you have into Poké Balls when you run low.

It works with **Spin**, **Training**, **Fishing** and **Headbutt**.

## What the bot does

While the mode hunts, the bot checks after every step (or cast, or headbutt) whether it is time for a round. It
leaves the spot when:

- **two** trainers are waiting (asked for a rematch, or Alan has a Fire Stone), or
- **one** is waiting and it is 22:00 or later on the game clock (the offers run out at midnight), or
- there are fewer balls than `poke_balls_minimum` and the money buys at least one (P200).

A round then:

1. Visits each waiting trainer, closest first. Before each one, it heals at the closest Pokémon Center if the
   first Pokémon in the party is low on HP (`hp_threshold` in `battle.yml`), has fainted or has no attacking move
   with PP left. Then it walks up to the trainer, talks to them and fights the rematch with the first Pokémon,
   like Training does.
2. Talks to Schoolboy Alan a second time if he also has a Fire Stone (he only hands it over after the rematch).
3. Buys Poké Balls at the closest Poké Mart, up to `poke_balls_target`, as far as the money goes.
4. Heals once more if needed, then walks back to the spot (and, for Fishing and Headbutt, faces the water or the
   tree again).

Mom isn't touched: if she's saving money, she keeps her 25% of each prize.

## The trainers

Prizes are for the trainers' first teams, which they keep until you reach Olivine (Alan) or later.

| Trainer          | Where    | Reachable                                   | Prize | Asks for a battle on | Gift |
|------------------|----------|---------------------------------------------|-------|----------------------|------|
| Youngster Joey   | Route 30 | from the start                              | P64   | 2 in 3 calls         | — |
| Schoolboy Alan   | Route 36 | once Sudowoodo is gone (needs the SquirtBottle from Goldenrod) | P512 | 1 in 3 calls | Fire Stone (picked up) |
| Picnicker Erin   | Route 46 | from Route 45, or through Dark Cave with Rock Smash | P320 | 2 in 3 calls | — |
| Bug Catcher Wade | Route 31 | from the start, but no rematches before you reach Goldenrod | — | | berries (not picked up) |

You have to register their numbers yourself (talk to them after beating them and say yes), so before Falkner only
Joey's number can be in the phone. With just one trainer, "two waiting" never happens: the bot goes to Joey from
22:00 on, once a day, if he called.

## When things go wrong

- **A lost rematch:** the game sends you to the last Pokémon Center and takes half your money. The bot skips that
  trainer until the game clears their offer at midnight, and ends the round (after buying balls).
- **A full bag:** Alan's Fire Stone stays with him, and the bot says so in the console and on the dashboard. It
  tries again the next day.
- **A trainer the bot can't reach on foot** is skipped for the day. The bot doesn't use field moves, so it treats
  breakable rocks and Strength boulders as walls, and Sudowoodo too while it's still there. That matters for Erin
  (the way up Route 46 from Route 29 is a one-way ledge, and rocks block Dark Cave) and for Alan (behind Sudowoodo).
- **No Poké Mart reachable**, or a Mart visit that buys nothing: no more ball shopping until the mode is started
  again.
- **No Pokémon Center reachable:** the round is turned off for this run.
- Any other trainer battle still switches the bot to Manual mode. Only the round fights trainers.

## Phone calls need a running clock

Nobody calls while the game's clock is stopped: set `gen2_time_of_day: real` in
[`clock.yml`](Configuration%20-%20Clock.md). With a fixed time of day, the round only buys balls.

There's also no phone service in Dark Cave and the Ruins of Alph chambers, so hunting there brings no calls.

The bot says when it starts if one of these applies, or if none of Joey, Alan and Erin is registered.

## Settings

| Setting              | Default | What it does |
|----------------------|---------|--------------|
| `enable`             | `false` | Do rematch rounds. |
| `poke_balls_minimum` | `10`    | Leave the hunt to buy balls when fewer than this are left (0 to 99). |
| `poke_balls_target`  | `50`    | Buy Poké Balls up to this many on every round (1 to 99, and at least `poke_balls_minimum`). |

The settings can also be changed on the dashboard's Settings page. They're used from the bot's next start.
