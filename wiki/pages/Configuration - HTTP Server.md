🏠 [Wiki Home](../Readme.md)

# 📡 HTTP Server Config

[`profiles/http.yml`](../../modules/config/templates/http.yml)

The bot has a built-in HTTP server that serves data about the running game and the bot, the
[encounter dashboard](Encounter%20Dashboard.md), and an API to control the bot.

Only one bot at a time can run the HTTP server on a port. If you run several bots, give each a different `port`.

## HTTP server
`http_server`:

`enable` - turn the HTTP server on or off (default: off).

`ip` - the address to listen on. Keep `127.0.0.1` unless you know you need more: the server has no password and can
control the bot. To open the dashboard from other devices, use the read-only
[standalone dashboard](Encounter%20Dashboard.md#2-standalone) instead. Its
[Play page](Encounter%20Dashboard.md#play-page-dashboardplay) reaches this server on `127.0.0.1` for the buttons and
the bot mode and speed.

`port` - the port to listen on (default: 8888).

## Live view
`live_view` turns on the optional live video on the [encounter dashboard's Play page](Encounter%20Dashboard.md#play-page-dashboardplay).
It doesn't need the HTTP server.

`enable` - let dashboards ask for screenshots (default: off).

`fps` - the most screenshots per second the bot takes while a dashboard is watching (up to 30, default 2; 10-15 is good for playing on the dashboard's Play page).

## WebRTC
`webrtc.enabled` streams video and audio to the test page and takes inputs back. It needs the `aiortc` package,
which the bot doesn't install. Off by default. The dashboard's Play page doesn't use it: it gets the picture through
`live_view` (see [Encounter Dashboard](Encounter%20Dashboard.md#play-page-dashboardplay)).

## Pages and endpoints

With the server on, these pages are available:

- Encounter dashboard: [http://127.0.0.1:8888/dashboard](http://127.0.0.1:8888/dashboard),
  [http://127.0.0.1:8888/dashboard/history](http://127.0.0.1:8888/dashboard/history), `/dashboard/play`,
  `/dashboard/settings`
  (read-only here: only the [standalone dashboard](Encounter%20Dashboard.md#settings-page-dashboardsettings) with
  the control helper can change settings) and `/dashboard/about`
- API documentation (Swagger UI): [http://127.0.0.1:8888/docs/](http://127.0.0.1:8888/docs/)
- Test page: [http://127.0.0.1:8888/](http://127.0.0.1:8888/), in the dashboard's dark palette, with a link to
  the dashboard

What works in the Game Boy games:

| Endpoints | State |
|-----------|-------|
| `/party`, `/opponent`, `/stream_events` | ✅ Work |
| `/stats`, `/encounter_log`, `/shiny_log`, `/encounter_rate`, `/dashboard_data`, `/dashboard_history`, `/dashboard_frame`, `/dashboard_about` | ✅ Work (from the stats database) |
| `/emulator`, `/input`, `/fps`, `/bot_modes`, `/custom_state` | ✅ Work (emulator and bot control) |
| `/player`, `/map`, `/pokedex` | ⚠️ Return `null` |
| `/items`, `/pokemon_storage`, `/daycare`, `/event_flags`, `/map_encounters`, `/map/{group}/{number}` | ❌ Read Gen 3 memory or map data; not ported |

The stream overlay (`/stream-overlay`) is built for Gen 3 and has not been ported.
