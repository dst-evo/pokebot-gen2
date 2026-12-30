"""
The events that clients of the bot's HTTP API can subscribe to (`/stream_events`), such as the dashboard and
the stream overlay.

One thread (`run_watcher()`) compares the game's state with what it was before, about 60 times per second, and
puts a message into the queue of every client that subscribed to what has changed. It starts with the first
client, sleeps while there is none, and ends with the HTTP server (`stop_event_stream()`).

Each client's request sends its queue to the browser (`event_stream_response()`). A client that is too slow
to keep up is disconnected. Browsers then connect again by themselves and load the current state.
"""

import asyncio
import itertools
import json
import queue
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from enum import IntFlag, auto
from queue import Queue, Empty
from threading import Thread
from time import sleep, time
from typing import TYPE_CHECKING, Iterable, TypeVar

from aiohttp import web

from modules import gb_info
from modules.console import console
from modules.context import context
from modules.libmgba import inputs_to_strings
from modules.main import work_queue, inputs_each_frame, submit_to_work_queue
from modules.map import get_effective_encounter_rates_for_current_map
from modules.memory import GameState
from modules.player import get_player, get_player_avatar
from modules.pokedex import get_pokedex
from modules.pokemon import get_opponent
from modules.pokemon_party import get_party

if TYPE_CHECKING:
    from modules.stats import Encounter

T = TypeVar("T")

update_interval_in_ms = 1000 / 60
queue_size = 10
# How long one message may take to reach a client before it is disconnected.
SEND_TIMEOUT_SECONDS = 10
# How long a client that is being disconnected gets for the end of the response.
CLOSE_TIMEOUT_SECONDS = 1
WATCHER_STOP_TIMEOUT_SECONDS = 2
# How long the watcher waits before it goes on after an error in its preparations.
WATCHER_RETRY_SECONDS = 1


class DataSubscription(IntFlag):
    Player = auto()
    PlayerAvatar = auto()
    Party = auto()
    Pokedex = auto()
    Opponent = auto()
    WildEncounter = auto()
    FishingAttempt = auto()
    GameState = auto()
    Map = auto()
    MapTile = auto()
    MapEncounters = auto()
    PokenavCall = auto()
    BotMode = auto()
    Message = auto()
    EmulatorSettings = auto()
    Inputs = auto()
    PerformanceData = auto()
    CustomEvent = auto()

    @classmethod
    def all_names(cls):
        return cls.__members__.keys()


class ThreadSafeEvent(asyncio.Event):
    """An `asyncio.Event` that other threads may set. Has to be created in the event loop it belongs to."""

    def __init__(self):
        super().__init__()
        self._event_loop = asyncio.get_running_loop()

    def set(self):
        try:
            self._event_loop.call_soon_threadsafe(super().set)
        except RuntimeError:
            pass  # The server has stopped and closed its event loop, so nobody waits for this any more.


@dataclass(eq=False)
class Subscriber:
    """One client of `/stream_events`."""

    client_id: int
    topics: frozenset[str]
    flags: int
    messages: queue.Queue[str]
    new_message: ThreadSafeEvent
    # Set once the client gets no more messages, because it was too slow or because the bot stops. It is
    # apart from the messages, so that it also reaches a request that is stuck sending one.
    closed: ThreadSafeEvent


class EventStreamStoppedError(RuntimeError):
    """The bot is shutting down, so there are no more events to subscribe to."""


# The HTTP server's thread adds and removes subscribers while the watcher's thread sends to them. Whoever
# changes the three values below (or needs them to match each other) has to hold this lock. Nothing that
# may take long, such as sending to a client, may happen while holding it.
_lock = threading.Lock()
_wake_watcher = threading.Condition(_lock)
subscribers: list[Subscriber] = []
subscriptions: dict[str, int] = dict.fromkeys(DataSubscription.all_names(), 0)
_client_ids = itertools.count(1)

_watcher_thread: Thread | None = None
_watcher_stop_event = threading.Event()
custom_events_queue: Queue[str] = Queue()


