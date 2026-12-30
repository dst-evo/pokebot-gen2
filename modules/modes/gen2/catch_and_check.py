"""
Catch and Check Stats: hunts a Gen 1 stationary Pokémon (Articuno, Zapdos, Moltres, Mewtwo, ...)
the way a player would to get a shiny into Gen 2.

Gen 1 has no shinies, but a Pokémon keeps its DVs when it is traded to Gen 2 through the Time
Capsule, and Gen 2 decides shininess from the DVs alone. A player can't see the DVs, only the
stats. So each attempt the bot:

1. resets to the save in front of the Pokémon and presses A until the battle starts,
2. throws balls (a Master Ball if there is one, else the best ball) until the Pokémon is caught.
   Stat changes in battle (Amnesia, Agility, paralysis) don't matter: on a catch, `ItemUseBall`
   in pokered recalculates the Pokémon's stats (`LoadEnemyMonData`, keeping its DVs) and keeps only
   its HP and status before it joins the party. If the lead faints, the balls run out or
   `MAX_THROWS` balls miss, the game is reset.
3. opens the start menu, POKéMON, the new Pokémon and STATS, and shows both pages of the stats
   screen,
4. works out the DVs from the stats on that screen (`dvs_from_gen1_stats()`), which is exact for
   a freshly caught Pokémon from level 50 on, and checks whether they would be shiny in Gen 2.

The stats are read from the party data in memory, which is what the screen shows. The DVs stored
in memory are only used to check the result: if they disagree, the bot stops rather than resetting,
so a shiny is never lost to a mistake.

When a shiny is found, the game is saved, a save state is made and the bot switches to manual
mode. The Pokémon can then be traded to Gen 2.
"""

from typing import Generator

from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen1 import PokemonGen1, dvs_from_gen1_stats, get_gen1_base_stats, get_party_gen1
from modules.pokemon_gen2 import DVs
from ._battle import _is_party_menu_visible
from ._catch import MASTER_BALL, _read_item_list, _throw_ball, ball_name, get_balls
from ._menus import answer_yes_no, find_text_on_screen, is_yes_no_menu_visible, select_menu_entry
from ._navigation import wait_until_player_can_move
from ._save import close_menus, save_game
from ._soft_reset import mash_button, soft_reset_to_overworld
from ._storage import get_party_count
from ._util import (
    get_battle_menu_cursor,
    get_battle_mode,
    get_gen1_facing_direction,
    press_and_wait,
    tap_and_wait,
    turn_gen1_player,
    wait_for_battle_listener,
    wait_frames,
)

PARTY_SIZE = 6
# Balls thrown in one attempt before the game is reset instead.
MAX_THROWS = 100

# How long to press A after loading the save before giving up (see `soft_resets.py`.)
MAX_FRAMES_UNTIL_BATTLE = 2 * 60 * 60
# Frames each page of the stats screen stays up, so that it can be seen (the bot runs faster
# than real time when unthrottled anyway.)
FRAMES_PER_STATS_PAGE = 90
MAX_FRAMES_FOR_A_SCREEN = 600

# Texts on screen (pokered: `_PartyMenuNormalText`, `TypesIDNoOTText` on the first stats page,
# 'EXP POINTS' on the second.) The start menu entry 'POKéMON' is found by its end, because the
# 'é' differs between the character tables.
TEXT_START_MENU_POKEMON = "MON"
TEXT_PARTY_MENU = "Choose a"
TEXT_STATS_PAGE_1 = "TYPE1"
TEXT_STATS_PAGE_2 = "EXP POINTS"


