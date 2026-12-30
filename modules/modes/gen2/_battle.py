"""
Fighting wild Pokémon in Gen 1 and Gen 2.

The battle is driven through the battle menus as they appear on screen. Each turn, the move
that is expected to do the most damage is chosen (base power, same-type bonus and type
effectiveness, with the move data and type chart read from the ROM.)

After the battle, level-ups, new moves and evolutions are handled according to `battle.yml`:

 - `new_move`: `stop` switches to manual mode, `cancel` does not learn the move and
   `learn_best` replaces the weakest move if the new one is stronger.
 - `stop_evolution`: whether to cancel evolutions (by pressing B.)
 - `faint_action`: what to do when the Pokémon in battle faints: `flee`, `rotate` (send out the
   next Pokémon that can fight) or `stop` (switch to manual mode.)
 - `lead_cannot_battle_action`: the same, for when the Pokémon in battle has no usable attacking
   move left.
"""

from dataclasses import replace
from typing import Generator, Literal

from modules.console import console
from modules.context import context
from modules.game import decode_string
from modules.memory import read_symbol
from ._menus import (
    answer_yes_no,
    find_text_on_screen,
    get_cursor_row_for_column,
    is_text_prompt_visible,
    is_yes_no_menu_visible,
    move_cursor_to_row,
    select_menu_entry,
)
from ._navigation import player_can_move
from ._progress import battle_with_deadline
from ._party import PartyMon, get_move_data, get_move_score, get_party, is_usable_damaging_move
from ._util import get_battle_menu_cursor, get_battle_mode, press_and_wait, wait_frames

# Layout of the battle menu: FIGHT and PKMN in the top row, PACK and RUN below.
BATTLE_MENU_LAYOUT = {
    "FIGHT": (0, 0),
    "PKMN": (1, 0),
    "PACK": (0, 1),
    "PARKBALL": (0, 1),
    "RUN": (1, 1),
    "BALL": (0, 0),
    "BAIT": (1, 0),
    "ROCK": (0, 1),
}

TurnDecision = Literal["fight", "run", "switch", "stop", "any_move"]

# `wBattleMode` in a trainer battle (1 is a wild battle.)
BATTLE_MODE_TRAINER = 2

# Bit 7 of the opponent's fifth substatus byte: it used Mean Look or Spider Web on the player.
SUBSTATUS_CANT_RUN = 0x80

# A press can go unnoticed, so choosing a Pokémon in the party menu is tried this often.
MAX_PARTY_SELECTIONS = 3


def _get_types(symbol: str) -> tuple[int, int]:
    data = read_symbol(symbol, size=2)
    return data[0], data[1]


def _get_battle_mon_moves() -> list[tuple[int, int]]:
    """:return: (move ID, remaining PP) of the active Pokémon's moves."""
    moves = read_symbol("wBattleMonMoves", size=4)
    pp = read_symbol("wBattleMonPP", size=4)
    return [(move_id, pp[index] & 0x3F) for index, move_id in enumerate(moves) if move_id != 0]


def _get_disabled_move_id() -> int | None:
    """:return: The ID of the active Pokémon's move that Disable blocks, or `None`."""
    if context.rom.is_gen1:
        if read_symbol("wPlayerDisabledMove", size=1)[0] == 0:
            return None
        move_id = read_symbol("wPlayerDisabledMoveNumber", size=1)[0]
    else:
        if read_symbol("wPlayerDisableCount", size=1)[0] == 0:
            return None
        move_id = read_symbol("wDisabledMove", size=1)[0]
    return move_id or None


def _get_battle_mon_level() -> int:
    return read_symbol("wBattleMonLevel", size=1)[0]


def choose_best_move() -> int | None:
    """
    :return: The index (0-3) of the move to use, or `None` if no attacking move is usable (no PP,
             or disabled.)
    """
    disabled = _get_disabled_move_id()
    attacker_types = _get_types("wBattleMonType1")
    defender_types = _get_types("wEnemyMonType1")
    level = _get_battle_mon_level()
    best_index, best_score = None, 0.0
    for index, (move_id, pp) in enumerate(_get_battle_mon_moves()):
        if pp == 0 or move_id == disabled:
            continue
        score = get_move_score(move_id, attacker_types, defender_types, level)
        if score > best_score:
            best_index, best_score = index, score
    return best_index


