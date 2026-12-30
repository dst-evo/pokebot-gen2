# OBS plugin
# This plugin allows the bot to send commands to OBS via WebSockets
# See [here](https://github.com/obsproject/obs-websocket) for more information on OBS WebSockets
# The bot does **not** emulate keystrokes, it simply sends a `TriggerHotkeyByKeySequence` (Ctrl + F11) WebSocket command
# OBS hotkeys: https://github.com/obsproject/obs-studio/blob/master/libobs/obs-hotkeys.h
import base64
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Generator

import obsws_python as obs
from obsws_python.error import OBSSDKError, OBSSDKRequestError
from rich.text import Text
from websocket import WebSocketException

from modules.console import console
from modules.context import context
from modules.discord import discord_send, DiscordMessage
from modules.files import make_string_safe_for_file_name
from modules.modes.gen2._util import wait_frames
from modules.plugin_interface import BotPlugin
from modules.shutdown import on_shutdown

if TYPE_CHECKING:
    from modules.encounter import EncounterInfo
    from modules.profiles import Profile

REQUEST_TIMEOUT = 5
SAVE_SCREENSHOT = "save_screenshot"
SAVE_SCREENSHOT_AND_SEND = "save_screenshot_and_send_to_discord"
SAVE_REPLAY_BUFFER = "save_replay_buffer"


def _obs_screenshot(client: obs.ReqClient, width: int, height: int) -> Path:
    current_scene_name = client.get_current_program_scene().current_program_scene_name
    screenshots_dir = context.profile.path / "screenshots" / "obs"
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    picture = client.get_source_screenshot(
        name=current_scene_name, img_format="png", width=width, height=height, quality=-1
    ).image_data
    file_path = screenshots_dir / make_string_safe_for_file_name(f"{datetime.now().isoformat()}.png")
    file_path.write_bytes(base64.b64decode(picture.removeprefix("data:image/png;base64,")))

    return file_path


@dataclass(frozen=True)
class ObsTask:
    name: str
    # In `time.monotonic()`, because the clock of a Raspberry Pi can jump.
    due_at: float
    is_second_try: bool = False