class Gen1CatchAndCheckMode(BotMode):
    # The mode checks the party itself; the PC box doesn't matter (see `Gen2BattleListener`.)
    handles_full_box = True

    @staticmethod
    def name() -> str:
        return "Catch and Check Stats"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_gen1 and game_has_started()

    def __init__(self):
        super().__init__()
        self._battle_started = False
        self._attempts = 0

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        # The battle listener logs the encounter; the mode does the rest.
        self._battle_started = True
        return BattleAction.CustomAction

    def run(self) -> Generator:
        # Gen 1 faces the player down after loading a save, so this is turned to after every reset.
        facing_direction = get_gen1_facing_direction()

        while context.bot_mode != "Manual":
            yield from soft_reset_to_overworld()
            yield from turn_gen1_player(facing_direction)
            self._attempts += 1

            if get_party_count() >= PARTY_SIZE:
                raise BotModeError(
                    "The party is full, so the Pokémon would go to the PC and its stats couldn't be "
                    "checked. Make room in the party, save in front of the Pokémon and start again."
                )
            if not _choose_ball():
                raise BotModeError("There is no Poké Ball in the bag.")

            yield from self._start_battle()
            party_count_before = get_party_count()

            if not (yield from _catch()):
                continue
            if get_party_count() <= party_count_before:
                console.print(f"[cyan]Attempt {self._attempts}: not caught, resetting.[/]")
                continue

            party_index = get_party_count() - 1
            mon = yield from _view_stats(party_index)
            if mon is None:
                raise BotModeError("Could not open the stats screen of the caught Pokémon.")

            yield from self._judge(mon)

    def _start_battle(self) -> Generator:
        self._battle_started = False
        frame = 0
        while get_battle_mode() == 0:
            frame += 1
            if frame > MAX_FRAMES_UNTIL_BATTLE:
                context.emulator.reset_held_buttons()
                raise BotModeError("No battle started. Save the game facing the Pokémon and start this mode again.")
            mash_button("A", frame)
            yield
        context.emulator.reset_held_buttons()
        # Wait for the battle listener to look at the opponent, then for the battle menu.
        yield from wait_for_battle_listener(lambda: self._battle_started)
        for _ in range(MAX_FRAMES_FOR_A_SCREEN * 2):
            if get_battle_menu_cursor() is not None:
                return
            yield from press_and_wait("B", 3)
        raise BotModeError("The battle menu did not appear.")

    def _judge(self, mon: PokemonGen1) -> Generator:
        stats = mon.stats
        shown = (stats.hp, stats.attack, stats.defense, stats.speed, stats.special_attack)
        dvs = dvs_from_gen1_stats(get_gen1_base_stats(mon.species_id), shown, mon.level)
        name = mon.species_name_for_stats
        stat_text = f"HP {shown[0]}, ATK {shown[1]}, DEF {shown[2]}, SPD {shown[3]}, SPC {shown[4]}"

        if dvs != mon.dvs:
            # The stats don't match the DVs the game stored (for example, the level is too low for
            # the stats to tell the DVs apart.) Rather not reset over that.
            context.message = (
                f"{name}'s stats ({stat_text}) don't tell its DVs apart, so the bot stopped. " f"Check it yourself."
            )
            console.print(f"[yellow]{context.message}[/]")
            context.set_manual_mode()
            return

        console.print(f"[cyan]Attempt {self._attempts}: {name}, {stat_text} → DVs {_dv_text(dvs)}.[/]")
        if not dvs.is_shiny:
            context.message = f"Attempt {self._attempts}: {name} would not be shiny in Gen 2 ({_dv_text(dvs)})."
            return

        context.message = f"{name} would be shiny in Gen 2 ({_dv_text(dvs)}), after {self._attempts} attempts!"
        console.print(f"[bold yellow]{context.message}[/]")
        yield from save_game()
        if not context.testing:
            context.emulator.create_save_state(suffix=f"Gen2Shiny_{name}")
            try:
                from modules.gui.desktop_notification import desktop_notification

                desktop_notification(title="Shiny found!", message=context.message)
            except Exception:
                pass
        context.set_manual_mode()


def _dv_text(dvs: DVs) -> str:
    return f"ATK {dvs.attack}, DEF {dvs.defense}, SPD {dvs.speed}, SPC {dvs.special}, HP {dvs.hp}"


def _choose_ball() -> tuple[int, int] | None:
    """:return: (position in the bag, item ID) of the ball to throw: a Master Ball if there is one."""
    for position, (item, quantity) in enumerate(_read_item_list("wNumBagItems", "wBagItems", 20)):
        if item == MASTER_BALL and quantity > 0:
            return position, item
    balls = get_balls()
    return (balls[0][0], balls[0][1]) if balls else None


