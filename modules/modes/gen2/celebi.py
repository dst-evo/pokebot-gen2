"""
Hunts a shiny Celebi in Crystal, like on a real Game Boy: with button presses, in-game saves and resets.

The mode reads the game to find out how far the GS Ball event is, and continues from there. So it can be
stopped at any time, for example while Kurt keeps the GS Ball until the next day.
"""

import json
from collections import Counter
from typing import TYPE_CHECKING, Generator

from modules.battle_state import BattleOutcome
from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.files import read_file, write_file
from modules.game import get_symbol
from modules.map_gb import get_current_map_key, get_current_position
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen2 import get_party_gen2
from ._box_names import NAME_SIZE, can_type, leave_keyboard, read_box_name, rename_boxes, switch_to_box, trim_name
from ._catch import has_ball
from ._fly import swap_with_lead
from ._gs_ball_event import (
    FOREST_IS_RESTLESS,
    GOT_BALL,
    GS_BALL,
    ILEX_FOREST,
    IN_FRONT_OF_SHRINE,
    can_cut,
    check_slowpoke_well,
    continue_gs_ball_event,
    go_to_goldenrod_center,
    has_gs_ball,
    receive_gs_ball,
)
from ._gs_ball_glitch import (
    CENTER_2F,
    COPY_BOXES,
    PROGRAM,
    check_glitch_requirements,
    go_to_pc,
    gs_ball_flag_is_set,
    has_program_names,
    release_copy,
    spearow_index,
    switch_on_gs_ball_event,
)
from ._pokecenter import backup_battery_save
from ._save import close_menus, save_game
from ._soft_reset import MAX_FRAMES_UNTIL_SAVE_IS_LOADED, ResetHunt, mash_button, soft_reset_to_overworld
from ._storage import (
    BOX_STRUCT_LENGTH,
    MONS_PER_BOX,
    IDENTITY_LENGTH,
    PARTY_SIZE,
    PARTY_STRUCT_LENGTH,
    assert_space_for_pokemon,
    get_current_box_identities,
    get_current_box_number,
    get_identities,
    get_party_count,
    get_party_identities,
)
from ._util import get_battle_mode, wait_for_battle_listener

if TYPE_CHECKING:
    from modules.roms import ROM

CELEBI = 251
NO_BALLS = "Bring Poké Balls to catch Celebi. Master Balls are not used."
SHRINE_POSITION = (ILEX_FOREST, IN_FRONT_OF_SHRINE)
# Remembers the names of the boxes, the active box and Spearow's place while the glitch changes them.
BOXES_FILE = "celebi_boxes.json"
UNSAVED_POKEMON = (
    "The trainer or a Pokémon differs from the save, so the bot did not reset. Save the game to keep your Pokémon, "
    "then start the mode again."
)


def is_supported(rom: "ROM") -> bool:
    return rom.is_crystal and rom.game_name == "Pokémon Crystal (E)" and rom.revision in (0, 1)


def check_game(rom: "ROM") -> None:
    if not is_supported(rom):
        raise BotModeError("The Celebi mode only works in the English Crystal 1.0 and 1.1.")


def _read_saved(symbol: str, size: int = 1) -> bytes:
    """:return: Part of the in-game save. The game copies `wGameData` to `sGameData` as it is."""
    offset = get_symbol(symbol)[0] - get_symbol("wGameData")[0]
    return bytes(read_symbol("sGameData", offset=offset, size=size))


def _saved_position() -> tuple[tuple[int, int], tuple[int, int]]:
    group, number, y, x = (*_read_saved("wMapGroup", 2), *_read_saved("wYCoord", 2))
    return (group, number), (x, y)


def is_saved_at_shrine() -> bool:
    """:return: Whether the in-game save is in front of the shrine with the GS Ball."""
    count = min(_read_saved("wNumKeyItems")[0], 25)
    return _saved_position() == SHRINE_POSITION and GS_BALL in _read_saved("wKeyItems", 25)[:count]


def has_unsaved_pokemon() -> bool:
    """
    :return: Whether a reset would lose a Pokémon, because the save belongs to another trainer or does not have
             everyone in the party and the active box. Moving one between party and box does not count.
    """
    if bytes(read_symbol("wPlayerID", size=2)) != _read_saved("wPlayerID", 2):
        return True
    party_size = 1 + PARTY_SIZE + 1 + PARTY_SIZE * PARTY_STRUCT_LENGTH
    box_size = 1 + MONS_PER_BOX + 1 + MONS_PER_BOX * BOX_STRUCT_LENGTH
    saved_box = f"sBox{_read_saved('wCurBox')[0] % 16 + 1}"
    saved_party = get_identities(_read_saved("wPartyCount", party_size), PARTY_SIZE, PARTY_STRUCT_LENGTH)
    saved_boxed = get_identities(bytes(read_symbol(saved_box, size=box_size)), MONS_PER_BOX, BOX_STRUCT_LENGTH)
    # Counted, so that two identical Pokémon need two in the save.
    live = Counter(get_party_identities() + get_current_box_identities())
    saved = Counter(saved_party + saved_boxed)
    return not live <= saved


