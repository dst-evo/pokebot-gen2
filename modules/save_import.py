from typing import BinaryIO

from modules.profiles import Profile, create_profile
from modules.roms import ROM
from modules.save_state_file import SaveStateError, classify_save


class MigrationError(Exception):
    pass


def migrate_save_state(file: BinaryIO, profile_name: str, selected_rom: ROM) -> Profile:
    selected_rom, state_data, savegame_data = guess_rom_from_save_state(file, selected_rom)

    profile = create_profile(profile_name, selected_rom)
    if state_data is not None:
        with open(profile.path / "current_state.ss1", "wb") as state_file:
            state_file.write(state_data)

    if savegame_data is not None:
        with open(profile.path / "current_save.sav", "wb") as save_file:
            save_file.write(savegame_data)

    file.close()

    return profile


def guess_rom_from_save_state(file: BinaryIO, selected_rom: ROM) -> tuple[ROM, bytes | None, bytes | None]:
    content = file.read()
    try:
        kind = classify_save(content, selected_rom.file, getattr(file, "name", ""))
    except SaveStateError as error:
        raise MigrationError(str(error)) from error
    if kind == "state":
        return selected_rom, content, None
    return selected_rom, None, content
