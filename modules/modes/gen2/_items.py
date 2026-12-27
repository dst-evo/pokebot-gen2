"""Restorative items shared by trainer battles and overworld party care."""

from typing import Generator

from modules.context import context
from modules.modes._interface import BotModeError
from ._battle import _get_party_nicknames
from ._catch import _read_item_list, select_pack_item
from ._menus import find_text_on_screen, move_cursor_to_row
from ._navigation import wait_until_player_can_move
from ._party import PartyMon
from ._save import close_menus
from ._util import get_battle_mode, press_and_wait, tap_and_wait, wait_frames

# Gen 2 item numbers. The corresponding Gen 1 items have different offsets.
ANTIDOTE = 9
PSNCUREBERRY = 74
FULL_RESTORE, MAX_POTION, HYPER_POTION, SUPER_POTION, POTION = range(14, 19)
FULL_HEAL, REVIVE, MAX_REVIVE = range(38, 41)
HP_ITEMS = {POTION: 20, SUPER_POTION: 50, 46: 50, 47: 60, 48: 80, HYPER_POTION: 200, MAX_POTION: 999, FULL_RESTORE: 999}


def _bag() -> list[tuple[int, int]]:
    if context.rom.is_gen1:
        return _read_item_list("wNumBagItems", "wBagItems", 20)
    return _read_item_list("wNumItems", "wItems", 20)


def inventory() -> dict[int, int]:
    return dict(_bag())


def medicine(mon: PartyMon, items: dict[int, int], threshold: float, *, gen1: bool = False) -> int | None:
    """Prefer the smallest sufficient heal. Use the strongest available if none suffice."""

    def number(item: int) -> int:
        if not gen1:
            return item
        return item + (2 if item <= POTION else 14)

    if mon.is_egg:
        return None
    if mon.has_fainted:
        choices = [REVIVE, MAX_REVIVE]
    elif mon.hp_percentage < threshold:
        missing = mon.max_hp - mon.current_hp
        choices = sorted(HP_ITEMS, key=lambda item: (HP_ITEMS[item] < missing, abs(HP_ITEMS[item] - missing)))
        if mon.status:
            choices.insert(0, FULL_RESTORE)
    elif mon.status:
        choices = [FULL_HEAL, FULL_RESTORE]
    else:
        return None
    return next((number(i) for i in choices if items.get(number(i), 0)), None)


def use_item(item: int, target: int) -> Generator:
    """Use one restorative item and verify consumption before leaving the menu."""
    entries = _bag()
    position = next((i for i, (key, qty) in enumerate(entries) if item == key and qty > 0), None)
    if position is None:
        raise BotModeError("The selected healing item is missing from the bag.")
    before = entries[position][1]
    in_battle = get_battle_mode() != 0
    if not in_battle:
        yield from wait_until_player_can_move()
    if not (yield from select_pack_item(position, 0, in_battle=in_battle)):
        raise BotModeError("Could not select the healing item. Check the pack in Manual.")
    nickname = _get_party_nicknames()[target]
    for _ in range(60):
        location = find_text_on_screen(nickname, from_row=target * 2)
        if location:
            column, row = location
            yield from wait_frames(40)
            if (yield from move_cursor_to_row(row + int(context.rom.is_gen1), column)):
                yield from tap_and_wait("A", 20)
                break
        yield from wait_frames(4)
    else:
        raise BotModeError("Could not select the Pokémon to heal. Check the party in Manual.")
    for _ in range(180):
        if inventory().get(item, 0) == before - 1:
            if not in_battle:
                yield from close_menus()
                yield from wait_until_player_can_move()
            return
        yield from press_and_wait("B", 4)
    raise BotModeError("No healing item was consumed. Check the party and bag in Manual.")
