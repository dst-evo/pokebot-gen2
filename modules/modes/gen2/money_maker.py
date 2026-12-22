"""Repeat Crystal's Pokémon League, following the live map after each transition."""

from time import monotonic
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import MoneyMaker
from modules.console import console
from modules.context import context
from modules.map_gb import Direction, MapKey, get_current_map_key, get_current_position
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BotMode, BotModeError
from ._fly import fly_to, surf
from ._items import HYPER_POTION, REVIVE, inventory, medicine, use_item
from ._mart import MART_ITEMS, buy_items, read_money
from ._navigation import (
    face_direction,
    navigate_to_location,
    player_can_move,
    start_talking,
    wait_until_player_can_move,
)
from ._party import PartyMon, get_party
from ._pokecenter import backup_battery_save, heal_in_pokemon_center
from ._rematch_trainers import FLYPOINTS, has_visited_spawn
from ._soft_reset import continue_saved_game, mash_button
from ._util import assert_game_has_started, get_battle_mode, press_and_wait, tap_and_wait, wait_frames

INDIGO = FLYPOINTS[-1]
CENTER = (16, 2)
WILL = (16, 3)
LANCE = (16, 7)
HALL = (16, 8)
NEW_BARK = (24, 4)
ROUTE_27 = (24, 2)
LEADERS = {WILL: "WILL", (16, 4): "KOGA", (16, 5): "BRUNO", (16, 6): "KAREN", LANCE: "LANCE"}


def stage_for(key: MapKey) -> str:
    if key in (INDIGO.map_key, CENTER):
        return "prepare"
    if key in LEADERS:
        return "battle"
    if key == HALL:
        return "credits"
    if key in (NEW_BARK, ROUTE_27):
        return "return"
    raise BotModeError("Start Money Maker at Indigo Plateau, in the League, in New Bark Town or on Route 27.")


def missing_requirements(party: list[PartyMon], badges: int, visited: bool) -> list[str]:
    moves = {move for mon in party if not mon.is_egg for move in mon.moves}
    missing = []
    for move, name, bit, badge in ((57, "Surf", 3, "Fog"), (19, "Fly", 5, "Storm")):
        if move not in moves:
            missing.append(name)
        if not badges & (1 << bit):
            missing.append(f"{badge} Badge")
    if not visited:
        missing.append("a previous visit to Indigo Plateau")
    return missing


