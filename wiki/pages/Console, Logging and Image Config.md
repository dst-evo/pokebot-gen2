🏠 [Wiki Home](../Readme.md)

# 📄 Console, Logging and Image Config

[`profiles/logging.yml`](../../modules/config/templates/logging.yml)

This file decides what the bot logs and which files it writes.

## Logging

`log_encounters` - (`true` or `false`, default `true`)
Log _every_ encounter to the stats database, not only shinies and custom filter matches. The
[dashboard](Encounter%20Dashboard.md)'s per-encounter charts, DV records and recent encounters need this. It
doesn't slow the bot down much, but `stats.db` grows by about 200 bytes per encounter, so about 190 MB per million
encounters. Turn it off to keep only shinies (and custom filter matches); totals and the shiny phase are counted
either way. The dashboard's Settings page has a switch for it ("Statistics").

`shared_stats_database` - (a profile name, or `""`)
Write this profile's statistics into another profile's `stats.db` instead of its own. For example, set it to the
name of your Crystal profile in your Yellow profile's `logging.yml` to see both games in one place (dashboard,
totals, Pokédex progress). Each encounter records which game it is from, and each game keeps its own shiny phase.
Leave it empty to use the profile's own database.

`desktop_notifications` - (`true` or `false`)
Show a desktop notification when a shiny or a Pokémon matching your custom catch filters appears, or when the bot
switches to Manual mode.

`log_encounters_to_console` - (`true` or `false`)
Print each wild encounter (and gift Pokémon) with its DVs, and the current phase stats, to the console.

`create_save_state_for_shiny` - (`true` or `false`, default `true`)
Make a save state in the profile's `states/` folder when a shiny or custom filter match appears. This setting isn't
in the template; add it to `logging.yml` to turn it off.

## Save Pokémon files (.pk2 / .pk1)

The bot can write single Pokémon as files for the [PKHeX save editor](https://github.com/kwsch/PKHeX): `.pk2` files
in Crystal, `.pk1` files in Yellow, Red and Blue. The setting is called `save_pk2` for both.

The files go into `profiles/<profile name>/pokemon/` and are named
`<dex number> <★ if shiny> - <name> [<DV sum>] - <DV bytes>.pk2` (or `.pk1`), for example
`155 ★ - Cyndaquil [54] - EAAA.pk2` or `25 ★ - Pikachu [40] - AAAA.pk1`. In Gen 1, the ★ means the Pokémon will be
shiny once it is moved to Gen 2.

- A `.pk2` file holds the 48-byte party data plus the original trainer's name (the player) and the nickname, in
  the 73-byte single-Pokémon format that PKHeX reads.
- A `.pk1` file holds the Pokémon as it is in the Gen 1 game: the 44-byte party data, the original trainer's name
  and the nickname, in PKHeX's 69-byte format. It keeps the DVs, so PKHeX can import it into a Gen 1 save or move it
  into a Crystal save, where a Pokémon with shiny DVs shows up shiny.

`save_pk2` - each option is `true` or `false`. Older config files call this section `save_pk3`, which still works.
- `shiny` - write shinies (in Gen 1: shiny once moved to Gen 2), including ones on the catch block list.
- `custom` - write Pokémon that match your custom catch filters.

## Shiny GIFs

`shiny_gifs` comes from the Gen 3 bot, which records a GIF of the battle intro for each shiny. It isn't made in the
Game Boy games yet: the events it hooks into aren't sent there. Leaving it on does no harm.

The Gen 3 bot's trading cards (`tcg_cards`) were drawn from Gen 3 Pokémon data and have been removed; the setting is
ignored if an older config file still has it.
