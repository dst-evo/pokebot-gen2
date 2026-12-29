"""
The dashboard's control helper: what the Settings page can change.

The dashboard itself only reads (on the Raspberry Pi it runs sandboxed, with the bot folder
mounted read-only). Everything that changes something goes through this small, separate
helper (`control.py`), which the dashboard reaches over a Unix socket that only the bot's
user can open. The helper can do exactly this and nothing else:

- read and write the bot's YAML config files (the shared ones in `profiles/` and the
  profile's own overrides in `profiles/<profile>/`), after checking them against the same
  schemas the bot uses, with a backup of the old version;
- change single settings that the Settings page has its own controls for (such as what
  the bot does when it finds a shiny), the same way, keeping the rest of the file;
- write the run options (profile, bot mode, emulation speed) that the systemd services
  read from `profiles/_service.env`, and the mode and speed the bot resumes with
  (`profiles/<profile>/last_run.json`);
- start, stop and restart the listed systemd services, and show their recent log lines.

It never runs code from a request: Python files such as `customcatchfilters.py` cannot be
edited here, file names are looked up in a fixed list, and service names and actions too.
"""

import asyncio
import hashlib
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from aiohttp import web

from modules.last_run import EMULATION_SPEEDS as _SPEEDS

# The one list of emulation speeds (from modules/last_run.py), as the strings the run options use.
EMULATION_SPEEDS = [str(speed) for speed in _SPEEDS]
MAX_FILE_SIZE = 256 * 1024
BACKUPS_TO_KEEP = 20
BACKUP_DIRECTORY_NAME = "_config-backups"
RUN_OPTIONS_FILE_NAME = "_service.env"
SERVICE_ACTIONS = ("start", "stop", "restart")
# Restarting these stops this helper (or the dashboard that passes its answer on) straight away,
# so they are only restarted once the answer is on its way (see `run_after_reply()`).
SELF_RESTARTING_SERVICES = ("pokebot-control", "pokebot-dashboard")
# How long to wait after sending an answer before running systemctl, so that the dashboard has
# passed the answer on to the browser before it is stopped.
REPLY_DELAY_SECONDS = 0.5
# web.RequestKey is newer than some aiohttp versions the bot accepts; a plain string works there.
_AFTER_REPLY = web.RequestKey("after_reply", object) if hasattr(web, "RequestKey") else "after_reply"
# The battle.yml settings the Settings page's "When the bot finds a shiny" card changes.
CATCHING_SETTINGS = ["auto_catch", "save_after_catching"]
_MISSING = object()

# The settings the Settings page has forms for (besides catching and video): the file, and for each
# setting (a path as in `ConfigFiles.update_values()`) the kind of value it takes. The bot's own
# check of the file (on saving) decides which values are allowed, such as the choices of `faint_action`.
SETTING_GROUPS: dict[str, tuple[str, dict[str, str]]] = {
    "http_server": ("http.yml", {"http_server.enable": "bool", "http_server.ip": "read", "http_server.port": "read"}),
    "battle": (
        "battle.yml",
        {
            "hp_threshold": "number",
            "trainer_battles": "text",
            "trainer_healing_items": "text",
            "training_strategy": "text",
            "encounter_method": "text",
            "weaken_before_catching": "bool",
            "switch_to_weaken": "bool",
            "switch_box_before_resets": "bool",
            "switch_strategy": "text",
            "lead_cannot_battle_action": "text",
            "faint_action": "text",
            "new_move": "text",
            "stop_evolution": "bool",
        },
    ),
    "clock": ("clock.yml", {"gen2_time_of_day": "text"}),
    "breeding": (
        "breeding.yml",
        {
            "method": "text",
            "second_parent": "number",
        },
    ),
    "safari": (
        "safari.yml",
        {
            "area": "text",
            "keep_money": "number",
            "minimum_balls": "number",
        },
    ),
    "bug_contest": (
        "bug_contest.yml",
        {
            "freeze_clock": "bool",
            "strategy": "text",
        },
    ),
    "money_maker": (
        "money_maker.yml",
        {
            "target_money": "number",
            "max_runs": "number",
            "heal_below_percent": "number",
            "healing_items": "number",
            "revives": "number",
            "keep_money": "number",
            "max_losses_in_a_row": "number",
        },
    ),
    "rematch": (
        "rematch.yml",
        {
            "enable": "bool",
            "poke_balls_minimum": "number",
            "poke_balls_target": "number",
            "max_walk_steps": "number",
            "rounds_per_day": "number",
            "pick_berries": "bool",
            "catch_pidgey": "bool",
            "pidgey_level": "number",
        },
    ),
    "logging": ("logging.yml", {"log_encounters": "bool"}),
    "catch_block": ("catch_block.yml", {"block_list": "list"}),
    "discord": (
        "discord.yml",
        {
            "global_webhook_url": "text",
            "shiny_pokemon_encounter.enable": "bool",
            "shiny_pokemon_encounter.ping_mode": "optional text",
            "shiny_pokemon_encounter.ping_id": "optional text",
        },
    ),
    # Only read: whether OBS is used (and still with the default password), for a warning.
    "obs": ("obs.yml", {"screenshot": "read", "replay_buffer": "read"}),
}