def _catch() -> Generator[None, None, bool]:
    """
    Throws balls until the Pokémon is caught, going through the texts in between.

    :return: Whether the battle ended with the Pokémon caught. `False` (reset the game) if the
             lead fainted, the balls ran out, or `MAX_THROWS` balls missed.
    """
    throws = 0
    while True:
        ball = _choose_ball()
        if ball is None:
            console.print("[cyan]Out of balls, resetting.[/]")
            return False
        if throws >= MAX_THROWS:
            console.print(f"[cyan]Not caught after {throws} balls, resetting.[/]")
            return False
        position, item = ball
        throws += 1
        context.message = f"Throwing {ball_name(item) if item != MASTER_BALL else 'Master Ball'} (ball {throws})."
        if not (yield from _throw_ball(position)):
            raise BotModeError("Could not throw a ball.")

        result = yield from _wait_after_throw()
        if result is not None:
            return result


def _wait_after_throw() -> Generator[None, None, bool | None]:
    """
    :return: `True` once the battle has ended (caught), `None` when the battle menu is back (throw
             again), `False` if the lead fainted (the game asks for the next Pokémon) or the
             battle ended otherwise.
    """
    party_count_before = get_party_count()
    for _ in range(MAX_FRAMES_FOR_A_SCREEN * 4):
        if get_battle_mode() == 0:
            yield from wait_until_player_can_move()
            if get_party_count() > party_count_before:
                return True
            console.print("[cyan]The battle ended without a catch, resetting.[/]")
            return False
        if get_battle_menu_cursor() is not None:
            return None
        if _is_party_menu_visible():
            console.print("[cyan]The lead fainted, resetting.[/]")
            return False
        if is_yes_no_menu_visible():
            # 'Do you want to give a nickname to X?'
            yield from answer_yes_no(False)
            continue
        # 'All right! X was caught!', the new Pokédex data, the opponent's move, ...
        yield from press_and_wait("B", 3)
    raise BotModeError("The battle did not go on after a throw.")


def _wait_for_text(text: str) -> Generator[None, None, bool]:
    for _ in range(MAX_FRAMES_FOR_A_SCREEN):
        if find_text_on_screen(text) is not None:
            return True
        yield
    return False


def _view_stats(party_index: int) -> Generator[None, None, PokemonGen1 | None]:
    """
    Start menu → POKéMON → the Pokémon → STATS, shows both pages, then closes the menus.

    :return: The Pokémon whose stats were shown, or `None` if a screen didn't appear.
    """
    context.emulator.reset_held_buttons()
    yield from wait_until_player_can_move()
    yield from tap_and_wait("Start", 20)
    if not (yield from select_menu_entry(TEXT_START_MENU_POKEMON)):
        yield from close_menus()
        return None
    if not (yield from _wait_for_text(TEXT_PARTY_MENU)):
        yield from close_menus()
        return None
    yield from wait_frames(10)

    for _ in range(PARTY_SIZE * 3):
        current = read_symbol("wCurrentMenuItem", size=1)[0]
        if current == party_index:
            break
        yield from tap_and_wait("Down" if current < party_index else "Up", 6)
    else:
        yield from close_menus()
        return None
    yield from tap_and_wait("A", 15)

    if not (yield from select_menu_entry("STATS")) or not (yield from _wait_for_text(TEXT_STATS_PAGE_1)):
        yield from close_menus()
        return None
    # This is what the screen shows: the party data of that Pokémon.
    mon = get_party_gen1()[party_index]
    yield from wait_frames(FRAMES_PER_STATS_PAGE)
    yield from tap_and_wait("A", 10)
    if (yield from _wait_for_text(TEXT_STATS_PAGE_2)):
        yield from wait_frames(FRAMES_PER_STATS_PAGE)
        yield from tap_and_wait("A", 10)
    yield from _wait_for_text(TEXT_PARTY_MENU)
    yield from close_menus()
    return mon
