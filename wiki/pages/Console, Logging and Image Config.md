🏠 [Wiki Home](../Readme.md)

# 📄 Console, Logging and Image Config

[`profiles/logging.yml`](../../modules/config/templates/logging.yml)

This file decides what the bot logs and which files it writes.

## Logging

`log_encounters` - (`true` or `false`, default `true`)
Log _every_ encounter to the stats database. The
[dashboard](Encounter%20Dashboard.md)'s per-encounter charts, DV records and recent encounters need this. It
doesn't slow the bot down much, but `stats.db` grows by about 200 bytes per encounter, so about 190 MB per million
encounters. Turn it off to keep only shinies, roamers and custom filter matches. Totals and the
shiny phase still advance. The [stream overlay](Configuration%20-%20OBS.md#what-viewers-see)
keeps recent live encounters across ordinary refreshes, but cannot recover unlogged history after
a reload. The dashboard's Settings page has a switch for this under **Statistics**.

`shared_stats_database` - (a profile name, or `""`)
Write this profile's statistics into another profile's `stats.db` instead of its own. For example, set it to the
name of your Crystal profile in your Yellow profile's `logging.yml` to see both games in one place (dashboard,
totals and historical shiny Dex). Each game keeps its own shiny phase. The guide reads the current
save independently of the [shared database](Customisation%20-%20Statistics%20Database.md#shared-statistics).
Leave it empty to use the profile's own database.

`desktop_notifications` - (`true` or `false`)
Show a desktop notification when a shiny or a Pokémon matching your custom catch filters appears, or when the bot
switches to Manual mode.

`log_encounters_to_console` - (`true` or `false`)
Print each wild encounter (and gift Pokémon) with its DVs, and the current phase stats, to the console.
Turn it off for long unattended runs, so that the console output (and any log file it goes to) stays small.
The bot then prints one line about the hunt every 30 minutes. Shinies, errors and other messages are always
printed, and `log_encounters` still decides what the stats database stores.

`create_save_state_for_shiny` - (`true` or `false`, default `true`)
Make a save state in the profile's `states/` folder when a shiny or custom filter match appears. This setting isn't
in the template; add it to `logging.yml` to turn it off.

## Save Pokémon files (.pk2 / .pk1)

The bot can write single Pokémon as files for the [PKHeX save editor](https://github.com/kwsch/PKHeX): `.pk2` files
in Crystal, `.pk1` files in Yellow, Red and Blue. The setting is called `save_pk2` for both.

The bot saves each file under `profiles/<profile name>/pokemon/` and records its name in the database.
The name includes the Pokédex number, species, DV sum, DV bytes and a unique ID. For example,
`155 ★ - Cyndaquil [54] - EAAA - <id>.pk2`. The ID keeps two encounters with identical DVs separate.
In Gen 1, the ★ means the Pokémon will be shiny once it moves to Gen 2.

- A `.pk2` file holds the 48-byte party data plus the original trainer's name (the player) and the nickname, in
  the 73-byte single-Pokémon format that PKHeX reads.
- A `.pk1` file holds the Pokémon as it is in the Gen 1 game: the 44-byte party data, the original trainer's name
  and the nickname, in PKHeX's 69-byte format. It keeps the DVs, so PKHeX can import it into a Gen 1 save or move it
  into a Crystal save, where a Pokémon with shiny DVs shows up shiny.

`save_pk2` - each option is `true` or `false`. Older config files call this section `save_pk3`, which still works.
- `shiny` - write shinies (in Gen 1: shiny once moved to Gen 2), including ones on the catch block list.
- `custom` - write Pokémon that match your custom catch filters.
- `roamer` - write the first verified encounter of each roaming species per game, including blocked ones.
  English Crystal revisions 0 and 1 support roaming Raikou and Entei. English Gold and Silver revision 0
  also support roaming Suicune. Defaults to `true`.

## Shiny GIFs

`shiny_gifs` records the intro for eligible wild shinies in the profile’s `screenshots/gifs/` folder.
The recorder temporarily enables video when needed. Restoring a pending encounter skips duplicate notifications and recordings. Leaving it on does no harm.

The Gen 3 bot's trading cards (`tcg_cards`) were drawn from Gen 3 Pokémon data and have been removed; the setting is
ignored if an older config file still has it.
