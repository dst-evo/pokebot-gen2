import os
import shutil
import threading
from datetime import datetime
from typing import Generator, Optional, TYPE_CHECKING, Callable

from modules.config import Config
from modules.last_run import Hunt, Stop
from modules.runtime import get_base_path

if TYPE_CHECKING:
    from modules.gui import PokebotGui
    from modules.libmgba import LibmgbaEmulator
    from modules.modes import BotListener, BotMode
    from modules.pokemon import Pokemon
    from modules.profiles import Profile
    from modules.roms import ROM
    from modules.stats import StatsDatabase
    from modules.state_cache import StateCache


def _initialise_config() -> None:
    """
    This will check for every file in the `modules/config/templates/` folder
    whether a corresponding file exists in the `profiles/` directory.

    If it finds any that are missing, it will create it by copying over the
    file from the templates directory.

    The idea is that we can keep the template files checked into Git and thus
    overwriting them for each update, while the user can have their own real
    config files that will not be touched.
    """
    config_templates_path = get_base_path() / "modules" / "config" / "templates"
    profiles_path = get_base_path() / "profiles"
    if not profiles_path.exists():
        os.mkdir(profiles_path)
    for dist_file in config_templates_path.iterdir():
        if dist_file.is_file():
            regular_file = profiles_path / dist_file.name
            if not regular_file.exists():
                shutil.copyfile(dist_file, regular_file)


