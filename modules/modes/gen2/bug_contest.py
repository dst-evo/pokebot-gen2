"""Gen 2 National Park. The contest officer holds the team and the game has a separate catch slot."""

from typing import Generator

from modules import clock_gen2 as clock
from modules.context import context
from modules.encounter import EncounterInfo, handle_encounter
from modules.map_gb import Direction, get_current_map_key, get_gb_map
from modules.memory import game_has_started, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from modules.pokemon_gen2 import PokemonGen2, get_party_gen2, get_battle_type
from . import _navigation as nav
from ._battle import _select_battle_menu_option
from ._menus import answer_yes_no, is_yes_no_menu_visible, select_menu_entry
from ._pokecenter import ensure_box_space
from ._save import save_game
from ._storage import active_box_records, get_new_box_pokemon
from ._util import assert_game_has_started, get_battle_mode, get_battle_menu_cursor, tap_and_wait, wait_frames
from .spin import walk_back_and_forth

GATES = {(10, 15): ((3, 1), Direction.Left), (10, 17): ((0, 4), Direction.Up)}
PARK = (3, 16)
DAYS = (2, 4, 6)
PRIZE_MINIMUM = 340
PRIZE_TARGET = 360
CONTEST_BATTLE = 6


def next_contest(day: int) -> int:
    return min(DAYS, key=lambda d: (d - day) % 7)


def balls() -> int:
    return read_symbol("wParkBallsRemaining", size=1)[0]


def score(mon: PokemonGen2) -> int:
    """ContestScore in the Gen 2 ROM uses bit 1 of each DV and the low bytes of the stats."""
    s = mon.stats
    d = mon.dvs
    bonus = ((d.defense & 2) << 3) + ((d.attack & 2) << 2) + ((d.special & 2) << 1) + ((d.speed & 2) >> 1)
    stats = sum(value & 255 for value in (s.attack, s.defense, s.speed, s.special_attack, s.special_defense))
    return 4 * (s.hp & 255) + stats + bonus + ((mon.current_hp & 255) >> 3) + bool(mon.held_item_id)


def keep_candidate(kept: PokemonGen2 | None, candidate: PokemonGen2) -> bool:
    if kept is None:
        return True
    return not kept.is_shiny and (candidate.is_shiny or score(candidate) > score(kept))


def same_mon(mon: PokemonGen2 | None, target: PokemonGen2) -> bool:
    return mon is not None and (mon.species_id, mon.dvs, mon.is_egg) == (target.species_id, target.dvs, target.is_egg)


def verified(original: list[PokemonGen2], box: tuple[bytes, ...], target: PokemonGen2) -> bool:
    team = get_party_gen2()
    if len(team) != min(6, len(original) + 1):
        return False
    if any(not same_mon(team[i], mon) or team[i].ot_id != mon.ot_id for i, mon in enumerate(original)):
        return False
    return same_mon(team[-1] if len(original) < 6 else get_new_box_pokemon(box), target)


def _grass(node):
    if node.map != PARK:
        return []
    park = get_gb_map(PARK)
    here = park.tile(node.x, node.y)
    if not here or not here.has_encounters:
        return []
    return [d.button for d in Direction if (t := park.tile(node.x + d.dx, node.y + d.dy)) and t.has_encounters]


def _enter(direction: Direction) -> Generator:
    yield from nav.face_direction(direction)
    yield from wait_frames(10)
    for frame in range(3600):
        if get_current_map_key() == PARK:
            yield from nav.wait_until_player_can_move(frames_in_a_row=10)
            if balls() == 20 and len(get_party_gen2()) == 1:
                return
            break
        if frame > 100 and nav.player_can_move():
            break
        if frame % 4 == 0:
            context.emulator.press_button("A")
        yield
    raise BotModeError("The officer did not start a contest. Check today's entry and your position.")


def _quit() -> Generator:
    yield from tap_and_wait("Start", 30)
    if not (yield from select_menu_entry("QUIT")):
        raise BotModeError("Could not select QUIT. Keep the contest catch and finish judging in Manual.")
    for _ in range(240):
        if is_yes_no_menu_visible():
            yield from answer_yes_no(True)
            return
        yield
    raise BotModeError("Could not confirm the end of the contest.")