def add_subscriber(subscribed_topics: Iterable[str]) -> Subscriber:
    """
    Registers a client (from the HTTP server's event loop), and starts the watcher if this is the first one.

    :raises ValueError: If a topic does not exist.
    :raises EventStreamStoppedError: If the bot is shutting down.
    """
    global _watcher_thread, _watcher_stop_event

    topics = frozenset(subscribed_topics)
    flags = 0
    for topic in topics:
        if topic not in DataSubscription.all_names():
            raise ValueError(f"Topic '{topic}' does not exist.")
        flags |= DataSubscription[topic]

    subscriber = Subscriber(
        client_id=next(_client_ids),
        topics=topics,
        flags=flags,
        messages=queue.Queue(maxsize=queue_size),
        new_message=ThreadSafeEvent(),
        closed=ThreadSafeEvent(),
    )
    with _lock:
        if _watcher_thread is None or not _watcher_thread.is_alive():
            _watcher_stop_event = threading.Event()
            _watcher_thread = Thread(
                target=run_watcher, args=(_watcher_stop_event,), name="HTTP event watcher", daemon=True
            )
            _watcher_thread.start()
        elif _watcher_stop_event.is_set():
            raise EventStreamStoppedError("The bot is shutting down.")
        subscribers.append(subscriber)
        for topic in topics:
            subscriptions[topic] += 1
        _wake_watcher.notify_all()
    return subscriber


def remove_subscriber(subscriber: Subscriber) -> bool:
    """
    Ends a subscription and tells its request so. Does nothing if that has happened already.

    :return: Whether the client was still subscribed.
    """
    with _lock:
        if subscriber not in subscribers:
            return False
        subscribers.remove(subscriber)
        for topic in subscriber.topics:
            subscriptions[topic] -= 1
    subscriber.closed.set()
    return True


def stop_event_stream(timeout: float = WATCHER_STOP_TIMEOUT_SECONDS) -> bool:
    """
    Ends the watcher and all subscriptions, for when the HTTP server stops.

    :return: Whether the watcher's thread has ended in time. It is a daemon thread, so it can't keep the bot
             from exiting either way.
    """
    with _lock:
        thread = _watcher_thread
        _watcher_stop_event.set()
        _wake_watcher.notify_all()
        remaining = list(subscribers)
    for subscriber in remaining:
        remove_subscriber(subscriber)
    if thread is None:
        return True
    thread.join(timeout)
    return not thread.is_alive()


def send_custom_http_stream_event(event_data: str) -> None:
    """
    Sends a custom event via the HTTP stream endpoint.
    This can be used by plugins to communicate things to API consumers.
    The 'vanilla' bot doesn't use this.

    :param event_data: An arbitrary string that can be interpreted by HTTP stream clients.
    """
    # Without a listener nothing would empty the queue, and the next one would get events from long ago.
    if subscriptions["CustomEvent"] > 0:
        custom_events_queue.put_nowait(event_data)


def _encounter_key(encounter: "Encounter | None") -> tuple | None:
    # Encounters that are not logged have no ID, so the time has to tell them apart.
    return None if encounter is None else (encounter.encounter_id, encounter.encounter_time)


def run_watcher(stop_event: threading.Event) -> None:
    """The watcher's thread: watches the game whenever there are subscribers."""
    while True:
        with _lock:
            _wake_watcher.wait_for(lambda: subscribers or stop_event.is_set())
        if stop_event.is_set():
            return
        try:
            watch_game(stop_event)
        except Exception:
            console.print_exception()
            stop_event.wait(WATCHER_RETRY_SECONDS)


def _wait_for_main_thread(future: Future[T], stop_event: threading.Event) -> T:
    """Waits for something from the work queue, but not beyond the end of the watcher."""
    while True:
        try:
            return future.result(timeout=0.25)
        except TimeoutError:
            if future.done() or stop_event.is_set():
                raise


