🏠 [Wiki Home](../Readme.md)

# 📺 OBS Config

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

`shiny_delay` - in the Gen 3 bot, pauses the bot for this many seconds after a shiny so viewers can react. It has no
effect in the Game Boy games, where the bot stops in Manual mode at every shiny anyway.
