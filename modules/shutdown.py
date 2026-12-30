"""
The one way in which the bot ends, whether it was asked to or something has gone wrong.

Everything that wants the bot to end only says so: `request_stop()` from any thread or signal handler, or by raising
`FatalError` in the main thread. The main loop then ends in between two frames, and `end_process()` cleans up once: it
notes the position of the game first (that matters most), then stops the threads that serve the web pages, Discord,
OBS and the stream, and ends the process. No thread can keep the process alive after that, so a service manager always
sees how it ended and can start it again.
"""

import os
import sys
import threading
import time
from typing import Callable, NoReturn

from modules.console import console, print_if_possible

# Service managers usually wait at least 30 seconds before they kill a process that does not stop.
SECONDS_TO_STOP = 25
SECONDS_FOR_WORKERS = 8

# Not a `threading.Event`: a signal handler that interrupts `Event.set()` and calls it again would wait forever.
_requested = False
_finished = threading.Event()
_timer: threading.Timer | None = None
_workers: dict[str, Callable[[float], object]] = {}
_workers_lock = threading.Lock()


class StopRequested(SystemExit):
    """Ends the main loop because somebody asked for it."""


class FatalError(SystemExit):
    """
    Something is broken that the bot can't go on with. It ends with exit code 1, so that a service manager starts it
    again. As a `SystemExit`, it is not mistaken for an error of a bot mode, which only ends that mode.
    """

    def __init__(self, reason: str):
        super().__init__(1)
        self.reason = reason

    def __str__(self) -> str:
        return self.reason


def request_stop() -> None:
    """Asks the main loop to end after the current frame. Can be called from everywhere, and more than once."""
    global _requested, _timer
    if _requested:
        return
    _requested = True
    # In case the main thread is stuck. The last noted position is then what the bot goes on from.
    _timer = threading.Timer(SECONDS_TO_STOP, _give_up)
    _timer.daemon = True
    _timer.start()


def is_stop_requested() -> bool:
    return _requested


def wait_until_finished(timeout: float) -> bool:
    return _finished.wait(timeout)


def raise_if_requested() -> None:
    if _requested:
        raise StopRequested(0)


def on_shutdown(name: str, stop: Callable[[float], object]) -> None:
    """
    Registers how to stop something that runs next to the main loop.

    :param stop: Is called with the number of seconds it may take, in a thread of its own.
    """
    with _workers_lock:
        _workers[name] = stop


def run_until_done(name: str, job: Callable[[], object]) -> None:
    """Runs something in the background that should be finished before the bot ends, but can't keep it from ending."""

    def run():
        try:
            job()
        finally:
            with _workers_lock:
                _workers.pop(name, None)

    thread = threading.Thread(target=run, name=name, daemon=True)
    on_shutdown(name, thread.join)
    thread.start()


def stop_workers(seconds: float = SECONDS_FOR_WORKERS) -> list[str]:
    """Stops them all at the same time. :return: The names of those that did not make it."""
    with _workers_lock:
        workers = dict(_workers)
        _workers.clear()
    deadline = time.monotonic() + seconds
    threads = {}
    for name, stop in workers.items():
        threads[name] = threading.Thread(target=_stop_worker, args=(name, stop, seconds), daemon=True)
        threads[name].start()
    for thread in threads.values():
        thread.join(max(0.0, deadline - time.monotonic()))
    return [name for name, thread in threads.items() if thread.is_alive()]


def _stop_worker(name: str, stop: Callable[[float], object], seconds: float) -> None:
    try:
        stop(seconds)
    except Exception as error:
        print_if_possible(f"[yellow]{name} did not stop cleanly ({type(error).__name__}).[/]")


def run_until_the_end(main_loop: Callable[[], None], before_exit: Callable[[], None] | None = None) -> NoReturn:
    """Runs the bot and ends the process, whatever happens."""
    try:
        main_loop()
        exit_code = 0
    except FatalError as error:
        print_if_possible(f"[bold red]The bot has to stop: {error}[/]")
        # If it was asked to stop anyway, e.g. while it waited for the stats database, starting it again is wrong.
        exit_code = 0 if _requested else 1
        _note_error(str(error))
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else int(error.code is not None)
    except KeyboardInterrupt:
        exit_code = 0
    except BaseException as error:
        try:
            console.print_exception()
        except (Exception, SystemExit):
            pass
        exit_code = 1
        _note_error(f"{type(error).__name__}: {error}")
    end_process(exit_code, before_exit)


def _note_error(reason: str) -> None:
    from modules.alerts import note_error
    from modules.context import context

    if context.profile is not None:
        note_error(context.profile.path, reason)


def end_process(exit_code: int, before_exit: Callable[[], None] | None = None) -> NoReturn:
    # From here on, the timer limits how long the clean-up can take.
    request_stop()
    try:
        exit_code = _clean_up() or exit_code
        if _timer is not None:
            _timer.cancel()
        if before_exit is not None:
            # On Windows, this waits for the user to read the messages.
            before_exit()
    except BaseException as error:
        print_if_possible(f"[red]The bot did not end cleanly ({type(error).__name__}: {error}).[/]")
        exit_code = exit_code or 1
    finally:
        _finished.set()
        _exit_now(exit_code)


def _clean_up() -> int:
    """:return: 1 if the position of the game could not be saved, otherwise 0."""
    from modules.context import context
    from modules.main import cancel_work_queue

    exit_code = 0
    print_if_possible("[yellow]Shutting down...[/]")
    cancel_work_queue()
    if context.stats is not None:
        try:
            context.stats.roll_back()
        except Exception as error:
            print_if_possible(f"[yellow]The stats could not be closed cleanly ({error}).[/]")
    emulator = context.emulator
    if emulator is not None:
        try:
            emulator.reset_held_buttons()
            emulator.save_before_exit()
        except Exception as error:
            print_if_possible(
                f"[bold red]The position of the game could not be saved: {error}[/]\n"
                "[red]The bot will go on from the last one that it noted.[/]"
            )
            exit_code = 1
    for name in stop_workers():
        print_if_possible(f"[yellow]{name} did not stop in time.[/]")
    if emulator is not None:
        # Last, as another bot can use the profile after this.
        emulator.release()
    return exit_code


def _give_up() -> None:
    print_if_possible("[bold red]The bot did not stop in time and is ended now.[/]")
    _exit_now(1)


def _exit_now(exit_code: int) -> NoReturn:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    # Not `sys.exit()`: that waits for every thread that is not a daemon, such as those of a web request.
    os._exit(exit_code)
