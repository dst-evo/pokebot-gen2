"""
Control over the real-time clock in Pokémon Crystal, Gold and Silver.

The time of day (morning 4:00-9:59, day 10:00-17:59, night 18:00-3:59) decides which wild
Pokémon appear, so a hunt for a morning-only or night-only Pokémon depends on the clock. The
game's clock is the cartridge's RTC plus an offset chosen when the player set the time at the
start of the game. This module drives mGBA's RTC so that the game's clock shows a chosen time
and stays there.
"""

import datetime
from typing import Literal

from modules.context import context
from modules.memory import read_symbol

TimeOfDay = Literal["real", "morning", "day", "night"]

# The hour the clock is set to for each setting, chosen to be well inside each period.
TARGET_HOURS: dict[str, int] = {"morning": 7, "day": 14, "night": 22}


def get_game_time() -> tuple[int, int]:
    """
    :return: The game's current clock as (hours, minutes). The game updates these from the RTC
             while it is running, so they are only meaningful once a save has been loaded.
    """
    return read_symbol("hHours", size=1)[0], read_symbol("hMinutes", size=1)[0]


def get_time_of_day(hours: int) -> Literal["morning", "day", "night"]:
    # See `GetTimeOfDay` and `TimesOfDay` in pokecrystal's `engine/rtc/rtc.asm`.
    if 4 <= hours < 10:
        return "morning"
    if 10 <= hours < 18:
        return "day"
    return "night"


def _get_current_rtc_time() -> datetime.datetime:
    """:return: The time that mGBA currently reports to the game's RTC."""
    from mgba._pylib import lib

    rtc = context.emulator._core._core.rtc
    now = datetime.datetime.now()
    if rtc.override == lib.RTC_FIXED:
        return datetime.datetime.fromtimestamp(rtc.value / 1000)
    if rtc.override == lib.RTC_WALLCLOCK_OFFSET:
        return now + datetime.timedelta(milliseconds=rtc.value)
    return now


def weekday() -> int:
    """Game weekday, Sunday = 0. The cartridge day counter rolls over after 140 days."""
    return read_symbol("wCurDay", size=1)[0] % 7


def freeze_on_weekday(target: int) -> None:
    if not 0 <= target < 7:
        raise ValueError("Weekday must be in the range 0 to 6.")
    days = (target - weekday()) % 7
    context.emulator._core.rtc.use_fixed(_get_current_rtc_time() + datetime.timedelta(days=days))


def set_time_of_day(time_of_day: TimeOfDay) -> None:
    """
    Sets the game's clock to the middle of a time of day and stops it there, or lets it run in
    real time again.

    The clock is only ever moved forward (by up to 23 hours 59 minutes), because a clock that
    goes backwards can confuse the game's daily events.
    """
    rtc = context.emulator._core.rtc
    if time_of_day == "real":
        rtc.use_real_time()
        return

    hours, minutes = get_game_time()
    current_minutes = hours * 60 + minutes
    target_minutes = TARGET_HOURS[time_of_day] * 60
    minutes_to_advance = (target_minutes - current_minutes) % (24 * 60)
    rtc.use_fixed(_get_current_rtc_time() + datetime.timedelta(minutes=minutes_to_advance))
