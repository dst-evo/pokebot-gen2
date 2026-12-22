"""Allow only non-lethal actions before an automatic catch."""

from dataclasses import dataclass
from typing import Literal

from modules.context import context
from modules.memory import read_symbol
from modules.pokemon_gen2 import get_battle_type
from . import _battle as battle
from ._party import PartyMon

FALSE_SWIPE = 206
SLEEP = (147, 79, 142, 95, 47)  # Spore, Sleep Powder, Lovely Kiss, Hypnosis, Sing
PARALYSIS = (86, 78, 137)  # Thunder Wave, Stun Spore, Glare
GROUND, GHOST = 4, 7
# Escape, recoil, explosions, self-inflicted damage and moves that can call other moves.
UNSAFE = {18, 46, 100, 120, 153, 26, 36, 38, 66, 136, 165, 164, 174, 187, 195, 201, 102, 118, 119, 144, 166, 214}
# SometimesFleeMons, OftenFleeMons and AlwaysFleeMons in the Gen 2 games.
FLEE_SPECIES = {
    81,
    88,
    114,
    122,
    133,
    137,
    147,
    148,
    176,
    197,
    201,
    209,
    214,
    104,
    144,
    145,
    146,
    195,
    225,
    231,
    216,
    243,
    244,
}


@dataclass
class Attempts:
    swipes: int = 0
    status: int = 0
    switched: bool = False


@dataclass(frozen=True)
class Target:
    hp: int
    status: int
    types: tuple[int, int]
    moves: tuple[int, ...]
    pp: int
    risky: bool = False


def next_step(
    active: PartyMon,
    foe: Target,
    attempts: Attempts,
    *,
    hp_threshold: float,
    gen1: bool = False,
    level_only: bool = False,
    disabled: int | None = None,
    reserves: tuple[PartyMon, ...] = (),
) -> tuple[Literal["move", "switch"], int] | None:
    """Return a slot to select, or None to throw immediately. Training bans do not apply."""

    def healthy(mon: PartyMon) -> bool:
        return not (mon.is_egg or mon.has_fainted or mon.status) and mon.hp_percentage >= hp_threshold

    if (
        not healthy(active)
        or foe.risky
        or foe.hp < 1
        or foe.status & 0x18
        or foe.pp <= 1
        or UNSAFE.intersection(foe.moves)
    ):
        return None

    choices = []
    if not gen1 and not level_only and GHOST not in foe.types and foe.hp > 1 and attempts.swipes < 2:
        choices.append(FALSE_SWIPE)
    if not foe.status and attempts.status < 3:
        choices.extend(SLEEP)
        if gen1:
            choices.extend(move for move in PARALYSIS if move != 86 or GROUND not in foe.types)

    for mon in (active, *reserves):
        if mon is not active and (attempts.switched or mon.index == active.index or not healthy(mon)):
            continue
        for move in choices:
            if move not in mon.moves or (mon is active and move == disabled):
                continue
            slot = mon.moves.index(move)
            if mon.pp[slot] & 0x3F:
                return ("move", slot) if mon is active else ("switch", mon.index)
    return None


def _target() -> Target:
    # Reject volatile effects (including confusion, Substitute and residual damage).
    if context.rom.is_gen1:
        risky = any(read_symbol("wEnemyBattleStatus1", size=3)) or any(read_symbol("wPlayerBattleStatus1", size=3))
    else:
        risky = (
            get_battle_type() == 5
            or read_symbol("wEnemyMonSpecies", size=1)[0] in FLEE_SPECIES
            or any(read_symbol("wEnemySubStatus1", size=5))
            or any(read_symbol("wPlayerSubStatus1", size=5))
            or read_symbol("wBattleWeather", size=1)[0] != 0
            or read_symbol("wEnemyScreens", size=1)[0] != 0
        )
    moves = tuple(read_symbol("wEnemyMonMoves", size=4))
    return Target(
        int.from_bytes(read_symbol("wEnemyMonHP", size=2), "big"),
        read_symbol("wEnemyMonStatus", size=1)[0],
        battle._get_types("wEnemyMonType1"),
        moves,
        sum(pp & 0x3F for move, pp in zip(moves, read_symbol("wEnemyMonPP", size=4)) if move),
        risky,
    )


def _will_obey(index: int) -> bool:
    # A disobedient traded Pokémon may use a different, potentially lethal move.
    gen1 = context.rom.is_gen1
    if read_symbol("wObtainedBadges" if gen1 else "wJohtoBadges", size=1)[0] & 0x80:
        return True
    trainer_id = read_symbol("wPartyMon1OTID" if gen1 else "wPartyMon1ID", offset=index * (44 if gen1 else 48), size=2)
    trainer_name = read_symbol("wPartyMon1OT", offset=index * 11, size=11)
    return trainer_id == read_symbol("wPlayerID", size=2) and trainer_name == read_symbol("wPlayerName", size=11)


def weaken(attempts: Attempts, level_only: bool):
    """Return None to throw, True after one action, or False on an unconfirmed menu."""
    party = battle.battle_party()
    current = battle._get_current_battle_mon_index()
    if current >= len(party) or not _will_obey(current):
        return None
    active = party[current]
    settings = context.config.battle
    may_switch = settings.switch_to_weaken and not battle.active_mon_is_trapped()
    action = next_step(
        active,
        _target(),
        attempts,
        hp_threshold=settings.hp_threshold,
        gen1=context.rom.is_gen1,
        level_only=level_only,
        disabled=battle._get_disabled_move_id(),
        reserves=tuple(mon for mon in party if _will_obey(mon.index)) if may_switch else (),
    )
    if action is None:
        return None
    kind, index = action
    if kind == "switch":
        attempts.switched = True
        if not (yield from battle._select_battle_menu_option("PKMN")):
            return False
        return (yield from battle._choose_party_member(index))

    move = active.moves[index]
    if move == FALSE_SWIPE:
        attempts.swipes += 1
    else:
        attempts.status += 1
    # The battle menu can appear several frames before the game accepts input.
    for _ in range(3):
        if (yield from battle._select_battle_menu_option("FIGHT")) and battle.get_battle_menu_cursor() is None:
            return (yield from battle._select_move(index, required_move=move))
    return False
