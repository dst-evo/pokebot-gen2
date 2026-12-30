import gc
import queue
import sys
import time
from collections import deque
from concurrent.futures import Future
from typing import Generator, Callable, TypeVar

from modules.alerts import send_waiting_alerts
from modules.console import console
from modules.context import context
from modules.discord import send_alert
from modules.hunt_monitor import HuntMonitor
from modules.memory import get_game_state
from modules.modes import BotMode, BotModeError, FrameInfo, StuckError, get_bot_listeners, get_bot_mode_by_name
from modules.plugins import plugin_profile_loaded, load_built_in_plugins
from modules.recovery import running_recovery
from modules.shutdown import FatalError, on_shutdown, raise_if_requested
from modules.state_cache import StateCache
from modules.stats import StatsDatabase
from modules.tasks import get_global_script_context, get_tasks
from modules.watchdog import watchdog

# Contains a queue of tasks that should be run the next time a frame completes.
# This is currently used by the HTTP server component (which runs in a separate thread) to trigger things
# such as extracting the current party, which need to be done from the main thread.
# Each entry here will be executed exactly once and then removed from the queue.
work_queue: queue.Queue[Callable[[], object]] = queue.Queue()


# Keeps a list of inputs that have been pressed for each frame so that the HTTP server
# can fetch and accumulate them for its `Inputs` stream event.
inputs_each_frame: deque[int] = deque(maxlen=128)


# How long the requests of other threads may hold up a frame, which takes 16.7 ms at 1x speed.
WORK_QUEUE_SECONDS_PER_FRAME = 0.005


class FrameConsumer:
    """
    Something that looks at every frame but that the game does not need, such as the stream. If it fails, the error is
    printed once and it gets a break, which doubles every time up to a minute.
    """

    FIRST_BREAK = 1.0
    LONGEST_BREAK = 60.0

    def __init__(self, name: str, on_frame: Callable[[object], None]):
        self._name = name
        self._on_frame = on_frame
        self._last_error: str | None = None
        self._next_try = 0.0
        self._break = self.FIRST_BREAK

    def on_frame(self, emulator) -> None:
        if self._last_error is not None and time.monotonic() < self._next_try:
            return
        try:
            self._on_frame(emulator)
        except Exception as error:
            self._next_try = time.monotonic() + self._break
            self._break = min(self.LONGEST_BREAK, self._break * 2)
            message = f"{type(error).__name__}: {error}"
            if message != self._last_error:
                console.print(f"[yellow]{self._name} has a problem and is tried again later ({message}).[/]")
            self._last_error = message
        else:
            self._last_error = None
            self._break = self.FIRST_BREAK


class ManualBotMode(BotMode):
    @staticmethod
    def name() -> str:
        return "Manual"

    def run(self) -> Generator:
        yield


def prepare_bot_mode() -> None:
    """
    Makes the running bot mode match `context.bot_mode`, before the next frame is emulated.

    The mode can be changed at any time (bot window, HTTP API, dashboard), including straight from
    one mode to another without going through Manual. In that case the old mode's generators (and
    any battle handler it had started) are dropped, so that the new mode starts on this frame instead
    of the old one carrying on under the new name.
    """
    if context.bot_mode == "Manual":
        if not isinstance(context.bot_mode_instance, ManualBotMode):
            context.emulator.reset_held_buttons()
        context.bot_mode_instance = ManualBotMode()
        return

    if len(context.controller_stack) > 0 and (
        context.bot_mode_instance is None or context.bot_mode_instance.name() != context.bot_mode
    ):
        reason = getattr(context.bot_mode_instance, "manual_handoff_reason", None)
        context.controller_stack = []
        context.emulator.reset_held_buttons()
        if reason:
            context.message = reason
            context.set_manual_mode(notify=False)
            context.bot_mode_instance = ManualBotMode()
            return

    if len(context.controller_stack) == 0:
        bot_mode_class = get_bot_mode_by_name(context.bot_mode)
        if bot_mode_class is None:
            # Such as a Gen 2 mode (Headbutt) for a Gen 1 game, from last_run.json or the API.
            context.message = f"{context.rom.game_name} has no '{context.bot_mode}' mode."
            console.print(f"[yellow]{context.message} Switched to Manual mode.[/]")
            context.set_manual_mode()
            context.bot_mode_instance = ManualBotMode()
        else:
            context.bot_mode_instance = bot_mode_class()
            context.bot_mode_instance.on_start()
            context.controller_stack.append(context.bot_mode_instance.run())


