"""
Sends messages to Discord webhooks in the background.

Every webhook has a queue and a thread of its own, so one that is slow or gone does not hold up the others. Messages
of one webhook go out in the order in which they came in, except that urgent ones (the bot has stopped) go first,
even while another message waits for its picture or for its next try.

A webhook's address works like a password. It must not show up in any output, and neither may exceptions of
`requests`, because they contain it.
"""

import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Callable

from requests.exceptions import RequestException

from modules.console import console

if TYPE_CHECKING:
    from modules.discord import DiscordMessage
    from requests import Response

MAX_WAITING_MESSAGES = 200
MAX_SENDING_AT_ONCE = 4
# Seconds between the tries of a message. It is given up after the last one, unless it is urgent.
PAUSES_BETWEEN_TRIES = (5, 15, 60, 180)
SECONDS_TO_WAIT_FOR_PICTURES = 5
LONGEST_RATE_LIMIT = 3600


class DiscordSender:
    def __init__(self, post: "Callable[[DiscordMessage], Response]"):
        """:param post: Sends a message once, and gives up by itself after a few seconds."""
        self._post = post
        self._changed = threading.Condition()
        self._destinations: dict[str, _Destination] = {}
        self._sending = threading.BoundedSemaphore(MAX_SENDING_AT_ONCE)
        self._closes_at: float | None = None
        self.dropped = 0

    def send(self, message: "DiscordMessage") -> None:
        with self._changed:
            if self._closes_at is not None:
                return
            if sum(len(destination) for destination in self._destinations.values()) >= MAX_WAITING_MESSAGES:
                if not self._make_room(message.is_urgent):
                    return
            destination = self._destinations.get(message.webhook_url)
            if destination is None:
                destination = _Destination(self)
                self._destinations[message.webhook_url] = destination
            destination.add(message)
            self._changed.notify_all()

    def _make_room(self, is_urgent: bool) -> bool:
        """
        Drops the oldest message. An urgent one only goes if nothing else is waiting, and only for another urgent one.

        :return: Whether there is room now.
        """
        self.dropped += 1
        if self.dropped == 1:
            console.print("[bold red]Discord Warning:[/] [red]Too many messages are waiting, some are dropped.[/]")
        queues = [destination.messages for destination in self._destinations.values() if destination.messages]
        if not queues and is_urgent:
            queues = [destination.urgent for destination in self._destinations.values() if destination.urgent]
        if not queues:
            return False
        min(queues, key=lambda queue: queue[0].created_at).popleft()
        return True

    def flush(self, timeout: float | None = None) -> bool:
        """:return: Whether everything has been sent (or given up) in time."""

        def is_done() -> bool:
            return not any(len(destination) or destination.is_busy for destination in self._destinations.values())

        with self._changed:
            return self._changed.wait_for(is_done, timeout)

    def close(self, seconds: float) -> bool:
        """Sends what is waiting, as far as that is possible in this time. Nothing new is accepted."""
        with self._changed:
            self._closes_at = time.monotonic() + seconds
            self._changed.notify_all()
        return self.flush(seconds)


class _Destination:
    """One webhook. Everything but `_work()` is called with the sender's lock held."""

    def __init__(self, sender: DiscordSender):
        self._sender = sender
        self._changed = sender._changed
        self.messages: "deque[DiscordMessage]" = deque()
        self.urgent: "deque[DiscordMessage]" = deque()
        self.is_busy = False
        self._has_thread = False
        self._not_before = 0.0

    def __len__(self) -> int:
        return len(self.messages) + len(self.urgent)

    def add(self, message: "DiscordMessage") -> None:
        (self.urgent if message.is_urgent else self.messages).append(message)
        if not self._has_thread:
            self._has_thread = True
            threading.Thread(target=self._work, name="Discord", daemon=True).start()

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: len(self))
                message = (self.urgent or self.messages).popleft()
                self.is_busy = True
            try:
                self._deliver(message)
            except Exception as error:
                # Not the error's text, it may contain the address of the webhook.
                console.print(f"[red]Discord message failed ({type(error).__name__}). Continuing with the next.[/]")
            finally:
                with self._changed:
                    self.is_busy = False
                    self._changed.notify_all()

    def _deliver(self, message: "DiscordMessage") -> None:
        self._wait(message, SECONDS_TO_WAIT_FOR_PICTURES, until=message.has_all_pictures)
        self._wait(message, message.delay or 0)
        tries = 0
        while True:
            self._wait(message, self._not_before - time.monotonic())
            status = self._try(message)
            if status is not None and status < 400:
                if message.on_delivered is not None:
                    message.on_delivered()
                return
            if status is not None and status < 500 and status != 429:
                # A client error (deleted webhook, bad token, malformed payload) will not go away by trying again.
                self._warn(f"Discord refused the message (HTTP {status}). Check the webhook URL in discord.yml.")
                return
            if status == 429:
                # `_try()` has noted how long to wait. That says nothing about the message.
                pause = 0
            else:
                pause = PAUSES_BETWEEN_TRIES[min(tries, len(PAUSES_BETWEEN_TRIES) - 1)]
                tries += 1
            if self._is_out_of_time(max(pause, self._not_before - time.monotonic())):
                return
            if tries > len(PAUSES_BETWEEN_TRIES) and not message.is_urgent:
                self._warn(f"Could not send the message to Discord after {tries} attempts.")
                return
            self._wait(message, pause)

    def _try(self, message: "DiscordMessage") -> int | None:
        """:return: The HTTP status, or `None` if there was no answer."""
        try:
            with self._sender._sending:
                response = self._sender._post(message)
        except (RequestException, OSError):
            return None
        if response.status_code == 429:
            self._not_before = time.monotonic() + _retry_after(response)
        return response.status_code

    def _wait(self, message: "DiscordMessage", seconds: float, until: Callable[[], bool] | None = None) -> None:
        """Waits, but sends urgent messages meanwhile. When the bot ends, only the limits of Discord matter."""
        deadline = time.monotonic() + seconds
        while (until is None or not until()) and (remaining := deadline - time.monotonic()) > 0:
            with self._changed:
                if self._sender._closes_at is not None and time.monotonic() >= self._not_before:
                    return
                if not self.urgent or message.is_urgent:
                    self._changed.wait(min(remaining, 0.25 if until is not None else remaining))
                urgent = self.urgent.popleft() if self.urgent and not message.is_urgent else None
            if urgent is not None:
                self._deliver(urgent)

    def _is_out_of_time(self, pause: float) -> bool:
        closes_at = self._sender._closes_at
        return closes_at is not None and time.monotonic() + pause >= closes_at

    @staticmethod
    def _warn(text: str) -> None:
        console.print(f"[bold red]Discord Warning:[/] [red]{text}[/]")


def _retry_after(response: "Response") -> float:
    try:
        seconds = float(response.headers.get("Retry-After", ""))
    except ValueError:
        seconds = 5.0
    # `nan` and negative numbers would end up as no wait at all.
    return min(LONGEST_RATE_LIMIT, seconds) + 0.25 if seconds >= 0 else 5.0
