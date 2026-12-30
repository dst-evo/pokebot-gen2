"""
Finds the save states the dashboard's Play page offers to load: the newest one in the profile's
`states/` directory, and the newest one the bot made for a shiny encounter.

The bot names its save states `YYYY-MM-DD_HH-MM-SS[_suffix].ss1`; for a shiny encounter the
suffix is `Shiny_<species>` (see `modules/encounter.py`). Each file is a PNG of the screen with the
emulator state in an extra chunk, so it doubles as its own preview picture.

Nothing here deletes or changes a save state.
"""

import re
from datetime import datetime
from pathlib import Path

from modules.save_state_file import has_save_in_state_file

STATE_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.ss1$")
TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})(?:-\d{4,})?(?:_(.*))?\.ss1$")
SHINY_SUFFIX = re.compile(r"^Shiny_(.+)$")
# Save states without a suffix are made when the bot stops; `BeforeLoad` by the Play page before loading one.
LABELS = {
    "CatchRecovery": "Caught Pokémon, in-game save unconfirmed",
    None: "Made when the bot stopped",
    "BeforeLoad": "Before loading a save state",
}


def states_directory(profile_path: Path) -> Path:
    return profile_path / "states"


def _sorted_states(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = [file for file in directory.glob("*.ss1") if file.is_file() and STATE_NAME.match(file.name)]
    # Newest first: by when the file was written, then by name (the names are timestamps).
    return sorted(files, key=lambda file: (file.stat().st_mtime, file.name), reverse=True)


def _shiny_species(file: Path) -> str | None:
    match = TIMESTAMP.match(file.name)
    if not match or not match.group(5):
        return None
    shiny = SHINY_SUFFIX.match(match.group(5))
    return shiny.group(1).replace("_", " ") if shiny else None


def describe_state(file: Path) -> dict:
    match = TIMESTAMP.match(file.name)
    suffix = match.group(5) if match else None
    species = _shiny_species(file)
    return {
        "name": file.name,
        "created": datetime.fromtimestamp(file.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
        "label": f"Shiny {species}" if species else LABELS.get(suffix, suffix.replace("_", " ") if suffix else None),
        "shiny_species": species,
        "size": file.stat().st_size,
        "has_save": has_save_in_state_file(file),
    }


def latest_save_states(profile_path: Path) -> dict:
    """The newest save state, and the newest one made for a shiny encounter (each None if there is none)."""
    files = _sorted_states(states_directory(profile_path))
    latest_shiny = next((file for file in files if _shiny_species(file)), None)
    return {
        "latest": describe_state(files[0]) if files else None,
        "latest_shiny": describe_state(latest_shiny) if latest_shiny else None,
    }


def find_save_state(profile_path: Path, name) -> Path | None:
    """
    The save state file called `name` in the profile's `states/` directory, or None. Only a plain
    file name is accepted, so nothing outside that directory can be reached.
    """
    if not isinstance(name, str) or not STATE_NAME.match(name) or name.startswith("."):
        return None
    directory = states_directory(profile_path)
    file = directory / name
    try:
        if file.resolve().parent != directory.resolve() or not file.is_file():
            return None
    except OSError:
        return None
    return file