def shopping_list(items: dict[int, int], money: int, config: MoneyMaker) -> dict[int, int]:
    budget = max(0, money - config.keep_money)
    slots = 20 - len(items)
    result = {}
    for item, target in ((HYPER_POTION, config.healing_items), (REVIVE, config.revives)):
        price = MART_ITEMS[item][1]
        quantity = min(target - items.get(item, 0), budget // price)
        if quantity > 0 and (item in items or slots > 0):
            result[item] = quantity
            budget -= quantity * price
            slots -= int(item not in items)
    return result


def _heal_party(threshold: int) -> Generator:
    for index in range(len(get_party())):
        # Re-read after each use. A revived Pokémon can need a potion as well.
        while True:
            mon = get_party()[index]
            item = medicine(mon, inventory(), threshold)
            if item is None:
                break
            yield from use_item(item, index)
            if mon == get_party()[index]:
                raise BotModeError("The selected item did not improve party health. Check the party in Manual.")


def _prepare(config: MoneyMaker) -> Generator:
    if get_current_map_key() == INDIGO.map_key:
        yield from navigate_to_location(CENTER, (3, 9))
    yield from heal_in_pokemon_center()
    orders = shopping_list(inventory(), read_money(), config)
    if orders:
        yield from navigate_to_location(CENTER, (11, 9))
        yield from face_direction(Direction.Up)
        if (yield from buy_items(orders, reserve=config.keep_money)) != orders:
            raise BotModeError("Could not confirm the requested medicine at the Indigo Plateau shop.")
    # On Monday and Wednesday the rival can interrupt this walk. The battle listener takes over.
    yield from navigate_to_location(WILL, (5, 8))


def _exit_room(key: MapKey) -> Generator:
    # The static map still contains a wall at the dynamically opened exit.
    yield from navigate_to_location(key, (4, 3))
    for _ in range(8):
        if get_current_map_key() != key:
            break
        yield from press_and_wait("Up", 12)
    yield from wait_frames(90)
    yield from wait_until_player_can_move()
    if get_current_map_key() != (16, key[1] + 1):
        raise BotModeError("The League exit did not lead to the expected room.")


def _room(key: MapKey, config: MoneyMaker) -> Generator:
    name = LEADERS[key]
    if key != LANCE and get_event_flag(f"EVENT_BEAT_ELITE_4_{name}"):
        yield from _exit_room(key)
        return
    yield from _heal_party(config.heal_below_percent)
    if key == LANCE:
        # The approach triggers an automatic walk and dialogue. The trainer controller
        # also advances the first part of the Hall of Fame sequence after the fight.
        for frame in range(4800):
            if get_current_map_key() == HALL:
                return
            if get_battle_mode():
                yield
            elif player_can_move():
                yield from tap_and_wait("Up", 5)
            else:
                mash_button("A", frame)
                yield
        raise BotModeError("Lance's scene did not reach the Hall of Fame.")
    yield from navigate_to_location(key, (5, 8))
    yield from face_direction(Direction.Up)
    yield from start_talking(name.title())
    yield from wait_until_player_can_move()
    if not get_event_flag(f"EVENT_BEAT_ELITE_4_{name}"):
        raise BotModeError(f"Could not confirm the win against {name.title()}.")


def _credits() -> Generator:
    # The cartridge saves and resets itself. Do not reset it while it writes the save.
    for frame in range(36000):
        if not game_has_started():
            break
        mash_button("A", frame)
        yield
    else:
        raise BotModeError("The Hall of Fame did not finish. Check the game in Manual.")
    yield from continue_saved_game()
    yield from wait_until_player_can_move()
    if get_current_map_key() != NEW_BARK:
        raise BotModeError("Expected New Bark Town after the Hall of Fame.")


def _return_to_plateau() -> Generator:
    if get_current_map_key() == NEW_BARK:
        if read_symbol("wPlayerState", size=1)[0] not in (4, 8):
            yield from navigate_to_location(NEW_BARK, (17, 6))
            yield from face_direction(Direction.Right)
            if not (yield from surf()):
                raise BotModeError("Could not use Surf from the east shore of New Bark Town.")
        for _ in range(6):
            key, (x, y) = get_current_position()
            if key == ROUTE_27:
                break
            if key != NEW_BARK or y != 6 or x not in (18, 19):
                raise BotModeError("Surf left the expected route east of New Bark Town.")
            yield from tap_and_wait("Right", 24)
            yield from wait_until_player_can_move()
    if get_current_map_key() != ROUTE_27:
        raise BotModeError("Could not reach Route 27 by Surf.")
    if not (yield from fly_to(INDIGO)) or get_current_map_key() != INDIGO.map_key:
        raise BotModeError("Could not fly from Route 27 to Indigo Plateau.")


class MoneyMakerMode(BotMode):
    fights_trainer_battles = True

    @staticmethod
    def name() -> str:
        return "Money Maker"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_crystal and game_has_started()

    def __init__(self):
        super().__init__()
        self.wins = self.losses = self.streak = 0
        self._lost = False
        self._started = monotonic()
        self._initial = self._money = 0

    @property
    def runs(self) -> int:
        return self.wins + self.losses

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        if outcome != BattleOutcome.Won:
            self.losses += 1
            self.streak += 1
            self._lost = True
        elif get_current_map_key() == LANCE:
            self.wins += 1
            self.streak = 0

    def stop_reason(self, config: MoneyMaker, money: int) -> str | None:
        if config.max_losses_in_a_row and self.streak >= config.max_losses_in_a_row:
            return f"Lost {self.streak} runs in a row. Strengthen the party before continuing."
        if config.max_runs and self.runs >= config.max_runs:
            return f"Completed {self.runs} run{'s' if self.runs != 1 else ''}."
        if config.target_money and money >= config.target_money:
            return f"Reached the money target with ¥{money:,}."
        return None

    def money_stats(self) -> dict:
        earned = self._money - self._initial
        return dict(
            runs=self.runs,
            wins=self.wins,
            losses=self.losses,
            earned=earned,
            per_hour=round(earned * 3600 / max(1, monotonic() - self._started)),
        )

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        if not context.rom.is_crystal:
            raise BotModeError("Money Maker requires Pokémon Crystal.")
        stage_for(get_current_map_key())
        party = get_party()
        missing = missing_requirements(party, read_symbol("wJohtoBadges", size=1)[0], has_visited_spawn(INDIGO.spawn))
        if missing:
            raise BotModeError("Money Maker needs " + ", ".join(missing) + ".")
        if max(m.level for m in party if not m.is_egg) < 50:
            console.print("[yellow]The whole party is below level 50. Losing costs half your money.[/]")
        backup_battery_save("money-maker")
        config = context.config.money_maker
        self._initial = self._money = read_money()
        while True:
            key = get_current_map_key()
            stage = stage_for(key)
            if stage != "credits":
                yield from wait_until_player_can_move()
                if get_current_map_key() != key:
                    continue
                self._money = read_money()
                if stage != "return" and (reason := self.stop_reason(config, self._money)):
                    context.message = reason
                    console.print(reason, markup=False)
                    context.set_manual_mode(notify=False)
                    return

            context.message = f"Money Maker · Runs {self.runs} · ¥{self._money:,} · {LEADERS.get(key, stage).title()}"
            action = {
                "prepare": lambda: _prepare(config),
                "battle": lambda: _room(key, config),
                "credits": _credits,
                "return": _return_to_plateau,
            }[stage]()
            # A loss can interrupt any walk (including the rival). Discard its old route
            # before it can move the player away from the recovery point.
            try:
                while not self._lost:
                    try:
                        next(action)
                    except StopIteration:
                        break
                    yield
            finally:
                action.close()
            if self._lost:
                self._lost = False
                context.emulator.reset_held_buttons()
                yield from wait_until_player_can_move()
                if get_current_map_key() not in (CENTER, INDIGO.map_key):
                    raise BotModeError("The party did not return to Indigo Plateau after the loss.")
