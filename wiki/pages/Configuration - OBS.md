🏠 [Wiki Home](../Readme.md)

# 📺 OBS Config

## Stream overlay

1. Start a Game Boy profile with the [HTTP server](Configuration%20-%20HTTP%20Server.md) enabled.
2. In OBS, add the game capture to the scene and crop it to the 160 × 144 game screen.
3. Above it, add a **Browser Source** with the URL `http://127.0.0.1:8888/stream-overlay`. If the bot
   uses another port, change `8888` to match. Keep the Browser Source background transparent.
4. Set the source size and position the game under the transparent window. Both positions below are
   measured from the top left of the overlay.

| Browser Source | Game size | Left | Top |
|---|---|---|---|
| 1920 × 1080 | 960 × 864 | 32 | 108 |
| 1280 × 720 | 640 × 576 | 21 | 72 |

The overlay scales with the Browser Source. It reads the game over HTTP and reconnects after a bot
restart. Leave the source open. If OBS first opened the page before the bot started, refresh the source.
The WebSocket settings below are only for screenshots and replays.

### What viewers see

- The top bar shows the game, current map and local clock. **Play time** comes from the save.
- Party members appear below the game. During battle, the opponent panel shows the four DVs from
  0 to 15. The logs show up to five recent encounters and three shinies with their phase counts.
- The route panel cycles through grass or caves, surf and fishing. Each percentage is the species'
  share of encounters for that column before Repel. Fishing percentages assume a bite. The highlighted
  column in Gen 2 is the current time of day.
- **Missing from Pokédex** lists species on this map that you have yet to catch. It includes all listed
  times of day and encounter methods.
- Gen 1 shows the Kanto badges and one Day Care Pokémon. Gen 2 adds the Johto badges, a second
  Day Care slot and an egg when one is ready. Panels with no data hide automatically.

### Personal settings

The defaults work out of the box. For custom settings, copy
[`config.dist.js`](../../modules/web/static/stream-overlay/config.dist.js) to `config.js` in the same
folder. Edit the copy and refresh the Browser Source.

- `targets` limits the checklist to a fixed hunt across all maps. Use exact species names, for example
  `["Pinsir", "Scyther"]`. Caught species disappear. Use `[]` for local species.
- `pageSeconds` controls how long each route table or checklist page stays visible. The default is 10
  seconds and the minimum is 3.
- `hide` lists panels to hide, for example `["clock", "daycare"]`. The template lists all panel names.
- Set `animate` to `false` for a still opponent sprite.

## Screenshots and replays

[`profiles/obs.yml`](../../modules/config/templates/obs.yml)

The bot can tell OBS to take a screenshot or save the replay buffer when it finds a shiny, through OBS's
[WebSocket server](https://github.com/obsproject/obs-websocket). The OBS connection only starts when `screenshot` or
`replay_buffer` is on.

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