def finish_last_run() -> None:
    """After a crash: tells the stats what they missed, or leaves the game to the user if that is not certain."""
    recovery = running_recovery()
    if recovery is None:
        return
    recovery.reconcile(context.stats)
    context.stats.trainer_log.follow(recovery)
    if recovery.problem is not None:
        console.print(f"[bold yellow]{recovery.problem}[/]")
        context.message = recovery.problem
        context.set_manual_mode()


def stop_or_try_again(monitor: HuntMonitor, message: str, may_try_again: bool = True) -> None:
    """After an error in a bot mode: starts it again if that is safe, otherwise leaves the game to the user."""
    context.emulator.reset_held_buttons()
    if may_try_again and monitor.may_try_again(context.bot_mode_instance):
        # The next frame creates the mode again.
        context.controller_stack = []
        return
    context.message = message
    context.set_manual_mode()


def main_loop() -> None:
    """
    This function is run after the user has selected a profile and the emulator has been started.
    """
    try:
        if context.rom.game_name.startswith("Unsupported "):
            console.print("\n[red bold]You are running an unsupported game![/]")
            console.print(
                "\n[red]This ROM does not appear to be an exact copy of an original game.\nIt's possible that is has been modified, or that it got corrupted while dumping the cartridge.\nWhile this might still work, chances are that some or all bot functions will not.[/]"
            )
            console.print("\n[red bold]Please do not ask for support if there are any problem with this game.[/]\n")

        context.state_cache = StateCache()
        context.stats = StatsDatabase(context.profile)
        finish_last_run()

        # Built-in plugins are only loaded if some bot configuration actually requires them.
        # Since profile configuration can override global configuration, they can only be
        # loaded at this point where the profile has been loaded and so the full config is
        # available.
        #
        # Regular (user-provided) plugins need to be loaded in `pokebot.py` as early as possible
        # because they might add bot modes.
        load_built_in_plugins()
        send_waiting_alerts(context.profile.path, send_alert)
        plugin_profile_loaded(context.profile)

        if context.config.http.http_server.enable:
            from modules.web.http import start_http_server

            start_http_server(
                host=context.config.http.http_server.ip,
                port=context.config.http.http_server.port,
            )

        frame_consumers: list[FrameConsumer] = []
        if context.config.http.live_view.enable:
            from modules.web.live_view import LiveViewWriter

            try:
                writer = LiveViewWriter(context.profile.path.name, context.config.http.live_view.fps)
                frame_consumers.append(FrameConsumer("The live view", writer.on_frame))
            except OSError as error:
                console.print(f"[bold yellow]Live view is off: {error}[/]")

        from modules.runtime import get_base_path
        from modules.stream_output import StreamConfigError, StreamOutput, set_stream_output, stream_overlay_url

        http_config = context.config.http.http_server
        stream_output = StreamOutput(
            lambda: context.config.stream,
            get_base_path() / "profiles",
            context.emulator.get_image_dimensions(),
            stream_overlay_url(http_config.ip, http_config.port) if http_config.enable else None,
            context.emulator.get_sample_rate,
        )
        set_stream_output(stream_output)
        frame_consumers.append(FrameConsumer("The stream", stream_output.on_frame))
        on_shutdown("The stream", lambda seconds: stream_output.stop())
        if context.config.stream.enable:
            try:
                stream_output.start()
            except StreamConfigError as error:
                console.print(f"Stream is off: {error}", style="bold yellow", markup=False, highlight=False)

        context.bot_listeners = get_bot_listeners(context.rom)
        previous_frame_info: FrameInfo | None = None
        monitor = HuntMonitor()
        # Everything that has been loaded by now stays. Looking through it for garbage again and again would hold up
        # a frame each time.
        gc.collect()
        gc.freeze()

        while True:
            raise_if_requested()

            # Process work queue, which can be used to get the main thread to access the emulator
            # at a 'safe' time (i.e. not in the middle of emulating a frame.)
            run_work_queue_callbacks()

            context.frame += 1

            game_state = get_game_state()
            if context.rom.is_gb:
                # Gen 1/2 have neither Gen 3's task system nor its script context structure.
                script_stack = []
                active_tasks = []
            else:
                script_context = get_global_script_context()
                script_stack = script_context.stack if script_context is not None and script_context.is_active else []
                task_list = get_tasks()
                if task_list is not None:
                    active_tasks = [task.symbol.lower() for task in task_list]
                else:
                    active_tasks = []

            frame_info = FrameInfo(
                frame_count=context.emulator.get_frame_count(),
                game_state=game_state,
                active_tasks=active_tasks,
                script_stack=script_stack,
                controller_stack=[controller.__qualname__ for controller in context.controller_stack],
                previous_frame=previous_frame_info,
            )

            # Reset all bot listeners if the emulator has been reset.
            if previous_frame_info is not None and previous_frame_info.frame_count > frame_info.frame_count:
                context.state_cache.reset()
                context.bot_listeners = get_bot_listeners(context.rom)

            try:
                prepare_bot_mode()
                monitor.on_frame(context.bot_mode_instance)
                for listener in context.bot_listeners.copy():
                    listener.handle_frame(context.bot_mode_instance, frame_info)
                if context.bot_mode == "Manual":
                    context.controller_stack = []
                if len(context.controller_stack) > 0:
                    next(context.controller_stack[-1])
            except (StopIteration, GeneratorExit):
                context.controller_stack.pop()
            except BotModeError as e:
                console.print(str(e), markup=False)
                # Most of these say what is missing or unclear, and that does not change by itself.
                stop_or_try_again(monitor, str(e), may_try_again=isinstance(e, StuckError))
            except TimeoutError as e:
                console.print_exception()
                raise FatalError(f"Something in the game took too long ({e}).") from e
            except Exception as e:
                console.print_exception()
                message = f"Internal Bot Error: {str(e)}"
                if context.debug:
                    context.emulator.reset_held_buttons()
                    context.message = message
                    context.debug_stepping_mode()
                    if hasattr(sys, "gettrace") and sys.gettrace() is not None:
                        breakpoint()
                else:
                    stop_or_try_again(monitor, message)

            inputs_each_frame.append(context.emulator.get_inputs())
            context.emulator.run_single_frame()
            watchdog.on_frame()
            for consumer in frame_consumers:
                consumer.on_frame(context.emulator)
            previous_frame_info = frame_info
            previous_frame_info.previous_frame = None

    except Exception as error:
        console.print_exception(show_locals=True)
        raise FatalError(f"{type(error).__name__}: {error}") from error