_KIND_TEXT = {
    "bool": "true or false",
    "number": "a number",
    "text": "text",
    "optional text": "text or null",
    "list": "a list of names",
}


def _value_fits(kind: str, value) -> bool:
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "text":
        return isinstance(value, str) and len(value) <= 2000
    if kind == "optional text":
        return value is None or (isinstance(value, str) and len(value) <= 2000)
    if kind == "list":
        return (
            isinstance(value, list) and len(value) <= 500 and all(isinstance(v, str) and len(v) <= 100 for v in value)
        )
    return False


def _sha(content: str | None) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _config_classes() -> dict[str, type]:
    """The bot's config files, by file name, with the schema each one must satisfy."""
    from modules.config import CONFIG_ATTRS, schemas_v1

    by_file_name = {
        value.filename: value
        for value in vars(schemas_v1).values()
        if isinstance(value, type) and isinstance(getattr(value, "filename", None), str)
    }
    return {
        f"{attr}.yml": by_file_name[f"{attr}.yml"] for attr in sorted(CONFIG_ATTRS) if f"{attr}.yml" in by_file_name
    }


class ConfigError(Exception):
    """A request the helper refuses, with a message for the Settings page."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class ConfigFile:
    id: str
    scope: str  # "shared" (profiles/x.yml) or "profile" (profiles/<profile>/x.yml)
    name: str
    path: Path
    schema: type


class ConfigFiles:
    """The YAML config files the Settings page may read and write, and their backups."""

    def __init__(self, profiles_path: Path, profile: str, template_path: Path):
        self.profiles_path = profiles_path
        self.profile = profile
        self.template_path = template_path
        self.backup_path = self.profiles_path / BACKUP_DIRECTORY_NAME
        self.schemas = _config_classes()

    def for_profile(self, profile: str) -> "ConfigFiles":
        """The same files for another profile (its own overrides, the same shared files)."""
        return ConfigFiles(self.profiles_path, profile, self.template_path)

    # --- Which files there are ---------------------------------------------------------------

    def files(self) -> list[ConfigFile]:
        result = []
        for name, schema in self.schemas.items():
            result.append(ConfigFile(f"shared/{name}", "shared", name, self.profiles_path / name, schema))
            result.append(
                ConfigFile(f"profile/{name}", "profile", name, self.profiles_path / self.profile / name, schema)
            )
        return result

    def get(self, file_id: str) -> ConfigFile:
        # Only ids from the fixed list are accepted, so no path from a request ever reaches the disk.
        for file in self.files():
            if file.id == file_id:
                return file
        raise ConfigError(f"There is no config file called '{file_id}'.", 404)

    def overview(self) -> list[dict]:
        """One entry per config file name: which of the two files the bot uses."""
        result = []
        for name in self.schemas:
            shared = self.get(f"shared/{name}")
            profile = self.get(f"profile/{name}")
            in_use = profile if profile.path.is_file() else shared
            result.append(
                {
                    "name": name,
                    "in_use": in_use.id if in_use.path.is_file() else None,
                    "shared": self._describe(shared),
                    "profile": self._describe(profile),
                }
            )
        return result

    def _describe(self, file: ConfigFile) -> dict:
        exists = file.path.is_file()
        return {
            "id": file.id,
            "path": file.path.relative_to(self.profiles_path.parent).as_posix(),
            "exists": exists,
            "modified": datetime.fromtimestamp(file.path.stat().st_mtime).astimezone().isoformat() if exists else None,
        }

    # --- Reading -----------------------------------------------------------------------------

    def read(self, file_id: str) -> dict:
        file = self.get(file_id)
        content = self._read_text(file.path)
        starting_point = None
        if content is None:
            # Not there yet: offer what the bot uses now as a starting point.
            if file.scope == "profile":
                starting_point = self._read_text(self.profiles_path / file.name)
            if starting_point is None:
                starting_point = self._read_text(self.template_path / file.name)
        shown = content if content is not None else (starting_point or "")
        return {
            **self._describe(file),
            "scope": file.scope,
            "name": file.name,
            "content": shown,
            "sha": _sha(content),
            "backups": self.backups(file),
            "missing": self.missing_sections(file.name, shown),
        }

    def missing_sections(self, name: str, content: str) -> list[dict]:
        """
        Top-level settings that the current template has and `content` doesn't, each with the
        template's text for it (its comments and default values). Files copied from an older
        version of the bot lack newer settings; the bot then quietly uses their defaults.
        """
        from ruamel.yaml import YAML

        template = self._read_text(self.template_path / name)
        if template is None:
            return []
        try:
            data = YAML(typ="safe").load(content) or {}
        except Exception:
            return []
        if not isinstance(data, dict):
            return []
        # A section the file has under its old name (such as `gba` for `gb` in keys.yml) is not missing.
        renamed = getattr(self.get(f"shared/{name}").schema, "renamed", {})
        present = set(data) | {new for old, new in renamed.items() if old in data}
        return [section for section in template_sections(template) if section["key"] not in present]

    @staticmethod
    def _read_text(path: Path) -> str | None:
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    # --- Checking ----------------------------------------------------------------------------

    def validate(self, file_id: str, content: str) -> list[str]:
        """
        Raises ConfigError with a readable message if the bot would not accept `content`.
        Returns warnings about settings the bot would quietly ignore (such as a misspelt name).
        """
        file = self.get(file_id)
        return self.validate_content(file.schema, content)

    @staticmethod
    def validate_content(schema: type, content: str) -> list[str]:
        from confz import DataSource
        from pydantic import ValidationError
        from ruamel.yaml import YAML, YAMLError

        if len(content.encode("utf-8")) > MAX_FILE_SIZE:
            raise ConfigError("The file is too big.")
        try:
            data = YAML(typ="safe").load(content)
        except YAMLError as error:
            raise ConfigError(f"This is not valid YAML: {error}") from error
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ConfigError("The file must contain settings (key: value), not a single value or a list.")
        try:
            schema(config_sources=[DataSource(data=data)])
        except ValidationError as error:
            lines = []
            for problem in error.errors():
                where = ".".join(str(part) for part in problem.get("loc", ())) or "(file)"
                lines.append(f"{where}: {problem.get('msg')}")
            raise ConfigError("The bot would not accept this file:\n" + "\n".join(lines)) from error
        except Exception as error:
            raise ConfigError(f"The bot would not accept this file: {error}") from error
        known = set(getattr(schema, "model_fields", {}))
        renamed = getattr(schema, "renamed", {})
        return [
            (
                f"'{key}' is the old name of '{renamed[key]}'. The bot still reads it."
                if key in renamed
                else f"'{key}' is not a setting the bot knows, so it ignores it."
            )
            for key in data
            if key not in known
        ]

    # --- Writing -----------------------------------------------------------------------------

    def write(self, file_id: str, content: str, base_sha: str) -> dict:
        file = self.get(file_id)
        if file.scope == "profile" and not file.path.parent.is_dir():
            raise ConfigError(f"The profile folder profiles/{self.profile} does not exist.", 404)
        warnings = self.validate_content(file.schema, content)
        current = self._read_text(file.path)
        if _sha(current) != base_sha:
            raise ConfigError(
                "This file was changed since you opened it (by the bot or in another tab). "
                "Reload it, then make your change again.",
                409,
            )
        backup = self._backup(file, current) if current is not None else None
        _write_atomically(file.path, content)
        return {"sha": _sha(content), "backup": backup, "warnings": warnings}

    def update_section(self, name: str, section: str, values: dict) -> dict:
        """
        Sets `values` in one section of the config file the bot uses (the profile's own, else the
        shared one), keeping the rest of the file and its comments. A missing file is started from
        the template, and a missing section is first added from the template. Checked and backed
        up like any other save.
        """
        return self.update_values(name, {f"{section}.{key}": value for key, value in values.items()})

    def update_top_level(self, name: str, values: dict) -> dict:
        """
        Like `update_section()`, for settings at the top of a file (such as `auto_catch` in
        battle.yml). A setting the file doesn't have yet is added with the template's comments.
        """
        return self.update_values(name, values)

    def update_values(self, name: str, values: dict) -> dict:
        """
        Sets settings of the config file the bot uses (the profile's own, else the shared one),
        keeping the rest of the file and its comments. Keys are paths: `auto_catch` for a setting at
        the top of the file, `http_server.enable` for one in a section. A missing file is started from
        the template; a missing setting or section is added from the template, with its comments.
        Checked and backed up like any other save.
        """
        from ruamel.yaml import YAML
        from ruamel.yaml.comments import CommentedMap

        file_id = self.in_use_id(name)
        current = self._read_text(self.get(file_id).path)
        template_text = self._read_text(self.template_path / name) or ""
        content = current if current is not None else template_text
        yaml = YAML()
        yaml.preserve_quotes = True
        # Lists indented as in the templates ("  - MissingNo").
        yaml.indent(mapping=2, sequence=4, offset=2)
        data = yaml.load(content)
        if data is None:
            data = CommentedMap()
        if not isinstance(data, dict):
            raise ConfigError(f"{name} does not contain settings that can be changed here.")
        missing = list(dict.fromkeys(path.split(".")[0] for path in values if path.split(".")[0] not in data))
        if missing:
            template = {s["key"]: s["text"] for s in template_sections(template_text)}
            for key in missing:
                if key in template:
                    content = content.rstrip("\n") + "\n\n" + template[key]
                elif any(path.startswith(f"{key}.") for path in values):
                    content = content.rstrip("\n") + f"\n\n{key}: {{}}\n"
            data = yaml.load(content) or data
        for path, value in values.items():
            *sections, key = path.split(".")
            target = data
            for section in sections:
                if target.get(section) is None:
                    target[section] = CommentedMap()
                if not isinstance(target[section], dict):
                    raise ConfigError(f"'{section}' in {name} is not a section with settings.")
                target = target[section]
            target[key] = value
        return self._write_yaml(file_id, yaml, data, current)

    def setting_values(self, name: str, keys: list[str]) -> dict:
        """
        The values the bot uses for `keys` of `name` (from the file in use, else the defaults). Keys
        are paths as in `update_values()`.
        """
        from ruamel.yaml import YAML

        file_id = self.in_use_id(name)
        file = self.get(file_id)
        content = self._read_text(file.path)
        try:
            data = YAML(typ="safe").load(content or "") or {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        defaults = file.schema()
        values = {}
        for key in keys:
            value, default = data, defaults
            for part in key.split("."):
                default = getattr(default, part, None)
                value = value.get(part, _MISSING) if isinstance(value, dict) else _MISSING
            if value is _MISSING:
                value = default.model_dump() if hasattr(default, "model_dump") else default
            values[key] = value
        return {
            "values": values,
            "id": file_id,
            "path": file.path.relative_to(self.profiles_path.parent).as_posix(),
            "exists": content is not None,
        }

    def _write_yaml(self, file_id: str, yaml, data, current: str | None) -> dict:
        import io

        file = self.get(file_id)
        output = io.StringIO()
        yaml.dump(data, output)
        result = self.write(file_id, output.getvalue(), _sha(current))
        return {"id": file_id, "path": file.path.relative_to(self.profiles_path.parent).as_posix(), **result}

    def in_use_id(self, name: str) -> str:
        """The file the bot reads for `name`: the profile's own if there is one, else the shared one."""
        return f"profile/{name}" if self.get(f"profile/{name}").path.is_file() else f"shared/{name}"

    def delete(self, file_id: str, base_sha: str) -> dict:
        """Removes a profile's own file, so the bot uses the shared one again. Kept as a backup."""
        file = self.get(file_id)
        if file.scope != "profile":
            raise ConfigError("Only a profile's own files can be removed. Shared files can only be edited.")
        current = self._read_text(file.path)
        if current is None:
            raise ConfigError("This profile has no file of its own with that name.", 404)
        if _sha(current) != base_sha:
            raise ConfigError("This file was changed since you opened it. Reload it first.", 409)
        backup = self._backup(file, current)
        file.path.unlink()
        return {"backup": backup}

    # --- Backups -----------------------------------------------------------------------------

    def _backup_prefix(self, file: ConfigFile) -> str:
        owner = "shared" if file.scope == "shared" else f"profile-{self.profile}"
        return f"{owner}__{file.name}."

    def backups(self, file: ConfigFile) -> list[dict]:
        if not self.backup_path.is_dir():
            return []
        prefix = self._backup_prefix(file)
        names = sorted((p.name for p in self.backup_path.iterdir() if p.name.startswith(prefix)), reverse=True)
        result = []
        for name in names:
            stamp = name[len(prefix) :]
            try:
                time = datetime.strptime(stamp, "%Y%m%d-%H%M%S-%f").astimezone().isoformat()
            except ValueError:
                continue
            result.append({"name": name, "time": time})
        return result

    def read_backup(self, file_id: str, backup_name: str) -> str:
        file = self.get(file_id)
        if backup_name not in {backup["name"] for backup in self.backups(file)}:
            raise ConfigError("There is no such backup.", 404)
        return (self.backup_path / backup_name).read_text(encoding="utf-8")

    def _backup(self, file: ConfigFile, content: str) -> str:
        self.backup_path.mkdir(exist_ok=True)
        name = self._backup_prefix(file) + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        _write_atomically(self.backup_path / name, content)
        for old in self.backups(file)[BACKUPS_TO_KEEP:]:
            (self.backup_path / old["name"]).unlink(missing_ok=True)
        return name


_TOP_LEVEL_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")


def template_sections(template: str) -> list[dict]:
    """
    Splits a config template into its top-level settings: each with the comment lines right
    above it, its own line and everything indented below it.
    """
    lines = template.splitlines()
    sections = []
    for index, line in enumerate(lines):
        match = _TOP_LEVEL_KEY.match(line)
        if not match:
            continue
        start = index
        while start > 0 and lines[start - 1].startswith("#"):
            start -= 1
        end = index + 1
        while end < len(lines) and (lines[end].startswith((" ", "\t")) or lines[end].strip() == ""):
            end += 1
        while end > index + 1 and lines[end - 1].strip() == "":
            end -= 1
        sections.append({"key": match.group(1), "text": "\n".join(lines[start:end]) + "\n"})
    return sections


def _write_atomically(path: Path, content: str) -> None:
    """Writes to a temporary file next to `path` and then swaps it in, so the bot never reads half a file."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# --- Run options (profile, bot mode, speed) ----------------------------------------------------


_ENV_LINE = re.compile(r'^\s*([A-Z_]+)\s*=\s*"?([^"\n]*)"?\s*$')
_MODE_NAME = re.compile(r'def name\([^)]*\)[^:]*:\s*(?:"""[^"]*"""\s*)?return "([^"]+)"', re.S)
SAFE_VALUE = re.compile(r"^[A-Za-z0-9 _.\-é]{1,64}$")
# The Gen 1 games (game codes in metadata.yml) and the files of the modes they have (see
# `get_gen1_bot_modes()` in modules/modes/gen2/__init__.py). Gen 2 games have every other mode.
GEN1_GAME_CODES = ("APS", "APA", "APE")
GOLD_SILVER_GAME_CODES = ("AAU", "AAX")
GEN1_ONLY_MODE_FILES = ("safari.py", "catch_and_check.py", "fishing_gen1.py", "mew_glitch.py")
GEN2_ONLY_MODE_FILES = ("bug_contest.py", "breeding.py", "fishing.py", "headbutt.py", "rock_smash.py")
# Modes that follow Crystal's story (see `CRYSTAL_ONLY_BOT_MODES` in `modules/modes/gen2/__init__.py`.)
CRYSTAL_ONLY_MODE_FILES = ("start_the_game.py", "money_maker.py", "celebi.py")


