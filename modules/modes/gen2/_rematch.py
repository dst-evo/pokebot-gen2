"""
The rematch round (Crystal): while a hunting mode runs, trainers who called for a rematch are
visited and fought, Alan's Fire Stone is picked up, Poké Balls are bought at a Poké Mart, and
the player walks back to the hunting spot. See `docs/rematch-round-plan.md`.

Game facts this relies on (pokecrystal):

- A trainer who calls and asks for a battle sets their bit in `wDailyRematchFlags`
  (`ENGINE_*_READY_FOR_REMATCH`). Talking to them with the bit set starts the rematch, and a
  won rematch clears it. All bits are cleared at midnight (`CheckDailyResetTimer`).
- Alan's Fire Stone is bit 4 of `wDailyPhoneItemFlags` (`ENGINE_ALAN_HAS_FIRE_STONE`). His
  script checks the rematch bit first, so with both set he has to be talked to twice.
- Calls only happen if the trainer's number is in `wPhoneList`, the RTC is running, and the
  player's map has phone service.

Before Falkner only Joey can be reached on foot: Alan stands behind Sudowoodo on Route 36, and
Erin on the part of Route 46 that is only reached from Route 45 or through Dark Cave (Rock Smash).
Wade only offers rematches once the Goldenrod flypoint is set. All four are listed, for later; the
pathfinder skips the ones that can't be reached yet.
"""

from dataclasses import dataclass
from typing import Generator

from modules.battle_state import BattleOutcome
from modules.clock_gen2 import get_game_time
from modules.console import console
from modules.context import context
from modules.map_gb import Coordinates, Direction, MapKey, gen2_map_has_phone_service, map_name_for_key
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from ._mart import (
    MAX_ITEM_STACK,
    POKE_BALL_PRICE,
    buy_poke_balls,
    count_all_balls,
    count_poke_balls,
    find_mart_destination,
    read_money,
)
from ._navigation import (
    face_direction,
    find_pokemon_center_destination,
    is_next_to,
    navigate_to_location,
    path_length_to,
    talk_to_object,
    wait_until_player_can_move,
)
from ._party import lead_needs_healing
from ._pokecenter import heal_in_pokemon_center

CONTACT_LIST_SIZE = 10
# With only one trainer waiting, the round starts from this hour on, so that the visit is not
# lost at midnight.
ONE_VISIT_FROM_HOUR = 22
# The round starts as soon as this many visits are waiting.
VISITS_TO_START = 2


@dataclass(frozen=True)
class RematchTrainer:
    name: str
    phone_id: int
    # Bit in `wDailyRematchFlags` (`ENGINE_*_READY_FOR_REMATCH` in `constants/engine_flags.asm`.)
    rematch_bit: int
    map_key: MapKey
    # The trainer's `object_event` position.
    position: Coordinates
    # Bit in `wDailyPhoneItemFlags` for a gift that the trainer hands over when talked to.
    gift_bit: int | None = None
    gift_name: str | None = None


# The trainers with a rematch on the routes around Violet City.
REMATCH_TRAINERS: tuple[RematchTrainer, ...] = (
    RematchTrainer("Youngster Joey", 15, 6, (26, 1), (2, 28)),
    RematchTrainer("Bug Catcher Wade", 16, 7, (26, 2), (21, 13)),
    RematchTrainer("Schoolboy Alan", 24, 14, (10, 3), (31, 14), gift_bit=4, gift_name="Fire Stone"),
    RematchTrainer("Picnicker Erin", 36, 23, (5, 9), (2, 13)),
)


@dataclass(frozen=True)
class Visit:
    trainer: RematchTrainer
    rematch: bool
    gift: bool


