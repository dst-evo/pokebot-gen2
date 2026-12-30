from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich.markup import escape

from modules import exceptions
from modules.config import load_config_file, save_config_file
from modules.config.schemas_v1 import ProfileMetadata, ProfileMetadataROM
from modules.console import console
from modules.roms import ROM, ROMS_DIRECTORY, list_available_roms, load_rom_data
from modules.runtime import get_base_path

PROFILES_DIRECTORY = get_base_path() / "profiles"


class ProfileRomMissing(exceptions.PrettyException):
    """The profile is fine, but the ROM that it plays is not in `roms/`."""

    message_template = "Could not find the ROM `{1}` for the profile `{0}`."
    recommendation = f"Put it into {ROMS_DIRECTORY}. Its file name does not matter."

    def __str__(self) -> str:
        return f"{self.message_template.format(*self.args)} {self.recommendation}"


@dataclass
class Profile:
    """
    Profiles are config directories that contain all data for a save game, such as saves,
    screenshots, stats, custom config, etc. -- except the ROM itself.

    The only requirements for a Profile are: There must be a subdirectory in `profiles/` with
    the name of the profile, and inside that directory there must be a file called
    `metadata.yml` that satisfies the `metadata_schema`.

    This metadata file specifies which game/ROM a save game is associated with, so we can
    load the correct ROM when selected.
    """

    rom: ROM
    path: Path
    last_played: datetime | None


def list_available_profiles() -> list[Profile]:
    """
    The profiles that can be played. One that cannot be loaded (such as one whose ROM is missing) is
    left out with a warning, so that the others can still be selected.
    """
    if not PROFILES_DIRECTORY.is_dir():
        raise RuntimeError(f"Directory {str(PROFILES_DIRECTORY)} does not exist!")

    profiles = []
    for entry in PROFILES_DIRECTORY.iterdir():
        if entry.name.startswith(("_", ".")) or not (entry / ProfileMetadata.filename).is_file():
            continue
        try:
            profiles.append(load_profile(entry))
        except Exception as error:
            # Whatever is wrong with one profile (metadata.yml may have been edited), it says nothing about the others.
            reason = str(error) or type(error).__name__
            console.print(f"[bold yellow]The profile `{escape(entry.name)}` is not available: {escape(reason)}[/]")
    return profiles


def load_profile_by_name(name: str) -> Profile:
    return load_profile(PROFILES_DIRECTORY / name)


def load_profile(path: Path) -> Profile:
    if not path.is_dir():
        raise RuntimeError("Path is not a valid profile directory.")
    metadata = load_config_file(path / ProfileMetadata.filename, ProfileMetadata, strict=True)
    current_state = path / "current_state.ss1"
    if current_state.exists():
        last_played = datetime.fromtimestamp(current_state.stat().st_mtime)
    else:
        last_played = None

    rom_file = ROMS_DIRECTORY / metadata.rom.file_name
    if rom_file.is_file():
        rom = load_rom_data(rom_file)
        if not (rom.is_gen2 or rom.is_gen1):
            raise RuntimeError("Only Pokémon Crystal, Gold, Silver, Yellow, Red and Blue are supported at the moment.")
        return Profile(rom, path, last_played)
    else:
        for rom in list_available_roms():
            if all(
                [
                    rom.game_code == metadata.rom.game_code,
                    rom.revision == metadata.rom.revision,
                    rom.language.value == metadata.rom.language,
                ]
            ):
                return Profile(rom, path, last_played)

    raise ProfileRomMissing(path.name, metadata.rom.file_name)


def profile_directory_exists(name: str) -> bool:
    return (PROFILES_DIRECTORY / name).exists()


def create_profile(name: str, rom: ROM) -> Profile:
    if name.startswith("_"):
        raise exceptions.PrettyValueError('Profile names cannot start with the underscore "_" character.')
    profile_directory = PROFILES_DIRECTORY / name
    if profile_directory.exists():
        raise RuntimeError(f'There already is a profile called "{name}", cannot create a new one with that name.')

    rom_cfg = ProfileMetadataROM(
        file_name=rom.file.name,
        game_code=rom.game_code,
        revision=rom.revision,
        language=str(rom.language),
    )
    profile_metadata = ProfileMetadata(rom=rom_cfg)
    save_config_file(profile_directory, profile_metadata, strict=False)

    return Profile(rom, profile_directory, None)
