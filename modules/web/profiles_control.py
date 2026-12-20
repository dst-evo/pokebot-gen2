"""
The control helper's profile management, for the dashboard's Profiles page.

Like the rest of the control helper (see modules/web/control.py), this only ever writes inside
`profiles/`, and only what is listed here:

- list the profiles (game, ROM, last played, size, save backups and states, which one the bot
  starts with), and the ROMs a new profile can use;
- create a profile for a ROM, optionally from an uploaded save game (`.sav`) or save state
  (`.ss0`-`.ss9`, `.ss1` from the bot);
- duplicate a profile (with or without its stats database), and rename it;
- delete a profile, which only moves it to `profiles/_trash/`: nothing is ever removed from disk
  here, so no save game or save state can get lost. Profiles in the trash can be restored;
- make a profile the one the bot starts with, and restart the services so they all use it;
- download a profile's save game, save state, save backups and states;
- load a save backup, a state or an uploaded file as a profile's current save game or state
  (not while the bot runs that profile). What it replaces is kept under `saves/` and `states/`.

The profile the bot starts with, and the one this helper was started for (which the bot runs),
cannot be renamed or deleted. Names from a request are checked against a strict pattern and the
list of existing profiles, so no path from a request reaches the disk.
"""

import base64
import binascii
import os
import re
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from aiohttp import web

from modules.save_state_file import PNG_SIGNATURE, SaveStateError, state_from_png
from modules.web.control import ConfigError, RunOptions, Services, _write_atomically, run_after_reply

TRASH_DIRECTORY_NAME = "_trash"
CONFIG_BACKUP_DIRECTORY_NAME = "_config-backups"
PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,39}$")
TRASH_NAME = re.compile(r"^(?P<name>[^/\\]+?)__(?P<stamp>\d{8}-\d{6})$")
DOWNLOAD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,80}\.(sav|ss[0-9])$")
MAX_UPLOAD_SIZE = 384 * 1024
STATS_FILES = ("stats.db", "stats.db-wal", "stats.db-shm", "stats.db-journal")
# The services that read the profile when they start, in the order they are restarted: this helper
# comes last, because stopping it also ends systemctl (it runs in the helper's process group).
PROFILE_SERVICES = ("pokebot", "pokebot-dashboard", "pokebot-control")


class RomInfo:
    """What the Profiles page needs to know about a ROM in `roms/`."""

    def __init__(self, file: Path, game_name: str, game_code: str, revision: int, language: str):
        self.file = file
        self.game_name = game_name
        self.game_code = game_code
        self.revision = revision
        self.language = language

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
        RomInfo(rom.file, rom.game_name, rom.game_code, rom.revision, str(rom.language))
        for rom in sorted(roms, key=lambda r: r.file.name.lower())
    ]


def _crc32_of(path: Path) -> int:
    with open(path, "rb") as handle:
        return binascii.crc32(handle.read())