def _mon_can_fight(mon: PartyMon) -> bool:
    return not mon.is_egg and not mon.has_fainted and mon.has_usable_damaging_move()


def _get_party_nicknames() -> list[str]:
    symbol = "wPartyMonNicks" if context.rom.is_gen1 else "wPartyMonNicknames"
    data = read_symbol(symbol, size=6 * 11)
    return [decode_string(data[index * 11 : (index + 1) * 11]) for index in range(6)]


def _find_replacement() -> int | None:
    """:return: Party index of the Pokémon to send out next, if any can fight."""
    current = _get_current_battle_mon_index()
    candidates = [mon for mon in get_party() if mon.index != current and _mon_can_fight(mon)]
    if not candidates:
        return None
    if context.config.battle.switch_strategy == "lowest_level":
        return min(candidates, key=lambda mon: mon.level).index
    return candidates[0].index


def find_conscious_replacement() -> int | None:
    """:return: Party index of the Pokémon to send out when the game insists on one, even if it can only stand there."""
    replacement = _find_replacement()
    if replacement is not None:
        return replacement
    current = _get_current_battle_mon_index()
    return next(
        (mon.index for mon in get_party() if mon.index != current and not mon.is_egg and not mon.has_fainted), None
    )


def _get_current_battle_mon_index() -> int:
    symbol = "wPlayerMonNumber" if context.rom.is_gen1 else "wCurBattleMon"
    return read_symbol(symbol, size=1)[0]


def active_mon_has_fainted() -> bool:
    return not any(read_symbol("wBattleMonHP", size=2))


def active_mon_is_trapped() -> bool:
    """
    :return: Whether Gen 2 refuses to switch the active Pokémon (Wrap and similar moves, Mean Look, Spider Web.)
             Gen 1 never refuses.
    """
    if context.rom.is_gen1:
        return False
    cannot_run = read_symbol("wEnemySubStatus5", size=1)[0] & SUBSTATUS_CANT_RUN
    return bool(cannot_run) or read_symbol("wPlayerWrapCount", size=1)[0] != 0


def battle_party() -> list[PartyMon]:
    """Party records can be stale until the active Pokémon switches out."""
    party = get_party()
    index = _get_current_battle_mon_index()
    if index < len(party):
        party[index] = replace(
            party[index],
            current_hp=int.from_bytes(read_symbol("wBattleMonHP", size=2), "big"),
            max_hp=int.from_bytes(read_symbol("wBattleMonMaxHP", size=2), "big"),
            status=read_symbol("wBattleMonStatus", size=1)[0],
            moves=tuple(read_symbol("wBattleMonMoves", size=4)),
            pp=tuple(read_symbol("wBattleMonPP", size=4)),
        )
    return party


def _decide_turn() -> TurnDecision:
    if choose_best_move() is not None:
        return "fight"
    action = context.config.battle.lead_cannot_battle_action
    if action == "stop":
        return "stop"
    if active_mon_is_trapped():
        # The game neither lets it run nor switch, and refusing does not use up the turn.
        return "any_move"
    if action == "rotate" and _find_replacement() is not None:
        return "switch"
    return "run"


def _select_battle_menu_option(option: str) -> Generator[None, None, bool]:
    for _ in range(10):
        cursor = get_battle_menu_cursor()
        if cursor is None:
            yield from wait_frames(4)
            continue
        if cursor == option:
            yield from press_and_wait("A", 10)
            return True
        current_x, current_y = BATTLE_MENU_LAYOUT[cursor]
        target_x, target_y = BATTLE_MENU_LAYOUT[option]
        if current_y != target_y:
            yield from press_and_wait("Down" if target_y > current_y else "Up", 3)
        else:
            yield from press_and_wait("Right" if target_x > current_x else "Left", 3)
    return False


def _get_move_list_rows(move_names: list[str], from_row: int = 8) -> dict[int, tuple[int, int]] | None:
    """
    :return: For a move list (the battle move menu or the 'forget which move' list), the
             (column, row) of each move name on screen, or `None` if the list is not visible.
    """
    rows = {}
    for index, name in enumerate(move_names):
        if name == "":
            continue
        position = find_text_on_screen(name, from_row)
        if position is not None:
            rows[index] = position
    if len(rows) == 0:
        return None
    column = min(position[0] for position in rows.values())
    cursor_row = get_cursor_row_for_column(column)
    if cursor_row is None or cursor_row not in {row for _, row in rows.values()}:
        return None
    return rows


