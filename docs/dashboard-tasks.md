# Dashboard and bot tasks

## Profile switching (bugs)

### 1. Keep the new profile's own mode and speed when switching
**Files:** `modules/web/profiles_control.py` (`activate`), `modules/web/control.py` (`RunOptions.write`)

At the moment, `activate()` copies the old profile's mode and speed into the new profile's `last_run.json`, overwriting where that profile left off. Switching should only change `POKEBOT_PROFILE` in `_service.env`. If the new profile already has a `last_run.json`, keep it. Only a profile without one gets the current mode and speed.

**Done when:** a test switches from a profile on Spin at 8× to one on Fishing at 4×, and the second profile still resumes Fishing at 4×.

### 2. Reply before restarting, and restart the control helper last
**Files:** `modules/web/profiles_control.py` (`activate`, `PROFILE_SERVICES`), `modules/web/control.py` (`Services.act`)

`systemctl restart --no-block` makes systemd start stopping the control helper straight away. That can kill the helper before its reply reaches the page. It can also kill `systemctl` (which runs inside the helper's process group) before it queues the dashboard restart. Change the order to `pokebot`, `pokebot-dashboard`, `pokebot-control`, and send the HTTP reply before running `systemctl` (for example with `loop.call_later`). Do the same for a single restart of `pokebot-control` or `pokebot-dashboard` from the Services card. Also fix the comment that says the restart happens "after it answers".

**Done when:** the reply arrives before `systemctl` is called (tested with a fake `systemctl`, as `tests/test_profiles_control.py` does).

### 3. Make the Profiles page cope with a lost reply
**Files:** `modules/web/static/dashboard-profiles.html` (`askActivate`, `waitForProfile`)

If the request to make a profile active fails with a network error or HTTP 502, check whether `_service.env` was already changed. If so, carry on with `waitForProfile` instead of showing an error. When the wait times out, say which service didn't come back and link to its log on the Settings page.

## Settings and Play: remove duplicates

### 4. Switch profiles only on the Profiles page
**Files:** `modules/web/static/dashboard-settings.html`, `modules/web/control.py` (`/run_options`)

Remove the profile dropdown from Run options on Settings. Show the active profile as text there, with a link to the Profiles page. This removes the second way to switch, which only restarts the bot and leaves the dashboard and control helper on the old profile. The `/run_options` endpoint should refuse a profile change (or the field should go), so that `activate` is the only way to switch.

This is more than tidying up: everything in the dashboard and the control helper is tied to the profile they were started with. After switching on Settings, until both are restarted:

- the config editor and "When the bot finds a shiny" change the **old** profile's files (`ConfigFiles(..., args.profile, ...)` in `control.py`);
- the Play page's Video box writes the old profile's `http.yml`, and the video goes blank, because the bot writes its frames to `/tmp/pokebot-live-view/<new profile>` while the dashboard reads `<old profile>` (`live_view_directory`).

### 5. One place for bot mode and speed
**Files:** `dashboard-settings.html`, `dashboard-play.html`

The bot keeps live changes across restarts (`--resume`, `last_run.json`), so having separate "start-up" and "live" mode and speed only confuses. Keep a single Mode & speed control on the Play page:

- while the bot runs, it changes them live through the bot's API;
- while the bot is off, it saves them through the control helper (`run_options`, which also writes `last_run.json`).

Remove the Run options card and the "Apply now" button from Settings.

### 6. One restart action, shared by every page
**Files:** `dashboard-common.js`, `dashboard-settings.html`, `dashboard-play.html`, `dashboard-profiles.html`

There are four restart buttons now: Settings Services, Settings "Save and restart", Play Video and Profiles "Make active". Add one `restartBot()` helper (and `restartAll()` for profile changes) to `dashboard-common.js`, with the same confirmation, messages and reconnect polling everywhere. Optionally add a restart button to the status bar. Remove "Save and restart" from Settings once task 5 is done.

### 7. One speed list, with one label for the top speed
**Files:** `modules/last_run.py`, `modules/web/control.py`, `dashboard.py` (`/play/settings`), `dashboard-play.html`, `dashboard-settings.html`, `dashboard-common.js` (`speedText`)

`EMULATION_SPEEDS` in `last_run.py` is the one source of the speed list. Send it to the pages and remove the hard-coded `SPEEDS` in Play. Use one label for speed 0 everywhere. It currently shows as "0 (unthrottled)", "Max" or "max speed".

### 8. Remember the mode for "Hand back" on the server, not in the browser
**Files:** `dashboard-play.html`, `modules/web/http.py` (and possibly `modules/last_run.py`)

"Take control" and loading a save state store the previous mode in the browser's `localStorage`, so "Hand back" fails from another device. Store the previous mode and speed in the bot when it switches to Manual through Play, and add an option such as `{"hand_back": true}` on `POST /emulator` that switches back to it.

### 9. Move shared page code into `dashboard-common.js`
**Files:** `dashboard-common.js`, `dashboard-settings.html`, `dashboard-play.html`, `dashboard-profiles.html`

Move the copied `showMessage`, `clearMessage` and `setStatus` into the common file. Use one confirmation style: either the "Sure?" second click or the popup. Share the "Settings can't be changed from here" card and the list of accepted save-file types.

### 10. Consider moving the Video settings to Settings
**Files:** `dashboard-play.html`, `dashboard-settings.html`

The Video box on Play edits `http.yml` (`live_view`). Decide whether it stays on Play as a shortcut, or moves to Settings next to "When the bot finds a shiny", with Play only linking there. Low priority.

## Profiles page

### 11. Shorter names in the ROM dropdown
**Files:** `modules/web/static/dashboard-profiles.html` (`renderRoms`), optionally `modules/web/profiles_control.py` (`RomInfo.to_dict`)

Show only the game, for example `Pokémon Crystal`, instead of `Pokémon Crystal (E) (<file name>)`. Only when two ROMs would get the same name (Crystal 1.0 and 1.1) add a suffix such as `(Rev 1)`, and add the language only if that is what differs. Put the file name in the option's tooltip (`title`). It would help to send a `display_name` without the `(E)` from the backend, since `game_name` already includes the language.

## Security

<!-- public-branch: remove-start -->
### 12. Apply the role check to Settings and Profiles too
**Files:** `dashboard.py` (`play_guard`, `/control/{tail}`)

With `--play-roles`, only Play is restricted. Every logged-in user can still edit configs, delete profiles and restart services through `/control/*`. Add a check for `/control/*` that writes anything, with its own flag (for example `--admin-roles`) or the Play roles.

The Play check itself has gaps too (`is_play_request`):

- `POST /bot/emulator` isn't covered, so a user without the Play role can still change the bot mode (for example to Manual) and the speed. Only `GET /bot/emulator` should stay open, for the status bar.
- `/dashboard_frame` (the single-frame video fallback) isn't covered, so the game can still be watched without the role, although `/play/stream` is protected.

Add both cases to `test_others_may_not_play` in `tests/test_play.py`.

<!-- public-branch: remove-end -->

### 13. Stop other websites from controlling the bot through its HTTP API
**Files:** `modules/web/http.py`

The POST handlers (`/emulator`, `/input`, `/save_states/load`) parse any body as JSON, so any web page open in your browser could send them a request. Require `Content-Type: application/json` and a custom header (as the dashboard already does with `X-Dashboard`), and check the `Host` header against DNS rebinding. Update `botRequest` in `dashboard-common.js` and the dashboard's forwarder to match.

The DNS rebinding part applies to `dashboard.py` too. It doesn't check the `Host` header, and the `X-Dashboard` header doesn't help once a rebinding page counts as the same site. Such a page could then read everything and use the Settings and Profiles pages (edit configs, delete profiles, restart services). Answer only requests whose `Host` is the address the dashboard listens on, `localhost`, or a list of names given with a new option (for example `--allowed-host`).

### 14. Optional login for dashboards open to the home network
**Files:** `dashboard.py`, `pi/pokebot-dashboard.service`, README

The setup for everyone else (the `public` branch) runs the dashboard on `0.0.0.0:8889` without any login. Everyone on the home network can then use the Settings and Profiles pages: edit configs, delete profiles, restart and stop the bot. Add a simple optional protection, such as a password or token in a file under `profiles/` (asked for once, then kept in a cookie). Alternatively, make Settings, Profiles and Play read-only unless it's set.

## Bot

### 15. Offer only the bot modes the profile's game has
**Files:** `pokebot.py` (`parse_arguments`), `modules/web/control.py` (`RunOptions.bot_modes`), `modules/web/profiles_control.py` (`activate`), `modules/main.py`

Gen 1 has no Headbutt and no Rock Smash mode (`get_gen1_bot_modes`), but several places don't know that:

- `--bot-mode` checks against `get_bot_mode_names()` before the ROM is loaded, so it always accepts the Gen 2 list.
- The control helper lists every mode it finds in `modules/modes/gen2/*.py`, whatever the profile's game, so Settings offers Headbutt for a Red profile.
- Switching profile copies the old profile's mode into the new one (task 1). Crystal on Headbutt to Yellow gives a Yellow profile set to Headbutt.

Then `get_bot_mode_by_name()` returns `None`, and the main loop calls `None()` (`main.py`, `get_bot_mode_by_name(context.bot_mode)()`). The resulting `TypeError` is caught as an "Internal Bot Error", and the bot drops to Manual. Fixes:

- check `--bot-mode` again once the ROM is known, and fall back to Manual with a clear message;
- make `RunOptions.bot_modes()` depend on the profile's game (from `metadata.yml`);
- make the main loop handle an unknown mode name with a clear message instead of an internal error.

### 16. Never wait for an answer when running headless
**Files:** `updater.py` (`run_updater`), `requirements.py` (`update_requirements`), `pokebot.py`

Two start-up checks call `input()`: the updater ("Download now?") and the requirements check (outside a virtualenv, or on an untested newer Python). Under systemd, stdin is `/dev/null`, so `input()` raises `EOFError`, the bot crashes, and `Restart=on-failure` starts it again every 30 s. The updater only runs when there is no `.git` folder, so this affects headless installs from a zip. Skip these questions (and the update check) when `--headless` is set or `sys.stdin.isatty()` is false, and print what would have been asked instead.

### 17. Make the release workflow work for this fork, or remove it
**Files:** `.github/workflows/release-when-tag-pushed.yml`, `updater.py`

The workflow only runs `if: github.repository == '40Cakes/pokebot-gen3'`, so it never runs here. If it did, it would write `pokebot_name = "PokéBot Gen3"` into `version.py`. The fork has no tags and no releases, so the built-in updater (which looks up `dst-evo/pokebot-gen2`) never finds anything. It also uses `marvinpinto/action-automatic-releases`, which is no longer maintained (`softprops/action-gh-release` or `gh release create` are alternatives). Either fix the workflow (repository check, name, action) and publish a first release, or remove the workflow and the updater.

## Dashboard performance

### 18. Don't reload the whole dashboard every 3 seconds
**Files:** `modules/web/static/dashboard.html`, `dashboard-guide.html`, `dashboard-shinies.html`, `modules/web/dashboard.py` (`snapshot`, `history`, `shinies`)

The Live page asks for a full snapshot every 3 s, and the Live, Guide and Shinies pages keep doing so in background tabs (History and Play stop when hidden). Each snapshot runs all its queries again over the whole `stats.db`, on the same Raspberry Pi that runs the bot. Fixes:

- every page skips polling while `document.hidden`, as History and Play already do;
- `dashboard.py` caches each answer and only computes it again when `PRAGMA data_version` (or the file's modification time) changed, as `modules/stats.py` already does for the bot.

### 19. Put the live-view frames somewhere other users can't reach
**Files:** `modules/web/live_view.py` (`live_view_directory`), `pi/pokebot.service`, `pi/pokebot-dashboard.service`

Frames go to `/tmp/pokebot-live-view/<profile>`, a fixed name in a folder every user can write to. On a computer shared with others, another user could create that folder first and then replace the frames or read them. Use a folder only the bot's user can open: for example a systemd `RuntimeDirectory=` shared by both services, `$XDG_RUNTIME_DIR`, or a folder under `profiles/`. If the folder already exists, check that it belongs to the user and isn't a symlink. Low priority on a single-user Pi.

## Cleanup

### 20. Remove the leftover Gen 3 code
**Files:** `modules/map.py`, `modules/pokemon.py`, `modules/memory.py`, `berry_trees.py`, `daycare.py`, `roamer.py`, `tcg_card.py`, `region_map.py`, the pokeblock sprites, about 98 `is_rse`/`is_frlg`/`is_emerald` checks

Continue from the unmerged branch `cleanup/remove-gen3`. Go one module at a time, and keep the tests green after each step.

### 21. Repository housekeeping
- `.gitignore` lists `plugins/`, but the folder is in the repo and used by the bot. Ignore only what's inside it, or remove the rule.
- Bring `todo.md` up to date.
- Delete the roughly 45 branches of merged PRs.
- Replace the image placeholders in the README with real screenshots.
- Decide about the `public` branch: the repo is public, so `main` already shows everything that branch leaves out.
- `modules/version.py` reads the branch's commit from `.git/refs/heads/<branch>`. After `git gc`, refs are kept in `.git/packed-refs`, so the version falls back to plain `dev`. Annotated tags contain the tag's id, not the commit's, so a checked-out tag is never recognised. Running `git describe --tags --always` (when git is installed) would cover both.
- `modules/encounter.py` imports `modules.gui` (for desktop notifications), which imports `modules.libmgba` and `sounddevice`. So anything that logs an encounter, including the stats tests, needs PortAudio and libmgba installed. Import the notification only where it's used, so the stats and dashboard code and their tests run without the emulator and audio libraries.
- `requirements.py` downloads and extracts the libmgba-py zip without checking it against a known checksum. Store the SHA-256 of each release asset next to `libmgba_tag`, and refuse a download that doesn't match.
- `updater.py` imports `datetime` twice (`import datetime`, then `from datetime import datetime`). The second hides the first. Remove the first.