def _size_of(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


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

    # --- Looking things up ---------------------------------------------------------------------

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
        from ruamel.yaml import YAML

        result = {}
        for name in self.names():
            file = self.profiles_path / name / "logging.yml"
            if not file.is_file():
                continue
            try:
                value = (YAML(typ="safe").load(file.read_text(encoding="utf-8")) or {}).get("shared_stats_database")
            except Exception:
                continue
            if isinstance(value, str) and value.strip():
                result[name] = value.strip()
        return result

    # --- Listing -------------------------------------------------------------------------------

    def overview(self) -> dict:
        from modules.stats import get_game_name_for_stats

        roms = self.list_roms()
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
                    "has_stats": (path / "stats.db").is_file(),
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
            return [
                {"name": file.name, "size": file.stat().st_size, "modified": _modified(file)}
                for file in sorted(directory.glob(pattern), reverse=True)
                if file.is_file()
            ]

        config_files = sorted(file.name for file in path.glob("*.yml") if file.name != "metadata.yml")
        return {
            "name": name,
            "files": [
                {"name": file, "size": (path / file).stat().st_size, "modified": _modified(path / file)}
                for file in ("current_save.sav", "current_state.ss1")
                if (path / file).is_file()
            ],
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
        rom = next((r for r in self.list_roms() if r.id == rom_id), None)
        if rom is None:
            raise ConfigError("Pick one of the ROMs in the roms/ folder.")

        save_game = state = None
        if upload:
            kind, content = self._classify_upload(upload, rom)
            if kind == "state":
                state = content
            else:
                save_game = content

        path = self.profiles_path / name
        path.mkdir()
        try:
            _write_atomically(
                path / "metadata.yml",
                "version: 1\n"
                "rom:\n"
                f"  file_name: {_yaml_string(rom.file.name)}\n"
                f"  game_code: {rom.game_code}\n"
                f"  revision: {rom.revision}\n"
                f"  language: {rom.language}\n",
            )
            if save_game is not None:
                (path / "current_save.sav").write_bytes(save_game)
            if state is not None:
                (path / "current_state.ss1").write_bytes(state)
        except Exception:
            shutil.rmtree(path, ignore_errors=True)
            raise
        return {"name": name}

    def _classify_upload(self, upload: dict, rom: RomInfo | None) -> tuple[str, bytes]:
        """Whether an upload is a save game ("save") or an mGBA save state ("state"), and its bytes."""
        content, file_name = self._decode_upload(upload)
        if content.startswith(PNG_SIGNATURE):
            try:
                state_data = state_from_png(content)
            except SaveStateError as error:
                raise ConfigError(f"{file_name}: {error}") from error
            if state_data is None:
                raise ConfigError(f"{file_name} is a picture, but not an mGBA save state.")
            self._check_state_rom(state_data, rom)
            return "state", content
        if len(content) >= 8 and content[1:4] == b"\x00\x40\x00":
            # A raw mGBA Game Boy state: its version is 0x004000xx (little-endian).
            self._check_state_rom(content, rom)
            return "state", content
        if 8 * 1024 <= len(content) <= 160 * 1024:
            return "save", content
        raise ConfigError(f"{file_name} is neither a save game (.sav, 32 KB) nor an mGBA save state (.ss0-.ss9).")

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

    @staticmethod
    def _check_state_rom(state_data: bytes, rom: RomInfo | None) -> None:
        if rom is None:
            raise ConfigError("This profile's ROM is not in roms/, so a save state for it cannot be checked.")
        # mGBA's Game Boy states start with a version and the CRC32 of the ROM they belong to.
        state_crc = int.from_bytes(state_data[4:8], "little")
        if state_crc != _crc32_of(rom.file):
            raise ConfigError(
                f"This save state was made with another ROM than {rom.file.name}. Pick the ROM it belongs to."
            )

    def duplicate(self, source: str, name: str, with_stats: bool) -> dict:
        source_path = self._existing(source)
        name = self._check_new_name(name)
        target = self.profiles_path / name
        temporary = self.profiles_path / f".{name}.copying"
        shutil.rmtree(temporary, ignore_errors=True)
        try:
            shutil.copytree(source_path, temporary, ignore=shutil.ignore_patterns(*STATS_FILES, "__pycache__"))
            if with_stats and (source_path / "stats.db").is_file():
                # The bot may be writing to it, so copy it the way SQLite does a backup.
                source_db = sqlite3.connect(f"{(source_path / 'stats.db').as_uri()}?mode=ro", uri=True, timeout=10)
                target_db = sqlite3.connect(temporary / "stats.db")
                try:
                    source_db.backup(target_db)
                finally:
                    target_db.close()
                    source_db.close()
            os.replace(temporary, target)
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
        self._copy_config_backups(source, name)
        return {"name": name}

    # --- Loading an earlier save game or state ------------------------------------------------

    def _rom_of(self, path: Path) -> RomInfo | None:
        rom = self._metadata(path)
        roms = self.list_roms()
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

    async def load(self, name: str, folder: str | None, file_name: str | None, upload: dict | None) -> dict:
        """
        Makes a save backup, a state or an uploaded file the profile's current save game or state.

        What it replaces is kept: `current_save.sav` goes to `saves/<time>_before-load.sav` and
        `current_state.ss1` to `states/before-load_<time>.ss1` (names the bot's own clean-up of
        save backups does not touch). A save game only counts when there is no state, so loading a
        save game also moves the current state there.
        """
        path = self._existing(name)
        if name in (self.served_profile, self.run_options.read()["profile"]) and await self._bot_is_running():
            raise ConfigError(
                f"The bot is running, and it writes '{name}'s save state when it stops. "
                "Stop the bot on the Settings page first, then load the file and start it again.",
                409,
            )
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
        else:
            raise ConfigError("Pick a save backup or a state of this profile, or upload a file.")

        now = datetime.now()
        kept = []
        current_save = path / "current_save.sav"
        current_state = path / "current_state.ss1"
        if kind == "save" and current_save.is_file() and current_save.stat().st_size > 0:
            (path / "saves").mkdir(exist_ok=True)
            target = path / "saves" / now.strftime("%Y-%m-%d_%H-%M-%S_before-load.sav")
            shutil.copy2(current_save, target)
            kept.append(f"saves/{target.name}")
        if current_state.is_file():
            (path / "states").mkdir(exist_ok=True)
            target = path / "states" / now.strftime("before-load_%Y-%m-%d_%H-%M-%S.ss1")
            shutil.copy2(current_state, target)
            kept.append(f"states/{target.name}")

        if kind == "save":
            _write_bytes_atomically(current_save, content)
            # Otherwise the bot would load the state, and with it the game as it was before.
            current_state.unlink(missing_ok=True)
        else:
            _write_bytes_atomically(current_state, content)
        return {"name": name, "kind": kind, "source": source, "kept": kept}

    # --- Renaming and deleting -----------------------------------------------------------------

    def rename(self, name: str, new_name: str) -> dict:
        path = self._existing(name)
        self._check_unprotected(name, "renamed")
        new_name = self._check_new_name(new_name)
        os.replace(path, self.profiles_path / new_name)
        self._move_config_backups(name, new_name)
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
        # Nothing is removed: the whole folder (saves, states, stats) moves to the trash.
        os.replace(path, self.trash_path / trash_name)
        return {"trash_name": trash_name}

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
        os.replace(self.trash_path / trash_name, self.profiles_path / name)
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
        if self._rom_of(path) is None:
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

    # --- Config backups follow the profile ------------------------------------------------------

    def _config_backups(self, name: str) -> list[Path]:
        folder = self.profiles_path / CONFIG_BACKUP_DIRECTORY_NAME
        if not folder.is_dir():
            return []
        return [p for p in folder.iterdir() if p.name.startswith(f"profile-{name}__")]

    def _move_config_backups(self, name: str, new_name: str) -> None:
        for backup in self._config_backups(name):
            backup.rename(backup.with_name(f"profile-{new_name}__" + backup.name.split("__", 1)[1]))

    def _copy_config_backups(self, name: str, new_name: str) -> None:
        for backup in self._config_backups(name):
            shutil.copy2(backup, backup.with_name(f"profile-{new_name}__" + backup.name.split("__", 1)[1]))


def _write_bytes_atomically(path: Path, content: bytes) -> None:
    """Writes to a temporary file next to `path` and then swaps it in, so the bot never reads half a file."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _yaml_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def add_profile_routes(app: web.Application, profiles: Profiles) -> None:
    """Adds the Profiles page's calls (`/profiles/...`) to the control helper's app."""
    routes = web.RouteTableDef()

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
        return web.json_response(profiles.overview())

    @routes.get("/profiles/details")
    async def details(request: web.Request):
        return web.json_response(profiles.details(request.query.get("name", "")))

    @routes.get("/profiles/download")
    async def download(request: web.Request):
        name, content = profiles.download(
            request.query.get("name", ""), request.query.get("folder", ""), request.query.get("file", "")
        )
        return web.Response(body=content, content_type="application/octet-stream")

    @routes.post("/profiles/create")
    async def create(request: web.Request):
        body = await body_of(request)
        upload = body.get("upload")
        result = profiles.create(
            body.get("name", ""), body.get("rom", ""), upload if isinstance(upload, dict) else None
        )
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/duplicate")
    async def duplicate(request: web.Request):
        body = await body_of(request)
        result = profiles.duplicate(body.get("source", ""), body.get("name", ""), body.get("with_stats") is True)
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/rename")
    async def rename(request: web.Request):
        body = await body_of(request)
        return web.json_response({"ok": True, **profiles.rename(body.get("name", ""), body.get("new_name", ""))})

    @routes.post("/profiles/delete")
    async def delete(request: web.Request):
        body = await body_of(request)
        return web.json_response({"ok": True, **profiles.delete(body.get("name", ""), body.get("confirm", ""))})

    @routes.post("/profiles/restore")
    async def restore(request: web.Request):
        body = await body_of(request)
        new_name = body.get("name") if isinstance(body.get("name"), str) and body.get("name") else None
        return web.json_response({"ok": True, **profiles.restore(body.get("trash_name", ""), new_name)})

    @routes.post("/profiles/load")
    async def load(request: web.Request):
        body = await body_of(request)
        upload = body.get("upload")
        result = await profiles.load(
            body.get("name", ""),
            body.get("folder"),
            body.get("file"),
            upload if isinstance(upload, dict) else None,
        )
        return web.json_response({"ok": True, **result})

    @routes.post("/profiles/activate")
    async def activate(request: web.Request):
        body = await body_of(request)
        return web.json_response(
            {"ok": True, **await profiles.activate(body.get("name", ""), body.get("restart") is True, request)}
        )

    app.add_routes(routes)
