import sys
from pathlib import Path


def is_virtualenv() -> bool:
    """
    :return: Whether we are running in a virtualenv (True) or in the global Python environment (False)
    """
    return sys.prefix != sys.base_prefix


def is_interactive() -> bool:
    """
    :return: Whether someone can answer questions on the console: stdin is a terminal and the bot
             wasn't started with `--headless`. Under systemd, stdin is /dev/null, and `input()` would
             raise EOFError (and the service would crash and restart over and over).
             This only looks at `sys.argv`, so it works before the arguments are parsed.
    """
    if "--headless" in sys.argv[1:] or "-hl" in sys.argv[1:]:
        return False
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def get_base_path() -> Path:
    """
    :return: A `Path` object to the base directory of the bot (where `pokebot.py` is located.)
    """
    return Path(__file__).parent.parent


def get_data_path() -> Path:
    """
    :return: A `Path` object to the `data` directory. Not that in pyinstaller distributions, this
             might be in a different place, hence this separate function.
    """
    return Path(__file__).parent / "data"


def get_sprites_path() -> Path:
    """
    :return: A `Path` object to the `sprites` directory. Not that in pyinstaller distributions, this
             might be in a different place, hence this separate function.
    """
    return Path(__file__).parent / "web" / "static" / "sprites"
