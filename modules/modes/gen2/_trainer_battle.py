"""Whole-party trainer battles for both Game Boy generations."""

from dataclasses import dataclass
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.context import context
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from modules.pokemon_party import trainer_active_index
from . import _battle as battle
from ._items import inventory, medicine, use_item
from ._menus import answer_yes_no, find_text_on_screen, is_yes_no_menu_visible
from ._party import PartyMon, get_move_data, get_move_score, get_party
from ._util import get_battle_menu_cursor, get_battle_mode, press_and_wait, wait_frames


@dataclass(frozen=True)
class Option:
    mon: PartyMon
    slot: int | None
    damage: float


def choose_action(
    options: list[Option],
    active: int,
    enemy_hp: int,
    threshold: float,
    *,
    heal: int | None = None,
    switched: bool = False,
    forced: bool = False,
    trapped: bool = False,
) -> tuple[str, int | None]:
    """Decide one turn from the current move estimates and available teammates."""
    available = [o for o in options if not o.mon.is_egg and not o.mon.has_fainted]
    current = next((o for o in available if o.mon.index == active), None)
    others = [o for o in available if o.mon.index != active]

    def rank(o: Option):
        return o.damage, o.mon.hp_percentage

    if forced or not current:
        if not others:
            return "continue", None
        return "switch", max(others, key=rank).mon.index
    if current.slot is not None and current.damage >= enemy_hp:
        return "attack", current.slot
    if heal is not None and (current.mon.hp_percentage < threshold or current.mon.status):
        return "item", heal
    if trapped:
        others = []
    if not switched:
        healthy = [o for o in others if o.mon.hp_percentage >= threshold and not o.mon.status]
        if healthy:
            best = max(healthy, key=rank)
            if best.damage > 1.5 * current.damage:
                return "switch", best.mon.index
    if current.slot is not None:
        return "attack", current.slot
    backups = [o for o in others if o.slot is not None]
    if backups:
        return "switch", max(backups, key=rank).mon.index
    return "struggle", None


def _stat(symbol: str, offset: int = 0) -> int:
    return int.from_bytes(read_symbol(symbol, offset=offset, size=2), "big")


