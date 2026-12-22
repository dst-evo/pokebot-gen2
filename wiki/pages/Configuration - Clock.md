🏠 [Wiki Home](../Readme.md)

# 🕐 Clock Config

[`profiles/clock.yml`](../../modules/config/templates/clock.yml)

Pokémon Crystal, Gold and Silver have a real-time clock, and the time of day decides which wild Pokémon appear. Some only show up in
the morning or at night. This setting keeps the game's clock at a fixed time of day, so you can hunt those at any
hour.

Gen 1 cartridges have no clock, so this setting only affects the Gen 2 games.

`gen2_time_of_day` - one of:

| Value     | What happens |
|-----------|--------------|
| `real`    | The clock runs normally, from your computer's time. This is the default. |
| `morning` | The clock is moved forward to 7:00 and stopped there. Morning is 4:00 to 9:59. |
| `day`     | The clock is moved forward to 14:00 and stopped there. Day is 10:00 to 17:59. |
| `night`   | The clock is moved forward to 22:00 and stopped there. Night is 18:00 to 3:59. |

The [Bug-Catching Contest](Bot%20Modes.md#bug-catching-contest-gen-2) mode can hold the clock on a contest day with its
own `freeze_clock` option. This setting applies again when that mode ends.

The bot applies the setting once the player is in the overworld, and again after each soft reset and whenever you
change it (reload with `Ctrl+C`).

While the clock is stopped, nobody calls on the phone, so the
[rematch round](Configuration%20-%20Rematch%20Round.md) only buys Poké Balls.

While the clock is stopped, the day doesn't change either, so daily and weekly events (such as the Lapras in Union
Cave on Fridays, or the weekday siblings) stay on the same day.
