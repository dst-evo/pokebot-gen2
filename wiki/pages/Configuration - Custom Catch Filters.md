🏠 [Wiki Home](../Readme.md)

# 🥅 Custom Catch Filters Config

[`profiles/customcatchfilters.py`](../../modules/config/templates/customcatchfilters.py)

Every encounter goes through the custom catch filters. Use them to stop for Pokémon that aren't shiny but that you
still want, such as perfect DVs or a particular Hidden Power.

When a filter matches, the bot treats the Pokémon like a shiny: it makes a save state, writes a `.pk2` or `.pk1` file if
`save_pk2.custom` is on, sends the `custom_filter_pokemon_encounter` [Discord message](Configuration%20-%20Discord.md)
and catches it (or switches to Manual mode with `auto_catch: false` in `battle.yml`, so you can catch it.) Matches don't end the shiny phase.

- ✅ `return "any message"` tells the bot to stop for this Pokémon. The message shows in the console and on Discord.
- `return False` (or reaching the end) lets the bot carry on.
- Species in the `exceptions` list at the top of the file (starters, legendaries, gifts) are not checked.

> **Restart the bot after editing this file.** `Ctrl+C` only reloads `.yml` files.

## The default filters

The file comes from the Gen 3 bot, and three of its filters are on by default. In Gen 1 and Gen 2 they work like
this:

| Filter | In Gen 1/2 |
|--------|------------|
| `pokemon.ivs.sum() == (6 * 31)` (perfect IVs) | Never matches. DVs only go up to 15. |
| `pokemon.ivs.sum() == 0` (all 0 IVs) | Matches all DVs 0, 1 in 65,536. |
| 6 identical IVs | Matches all DVs 15, and all DVs 0 (the HP DV is only the same as the others in those two cases). |

Comment out a filter with a `#` at the start of each of its lines if you don't want it.

## Writing filters for Gen 1 and Gen 2

`pokemon` is the encounter. These properties are useful in the Game Boy games:

| Property | Value |
|----------|-------|
| `pokemon.species.name` | English species name, e.g. `"Dratini"` |
| `pokemon.species_name_for_stats` | Same, with the letter for Unown, e.g. `"Unown (F)"` |
| `pokemon.level` | Level |
| `pokemon.is_shiny` | Shiny DVs (in Gen 1: shiny once moved to Crystal) |
| `pokemon.dvs.attack`, `.defense`, `.speed`, `.special`, `.hp` | DVs, 0 to 15 |
| `pokemon.dvs.sum` | All five DVs added up, 0 to 75 |
| `pokemon.dvs.shiny_distance` | How many of the four DVs would have to change to make it shiny, 0 to 4 |
| `pokemon.dvs.hidden_power_type` | Hidden Power type, e.g. `"Ice"` |
| `pokemon.dvs.hidden_power_damage` | Hidden Power base power, 31 to 70 |
| `pokemon.gender` | `"male"`, `"female"` or `None` |
| `pokemon.unown_letter` | Unown's letter, or `None` |
| `pokemon.held_item` | Held item (`.name`), or `None` |
| `pokemon.move_names` | List of move names |

`pokemon.ivs` still works for filters written for Gen 3. It shows the DVs, with Special as both `special_attack` and
`special_defence`.

Examples to put between the `### Edit below this line ###` and `### Edit above this line ###` markers:

```py
# Perfect DVs (all 15)
if pokemon.dvs.sum == 75:
    return "Perfect DVs"

# One DV away from shiny
if pokemon.dvs.shiny_distance == 1:
    return "One DV away from shiny"

# Dratini with Hidden Power Ice at 70 base power
if pokemon.species.name == "Dratini" and pokemon.dvs.hidden_power_type == "Ice" and pokemon.dvs.hidden_power_damage == 70:
    return "Dratini with HP Ice 70"
```

If you know Python, the full list of properties is in [`modules/pokemon_gen2.py`](../../modules/pokemon_gen2.py).
An editor such as [PyCharm](https://www.jetbrains.com/pycharm/) or VS Code highlights syntax errors, which
would otherwise only show when the bot starts.
