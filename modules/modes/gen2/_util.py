"""
Shared helpers for Gen 2 (Crystal) bot modes.

Gen 2 has no task system or `gMain.callback2`, so these helpers read WRAM variables and
the background tilemap (`wTilemap`, the 20x18 tile buffer the game draws text into) instead.
"""

from typing import Generator, Literal

from modules.context import context
from modules.game import encode_string
from modules.memory import read_symbol

SCREEN_WIDTH_TILES = 20
SCREEN_HEIGHT_TILES = 18

# Tile codes from pret/pokecrystal's `charmap.asm`
TILE_CURSOR = 0xED  # "▶"
TILE_TEXT_PROMPT = 0xEE  # "▼"
TEXT_FIGHT = bytes([0x85, 0x88, 0x86, 0x87, 0x93])  # "FIGHT"
TEXT_PKMN = bytes([0xE1, 0xE2])  # "<PK><MN>"
TEXT_PACK = bytes([0x8F, 0x80, 0x82, 0x8A])  # "PACK"
TEXT_RUN = bytes([0x91, 0x94, 0x8D])  # "RUN"

# Collision types on which walking can trigger a wild encounter (`CheckGrassCollision` in
# pokecrystal's `engine/overworld/tile_events.asm`), from `constants/collision_constants.asm`.
GRASS_COLLISIONS = {0x08, 0x14, 0x18, 0x28, 0x48, 0x49, 0x4A, 0x4B, 0x4C}
# Ice tiles never trigger encounters, even in caves (`CheckIceTile`)
ICE_COLLISIONS = {0x23, 0x2B}
WATER_COLLISIONS = {0x29}
# wEnvironment values (`constants/map_data_constants.asm`) in which every walkable tile can
# have encounters.
ENVIRONMENT_CAVE = 4
ENVIRONMENT_DUNGEON = 7

BattleMenuOption = Literal["FIGHT", "PKMN", "PACK", "RUN"]


def get_tilemap() -> list[bytes]:
    """
    :return: The 20x18 background tilemap (one bytes object per row) as the game last drew it.
    """
    data = read_symbol("wTilemap", size=SCREEN_WIDTH_TILES * SCREEN_HEIGHT_TILES)
    return [data[row * SCREEN_WIDTH_TILES : (row + 1) * SCREEN_WIDTH_TILES] for row in range(SCREEN_HEIGHT_TILES)]


def screen_contains_text(text: str, from_row: int = 0) -> bool:
    """
    :param text: Text to look for (must fit into a single line.)
    :param from_row: Only search from this tile row downwards (the text box is in rows 12-17.)
    :return: Whether that text is currently displayed in the background tilemap.
    """
    encoded = encode_string(text).rstrip(b"\x50")
    return any(encoded in row for row in get_tilemap()[from_row:])


def is_text_prompt_visible() -> bool:
    """
    :return: Whether a text box is waiting for a button press (the blinking ▼ in its corner.)
    """
    return get_tilemap()[16][18] == TILE_TEXT_PROMPT


def get_battle_menu_cursor() -> BattleMenuOption | None:
    """
    Checks whether the main battle menu (FIGHT / PKMN / PACK / RUN) is currently on screen
    and which option the cursor is next to.

    :return: The currently selected option, or `None` if the battle menu is not visible.
    """
    tilemap = get_tilemap()
    labels: dict[BattleMenuOption, bytes] = {"FIGHT": TEXT_FIGHT, "PKMN": TEXT_PKMN, "PACK": TEXT_PACK, "RUN": TEXT_RUN}
    positions: dict[BattleMenuOption, tuple[int, int]] = {}
    for row_index in range(SCREEN_HEIGHT_TILES // 2, SCREEN_HEIGHT_TILES):
        row = tilemap[row_index]
        for option, text in labels.items():
            column = row.find(text)
            if column != -1 and option not in positions:
                positions[option] = (column, row_index)

    if "FIGHT" not in positions or "RUN" not in positions:
        return None

    for option, (column, row_index) in positions.items():
        if column > 0 and tilemap[row_index][column - 1] == TILE_CURSOR:
            return option
    return None


def get_battle_mode() -> int:
    """:return: 0 = not in battle, 1 = wild battle, 2 = trainer battle"""
    return read_symbol("wBattleMode", size=1)[0]


def is_script_running() -> bool:
    return read_symbol("wScriptRunning", size=1)[0] != 0


def get_player_coordinates() -> tuple[int, int, int, int]:
    """:return: (map group, map number, x, y)"""
    return (
        read_symbol("wMapGroup", size=1)[0],
        read_symbol("wMapNumber", size=1)[0],
        read_symbol("wXCoord", size=1)[0],
        read_symbol("wYCoord", size=1)[0],
    )


def player_is_standing_still() -> bool:
    # wWalkingDirection is STANDING (-1) while the player is not taking a step.
    return read_symbol("wWalkingDirection", size=1)[0] == 0xFF


def tile_can_have_encounters(collision: int) -> bool:
    environment = read_symbol("wEnvironment", size=1)[0]
    if collision in ICE_COLLISIONS:
        return False
    if environment in (ENVIRONMENT_CAVE, ENVIRONMENT_DUNGEON):
        # In caves, every tile the player can walk on has encounters. Walls are filtered out
        # here, anything else that turns out to be blocked is caught when trying to walk.
        return collision not in (0x07, 0x0F) and collision not in WATER_COLLISIONS
    return collision in GRASS_COLLISIONS


def get_surrounding_collisions() -> dict[Literal["Down", "Up", "Left", "Right", "Current"], int]:
    down, up, left, right = read_symbol("wTileDown", size=4)
    return {
        "Current": read_symbol("wPlayerTileCollision", size=1)[0],
        "Down": down,
        "Up": up,
        "Left": left,
        "Right": right,
    }


def wait_frames(frames: int) -> Generator:
    for _ in range(frames):
        yield


def press_and_wait(button: str, frames: int = 2) -> Generator:
    context.emulator.press_button(button)
    yield
    yield from wait_frames(frames)