def _battle_mon_move_names() -> list[str]:
    names = []
    for move_id in read_symbol("wBattleMonMoves", size=4):
        move = get_move_data(move_id) if move_id != 0 else None
        names.append(move.name if move is not None else "")
    return names


def _select_move(index: int, *, required_move: int | None = None) -> Generator[None, None, bool]:
    """
    :return: Whether the move was chosen (the move list closed after pressing A on it.)
    """
    names = _battle_mon_move_names()
    pressed = False
    for _ in range(30):
        # The type box above the moves may contain the same word (e.g. PSYCHIC).
        rows = _get_move_list_rows(names, from_row=12)
        if rows is None or index not in rows:
            if pressed:
                return True
            yield from wait_frames(4)
            continue
        column, row = rows[index]
        if (yield from move_cursor_to_row(row, column)):
            if required_move is not None:
                # Catching must never confirm a partial name match or a different move slot.
                if (column, row) != (6, 13 + index) or read_symbol("wBattleMonMoves", size=4)[index] != required_move:
                    return False
            # The move list is drawn some frames before it reads the joypad, and a press in that
            # time is lost (when the cursor already is on the move, nothing else takes up that
            # time.) So A is pressed again for as long as the list stays on screen.
            yield from press_and_wait("A", 10)
            pressed = True
    return False


def use_any_move() -> Generator:
    """Uses up a turn with the best move, or whichever one is left. Without any, the game selects Struggle itself."""
    index = choose_best_move()
    if index is None:
        disabled = _get_disabled_move_id()
        moves = zip(read_symbol("wBattleMonMoves", size=4), read_symbol("wBattleMonPP", size=4))
        index = next(
            (slot for slot, (move, pp) in enumerate(moves) if move != 0 and pp & 0x3F and move != disabled), None
        )
    if (yield from _select_battle_menu_option("FIGHT")) and index is not None:
        yield from _select_move(index)


def _choose_party_member(party_index: int) -> Generator[None, None, bool]:
    """Selects a Pokémon in the party menu (and SWITCH in the menu that may follow.)"""
    nicknames = _get_party_nicknames()
    for _ in range(30):
        position = find_text_on_screen(nicknames[party_index], from_row=party_index * 2)
        if position is None:
            yield from wait_frames(4)
            continue
        # Gen 1 draws the cursor on the row below the name (next to the HP bar.)
        cursor_row = position[1] + 1 if context.rom.is_gen1 else position[1]
        if (yield from move_cursor_to_row(cursor_row, position[0])):
            yield from press_and_wait("A", 10)
            # Crystal draws the submenu and then enables its cursor. Pressing B while it
            # opens cancels the switch and loops back to the party prompt.
            for _ in range(15):
                if find_text_on_screen("SWITCH") is not None:
                    yield from wait_frames(12)
                    return (yield from select_menu_entry("SWITCH"))
                yield from wait_frames(3)
            # A forced replacement after fainting may skip the submenu.
            return not _is_party_menu_visible()
    return False


def _is_party_menu_visible() -> bool:
    if get_battle_mode() == 0:
        return False
    nicknames = _get_party_nicknames()
    party_size = min(6, read_symbol("wPartyCount", size=1)[0])
    visible = [find_text_on_screen(nicknames[index]) for index in range(party_size)]
    positions = [position for position in visible if position is not None]
    if len(positions) < min(2, party_size):
        return False
    column = min(position[0] for position in positions)
    return get_cursor_row_for_column(column) is not None and screen_shows_party_prompt()


def screen_shows_party_prompt() -> bool:
    # 'Which #MON?' / 'Choose a #MON.' (Gen 2), 'Bring out which #MON?' (Gen 1.)
    return any(find_text_on_screen(text) is not None for text in ("Which", "Choose a", "Bring out"))


