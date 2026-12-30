"""
Shared helpers for Game Boy (Gen 1 Yellow and Gen 2 Crystal) bot modes.

Gen 1/2 have no task system or `gMain.callback2`, so these helpers read WRAM variables and
the background tilemap (`wTilemap`/`wTileMap`, the 20x18 tile buffer the game draws text into)
instead. Where Gen 1 differs, the helpers check `context.rom.is_gen1`.
"""

from typing import Callable, Generator, Literal

from modules.context import context
from modules.game import encode_string
from modules.memory import GameState, game_has_started, get_game_state, get_gb_battle_mode, read_symbol
from modules.modes._interface import BotModeError
from ._progress import Deadline, look_at_screen, wait_until, with_deadline

SCREEN_WIDTH_TILES = 20
SCREEN_HEIGHT_TILES = 18

# Tile codes from pret/pokecrystal's `charmap.asm`
TILE_CURSOR = 0xED  # "▶"
TILE_TEXT_PROMPT = 0xEE  # "▼"
TEXT_PARKBALL = b"\x8f\x80\x91\x8a\x81\x80\x8b\x8b"
TEXT_BALL = b"\x81\x80\x8b\x8b"
TEXT_BAIT = b"\x81\x80\x88\x93"
TEXT_THROW = b"\x93\x87\x91\x8e\x96"  # THROW ROCK
TEXT_FIGHT = bytes([0x85, 0x88, 0x86, 0x87, 0x93])  # "FIGHT"
TEXT_PKMN = bytes([0xE1, 0xE2])  # "<PK><MN>"
TEXT_PACK = bytes([0x8F, 0x80, 0x82, 0x8A])  # "PACK"
TEXT_ITEM = bytes([0x88, 0x93, 0x84, 0x8C])  # "ITEM" (Gen 1's name for the PACK option)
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

BattleMenuOption = Literal["FIGHT", "PKMN", "PACK", "RUN", "BALL", "BAIT", "ROCK", "PARKBALL"]


def assert_game_has_started(mode_name: str) -> None:
    """
    Modes that start from the overworld can't do anything on the title screen or main menu (for
    example when the bot was started with `--bot-mode` from a state saved there.) Without this, they
    would complain about an empty party or a missing move, because party RAM is still empty.
    """
    if not game_has_started():
        raise BotModeError(
            f"No save is loaded yet (the game is on the title screen or main menu). Continue your game, "
            f"then start {mode_name} again."
        )