def active_profile(profiles_path: Path) -> str | None:
    """The profile in `profiles/_service.env` (None without one). The dashboard reads this too."""
    try:
        content = (profiles_path / RUN_OPTIONS_FILE_NAME).read_text(encoding="utf-8")
    except OSError:
        return None
    for line in content.splitlines():
        if (match := _ENV_LINE.match(line)) and match.group(1) == "POKEBOT_PROFILE":
            return match.group(2)
    return None


class RunOptions:
    """
    The options the systemd services start the bot with, kept in `profiles/_service.env`
    (read by `pokebot.service` and `pokebot-dashboard.service` through `EnvironmentFile=`).
    """

    def __init__(self, profiles_path: Path, mode_folders: list[Path], defaults: dict[str, str]):
        self.profiles_path = profiles_path
        self.path = profiles_path / RUN_OPTIONS_FILE_NAME
        self.mode_folders = mode_folders
        self.defaults = defaults

    def profiles(self) -> list[str]:
        directory = self.profiles_path
        if not directory.is_dir():
            return []
        return sorted(
            entry.name
            for entry in directory.iterdir()
            if entry.is_dir() and not entry.name.startswith(("_", ".")) and (entry / "metadata.yml").is_file()
        )

    def game_code(self, profile: str) -> str:
        """The profile's game code (such as BYT for Crystal) from its metadata.yml, or ""."""
        from ruamel.yaml import YAML

        try:
            data = YAML(typ="safe").load((self.profiles_path / profile / "metadata.yml").read_text(encoding="utf-8"))
            return str(((data or {}).get("rom") or {}).get("game_code", ""))
        except Exception:
            return ""

    def bot_modes(self, profile: str | None = None) -> list[str]:
        """
        The bot modes the profile's game has (Gen 1 has fewer, and some only exist for Crystal),
        read from the mode files instead of importing them (that would need the emulator). Without a
        profile: the Gen 2 ones.
        """
        game_code = self.game_code(profile) if profile is not None else ""
        is_gen1 = game_code in GEN1_GAME_CODES
        skipped = GEN2_ONLY_MODE_FILES if is_gen1 else GEN1_ONLY_MODE_FILES
        if is_gen1 or game_code in GOLD_SILVER_GAME_CODES:
            skipped = (*skipped, *CRYSTAL_ONLY_MODE_FILES)
        names = ["Manual"]
        for folder in self.mode_folders:
            if not folder.is_dir():
                continue
            for source in sorted(folder.glob("*.py")):
                if source.name in skipped and folder.name == "gen2":
                    continue
                with_errors_ignored = source.read_text(encoding="utf-8", errors="ignore")
                for name in _MODE_NAME.findall(with_errors_ignored):
                    if name not in names and SAFE_VALUE.match(name):
                        names.append(name)
        return names

    def read(self) -> dict:
        values = dict(self.defaults)
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if match := _ENV_LINE.match(line):
                    key, value = match.groups()
                    if key in ("POKEBOT_PROFILE", "POKEBOT_MODE", "POKEBOT_SPEED"):
                        values[key] = value
        profile = values.get("POKEBOT_PROFILE", "")
        return {
            "profile": profile,
            "mode": values.get("POKEBOT_MODE", ""),
            "speed": values.get("POKEBOT_SPEED", ""),
            "last_run": self.last_run(profile),
            "file_exists": self.path.is_file(),
            "path": self.path.relative_to(self.profiles_path.parent).as_posix(),
            "profiles": self.profiles(),
            "modes": self.bot_modes(profile if profile in self.profiles() else None),
            "speeds": EMULATION_SPEEDS,
        }

    def last_run(self, profile: str) -> dict | None:
        """The mode and speed the bot last ran with in this profile, which it resumes on a restart."""
        from modules.last_run import load_last_run

        if profile not in self.profiles():
            return None
        last_run = load_last_run(self.profiles_path / profile)
        if last_run is None:
            return None
        return {"mode": last_run.bot_mode, "speed": str(last_run.emulation_speed), "saved_at": last_run.saved_at}

    def _check(self, profile: str, mode: str, speed: str) -> None:
        if profile not in self.profiles():
            raise ConfigError(f"There is no profile called '{profile}'.")
        if mode not in self.bot_modes(profile):
            raise ConfigError(f"The game of profile '{profile}' has no bot mode called '{mode}'.")
        if speed not in EMULATION_SPEEDS:
            raise ConfigError(f"The emulation speed must be one of {', '.join(EMULATION_SPEEDS)}.")

    def _write_file(self, profile: str, mode: str, speed: str) -> None:
        content = (
            "# Written by the dashboard (Profiles page, and mode and speed on the Play page).\n"
            "# pokebot.service, pokebot-dashboard.service and pokebot-control.service read this file\n"
            "# when they start.\n"
            f'POKEBOT_PROFILE="{profile}"\n'
            f'POKEBOT_MODE="{mode}"\n'
            f'POKEBOT_SPEED="{speed}"\n'
        )
        _write_atomically(self.path, content)

    def write(self, profile: str, mode: str, speed: str) -> None:
        """Sets the profile, mode and speed the bot starts with, and the mode and speed it resumes."""
        self._check(profile, mode, speed)
        self._write_file(profile, mode, speed)
        # The bot resumes the mode and speed it last ran with (`--resume`); what is saved here
        # was chosen on purpose, so it becomes the one to resume.
        from modules.last_run import save_last_run

        if not save_last_run(self.profiles_path / profile, mode, speed):
            raise ConfigError(f"Saved, but profiles/{profile}/last_run.json could not be updated.")

    def save_mode_and_speed(self, mode: str, speed: str, profile: str | None = None) -> None:
        """
        Changes the mode and speed the bot starts (and resumes) with, for the current profile only.
        Switching profiles is only done by `switch_profile()` (Profiles page), which also restarts
        the dashboard and this helper, since they are tied to the profile they were started with.
        """
        current = self.read()["profile"]
        if profile is not None and profile != current:
            raise ConfigError("The profile can only be changed on the Profiles page (Make active).", 409)
        self.write(current, mode, speed)

    def switch_profile(self, profile: str) -> None:
        """
        Makes `profile` the one the services start with. A profile that has run before keeps the
        mode and speed it left off with (its `last_run.json`). Only a profile without one gets the
        current mode and speed, or Manual if its game doesn't have that mode.
        """
        from modules.last_run import load_last_run, save_last_run

        if profile not in self.profiles():
            raise ConfigError(f"There is no profile called '{profile}'.")
        last_run = load_last_run(self.profiles_path / profile)
        if last_run is not None:
            mode, speed = last_run.bot_mode, str(last_run.emulation_speed)
        else:
            current = self.read()
            mode, speed = current["mode"], current["speed"]
            if speed not in EMULATION_SPEEDS:
                speed = "1"
        if mode not in self.bot_modes(profile):
            mode = "Manual"
        self._write_file(profile, mode, speed)
        if last_run is None and not save_last_run(self.profiles_path / profile, mode, speed):
            raise ConfigError(f"Saved, but profiles/{profile}/last_run.json could not be written.")


