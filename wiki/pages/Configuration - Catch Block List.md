🏠 [Wiki Home](../Readme.md)

# ❌ Catch Block List Config

[`profiles/catch_block.yml`](../../modules/config/templates/catch_block.yml)

The catch block list names shinies you don't want. When one appears, the bot logs it, runs away and keeps
hunting, instead of stopping for you to catch it.

### Notes

- The shiny phase still ends with a blocked shiny, and it is still counted as a shiny in the stats.
- If `save_pk2.shiny` is on in [`logging.yml`](Console,%20Logging%20and%20Image%20Config.md), a `.pk2` or `.pk1` file is
  still written.
- The `blocked_shiny_encounter` [Discord message](Configuration%20-%20Discord.md) can tell you about it.
- The bot reads the list again at every shiny, so you can edit the file while the bot runs.
- Use the English species names, for example `Pidgey`, `Nidoran♀` or `Nidoran♂`.
- Block one Unown letter with `Unown (F)`, or all of them with `Unown`.

`block_list` - list of Pokémon to skip, one per line, for example:

```
block_list:
  - Pidgey
  - Rattata
  - Sentret
  - Nidoran♀
  - Unown (F)
```
