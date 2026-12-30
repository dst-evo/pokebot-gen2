"""Main program entrypoint."""

import argparse
import atexit
import os
import pathlib
import platform
import signal
import sys
from dataclasses import dataclass

if __name__ == "__main__" and not getattr(sys, "frozen", False):
    # Recovery must run even if a previous process stopped while swapping modules/.
    from installation import before_start, startup_succeeded

    if before_start(pathlib.Path(__file__).resolve().parent, launching=not {"--help", "-h"}.intersection(sys.argv[1:])):
        print("Restored the previous installation after an interrupted or failed update.", flush=True)
        os.execv(sys.executable, [sys.executable, *sys.argv])

from modules.last_run import EMULATION_SPEEDS, load_last_run
from modules.runtime import get_base_path
from modules.version import pokebot_name, pokebot_version

OS_NAME = platform.system()
gui = None


# On Windows, the bot can be started by clicking this Python file. In that case, the terminal
# window is only open for as long as the bot runs, which would make it impossible to see error
# messages during a crash.
# For those cases, we register an `atexit` handler that will wait for user input before closing
# the terminal window.
def on_exit() -> None:
    if OS_NAME == "Windows":
        import psutil
        import os

        parent_process_name = psutil.Process(os.getppid()).name()
        if parent_process_name == "py.exe":
            if gui is not None and gui.window is not None:
                gui.window.withdraw()

            input("\nPress Enter to close...")


atexit.register(on_exit)


@dataclass
class StartupSettings:
    profile: "Profile | None"
    debug: bool
    bot_mode: str
    headless: bool
    no_video: bool
    no_audio: bool
    no_theme: bool
    use_opengl: bool
    emulation_speed: int
    resume: bool
    always_on_top: bool
    config_path: str
    replace_save: bool = False


def directory_arg(value: str) -> pathlib.Path:
    """Determine if the value is a valid readable directory.

    :param value: Directory to verify.
    """
    path_obj = pathlib.Path(value)
    if not path_obj.is_dir() or not path_obj.exists():
        from modules import exceptions

        raise exceptions.CriticalDirectoryMissing(value)
    return path_obj


def describe_profile_names() -> str:
    """Lists the profiles there are, for messages about a profile name that doesn't exist."""
    names = sorted(
        entry.name
        for entry in PROFILES_DIRECTORY.iterdir()
        if not entry.name.startswith("_") and (entry / "metadata.yml").is_file()
    )
    if len(names) == 0:
        return "There are no profiles yet: start the bot without --headless to create one."
    return f"The profiles are: {', '.join(names)}."