def _handle_yes_no_question() -> Generator[None, None, bool]:
    """
    Answers the YES/NO questions that come up in and after battles.

    :return: False if the bot should switch to manual mode.
    """
    if find_text_on_screen("Use next") is not None:
        action = context.config.battle.faint_action
        if action == "stop":
            context.message = "A Pokémon fainted, switching to manual mode (`faint_action: stop`.)"
            return False
        yield from answer_yes_no(action == "rotate" and _find_replacement() is not None)
        return True

    if find_text_on_screen("make room") is not None:
        action = context.config.battle.new_move
        if action == "stop" and getattr(context.bot_mode_instance, "learns_moves_by_itself", False):
            action = "learn_best"
        if action == "stop":
            context.message = "A Pokémon wants to learn a new move, switching to manual mode (`new_move: stop`.)"
            return False
        replace = action == "learn_best" and _get_move_to_forget() is not None
        yield from answer_yes_no(replace)
        return True

    if find_text_on_screen("Stop learning") is not None or find_text_on_screen("Abandon learning") is not None:
        yield from answer_yes_no(True)
        return True

    # Anything else (e.g. 'Give a nickname?' does not come up here, but just in case.)
    yield from answer_yes_no(False)
    return True


def _get_learning_mon() -> PartyMon | None:
    index = read_symbol("wWhichPokemon" if context.rom.is_gen1 else "wCurPartyMon", size=1)[0]
    party = get_party()
    return party[index] if index < len(party) else None


def _get_new_move() -> int:
    return read_symbol("wMoveNum" if context.rom.is_gen1 else "wPutativeTMHMMove", size=1)[0]


def _get_move_to_forget() -> int | None:
    """:return: Which move slot to replace with the move being learned, if it is better than one."""
    mon = _get_learning_mon()
    if mon is None:
        return None
    new_move = get_move_data(_get_new_move())
    if new_move is None or not is_usable_damaging_move(new_move.move_id):
        return None

    # Compared without knowing the opponent, i.e. power, accuracy and STAB is not
    # considered (the party Pokémon's own types are not in the party struct in Gen 2.)
    def value(move_id: int) -> float:
        if not is_usable_damaging_move(move_id):
            return 0
        move = get_move_data(move_id)
        return move.power * max(move.accuracy, 1) / 255

    weakest_slot = min(range(4), key=lambda slot: value(mon.moves[slot]) if mon.moves[slot] != 0 else -1)
    if value(new_move.move_id) > value(mon.moves[weakest_slot]):
        return weakest_slot
    return None


def _handle_forget_move_list() -> Generator[None, None, bool]:
    """Handles the 'Which move should be forgotten?' list. :return: Whether it was visible."""
    if find_text_on_screen("be forgotten") is None:
        return False
    mon = _get_learning_mon()
    slot = _get_move_to_forget()
    if mon is None or slot is None:
        yield from press_and_wait("B", 10)
        return True
    names = [get_move_data(move_id).name if move_id != 0 else "" for move_id in mon.moves]
    rows = _get_move_list_rows(names, from_row=0)
    if rows is None or slot not in rows:
        yield from wait_frames(4)
        return True
    old_name = names[slot]
    column, row = rows[slot]
    if (yield from move_cursor_to_row(row, column)):
        console.print(f"[cyan]Replacing {old_name} with {get_move_data(_get_new_move()).name}.[/]")
        yield from press_and_wait("A", 10)
    return True


def _is_evolution_visible() -> bool:
    return find_text_on_screen("is evolving") is not None


def send_out_replacement() -> Generator[None, None, bool]:
    """
    Chooses the next Pokémon in the party menu after one has fainted, which can't be closed without that.

    :return: False if the bot should switch to manual mode.
    """
    replacement = find_conscious_replacement()
    if replacement is None:
        context.message = "The game asks for another Pokémon, but none that can battle was found. Choose in Manual."
        return False
    for _ in range(MAX_PARTY_SELECTIONS):
        if (yield from _choose_party_member(replacement)) or not _is_party_menu_visible():
            return True
        # Closes the menu of a Pokémon that opened too late.
        yield from press_and_wait("B", 10)
    context.message = "Party selection failed. Choose the replacement in Manual."
    return False