class ObsWorker:
    """
    Does what the plugin asks for in a thread of its own. If OBS is closed or restarted, it connects again as soon as
    possible. Whatever should have happened too long ago is dropped then, as it would show something else.
    """

    MAX_WAITING_TASKS = 20
    SECONDS_UNTIL_TOO_LATE = 30
    FIRST_BREAK = 5
    LONGEST_BREAK = 60

    def __init__(self):
        self._tasks: list[ObsTask] = []
        self._changed = threading.Condition()
        self._stopped = False
        self._has_new_task = False
        self._client: obs.ReqClient | None = None
        self._break = self.FIRST_BREAK
        self._last_problem: str | None = None

    def start(self) -> None:
        threading.Thread(target=self._work, name="OBS", daemon=True).start()
        on_shutdown("OBS", lambda seconds: self.stop())

    def stop(self) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify_all()

    def add(self, name: str, delay: float = 0) -> None:
        with self._changed:
            if len(self._tasks) >= self.MAX_WAITING_TASKS:
                self._tasks.pop(0)
            self._tasks.append(ObsTask(name, time.monotonic() + delay))
            self._has_new_task = True
            self._changed.notify_all()

    def _work(self) -> None:
        while not self._stopped:
            if self._client is None and not self._connect():
                self._pause()
                continue
            task = self._next_task()
            if task is not None:
                self._run(task)
        self._disconnect()

    def _connect(self) -> bool:
        """Also while there is nothing to do, so that a wrong password shows up long before the first shiny."""
        settings = context.config.obs.obs_websocket
        try:
            self._client = obs.ReqClient(
                host=settings.host, port=settings.port, password=settings.password, timeout=REQUEST_TIMEOUT
            )
        except Exception as error:
            self._report(f"Could not connect to the OBS Websocket Server, trying again later. {error}")
            return False
        if self._last_problem is not None:
            console.print("[cyan]OBS:[/] connected again.")
        self._last_problem = None
        self._break = self.FIRST_BREAK
        return True

    def _disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                # The connection is broken already.
                pass

    def _pause(self) -> None:
        """Until the next try to connect. A new task is a reason to try again at once."""
        with self._changed:
            self._has_new_task = False
            seconds = self.FIRST_BREAK if self._tasks else self._break
            self._changed.wait_for(lambda: self._stopped or self._has_new_task, seconds)
        self._break = min(self.LONGEST_BREAK, self._break * 2)

    def _next_task(self) -> ObsTask | None:
        """Waits for the next task that is due. :return: `None` if that one is too old, or the bot ends."""
        with self._changed:
            while not self._stopped:
                if not self._tasks:
                    self._changed.wait()
                    continue
                task = min(self._tasks, key=lambda waiting: waiting.due_at)
                remaining = task.due_at - time.monotonic()
                if remaining > 0:
                    self._changed.wait(remaining)
                    continue
                self._tasks.remove(task)
                if remaining < -self.SECONDS_UNTIL_TOO_LATE:
                    console.print(f"[yellow]OBS was not available in time, skipped: {task.name}.[/]")
                    return None
                return task
        return None

    def _run(self, task: ObsTask) -> None:
        try:
            _run_task(self._client, task.name)
            self._last_problem = None
        except (OBSSDKRequestError, UnsupportedPictures) as error:
            # OBS works, but refuses this. The next task may be fine.
            self._report(f"{task.name} failed. {error}")
        except (OBSSDKError, WebSocketException, OSError, ValueError) as error:
            # The connection is gone, or OBS does not answer any more.
            self._report(f"{task.name} failed, connecting again. {type(error).__name__}")
            self._disconnect()
            if not task.is_second_try:
                with self._changed:
                    self._tasks.append(replace(task, is_second_try=True))
        except Exception as error:
            self._report(f"{task.name} failed. {type(error).__name__}: {error}")

    def _report(self, problem: str) -> None:
        if problem != self._last_problem:
            console.print("[bold red]OBS Error:[/]", Text(problem, style="red"))
        self._last_problem = problem


class UnsupportedPictures(Exception):
    pass


def _run_task(client: obs.ReqClient, name: str) -> None:
    if name == SAVE_REPLAY_BUFFER:
        client.save_replay_buffer()
        return
    formats = client.get_version().supported_image_formats
    if "png" not in formats:
        raise UnsupportedPictures(f"OBS does not support PNG, only {', '.join(formats)}.")
    # Asked each time, because it can be changed in OBS.
    video = client.get_video_settings()
    picture = _obs_screenshot(client, video.base_width, video.base_height)
    if name == SAVE_SCREENSHOT_AND_SEND and context.config.obs.discord_webhook_url:
        discord_send(
            DiscordMessage(
                webhook_url=context.config.obs.discord_webhook_url,
                image=picture,
                delay=context.config.obs.discord_delay or None,
            )
        )


class OBSPlugin(BotPlugin):
    def __init__(self):
        self._worker = ObsWorker()

    def on_profile_loaded(self, profile: "Profile") -> None:
        self._worker.start()

    def on_wild_encounter_visible(self, encounter: "EncounterInfo") -> Generator | None:
        if not encounter.is_of_interest:
            return

        # Wait on shiny for shiny_delay to allow livestream chat reactions
        if context.config.obs.shiny_delay > 0:
            yield from wait_frames(context.config.obs.shiny_delay * 60)

    def on_logging_encounter(self, encounter: "EncounterInfo") -> Generator | None:
        if not encounter.is_of_interest:
            return

        # Save a screenshot of the OBS output after encountering a Pokémon of interest.
        if context.config.obs.screenshot:
            self._worker.add(SAVE_SCREENSHOT_AND_SEND if encounter.pokemon.is_shiny else SAVE_SCREENSHOT)

        # Save OBS replay buffer n seconds after encountering a shiny.
        if context.config.obs.replay_buffer and encounter.pokemon.is_shiny:
            self._worker.add(SAVE_REPLAY_BUFFER, delay=context.config.obs.replay_buffer_delay)
