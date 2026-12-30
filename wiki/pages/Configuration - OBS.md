🏠 [Wiki Home](../Readme.md)

# 📺 OBS Config

## Stream overlay

1. Start a Game Boy profile with the [HTTP server](Configuration%20-%20HTTP%20Server.md) enabled.
2. In OBS, add the game capture to the scene and crop it to the 160 × 144 game screen.
3. Above it, add a **Browser Source** with the URL `http://127.0.0.1:8888/stream-overlay`. If the bot
   uses another port, change `8888` to match. Keep the Browser Source background transparent.
4. Set the source size and position the game under the transparent window in the top left corner.

| Browser Source | Game size | Left | Top |
|---|---|---|---|
| 1920 × 1080 | 960 × 864 | 0 | 0 |
| 1280 × 720 | 640 × 576 | 0 | 0 |

If you're updating an older scene, move the game capture to **0, 0**. The new layout puts the
party and levels over the game. The separate opponent, badge, Day-Care and Pokédex checklist
panels have been retired.

The overlay scales with the Browser Source. It reads the game over HTTP and reconnects after a bot
restart. Leave the source open. If OBS first opened the page before the bot started, refresh the source.
The WebSocket settings below are only for screenshots and replays.

### What viewers see

- **On the game:** the party with its levels.
- **Encounter list:** the current map between the local time in 24 hours with the time of day (Gen 2) and
  the time since the database's first phase started (including breaks). Below it are the species you can meet
  with the current method and time of day. The list follows the last encounter, so fishing shows the table of
  that rod. Probabilities are before Repel, and for fishing they assume a bite. Each row also has the
  encounters in this phase and in total, the shinies, and the shinies still needed before the next badge.
  **Needed** comes from the [shiny living dex](Encounter%20Dashboard.md#shiny-living-dex).
  A dash means no count is available, for example in Gen 1. Zero means no additional copy is
  needed at this stage. A roamer keeps the previous encounter method. Hunts
  without a table, such as soft resets, list the species of this phase.
- **Last shinies:** how long ago, the encounters in that phase and the total encounters at that
  point. Shinies that got away are greyed out once the outcome is known.
- **Last encounters:** the DVs of the last ten Pokémon and their sum (0 to 75). As on the dashboard, a DV
  that a shiny could have is green.
- **Shared statistics:** if several games share a database, the encounter list's method and **Last encounters**
  come from the running game. The totals, shinies and lifetime statistics include all games.
  The Dex counts obtained species within the running generation's Pokédex (151 or 251).
- **Lifetime:** species obtained as a shiny (**Dex**), encounters (**Total**), encounters per shiny
  (**Odds**), the best DV sum, and the encounters in the **Longest** and **Shortest** phase.
- **Phase:** the time, encounters and probability of a shiny by now, the longest streak of one species,
  and the best and worst DV sum.

The overlay follows the bot's live events and loads everything again once a minute, or every ten seconds while
there are no events. After the time of day changes, the encounter list can take up to a minute to follow. With
`log_encounters` off, an ordinary refresh keeps the live list and the rod or other method you
were using. Reloading the page or reconnecting can only bring back stored encounters.
The lifetime counters cover the full history, even when only ten recent shinies are visible.

### Pokémon font

The overlay uses [PKMN RBYGSC](https://www.dafont.com/pkmn-rbygsc.font) by David Fens. It is free for
personal use only, so it isn't included. Download it and either install it on the computer that runs OBS or
put `PKMN RBYGSC.ttf` in `modules/web/static/stream-overlay/`. Then refresh the Browser Source. Without it,
the overlay uses a standard font. The letters are sharpest at 1920 × 1080.

### Personal settings

The defaults work out of the box. For custom settings, copy
[`config.dist.js`](../../modules/web/static/stream-overlay/config.dist.js) to `config.js` in the same
folder. Edit the copy and refresh the Browser Source. Older `targets` and `animate` settings
no longer have an effect.

- `pageSeconds` controls how long each page stays visible when a map has more than seven species. The
  default is 10 seconds and the minimum is 3.
- `hide` lists parts to hide, for example `["clock", "party"]`. The template lists all names.

## Screenshots and replays

[`profiles/obs.yml`](../../modules/config/templates/obs.yml)

The bot can tell OBS to take a screenshot or save the replay buffer when it finds a shiny, through OBS's
[WebSocket server](https://github.com/obsproject/obs-websocket). The OBS connection only starts when `screenshot` or
`replay_buffer` is on. If OBS is closed or restarted, the bot connects again by itself. A request that could not be
done within 30 seconds is skipped.

To stream without OBS, with the same overlay, see
[Streaming to YouTube and Twitch](Streaming%20to%20YouTube%20and%20Twitch.md).

Turn on the WebSocket server in **OBS** > **Tools** > **WebSocket Server Settings** > **Enable WebSocket Server**.

## OBS WebSocket server settings
`obs_websocket`:

`host` - hostname or IP address OBS listens on

`port` - TCP port OBS listens on

`password` - password for the WebSocket server (**required**)

## What the bot does in OBS
`screenshot` - take an OBS screenshot when a shiny or a custom filter match appears. Screenshots go into the
profile's `screenshots/obs/` folder.

`discord_webhook_url` - post the screenshot of a shiny to this Discord webhook.

`discord_delay` - wait this many seconds before posting that screenshot, to avoid spoilers on a delayed stream.

`replay_buffer` - save the OBS replay buffer when a shiny appears.

`replay_buffer_delay` - wait this many seconds before saving the replay buffer, so it also catches what happens
after the shiny. This runs in its own thread and doesn't pause the bot.

`shiny_delay` has no effect in the Game Boy games.
