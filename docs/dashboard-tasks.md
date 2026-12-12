# Dashboard tasks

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

## Security (from the first review)

<!-- public-branch: remove-start -->
### 12. Apply the role check to Settings and Profiles too
**Files:** `dashboard.py` (`play_guard`, `/control/{tail}`)

With `--play-roles`, only Play is restricted. Every logged-in user can still edit configs, delete profiles and restart services through `/control/*`. Add a check for `/control/*` that writes anything, with its own flag (for example `--admin-roles`) or the Play roles.

<!-- public-branch: remove-end -->

### 13. Stop other websites from controlling the bot through its HTTP API
**Files:** `modules/web/http.py`

The POST handlers (`/emulator`, `/input`, `/save_states/load`) parse any body as JSON, so any web page open in your browser could send them a request. Require `Content-Type: application/json` and a custom header (as the dashboard already does with `X-Dashboard`), and check the `Host` header against DNS rebinding. Update `botRequest` in `dashboard-common.js` and the dashboard's forwarder to match.

## Cleanup

### 14. Remove the leftover Gen 3 code
**Files:** `modules/map.py`, `modules/pokemon.py`, `modules/memory.py`, `berry_trees.py`, `daycare.py`, `roamer.py`, `tcg_card.py`, `region_map.py`, the pokeblock sprites, about 98 `is_rse`/`is_frlg`/`is_emerald` checks

Continue from the unmerged branch `cleanup/remove-gen3`. Go one module at a time, and keep the tests green after each step.

### 15. Repository housekeeping
- `.gitignore` lists `plugins/`, but the folder is in the repo and used by the bot. Ignore only what's inside it, or remove the rule.
- Bring `todo.md` up to date.
- Delete the roughly 45 branches of merged PRs.
- Replace the image placeholders in the README with real screenshots.
- Decide about the `public` branch: the repo is public, so `main` already shows everything that branch leaves out.
