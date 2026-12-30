"""
The control helper's profile management, for the dashboard's Profiles page.

Like the rest of the control helper (see modules/web/control.py), this only ever writes inside
`profiles/`, and only what is listed here:

- list the profiles (game, ROM, last played, size, save backups and states, which one the bot
  starts with), and the ROMs a new profile can use;
- create a profile for a ROM, optionally from an uploaded save game (`.sav`) or save state
  (`.ss0`-`.ss9`, `.ss1` from the bot);
- duplicate a profile (with or without its stats database), and rename it;
- delete a profile, which only moves it to `profiles/_trash/`, with its config backups: nothing is ever removed from disk
  here, so no save game or save state can get lost. Profiles in the trash can be restored;
- make a profile the one the bot starts with, and restart the services so they all use it;
- download a profile's save game, save state, save backups and states;
- load a save backup, a state or an uploaded file as a profile's current save game or state
  (not while the bot runs that profile). What it replaces is kept under `saves/` and `states/`.

The profile the bot starts with, and the one this helper was started for (which the bot runs),
cannot be renamed or deleted. Names from a request are checked against a strict pattern and the
list of existing profiles, so no path from a request reaches the disk.
"""

import asyncio
import base64
import binascii
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from aiohttp import web

from modules.alerts import ALERTS_FILE_NAME
from modules.battery_save import SRAM_SIZE
from modules.durable_files import LEFTOVER_AGE_IN_SECONDS, write_atomically
from modules.last_run import save_last_run
from modules.recovery_files import DIRECTORY_NAME as RECOVERY_DIRECTORY_NAME, RecoveryError
from modules.save_state_file import SaveStateError, classify_save, open_backup, save_in_state_file
from modules.stats_paths import detach_stats, shared_stats_owner, stats_database_path
from modules.web.control import ConfigError, RunOptions, Services, run_after_reply
from modules.web.live_database_copy import DatabaseTooBusy, copy_live_database
from modules.web.profile_backups import CONFIG_BACKUP_DIRECTORY_NAME, TRASH_NAME, ProfileBackups
from modules.web.profile_position import copy_position_and_stats
from modules.web.profile_tasks import ProfileTasks

TRASH_DIRECTORY_NAME = "_trash"
# A new profile is put together in a hidden folder with a name of its own, and appears once it is complete.
# Only folders with such a name and this file in them are ever cleaned up.
UNFINISHED_NAME = re.compile(r"^\..+\.[0-9a-f]{32}\.unfinished$")
UNFINISHED_MARKER = ".pokebot-unfinished-profile"
PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,39}$")
DOWNLOAD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,80}\.(sav|ss[0-9])$")
MAX_UPLOAD_SIZE = 384 * 1024
# An independent profile copy should never inherit another database's rollback files.
STATS_FILES = ("stats.db", "stats.db-wal", "stats.db-shm", "stats.db-journal", "stats_v*.db", ".stats-backup-*")
# What belongs to the original only: where the running bot is, messages it still has to send, and half-written files.
NOT_COPIED = (RECOVERY_DIRECTORY_NAME, ALERTS_FILE_NAME, ".*.tmp", "__pycache__", CONFIG_BACKUP_DIRECTORY_NAME)
# The services that read the profile when they start, in the order they are restarted: this helper
# comes last, because stopping it also ends systemctl (it runs in the helper's process group).
PROFILE_SERVICES = ("pokebot", "pokebot-dashboard", "pokebot-control")


class RomInfo:
    """What the Profiles page needs to know about a ROM in `roms/`."""

    def __init__(
        self,
        file: Path,
        game_name: str,
        game_code: str,
        revision: int,
        language: str,
        is_gen1: bool = False,
        is_crystal: bool = False,
    ):
        self.file = file
        self.game_name = game_name
        self.game_code = game_code
        self.revision = revision
        self.language = language
        # Where the save game is in the battery depends on these (see modules/battery_save.py).
        self.is_gen1 = is_gen1
        self.is_crystal = is_crystal

    @property
    def id(self) -> str:
        return self.file.name

    @property
    def display_name(self) -> str:
        """The game's name without the language that `game_name` ends with: "Pokémon Crystal"."""
        return re.sub(r"\s*\([A-Z]\)$", "", self.game_name)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "game_name": self.game_name,
            "display_name": self.display_name,
            "game_code": self.game_code,
            "revision": self.revision,
            "language": self.language,
        }


