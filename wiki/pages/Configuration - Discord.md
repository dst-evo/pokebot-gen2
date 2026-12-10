🏠 [Wiki Home](../Readme.md)

# 📢 Discord Config

[`profiles/discord.yml`](../../modules/config/templates/discord.yml)

With Discord webhooks, the bot can post shinies, phase summaries and milestones to a channel. Everything is
**off** by default.

## Discord rich presence
`rich_presence` - show the game, total encounters, shinies and encounter rate on your Discord profile. Discord must
be installed and signed in on the computer running the bot, and only one profile should use it. The location shows
as `N/A` in the Game Boy games.

## Discord webhooks
`global_webhook_url` - the webhook every message type uses unless it sets its own `webhook_url`.
- Create one in Discord: **Edit Channel** > **Integrations** > **Webhooks** > **New Webhook** > give it a name,
  such as `PokéBot` > **Copy Webhook URL**.
- ⚠ Keep the URL secret. Anyone who has it can post in your channel.

`delay` - seconds to wait before posting (useful to avoid spoilers on a delayed stream).

`bot_id` - text added to the footer of every message, to tell several bots apart in the same channel.

`iv_format` - left over from the Gen 3 bot. The Game Boy games always show the DV table below.

### Settings of each message type
`enable` - turn this message type on or off.

`webhook_url` - post this message type to a different channel. Commented out in the file by default; remove the
leading `#` to use it.

`ping_mode` - `user` or `role`, to ping someone with each message. Leave it empty for no ping.

`ping_id` - the user or role ID. Turn on **Settings** > **Advanced** > **Developer Mode** in Discord, then right-click
the user or role > **Copy ID**.

### Message types

| Setting | Posts | Works in Gen 1/2 |
|---------|-------|:---:|
| `shiny_pokemon_encounter` | Each shiny, with its sprite, level, map, DV table, held item and encounter counts | ✅ |
| `blocked_shiny_encounter` | Shinies on the [catch block list](Configuration%20-%20Catch%20Block%20List.md), which the bot ran from | ✅ |
| `custom_filter_pokemon_encounter` | Pokémon that matched a [custom catch filter](Configuration%20-%20Custom%20Catch%20Filters.md), with the filter's message | ✅ |
| `pokemon_encounter_milestones` | Every `interval` encounters of one species | ✅ |
| `shiny_pokemon_encounter_milestones` | Every `interval` shinies of one species | ✅ |
| `total_encounter_milestones` | Every `interval` encounters in total | ✅ |
| `phase_summary` | A summary of the current phase after `first_interval` encounters, then every `consequent_interval` | ✅ |
| `anti_shiny_pokemon_encounter` | Anti-shinies, a Gen 3 fan concept | ❌ Never sent: Gen 1/2 have no shiny value to invert |
| `pickup` | Items found with Pickup | ❌ No Pickup ability in Gen 1/2 |
| `tcg_cards` | The [TCG card](Console,%20Logging%20and%20Image%20Config.md#shiny-gifs-and-tcg-cards) of a shiny | ❌ Cards aren't made yet |

In the Game Boy games, the messages show a DV table (HP, Atk, Def, Spe, Spc) and the DV sum instead of nature and
IVs. Where a message shows "SV", it is the [shiny distance](Shinies%20in%20Gen%201%20and%20Gen%202.md#what-the-bot-logs):
0 is shiny, higher is further away.
