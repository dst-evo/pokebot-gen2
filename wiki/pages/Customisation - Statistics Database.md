🏠 [Wiki Home](../Readme.md)

# 📊 Statistics Database

The bot keeps its statistics in an SQLite database, `profiles/<profile name>/stats.db`. A profile that sets
`shared_stats_database` in [`logging.yml`](Console,%20Logging%20and%20Image%20Config.md) writes into the named
profile's `stats.db` instead.

The main tables:

- **encounters** - one row per logged encounter. With `log_encounters` off, the bot still stores shinies,
  roamers and custom filter matches. The `data` column holds the Pokémon's Gen 2 party structure, including
  for Gen 1 Pokémon. The `game` column identifies the originating game (`Crystal`, `Yellow`, `Red`, ...).
- **shiny_phases** - the stretches between two shinies, with their records. Each game has its own phases, so this
  table also has a `game` column.
- **encounter_summaries** - totals per species (and per Unown letter), for example how many Dratini the bot has
  seen. These are kept for all games together.
- **phase_species** - counts and records per species within each phase. For a shared database, use this table
  for phase statistics and `encounter_summaries` for lifetime statistics.
- **encounter_exports** - links an encounter ID to the original Pokémon filename, when available.
- **trainer_fights** - one row per trainer battle the bot fought, with the trainer, result and prize money.
  `round_id` is the rematch round it belongs to, if any. While `may_be_undone` is 1, it belongs to a Mew Glitch
  attempt that may still end with a reset. `profile` is the profile that fought it, as several can share a database.
- **rematch_rounds** - one row per rematch round: when, why, how it ended, and the money and balls before and after.
- **rematch_round_events** - what else a round did (berries, gifts, phone numbers, Poké Balls) or skipped.
- **pickup_items** - Pickup items, from the Gen 3 bot. Stays empty in the Game Boy games.

Some columns keep their Gen 3 names:

| Column name | Holds in Gen 1/2 |
|-------------|------------------|
| `personality_value` | Species, level and both DV bytes packed into one number. Gen 1/2 have no personality value, so this stands in for it to recognise the same encounter again. |
| `*_iv_sum` | DV sum (0 to 75) |
| `*_sv` | [Shiny distance](Shinies%20in%20Gen%201%20and%20Gen%202.md#what-the-bot-logs) (0 is shiny, up to 31) |

The [encounter dashboard](Encounter%20Dashboard.md) reads this database (read-only) and is the easiest way to look
at it.


## Shared statistics

When Yellow and Crystal share a database, their lifetime encounter and shiny counts include both
games. The current phase and its per-species counts belong to the running game. A game name
identifies the game version, so two Crystal profiles sharing one database also share a game name.

For example, let Yellow catch a shiny Magikarp while Crystal is idle. On the next
[`/stats` request](Configuration%20-%20HTTP%20Server.md#recent-encounters-and-lifetime-statistics),
Crystal sees the new lifetime counts without having to log another encounter. The bot checks
SQLite's `data_version` and reads the summaries and shiny totals in one transaction. A catch
committed during the read appears in the following snapshot.

The [OBS overlay](Configuration%20-%20OBS.md#what-viewers-see) keeps Crystal's last encounter
method even when Yellow goes fishing. Its lifetime Dex remembers obtained species after you
evolve or trade them. The [shiny living dex](Encounter%20Dashboard.md#shiny-living-dex) checks
the active game's party, boxes and Day-Care, so a shared catch in Yellow cannot fill a slot in
Crystal's collection.

## Automatic backups before upgrades

When the bot opens an existing database that needs a schema upgrade, it first saves a verified copy
in the database owner's `backups/` folder. A Crystal profile upgrading from version 5 might have
`profiles/Crystal/backups/stats_v5_2026-12-21_13-30-00.db`. The name uses the **old** version and local
time. The console prints the path. For a shared database, even a different profile starting the upgrade
puts the backup next to the owner's `stats.db`.

The bot skips backups on first-time creation and when the schema is already current. If writing or
checking the copy fails, the upgrade stops before any schema changes. Fix the reported issue, such as
insufficient disk space, and restart. A retry keeps earlier backups, adding a number to the filename
when needed. The bot keeps these files until you remove them.

### Restoring a pre-upgrade database

1. Stop every bot using the database and close any database tools.
2. Move the current `stats.db` and any matching `stats.db-wal`, `stats.db-shm` and `stats.db-journal`
   files together to a separate folder. This preserves encounters logged since the upgrade.
3. Copy the desired backup into the owner's profile as `stats.db`. Keep the original backup.
4. Start a bot version compatible with that schema. A newer bot will upgrade the restored copy again.

**Going back from version 7 to 6 without a restore:** version 7 only adds the fight log's tables, so an older bot
can also use the current file, with everything logged since the upgrade. Stop every bot, copy `stats.db` as a
backup, run `UPDATE schema_version SET version = 6;` in a database tool and start the older bot. The next upgrade
finds the fight log again.

Every bot that shares a database should be updated together: one with an older version keeps working until it is
restarted, and then refuses the upgraded database.

Restoring returns the statistics to the backup time. Game saves and emulator states are separate.
Continue making your own backups before editing statistics manually.

## Exporting encounters

Run the exporter from the repository root. Replace `Crystal` with the profile name.

```sh
python utility/extract_stats_encounters.py Crystal --filter all --outcome Caught --format jsonlines
python utility/extract_stats_encounters.py Crystal --from 2025-03-01T12:34:56 --format pk
```

The exporter opens the configured database read-only. Its default selection includes shiny Pokémon,
roamers and custom matches. Use `--filter all` for every logged row. The `--from` and `--to` limits
are inclusive and accept encounter IDs or ISO dates. A date-only `--to` includes the entire UTC day.
Supply a timestamp for a precise cutoff. JSON and JSON Lines go to standard output.

The `pk` format creates a ZIP in the profile folder. It uses a matching saved `.pk1` or `.pk2` when
available. Otherwise it builds a `.pk2` from the stored Gen 2 party data, using the species name and
the trainer's name from a matching save when available. Original nicknames and Gen 1 party data cannot
be recovered from the database alone. Choose `pk2` to rebuild every entry. The old `pk3` option has
been removed because Game Boy records cannot be used as Gen 3 files.

## Viewing and modifying the database

Since the database file is just a regular sqlite3 database, anything that can open these
will work fine. But assuming you don't have any experience with that, here are some pointers
on how to do some simple tasks.

**Back up the database before making manual changes.** Automatic backups only run before schema
upgrades. If edits damage the database, follow the [restore steps](#restoring-a-pre-upgrade-database)
with your manual backup.


### Opening the database

One of many tools for dealing with sqlite databases is [DB Browser for SQLite](https://sqlitebrowser.org/)
which exists for a variety of operating systems.

1. Stop all bots sharing the database before editing it. Back up `stats.db` and any matching sidecar
   files listed in the restore steps.
2. Press 'Open Database' or `Ctrl+O` and select `stats.db` in the database owner's profile.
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