def parse_arguments(bot_mode_names: list[str]) -> StartupSettings:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(description=f"{pokebot_name} {pokebot_version}")
    parser.add_argument(
        "profile",
        nargs="?",
        help="Profile to initialize. Otherwise, the profile selection menu will appear.",
    )
    parser.add_argument(
        "-m",
        "--bot-mode",
        choices=bot_mode_names,
        help="Initial bot mode (default: Manual). Gen 1 games have no Headbutt and no Rock Smash, and only "
        "Crystal has Start the Game.",
    )
    parser.add_argument(
        "-s",
        "--emulation-speed",
        choices=[str(speed) for speed in EMULATION_SPEEDS],
        help="Initial emulation speed (0 for unthrottled; default: 1)",
    )
    parser.add_argument(
        "-r",
        "--resume",
        action="store_true",
        help="Start with the bot mode and emulation speed the profile last ran with, if known "
        "(--bot-mode and --emulation-speed are then only used the first time).",
    )
    parser.add_argument("-hl", "--headless", action="store_true", help="Run without a GUI, only using the console.")
    parser.add_argument("-nv", "--no-video", action="store_true", help="Turn off video output by default.")
    parser.add_argument("-na", "--no-audio", action="store_true", help="Turn off audio output by default.")
    parser.add_argument("-nt", "--no-theme", action="store_true", help="Turn off the fancy GUI theme.")
    parser.add_argument(
        "-gl", "--use-opengl", action="store_true", help="Use OpenGL to render the video output (potentially faster)"
    )
    parser.add_argument(
        "-t", "--always-on-top", action="store_true", help="Keep the bot window always on top of other windows."
    )
    parser.add_argument("-d", "--debug", action="store_true", help="Enable extra debug options and a debug menu.")
    parser.add_argument("-c", "--config", type=directory_arg, dest="config_path", help=argparse.SUPPRESS)
    parser.add_argument(
        "--replace-save",
        action="store_true",
        help="Back up the named Crystal profile and allow Start the Game to replace its save once. Use a fresh profile to keep playing the old game.",
    )
    args = parser.parse_args()

    preselected_profile: Profile | None = None
    if args.profile:
        if (PROFILES_DIRECTORY / args.profile / "metadata.yml").is_file():
            try:
                preselected_profile = load_profile_by_name(args.profile)
            except (ProfileRomMissing, InvalidROMError, RuntimeError) as error:
                parser.exit(1, f"The profile '{args.profile}' cannot be started: {error}\n")
        else:
            message = f"There is no profile called '{args.profile}'. {describe_profile_names()}"
            if args.headless:
                parser.error(message)
            from rich.markup import escape

            from modules.console import console

            console.print(f"[yellow]{escape(message)}[/]", highlight=False)
    elif args.headless:
        parser.error(f"--headless needs the name of a profile to start. {describe_profile_names()}")

    if args.replace_save and (
        preselected_profile is None
        or not preselected_profile.rom.is_crystal
        or args.bot_mode != "Start the Game"
        or args.resume
    ):
        parser.error('--replace-save requires a Crystal profile and --bot-mode "Start the Game" without --resume.')

    return StartupSettings(
        profile=preselected_profile,
        debug=bool(args.debug),
        bot_mode=args.bot_mode or "Manual",
        headless=bool(args.headless),
        no_video=bool(args.no_video),
        no_audio=bool(args.no_audio),
        no_theme=bool(args.no_theme),
        use_opengl=bool(args.use_opengl),
        emulation_speed=int(args.emulation_speed or "1"),
        resume=bool(args.resume),
        always_on_top=bool(args.always_on_top),
        config_path=args.config_path,
        replace_save=args.replace_save,
    )


