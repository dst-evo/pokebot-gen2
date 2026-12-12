"""
The Debug menu in debug mode (`--debug`).

The Gen 3 bot's editors and cheats (party, item bag, Pokédex, test party and items, infinite
Repel, forced shinies, event flags and vars, ...) wrote Gen 3 memory structures and have been
removed; what is left doesn't depend on the game.
"""

import webbrowser
import zlib
from datetime import datetime
from tkinter import Tk, Menu

import PIL.PngImagePlugin
import plyer

from modules.context import context
from modules.memory import pack_uint32
from modules.runtime import get_base_path


def _create_save_state() -> None:
    target_path = plyer.filechooser.save_file(
        path=str(get_base_path() / "tests" / "states"),
        filters=[".ss1"],
    )
    if target_path is None or len(target_path) != 1:
        return

    with open(target_path[0], "wb") as file:
        screenshot = context.emulator.get_screenshot()
        extra_chunks = PIL.PngImagePlugin.PngInfo()
        extra_chunks.add(b"gbAs", zlib.compress(context.emulator.get_save_state()))

        save_game = context.emulator.read_save_data()
        extra_chunks.add(b"gbAx", pack_uint32(2) + pack_uint32(len(save_game)) + zlib.compress(save_game))

        screenshot.save(file, format="PNG", pnginfo=extra_chunks)

    context.message = f"State saved to `{target_path[0]}`."


def _advance_rtc_hours(hours: int) -> None:
    context.emulator._core.rtc.advance_time(60 * 60 * 1000 * hours)
    rtc_value = datetime.fromtimestamp(datetime.now().timestamp() + context.emulator._core.rtc._core.rtc.value / 1000)
    context.message = f"RTC has been adjusted to {rtc_value.isoformat()}!"


class DebugMenu(Menu):
    def __init__(self, window: Tk):
        super().__init__(window, tearoff=0)

        self.add_command(label="Advance RTC by one hour", command=lambda: _advance_rtc_hours(1))
        self.add_command(label="Advance RTC by one day", command=lambda: _advance_rtc_hours(24))
        self.add_command(label="Turn back RTC by one hour", command=lambda: _advance_rtc_hours(-1))
        self.add_command(label="Turn back RTC by one day", command=lambda: _advance_rtc_hours(-24))
        self.add_separator()
        self.add_command(label="Create state with save game", command=_create_save_state)
        self.add_separator()

        self.add_command(
            label="Help",
            command=lambda: webbrowser.open_new_tab(
                "https://github.com/dst-evo/pokebot-gen2/blob/main/wiki/pages/Getting%20Started.md#debug-mode"
            ),
        )
