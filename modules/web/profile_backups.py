"""
Keeps the backups of a profile's config files with that profile.

The Settings page's backups of all profiles are in `profiles/_config-backups/`, named after the
profile (`profile-<name>__<file>.<time>`, see `ConfigFiles` in modules/web/control.py). So that a
new profile never gets the backups of a deleted one with the same name, they travel inside the
profile's own folder whenever it moves:

1. `pack()` moves (or copies) them into the folder,
2. the folder is renamed, in one step,
3. `unpack()` moves them back under the profile's new name.

A deleted profile keeps them inside its folder in `profiles/_trash/`. If the helper is interrupted in
between, `recover()` does what is left at its next start. No step removes or replaces a backup.
"""

import os
import re
import shutil
from datetime import datetime
from pathlib import Path

CONFIG_BACKUP_DIRECTORY_NAME = "_config-backups"
# Inside CONFIG_BACKUP_DIRECTORY_NAME: backups of profiles that were deleted before backups moved to the
# trash with them, and that fit no profile there.
ORPHANED_DIRECTORY_NAME = "_orphaned"
TRASH_NAME = re.compile(r"^(?P<name>[^/\\]+?)__(?P<stamp>\d{8}-\d{6})$")
# A profile's name may contain "__" as well, a config file's doesn't: the last "__" separates them.
_BACKUP_NAME = re.compile(r"^profile-(?P<profile>.+)__(?P<file>.+\.(?P<stamp>\d{8}-\d{6})-\d{6})$")
_STAMP_FORMAT = "%Y%m%d-%H%M%S"


class ProfileBackups:
    """The config backups of the profiles in `profiles/`, and where they go when a profile moves."""

    def __init__(self, profiles_path: Path, trash_path: Path):
        self.path = profiles_path / CONFIG_BACKUP_DIRECTORY_NAME
        self._profiles_path = profiles_path
        self._trash_path = trash_path

    def of_profile(self, name: str) -> list[Path]:
        """The backups of exactly this profile (not of `<name>__something`)."""
        return [path for path, owner in self._all() if owner == name]

    def _all(self) -> list[tuple[Path, str]]:
        if not self.path.is_dir():
            return []
        found = []
        for path in sorted(self.path.iterdir()):
            match = _BACKUP_NAME.match(path.name)
            if match and path.is_file():
                found.append((path, match["profile"]))
        return found

    def pack(self, name: str, folder: Path, copy: bool = False) -> None:
        """Moves (or copies) the backups of the profile `name` into `folder`."""
        for backup in self.of_profile(name):
            _place(backup, folder / CONFIG_BACKUP_DIRECTORY_NAME, backup.name, copy)

    def unpack(self, name: str) -> None:
        """Moves the backups inside the profile's folder to those of the other profiles, under its name."""
        packed = self._profiles_path / name / CONFIG_BACKUP_DIRECTORY_NAME
        if not packed.is_dir():
            return
        for backup in sorted(packed.iterdir()):
            match = _BACKUP_NAME.match(backup.name)
            if match:
                _place(backup, self.path, f"profile-{name}__{match['file']}")
        try:
            packed.rmdir()
        except OSError:
            # Something else is in there. It stays where it is.
            pass

    def set_orphans_aside(self, name: str) -> None:
        """
        Before a profile called `name` appears: backups under that name belong to a profile that was
        deleted when its backups still stayed behind. They go to that profile in the trash, which is
        the first one deleted after the backup was made, or else to `_config-backups/_orphaned/`.
        """
        if (self._profiles_path / name).is_dir():
            return
        orphans = self.of_profile(name)
        if not orphans:
            return
        entries = self._trash_entries(name)
        for backup in orphans:
            made = _BACKUP_NAME.match(backup.name)["stamp"]
            entry = next((path for deleted, path in entries if deleted >= made), None)
            folder = entry / CONFIG_BACKUP_DIRECTORY_NAME if entry else self.path / ORPHANED_DIRECTORY_NAME
            _place(backup, folder, backup.name)

    def _trash_entries(self, name: str) -> list[tuple[str, Path]]:
        if not self._trash_path.is_dir():
            return []
        matches = ((TRASH_NAME.match(entry.name), entry) for entry in self._trash_path.iterdir())
        return sorted((match["stamp"], entry) for match, entry in matches if match and match["name"] == name)

    def recover(self, names: list[str]) -> None:
        """Unpacks what an interrupted rename, copy, restore or deletion left in the profiles' folders."""
        for name in names:
            self.unpack(name)


def _place(source: Path, folder: Path, name: str, copy: bool = False) -> None:
    """Moves or copies a file to `folder/name`, or to a slightly later time if that one is taken."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    while target.exists():
        target = target.with_name(_one_microsecond_later(target.name))
    if copy:
        shutil.copy2(source, target)
    else:
        os.replace(source, target)


def _one_microsecond_later(name: str) -> str:
    prefix, date, seconds, microseconds = re.match(r"^(.*\.)(\d{8})-(\d{6})-(\d{6})$", name).groups()
    if int(microseconds) < 999_999:
        return f"{prefix}{date}-{seconds}-{int(microseconds) + 1:06d}"
    following = datetime.fromtimestamp(datetime.strptime(f"{date}-{seconds}", _STAMP_FORMAT).timestamp() + 1)
    return f"{prefix}{following.strftime(_STAMP_FORMAT)}-000000"
