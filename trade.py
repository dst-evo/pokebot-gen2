"""Run one verified Time Capsule swap in two isolated Game Boy cores."""

import argparse
from contextlib import ExitStack
from pathlib import Path

from modules.exceptions import PrettyException
from modules.modes import BotModeError
from modules.profile_lock import lock_profile
from modules.profiles import PROFILES_DIRECTORY, load_profile
from modules.time_capsule import TradeError
from modules.time_capsule.saves import Snapshot, install


def profile_directory(name: str) -> Path:
    path = (PROFILES_DIRECTORY / name).resolve()
    if path.parent != PROFILES_DIRECTORY.resolve() or not path.is_dir() or Path(name).name != name:
        raise TradeError(f"Expected a profile name in {PROFILES_DIRECTORY}, got '{name}'.")
    return path


def execute(source: str, destination: str, offer: int, return_slot: int, apply: bool):
    paths = profile_directory(source), profile_directory(destination)
    if paths[0] == paths[1]:
        raise TradeError("Select two different profiles.")

    with ExitStack() as locks:
        for path in paths:
            locks.enter_context(lock_profile(path))
        profiles = tuple(load_profile(path) for path in paths)
        if not profiles[0].rom.is_gen1 or not profiles[1].rom.is_gen2:
            raise TradeError("Choose a Gen 1 source and a Gen 2 destination.")
        if any(profile.rom.language.value != "E" for profile in profiles):
            raise TradeError("Only English-language games are supported.")

        originals = tuple(Snapshot.read(path) for path in paths)
        saves = tuple(entry.battery for entry in originals)
        if len(saves[0]) != 32768 or len(saves[1]) not in (32768, 32816):
            raise TradeError("Expected 32 KiB saves with an optional 48-byte Gen 2 clock record.")

        from modules.time_capsule.session import trade

        results = trade(profiles, saves, (offer - 1, return_slot - 1))
        if apply:
            install(originals, results)
            print("Installed both verified saves. The next launch starts from the updated in-game saves.")
        else:
            print("Dry run complete. Both originals are unchanged. Repeat with --apply to trade.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="source", required=True, help="Gen 1 profile name")
    parser.add_argument("--to", dest="destination", required=True, help="Gen 2 profile name")
    parser.add_argument("--offer", required=True, type=int, choices=range(1, 7), help="Gen 1 party slot")
    parser.add_argument("--return-slot", required=True, type=int, choices=range(1, 7), help="Gen 2 party slot")
    parser.add_argument(
        "--apply", action="store_true", help="Install both saves after verification and archive old states"
    )
    try:
        execute(**vars(parser.parse_args()))
    except (PrettyException, BotModeError, RuntimeError, OSError, ImportError, ValueError) as error:
        parser.exit(1, f"Trade stopped. {error}\n")


if __name__ == "__main__":
    main()
