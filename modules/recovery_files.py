"""
The two newest positions of the game that the bot could go back to after a crash, in the profile's `recovery/`
directory.

Each one ("generation") is a save state together with the battery save that belongs to it: a save state does not
contain the battery, and the Pokémon in the PC are only in the battery. `manifest.json` names the files, what must
be in them, and the encounter that was going on. It is only replaced after the files are on the disk, so whatever
happens in between, the manifest names complete files.

`current_state.ss1` stays what it was: the position when the bot was stopped, or what the user put there. A
generation remembers which one it belongs to (see `Generation.current_state`.)
"""

import hashlib
import json
import zlib
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

from modules.durable_files import write_atomically

DIRECTORY_NAME = "recovery"
MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
GENERATIONS_TO_KEEP = 2

# In the stats database's `base_data`, per profile: the last catch that has no row of its own there.
COUNTED_CATCH_KEY = "last_counted_catch:"


class RecoveryError(Exception):
    """The files can't be trusted. The message is shown to the user."""


@dataclass(frozen=True)
class OpenEncounter:
    """
    A Pokémon that must neither be lost nor be counted twice. Its stages:

    - `open`: the battle is going on. The state is from before the first ball.
    - `ended`: the battle is over and the state is from after it, but the stats may not know yet.
    - `recorded`: the stats have it. Only the save in the game may be missing (`needs_save`.)
    """

    id: str
    stage: str
    name: str = ""
    # The row in the stats database. There is none if such encounters are not logged.
    encounter_id: int | None = None
    summary_key: int | None = None
    outcome: int | None = None
    needs_save: bool = False


@dataclass(frozen=True)
class Generation:
    number: int
    captured_at: str
    profile: str
    rom: str
    state_file: str
    state_digest: str
    save_file: str
    save_digest: str
    # The digest of the `current_state.ss1` at that time. If there is another one now, somebody has replaced it.
    current_state: str | None = None
    bot_mode: str = "Manual"
    emulation_speed: float = 1
    # What a mode needs to carry on, such as the place it hunts at.
    context: dict = field(default_factory=dict)
    encounter: OpenEncounter | None = None
    last_finished_encounter: str | None = None
    # The last catch that the stats had counted at that time.
    last_counted_catch: str | None = None


@dataclass(frozen=True)
class Position:
    """A save state (as mGBA gives it) and the battery that belongs to it."""

    state: bytes
    save: bytes


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def rom_identity(rom_file: Path) -> str:
    # The same checksum as in mGBA's save states.
    return f"{zlib.crc32(rom_file.read_bytes()):08x}"


class RecoveryFiles:
    def __init__(self, profile_path: Path):
        self.directory = profile_path / DIRECTORY_NAME
        self.manifest = self.directory / MANIFEST_NAME

    def generations(self) -> list[Generation]:
        """
        :return: The generations in the manifest, newest first. Empty if there is no manifest.
        :raises RecoveryError: if the manifest is damaged.
        """
        try:
            content = json.loads(self.manifest.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise RecoveryError(f"The recovery information could not be read ({error}).") from error
        try:
            if content["version"] != MANIFEST_VERSION:
                raise RecoveryError("The recovery information was written by another version of the bot.")
            generations = [_generation_from_dict(entry) for entry in content["generations"]]
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise RecoveryError("The recovery information is damaged.") from error
        if not generations:
            raise RecoveryError("The recovery information is empty.")
        return generations

    def read(self, generation: Generation) -> Position:
        """:raises RecoveryError: if a file is missing or not what the manifest says."""
        return Position(
            state=self._read_file(generation.state_file, generation.state_digest),
            save=self._read_file(generation.save_file, generation.save_digest),
        )

    def publish(self, position: Position, older: list[Generation], **details) -> list[Generation]:
        """
        Writes a new generation and drops the oldest one.

        :param older: The generations there are, newest first.
        :param details: The remaining fields of `Generation`.
        :return: The generations there are now.
        :raises OSError: if it could not be written. What was there before is then still valid.
        """
        self.directory.mkdir(exist_ok=True)
        number = older[0].number + 1 if older else self._first_free_number()
        generation = Generation(
            number=number,
            captured_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            state_file=f"{number:08d}.state",
            state_digest=digest(position.state),
            save_file=f"{number:08d}.sav",
            save_digest=digest(position.save),
            **details,
        )
        write_atomically(self.directory / generation.state_file, zlib.compress(position.state, 1))
        write_atomically(self.directory / generation.save_file, zlib.compress(position.save, 1))
        generations = [generation, *older][:GENERATIONS_TO_KEEP]
        self.write_manifest(generations)
        self._remove_unused(generations)
        return generations

    def update_newest(self, generations: list[Generation], **changes) -> list[Generation]:
        """Changes what the manifest says about the newest generation. The files stay as they are."""
        updated = [replace(generations[0], **changes), *generations[1:]]
        self.write_manifest(updated)
        return updated

    def write_manifest(self, generations: list[Generation]) -> None:
        content = {"version": MANIFEST_VERSION, "generations": [asdict(generation) for generation in generations]}
        write_atomically(self.manifest, json.dumps(content, indent=2) + "\n")

    def keep_a_copy(self, backups_directory: Path) -> Path | None:
        """Copies everything out of reach of the clean-up. The same contents are only copied once."""
        files = [file for file in self.directory.glob("*") if file.is_file() and not file.name.startswith(".")]
        if not files:
            return None
        manifest = self.manifest.read_bytes() if self.manifest.is_file() else b""
        target = backups_directory / f"recovery_{digest(manifest)[:12]}"
        if not target.is_dir():
            target.mkdir(parents=True)
            for file in files:
                write_atomically(target / file.name, file.read_bytes())
        return target

    def _read_file(self, name: str, expected_digest: str) -> bytes:
        try:
            content = zlib.decompress((self.directory / Path(name).name).read_bytes())
        except (OSError, zlib.error) as error:
            raise RecoveryError(f"The recovery file {name} could not be read ({error}).") from error
        if digest(content) != expected_digest:
            raise RecoveryError(f"The recovery file {name} is damaged.")
        return content

    def _first_free_number(self) -> int:
        numbers = [int(file.stem) for file in self.directory.glob("*.state") if file.stem.isdigit()]
        return max(numbers, default=0) + 1

    def _remove_unused(self, generations: list[Generation]) -> None:
        used = {name for generation in generations for name in (generation.state_file, generation.save_file)}
        for file in self.directory.iterdir():
            if file.suffix in (".state", ".sav") and file.name not in used:
                try:
                    file.unlink()
                except OSError:
                    # It is tried again next time, and costs nothing but a little space until then.
                    continue


def _generation_from_dict(entry: dict) -> Generation:
    encounter = entry.get("encounter")
    known = Generation.__dataclass_fields__
    values = {key: value for key, value in entry.items() if key in known and key != "encounter"}
    if encounter is not None:
        fields = OpenEncounter.__dataclass_fields__
        encounter = OpenEncounter(**{key: value for key, value in encounter.items() if key in fields})
        if encounter.stage not in ("open", "ended", "recorded"):
            raise ValueError(encounter.stage)
    if not isinstance(values.get("number"), int) or not isinstance(values.get("context", {}), dict):
        raise ValueError("number or context")
    return Generation(**values, encounter=encounter)
