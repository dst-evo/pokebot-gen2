"""Who the opponent in a trainer battle is, for the fight log (`modules/stats_trainer_log.py`)."""

from datetime import datetime, timezone
from typing import Callable, TypeVar

from modules.battle_state import BattleOutcome
from modules.console import console
from modules.context import context
from modules.game import decode_string, get_symbol
from modules.memory import get_event_flag, read_symbol
from modules.stats_trainer_log import TrainerFight

T = TypeVar("T")

UNKNOWN_TRAINER = "Unknown trainer"
# Gen 1 keeps money as three BCD bytes (two digits each), Gen 2 as one big-endian number.
_MONEY_SIZE = 3
_NAME_LENGTH = 13
_STRING_END = 0x50
_TRAINER_DATA_END = 0xFF
# `RIVAL1` and `RIVAL2` in pokecrystal's `constants/trainer_constants.asm`: called what the player chose.
_RIVAL_CLASSES = (9, 42)


def read_money() -> int:
    if context.rom.is_gen1:
        return int(read_symbol("wPlayerMoney", size=_MONEY_SIZE).hex())
    return int.from_bytes(read_symbol("wMoney", size=_MONEY_SIZE), "big")


def _title(name: str) -> str:
    """'BUG CATCHER' becomes 'Bug Catcher'."""
    return " ".join(word.capitalize() for word in name.split())


def find_trainer_name(group: bytes, trainer_id: int) -> bytes:
    """
    :param group: The ROM's data for all trainers of a class. Each one starts with their name, and ends with $FF.
    :param trainer_id: The trainer's number within the class, counting from 1.
    """
    start = 0
    for _ in range(trainer_id - 1):
        start = group.index(_TRAINER_DATA_END, start) + 1
    return group[start : group.index(_STRING_END, start)]


def _read_gen2_personal_name(trainer_class: int, trainer_id: int) -> str:
    """The same look-up as `GetTrainerName` in pokecrystal's `engine/battle/read_trainer_party.asm`."""
    groups, _ = get_symbol("TrainerGroups")
    pointer = int.from_bytes(context.emulator.read_bytes(groups + (trainer_class - 1) * 2, 2), "little")
    bank = groups & 0xFF0000
    # Up to the end of the ROM bank, as the data has no length.
    group = context.emulator.read_bytes(bank | pointer, 0x8000 - pointer)
    return decode_string(find_trainer_name(bytes(group), trainer_id))


def _attempt(read: Callable[[], T], fallback: T, what: str) -> T:
    """
    The log is optional, so nothing it needs to know may get in the way of the battle.

    :return: What `read` returns, or `fallback` if that fails.
    """
    try:
        return read()
    except Exception as error:
        console.print(f"[yellow]Fight log: could not read {what} ({error!r}).[/]")
        return fallback


def read_opponent_name() -> str:
    """:return: 'Bug Catcher Wade', or only 'Bug Catcher' in Gen 1, where trainers have no names."""
    if context.rom.is_gen1:
        return _title(decode_string(read_symbol("wTrainerName", size=_NAME_LENGTH))) or UNKNOWN_TRAINER
    trainer_class = read_symbol("wOtherTrainerClass", size=1)[0]
    if trainer_class in _RIVAL_CLASSES:
        return f"Rival {decode_string(read_symbol('wRivalName', size=_NAME_LENGTH))}"
    trainer_id = read_symbol("wOtherTrainerID", size=1)[0]
    class_name = decode_string(read_symbol("wOTClassName", size=_NAME_LENGTH)) or f"Trainer class {trainer_class}"
    personal_name = _attempt(
        lambda: _read_gen2_personal_name(trainer_class, trainer_id), f"#{trainer_id}", "the trainer's name"
    )
    return _title(f"{class_name} {personal_name}")


def _read_map_name() -> str:
    if context.rom.is_gen1:
        from modules.map_gen1 import get_current_map
    else:
        from modules.map_gen2 import get_current_map

    return get_current_map().name


def describe_trainer_fight(may_be_undone: bool = False) -> TrainerFight | None:
    """
    Call this once the battle has started, before the player gets any prize money.

    :param may_be_undone: See `TrainerFight.may_be_undone`.
    :return: `None` if the fight cannot be logged at all.
    """
    return _attempt(
        lambda: TrainerFight(
            trainer=_attempt(read_opponent_name, UNKNOWN_TRAINER, "who the trainer is"),
            map=_attempt(_read_map_name, "", "the map"),
            bot_mode=context.bot_mode,
            money_before=_attempt(read_money, None, "the money"),
            round=context.stats.trainer_log.current_round,
            start_time=datetime.now(timezone.utc),
            may_be_undone=may_be_undone,
        ),
        None,
        "the battle",
    )


def log_trainer_fight(fight: TrainerFight | None, outcome: BattleOutcome) -> None:
    """:param fight: What `describe_trainer_fight()` returned when the battle started."""
    if fight is None:
        return
    money_after = _attempt(read_money, None, "the money")
    _attempt(lambda: context.stats.trainer_log.log_fight(fight, outcome, money_after), None, "the result")


def settle_attempt_fights() -> None:
    """
    Decides about the battles of the last Mew Glitch attempt once a Pokémon has been caught. If the player has reset
    the game by hand in the meantime, the attempt is undone and the catch has nothing to do with it.
    """

    def settle() -> None:
        if not context.rom.is_gen1:
            return
        from .mew_glitch import YOUNGSTER

        # Every attempt beats him, and the save from before it does not have this flag.
        if get_event_flag(YOUNGSTER):
            context.stats.trainer_log.keep_attempt_fights()
        else:
            context.stats.trainer_log.drop_attempt_fights()

    _attempt(settle, None, "whether the Mew Glitch attempt counts")