T = TypeVar("T")


def submit_to_work_queue(callback: Callable[[], T]) -> Future[T]:
    """
    Schedules a callback to be run in the main thread (in between two frames.)

    Code running in other threads (such as the HTTP server) must not access the
    emulator (or change the bot's state) directly. Otherwise the reads/writes
    might happen while the emulation of a frame is in progress, potentially
    leading to invalid data being read or settings being changed mid-frame.

    So anything that wants to interact with the emulator from another thread
    needs to go through this.

    If the callback raises an exception, it is stored in the returned future
    rather than raised in the main thread (where it would end the bot.) So
    callers need to check the future's result, or errors will go unnoticed.

    :param callback: The function that should be run in the main thread.
    :return: A future that will contain whatever the callback returned.
    """
    future = Future()

    def run_callback():
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(callback())
        except Exception as e:
            future.set_exception(e)

    run_callback.cancel = future.cancel
    work_queue.put_nowait(run_callback)
    return future


def cancel_work_queue() -> None:
    """For the end of the bot: nobody runs these any more, and whoever waits for them should know."""
    while True:
        try:
            callback = work_queue.get_nowait()
        except queue.Empty:
            return
        cancel = getattr(callback, "cancel", None)
        if cancel is not None:
            cancel()
        work_queue.task_done()


_reported_work_queue_errors: set[str] = set()


def run_work_queue_callbacks(seconds: float = WORK_QUEUE_SECONDS_PER_FRAME) -> None:
    """
    Runs at least one callback, and more only until `seconds` have passed. The others have to wait for the next
    frame, so that a flood of requests can't hold up the game.

    Runs what other threads have put on `work_queue`. An exception in one callback is printed (once per kind
    of error) and does not end the bot: these callbacks come from the HTTP server and stream clients.
    """
    deadline = time.perf_counter() + seconds
    while True:
        try:
            callback = work_queue.get_nowait()
        except queue.Empty:
            return
        try:
            callback()
        except Exception as error:
            key = f"{getattr(callback, '__qualname__', repr(callback))}: {type(error).__name__}: {error}"
            if key not in _reported_work_queue_errors:
                _reported_work_queue_errors.add(key)
                console.print(f"[yellow]A background request failed and was skipped ({key}).[/]")
        finally:
            work_queue.task_done()
        if time.perf_counter() >= deadline:
            return