def _continue_to_battle_menu() -> Generator[None, None, bool]:
    """
    Deals with whatever is on screen during a battle other than the battle menu: confirms texts,
    answers questions, replaces a fainted Pokémon and backs out of other menus.

    :return: False if the bot should switch to manual mode.
    """
    if is_yes_no_menu_visible():
        return (yield from _handle_yes_no_question())

    if (yield from _handle_forget_move_list()):
        return True

    if _is_party_menu_visible():
        if not active_mon_has_fainted():
            # The game has refused an optional switch and gone back to the list. Trying again would never end.
            yield from press_and_wait("B", 10)
            return True
        return (yield from send_out_replacement())

    if _is_evolution_visible() and not context.config.battle.stop_evolution:
        yield from wait_frames(4)
        return True

    yield from press_and_wait("B", 3)
    return True


def fight_wild_battle(training_target: int | None = None) -> Generator:
    """
    Fights the current battle (wild, or trainer for modes that fight those) until it is over, then
    handles level-ups and evolutions.
    """
    yield from battle_with_deadline(_fight_wild_battle(training_target), "fighting a wild Pokémon")


def _fight_wild_battle(training_target: int | None) -> Generator:
    context.emulator.reset_held_buttons()
    while get_battle_mode() != 0:
        if get_battle_menu_cursor() is not None:
            if training_target is not None:
                target, training_target = training_target, None
                if target != _get_current_battle_mon_index() and get_battle_mode() != BATTLE_MODE_TRAINER:
                    if not (yield from _select_battle_menu_option("PKMN")) or not (
                        yield from _choose_party_member(target)
                    ):
                        context.message = "Could not switch to the selected trainee. Check the party menu in Manual."
                        context.set_manual_mode()
                        return
                    continue
            decision = _decide_turn()
            if decision == "fight":
                if (yield from _select_battle_menu_option("FIGHT")):
                    move_index = choose_best_move()
                    if move_index is not None:
                        yield from _select_move(move_index)
            elif decision == "switch":
                replacement = _find_replacement()
                if replacement is not None and (yield from _select_battle_menu_option("PKMN")):
                    yield from _choose_party_member(replacement)
            elif decision == "any_move":
                yield from use_any_move()
            elif decision == "stop" or get_battle_mode() == BATTLE_MODE_TRAINER:
                # There is no running from a trainer battle.
                context.message = "The Pokémon in battle has no attacking moves left, switching to manual mode."
                context.set_manual_mode()
                return
            else:
                yield from _select_battle_menu_option("RUN")
            continue

        if not (yield from _continue_to_battle_menu()):
            context.set_manual_mode()
            return

    yield from handle_after_battle()


def resume_wild_battle() -> Generator:
    """
    Carries on with a wild battle that was already under way when the bot started (e.g. because the
    last save state was made after the opponent had fainted) until the battle menu opens or the
    battle is over. From the battle menu on, the battle listener takes over.
    """
    yield from battle_with_deadline(_resume_wild_battle(), "going on with a battle that had already started")


def _resume_wild_battle() -> Generator:
    context.emulator.reset_held_buttons()
    while get_battle_mode() != 0:
        if get_battle_menu_cursor() is not None:
            return
        if not (yield from _continue_to_battle_menu()):
            context.set_manual_mode()
            return

    yield from handle_after_battle()


def handle_after_battle() -> Generator:
    """
    Level-ups can make a Pokémon evolve or learn a move once the battle is over. This confirms
    texts, answers the questions and cancels (or lets happen) evolutions until the player is back
    in control.
    """
    idle_frames = 0
    waiting_frames = 0
    for _ in range(3000):
        if get_battle_mode() != 0:
            # A new battle started already; the battle listener takes over.
            return
        if player_can_move():
            idle_frames += 1
            if idle_frames > 10:
                return
            yield
            continue
        idle_frames = 0

        if is_yes_no_menu_visible():
            if not (yield from _handle_yes_no_question()):
                context.set_manual_mode()
                return
            continue
        if (yield from _handle_forget_move_list()):
            continue
        if _is_evolution_visible():
            if context.config.battle.stop_evolution:
                yield from press_and_wait("B", 2)
            else:
                yield from wait_frames(4)
            continue
        if is_text_prompt_visible():
            # A rather than B: B during an evolution would cancel it.
            yield from press_and_wait("B" if context.config.battle.stop_evolution else "A", 3)
            continue
        waiting_frames += 1
        if waiting_frames % 30 == 0:
            # Some texts wait for a button press without showing the "▼" (e.g. 'PLAYER whited
            # out!' in Crystal.)
            yield from press_and_wait("B" if context.config.battle.stop_evolution else "A", 3)
            continue
        yield