def watch_game(stop_event: threading.Event) -> None:
    """Sends events about everything that changes, until there are no subscribers left."""
    update_interval = update_interval_in_ms / 1000
    previous_second = int(time())

    if context.state_cache.player_avatar.value is not None:
        map_group_and_number = context.state_cache.player_avatar.value.map_group_and_number
        map_local_coordinates = context.state_cache.player_avatar.value.local_coordinates
    else:
        map_group_and_number = (-1, -1)
        map_local_coordinates = (-1, -1)

    previous_game_state = {
        "party": context.state_cache.party.frame,
        "pokedex": context.state_cache.pokedex.frame,
        "opponent": context.state_cache.opponent.frame,
        "wild_encounter": _encounter_key(context.stats.last_encounter),
        "fishing_attempt": context.state_cache.fishing_attempt.frame,
        "player": context.state_cache.player.frame,
        "player_avatar": context.state_cache.player_avatar.value,
        "map_group_and_number": map_group_and_number,
        "map_local_coordinates": map_local_coordinates,
        "map_encounters": context.state_cache.effective_wild_encounters.frame,
        "pokenav_calls": (
            context.stats.current_shiny_phase.pokenav_calls if context.stats.current_shiny_phase is not None else 0
        ),
        "game_state": context.state_cache.game_state.value,
    }
    previous_emulator_state = {
        "bot_mode": context.bot_mode,
        "emulation_speed": context.emulation_speed,
        "audio_enabled": context.audio,
        "video_enabled": context.video,
        "inputs": inputs_each_frame[-1] if len(inputs_each_frame) > 0 else 0,
        "message": context.message,
    }

    last_error = None
    while len(subscribers) > 0 and not stop_event.is_set():
        try:
            current_second = int(time())
            # This thread must not read emulator memory itself. The main loop updates the game
            # state in the state cache every frame.
            current_game_state = context.state_cache.game_state.value
            if current_game_state is None:
                # The state cache has just been reset (e.g. after loading a save state with a lower
                # frame count) and the main thread hasn't read the game state again yet.
                current_game_state = previous_game_state["game_state"]

            if current_second != previous_second:
                send_message(None, data=None, event_type="Ping")

                if subscriptions["PerformanceData"] > 0:
                    send_message(
                        DataSubscription.PerformanceData,
                        data={
                            "fps": context.emulator.get_current_fps(),
                            "frame_count": context.emulator.get_frame_count(),
                            "current_time_spent_in_bot_fraction": context.emulator.get_current_time_spent_in_bot_fraction(),
                            "encounter_rate": context.stats.encounter_rate,
                        },
                        event_type="PerformanceData",
                    )

            if subscriptions["Player"] > 0:
                if context.state_cache.player.age_in_frames >= 60:
                    # If the cached party data is too old, tell the main thread to update it at the next
                    # possible opportunity.
                    work_queue.put_nowait(get_player)
                if (
                    context.state_cache.player.frame != previous_game_state["player"]
                    and context.state_cache.player.value is not None
                ):
                    previous_game_state["player"] = context.state_cache.player.frame
                    send_message(
                        DataSubscription.Player, data=context.state_cache.player.value.to_dict(), event_type="Player"
                    )

            watching_map = (
                subscriptions["Map"] > 0 or subscriptions["MapTile"] > 0
            ) and current_game_state == GameState.OVERWORLD
            cached_avatar = context.state_cache.player_avatar
            if (subscriptions["PlayerAvatar"] > 0 or watching_map) and cached_avatar.age_in_frames > 4:
                work_queue.put_nowait(get_player_avatar)

            # Compare immutable snapshots. Frame numbers can repeat after a reset or a state load.
            avatar = cached_avatar.value
            if (
                subscriptions["PlayerAvatar"] > 0
                and cached_avatar.has_value
                and avatar != previous_game_state["player_avatar"]
            ):
                previous_game_state["player_avatar"] = avatar
                send_message(
                    DataSubscription.PlayerAvatar,
                    data=avatar.to_dict() if avatar is not None else None,
                    event_type="PlayerAvatar",
                )

            if subscriptions["Party"] > 0:
                if context.state_cache.party.age_in_frames >= 60:
                    # If the cached party data is too old, tell the main thread to update it at the next
                    # possible opportunity.
                    work_queue.put_nowait(get_party)
                if (
                    context.state_cache.party.frame != previous_game_state["party"]
                    and context.state_cache.party.value is not None
                ):
                    previous_game_state["party"] = context.state_cache.party.frame
                    send_message(
                        DataSubscription.Party, data=context.state_cache.party.value.to_list(), event_type="Party"
                    )

            if subscriptions["Pokedex"] > 0:
                if context.state_cache.pokedex.age_in_seconds > 0:
                    # If the cached Pokédex data is too old, tell the main thread to update it at the next
                    # possible opportunity.
                    work_queue.put_nowait(get_pokedex)
                if (
                    context.state_cache.pokedex.frame != previous_game_state["pokedex"]
                    and context.state_cache.pokedex.value is not None
                ):
                    previous_game_state["pokedex"] = context.state_cache.pokedex.frame
                    send_message(
                        DataSubscription.Pokedex, data=context.state_cache.pokedex.value.to_dict(), event_type="Pokedex"
                    )

            if subscriptions["Opponent"] > 0:
                if current_game_state == GameState.BATTLE:
                    if context.state_cache.opponent.age_in_frames >= 60:
                        # If the cached opponent data is too old, tell the main thread to update it at the next
                        # possible opportunity.
                        work_queue.put_nowait(get_opponent)
                    if (
                        context.state_cache.opponent.frame != previous_game_state["opponent"]
                        and context.state_cache.opponent.value is not None
                    ):
                        previous_game_state["opponent"] = context.state_cache.opponent.frame
                        party = context.state_cache.opponent.value
                        data = party[party.active_index]
                        if data is not None:
                            data = data.to_dict()
                        send_message(DataSubscription.Opponent, data=data, event_type="Opponent")
                elif previous_game_state["game_state"] == GameState.BATTLE:
                    send_message(DataSubscription.Opponent, data=None, event_type="Opponent")

            if subscriptions["WildEncounter"] > 0:
                last_encounter = context.stats.last_encounter
                encounter_key = _encounter_key(last_encounter)
                if last_encounter is not None and encounter_key != previous_game_state["wild_encounter"]:
                    send_message(
                        DataSubscription.WildEncounter,
                        data=last_encounter.to_dict(),
                        event_type="WildEncounter",
                    )
                    previous_game_state["wild_encounter"] = encounter_key

            if subscriptions["FishingAttempt"] > 0:
                if context.state_cache.fishing_attempt.value != context.stats.last_fishing_attempt:
                    context.state_cache.fishing_attempt = context.stats.last_fishing_attempt
                    send_message(
                        DataSubscription.FishingAttempt,
                        data=context.stats.last_fishing_attempt.to_dict(),
                        event_type="FishingAttempt",
                    )

            if subscriptions["GameState"] > 0 and current_game_state != previous_game_state["game_state"]:
                send_message(DataSubscription.GameState, data=current_game_state.name, event_type="GameState")

            if watching_map and avatar is not None:
                current_map = avatar.map_group_and_number
                current_coords = avatar.local_coordinates
                if current_map != previous_game_state["map_group_and_number"]:
                    if subscriptions["Map"] > 0:
                        # Read tiles on the emulator thread for the same map as this snapshot.
                        data = _wait_for_main_thread(
                            submit_to_work_queue(lambda: gb_info.get_map_dict(*current_map)), stop_event
                        )
                        data["player_position"] = current_coords
                        send_message(DataSubscription.Map, data=data, event_type="MapChange")
                    if subscriptions["MapEncounters"] > 0:
                        work_queue.put_nowait(get_effective_encounter_rates_for_current_map)
                    previous_game_state["map_group_and_number"] = current_map
                if current_coords != previous_game_state["map_local_coordinates"]:
                    send_message(DataSubscription.MapTile, data=current_coords, event_type="MapTileChange")
                    previous_game_state["map_local_coordinates"] = current_coords

            if subscriptions["MapEncounters"] > 0 and current_game_state is GameState.OVERWORLD:
                if context.state_cache.effective_wild_encounters.age_in_frames >= 300:
                    # If the cached encounter data is too old, tell the main thread to update it at the next
                    # possible opportunity.
                    work_queue.put_nowait(get_effective_encounter_rates_for_current_map)
                if (
                    context.state_cache.effective_wild_encounters.frame != previous_game_state["map_encounters"]
                    and context.state_cache.effective_wild_encounters.value is not None
                ):
                    encounters = context.state_cache.effective_wild_encounters.value
                    previous_game_state["map_encounters"] = context.state_cache.effective_wild_encounters.frame
                    send_message(DataSubscription.MapEncounters, data=encounters.to_dict(), event_type="MapEncounters")

            if subscriptions["PokenavCall"] > 0:
                if (
                    context.stats.current_shiny_phase is not None
                    and previous_game_state["pokenav_calls"] != context.stats.current_shiny_phase.pokenav_calls
                ):
                    if previous_game_state["pokenav_calls"] < context.stats.current_shiny_phase.pokenav_calls:
                        # Only report a Pokénav call if the number has increased. It will 'decrease' (reset
                        # to 0) when the shiny phase ends.
                        send_message(DataSubscription.PokenavCall, data=None, event_type="PokenavCall")
                    previous_game_state["pokenav_calls"] = context.stats.current_shiny_phase.pokenav_calls

            if subscriptions["BotMode"] > 0 and context.bot_mode != previous_emulator_state["bot_mode"]:
                previous_emulator_state["bot_mode"] = context.bot_mode
                send_message(DataSubscription.BotMode, data=context.bot_mode, event_type="BotMode")

            if subscriptions["Message"] > 0 and context.message != previous_emulator_state["message"]:
                previous_emulator_state["message"] = context.message
                send_message(DataSubscription.Message, data=context.message, event_type="Message")

            if subscriptions["Inputs"] > 0:
                combined_inputs = 0
                for _ in range(len(inputs_each_frame)):
                    combined_inputs |= inputs_each_frame.popleft()

                if combined_inputs != previous_emulator_state["inputs"]:
                    previous_emulator_state["inputs"] = combined_inputs
                    send_message(DataSubscription.Inputs, data=inputs_to_strings(combined_inputs), event_type="Inputs")

            if subscriptions["EmulatorSettings"] > 0:
                if context.emulation_speed != previous_emulator_state["emulation_speed"]:
                    previous_emulator_state["emulation_speed"] = context.emulation_speed
                    send_message(
                        DataSubscription.EmulatorSettings, data=context.emulation_speed, event_type="EmulationSpeed"
                    )

                if context.audio != previous_emulator_state["audio_enabled"]:
                    previous_emulator_state["audio_enabled"] = context.audio
                    send_message(DataSubscription.EmulatorSettings, data=context.audio, event_type="AudioEnabled")

                if context.video != previous_emulator_state["video_enabled"]:
                    previous_emulator_state["video_enabled"] = context.video
                    send_message(DataSubscription.EmulatorSettings, data=context.video, event_type="VideoEnabled")

            if custom_events_queue.qsize() > 0:
                try:
                    while True:
                        custom_event = custom_events_queue.get_nowait()
                        if subscriptions["CustomEvent"] > 0:
                            send_message(
                                DataSubscription.CustomEvent,
                                data=custom_event,
                                event_type="CustomEvent",
                                do_not_json_encode=True,
                            )
                except Empty:
                    pass

            if current_game_state != previous_game_state["game_state"]:
                previous_game_state["game_state"] = current_game_state

            if current_second != previous_second:
                previous_second = current_second

        except Exception as error:
            # A single failed update must not kill this thread, or every client would stop
            # receiving events (including pings) while their connections stay open.
            if repr(error) != last_error:
                last_error = repr(error)
                console.print_exception()

        sleep(update_interval)


