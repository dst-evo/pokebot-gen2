🏠 [Wiki Home](../Readme.md)

# 📊 Statistics Database

The bot keeps its statistics in an SQLite database, `profiles/<profile name>/stats.db`. A profile that sets
`shared_stats_database` in [`logging.yml`](Console,%20Logging%20and%20Image%20Config.md) writes into the named
profile's `stats.db` instead.

The main tables:

- **encounters** - one row per encounter. With `log_encounters` on, every encounter; otherwise only shinies and
  custom filter matches. The `data` column holds the Pokémon's raw data (the Gen 2 party structure, also for Gen 1
  Pokémon) and `game` says which game it is from (`Crystal`, `Yellow`, `Red`, ...).
- **shiny_phases** - the stretches between two shinies, with their records. Each game has its own phases, so this
  table also has a `game` column.
- **encounter_summaries** - totals per species (and per Unown letter), for example how many Dratini the bot has
  seen. These are kept for all games together.
- **pickup_items** - Pickup items, from the Gen 3 bot. Stays empty in the Game Boy games.

Some columns keep their Gen 3 names:

| Column name | Holds in Gen 1/2 |
|-------------|------------------|
| `personality_value` | Species, level and both DV bytes packed into one number. Gen 1/2 have no personality value, so this stands in for it to recognise the same encounter again. |
| `*_iv_sum` | DV sum (0 to 75) |
| `*_sv` | [Shiny distance](Shinies%20in%20Gen%201%20and%20Gen%202.md#what-the-bot-logs) (0 is shiny, up to 31) |

The [encounter dashboard](Encounter%20Dashboard.md) reads this database (read-only) and is the easiest way to look
at it.


## Viewing and modifying the database

Since the database file is just a regular sqlite3 database, anything that can open these
will work fine. But assuming you don't have any experience with that, here are some pointers
on how to do some simple tasks.

**Whatever you do, make a backup copy of your `stats.db` file first!** Modifying the database
file in a wrong way can cause your stats to be lost, and/or the bot to crash. If that happens,
just move that backup file to its original place.


### Opening the database

One of many tools for dealing with sqlite databases is [DB Browser for SQLite](https://sqlitebrowser.org/)
which exists for a variety of operating systems.

1. **Close the bot** (a database file can only be opened by _one_ program.)
2. Press the 'Open Database' button in the top left of that software (or press `Ctrl+O`),
   search for your profile directory and open the `stats.db` therein. (Remember to make a
   backup before!)
3. Do whatever you wish to do (examples below)
4. If you've made some changes, click 'Write Changes' (or press `Ctrl+S`) to write those
   to the file.
5. **Click 'Close Database'** (or `Ctrl+F4`). This is important, otherwise the bot will
  likely show a `Database is locked` error (because it is still open in another program.)


### Example: Export stats as CSV or JSON

If you prefer working with CSV or JSON files, you can export them by clicking `File` in the
top left corner of the window, and then select `Export` and `Table(s) as JSON...` or
`Table(s) as CSV file...`.

This will show a dialogue where you can choose which tables you're interested in (see above
for descriptions on what they contain) and where to save them.


### Example: Increase or decrease encounter numbers or other species-related values

Right click the `encounter_summaries` table and choose 'Browse Table':

![image](../images/db_browser.png)

Here you can modify the per-species statistics and update the number of encounters, shinies
encountered, etc.

Don't forget to press `Ctrl+S`/'Write Changes' once you're done, and **remember to create
a backup before you do this.**
