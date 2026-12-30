"""
Keeping the bag filled with Poké Balls: when to go to the Poké Mart, and what happens if that did not work. The bot then
says why, hunts on, and tries again after a while, with longer and longer breaks in between.
"""

import time
from typing import Generator

from modules.console import console
from modules.context import context
from modules.discord import send_alert
from modules.memory import read_symbol
from modules.modes._interface import BotModeError
from ._catch import POKE_BALL, get_balls
from ._mart import MAX_ITEM_STACK, POKE_BALL_PRICE, buy_poke_balls, count_all_balls, count_poke_balls, read_money
from ._round_memory import RoundMemory

# Slots in the bag's pocket for balls (`MAX_BALLS` in pokecrystal's `constants/item_data_constants.asm`.)
BALL_POCKET_SIZE = 12
# How long to wait after the first, second, ... failure in a row. The last one is used for all further ones.
MINUTES_UNTIL_NEXT_TRY = (10, 30, 120, 360)


def balls_to_buy(balls: int, poke_balls: int, money: int, target: int) -> int:
    """
    :param balls: How many balls the player has in total.
    :param poke_balls: How many of them are Poké Balls (a bag slot holds at most 99.)
    :return: How many Poké Balls to buy to reach `target`.
    """
    return max(0, min(target - balls, money // POKE_BALL_PRICE, MAX_ITEM_STACK - poke_balls))


def wants_to_shop(balls: int, money: int, poke_balls_minimum: int, shopping_possible: bool) -> bool:
    return shopping_possible and balls < poke_balls_minimum and money >= POKE_BALL_PRICE


def has_room_for_poke_balls() -> bool:
    if any(item == POKE_BALL for _, item, _ in get_balls()):
        return count_poke_balls() < MAX_ITEM_STACK
    return read_symbol("wNumBalls", size=1)[0] < BALL_POCKET_SIZE


class Shopping:
    def __init__(self, memory: RoundMemory):
        self._memory = memory
        self.mart_is_reachable = False

    def _is_possible(self) -> bool:
        """:return: Whether a trip to the mart has a chance now."""
        if not self.mart_is_reachable or not has_room_for_poke_balls():
            return False
        wait = self._memory.shop_again_at - time.time()
        # With a longer wait than there can be, the computer's clock has been set back.
        return wait <= 0 or wait > MINUTES_UNTIL_NEXT_TRY[-1] * 60

    def is_needed(self) -> bool:
        """:return: Whether the balls run out and there is a good chance to buy some."""
        minimum = context.config.rematch.poke_balls_minimum
        balls = count_all_balls()
        if balls >= minimum:
            self._memory.has_warned = False
            return False
        if wants_to_shop(balls, read_money(), minimum, self._is_possible()):
            return True
        self.warn_if_balls_run_out()
        return False

    def shop(self, **navigation_options) -> Generator:
        """Buys Poké Balls up to `poke_balls_target`, as far as the money goes. The caller walks back."""
        wanted = balls_to_buy(
            count_all_balls(), count_poke_balls(), read_money(), context.config.rematch.poke_balls_target
        )
        if wanted > 0 and self._is_possible():
            yield from self._buy(wanted, **navigation_options)
        elif wanted > 0:
            self._log_skipped(self._obstacle())
        elif count_all_balls() < context.config.rematch.poke_balls_minimum and read_money() < POKE_BALL_PRICE:
            self._log_skipped("not enough money")
        self.warn_if_balls_run_out()

    def _obstacle(self) -> str:
        """:return: Why `_is_possible()` is false."""
        if not self.mart_is_reachable:
            return "no Poké Mart can be reached on foot"
        if not has_room_for_poke_balls():
            return "the bag has no room for them"
        return "buying them failed a short while ago, the bot will try it again"

    @staticmethod
    def _log_skipped(reason: str) -> None:
        context.stats.trainer_log.log_event("skipped", f"Poké Balls: {reason}")

    def _buy(self, wanted: int, **navigation_options) -> Generator:
        before = count_poke_balls()
        reason = "the clerk did not sell enough of them"
        try:
            yield from buy_poke_balls(wanted, **navigation_options)
        except BotModeError as error:
            reason = str(error).rstrip(".")
        # What is in the bag counts, also if something went wrong after the purchase.
        bought = count_poke_balls() - before
        if bought > 0:
            context.stats.trainer_log.log_event("balls", str(bought))
        if bought >= wanted:
            self._memory.failed_purchases = 0
            self._memory.shop_again_at = 0
        else:
            minutes = MINUTES_UNTIL_NEXT_TRY[min(self._memory.failed_purchases, len(MINUTES_UNTIL_NEXT_TRY) - 1)]
            self._memory.failed_purchases += 1
            self._memory.shop_again_at = time.time() + minutes * 60
            self._log_skipped(reason)
            console.print(
                f"[yellow]Buying Poké Balls did not work ({reason}). The bot tries it again in {minutes} minutes.[/]"
            )
        self._memory.save()

    def warn_if_balls_run_out(self) -> None:
        balls = count_all_balls()
        if self._memory.has_warned or balls >= context.config.rematch.poke_balls_minimum:
            return
        self._memory.has_warned = True
        self._memory.save()
        if not self.mart_is_reachable:
            reason = "no Poké Mart can be reached on foot"
        elif not has_room_for_poke_balls():
            reason = "the bag has no room for Poké Balls"
        elif read_money() < POKE_BALL_PRICE:
            reason = "there is no money left"
        elif self._memory.failed_purchases > 0:
            reason = "buying more did not work, the bot will try it again"
        else:
            # The money was only enough for a few.
            reason = "there was not enough money for more"
        message = f"Only {balls} balls are left: {reason}."
        context.message = message
        console.print(f"[bold yellow]{message}[/]")
        send_alert(f"⚠️ {message}")