class BugContestMode(BotMode):
    handles_full_box = True

    def __init__(self):
        self.in_contest = False
        self.kept = None
        self.throwing = False
        self.match = False

    @staticmethod
    def name() -> str:
        return "Bug-Catching Contest"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_gen2 and game_has_started()

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if not self.in_contest or encounter is None:
            return None
        if get_battle_type() != CONTEST_BATTLE:
            raise BotModeError("Unexpected battle during the contest.")
        self.throwing = False
        self.match = False
        mon = encounter.pokemon
        if mon.is_shiny or context.config.bug_contest.strategy == "shiny":
            action = handle_encounter(encounter)
            self.match = action is BattleAction.Catch
            if self.match and self.kept is not None and self.kept.is_shiny:
                raise BotModeError("A shiny is already in the contest slot. Choose which one to keep in Manual.")
            return action
        # Save the limited Park Balls for competitive entries. With less than
        # two minutes left, accept any improvement to avoid leaving empty-handed.
        time_short = read_symbol("wBugContestMinsRemaining", size=1)[0] < 2
        if (time_short or score(mon) >= PRIZE_MINIMUM) and keep_candidate(self.kept, mon):
            return BattleAction.Catch
        return BattleAction.RunAway

    def throw_park_balls(self, mon: PokemonGen2) -> Generator:
        self.throwing = True
        context.emulator.reset_held_buttons()
        for _ in range(12000):
            if not get_battle_mode():
                return
            if is_yes_no_menu_visible():
                # Only agree to replace an existing entry, never a shiny.
                replace = (
                    self.kept is not None and not self.kept.is_shiny and (self.match or keep_candidate(self.kept, mon))
                )
                yield from answer_yes_no(replace)
            elif get_battle_menu_cursor() is not None:
                if not balls() or not (yield from _select_battle_menu_option("PARKBALL")):
                    raise BotModeError("Could not throw another Park Ball. Check the contest in Manual.")
            else:
                yield from tap_and_wait("B", 3)
        raise BotModeError("The Park Ball throw did not finish. Check the contest in Manual.")

    def confirm_catch(self, mon: PokemonGen2) -> bool:
        """Called at the battle boundary, before the judging script can clear wContestMon."""
        if not self.in_contest or not self.throwing:
            return False
        self.throwing = False
        entry = PokemonGen2.from_party_struct(read_symbol("wContestMon", size=48))
        if not same_mon(entry, mon):
            if self.match:
                raise BotModeError("Could not confirm the contest match. Check it in Manual before saving.")
            return False
        self.kept = entry
        return True

    def finished(self) -> bool:
        return (
            get_current_map_key() != PARK
            or balls() == 0
            or (self.kept is not None and (self.match or score(self.kept) >= PRIZE_TARGET))
        )

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        yield from nav.wait_until_player_can_move()
        node = nav.current_node()
        if node.map not in GATES or node.coordinates != GATES[node.map][0]:
            raise BotModeError(
                "Stand right of the Route 35 officer or below the Route 36 officer (enter from the park)."
            )
        team = get_party_gen2()
        if not team or team[0].is_egg or not team[0].current_hp:
            raise BotModeError("The first Pokémon must be conscious and cannot be an egg.")
        freeze = context.config.bug_contest.freeze_clock
        if not freeze and clock.weekday() not in DAYS:
            raise BotModeError("The contest runs on Tuesday, Thursday and Saturday.")
        yield from ensure_box_space((node.map, node.coordinates))
        box = active_box_records()
        try:
            if freeze:
                day = next_contest(clock.weekday())
                clock.freeze_on_weekday(day)
                yield from wait_frames(120)
                if clock.weekday() != day:
                    raise BotModeError("Could not confirm the chosen contest weekday.")
            yield from _enter(GATES[node.map][1])
            self.in_contest = True
            yield from nav.navigate_to(lambda n: bool(_grass(n)), "National Park grass", stop_condition=self.finished)
            if not self.finished():
                yield from walk_back_and_forth(_grass(nav.current_node()), self.finished)
            context.emulator.reset_held_buttons()
            yield from nav.wait_until_player_can_move()
            if get_current_map_key() == PARK and balls():
                yield from _quit()
            # Time and ball exhaustion start judging without a QUIT prompt.
            for frame in range(7200):
                if get_current_map_key() in GATES and nav.player_can_move() and len(get_party_gen2()) >= len(team):
                    break
                if frame % 4 == 0:
                    context.emulator.press_button("B")
                yield
            else:
                raise BotModeError("Could not confirm judging and return of the party. Check the game in Manual.")
            self.in_contest = False
            yield from nav.wait_until_player_can_move(frames_in_a_row=20)
            if self.kept is None:
                raise BotModeError("Contest ended without a catch. No save made.")
            if not verified(team, box, self.kept):
                raise BotModeError("Could not verify the original party and contest catch. No save made.")
            if not (yield from save_game()):
                raise BotModeError("Contest catch verified. Please finish saving in Manual.")
            context.message = f"Saved the contest catch, {self.kept.species_name} ({score(self.kept)} points)."
            context.set_manual_mode(notify=False)
        finally:
            if freeze:
                clock.set_time_of_day(context.config.clock.gen2_time_of_day)