# --- Services -------------------------------------------------------------------------------


class Services:
    """Starts, stops and restarts a fixed list of systemd services, and reads their status and logs."""

    def __init__(self, specs: list[str]):
        """
        :param specs: Service names, each optionally followed by the actions allowed on it, such as
                      `pokebot` (start, stop and restart) or `pokebot-dashboard:restart` (a service that
                      must not be stopped from the page it serves, or nobody could start it again.)
        """
        self.allowed: dict[str, tuple[str, ...]] = {}
        for spec in specs:
            name, _, actions = spec.partition(":")
            chosen = tuple(a for a in actions.split(",") if a) if actions else SERVICE_ACTIONS
            if not re.fullmatch(r"[A-Za-z0-9_.@-]+", name) or any(a not in SERVICE_ACTIONS for a in chosen):
                raise ValueError(f"Not a valid service: '{spec}'")
            self.allowed[name] = chosen
        self.names = list(self.allowed)
        self.systemctl = shutil.which("systemctl")
        self.journalctl = shutil.which("journalctl")

    @property
    def available(self) -> bool:
        return self.systemctl is not None and sys.platform.startswith("linux")

    def check(self, name: str) -> str:
        if name not in self.names:
            raise ConfigError(f"'{name}' is not one of the services this helper may control.", 404)
        return f"{name}.service"

    @staticmethod
    async def _run(*command: str, timeout: float = 15) -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            process.kill()
            raise ConfigError(f"'{' '.join(command[:2])}' took too long.", 504)
        return process.returncode, output.decode("utf-8", errors="replace")

    async def status(self) -> list[dict]:
        if not self.available:
            return [{"name": name, "available": False, "actions": self.allowed[name]} for name in self.names]
        result = []
        for name in self.names:
            _, output = await self._run(
                self.systemctl,
                "show",
                self.check(name),
                "--property=ActiveState,SubState,ActiveEnterTimestamp,Description,LoadState",
            )
            properties = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
            result.append(
                {
                    "name": name,
                    "actions": self.allowed[name],
                    "available": properties.get("LoadState") == "loaded",
                    "description": properties.get("Description", ""),
                    "active": properties.get("ActiveState", "unknown"),
                    "sub": properties.get("SubState", ""),
                    "since": properties.get("ActiveEnterTimestamp", ""),
                }
            )
        return result

    def check_action(self, name: str, action: str) -> str:
        unit = self.check(name)
        if action not in self.allowed[name]:
            raise ConfigError(f"The Settings page may not {action} {unit}.", 403)
        if not self.available:
            raise ConfigError("There is no systemd here, so the services cannot be controlled.", 501)
        return unit

    async def systemctl_no_block(self, action: str, *units: str) -> None:
        """`systemctl <action> --no-block <units>`: queues the jobs (in this order) and returns."""
        code, output = await self._run(self.systemctl, action, "--no-block", "--no-ask-password", *units)
        if code != 0:
            raise ConfigError(
                f"systemctl {action} {' '.join(units)} failed: {output.strip()}\n"
                "Does a polkit rule allow this user to manage these services?",
                502,
            )

    async def act(self, name: str, action: str, request: web.Request | None = None) -> bool:
        """
        Starts, stops or restarts a service. Restarting this helper or the dashboard would cut off
        the answer (and could kill systemctl itself, which runs in this helper's process group), so
        with a `request`, that only happens once the answer has been sent.

        :return: Whether the action was put off until after the answer.
        """
        unit = self.check_action(name, action)
        if request is not None and name in SELF_RESTARTING_SERVICES:
            run_after_reply(request, lambda: self.systemctl_no_block(action, unit))
            return True
        await self.systemctl_no_block(action, unit)
        return False

    async def logs(self, name: str, lines: int) -> str:
        unit = self.check(name)
        if self.journalctl is None:
            raise ConfigError("There is no journalctl here, so the logs cannot be shown.", 501)
        lines = max(10, min(lines, 1000))
        code, output = await self._run(
            self.journalctl, "--unit", unit, "--lines", str(lines), "--no-pager", "--output", "short-iso"
        )
        if code != 0:
            raise ConfigError(
                f"journalctl failed: {output.strip()}\nThe bot's user needs to be in the 'adm' or "
                "'systemd-journal' group to read the logs.",
                502,
            )
        return output