if __name__ == "__main__":
    can_update_and_install_dependencies = not (get_base_path() / ".is_frozen").exists()

    if can_update_and_install_dependencies:
        from requirements import check_requirements

        check_requirements()
    from modules.debug import debug
    from modules.context import context
    from modules.console import console
    from modules.exceptions_hook import register_exception_hook
    from modules.game import set_rom
    from modules.libmgba import LibmgbaEmulator
    from modules.main import main_loop
    from modules.modes import get_bot_mode_names
    from modules.plugins import load_plugins
    from modules.profiles import PROFILES_DIRECTORY, Profile, ProfileRomMissing, load_profile_by_name
    from modules.roms import InvalidROMError
    from modules.shutdown import request_stop, run_until_the_end, wait_until_finished

    register_exception_hook()
    load_plugins()

    # This catches the signal Windows emits when the underlying console window is closed
    # by the user. We still want to save the emulator state in that case, which would not
    # happen by default!
    if OS_NAME == "Windows":
        import win32api

        def win32_signal_handler(signal_type):
            # Windows calls this in a thread of its own, and ends the process soon after it returns.
            if signal_type == 2 and context.emulator is not None:
                request_stop()
                wait_until_finished(5)

        win32api.SetConsoleCtrlHandler(win32_signal_handler, True)

    # SIGTERM is what service managers (systemd, Docker, ...) send to stop the bot. By default,
    # Python would just die without saving the emulator state, so we shut down the same way as
    # when the window is closed. Python runs signal handlers in between two instructions of whatever
    # the main thread is doing, such as writing a save state. So the handler only asks the main loop to end.
    def sigterm_handler(signal_number, stack_frame):
        if context.emulator is None:
            # Nothing has been started that would have to be saved.
            os._exit(0)
        request_stop()

    # The same for Ctrl+C, once a game runs.
    def sigint_handler(signal_number, stack_frame):
        if context.emulator is None:
            raise KeyboardInterrupt
        request_stop()

    signal.signal(signal.SIGTERM, sigterm_handler)
    signal.signal(signal.SIGINT, sigint_handler)

    def confirm_update() -> None:
        if can_update_and_install_dependencies and not getattr(sys, "frozen", False):
            startup_succeeded(get_base_path())

    try:
        startup_settings = parse_arguments(get_bot_mode_names())
    except SystemExit:
        # A mistyped argument says nothing about the update.
        confirm_update()
        raise
    if startup_settings.headless:
        from modules.gui.headless import PokebotHeadless
    else:
        from modules.gui import PokebotGui
    # All code has loaded by now. What follows waits for the user, who may close the bot, or
    # depends on the profile. Neither is a reason to go back to the previous version.
    confirm_update()
    console.print(f"Starting [bold cyan]{pokebot_name} {pokebot_version}![/]")

    if can_update_and_install_dependencies and not (get_base_path() / ".git").is_dir():
        from modules.runtime import is_interactive

        # Headless (under systemd, stdin is /dev/null) nobody could answer "Download now?".
        if is_interactive():
            from updater import run_updater

            run_updater()

    if startup_settings.headless:
        gui = PokebotHeadless(on_exit)
    else:
        # Previously, theming could _only_ be disabled through an environment flag. Now, it can
        # be disabled using a command-line argument but for backward-compatibility reasons we
        # accept either.
        no_theme = os.getenv("POKEBOT_UNTHEMED") == "1" or startup_settings.no_theme
        gui = PokebotGui(
            on_exit,
            no_theme=no_theme,
            always_on_top=startup_settings.always_on_top,
            use_opengl=startup_settings.use_opengl,
        )

    profile = startup_settings.profile if startup_settings.profile is not None else gui.run_profile_selection()
    if profile is None:
        raise RuntimeError("No profile was selected.")

    context.profile = profile
    context.config.load(profile.path, strict=False)
    set_rom(profile.rom)
    from modules.modes.gen2._story_save import backup_before_new_game, has_unexpected_battery_size

    if startup_settings.replace_save or (profile.rom.is_crystal and has_unexpected_battery_size(profile.path)):
        # Opening a truncated save can extend it, even if the first frame immediately stops in Manual.
        try:
            backup = backup_before_new_game(profile.path)
        except OSError as error:
            sys.exit(f"Startup cancelled. Could not back up the original game. {error}")
        console.print(f"Original game backed up to {backup}", markup=False)
        context.replace_save_once = startup_settings.replace_save
    context.emulator = LibmgbaEmulator(profile, gui.on_frame, load_current_state=not startup_settings.replace_save)
    context.audio = not startup_settings.no_audio
    context.video = not startup_settings.no_video
    bot_mode, emulation_speed = startup_settings.bot_mode, startup_settings.emulation_speed
    last_run = load_last_run(profile.path)
    if startup_settings.resume:
        if last_run is not None and last_run.bot_mode in get_bot_mode_names():
            bot_mode, emulation_speed = last_run.bot_mode, last_run.emulation_speed
            speed_text = "unthrottled" if emulation_speed == 0 else f"{emulation_speed}x"
            console.print(f"Resuming [cyan]{bot_mode}[/] mode at [cyan]{speed_text}[/] (last used with this profile).")
            context.hand_back_to, context.stopped = last_run.hand_back, last_run.stopped
            if last_run.stopped is not None:
                context.message = last_run.stopped.reason
                console.print(f"The bot had stopped by itself: {last_run.stopped.reason}", style="yellow", markup=False)
        elif last_run is not None:
            console.print(
                f"[yellow]Can't resume mode '{last_run.bot_mode}' (not available for {profile.rom.game_name}), "
                f"using {bot_mode}.[/]"
            )
    # --bot-mode was checked before the ROM was known, against every game's modes.
    if bot_mode not in get_bot_mode_names():
        console.print(
            f"[yellow]{profile.rom.game_name} has no '{bot_mode}' mode, so the bot starts in Manual mode. "
            f"Its modes are: {', '.join(get_bot_mode_names())}.[/]"
        )
        bot_mode = "Manual"
    context.emulation_speed = emulation_speed
    context.debug = startup_settings.debug and not startup_settings.headless
    context.bot_mode = bot_mode
    context.remember_last_run = True
    context.save_last_run()
    context.gui = gui

    if context.debug:
        debug.enabled = True

    gui.run_profile()
    run_until_the_end(main_loop, before_exit=on_exit)
