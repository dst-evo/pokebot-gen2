import asyncio
import re
import sqlite3
import sys
from dataclasses import asdict
from threading import Thread
from typing import Callable, TypeVar

from aiohttp import web
from apispec import APISpec
from apispec.yaml_utils import load_operations_from_docstring
from PIL import Image

from modules import gb_info
from modules.alerts import alert_for_dashboard
from modules.game import get_current_game_data

from modules.console import console
from modules.context import context
from modules.items import get_item_bag, get_item_storage
from modules.last_run import EMULATION_SPEEDS
from modules.libmgba import inputs_to_strings
from modules.main import work_queue, submit_to_work_queue
from modules.map import get_effective_encounter_rates_for_current_map
from modules.memory import GameState, get_event_flag, get_game_state
from modules.modes import get_bot_mode_names
from modules.player import get_player, get_player_avatar
from modules.pokedex import get_pokedex
from modules.pokemon_party import get_party
from modules.pokemon_storage import get_pokemon_storage
from modules.recovery import running_recovery
from modules.runtime import get_base_path
from modules.shutdown import on_shutdown
from modules.state_cache import StateCacheItem
from modules.version import pokebot_version, pokebot_name
from modules.web.http_stream import EventStreamStoppedError, add_subscriber, event_stream_response, stop_event_stream
from modules.web.video_stream import SharedVideo, parse_fps

try:
    from modules.web import webrtc
except ModuleNotFoundError as error:
    # WebRTC is optional, so it's fine if its packages are missing (see `_get_webrtc_error()`.)
    # Any other missing module is a bug though.
    if error.name is None or error.name.split(".")[0] not in ("aiortc", "av"):
        raise
    webrtc = None

custom_state: dict = {}

# How many seconds a request waits for its turn in the main thread.
WORK_QUEUE_TIMEOUT = 20

T = TypeVar("T")


async def _stats_log_response(read_log: Callable[[], list]) -> web.Response:
    """
    Reads one of the logs in the stats database in a worker thread, so that a slow disk or a locked
    database holds up neither the bot nor any other request.
    """

    def read() -> list[dict]:
        return [entry.to_dict() for entry in read_log()]

    try:
        return web.json_response(await asyncio.to_thread(read))
    except sqlite3.OperationalError as error:
        return web.Response(text=f"The stats database could not be read: {error}", status=503)


async def _json_payload(request: web.Request) -> object:
    """
    :return: The request's JSON payload.
    :raises web.HTTPBadRequest: If the payload is not valid JSON (instead of a 500 Internal Server Error.)
    """
    try:
        return await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="The payload is not valid JSON.")


def _when_game_has_started(callback: Callable[[], T]) -> Callable[[], T | None]:
    """
    Wraps a callback that reads the current map, so it returns `None` until a save has been loaded
    or a new game started. Before that (title screen, intro) there is no current map to read.
    """
    from modules.memory import game_has_started

    return lambda: callback() if game_has_started() else None


async def _run_via_work_queue(callback: Callable[[], T]) -> T:
    """
    Runs a callback in the main thread (in between two frames) and waits for it to
    finish, without blocking the event loop.

    The HTTP server runs in a separate thread, so it must not access the emulator (or
    change the bot's state) directly. Anything that does needs to go through here.

    :param callback: The function that should be run in the main thread.
    :return: Whatever the callback returned.
    :raises web.HTTPServiceUnavailable: if the bot is too busy, or ends.
    """
    future = submit_to_work_queue(callback)
    try:
        return await asyncio.wait_for(asyncio.wrap_future(future), WORK_QUEUE_TIMEOUT)
    except TimeoutError:
        if future.done() and not future.cancelled():
            # The callback itself has raised it.
            raise
    except asyncio.CancelledError:
        # Either the bot has dropped the callback, or this request itself has been cancelled.
        if asyncio.current_task().cancelling():
            raise
    raise web.HTTPServiceUnavailable(text="The bot is busy or shutting down. Please try again.")


async def _update_via_work_queue(
    state_cache_entry: StateCacheItem, update_callback: callable, maximum_age_in_frames: int = 5
) -> None:
    """
    Ensures that an entry in the State cache is up-to-date.

    If not, it executes an update call in the main thread's work queue and will
    suppress any errors that occur.

    The reason we use a work queue is that the HTTP server runs in a separate thread
    and so is not synchronous with the emulator core. So if it were to read emulator
    memory, it might potentially get incomplete/garbage data.

    The work queue is just a list of callbacks that the main thread will execute
    after the current frame is emulated.

    Because these data-updating callbacks might fail anyway (due to the game being in
    a weird state or something like that), this function will just ignore these errors
    and pretend that the data has been updated.

    This means that the HTTP API will potentially return some outdated data, but it's
    just a reporting tool anyway.

    :param state_cache_entry: The state cache item that needs to be up-to-date.
    :param update_callback: A callback that will update the data in the state cache.
    :param maximum_age_in_frames: Defines how many frames old the data may be to still
                                  be considered up-to-date. If the data is 'younger'
                                  than or equal to that number of frames, this function
                                  will do nothing.
    """
    if state_cache_entry.age_in_frames < maximum_age_in_frames:
        return

    try:
        await _run_via_work_queue(update_callback)
    except web.HTTPServiceUnavailable:
        raise
    except Exception:
        console.print_exception()


def _set_held_buttons(buttons: list) -> None:
    """
    Replaces the set of buttons that are being held down in the emulator (only if the
    bot is in Manual mode.)

    Entries that are not a valid button name (case-insensitive) will be ignored.

    :param buttons: List of names of the buttons that should be held down.
    """
    possible_buttons = ["A", "B", "Select", "Start", "Right", "Left", "Up", "Down", "R", "L"]
    buttons_to_press = []
    for button in buttons:
        if not isinstance(button, str):
            continue
        for possible_button in possible_buttons:
            if button.lower() == possible_button.lower():
                buttons_to_press.append(possible_button)

    def update_inputs():
        if context.bot_mode == "Manual":
            context.emulator.reset_held_buttons()
            for button_to_press in buttons_to_press:
                context.emulator.hold_button(button_to_press)

    work_queue.put_nowait(update_inputs)