def _boxes_file():
    return context.profile.path / BOXES_FILE


def is_glitch_halfway() -> bool:
    """
    :return: Whether an attempt was stopped before the boxes were tidied up. The file alone does not tell, because
             the backup may have been restored or a new game started since then.
    """
    return _boxes_file().exists() and has_program_names(_read_box_names())


def _read_box_names() -> dict[int, bytes]:
    return {box: read_box_name(box) for box in (*PROGRAM, *COPY_BOXES)}


def _write_notes(notes: dict) -> None:
    if not write_file(_boxes_file(), json.dumps(notes)):
        raise BotModeError("Could not write down the names of your PC boxes. Is the disk full?")


def _check_notes_are_not_missing() -> None:
    if not _boxes_file().exists() and has_program_names(_read_box_names()):
        raise BotModeError(
            f"Your PC boxes still have names from the PC glitch, but {BOXES_FILE} with the old names is missing. "
            f"Rename the boxes yourself and save the game, then start the mode again."
        )


def remember_boxes() -> None:
    """Keeps the boxes as they were before the glitch, also if an earlier attempt was stopped halfway."""
    if is_glitch_halfway():
        _read_notes()
        return
    _check_notes_are_not_missing()
    old_names = _read_box_names()
    for box, name in old_names.items():
        if not can_type(name):
            raise BotModeError(f"The name of box {box} can't be typed again after the glitch. Rename the box first.")
    names = {box: name.hex() for box, name in old_names.items()}
    _write_notes({"active": get_current_box_number(), "spearow": spearow_index(get_party_gen2()), "names": names})


def _check_notes(notes: dict) -> None:
    """Raises a `ValueError` unless everything that is needed to restore the boxes is there."""
    names = notes["names"]
    if set(names) != {*PROGRAM, *COPY_BOXES} or not all(can_type(name) for name in names.values()):
        raise ValueError("The names of the 14 boxes are incomplete or damaged.")
    if has_program_names(names):
        raise ValueError("These are not the old names, but those of the glitch.")
    if notes["active"] not in names or not 0 <= notes["spearow"] < PARTY_SIZE:
        raise ValueError("The active box or the place of Spearow is wrong.")
    if len(notes["original"]) not in (0, IDENTITY_LENGTH):
        raise ValueError("The identity of the copied Pokémon is damaged.")


def _read_notes() -> dict:
    content = read_file(_boxes_file())
    try:
        raw = json.loads(content or "")
        notes = {
            "active": int(raw["active"]),
            "spearow": int(raw["spearow"]),
            "names": {int(box): bytes.fromhex(name) for box, name in raw["names"].items()},
            "original": bytes.fromhex(raw.get("original", "")),
        }
        _check_notes(notes)
        return notes
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise BotModeError(
            f"{_boxes_file()} can't be read or is incomplete. It has the old names of your PC boxes. The file was kept. "
            f"Repair it, or rename the boxes yourself and save the game. Then start the mode again."
        ) from error


def remember_original(identity: bytes) -> None:
    """Notes which Pokémon is about to be copied, so that only a copy of it is ever released."""
    notes = _read_notes()
    names = {box: name.hex() for box, name in notes["names"].items()}
    _write_notes({**notes, "names": names, "original": identity.hex()})


def _needs_tidying() -> bool:
    """:return: Whether the running game or the save still has names of the glitch, and the old ones are known."""
    if not _boxes_file().exists():
        return False
    saved = _read_saved("wBoxNames", 14 * NAME_SIZE)
    saved_names = {box: trim_name(saved[(box - 1) * NAME_SIZE : box * NAME_SIZE]) for box in (*PROGRAM, *COPY_BOXES)}
    return is_glitch_halfway() or has_program_names(saved_names)