def get_tilemap() -> list[bytes]:
    """
    :return: The 20x18 background tilemap (one bytes object per row) as the game last drew it.
    """
    # Symbol names are case-insensitive, so this is Crystal's `wTilemap` and Gen 1's `wTileMap`.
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
    labels: dict[BattleMenuOption, bytes] = {
        "FIGHT": TEXT_FIGHT,
        "PKMN": TEXT_PKMN,
        "PACK": TEXT_ITEM if context.rom.is_gen1 else TEXT_PACK,
        "RUN": TEXT_RUN,
    }
    if context.rom.is_gen1 and TEXT_BAIT in tilemap[14]:
        labels = {
            "BALL": TEXT_BALL,
            "BAIT": TEXT_BAIT,
            "ROCK": TEXT_THROW,
            "RUN": TEXT_RUN,
        }
    elif not context.rom.is_gen1 and TEXT_PARKBALL in tilemap[16]:
        del labels["PACK"]
        labels["PARKBALL"] = TEXT_PARKBALL
    positions: dict[BattleMenuOption, tuple[int, int]] = {}
    for row_index in range(SCREEN_HEIGHT_TILES // 2, SCREEN_HEIGHT_TILES):
        row = tilemap[row_index]
        for option, text in labels.items():
            column = row.find(text)
            if column != -1 and option not in positions:
                positions[option] = (column, row_index)

    if "RUN" not in positions or ("FIGHT" not in positions and not labels.keys() <= positions.keys()):
        return None

    for option, (column, row_index) in positions.items():
        if column > 0 and tilemap[row_index][column - 1] == TILE_CURSOR:
            return option
    return None


def get_battle_mode() -> int:
    """:return: 0 = not in battle, 1 = wild battle, 2 = trainer battle"""
    return get_gb_battle_mode()


def is_script_running() -> bool:
    if context.rom.is_gen1:
        # Gen 1 has no script engine flag. Map scripts and scripted movement make the game ignore
        # the joypad, and text boxes (which do not always do that) are drawn into the tile map.
        return read_symbol("wJoyIgnore", size=1)[0] != 0 or is_gen1_text_box_visible() or is_gen1_font_visible()
    # `wScriptMode` is SCRIPT_OFF (0) only while no script runs. `wScriptRunning` alone is not
    # enough: it stays 0 during a phone call in Crystal (see `is_phone_call_active()`.)
    return read_symbol("wScriptRunning", size=1)[0] != 0 or read_symbol("wScriptMode", size=1)[0] != 0


def is_phone_call_active() -> bool:
    """
    :return: Whether a phone call is going on in Crystal. Calls are started from `CheckPhoneCall`
             without going through `PlayerEvents`, so they run with `wScriptRunning` at 0 while
             `wScriptMode` is set. Scripts the player starts (fishing, headbutting, talking to
             someone) set both.
    """
    if context.rom.is_gen1:
        return False
    return read_symbol("wScriptRunning", size=1)[0] == 0 and read_symbol("wScriptMode", size=1)[0] != 0


# Gen 1 text box border tiles (pokeyellow's `charmap.asm`): ┌ ┐ └ ┘
GEN1_TEXT_BOX_CORNERS = (0x79, 0x7B, 0x7D, 0x7E)


def is_gen1_font_visible() -> bool:
    """
    :return: Whether any text or menu is on screen in Gen 1. Gen 1 loads the font into tiles
             $80 and above, which overworld maps never use (their tilesets have at most $60
             tiles), so this also catches menus outside the standard text box, such as the PC's.
    """
    return any(tile >= 0x80 for row in get_tilemap() for tile in row)


def is_gen1_text_box_visible() -> bool:  # also matches the Gen 2 text box, which uses the same tiles
    """
    :return: Whether the standard text box (rows 12-17) is on screen. Overworld map tiles never
             use the font's box-drawing tiles, so its corners are enough to tell.
    """
    tilemap = get_tilemap()
    top_left, top_right, bottom_left, bottom_right = GEN1_TEXT_BOX_CORNERS
    return (
        tilemap[12][0] == top_left
        and tilemap[12][19] == top_right
        and tilemap[17][0] == bottom_left
        and tilemap[17][19] == bottom_right
    )


def get_player_coordinates() -> tuple[int, int, int, int]:
    """:return: (map group, map number, x, y). Gen 1 has no map groups, so the group is 0 there."""
    if context.rom.is_gen1:
        return (
            0,
            read_symbol("wCurMap", size=1)[0],
            read_symbol("wXCoord", size=1)[0],
            read_symbol("wYCoord", size=1)[0],
        )
    return (
        read_symbol("wMapGroup", size=1)[0],
        read_symbol("wMapNumber", size=1)[0],
        read_symbol("wXCoord", size=1)[0],
        read_symbol("wYCoord", size=1)[0],
    )


def player_is_standing_still() -> bool:
    if context.rom.is_gen1:
        # wWalkCounter counts down the 8 frames of a step.
        return read_symbol("wWalkCounter", size=1)[0] == 0
    # wWalkingDirection is STANDING (-1) while the player is not taking a step.
    return read_symbol("wWalkingDirection", size=1)[0] == 0xFF


# Gen 1 (pokeyellow's `TryDoWildEncounter`): encounters happen on the tileset's grass tile, on
# water (tile $14 in every tileset that has water), and anywhere on indoor maps that have wild
# Pokémon, except in the forest tileset (Viridian Forest, Safari Zone.)
GEN1_WATER_TILE = 0x14
GEN1_FIRST_INDOOR_MAP = 0x25
GEN1_TILESET_FOREST = 3


def tile_can_have_encounters(collision: int) -> bool:
    """
    :param collision: The collision type (Gen 2) or tile ID (Gen 1) from `get_surrounding_collisions()`.
    """
    if context.rom.is_gen1:
        grass_rate = read_symbol("wGrassRate", size=1)[0]
        if collision == read_symbol("wGrassTile", size=1)[0] and grass_rate > 0:
            return True
        if collision == GEN1_WATER_TILE:
            return read_symbol("wWaterRate", size=1)[0] > 0
        return (
            read_symbol("wCurMap", size=1)[0] >= GEN1_FIRST_INDOOR_MAP
            and read_symbol("wCurMapTileset", size=1)[0] != GEN1_TILESET_FOREST
            and grass_rate > 0
        )

    environment = read_symbol("wEnvironment", size=1)[0]
    if collision in ICE_COLLISIONS:
        return False
    if environment in (ENVIRONMENT_CAVE, ENVIRONMENT_DUNGEON):
        # In caves, every tile the player can walk on has encounters. Walls are filtered out
        # here, anything else that turns out to be blocked is caught when trying to walk.
        return collision not in (0x07, 0x0F) and collision not in WATER_COLLISIONS
    return collision in GRASS_COLLISIONS


def get_surrounding_collisions() -> dict[Literal["Down", "Up", "Left", "Right", "Current"], int]:
    """
    :return: Collision types (Gen 2) or tile IDs (Gen 1) of the player's tile and its neighbours.
    """
    if context.rom.is_gen1:
        # Gen 1 checks the bottom-left tile of the 16x16 block half the player stands on, which is
        # at (8, 9) on screen. Neighbouring steps are 2 tiles away.
        tilemap = get_tilemap()
        return {
            "Current": tilemap[9][8],
            "Down": tilemap[11][8],
            "Up": tilemap[7][8],
            "Left": tilemap[9][6],
            "Right": tilemap[9][10],
        }

    down, up, left, right = read_symbol("wTileDown", size=4)
    return {
        "Current": read_symbol("wPlayerTileCollision", size=1)[0],
        "Down": down,
        "Up": up,
        "Left": left,
        "Right": right,
    }


# `wSpritePlayerStateData1FacingDirection` values (SPRITE_FACING_* in pokeyellow)
GEN1_FACING_DIRECTIONS = {0x00: "Down", 0x04: "Up", 0x08: "Left", 0x0C: "Right"}


def get_gen1_facing_direction() -> str:
    return GEN1_FACING_DIRECTIONS.get(read_symbol("wSpritePlayerStateData1FacingDirection", size=1)[0], "Down")


def turn_gen1_player(direction: str) -> Generator:
    """
    Turns the player to face a direction. This is meant for facing an NPC or object right next to
    the player, which blocks the way, so the player turns without taking a step.
    """
    for _ in range(30):
        if get_gen1_facing_direction() == direction:
            break
        context.emulator.hold_button(direction)
        yield
    context.emulator.reset_held_buttons()
    yield from wait_frames(5)


def wait_frames(frames: int) -> Generator:
    for _ in range(frames):
        yield


def press_and_wait(button: str, frames: int = 2) -> Generator:
    context.emulator.press_button(button)
    yield
    yield from wait_frames(frames)


def tap_and_wait(button: str, frames: int = 2, hold_frames: int = 4) -> Generator:
    """
    Holds a button for a few frames. Some menus (e.g. Crystal's PC box list) do not read the
    joypad on every frame, so a press that lasts a single frame can go unnoticed there.
    """
    context.emulator.hold_button(button)
    yield from wait_frames(hold_frames)
    context.emulator.reset_held_buttons()
    yield from wait_frames(frames)


def wait_until_overworld_control() -> Generator:
    """
    Waits until the player is in control in the overworld (no battle, no script), as the hunting
    modes do between steps, casts or headbutts. Unlike `_navigation.wait_until_player_can_move()`,
    this does not wait for the player to stand still, so Spin keeps walking without a break.

    Texts that come up outside a battle in the meantime (a phone call in Crystal, a Pokémon fainting
    from poison) are confirmed with B, which never accepts a YES/NO question. Battles are left to
    the battle listener.
    """
    yield from with_deadline(
        _wait_until_overworld_control(), Deadline("waiting for the player to be in control again", look_at_screen)
    )


def wait_for_battle_listener(has_seen_battle: Callable[[], bool]) -> Generator:
    """Waits until the battle listener has looked at the opponent, which takes until the intro text is there."""
    yield from wait_until(has_seen_battle, "waiting for the wild Pokémon to show up")


def _wait_until_overworld_control() -> Generator:
    script_frames = 0
    while get_game_state() != GameState.OVERWORLD or get_battle_mode() != 0 or is_script_running():
        context.emulator.reset_held_buttons()
        if get_battle_mode() == 0 and is_script_running():
            script_frames += 1
            # The "▼" shows that a text waits for a button. Some texts wait without it (a phone
            # call's lines never show it), so B is also pressed while a text box is open, and now
            # and then when nothing moves on (a script can wait for a button without any text.)
            text_waits = is_text_prompt_visible() or is_gen1_text_box_visible()
            if (script_frames % 10 == 9 and text_waits) or script_frames % 120 == 119:
                context.emulator.press_button("B")
        else:
            script_frames = 0
        yield