def flag_is_set(flags: bytes, bit: int) -> bool:
    return bool(flags[bit // 8] & (1 << (bit % 8)))


def get_pending_visits(
    phone_list: bytes, rematch_flags: bytes, item_flags: bytes, skipped: set[tuple[str, str]] | None = None
) -> list[Visit]:
    """
    :param skipped: (trainer name, "rematch" or "gift") pairs that are not to be visited for now.
    :return: The registered trainers who wait for a rematch or have a gift ready.
    """
    skipped = skipped or set()
    visits = []
    for trainer in REMATCH_TRAINERS:
        if trainer.phone_id not in phone_list:
            continue
        rematch_waiting = flag_is_set(rematch_flags, trainer.rematch_bit)
        rematch = rematch_waiting and (trainer.name, "rematch") not in skipped
        gift = (
            trainer.gift_bit is not None
            and flag_is_set(item_flags, trainer.gift_bit)
            and (trainer.name, "gift") not in skipped
            # Talking to the trainer would start the skipped rematch before handing over the gift.
            and not (rematch_waiting and (trainer.name, "rematch") in skipped)
        )
        if rematch or gift:
            visits.append(Visit(trainer, rematch, gift))
    return visits


def should_start_round(
    visits: int, hours: int, balls: int, money: int, poke_balls_minimum: int, shopping_possible: bool
) -> bool:
    """
    :param visits: How many visits are waiting.
    :param hours: The game clock's hour.
    :param balls: How many balls the player has.
    """
    if visits >= VISITS_TO_START or (visits >= 1 and hours >= ONE_VISIT_FROM_HOUR):
        return True
    return shopping_possible and balls < poke_balls_minimum and money >= POKE_BALL_PRICE


def balls_to_buy(balls: int, poke_balls: int, money: int, target: int) -> int:
    """
    :param balls: How many balls the player has in total.
    :param poke_balls: How many of them are Poké Balls (a bag slot holds at most 99.)
    :return: How many Poké Balls to buy to reach `target`.
    """
    return max(0, min(target - balls, money // POKE_BALL_PRICE, MAX_ITEM_STACK - poke_balls))


def read_phone_list() -> bytes:
    return read_symbol("wPhoneList", size=CONTACT_LIST_SIZE)


def read_rematch_flags() -> bytes:
    return read_symbol("wDailyRematchFlags", size=4)


def read_phone_item_flags() -> bytes:
    return read_symbol("wDailyPhoneItemFlags", size=4)


def registered_trainers(phone_list: bytes) -> list[RematchTrainer]:
    return [trainer for trainer in REMATCH_TRAINERS if trainer.phone_id in phone_list]


class RematchRound:
    """
    Used by the hunting modes: they call `set_up()` once, check `wants_to_start()` whenever the
    player is in control, and then run `run()` and walk back to their spot. While the round
    runs (`running`), the mode lets the battle listener fight trainer battles, and passes the
    result on to `on_trainer_battle_ended()`.
    """

    def __init__(self):
        self.enabled = False
        self.running = False
        self._shopping_possible = False
        # (trainer name, "rematch"/"gift") pairs that are skipped until the game clears that flag,
        # after a lost battle, a full bag, or a visit that did not work out.
        self._skipped: set[tuple[str, str]] = set()
        self._last_outcome: BattleOutcome | None = None

    def set_up(self, spot_map: MapKey) -> None:
        """Checks the settings and the surroundings and says what will not work."""
        self.enabled = False
        config = context.config.rematch
        if not config.enable:
            return
        if not context.rom.is_crystal:
            console.print("[yellow]The rematch round only works in Pokémon Crystal, it is turned off.[/]")
            return

        if context.config.clock.gen2_time_of_day != "real":
            console.print(
                "[yellow]Rematch round: the game clock is stopped (Time of day is not 'Real time'), "
                "so nobody will call for a rematch. Only Poké Balls will be bought.[/]"
            )
        elif not gen2_map_has_phone_service(spot_map):
            console.print(
                f"[yellow]Rematch round: there is no phone service in {map_name_for_key(spot_map)}, "
                "so nobody will call while hunting here. Only Poké Balls will be bought.[/]"
            )
        elif len(registered_trainers(read_phone_list())) == 0:
            console.print(
                "[yellow]Rematch round: none of Joey, Alan and Erin are registered in the phone. "
                "Only Poké Balls will be bought.[/]"
            )

        if path_length_to(find_pokemon_center_destination) is None:
            console.print("[yellow]Rematch round: no Pokémon Center can be reached on foot, it is turned off.[/]")
            return
        self._shopping_possible = path_length_to(find_mart_destination) is not None
        if not self._shopping_possible:
            console.print("[yellow]Rematch round: no Poké Mart can be reached on foot, so no balls will be bought.[/]")
        self.enabled = True
        console.print("[cyan]Rematch round is on.[/]")

    def pending_visits(self) -> list[Visit]:
        rematch_flags = read_rematch_flags()
        item_flags = read_phone_item_flags()
        # A skip lasts until the flag has been cleared (by a later visit or at midnight.)
        for trainer in REMATCH_TRAINERS:
            if not flag_is_set(rematch_flags, trainer.rematch_bit):
                self._skipped.discard((trainer.name, "rematch"))
            if trainer.gift_bit is None or not flag_is_set(item_flags, trainer.gift_bit):
                self._skipped.discard((trainer.name, "gift"))
        return get_pending_visits(read_phone_list(), rematch_flags, item_flags, self._skipped)

    def wants_to_start(self) -> bool:
        if not self.enabled or self.running:
            return False
        hours, _ = get_game_time()
        return should_start_round(
            len(self.pending_visits()),
            hours,
            count_all_balls(),
            read_money(),
            context.config.rematch.poke_balls_minimum,
            self._shopping_possible,
        )

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        if self.running:
            self._last_outcome = outcome

    def run(self, **navigation_options) -> Generator:
        """
        Visits every waiting trainer (closest first), then buys Poké Balls. The caller walks back
        to its spot afterwards.

        :param navigation_options: Passed on to `navigate_to()`, such as `avoid_tiles`.
        """
        self.running = True
        try:
            console.print("[cyan]Starting a rematch round.[/]")
            for _ in range(2 * len(REMATCH_TRAINERS) + 2):
                visit = self._closest_visit()
                if visit is None:
                    break
                if lead_needs_healing():
                    yield from heal_in_pokemon_center(**navigation_options)
                lost = yield from self._visit(visit, **navigation_options)
                if lost:
                    # Blacked out: the party has been healed in the last Pokémon Center, but half the
                    # money is gone. Leave the other trainers for the next round.
                    break
            else:
                console.print("[yellow]The rematch round stopped after too many visits.[/]")
            yield from self._shop(**navigation_options)
            if lead_needs_healing():
                yield from heal_in_pokemon_center(**navigation_options)
            console.print("[cyan]The rematch round is over.[/]")
        finally:
            self.running = False

    def _closest_visit(self) -> Visit | None:
        best: tuple[int, Visit] | None = None
        for visit in self.pending_visits():
            trainer = visit.trainer
            length = path_length_to(
                lambda node, trainer=trainer: is_next_to(node, trainer.map_key, trainer.position),
                avoid_encounters=True,
            )
            if length is None:
                console.print(f"[yellow]{trainer.name} cannot be reached on foot, skipping them for today.[/]")
                self._skip(visit)
                continue
            if best is None or length < best[0]:
                best = (length, visit)
        return best[1] if best is not None else None

    def _skip(self, visit: Visit) -> None:
        if visit.rematch:
            self._skipped.add((visit.trainer.name, "rematch"))
        if visit.gift:
            self._skipped.add((visit.trainer.name, "gift"))

    def _visit(self, visit: Visit, **navigation_options) -> Generator[None, None, bool]:
        """:return: Whether a battle was lost."""
        trainer = visit.trainer
        what = " and the ".join(
            part for part, wanted in (("rematch", visit.rematch), (trainer.gift_name, visit.gift)) if wanted
        )
        console.print(f"[cyan]Visiting {trainer.name} ({map_name_for_key(trainer.map_key)}) for the {what}.[/]")

        talks = int(visit.rematch) + int(visit.gift)
        for _ in range(talks):
            rematch_was_set = flag_is_set(read_rematch_flags(), trainer.rematch_bit)
            self._last_outcome = None
            try:
                yield from talk_to_object(trainer.map_key, trainer.position, trainer.name, **navigation_options)
                yield from wait_until_player_can_move()
            except BotModeError as error:
                console.print(f"[yellow]Could not talk to {trainer.name} ({error}), skipping them for today.[/]")
                self._skip(visit)
                return False

            if self._last_outcome == BattleOutcome.Lost:
                console.print(f"[yellow]Lost the rematch against {trainer.name}, leaving them for today.[/]")
                self._skipped.add((trainer.name, "rematch"))
                return True
            if rematch_was_set:
                if flag_is_set(read_rematch_flags(), trainer.rematch_bit):
                    console.print(
                        f"[yellow]The rematch against {trainer.name} did not happen, skipping it for today.[/]"
                    )
                    self._skip(visit)
                    return False
                console.print(f"[cyan]Won the rematch against {trainer.name}.[/]")
                continue

            if trainer.gift_bit is not None and flag_is_set(read_phone_item_flags(), trainer.gift_bit):
                context.message = f"Could not take {trainer.name}'s {trainer.gift_name}: the bag is full."
                console.print(f"[yellow]{context.message}[/]")
                self._skipped.add((trainer.name, "gift"))
            elif trainer.gift_name is not None:
                console.print(f"[cyan]Got a {trainer.gift_name} from {trainer.name}.[/]")
        return False

    def _shop(self, **navigation_options) -> Generator:
        if not self._shopping_possible:
            return
        config = context.config.rematch
        quantity = balls_to_buy(count_all_balls(), count_poke_balls(), read_money(), config.poke_balls_target)
        if quantity == 0:
            return
        try:
            bought = yield from buy_poke_balls(quantity, **navigation_options)
        except BotModeError as error:
            console.print(f"[yellow]Could not buy Poké Balls ({error}).[/]")
            bought = 0
        if bought == 0:
            console.print("[yellow]Buying Poké Balls is turned off until the bot mode is started again.[/]")
            self._shopping_possible = False


class UsesRematchRound:
    """
    Mixin for hunting modes that do rematch rounds. It lets the battle listener fight trainer
    battles only while a round runs, so that any other trainer battle still stops the bot.
    """

    @property
    def rematch_round(self) -> RematchRound:
        if not hasattr(self, "_rematch_round"):
            self._rematch_round = RematchRound()
        return self._rematch_round

    @property
    def fights_trainer_battles(self) -> bool:
        return self.rematch_round.running

    def on_trainer_battle_ended(self, outcome: BattleOutcome) -> None:
        self.rematch_round.on_trainer_battle_ended(outcome)

    def run_rematch_round(
        self, spot_map: MapKey, spot_coordinates: Coordinates, facing: Direction | None = None
    ) -> Generator:
        """Runs a rematch round and walks back to the hunting spot (and faces `facing` there.)"""
        yield from self.rematch_round.run()
        console.print("[cyan]Walking back to the hunting spot.[/]")
        yield from navigate_to_location(spot_map, spot_coordinates)
        if facing is not None:
            yield from face_direction(facing)
        yield from wait_until_player_can_move()