def send_message(
    subscription_flag: DataSubscription | None,
    data: str | list | tuple | dict | int | float | None,
    event_type: str | None = None,
    do_not_json_encode: bool = False,
) -> None:
    if event_type is not None:
        message = f"event: {event_type}\ndata: {json.dumps(data) if not do_not_json_encode else data}"
    else:
        message = f"data: {json.dumps(data)}"

    with _lock:
        recipients = [s for s in subscribers if subscription_flag is None or s.flags & subscription_flag]
    for subscriber in recipients:
        try:
            subscriber.messages.put_nowait(message)
        except queue.Full:
            if remove_subscriber(subscriber):
                console.print(f"[yellow]Queue for client [bold]{subscriber.client_id}[/] was full. Disconnecting.[/]")
        else:
            subscriber.new_message.set()


async def _send_messages(response: web.StreamResponse, subscriber: Subscriber) -> None:
    await response.write(b"retry: 2500\n\n")
    while True:
        await subscriber.new_message.wait()
        subscriber.new_message.clear()
        while True:
            try:
                message = subscriber.messages.get_nowait()
            except Empty:
                break
            await asyncio.wait_for(response.write(message.encode() + b"\n\n"), SEND_TIMEOUT_SECONDS)


async def event_stream_response(request: web.Request, subscriber: Subscriber) -> web.StreamResponse:
    """Answers a request for `/stream_events`: sends events until the client goes away or is too slow."""
    tasks = []
    try:
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        sending = asyncio.create_task(_send_messages(response, subscriber))
        # Watched next to the sending, which may be stuck because the client doesn't read.
        tasks = [sending, asyncio.create_task(subscriber.closed.wait())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if sending.done():
            sending.result()
        response.force_close()
        await asyncio.wait_for(response.write_eof(), CLOSE_TIMEOUT_SECONDS)
    except TimeoutError:
        # Closing the connection normally would wait for the client to read the rest.
        if request.transport is not None:
            request.transport.abort()
    except ConnectionError:
        pass  # The client has gone away.
    finally:
        remove_subscriber(subscriber)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    return response