def list_bot_roms() -> list[RomInfo]:
    """The Game Boy ROMs the bot supports, from `roms/` (read once and then cached by `modules.roms`)."""
    from modules.roms import list_available_roms

    try:
        roms = list_available_roms()
    except RuntimeError:
        return []
    return [
        RomInfo(rom.file, rom.game_name, rom.game_code, rom.revision, str(rom.language), rom.is_gen1, rom.is_crystal)
        for rom in sorted(roms, key=lambda r: r.file.name.lower())
    ]


def _size_of(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def _describe_files(files: list[Path]) -> list[dict]:
    result = []
    for file in files:
        try:
            if file.is_file():
                result.append({"name": file.name, "size": file.stat().st_size, "modified": _modified(file)})
        except OSError:
            # The bot has just replaced or removed it.
            continue
    return result


def _modified(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat()
    except OSError:
        return None


class Profiles:
    """Creates, copies, renames and (softly) deletes profiles in `profiles/`."""

    def __init__(
        self,
        profiles_path: Path,
        served_profile: str,
        run_options: RunOptions,
        services: Services,
        list_roms: Callable[[], list[RomInfo]] = list_bot_roms,
    ):
        self.profiles_path = profiles_path
        self.served_profile = served_profile
        self.run_options = run_options
        self.services = services
        self.list_roms = list_roms
        self.trash_path = profiles_path / TRASH_DIRECTORY_NAME
        self.backups = ProfileBackups(profiles_path, self.trash_path)
        self._roms_lock = threading.Lock()
        self._recover()

    def _recover(self) -> None:
        """Finishes what an earlier helper was interrupted in. Complete profiles are never touched."""
        if not self.profiles_path.is_dir():
            return
        self.backups.recover(self.names())
        for folder in self.profiles_path.iterdir():
            if not UNFINISHED_NAME.match(folder.name) or not (folder / UNFINISHED_MARKER).is_file():
                continue
            try:
                if time.time() - folder.stat().st_mtime > LEFTOVER_AGE_IN_SECONDS:
                    shutil.rmtree(folder)
            except OSError:
                continue

    # --- Looking things up ---------------------------------------------------------------------

    def _roms(self) -> list[RomInfo]:
        # The list is cached in a file, which two threads must not write at once.
        with self._roms_lock:
            return self.list_roms()

    def names(self) -> list[str]:
        return self.run_options.profiles()

    def _existing(self, name: str) -> Path:
        if not isinstance(name, str) or name not in self.names():
            raise ConfigError(f"There is no profile called '{name}'.", 404)
        return self.profiles_path / name

    def _check_new_name(self, name: str) -> str:
        name = name.strip() if isinstance(name, str) else ""
        if not PROFILE_NAME.match(name):
            raise ConfigError(
                "A profile name has 1 to 40 letters, digits, dots, dashes or underscores (no spaces), "
                "and starts with a letter or digit."
            )
        if (self.profiles_path / name).exists() or any(
            entry.name.lower() == name.lower() for entry in self.profiles_path.iterdir()
        ):
            raise ConfigError(f"There already is a profile (or file) called '{name}'.", 409)
        return name

    def _protected(self) -> dict[str, str]:
        """Profiles that may not be renamed or deleted, with the reason."""
        protected = {}
        started_with = self.run_options.read()["profile"]
        if started_with:
            protected[started_with] = "the bot starts with it (it is the active profile)"
        protected[self.served_profile] = "the bot and the dashboard use it right now"
        return protected

    def _check_unprotected(self, name: str, action: str) -> None:
        reason = self._protected().get(name)
        if reason:
            raise ConfigError(f"'{name}' cannot be {action}: {reason}. Make another profile the active one first.", 409)
        users = [other for other, shared in self._shared_databases().items() if shared == name and other != name]
        if users:
            raise ConfigError(
                f"'{name}' cannot be {action}: {', '.join(users)} write{'s' if len(users) == 1 else ''} "
                f"into its stats database (shared_stats_database in logging.yml). Change that first.",
                409,
            )

    def _metadata(self, path: Path) -> dict:
        from ruamel.yaml import YAML

        try:
            data = YAML(typ="safe").load((path / "metadata.yml").read_text(encoding="utf-8")) or {}
            return data.get("rom") or {}
        except Exception:
            return {}

    def _shared_databases(self) -> dict[str, str]:
        """Profiles that write into another profile's stats database (`shared_stats_database`)."""
        result = {}
        for name in self.names():
            try:
                owner = shared_stats_owner(self.profiles_path / name)
            except Exception:
                # One invalid logging file should not hide the other profiles.
                continue
            if owner and owner != name:
                result[name] = owner
        return result

    # --- Listing -------------------------------------------------------------------------------

    def overview(self) -> dict:
        from modules.stats import get_game_name_for_stats

        roms = self._roms()
        run_options = self.run_options.read()
        protected = self._protected()
        shared = self._shared_databases()
        profiles = []
        for name in self.names():
            path = self.profiles_path / name
            rom = self._metadata(path)
            game_code = str(rom.get("game_code", ""))
            has_rom = any(
                r.id == rom.get("file_name")
                or (
                    r.game_code == game_code and r.revision == rom.get("revision") and r.language == rom.get("language")
                )
                for r in roms
            )
            saves = sorted((path / "saves").glob("*.sav"), reverse=True) if (path / "saves").is_dir() else []
            states = sorted((path / "states").glob("*.ss?"), reverse=True) if (path / "states").is_dir() else []
            profiles.append(
                {
                    "name": name,
                    "game": get_game_name_for_stats(game_code, game_code or "?"),
                    "rom_file": rom.get("file_name"),
                    "rom_available": has_rom,
                    "last_played": _modified(path / "current_state.ss1"),
                    "has_save": (path / "current_save.sav").is_file(),
                    "has_state": (path / "current_state.ss1").is_file(),
                    "has_stats": (self.profiles_path / shared.get(name, name) / "stats.db").is_file(),
                    "save_backups": len(saves),
                    "states": len(states),
                    "size": _size_of(path),
                    "active": name == run_options["profile"],
                    "running": name == self.served_profile,
                    "protected": protected.get(name),
                    "shared_stats_database": shared.get(name),
                    "last_run": self.run_options.last_run(name),
                }
            )
        return {
            "profiles": profiles,
            "active": run_options["profile"],
            "running": self.served_profile,
            "roms": [rom.to_dict() for rom in roms],
            "trash": self.trash(),
            "systemd": self.services.available,
        }

    def details(self, name: str) -> dict:
        path = self._existing(name)

        def files(folder: str, pattern: str) -> list[dict]:
            directory = path / folder
            if not directory.is_dir():
                return []
            return _describe_files(sorted(directory.glob(pattern), reverse=True))

        config_files = sorted(file.name for file in path.glob("*.yml") if file.name != "metadata.yml")
        return {
            "name": name,
            "files": _describe_files([path / "current_save.sav", path / "current_state.ss1"]),
            "save_backups": files("saves", "*.sav"),
            "states": files("states", "*.ss?"),
            "config_files": config_files,
            "exported_pokemon": len(list((path / "pokemon").glob("*.pk?"))) if (path / "pokemon").is_dir() else 0,
            "has_custom_catch_filters": (path / "customcatchfilters.py").is_file(),
        }

    def download(self, name: str, folder: str, file_name: str) -> tuple[str, bytes]:
        path = self._existing(name)
        if folder == "" and file_name in ("current_save.sav", "current_state.ss1"):
            file = path / file_name
        elif folder in ("saves", "states") and DOWNLOAD_NAME.match(file_name or ""):
            file = path / folder / file_name
        else:
            raise ConfigError("Only the save game, the save state, save backups and states can be downloaded.", 403)
        if not file.is_file():
            raise ConfigError("There is no such file.", 404)
        return f"{name} - {file_name}", file.read_bytes()

    # --- Creating ------------------------------------------------------------------------------

    def create(self, name: str, rom_id: str, upload: dict | None) -> dict:
        name = self._check_new_name(name)
        rom = next((r for r in self._roms() if r.id == rom_id), None)
        if rom is None:
            raise ConfigError("Pick one of the ROMs in the roms/ folder.")

        save_game = state = None
        if upload:
            kind, content = self._classify_upload(upload, rom)
            if kind == "state":
                state = content
            else:
                save_game = content

        path = self._start_unfinished(name)
        try:
            write_atomically(
                path / "metadata.yml",
                "version: 1\n"
                "rom:\n"
                f"  file_name: {_yaml_string(rom.file.name)}\n"
                f"  game_code: {rom.game_code}\n"
                f"  revision: {rom.revision}\n"
                f"  language: {rom.language}\n",
            )
            if save_game is not None:
                write_atomically(path / "current_save.sav", save_game)
            if state is not None:
                write_atomically(path / "current_state.ss1", state)
            self._publish(path, name)
        finally:
            shutil.rmtree(path, ignore_errors=True)
        return {"name": name}

    def _start_unfinished(self, name: str) -> Path:
        folder = self.profiles_path / f".{name}.{uuid.uuid4().hex}.unfinished"
        folder.mkdir()
        (folder / UNFINISHED_MARKER).touch()
        return folder

    def _publish(self, folder: Path, name: str) -> None:
        """Makes `folder` the profile `name`, in one step, with the config backups inside it."""
        self._check_new_name(name)
        self.backups.set_orphans_aside(name)
        (folder / UNFINISHED_MARKER).unlink(missing_ok=True)
        os.replace(folder, self.profiles_path / name)
        self.backups.unpack(name)

    def _classify_upload(self, upload: dict, rom: RomInfo | None) -> tuple[str, bytes]:
        """Whether an upload is a save game ("save") or an mGBA save state ("state"), and its bytes."""
        content, file_name = self._decode_upload(upload)
        try:
            return classify_save(content, rom.file if rom else None, file_name), content
        except SaveStateError as error:
            raise ConfigError(f"{file_name}: {error}") from error

    @staticmethod
    def _decode_upload(upload: dict) -> tuple[bytes, str]:
        file_name = str(upload.get("name", "the file"))[:120]
        try:
            content = base64.b64decode(str(upload.get("content", "")), validate=True)
        except (binascii.Error, ValueError) as error:
            raise ConfigError("The uploaded file could not be read.") from error
        if not content:
            raise ConfigError(f"{file_name} is empty.")
        if len(content) > MAX_UPLOAD_SIZE:
            raise ConfigError(f"{file_name} is too big for a Game Boy save game or save state.")
        return content, file_name

    def duplicate(
        self, source: str, name: str, with_stats: bool, is_cancelled: Callable[[], bool] = lambda: False
    ) -> dict:
        source_path = self._existing(source)
        name = self._check_new_name(name)

        def stop_if_cancelled() -> None:
            if is_cancelled():
                raise ConfigError("The copy was cancelled. Nothing was changed.", 503)

        def copy_file(from_file: str, to_file: str) -> None:
            stop_if_cancelled()
            shutil.copy2(from_file, to_file)

        def copy_stats() -> None:
            database = stats_database_path(source_path) if with_stats else None
            if database is not None and database.is_file():
                copy_live_database(database, temporary / "stats.db", stop_if_cancelled)

        temporary = self._start_unfinished(name)
        try:
            shutil.copytree(
                source_path,
                temporary,
                ignore=shutil.ignore_patterns(*STATS_FILES, *NOT_COPIED),
                copy_function=copy_file,
                dirs_exist_ok=True,
            )
            detach_stats(source_path, temporary)
            try:
                rom = self._rom_of(source_path)
                copy_position_and_stats(source_path, temporary, rom, copy_stats, stop_if_cancelled)
            except DatabaseTooBusy as error:
                raise ConfigError(
                    "The bot writes to the stats too often to copy them while it runs. Stop the bot first, or "
                    "copy the profile without its stats. Nothing was changed.",
                    409,
                ) from error
            except RecoveryError as error:
                raise ConfigError(
                    f"'{source}' can't be copied now: {error} If the bot runs this profile, try again in a few "
                    "minutes. Otherwise start it, check the party and the PC boxes, and copy it after that. "
                    "Nothing was changed.",
                    409,
                ) from error
            self.backups.pack(source, temporary, copy=True)
            stop_if_cancelled()
            self._publish(temporary, name)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
        return {"name": name}

    # --- Loading an earlier save game or state ------------------------------------------------

    def _rom_of(self, path: Path) -> RomInfo | None:
        rom = self._metadata(path)
        roms = self._roms()
        return next((r for r in roms if r.id == rom.get("file_name")), None) or next(
            (
                r
                for r in roms
                if r.game_code == str(rom.get("game_code", ""))
                and r.revision == rom.get("revision")
                and r.language == rom.get("language")
            ),
            None,
        )

    async def _bot_is_running(self) -> bool:
        if not self.services.available or "pokebot" not in self.services.names:
            return False
        status = next((s for s in await self.services.status() if s["name"] == "pokebot"), {})
        return status.get("active") in ("active", "activating", "deactivating", "reloading")

    async def load(
        self, name: str, folder: str | None, file_name: str | None, upload: dict | None, *, without_save: bool = False
    ) -> dict:
        """See `_load()`. Refused while the bot runs the profile."""
        self._existing(name)
        if name in (self.served_profile, self.run_options.read()["profile"]) and await self._bot_is_running():
            raise ConfigError(
                f"The bot is running, and it writes '{name}'s save state when it stops. "
                "Stop the bot on the Settings page first, then load the file and start it again.",
                409,
            )
        return await asyncio.to_thread(self._load, name, folder, file_name, upload, without_save)

    def _load(
        self, name: str, folder: str | None, file_name: str | None, upload: dict | None, without_save: bool = False
    ) -> dict:
        """
        Makes a save backup, a state or an uploaded file the profile's current save game or state. The bot
        then starts in Manual mode, so that it does not carry on with a hunt from somewhere else.

        A state brings the game's save (with the PC boxes) from the same moment along. Older states have no
        save in them. They are refused, unless `without_save` says that the current save shall stay.

        What it replaces is kept: `current_save.sav` goes to `saves/<time>_before-load.sav` and
        `current_state.ss1` to `states/before-load_<time>.ss1` (names the bot's own clean-up of
        save backups does not touch). A save game only counts when there is no state, so loading a
        save game also moves the current state there.
        """
        path = self._existing(name)
        if upload is not None:
            kind, content = self._classify_upload(upload, self._rom_of(path))
            source = str(upload.get("name", "the file"))[:120]
        elif folder in ("saves", "states") and DOWNLOAD_NAME.match(file_name or ""):
            file = path / folder / file_name
            if not file.is_file():
                raise ConfigError("There is no such file.", 404)
            content = file.read_bytes()
            kind = "save" if folder == "saves" else "state"
            source = f"{folder}/{file_name}"
            if kind == "state":
                self._check_state(path, content, file_name)
        else:
            raise ConfigError("Pick a save backup or a state of this profile, or upload a file.")

        save = content
        if kind == "state":
            save = self._save_of_state(content)
            if save is None and not without_save:
                raise ConfigError(
                    "This save state is from before the bot kept the game's save together with it. If you load it, "
                    "the PC boxes stay as they are now, so Pokémon can be there twice or be missing.",
                    428,
                )

        now = datetime.now()
        kept = []
        current_save = path / "current_save.sav"
        current_state = path / "current_state.ss1"
        old_save = current_save.read_bytes() if current_save.is_file() else None
        old_state = current_state.read_bytes() if current_state.is_file() else None
        if save is not None and old_save:
            with open_backup(path / "saves", now.strftime("%Y-%m-%d_%H-%M-%S"), "_before-load.sav") as backup:
                backup.write(old_save)
                kept.append(f"saves/{Path(backup.name).name}")
        if old_state is not None:
            with open_backup(path / "states", now.strftime("before-load_%Y-%m-%d_%H-%M-%S"), ".ss1") as backup:
                backup.write(old_state)
                kept.append(f"states/{Path(backup.name).name}")

        try:
            if kind == "state" and save is not None:
                # The clock that mGBA appends to the save goes on from where it was.
                write_atomically(current_save, save + (old_save or b"")[SRAM_SIZE:])
            elif save is not None:
                write_atomically(current_save, save)
            if kind == "save":
                # Otherwise the bot would load the state, and with it the game as it was before.
                current_state.unlink(missing_ok=True)
            else:
                write_atomically(current_state, content)
        except OSError as error:
            if save is not None and old_save is not None:
                write_atomically(current_save, old_save)
            raise ConfigError(f"Nothing was loaded, because the files could not be written: {error}", 507) from error
        save_last_run(path, "Manual", 1)
        return {"name": name, "kind": kind, "source": source, "kept": kept}

    def _check_state(self, path: Path, content: bytes, file_name: str) -> None:
        rom = self._rom_of(path)
        try:
            classify_save(content, rom.file if rom else None, file_name)
        except SaveStateError as error:
            raise ConfigError(f"{file_name}: {error}") from error

    @staticmethod
    def _save_of_state(content: bytes) -> bytes | None:
        try:
            return save_in_state_file(content)
        except SaveStateError as error:
            raise ConfigError(str(error)) from error

    # --- Renaming and deleting -----------------------------------------------------------------

    def rename(self, name: str, new_name: str) -> dict:
        path = self._existing(name)
        self._check_unprotected(name, "renamed")
        new_name = self._check_new_name(new_name)
        self.backups.pack(name, path)
        try:
            self._publish(path, new_name)
        except Exception:
            self._unpack_if_still_there(name)
            raise
        return {"name": new_name}

    def delete(self, name: str, confirmation: str) -> dict:
        path = self._existing(name)
        if confirmation != name:
            raise ConfigError("Type the profile's name to confirm.")
        self._check_unprotected(name, "deleted")
        self.trash_path.mkdir(exist_ok=True)
        trash_name = f"{name}__{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        if (self.trash_path / trash_name).exists():
            raise ConfigError("Wait a second and try again.", 409)
        # Nothing is removed: the whole folder (saves, states, stats, config backups) moves to the trash.
        self.backups.pack(name, path)
        try:
            os.replace(path, self.trash_path / trash_name)
        except OSError:
            self._unpack_if_still_there(name)
            raise
        return {"trash_name": trash_name}

    def _unpack_if_still_there(self, name: str) -> None:
        if (self.profiles_path / name).is_dir():
            self.backups.unpack(name)

    def trash(self) -> list[dict]:
        if not self.trash_path.is_dir():
            return []
        result = []
        for entry in sorted(self.trash_path.iterdir(), key=lambda e: e.name, reverse=True):
            match = TRASH_NAME.match(entry.name)
            if not match or not entry.is_dir():
                continue
            result.append(
                {
                    "trash_name": entry.name,
                    "name": match["name"],
                    "deleted": datetime.strptime(match["stamp"], "%Y%m%d-%H%M%S").astimezone().isoformat(),
                    "size": _size_of(entry),
                }
            )
        return result

    def restore(self, trash_name: str, name: str | None) -> dict:
        entry = next((e for e in self.trash() if e["trash_name"] == trash_name), None)
        if entry is None:
            raise ConfigError("There is no such profile in the trash.", 404)
        name = self._check_new_name(name or entry["name"])
        # Backups that an older version left behind when it deleted this profile.
        self.backups.set_orphans_aside(entry["name"])
        self._publish(self.trash_path / trash_name, name)
        return {"name": name}

    # --- Switching -----------------------------------------------------------------------------

    async def activate(self, name: str, restart: bool, request: web.Request | None = None) -> dict:
        """
        Makes `name` the profile the services start with (only `POKEBOT_PROFILE` changes: a profile
        that ran before resumes its own mode and speed), and restarts them if `restart`.

        With a `request`, systemctl only runs once the answer has been sent: restarting stops this
        helper (and the dashboard, which passes the answer on) straight away.
        """
        path = self._existing(name)
        if await asyncio.to_thread(self._rom_of, path) is None:
            file_name = self._metadata(path).get("file_name") or "its ROM"
            raise ConfigError(
                f"{name}'s ROM ({file_name}) is not in roms/, so the bot can't start with it. "
                "Put the ROM there first, then make the profile active."
            )
        self.run_options.switch_profile(name)
        if not restart:
            return {"restarting": []}
        names = [s for s in PROFILE_SERVICES if "restart" in self.services.allowed.get(s, ())]
        if not names:
            return {"restarting": []}
        if not self.services.available:
            raise ConfigError("Saved, but there is no systemd here: restart the bot and the dashboard yourself.", 501)
        units = [self.services.check(s) for s in names]
        # One call, --no-block, in the order of PROFILE_SERVICES: systemd queues all the restarts
        # before it gets to stopping this helper.
        if request is None:
            await self.services.systemctl_no_block("restart", *units)
        else:
            run_after_reply(request, lambda: self.services.systemctl_no_block("restart", *units))
        return {"restarting": names}


def _yaml_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def add_profile_routes(app: web.Application, profiles: Profiles) -> None:
    """Adds the Profiles page's calls (`/profiles/...`) to the control helper's app."""
    routes = web.RouteTableDef()
    tasks = ProfileTasks()

    async def close_tasks(_) -> None:
        await tasks.close()

    app.on_shutdown.append(close_tasks)

    async def body_of(request: web.Request) -> dict:
        try:
            body = await request.json()
        except Exception as error:
            raise ConfigError("The request must be JSON.") from error
        if not isinstance(body, dict):
            raise ConfigError("The request must be a JSON object.")
        return body

    @routes.get("/profiles")
    async def overview(request: web.Request):
        return web.json_response(await tasks.read(profiles.overview))

    @routes.get("/profiles/details")
    async def details(request: web.Request):
        return web.json_response(await tasks.read(profiles.details, request.query.get("name", "")))

    @routes.get("/profiles/download")
    async def download(request: web.Request):
        name, content = await tasks.read(
            profiles.download,
            request.query.get("name", ""),
            request.query.get("folder", ""),
            request.query.get("file", ""),
        )
        return web.Response(body=content, content_type="application/octet-stream")

    @routes.post("/profiles/create")
    async def create(request: web.Request):
        body = await body_of(request)
        upload = body.get("upload")
        result = await tasks.change(
            [body.get("name")],
            profiles.create,
            body.get("name", ""),
            body.get("rom", ""),
            upload if isinstance(upload, dict) else None,
        )
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/duplicate")
    async def duplicate(request: web.Request):
        body = await body_of(request)
        source, name = body.get("source", ""), body.get("name", "")
        result = await tasks.copy([source, name], profiles.duplicate, source, name, body.get("with_stats") is True)
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/rename")
    async def rename(request: web.Request):
        body = await body_of(request)
        name, new_name = body.get("name", ""), body.get("new_name", "")
        result = await tasks.change([name, new_name], profiles.rename, name, new_name)
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/delete")
    async def delete(request: web.Request):
        body = await body_of(request)
        name = body.get("name", "")
        result = await tasks.change([name], profiles.delete, name, body.get("confirm", ""))
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/restore")
    async def restore(request: web.Request):
        body = await body_of(request)
        new_name = body.get("name") if isinstance(body.get("name"), str) and body.get("name") else None
        trash_name = str(body.get("trash_name", ""))
        # The entry itself, its original name (whose backups may be taken along) and the new name.
        match = TRASH_NAME.match(trash_name)
        names = [trash_name, match["name"] if match else None, new_name]
        result = await tasks.change(names, profiles.restore, trash_name, new_name)
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/load")
    async def load(request: web.Request):
        body = await body_of(request)
        upload = body.get("upload")
        name = body.get("name", "")
        upload = upload if isinstance(upload, dict) else None
        without_save = body.get("without_save") is True
        result = await tasks.change_with(
            [name],
            lambda: profiles.load(name, body.get("folder"), body.get("file"), upload, without_save=without_save),
        )
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/activate")
    async def activate(request: web.Request):
        body = await body_of(request)
        name = body.get("name", "")
        result = await tasks.change_with([name], lambda: profiles.activate(name, body.get("restart") is True, request))
        return web.json_response({"ok": True, **result})

    app.add_routes(routes)