class CelebiMode(ResetHunt, BotMode):
    @staticmethod
    def name() -> str:
        return "Celebi"

    @staticmethod
    def is_selectable() -> bool:
        return is_supported(context.rom) and game_has_started()

    def __init__(self):
        super().__init__()
        # Bug Catcher Wayne can notice the player in Ilex Forest.
        self.fights_trainer_battles = True
        self._hunting = False
        self._repeat = False
        self._caught = False

    @staticmethod
    def _check_event_requirements() -> None:
        """Everything that the event and the hunt need later, so that the PC glitch is not done in vain."""
        if not can_cut():
            raise BotModeError("Bring a Pokémon that knows Cut (and the Hive Badge) to get to the shrine.")
        if not has_ball():
            raise BotModeError(NO_BALLS)
        check_slowpoke_well()

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if encounter is None or encounter.pokemon.species_id != CELEBI:
            return None
        if encounter.is_of_interest:
            return handle_encounter(encounter)
        if not self._hunting:
            raise BotModeError("This Celebi is not from the reset hunt. Finish the battle in Manual.")
        # The listener logs the encounter, then the mode resets the game. Without an outcome, the next Celebi
        # with the same DVs would count as the same encounter.
        encounter.battle_outcome = BattleOutcome.Forfeited
        self._repeat = True
        return BattleAction.CustomAction

    def on_battle_ended(self, outcome: BattleOutcome) -> None:
        self._caught = self._hunting and outcome is BattleOutcome.Caught

    @staticmethod
    def _go_back_to_save() -> Generator:
        """An attempt was stopped halfway, maybe in a menu. Every step of it starts from an in-game save."""
        if has_unsaved_pokemon():
            raise BotModeError(UNSAVED_POKEMON)
        yield from soft_reset_to_overworld()

    def _switch_event_on(self) -> Generator:
        if get_current_map_key() == CENTER_2F and is_glitch_halfway():
            # First, because somebody can still be deposited.
            yield from self._go_back_to_save()
        self._check_event_requirements()
        check_glitch_requirements()
        if get_current_map_key() != CENTER_2F:
            yield from go_to_goldenrod_center()
        yield from go_to_pc()
        if not (yield from save_game()):
            raise BotModeError("Could not save the game before the PC glitch.")
        backup_battery_save("celebi-glitch")
        console.print("[cyan]Saved and backed up. Switching on the GS Ball event at the PC now.[/]")
        remember_boxes()
        yield from switch_on_gs_ball_event(remember_original)

    @staticmethod
    def _tidy_up_boxes() -> Generator:
        _check_notes_are_not_missing()
        if not _needs_tidying():
            # Nothing is left to restore, so the notes are from an older game or backup.
            _boxes_file().unlink(missing_ok=True)
            return
        notes = _read_notes()
        active, old_index, names = notes["active"], notes["spearow"], notes["names"]
        yield from go_to_pc()
        yield from release_copy(notes["original"])
        yield from switch_to_box(active)
        if spearow_index(get_party_gen2()) == 0 and old_index < get_party_count():
            yield from swap_with_lead(old_index)
        # The names come last, because they show whether this is still to be done.
        yield from rename_boxes(names)
        if not (yield from save_game()):
            raise BotModeError("Could not save the game after renaming the PC boxes back.")
        _boxes_file().unlink()

    def _hunt(self) -> Generator:
        if not has_ball():
            raise BotModeError(NO_BALLS)
        # The way from the shrine to a PC is blocked during the event.
        assert_space_for_pokemon()
        self._hunting = True
        attempts = 0
        while True:
            self._repeat = False
            yield from self.load_reset_target()
            if get_current_position() != SHRINE_POSITION or not has_gs_ball():
                raise BotModeError("The save is not in front of the shrine with the GS Ball. Check it in Manual.")
            attempts += 1
            context.message = f"Celebi: attempt {attempts} since the start."
            yield from self._wait_for_result()
            if self._caught:
                context.set_manual_mode(notify=False)
                return
            context.message = f"Celebi: attempt {attempts} was not shiny, resetting."

    def _wait_for_result(self) -> Generator:
        """Inserts the GS Ball. Returns once a Celebi was not shiny or has been caught."""
        for frame in range(1, MAX_FRAMES_UNTIL_SAVE_IS_LOADED):
            if get_battle_mode() != 0:
                break
            # YES is selected when the shrine asks for the GS Ball.
            mash_button("A", frame)
            yield
        else:
            raise BotModeError("Celebi did not appear at the shrine. Check the game in Manual.")
        context.emulator.reset_held_buttons()
        yield from wait_for_battle_listener(lambda: self._repeat or self._caught)

    def _finish_current_battle(self) -> Generator:
        """The bot was restarted during a battle. The battle listener picks it up again."""
        self._hunting = is_saved_at_shrine()
        yield from wait_for_battle_listener(lambda: self._repeat or get_battle_mode() == 0)
        self._hunting = False

    def _can_start_with_reset(self) -> bool:
        """:return: Whether the hunt is on already, so that a reset loses nothing and leads back to the shrine."""
        if not is_saved_at_shrine():
            return False
        if self._repeat or (get_current_position() == SHRINE_POSITION and has_gs_ball()):
            return True
        # The shrine has taken the GS Ball, and only the save still has it.
        used_up = get_event_flag(GOT_BALL) and not get_event_flag(FOREST_IS_RESTLESS) and not has_gs_ball()
        return used_up and get_current_map_key() == ILEX_FOREST

    def run(self) -> Generator:
        check_game(context.rom)
        if not game_has_started():
            # Stopped on the way back to the save.
            yield from soft_reset_to_overworld()
        if get_battle_mode() != 0:
            yield from self._finish_current_battle()
        if self._caught:
            context.set_manual_mode(notify=False)
            return
        if self._can_start_with_reset():
            if has_unsaved_pokemon():
                raise BotModeError(UNSAVED_POKEMON)
            yield from self._hunt()
            return
        yield from leave_keyboard()
        yield from close_menus()
        assert_space_for_pokemon()
        if not get_event_flag(GOT_BALL) and not gs_ball_flag_is_set():
            yield from self._switch_event_on()
        if not get_event_flag(GOT_BALL):
            yield from receive_gs_ball()
        # Only now, because the text of that scene is what makes it safe to list the copy in the PC.
        yield from self._tidy_up_boxes()
        while not (yield from continue_gs_ball_event()):
            pass
        yield from self._hunt()