def _option(mon: PartyMon, active: bool) -> Option:
    """Estimate direct damage with both sides' stats and the ROM's move/type tables."""
    gen1 = context.rom.is_gen1
    offset = mon.index * (44 if gen1 else 48)
    if active:
        types = battle._get_types("wBattleMonType1")
    elif gen1:
        types = tuple(read_symbol("wPartyMon1Type1", offset=offset, size=2))
    else:
        types = tuple(read_symbol("BaseData", offset=(mon.species - 1) * 32 + 7, size=2))
    enemy = battle._get_types("wEnemyMonType1")
    disabled = battle._get_disabled_move_id() if active else None
    best = Option(mon, None, 0)
    excluded = getattr(context.bot_mode_instance, "excluded_trainer_moves", ())
    for slot, (move, pp) in enumerate(zip(mon.moves, mon.pp)):
        if not move or not pp & 0x3F or move == disabled or move in excluded:
            continue
        score = get_move_score(move, types, enemy, mon.level)
        if not score:
            continue
        data = get_move_data(move)
        if data.power == 1:
            damage = score
        else:
            special = data.type >= 20
            atk = ("Special" if gen1 else "SpclAtk") if special else "Attack"
            defense = ("Special" if gen1 else "SpclDef") if special else "Defense"
            attack = _stat("wBattleMon" + atk) if active else _stat("wPartyMon1" + atk, offset)
            # Use a conservative roll so a marginal KO does not prevent a necessary heal.
            damage = ((2 * mon.level // 5 + 2) * score * attack / max(1, _stat("wEnemyMon" + defense)) / 50 + 2) * 0.85
        if damage > best.damage:
            best = Option(mon, slot, damage)
    return best


def _options(party: list[PartyMon], active: int) -> list[Option]:
    return [_option(m, m.index == active) for m in party if not m.is_egg and not m.has_fainted]


def _switch(index: int, *, forced: bool = False) -> Generator:
    if not forced and not (yield from battle._select_battle_menu_option("PKMN")):
        raise BotModeError("Could not open the trainer battle party menu.")
    if not (yield from battle._choose_party_member(index)):
        raise BotModeError("Could not send out the selected Pokémon. Check the party in Manual.")


def fight_trainer_battle(*, recover: bool = False, use_items: bool = True) -> Generator:
    """
    :param recover: Heal and walk back after a loss.
    :param use_items: Whether healing items from the bag may be used.
    """
    from modules.battle_state import BattleOutcome
    from ._listeners import get_last_battle_outcome
    from ._navigation import current_node, get_facing_direction, face_direction

    context.emulator.reset_held_buttons()
    if recover:
        start, facing = current_node(), get_facing_direction()
    switched_against = set()
    refused_switch_of = None
    threshold = context.config.battle.hp_threshold
    turns = 0
    while get_battle_mode() == battle.BATTLE_MODE_TRAINER:
        if get_battle_menu_cursor() is not None:
            turns += 1
            if turns > 300:
                raise BotModeError("Trainer battle exceeded 300 turns. Check the battle in Manual.")
            yield from wait_frames(12)
            current = battle._get_current_battle_mon_index()
            party = battle.battle_party()
            opponent = trainer_active_index()
            if current >= len(party):
                raise BotModeError("Could not identify the active Pokémon.")
            active = party[current]
            kind, index = choose_action(
                _options(party, current),
                current,
                _stat("wEnemyMonHP"),
                threshold,
                heal=medicine(active, inventory(), threshold, gen1=context.rom.is_gen1) if use_items else None,
                switched=opponent in switched_against,
                trapped=refused_switch_of == current or battle.active_mon_is_trapped(),
            )
            refused_switch_of = None
            if kind == "item":
                yield from use_item(index, current)
            elif kind == "switch":
                switched_against.add(opponent)
                yield from _switch(index)
            elif kind == "attack":
                if (yield from battle._select_battle_menu_option("FIGHT")):
                    yield from battle._select_move(index)
            elif kind == "struggle":
                # The game selects Struggle automatically only when all moves are exhausted.
                if any(
                    m and pp & 0x3F and m != battle._get_disabled_move_id() for m, pp in zip(active.moves, active.pp)
                ):
                    mode = context.bot_mode_instance
                    if getattr(mode, "starts_over_after_loss", False):
                        # The mode resets the game anyway, so the battle need not be played to its end.
                        mode.on_trainer_battle_ended(BattleOutcome.Lost)
                        return
                    raise BotModeError(
                        "No effective attacks left. Remaining PP prevents Struggle. Choose a move in Manual."
                    )
                yield from battle._select_battle_menu_option("FIGHT")
            else:
                yield from press_and_wait("B", 3)
        elif is_yes_no_menu_visible() and find_text_on_screen("Use next") is not None:
            yield from answer_yes_no(True)
        elif battle._is_party_menu_visible() and not battle.active_mon_has_fainted():
            # The game refused an optional switch and went back to the list. Trying again would never end.
            refused_switch_of = battle._get_current_battle_mon_index()
            yield from press_and_wait("B", 10)
        elif battle._is_party_menu_visible():
            current = battle._get_current_battle_mon_index()
            _, index = choose_action(_options(get_party(), -1), current, 0, threshold, forced=True)
            if index is None:
                raise BotModeError("No replacement Pokémon available in the trainer battle.")
            yield from _switch(index, forced=True)
        elif is_yes_no_menu_visible():
            # Decline the optional change prompt. Re-evaluate once the next foe is out.
            if not (yield from battle._handle_yes_no_question()):
                context.set_manual_mode()
                return
        elif (yield from battle._handle_forget_move_list()):
            continue
        else:
            yield from press_and_wait("B", 3)

    lost = get_last_battle_outcome(False) != BattleOutcome.Won
    yield from battle.handle_after_battle()
    if recover and lost:
        from ._fly import travel_to_location
        from ._pokecenter import heal_in_pokemon_center

        yield from heal_in_pokemon_center()
        yield from travel_to_location(start.map, start.coordinates)
        yield from face_direction(facing)
