🏠 [Wiki Home](../Readme.md)

# 🌟 Shinies in Gen 1 and Gen 2

## DVs instead of personality values

Gen 1 and Gen 2 Pokémon have no personality value, nature or ability. Their individual values are four
**DVs** (determinant values), each from 0 to 15, stored in two bytes: Attack, Defense, Speed and Special. The HP DV
isn't stored; it is made from the lowest bit of each of the other four. Special counts for both Sp. Atk and Sp. Def.

In Gen 2, shininess comes from the DVs alone (`CheckShininess` in pokecrystal). A Pokémon is shiny if:

| DV      | Shiny values                 |
|---------|------------------------------|
| Attack  | 2, 3, 6, 7, 10, 11, 14 or 15 |
| Defense | 10                           |
| Speed   | 10                           |
| Special | 10                           |

That is 8 of the 65,536 DV combinations, so the odds are **1 in 8192**.

The DVs also decide a Pokémon's gender (from the Attack and Speed DVs), Unown's letter, and Hidden Power's type
and power. The bot shows the gender, the Unown letter and the Hidden Power type.

## What the bot logs

For every encounter, the console, the stats database and the [dashboard](Encounter%20Dashboard.md) show:

- the four DVs and the HP DV, for example `HP 10 / Atk 10 / Def 10 / Spe 10 / Spc 10`,
- the **DV sum** (all five DVs, 0 to 75),
- the **shiny distance**: how far the DVs are from the nearest shiny combination. 0 is shiny. Each point that
  Defense, Speed or Special is away from 10 adds 1, and an Attack DV that can't be shiny adds 1, so it goes up to
  31. In the stats database and on Discord this number stands where Gen 3 shows the shiny value ("SV").
- Hidden Power's type.

## Gen 1

Gen 1 has no shinies. But a Pokémon keeps its DVs when it moves to Gen 2 (through the
[Time Capsule](Time%20Capsule.md), or by importing it with PKHeX), so a Gen 1 Pokémon with shiny DVs **becomes shiny in Crystal**. The bot treats those as
shinies in Yellow, Red and Blue: it stops, says "Shiny in Crystal!", and logs it like any other shiny.

Gen 1 and Gen 2 use the same RNG and the same DV layout, so the odds are the same 1 in 8192.

## When the bot finds one

1. It writes a save state into the profile's `states/` folder (unless `create_save_state_for_shiny` is off in
   `logging.yml`).
2. It writes a PKHeX file into the profile's `pokemon/` folder (see
   [logging](Console,%20Logging%20and%20Image%20Config.md)): a `.pk2` in Crystal, a `.pk1` in Gen 1. A `.pk1` keeps
   the DVs, so PKHeX can import it into a Gen 1 save or move it into a Crystal save, where it shows up shiny.
3. It shows a desktop notification and sends the Discord message, if those are turned on.
4. The shiny phase starts over, and the bot catches it with Poké Balls and keeps hunting (or, with
   `auto_catch: false` in `battle.yml`, Soft Resets or Rock Smash, switches to Manual mode for you to catch it.)

A shiny on the [catch block list](Configuration%20-%20Catch%20Block%20List.md) is logged and its `.pk2` or `.pk1` is still
written, but the bot runs from it and keeps hunting.

## Guaranteed shinies

The Red Gyarados at the Lake of Rage is always shiny, because the game forces its DVs. The bot says so when it
meets one, and counts it like any other shiny.