class BotContext:
    def __init__(self, initial_bot_mode: str = "Manual"):
        _initialise_config()
        self.config = Config()

        self.emulator: Optional["LibmgbaEmulator"] = None
        self.gui: Optional["PokebotGui"] = None
        self.profile: Optional["Profile"] = None
        self.stats: Optional["StatsDatabase"] = None
        self.state_cache: Optional["StateCache"] = None
        self.custom_catch_filters: Callable[["Pokemon"], str | bool] | None = None
        self.debug: bool = False
        self.debug_action_stack: list[str] = []
        self.debug_values = {}
        self.testing: bool = False
        self.replace_save_once = False

        self._current_message: str = ""

        self.controller_stack: list[Generator] = []
        self.debug_action_stack: list[str] = []
        self.bot_mode_instance: Optional["BotMode"] = None
        self.bot_listeners: list["BotListener"] = []
        self.frame: int = 0
        self._current_bot_mode: str = initial_bot_mode
        self._previous_bot_mode: str = "Manual"
        # Set once startup is done: from then on, mode and speed changes are saved to the profile's
        # `last_run.json`, so `--resume` can pick them up after a restart.
        self.remember_last_run: bool = False
        self._last_run_saved: tuple | None = None
        # Only in Manual mode: what "Hand back" on the Play page goes back to, and why the bot has stopped by itself.
        self.hand_back_to: Hunt | None = None
        self.stopped: Stop | None = None

    def reload_config(self) -> None:
        """
        Triggers a config reload, reload the global config then specific profile config.
        """
        from modules.console import console
        from modules.plugins import plugin_config_reloaded

        try:
            new_config = Config()
            new_config.load(self.config.config_dir, strict=False)
            self.config = new_config
            plugin_config_reloaded()
            console.print("[cyan]Profile settings loaded.[/]")
        except Exception as error:
            if self.debug:
                raise error
            console.print(
                "[bold red]The configuration could not be loaded, no changes have been made.[/]\n"
                "[bold yellow]This is probably due to a malformed file."
                "For more information run the bot with the --debug flag.[/]"
            )
        return

    @property
    def message(self) -> str:
        return self._current_message

    @message.setter
    def message(self, new_message: str) -> None:
        self._current_message = new_message
        self._update_gui()

    @property
    def emulation_speed(self) -> float:
        return self.emulator.get_speed_factor() if self.emulator.get_throttle() else 0

    @emulation_speed.setter
    def emulation_speed(self, new_speed: float) -> None:
        if self.emulator:
            if new_speed == 0:
                self.emulator.set_throttle(False)
            else:
                self.emulator.set_throttle(True)
                self.emulator.set_speed_factor(new_speed)
            self._update_gui()
            self.save_last_run()

    @property
    def bot_mode(self) -> str:
        return self._current_bot_mode

    @bot_mode.setter
    def bot_mode(self, new_bot_mode: str) -> None:
        if self._current_bot_mode != new_bot_mode:
            if new_bot_mode != "Start the Game":
                self.replace_save_once = False
            self._previous_bot_mode = self._current_bot_mode
            self._current_bot_mode = new_bot_mode
            if new_bot_mode != "Manual":
                self.hand_back_to = self.stopped = None
            self._update_gui()
            self.save_last_run()

    def toggle_manual_mode(self) -> None:
        if self._current_bot_mode == "Manual":
            self._current_bot_mode = self._previous_bot_mode
            self._previous_bot_mode = "Manual"
            self.hand_back_to = self.stopped = None
        else:
            self._previous_bot_mode = self._current_bot_mode
            self.set_manual_mode(enable_video_and_slow_down=False)
        self._update_gui()
        self.save_last_run()

    def current_hunt(self) -> Hunt | None:
        """What the bot does now, or `None` in Manual mode."""
        return None if self.bot_mode == "Manual" else Hunt(self.bot_mode, int(self.emulation_speed))

    def set_manual_mode(
        self, enable_video_and_slow_down: bool = True, *, notify: bool = True, reason: str | None = None
    ) -> None:
        """
        :param enable_video_and_slow_down: `False` if the user has asked for Manual mode. Otherwise the bot stops by
                                           itself, which the user gets an alert about.
        :param notify: Whether to show a notification on the desktop, in case that the caller has not done so.
        :param reason: Why the bot stops, if that is not the current `message`.
        """
        if self.bot_mode == "Manual":
            return

        if enable_video_and_slow_down:
            from modules.alerts import new_alert_id

            self.hand_back_to = self.current_hunt()
            self.stopped = Stop(
                id=new_alert_id(),
                reason=reason or self.message or f"{self.bot_mode} has ended.",
                at=datetime.now().astimezone().isoformat(timespec="seconds"),
            )

        self.bot_mode = "Manual"
        self.emulator.reset_held_buttons()
        if enable_video_and_slow_down:
            from modules.gui.desktop_notification import desktop_notification

            self.emulation_speed = 1
            self.video = True
            if notify:
                desktop_notification(title="Manual Mode", message="The bot has switched to manual mode.")
            self._send_stop_alert()

    def _send_stop_alert(self) -> None:
        if not self.remember_last_run or self.testing or self.stopped is None:
            return
        from modules.alerts import add_alert
        from modules.discord import send_alert

        hunt = f"{self.hand_back_to.bot_mode} in " if self.hand_back_to is not None else ""
        text = (
            f"⏸️ The bot has stopped and waits in Manual mode ({hunt}profile {self.profile.path.name}).\n"
            f"{self.stopped.reason}"
        )
        add_alert(self.profile.path, self.stopped.reason, text, send_alert, self.stopped.id)

    def on_hunt_resumed(self) -> None:
        """Some time after the bot has started a hunt, when it seems to work."""
        if not self.remember_last_run or self.testing:
            return
        from modules.alerts import resolve

        if resolve(self.profile.path) is not None:
            from modules.discord import send_alert

            send_alert(f"▶️ The bot hunts again ({self.bot_mode}, profile {self.profile.path.name}).")

    def debug_stepping_mode(self) -> None:
        if self.debug and self.gui and self.gui._emulator_screen:
            from modules.gui.desktop_notification import desktop_notification

            self.gui._emulator_screen.toggle_stepping_mode()
            self.video = True
            desktop_notification(title="Manual Mode", message="The bot has switched to stepping mode.")

    @property
    def audio(self) -> bool:
        return self.emulator.get_audio_enabled() if self.emulator else False

    @audio.setter
    def audio(self, audio_on: bool) -> None:
        if self.emulator:
            self.emulator.set_audio_enabled(audio_on)
            self._update_gui()

    def toggle_audio(self) -> None:
        if self.emulator:
            self.emulator.set_audio_enabled(not self.emulator.get_audio_enabled())
            self._update_gui()

    @property
    def video(self) -> bool:
        return self.emulator.get_video_enabled() if self.emulator else False

    @video.setter
    def video(self, video_on: bool) -> None:
        if self.emulator:
            self.emulator.set_video_enabled(video_on)
            self._update_gui()

    def toggle_video(self):
        if self.emulator:
            self.emulator.set_video_enabled(not self.emulator.get_video_enabled())
            self._update_gui()

    @property
    def rom(self) -> Optional["ROM"]:
        return self.profile.rom if self.profile else None

    def save_last_run(self) -> None:
        """Keeps the profile's `last_run.json` in step with the current mode and speed."""
        if not self.remember_last_run or self.profile is None or self.emulator is None:
            return
        current = (self._current_bot_mode, self.emulation_speed, self.hand_back_to, self.stopped)
        if current == self._last_run_saved:
            return
        from modules.last_run import save_last_run as write_last_run_file

        if write_last_run_file(self.profile.path, *current):
            self._last_run_saved = current

    def _update_gui(self) -> None:
        if not self.gui:
            return

        # Tk must only be used from the main thread, so updates triggered from
        # other threads (HTTP server, plugins) are run through the work queue.
        if threading.current_thread() is threading.main_thread():
            self.gui.on_settings_updated()
        else:
            from modules.main import work_queue

            work_queue.put_nowait(self.gui.on_settings_updated)


context = BotContext()