# --- HTTP API (served on a Unix socket, see control.py) ---------------------------------------


def run_after_reply(request: web.Request, action) -> None:
    """
    Runs `action` (a function returning a coroutine) once the answer to `request` has been sent,
    and REPLY_DELAY_SECONDS later, so the dashboard has passed it on before anything restarts.
    Errors can't be answered any more then, so they are only logged.
    """
    request[_AFTER_REPLY] = action


_background_tasks: set = set()


async def _send_then_run(request: web.Request, response: web.StreamResponse, action) -> None:
    await response.prepare(request)
    await response.write_eof()

    async def run():
        try:
            await action()
        except Exception as error:
            print(f"After answering {request.path}: {error}", file=sys.stderr, flush=True)

    def start():
        task = asyncio.ensure_future(run())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

    asyncio.get_running_loop().call_later(REPLY_DELAY_SECONDS, start)


def build_control_app(config_files: ConfigFiles, run_options: RunOptions, services: Services) -> web.Application:
    routes = web.RouteTableDef()

    async def json_body(request: web.Request) -> dict:
        if request.content_length is not None and request.content_length > MAX_FILE_SIZE * 2:
            raise ConfigError("The request is too big.", 413)
        try:
            body = await request.json()
        except Exception as error:
            raise ConfigError("The request must be JSON.") from error
        if not isinstance(body, dict):
            raise ConfigError("The request must be a JSON object.")
        return body

    def setting_group(request: web.Request) -> tuple[str, dict[str, str]]:
        group = SETTING_GROUPS.get(request.match_info["group"])
        if group is None:
            raise ConfigError("There are no such settings.", 404)
        return group

    def files_for(request: web.Request) -> ConfigFiles:
        """
        The config files of the profile the Settings page shows: the running one, or with
        `?profile=<name>` another one (its files only, the services aren't touched).
        """
        name = request.query.get("profile")
        if not name or name == config_files.profile:
            return config_files
        if name not in run_options.profiles():
            raise ConfigError(f"There is no profile called '{name}'.", 404)
        return config_files.for_profile(name)

    def text_field(body: dict, key: str) -> str:
        value = body.get(key)
        if not isinstance(value, str):
            raise ConfigError(f"'{key}' is missing.")
        return value

    @routes.get("/status")
    async def status(request: web.Request):
        files = files_for(request)
        return web.json_response(
            {
                "profile": files.profile,
                # The profile the bot and this helper run with (the one restarts apply to).
                "running_profile": config_files.profile,
                "files": files.overview(),
                "run_options": run_options.read(),
                "services": await services.status(),
                "systemd": services.available,
            }
        )

    @routes.get("/file")
    async def read_file(request: web.Request):
        return web.json_response(files_for(request).read(request.query.get("id", "")))

    @routes.post("/file/validate")
    async def validate_file(request: web.Request):
        body = await json_body(request)
        try:
            warnings = files_for(request).validate(text_field(body, "id"), text_field(body, "content"))
        except ConfigError as error:
            if error.status != 400:
                raise
            return web.json_response({"ok": False, "error": str(error)})
        return web.json_response({"ok": True, "warnings": warnings})

    @routes.post("/file/save")
    async def write_file(request: web.Request):
        body = await json_body(request)
        result = files_for(request).write(text_field(body, "id"), text_field(body, "content"), text_field(body, "sha"))
        return web.json_response({"ok": True, **result})

    @routes.post("/file/delete")
    async def delete_file(request: web.Request):
        body = await json_body(request)
        return web.json_response(
            {"ok": True, **files_for(request).delete(text_field(body, "id"), text_field(body, "sha"))}
        )

    @routes.get("/backup")
    async def read_backup(request: web.Request):
        content = files_for(request).read_backup(request.query.get("id", ""), request.query.get("name", ""))
        return web.json_response({"content": content})

    @routes.get("/live_view")
    async def read_live_view(request: web.Request):
        return web.json_response(files_for(request).setting_values("http.yml", ["live_view.enable", "live_view.fps"]))

    @routes.post("/live_view")
    async def write_live_view(request: web.Request):
        body = await json_body(request)
        enable, fps = body.get("enable"), body.get("fps")
        if not isinstance(enable, bool) or not isinstance(fps, (int, float)) or isinstance(fps, bool):
            raise ConfigError("'enable' must be true or false, and 'fps' a number.")
        result = files_for(request).update_section("http.yml", "live_view", {"enable": enable, "fps": fps})
        return web.json_response({"ok": True, **result})

    @routes.get("/catching")
    async def read_catching(request: web.Request):
        return web.json_response(files_for(request).setting_values("battle.yml", CATCHING_SETTINGS))

    @routes.post("/catching")
    async def write_catching(request: web.Request):
        body = await json_body(request)
        values = {key: body[key] for key in CATCHING_SETTINGS if key in body}
        if not values or any(not isinstance(value, bool) for value in values.values()):
            raise ConfigError(f"Send {' and/or '.join(CATCHING_SETTINGS)}, each true or false.")
        result = files_for(request).update_top_level("battle.yml", values)
        return web.json_response({"ok": True, **result})

    @routes.get("/settings/{group}")
    async def read_settings(request: web.Request):
        name, fields = setting_group(request)
        result = files_for(request).setting_values(name, list(fields))
        if request.match_info["group"] == "obs":
            # The password itself stays in the file; the page only learns whether it is the default.
            password = files_for(request).setting_values(name, ["obs_websocket.password"])["values"][
                "obs_websocket.password"
            ]
            result["default_password"] = password == "password"
        return web.json_response(result)

    @routes.post("/settings/{group}")
    async def write_settings(request: web.Request):
        name, fields = setting_group(request)
        body = await json_body(request)
        values = body.get("values")
        if not isinstance(values, dict) or not values:
            raise ConfigError("Send the settings to change as 'values'.")
        for key, value in values.items():
            kind = fields.get(key)
            if kind is None or kind == "read":
                raise ConfigError(f"'{key}' can't be changed here.")
            if not _value_fits(kind, value):
                raise ConfigError(f"'{key}' must be {_KIND_TEXT[kind]}.")
        result = files_for(request).update_values(name, values)
        return web.json_response({"ok": True, **result})

    @routes.post("/run_options")
    async def write_run_options(request: web.Request):
        # Only the mode and speed: the profile is switched on the Profiles page (/profiles/activate).
        body = await json_body(request)
        profile = body.get("profile")
        if profile is not None and not isinstance(profile, str):
            raise ConfigError("'profile' must be a profile name.")
        run_options.save_mode_and_speed(text_field(body, "mode"), text_field(body, "speed"), profile)
        return web.json_response({"ok": True, "run_options": run_options.read()})

    @routes.post("/service/{name}/{action}")
    async def service_action(request: web.Request):
        later = await services.act(request.match_info["name"], request.match_info["action"], request)
        return web.json_response({"ok": True, "after_reply": later})

    @routes.get("/service/{name}/logs")
    async def service_logs(request: web.Request):
        try:
            lines = int(request.query.get("lines", "200"))
        except ValueError:
            lines = 200
        return web.json_response({"log": await services.logs(request.match_info["name"], lines)})

    @web.middleware
    async def errors(request: web.Request, handler):
        try:
            response = await handler(request)
        except ConfigError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=error.status)
        action = request.get(_AFTER_REPLY)
        if action is not None:
            await _send_then_run(request, response, action)
        return response

    from modules.web.request_checks import default_host_names, host_check, is_changing_request_allowed

    @web.middleware
    async def changes_only_from_scripts(request: web.Request, handler):
        # Other web pages open in the same browser can't send JSON with a custom header without asking
        # first (CORS preflight), and this helper never says yes (see modules/web/request_checks.py).
        if not is_changing_request_allowed(request, "X-Pokebot"):
            return web.json_response(
                {
                    "ok": False,
                    "error": "Changes must be sent as JSON (Content-Type: application/json) "
                    "with an `X-Pokebot: 1` header.",
                },
                status=403,
            )
        return await handler(request)

    # Requests for other host names are refused (DNS rebinding, see modules/web/request_checks.py).
    app = web.Application(
        middlewares=[host_check(default_host_names()), changes_only_from_scripts, errors],
        client_max_size=MAX_FILE_SIZE * 2,
    )
    app.add_routes(routes)
    return app
