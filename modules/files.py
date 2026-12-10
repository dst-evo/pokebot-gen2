import contextlib
import json
import os
import string
from pathlib import Path
from typing import Callable, TYPE_CHECKING

from modules.context import context
from modules.pokemon import Pokemon

if TYPE_CHECKING:
    from modules.pokemon_gen1 import PokemonGen1
    from modules.pokemon_gen2 import PokemonGen2


def read_file(file: Path) -> str | None:
    """
    Simple function to read data from a file, return False if file doesn't exist
    :param file: File to read
    :return: File's contents (str) or None if any kind of error occurred
    """
    try:
        if os.path.exists(file):
            with open(file, mode="r", encoding="utf-8") as open_file:
                return open_file.read()
        else:
            return None
    except Exception:
        return None


def write_file(file: Path, value: str, mode: str = "w") -> bool:
    """
    Simple function to write data to a file, will create the file if doesn't exist.
    Writes to a temp file, then performs os.replace to prevent corruption of files (atomic operations).

    :param file: File to write to
    :param value: Value to write to file
    :param mode: Write mode
    :return: True if file was written to successfully, otherwise False (bool)
    """

    tmp_file = str(f"{file}.tmp")
    try:
        directory = os.path.dirname(tmp_file)
        if not os.path.exists(directory):
            os.makedirs(directory)
        with open(tmp_file, mode=mode, encoding="utf-8") as save_file:
            save_file.write(value)
            save_file.flush()
            os.fsync(save_file.fileno())

        os.replace(tmp_file, file)

    except Exception:
        return False

    finally:
        if os.path.exists(tmp_file):
            with contextlib.suppress(Exception):
                os.unlink(tmp_file)

    return True


def make_string_safe_for_file_name(base_string: str) -> str:
    """
    :return: The string name with any characters that might be problematic in file names replaced.
    """
    result = ""
    for i in range(len(base_string)):
        if base_string[i] in f"-_.()' {string.ascii_letters}{string.digits}":
            result += base_string[i]
        elif base_string[i] == "♂":
            result += "_m"
        elif base_string[i] == "♀":
            result += "_f"
        elif base_string[i] == "!":
            result += "em"
        elif base_string[i] == "?":
            result += "qm"
        else:
            result += "_"
    return result


def save_pk3(pokemon: Pokemon) -> None:
    """
    Takes the decrypted byte data of the Pokémon and outputs it in PKHeX-compatible .pk3 format
    in the /profiles/[PROFILE]/pokemon dir. The data is decrypted and formatted to match PKHeX's
    export standards.
    """
    pokemon_dir_path = context.profile.path / "pokemon"
    if not pokemon_dir_path.exists():
        pokemon_dir_path.mkdir()

    pk3_file = f"{pokemon.species.national_dex_number}"
    if pokemon.is_shiny:
        pk3_file = f"{pk3_file} ★"

    pk3_file = pokemon_dir_path / (
        f"{pk3_file} - {make_string_safe_for_file_name(pokemon.species_name_for_stats)} - {pokemon.nature} "
        f"[{pokemon.ivs.sum()}] - {hex(pokemon.personality_value)[2:].upper()}.pk3"
    )

    if os.path.exists(pk3_file):
        os.remove(pk3_file)

    # Open the file and write the decrypted data (export format)
    with open(pk3_file, "wb") as binary_file:
        binary_file.write(pokemon.to_pk3())


def _save_gb_pokemon_file(pokemon: "PokemonGen2", extension: str, to_bytes: Callable[[str], bytes]) -> None:
    from modules.memory import read_symbol
    from modules.game import decode_string

    pokemon_dir_path = context.profile.path / "pokemon"
    if not pokemon_dir_path.exists():
        pokemon_dir_path.mkdir()

    file_name = f"{pokemon.species_id}"
    if pokemon.is_shiny:
        file_name = f"{file_name} ★"
    dv_bytes = pokemon.data[0x15:0x17].hex().upper()
    file_path = pokemon_dir_path / (
        f"{file_name} - {make_string_safe_for_file_name(pokemon.species_name_for_stats)} "
        f"[{pokemon.dvs.sum}] - {dv_bytes}.{extension}"
    )

    # The bot only ever exports Pokémon the player has caught or received (or is about to), so
    # the player is the Original Trainer.
    original_trainer_name = decode_string(read_symbol("wPlayerName", size=11))

    with open(file_path, "wb") as binary_file:
        binary_file.write(to_bytes(original_trainer_name))


def save_pk2(pokemon: "PokemonGen2") -> None:
    """
    Saves a Gen 2 Pokémon as a PKHeX-compatible .pk2 file in the /profiles/[PROFILE]/pokemon dir.

    The file name follows the .pk3 one, with the DV sum in place of the IV sum and the two DV
    bytes in place of the personality value (Gen 2 has neither natures nor personality values):
    `155 ★ - Cyndaquil [54] - EAAA.pk2`
    """
    _save_gb_pokemon_file(pokemon, "pk2", pokemon.to_pk2)


def save_pk1(pokemon: "PokemonGen1") -> None:
    """
    Saves a Gen 1 Pokémon as a PKHeX-compatible .pk1 file in the /profiles/[PROFILE]/pokemon dir,
    named like the .pk2 files (dex number, ★ if it will be shiny in Gen 2, name, DV sum, DVs):
    `25 ★ - Pikachu [40] - AAAA.pk1`
    """
    _save_gb_pokemon_file(pokemon, "pk1", pokemon.to_pk1)


def get_rng_state_history() -> set:
    default = set()
    try:
        file = read_file(context.profile.path / "soft_reset_frames.json")
        return set(json.loads(file)) if file else default
    except SystemExit:
        raise
    except Exception:
        return default


def save_rng_state_history(data: set) -> bool:
    return bool(write_file(context.profile.path / "soft_reset_frames.json", json.dumps(list(data))))


def get_profile_flags() -> set[str]:
    """
    Profile flags are stored in `flags.txt` in the profile directory, one flag per line. Empty
    lines and lines starting with `#` are ignored, so users can edit the file (or delete it to
    reset all flags.)

    :return: Names of all flags that are set for the current profile.
    """
    file = read_file(context.profile.path / "flags.txt")
    if not file:
        return set()
    flags = set()
    for line in file.splitlines():
        line = line.strip()
        if line != "" and not line.startswith("#"):
            flags.add(line)
    return flags


def set_profile_flag(flag_name: str) -> bool:
    """
    Adds a flag to the profile's `flags.txt` (see `get_profile_flags()`), keeping any other
    content of that file intact.

    :param flag_name: Name of the flag to set.
    :return: Whether the flag is set now.
    """
    if flag_name in get_profile_flags():
        return True
    flags_file = context.profile.path / "flags.txt"
    contents = read_file(flags_file) or ""
    if contents != "" and not contents.endswith("\n"):
        contents += "\n"
    return write_file(flags_file, contents + flag_name + "\n")