def _get_webrtc_error() -> str | None:
    """
    :return: A message explaining why WebRTC cannot be used, or `None` if it can.
    """
    if not context.config.http.webrtc.enabled:
        return "WebRTC is disabled. Set `webrtc.enabled` in `http.yml` to enable it."

    if webrtc is None:
        return (
            "WebRTC requires the `aiortc` package, which is not installed. You can install it with:\n"
            f'"{sys.executable}" -m pip install "aiortc~=1.10.0"'
        )

    return None


def _copy_screen() -> Image.Image | None:
    """A copy of the screen's pixels (for the main thread), or `None` while video is turned off."""
    return context.emulator.get_current_screen_image().convert("RGB") if context.video else None


def _query(request: web.Request) -> str:
    """Keeps the query (such as `?game=Yellow`) when redirecting to a dashboard page."""
    return f"?{request.query_string}" if request.query_string else ""


def http_server(host: str, port: int) -> web.AppRunner:
    """
    Run Flask server to make bot data available via HTTP requests.

    Requests that change something must be JSON and carry an `X-Pokebot` header, and only requests
    for a known host name are answered (see modules/web/request_checks.py).
    """

    if context.config.http.webrtc.enabled and (webrtc_error := _get_webrtc_error()) is not None:
        console.print(webrtc_error, style="yellow", markup=False, highlight=False, soft_wrap=True)

    route = web.RouteTableDef()

    @route.get("/player")
    async def http_get_player(request: web.Request):
        """
        ---
        get:
          description:
            Returns player rarely-changing player data such as name, TID, SID etc.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - player
        """

        if context.rom.is_gb:
            return web.json_response(await _run_via_work_queue(gb_info.get_player_dict))

        cached_player = context.state_cache.player
        await _update_via_work_queue(cached_player, get_player)

        try:
            data = cached_player.value.to_dict() if cached_player.value is not None else None
        except TypeError:
            data = None

        return web.json_response(data)

    @route.get("/player_avatar")
    async def http_get_player_avatar(request: web.Request):
        """
        ---
        get:
          description: >
            Current Game Boy map, tile coordinates, facing direction, travel mode and movement.
            Returns null before the game starts. Gen 1 uses map group 0.
          responses:
            200:
              description: Current avatar or null when no game is loaded.
              content:
                application/json:
                  schema:
                    type: object
                    nullable: true
                    properties:
                      map_group_and_number: {type: array, items: {type: integer}, minItems: 2, maxItems: 2}
                      map_name: {type: string}
                      local_coordinates: {type: array, items: {type: integer}, minItems: 2, maxItems: 2}
                      facing: {type: string, enum: [Down, Up, Left, Right]}
                      movement_type: {type: string, enum: [walking, cycling, surfing, unknown]}
                      is_moving: {type: boolean}
                      on_bike: {type: boolean}
                      flags:
                        type: object
                        properties:
                          OnFoot: {type: boolean}
                          Surfing: {type: boolean}
          tags:
            - player
        """

        avatar = await _run_via_work_queue(get_player_avatar)
        return web.json_response(avatar.to_dict() if avatar is not None else None)

    @route.get("/items")
    async def http_get_bag(request: web.Request):
        """
        ---
        get:
          description: Returns a list of all items in the bag and PC, and their quantities.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - player
        """

        if context.rom.is_gb:
            return web.json_response(await _run_via_work_queue(gb_info.get_items_dict))

        cached_bag = context.state_cache.item_bag
        cached_storage = context.state_cache.item_storage
        if cached_bag.age_in_seconds > 1:
            await _update_via_work_queue(cached_bag, get_item_bag)
        if cached_storage.age_in_seconds > 1:
            await _update_via_work_queue(cached_storage, get_item_storage)

        return web.json_response(
            {
                "bag": cached_bag.value.to_dict(),
                "storage": cached_storage.value.to_list(),
            }
        )

    @route.get("/party")
    async def http_get_party(request: web.Request):
        """
        ---
        get:
          description: Returns a detailed list of all Pokémon in the party.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - pokemon
        """
        cached_party = context.state_cache.party
        await _update_via_work_queue(cached_party, get_party)

        return web.json_response(cached_party.value.to_list())

    @route.get("/pokedex")
    async def http_get_pokedex(request: web.Request):
        """
        ---
        get:
          description: Returns the player's Pokédex (seen/caught).
          responses:
            200:
              content:
                application/json: {}
          tags:
            - pokemon
        """

        if context.rom.is_gb:
            return web.json_response(await _run_via_work_queue(gb_info.get_pokedex_dict))

        cached_pokedex = context.state_cache.pokedex
        if cached_pokedex.age_in_seconds > 1:
            await _update_via_work_queue(cached_pokedex, get_pokedex)

        return web.json_response(cached_pokedex.value.to_dict())

    @route.get("/pokemon_storage")
    async def http_get_pokemon_storage(request: web.Request):
        """
        ---
        get:
          description: Returns detailed information about all boxes in PC storage.
          parameters:
            - in: query
              name: format
              schema:
                type: string
              required: false
              description: >
                If this is set to `size-only` the endpoint will only report the
                number of Pokémon, not the full data.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - pokemon
        """

        if context.rom.is_gb:
            size_only = request.query.get("format") == "size-only"
            return web.json_response(
                await _run_via_work_queue(lambda: gb_info.get_pokemon_storage_dict(size_only=size_only))
            )

        cached_storage = context.state_cache.pokemon_storage
        await _update_via_work_queue(cached_storage, get_pokemon_storage)

        if "format" in request.query and request.query.getone("format") == "size-only":
            return web.json_response(
                {
                    "pokemon_stored": cached_storage.value.pokemon_count,
                    "boxes": [len(box.slots) for box in cached_storage.value.boxes],
                }
            )
        else:
            return web.json_response(cached_storage.value.to_dict())

    @route.get("/daycare")
    async def http_get_daycare(request: web.Request):
        """
        ---
        get:
          description: Returns information about which Pokémon have been deposited in the Daycare.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - pokemon
        """

        return web.json_response(await _run_via_work_queue(gb_info.get_daycare_dict))

    @route.get("/opponent")
    async def http_get_opponent(request: web.Request):
        """
        ---
        get:
          description: Returns detailed information about the current/recent encounter.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - pokemon
        """

        if context.state_cache.game_state.value != GameState.BATTLE:
            result = None
        elif context.rom.is_gb:
            from modules.pokemon_party import gb_opponent_info

            result = await _run_via_work_queue(gb_opponent_info)
        else:
            cached_opponent = context.state_cache.opponent
            if cached_opponent.value is not None:
                result = cached_opponent.value[0].to_dict()
            else:
                result = None

        return web.json_response(result)

    @route.get("/map")
    async def http_get_map(request: web.Request):
        """
        ---
        get:
          description: Returns data about the map and current tile that the player avatar is standing on.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - map
        """

        # Before a save is loaded (title screen, intro) there is no current map.
        return web.json_response(await _run_via_work_queue(_when_game_has_started(gb_info.get_map_dict)))

    @route.get("/guide")
    async def http_get_guide(request: web.Request):
        """
        ---
        get:
          description: >
            Where the player is in the dashboard's walkthrough guide (`/dashboard/guide`, Mewlax's
            Professor Oak Challenge for Pokémon Crystal): badges, owned Pokémon, the event flags the
            guide looks at, the current map, and from those the current part and step.
            `progress.living_dex` is the shiny living dex up to the next badge: `needed` (species
            name -> how many more shinies of it are of use), `missing` (species wanted by now that
            have no shiny), `have`, `total` and `held` (the shinies in the party, boxes and
            Day-Care); null until a save is loaded. The guide's
            text is `/static/guides/crystal-oak-challenge.json`. Gen 2 games only; otherwise
            `available` is false.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - map
        """
        from modules.guide import guide_response

        return web.json_response(await _run_via_work_queue(lambda: guide_response(context.rom)))

    @route.get("/trainer")
    async def http_get_trainer(request: web.Request):
        """
        ---
        get:
          description: >
            Everything the dashboard's Trainer page (`/dashboard/trainer`) shows, read in one go: the
            trainer (as `/player`), the party (as `/party`, plus each Pokémon's status condition, types,
            moves with PP, EXP and Pokérus), the Poké Balls in the bag and the PC, the bag's pockets and
            the PC's items, Pokédex counts, how full the PC boxes are, the active Repel, the Day-Care and,
            in Crystal, the Pokégear's phone contacts (`phone`: rematch and gift flags, call slots.)
            Game Boy games only, and only once a save is loaded; otherwise `available` is false.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - player
        """
        if not context.rom.is_gb:
            return web.json_response({"available": False, "reason": "The Trainer page only reads Game Boy games."})
        return web.json_response(await _run_via_work_queue(gb_info.get_trainer_dict))

    @route.get("/map_encounters")
    async def http_get_map_encounters(request: web.Request):
        """
        ---
        get:
          description: >
            Returns a list of encounters (both regular and effective, i.e. taking into account
            Repel status and the lead Pokémon's level.)
          responses:
            200:
              content:
                application/json: {}
          tags:
            - map
        """

        if context.rom.is_gb:
            return web.json_response(await _run_via_work_queue(_when_game_has_started(gb_info.get_map_encounters_dict)))

        effective_encounters = context.state_cache.effective_wild_encounters
        await _update_via_work_queue(effective_encounters, get_effective_encounter_rates_for_current_map)

        return web.json_response(effective_encounters.value.to_dict())

    @route.get("/map/{map_group:\\d+}/{map_number:\\d+}")
    async def http_get_map_by_group_and_number(request: web.Request):
        """
        ---
        get:
          description: Returns detailed information about a specific map.
          parameters:
            - in: path
              name: map_group
              schema:
                type: integer
              required: true
              default: 1
              description: Map Group ID (always 0 in Gen 1, which has no map groups)
            - in: path
              name: map_number
              schema:
                type: integer
              required: true
              default: 1
              description: Map Number ID
          responses:
            200:
              content:
                application/json: {}
          tags:
            - map
        """

        map_group = int(request.match_info["map_group"])
        map_number = int(request.match_info["map_number"])
        if not await _run_via_work_queue(lambda: gb_info.map_exists(map_group, map_number)):
            return web.Response(text=f"No such map: {map_group}, {map_number}", status=404)
        return web.json_response(await _run_via_work_queue(lambda: gb_info.get_map_dict(map_group, map_number)))

    @route.get("/game_state")
    async def http_get_game_state(request: web.Request):
        """
        ---
        get:
          description: Returns game state information.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - game
        """
        game_state = await _run_via_work_queue(get_game_state)
        if game_state is not None:
            game_state = game_state.name

        return web.json_response(game_state)

    @route.get("/custom_state")
    async def http_get_custom_state(request: web.Request):
        """
        ---
        get:
          description: >
            Returns a dictionary that can be filled with arbitrary data by bot plugins.
            The bot itself will not use this.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """
        return web.json_response(custom_state)

    @route.get("/event_flags")
    async def http_get_event_flags(request: web.Request):
        """
        ---
        get:
          description: Returns all event flags for the current save file (optional parameter `?flag=FLAG_NAME` to get a specific flag).
          parameters:
            - in: query
              name: flag
              schema:
                type: string
              required: false
              description: flag_name
          responses:
            200:
              content:
                application/json: {}
          tags:
            - game
        """

        flag = request.query.getone("flag", None)

        if flag and flag in get_current_game_data().event_flags:
            flags_to_read = [flag]
        else:
            flags_to_read = get_current_game_data().event_flags

        def read_event_flags():
            return {flag_name: get_event_flag(flag_name) for flag_name in flags_to_read}

        return web.json_response(await _run_via_work_queue(read_event_flags))

    @route.get("/encounter_log")
    async def http_get_encounter_log(request: web.Request):
        """
        ---
        get:
          description: Returns a detailed list of the recent 10 Pokémon encounters.
          parameters:
            - in: query
              name: current_game
              required: false
              schema:
                type: boolean
              description: Only list the running game's encounters, in a stats database that several games share.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        current_game_only = request.query.get("current_game") == "true"
        return await _stats_log_response(lambda: context.stats.get_encounter_log(current_game_only=current_game_only))

    @route.get("/shiny_log")
    async def http_get_shiny_log(request: web.Request):
        """
        ---
        get:
          description: >
            Returns a detailed list of the recent 10 shiny Pokémon encounters. The counts of all shinies are
            in `shiny_totals` of `/stats`.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        return await _stats_log_response(context.stats.get_shiny_log)

    @route.get("/encounter_rate")
    async def http_get_encounter_rate(request: web.Request):
        """
        ---
        get:
          description: Returns the current encounter rate (encounters per hour).
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        return web.json_response({"encounter_rate": context.stats.encounter_rate})

    @route.get("/stats")
    async def http_get_stats(request: web.Request):
        """
        ---
        get:
          description: Returns current phase and total statistics.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        return web.json_response(await _run_via_work_queue(lambda: context.stats.get_stats_snapshot()))

    dashboard_data = None

    @route.get("/dashboard_data")
    async def http_get_dashboard_data(request: web.Request):
        """
        ---
        get:
          description: Returns everything the live encounter dashboard (`/dashboard`) shows, read from the profile's stats database (read-only.)
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        nonlocal dashboard_data
        if dashboard_data is None:
            from modules.web.dashboard import DashboardData

            # A profile can write into another profile's (shared) stats database.
            database_path = getattr(context.stats, "database_path", None) or context.profile.path / "stats.db"
            dashboard_data = DashboardData(database_path, context.profile.path.name)

        bot_info = {
            "encounter_rate": context.stats.encounter_rate,
            "encounter_rate_at_1x": context.stats.encounter_rate_at_1x,
            "bot_mode": context.bot_mode,
        }
        # Only show this session's earnings for the running game. The mode publishes
        # its last known balance, so this thread never reads emulator memory.
        active_game = getattr(context.stats, "game", None)
        game = request.query.get("game") or active_game or None
        mode = context.bot_mode_instance
        if game == active_game and context.bot_mode == "Money Maker" and hasattr(mode, "money_stats"):
            bot_info["money_maker"] = mode.money_stats()
        # Reading the database blocks, so keep it off the event loop (it also serves the video stream.)
        return web.json_response(await asyncio.to_thread(dashboard_data.snapshot, bot_info, game))

    @route.get("/dashboard_history")
    async def http_get_dashboard_history(request: web.Request):
        """
        ---
        get:
          description: Returns the statistics on the dashboard's history page (`/dashboard/history`), read from the profile's stats database (read-only.)
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        nonlocal dashboard_data
        if dashboard_data is None:
            from modules.web.dashboard import DashboardData

            # A profile can write into another profile's (shared) stats database.
            database_path = getattr(context.stats, "database_path", None) or context.profile.path / "stats.db"
            dashboard_data = DashboardData(database_path, context.profile.path.name)

        return web.json_response(await asyncio.to_thread(dashboard_data.history, request.query.get("game") or None))

    def get_dashboard_data():
        nonlocal dashboard_data
        if dashboard_data is None:
            from modules.web.dashboard import DashboardData

            # A profile can write into another profile's (shared) stats database.
            database_path = getattr(context.stats, "database_path", None) or context.profile.path / "stats.db"
            dashboard_data = DashboardData(database_path, context.profile.path.name)
        return dashboard_data

    @route.get("/dashboard_status")
    async def http_get_dashboard_status(request: web.Request):
        """
        ---
        get:
          description: The newest encounter and the current shiny phase's length, for the status bar at the top of every dashboard page (read-only.)
          parameters:
            - in: query
              name: game
              required: false
              schema:
                type: string
              description: Only look at this game's encounters, in a stats database that several games share.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        game = request.query.get("game") or getattr(context.stats, "game", None) or None
        status = await asyncio.to_thread(get_dashboard_data().status, game)
        return web.json_response(status | {"alert": alert_for_dashboard(context.profile.path)})

    @route.get("/dashboard_shinies")
    async def http_get_dashboard_shinies(request: web.Request):
        """
        ---
        get:
          description: Every shiny in the profile's stats database, by Pokédex number (1-251), as the dashboard's Shinies page (`/dashboard/shinies`) shows them (read-only.)
          parameters:
            - in: query
              name: game
              schema:
                type: string
              required: false
              description: Only this game's shinies, in a stats database that several games share.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        data = get_dashboard_data()
        return web.json_response(await asyncio.to_thread(data.shinies, request.query.get("game") or None))

    @route.get("/dashboard_fights")
    async def http_get_dashboard_fights(request: web.Request):
        """
        ---
        get:
          description: The newest rematch rounds and trainer battles that the bot logged, as the dashboard's Fights page (`/dashboard/fights`) shows them (read-only.)
          parameters:
            - in: query
              name: game
              schema:
                type: string
              required: false
              description: Only this game's rounds and fights, in a stats database that several games share.
            - in: query
              name: profile
              schema:
                type: string
              required: false
              description: Only this profile's rounds and fights, in a stats database that several profiles share.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        data = get_dashboard_data()
        return web.json_response(
            await asyncio.to_thread(
                data.fights, request.query.get("game") or None, request.query.get("profile") or None
            )
        )

    @route.get("/dashboard_shiny_export")
    async def http_get_dashboard_shiny_export(request: web.Request):
        """
        ---
        get:
          description: One shiny as a PKHeX file. Gives the .pk1 (Gen 1 games) or .pk2 file the bot saved when it found the shiny, or else a .pk2 made from the stats database.
          parameters:
            - in: query
              name: encounter
              schema:
                type: integer
              required: true
              description: The shiny's encounter ID (from /dashboard_shinies).
            - in: query
              name: built
              schema:
                type: string
              required: false
              description: 1 to always make a .pk2 from the stats database.
          responses:
            200:
              content:
                application/octet-stream: {}
            404:
              description: There is no shiny encounter with this ID.
          tags:
            - stats
        """

        from modules.web.dashboard import shiny_export_response

        return await asyncio.to_thread(shiny_export_response, get_dashboard_data(), request.query)

    @route.get("/dashboard_about")
    async def http_get_dashboard_about(request: web.Request):
        """
        ---
        get:
          description: Version and environment shown on the dashboard's About page (`/dashboard/about`).
          responses:
            200:
              content:
                application/json: {}
          tags:
            - stats
        """

        from modules.web.dashboard import about_info

        return web.json_response(about_info(context.profile.path.name, "the bot's web server", False))

    live_view_reader = None

    @route.get("/dashboard_frame")
    async def http_get_dashboard_frame(request: web.Request):
        """
        ---
        get:
          description: The newest frame of the dashboard's optional live view (PNG), or 404 if `live_view` is off in `http.yml`. Asking for frames is what makes the bot write them.
          responses:
            200:
              content:
                image/png: {}
            404:
              description: Live view is off, or the bot has not written a frame yet.
          tags:
            - streams
        """

        nonlocal live_view_reader
        if live_view_reader is None:
            from modules.web.live_view import LiveViewReader

            live_view_reader = LiveViewReader(context.profile.path.name)

        from modules.web.live_view import live_view_response

        return live_view_response(await asyncio.to_thread(live_view_reader.get_frame))

    @route.get("/fps")
    async def http_get_fps(request: web.Request):
        """
        ---
        get:
          description: Returns a list of emulator FPS (frames per second), in intervals of 1 second, for the previous 60 seconds.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """

        if context.emulator is None:
            return web.json_response(None)
        else:
            return web.json_response(list(reversed(context.emulator._performance_tracker.fps_history)))

    @route.get("/bot_modes")
    async def http_get_bot_modes(request: web.Request):
        """
        ---
        get:
          description: Returns a list of installed bot modes.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """
        return web.json_response(get_bot_mode_names())

    @route.get("/emulator")
    async def http_get_emulator(request: web.Request):
        """
        ---
        get:
          description: Returns information about the emulator core + the current loaded game/profile.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """

        if context.emulator is None:
            return web.json_response(None)
        else:
            recovery = running_recovery()
            return web.json_response(
                {
                    "emulation_speed": context.emulation_speed,
                    "video_enabled": context.video,
                    "audio_enabled": context.audio,
                    "bot_mode": context.bot_mode,
                    "current_message": context.message,
                    "frame_count": context.emulator.get_frame_count(),
                    "current_fps": context.emulator.get_current_fps(),
                    "current_time_spent_in_bot_fraction": context.emulator.get_current_time_spent_in_bot_fraction(),
                    "profile": {"name": context.profile.path.name},
                    # The mode and speed from before Manual mode, unless the user has picked Manual like any mode.
                    "hand_back": asdict(context.hand_back_to) if context.hand_back_to else None,
                    # Why the bot has switched to Manual by itself.
                    "stopped": asdict(context.stopped) if context.stopped else None,
                    # How far the game would go back after a crash.
                    "seconds_since_checkpoint": round(recovery.seconds_since_checkpoint) if recovery else None,
                    "game": {
                        "title": context.rom.game_title,
                        "name": context.rom.game_name,
                        "language": str(context.rom.language),
                        "revision": context.rom.revision,
                    },
                }
            )

    @route.post("/emulator")
    async def http_post_emulator(request: web.Request):
        """
        ---
        post:
          description: Change some settings for the emulator. Accepts a JSON payload.
          requestBody:
            description: JSON payload
            content:
              application/json:
                schema: {}
                examples:
                  emulation_speed:
                    summary: Set emulation speed to 4x
                    value: {"emulation_speed": 4}
                  bot_mode:
                    summary: Set bot bode to spin
                    value: {"bot_mode": "Spin"}
                  video_enabled:
                    summary: Enable video
                    value: {"video_enabled": true}
                  audio_enabled:
                    summary: Disable audio
                    value: {"audio_enabled": false}
                  take_control:
                    summary: Switch to Manual at 1x, and remember the mode and speed for hand_back
                    value: {"take_control": true}
                  hand_back:
                    summary: Switch back to the mode and speed from before take_control (409 if there is none)
                    value: {"hand_back": true}
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """

        new_settings = await _json_payload(request)
        if not isinstance(new_settings, dict):
            return web.Response(text="This endpoint expects a JSON object as its payload.", status=422)

        # Taking control and handing back are shortcuts that can't be combined with other settings.
        for shortcut in ("take_control", "hand_back"):
            if shortcut in new_settings:
                if new_settings != {shortcut: True}:
                    return web.Response(text=f"`{shortcut}` must be `true`, and sent on its own.", status=422)
        takes_control = new_settings.get("take_control") is True
        if takes_control:
            new_settings = {"bot_mode": "Manual", "emulation_speed": 1}
        elif new_settings.get("hand_back"):
            if context.bot_mode != "Manual":
                return web.Response(text="The bot isn't in Manual mode, so there is nothing to hand back.", status=409)
            hunt = context.hand_back_to
            if hunt is None or hunt.bot_mode not in get_bot_mode_names():
                return web.Response(
                    text="There is no mode to hand back to. Pick a bot mode instead.",
                    status=409,
                )
            new_settings = asdict(hunt)

        # All settings are validated before any of them is applied, so that an invalid
        # request does not leave the settings half-changed.
        for key in new_settings:
            if key == "emulation_speed":
                # `True == 1` in Python, so booleans would otherwise pass as a speed of 1.
                speed = new_settings["emulation_speed"]
                if isinstance(speed, bool) or speed not in EMULATION_SPEEDS:
                    return web.Response(
                        text=f"Setting `emulation_speed` contains an invalid value ('{new_settings['emulation_speed']}')",
                        status=422,
                    )
            elif key == "bot_mode":
                if new_settings["bot_mode"] not in get_bot_mode_names():
                    return web.Response(
                        text=f"Setting `bot_mode` contains an invalid value ('{new_settings['bot_mode']}'). Possible values are: {', '.join(get_bot_mode_names())}",
                        status=422,
                    )
            elif key == "video_enabled":
                if not isinstance(new_settings["video_enabled"], bool):
                    return web.Response(
                        text="Setting `video_enabled` did not contain a boolean value.",
                        status=422,
                    )
            elif key == "audio_enabled":
                if not isinstance(new_settings["audio_enabled"], bool):
                    return web.Response(
                        text="Setting `audio_enabled` did not contain a boolean value.",
                        status=422,
                    )
            else:
                return web.Response(text=f"Unrecognised setting: '{key}'.", status=422)

        # These setters change the emulator's audio/video setup and update the GUI,
        # so this must run in the main thread to avoid race conditions.
        def apply_settings():
            if takes_control and context.bot_mode != "Manual":
                context.hand_back_to = context.current_hunt()
            if "emulation_speed" in new_settings:
                context.emulation_speed = new_settings["emulation_speed"]
            if "bot_mode" in new_settings:
                context.bot_mode = new_settings["bot_mode"]
            if "video_enabled" in new_settings:
                context.video = new_settings["video_enabled"]
            if "audio_enabled" in new_settings:
                context.audio = new_settings["audio_enabled"]

        # If the client goes away while waiting, the settings should still be applied.
        await asyncio.shield(_run_via_work_queue(apply_settings))
        return await http_get_emulator(request)

    @route.get("/input")
    async def http_get_input(request: web.Request):
        """
        ---
        get:
          description: Returns a list of currently pressed buttons.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """
        return web.json_response(inputs_to_strings(await _run_via_work_queue(context.emulator.get_inputs)))

    @route.post("/input")
    async def http_post_input(request: web.Request):
        """
        ---
        post:
          description: Sets which buttons are being pressed. Accepts a JSON payload.
          requestBody:
            description: JSON payload
            content:
              application/json:
                schema: {}
                examples:
                  press_right_and_b:
                    summary: Press Right an B
                    value: ["B", "Right"]
                  release_all_buttons:
                    summary: Release all buttons
                    value: []
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """
        new_buttons = await _json_payload(request)
        if not isinstance(new_buttons, list):
            return web.Response(text="This endpoint expects a JSON array as its payload.", status=422)

        _set_held_buttons(new_buttons)

        return web.Response(status=204)

    @route.get("/save_states")
    async def http_get_save_states(request: web.Request):
        """
        ---
        get:
          description: Returns the newest save state in the profile's `states/` directory, and the newest one
            that was made for a shiny encounter (each `null` if there is none).
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """
        from modules.web.save_states import latest_save_states

        return web.json_response(await asyncio.to_thread(latest_save_states, context.profile.path))

    @route.get("/save_states/preview")
    async def http_get_save_state_preview(request: web.Request):
        """
        ---
        get:
          description: Returns the screenshot stored in a save state (`?name=` one of the names `/save_states`
            returns) as a PNG.
          responses:
            200:
              content:
                image/png: {}
          tags:
            - emulator
        """
        from modules.web.save_states import find_save_state

        file = find_save_state(context.profile.path, request.query.get("name"))
        if file is None:
            return web.Response(text="There is no such save state.", status=404)
        data = await asyncio.to_thread(file.read_bytes)
        if not data.startswith(b"\x89PNG"):
            return web.Response(text="This save state has no picture.", status=404)
        return web.Response(body=data, content_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @route.post("/save_states/load")
    async def http_post_save_states_load(request: web.Request):
        """
        ---
        post:
          description: Loads a save state from the profile's `states/` directory and switches the bot to
            Manual mode at 1x speed. The current position is saved as a new save state first, so it is
            never lost. No save state is ever deleted. The game's save (with the PC boxes) goes back to
            what it was at the time of the state. Older states have no save in them and are refused with
            428, unless `without_save` is true. The save then stays as it is.
          requestBody:
            description: JSON payload
            content:
              application/json:
                schema: {}
                examples:
                  load:
                    summary: Load a save state
                    value: {"name": "2026-12-11_17-21-28_Shiny_Wooper.ss1"}
                  load_without_save:
                    summary: Load an older save state and keep the game's current save
                    value: {"name": "2026-12-11_17-21-28_Shiny_Wooper.ss1", "without_save": true}
          responses:
            200:
              content:
                application/json: {}
          tags:
            - emulator
        """
        from modules.load_position import UnpairedStateError, load_position, read_position
        from modules.save_state_file import SaveStateError
        from modules.web.save_states import describe_state, find_save_state

        payload = await _json_payload(request)
        name = payload.get("name") if isinstance(payload, dict) else None
        without_save = isinstance(payload, dict) and payload.get("without_save") is True
        file = find_save_state(context.profile.path, name)
        if file is None:
            return web.Response(text="There is no such save state.", status=404)
        try:
            position = await asyncio.to_thread(
                lambda: read_position(file.read_bytes(), context.rom, without_save=without_save)
            )
        except UnpairedStateError as error:
            return web.Response(text=str(error), status=428)
        except SaveStateError as error:
            return web.Response(text=str(error), status=422)
        loaded = describe_state(file)

        def load_state():
            previous_hunt = context.current_hunt() or context.hand_back_to
            load_position(position)
            context.hand_back_to = previous_hunt
            context.emulation_speed = 1

        # If the client goes away while waiting, the state should still be loaded completely.
        try:
            await asyncio.shield(_run_via_work_queue(load_state))
        except SaveStateError as error:
            return web.Response(text=str(error), status=422)
        except OSError as error:
            return web.Response(text=f"Nothing was loaded, because no backup could be made: {error}", status=507)

        return web.json_response({"loaded": loaded})

    @route.get("/stream_events")
    async def http_get_events_stream(request: web.Request):
        subscribed_topics = request.query.getall("topic", [])
        if len(subscribed_topics) == 0:
            return web.Response(
                text="You need to provide at least one `topic` parameter in the query.",
                status=422,
            )

        try:
            subscriber = add_subscriber(subscribed_topics)
        except ValueError as e:
            return web.Response(text=str(e), status=422)
        except EventStreamStoppedError as e:
            return web.Response(text=str(e), status=503)

        return await event_stream_response(request, subscriber)

    @route.get("/rtc/config")
    async def http_get_rtc_config(request: web.Request):
        """
        ---
        get:
          description: >
            Returns the ICE configuration (TURN servers and short-lived credentials) that a
            browser should use for its `RTCPeerConnection` before calling `/rtc`.
          responses:
            200:
              content:
                application/json: {}
            503:
              description: WebRTC is disabled or not installed.
          tags:
            - streams
        """
        if (error := _get_webrtc_error()) is not None:
            return web.Response(text=error, status=503, content_type="text/plain")

        return web.json_response(webrtc.get_client_config(), headers={"Cache-Control": "no-store"})

    @route.post("/rtc")
    async def http_post_rtc(request: web.Request):
        """
        ---
        post:
          description: >
            Answers a browser's WebRTC offer and sets up a connection that streams video and audio, and
            receives input via a data channel labelled `input`. The response contains the answer's `sdp`
            and `type`, as well as an `id` for the new connection that can be passed to `/rtc/close`.
          requestBody:
            description: The offer's session description.
            content:
              application/json:
                schema: {}
          responses:
            200:
              content:
                application/json: {}
            503:
              description: WebRTC is disabled or not installed.
          tags:
            - streams
        """
        if (error := _get_webrtc_error()) is not None:
            return web.Response(text=error, status=503, content_type="text/plain")

        params = await _json_payload(request)
        if not isinstance(params, dict) or not isinstance(params.get("sdp"), str) or "type" not in params:
            return web.Response(text="This endpoint expects a JSON object with `sdp` and `type`.", status=422)
        answer = await webrtc.answer_offer(params["sdp"], params["type"], _set_held_buttons)
        return web.json_response(answer)

    @route.post("/rtc/close")
    async def http_post_rtc_close(request: web.Request):
        """
        ---
        post:
          description: >
            Closes WebRTC connections, given the IDs that `/rtc` returned for them. Any buttons held
            down by those connections are released. Returns the IDs of the connections that have
            been closed; unknown IDs (e.g. of connections that have already been closed) are ignored.
          requestBody:
            description: JSON array of connection IDs
            content:
              application/json:
                schema: {}
                examples:
                  close_one_connection:
                    summary: Close one connection
                    value: ["0b7c3f4e-5d2a-4c8e-9f1b-2a6d8e4c1f3a"]
          responses:
            200:
              content:
                application/json: {}
            422:
              description: The payload is not a JSON array of strings.
            503:
              description: WebRTC is disabled or not installed.
          tags:
            - streams
        """
        if (error := _get_webrtc_error()) is not None:
            return web.Response(text=error, status=503, content_type="text/plain")

        try:
            connection_ids = await request.json()
        except ValueError:
            connection_ids = None
        if not isinstance(connection_ids, list) or not all(isinstance(id, str) for id in connection_ids):
            return web.Response(text="This endpoint expects a JSON array of connection IDs as its payload.", status=422)

        return web.json_response(await webrtc.close_connections(connection_ids))

    @route.post("/rtc/close_all")
    async def http_post_rtc_close_all(request: web.Request):
        """
        ---
        post:
          description: >
            Closes all WebRTC connections and releases any buttons they held down. Returns the IDs of
            the connections that have been closed.
          responses:
            200:
              content:
                application/json: {}
            503:
              description: WebRTC is disabled or not installed.
          tags:
            - streams
        """
        if (error := _get_webrtc_error()) is not None:
            return web.Response(text=error, status=503, content_type="text/plain")

        return web.json_response(await webrtc.close_all_connections())

    @route.get("/stream_output")
    async def http_get_stream_output(request: web.Request):
        """
        ---
        get:
          description: >
            The state of the bot's own stream (ffmpeg, set up in `stream.yml`): `enabled`, `state` (off,
            starting, live, retrying or stopping), `message`, `since`, `restarts`, `pauses` (how often the
            connection or the CPU held up the stream) and `longest_pause_seconds`, `fps`, `resolution`,
            `destinations` (with the stream keys hidden), `overlay`, and in `overlay_browser` how old the
            overlay's newest picture is and how much memory its browser needs.
          responses:
            200:
              content:
                application/json: {}
          tags:
            - streams
        """
        from modules.stream_output import get_stream_output

        stream_output = get_stream_output()
        if stream_output is None:
            return web.json_response({"enabled": False, "state": "off", "message": "The game has not started yet."})
        return web.json_response(stream_output.status())

    @route.post("/stream_output")
    async def http_post_stream_output(request: web.Request):
        """
        ---
        post:
          description: >
            Starts or stops the bot's own stream, with the settings `stream.yml` had when the bot
            started. Returns the stream's state (as GET does).
          requestBody:
            description: JSON payload
            content:
              application/json:
                schema: {}
                examples:
                  start:
                    summary: Start streaming
                    value: {"enable": true}
                  stop:
                    summary: Stop streaming
                    value: {"enable": false}
          responses:
            200:
              content:
                application/json: {}
            422:
              description: The payload is not valid, or the stream can't start (the reason is in `error`.)
            503:
              description: The game has not started yet.
          tags:
            - streams
        """
        from modules.stream_output import StreamConfigError, get_stream_output

        payload = await _json_payload(request)
        if not isinstance(payload, dict) or not isinstance(payload.get("enable"), bool):
            return web.json_response({"error": 'Send {"enable": true} or {"enable": false}.'}, status=422)
        stream_output = get_stream_output()
        if stream_output is None:
            return web.json_response({"error": "The game has not started yet."}, status=503)
        try:
            await asyncio.to_thread(stream_output.start if payload["enable"] else stream_output.stop)
        except StreamConfigError as error:
            return web.json_response({"error": str(error)}, status=422)
        return web.json_response(stream_output.status())

    shared_video: SharedVideo | None = None

    @route.get("/stream_video")
    async def http_get_video_stream(request: web.Request):
        """
        ---
        get:
          description: Stream emulator video, as PNG pictures that replace each other.
          parameters:
            - in: query
              name: fps
              schema:
                type: integer
                minimum: 1
                maximum: 60
                default: 30
              required: false
              description: The most pictures per second.
          responses:
            200:
              content:
                multipart/x-mixed-replace:
                  schema:
                    type: string
                    format: binary
            422:
              description: "`fps` is not a whole number from 1 to 60."
          tags:
            - streams
        """
        try:
            fps = parse_fps(request.query.get("fps"))
        except ValueError as error:
            return web.Response(text=str(error), status=422)

        nonlocal shared_video
        if shared_video is None:
            shared_video = SharedVideo(lambda: _run_via_work_queue(_copy_screen))
        return await shared_video.stream(request, fps)

    spec = APISpec(
        title=f"{pokebot_name} API",
        version=pokebot_version,
        openapi_version="3.0.3",
        info=dict(
            description=f"{pokebot_name} API",
            version=pokebot_version,
            license=dict(
                name="GNU General Public License v3.0",
                url="https://github.com/40Cakes/pokebot-gen3/blob/main/LICENSE",
            ),
        ),
        servers=[
            dict(
                description=f"{pokebot_name} server",
                url=f"http://{host}:{port}",
            )
        ],
    )

    # Everything until here is considered an API route that should be documented in Swagger.
    for api_route in route:
        if isinstance(api_route, web.RouteDef):
            path = re.sub("\\{([_a-zA-Z0-9]+)(:[^}]*)?}", "{\\1}", api_route.path)
            operations = load_operations_from_docstring(api_route.handler.__doc__)
            spec.path(path=path, operations=operations)

    # From here on out, any additional routes will NOT be documented in Swagger.
    @route.get("/api.json")
    async def http_get_api_json(request: web.Request):
        api_docs = spec.to_dict()
        api_docs["servers"][0]["url"] = f"http://{request.headers['host']}"

        return web.json_response(api_docs)

    @route.get("/docs")
    async def http_docs(request: web.Request):
        raise web.HTTPFound(location="/static/api-doc.html")

    @route.get("/static/stream-overlay/config.js")
    async def http_stream_overlay_config(request: web.Request):
        # A personal config is optional. Serve the defaults at the same URL on a fresh install.
        folder = get_base_path() / "modules" / "web" / "static" / "stream-overlay"
        config = folder / "config.js"
        return web.FileResponse(
            config if config.is_file() else folder / "config.dist.js", headers={"Cache-Control": "no-cache"}
        )

    @route.get("/stream-overlay")
    @route.get("/static/stream-overlay")
    @route.get("/static/stream-overlay/")
    async def http_stream_overlay_redirect(request: web.Request):
        raise web.HTTPFound(location="/static/stream-overlay/index.html")

    from modules.web.dashboard import add_dashboard_pages

    add_dashboard_pages(route, get_base_path() / "modules" / "web" / "static")

    play_live_view_reader = None

    @route.get("/play/stream")
    async def http_play_stream(request: web.Request):
        from modules.web.live_view import LiveViewReader, live_view_stream

        nonlocal play_live_view_reader
        if play_live_view_reader is None:
            play_live_view_reader = LiveViewReader(context.profile.path.name)
        try:
            fps = float(request.query.get("fps", "15"))
        except ValueError:
            fps = 15
        return await live_view_stream(request, play_live_view_reader, fps)

    @route.get("/play/settings")
    async def http_play_settings(request: web.Request):
        return web.json_response(
            {
                "keys": context.config.keys.gb.model_dump(),
                "live_view": {"enable": context.config.http.live_view.enable, "fps": context.config.http.live_view.fps},
                "speeds": list(EMULATION_SPEEDS),
                "bot_api": True,
                "control": False,
            }
        )

    @route.route("*", "/bot/{tail:.*}")
    async def http_dashboard_bot(request: web.Request):
        # The dashboard pages reach the bot's API under /bot/ (dashboard.py passes those on). Here,
        # in the bot itself, the same calls are simply the bot's own routes.
        # Without leading slashes, so that `/bot//other.example` can't redirect to another site.
        tail = request.match_info["tail"].lstrip("/\\")
        raise web.HTTPTemporaryRedirect(location=f"/{tail}{_query(request)}")

    @route.get("/control/{tail:.*}")
    async def http_dashboard_control(request: web.Request):
        # Editing settings goes through dashboard.py and its control helper (control.py), not the bot.
        return web.json_response(
            {
                "ok": False,
                "error": "Settings can only be changed through dashboard.py with its control helper, "
                "not through the bot's own web server.",
            },
            status=503,
        )

    @route.get("/")
    async def http_index(request: web.Request):
        raise web.HTTPFound(location="/static/index.html")

    route.static("/static", get_base_path() / "modules" / "web" / "static")

    from modules.web.bot_profile import is_meant_for_profile
    from modules.web.request_checks import default_host_names, host_check, is_changing_request_allowed

    @web.middleware
    async def changes_only_from_scripts(request: web.Request, handler):
        # Another web page can't send a JSON request with a custom header without asking first
        # (CORS), and this server never says yes. So a change can only come from a script, the
        # bot's own pages or the dashboard, not from any page open in the same browser.
        if not is_changing_request_allowed(request, "X-Pokebot"):
            return web.Response(
                status=403,
                text="Changes must be sent as JSON (Content-Type: application/json) with an `X-Pokebot: 1` header.",
            )
        return await handler(request)

    @web.middleware
    async def only_for_this_profile(request: web.Request, handler):
        profile = context.profile.path.name if context.profile is not None else ""
        if not is_meant_for_profile(request, profile):
            return web.json_response(
                {"ok": False, "error": f"This bot runs the profile '{profile}', so nothing was changed."}, status=409
            )
        return await handler(request)

    allowed_hosts = default_host_names() | set(context.config.http.http_server.allowed_hosts)
    server = web.Application(middlewares=[host_check(allowed_hosts), changes_only_from_scripts, only_for_this_profile])
    server.add_routes(route)

    async def end_event_stream(_: web.Application) -> None:
        # Its requests never end by themselves, so without this, closing the server would wait for them.
        await asyncio.to_thread(stop_event_stream)

    server.on_shutdown.append(end_event_stream)

    # How long requests that are still being answered may take once the bot ends.
    return web.AppRunner(server, shutdown_timeout=2)


def start_http_server(host: str, port: int):
    web_app = http_server(host, port)

    def run_server(runner: web.AppRunner):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(runner.setup())
        server = web.TCPSite(runner, host, port)
        try:
            loop.run_until_complete(server.start())
        except OSError as error:
            # Most often another bot (another profile) already uses the port. The bot carries on without it.
            console.print(
                f"[bold yellow]The HTTP server could not start on {host}:{port} ({error.strerror or error}). "
                "The bot runs without it, so the dashboard can't reach it. Is another bot already using this port? "
                "Change `port` under `http_server` in http.yml.[/]"
            )
            loop.run_until_complete(runner.cleanup())
            loop.close()
            return
        on_shutdown("The HTTP server", lambda seconds: _stop_loop(loop, thread, seconds))
        loop.run_forever()
        loop.run_until_complete(runner.cleanup())

    thread = Thread(target=run_server, args=(web_app,), daemon=True)
    thread.start()


def _stop_loop(loop: asyncio.AbstractEventLoop, thread: Thread, seconds: float) -> None:
    loop.call_soon_threadsafe(loop.stop)
    thread.join(seconds)
