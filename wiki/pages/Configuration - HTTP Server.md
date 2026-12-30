🏠 [Wiki Home](../Readme.md)

# 📡 HTTP Server Config

[`profiles/http.yml`](../../modules/config/templates/http.yml)

The bot has a built-in HTTP server that serves data about the running game and the bot, the
[encounter dashboard](Encounter%20Dashboard.md), and an API to control the bot.

Only one bot at a time can run the HTTP server on a port. If you run several bots, give each a different `port`.

## HTTP server
`http_server`:

`enable` - turn the HTTP server on or off (default: on). The dashboard's Play, Trainer and Guide pages and its status
bar need it. The dashboard's Settings page has a switch for it.

`ip` - the address to listen on. Keep `127.0.0.1` unless you know you need more: the server has no password and can
control the bot. To open the dashboard from other devices, use the read-only
[standalone dashboard](Encounter%20Dashboard.md#2-standalone) instead. Its
[Play page](Encounter%20Dashboard.md#play-page-dashboardplay) reaches this server on `127.0.0.1` for the buttons and
the bot mode and speed.

`port` - the port to listen on (default: 8888).

`allowed_hosts` - host names the server answers to, besides IP addresses, `localhost` and this computer's own
name (default: none). Requests for any other name are refused (HTTP 421), so a web page can't reach the bot through
a name of its own that points at your computer (DNS rebinding). Add a name here if you open the server with one,
for example `[pokebot.example.org]`.

Requests that change something (`POST /emulator`, `/input`, `/save_states/load`, ...) must be JSON
(`Content-Type: application/json`) and carry an `X-Pokebot: 1` header. A web page on another site can't send that
without asking first, and the server never says yes, so other pages open in your browser can't control the bot.
Scripts only need to add the header:

```
curl -X POST -H "Content-Type: application/json" -H "X-Pokebot: 1" -d '{"bot_mode": "Manual"}' http://127.0.0.1:8888/emulator
```

A script can also name the profile that a request is meant for, with an `X-Pokebot-Profile: <profile>` header. If the
bot runs another profile by then, it answers HTTP 409 and changes nothing.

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
  [http://127.0.0.1:8888/dashboard/history](http://127.0.0.1:8888/dashboard/history), `/dashboard/shinies`,
  `/dashboard/trainer`, [Guide](http://127.0.0.1:8888/dashboard/guide), `/dashboard/play`,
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
| `/trainer`, `/guide` | Trainer details and guide progress. The guide follows Gen 2 games. |
| `/stream-overlay` | [OBS Browser Source](Configuration%20-%20OBS.md#stream-overlay) for either generation |
| `/stats`, `/encounter_log`, `/shiny_log`, `/encounter_rate`, `/dashboard_data`, `/dashboard_status`, `/dashboard_history`, `/dashboard_frame`, `/dashboard_about` | ✅ Work (from the stats database) |
| `/emulator`, `/input`, `/fps`, `/bot_modes`, `/custom_state`, `/save_states` | ✅ Work (emulator and bot control) |
| `/player`, `/pokedex`, `/items`, `/pokemon_storage`, `/daycare`, `/event_flags` | ✅ Work (game data, see below) |
| `/map`, `/map/{group}/{number}`, `/map_encounters` | ✅ Work (map and encounter data, see below) |
| `/player_avatar` | ✅ Current map, position, direction and movement in both generations |

### Recent encounters and lifetime statistics

| Request | What it returns |
|---|---|
| `GET /encounter_log` | Up to ten recent logged encounters across the database. |
| `GET /encounter_log?current_game=true` | Up to ten logged encounters from the running game, even when another game logged the most recent encounter. |
| `GET /shiny_log` | Up to ten recent completed shiny phases across the database. A battle outcome can still be pending. |
| `GET /stats` | Current phase, per-species summaries, lifetime totals and `shiny_totals` from one snapshot. |
| `GET /stream_events?topic=WildEncounter` | Live encounters, including those omitted from the database when `log_encounters` is off. Such events have a null `encounter_id`. |

Use `shiny_totals.first_phase_start` for the start of the first phase in the database. It is `null`
until there is a phase. For lifetime results look up a species in `shiny_totals.species`. For example,
this excerpt from `/stats` describes two obtained shiny Pidgey and one that got away.

```json
{
  "shiny_totals": {
    "first_phase_start": "2026-12-01T10:00:00+00:00",
    "species": {
      "Pidgey": {"index": 16, "obtained": 2, "missed": 1}
    }
  }
}
```

The index is the National Pokédex number. All Unown letters share one entry. Catches, gifts,
eggs and hatches count as obtained. A wild battle with no outcome yet counts in neither column.
See [shared statistics](Customisation%20-%20Statistics%20Database.md#shared-statistics) for the scope of each count.

### Guide progress

Without a Gen 2 ROM, `GET /guide` returns `available: false` and omits `progress`.
At the Gen 2 title screen, `progress.living_dex` is `null`. Once play begins,
the [Guide page](Encounter%20Dashboard.md#shiny-living-dex) uses these fields.

| Field under `progress` | Meaning |
|---|---|
| `part`, `part_number` | Story progress from badges and the Elite Four. |
| `step`, `phase` | Section ID and `catch` or `evolve`. Search all parts for the ID since an earlier section can be current. Both fields are `null` when `goal_next` is true. |
| `sections[step].to_catch` | Remaining catches or breeding tasks, including shiny counts or an open choice. `caught` also checks story flags. `done` includes evolutions. |
| `behind`, `here` | Unfinished earlier sections and sections matching the current map. |
| `living_dex.held` | Number of shinies currently held per species, excluding eggs. |
| `living_dex.needed` | Additional copies that could cover that species or its later stages before the next goal. A missing value is unknown. Zero means covered or currently unnecessary. |
| `living_dex.missing` | Uncovered stages, including eligible choices and optional targets. |
| `living_dex.have`, `living_dex.total` | Covered and required stages. Use these for progress. Summing `needed` can count the same evolution more than once. |

### Game data in the Game Boy games

These endpoints return the same JSON as in Gen 3 wherever the Game Boy games have the same thing. What is different:

- `/player` returns `null` for `secret_id` and reports `male` for `gender` outside Crystal.
  Extra fields: `generation`, `rival_name`, `badges`, `play_time` and, in Gen 2, `moms_money`. Gen 1 has no
  registered item (`registered_item` is `null`).
- `/player_avatar` returns `null` before the game starts. During play, `map_group_and_number` is a pair
  (group 0 in Gen 1), `map_name` matches the name in `/map`, and `local_coordinates` is the tile pair
  `[x, y]`. The `facing` field is `Down`, `Up`, `Left` or `Right`. The `movement_type` field is `walking`,
  `cycling`, `surfing` or `unknown`. A stopped cyclist still has `on_bike: true` and `is_moving: false`.
  The `flags` object includes `OnFoot` and `Surfing`. Subscribe to `/stream_events?topic=PlayerAvatar`
  for changes, including a return to `null` on reset. Use `MapTile` for tile changes alone.
- `/pokedex`: `seen` and `owned`, up to #151 in Gen 1 and #251 in Gen 2.
- `/items`: item names come from the ROM (`POTION`, `POKé BALL`). Gen 2 fills `items`, `key_items`, `poke_balls`
  and `tms_hms`; `berries` is always empty (berries are regular items there). Gen 1 has one pocket, so everything
  is in `items`.
- `/pokemon_storage`: 14 boxes in Gen 2 and 12 in Gen 1, with 20 Pokémon each. Boxes are lists, so slots have a
  `slot_index` but no `row` or `column`, and `wallpaper_id` is `null`. Gen 1 boxes have no names (`BOX 1` to
  `BOX 12`). `?format=size-only` works as in Gen 3.
- `/daycare`: Day-Care Pokémon gain experience as they walk, but no step count is kept for them, so
  `pokemon1_steps` and `pokemon2_steps` are `null`; `pokemon1_new_level` is the level their experience has reached
  (their `level` is the level they were left at). In Gen 2, `pokemon1` is with the Day-Care Man and `pokemon2`
  with the Day-Care Lady, `step_counter` counts down to the next egg check, and `has_egg`/`egg` show an egg waiting
  to be picked up. `compatibility` follows the game's rules (egg groups, gender, Ditto, DVs, OT). Gen 1 keeps a
  single Pokémon (`pokemon1`) and has no breeding.
- `/event_flags`: the flag names from pret's disassemblies (for example `EVENT_GOT_TOTODILE_FROM_ELM`,
  `EVENT_BEAT_FALKNER`, `EVENT_FOLLOWED_OAK_INTO_LAB`), with `?flag=NAME` as in Gen 3.
- `/map` and `/map/{group}/{number}`: maps come straight from the ROM. `map` has `map_group`, `map_number`,
  `name` (`ROUTE_29`), `pretty_name` (`Route 29`), `size`, `connections`, `warps` and `object_templates`, plus
  `tileset` and `is_pokemon_center`; Gen 3-only properties such as weather or elevation are left out. Each tile
  has `type` (`land`, `wall` or `water`), `has_encounters`, `collision`, `is_surfing_possible`, `ledge_directions`,
  `wall_sides` and `is_pc`. Gen 1 has no map groups: use group `0` (for example `/map/0/12` for Route 1).
- `/map_encounters`: `regular` has land, surfing and fishing (Old, Good and Super Rod) encounters for the current
  map; `effective` merges them by species and takes a Repel into account. Encounter rates in `regular` are the
  game's chance per step out of 256. In Gen 2 the land encounters are those for the current time of day, and the
  extra `land_encounters_by_time_of_day` has morning, day and night; surfing levels include the up to 4 extra
  levels the game adds. Rock Smash, Headbutt trees and swarms are not included (`rock_smash_encounters` is
  always empty). Fishing is only listed on maps with water.

Add `/stream-overlay` as an [OBS Browser Source](Configuration%20-%20OBS.md#stream-overlay) for Gen 1 or Gen 2.
