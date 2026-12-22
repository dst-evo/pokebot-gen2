"""
Tests for how the Discord sender (modules/discord.py) retries a webhook call that failed.
These do not need a ROM or a network connection.

Run with: python -m unittest tests.test_discord
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from requests.exceptions import ConnectionError


def fake_webhook_class(outcomes: list):
    """
    A stand-in for `DiscordWebhook` whose `execute()` goes through `outcomes` one by one (the last one
    repeats): an int is returned as the response's status code, an exception is raised.

    A loop that retries without ever awaiting would block the event loop, so `asyncio.wait_for()`
    could not stop it. To make such a regression fail instead of hang, `execute()` gives up
    after `MAX_CALLS` calls.
    """

    class FakeWebhook:
        MAX_CALLS = 10
        calls = 0

        def __init__(self, **kwargs):
            pass

        def execute(self):
            if FakeWebhook.calls >= FakeWebhook.MAX_CALLS:
                raise AssertionError(f"execute() was called more than {FakeWebhook.MAX_CALLS} times")
            outcome = outcomes[min(FakeWebhook.calls, len(outcomes) - 1)]
            FakeWebhook.calls += 1
            if isinstance(outcome, BaseException):
                raise outcome
            return SimpleNamespace(status_code=outcome)

    return FakeWebhook


class TestDiscordRetries(unittest.IsolatedAsyncioTestCase):
    async def send(self, outcomes: list):
        from modules.discord import DiscordMessage, _process_message

        webhook_class = fake_webhook_class(outcomes)
        sleep = mock.AsyncMock()
        with (
            mock.patch("modules.discord.DiscordWebhook", webhook_class),
            mock.patch("modules.discord.asyncio.sleep", sleep),
            mock.patch("modules.discord.console") as console,
        ):
            message = DiscordMessage(
                webhook_url="https://example.invalid/x", content="hi", embed=None, image=None, delay=None
            )
            await asyncio.wait_for(_process_message(message), timeout=5)
        return webhook_class.calls, sleep, console

    async def test_unexpected_failure_does_not_stop_next_delivery(self):
        from modules import discord

        queue = asyncio.Queue()
        messages = [object(), object()]
        for message in messages:
            queue.put_nowait(message)
        with (
            mock.patch.object(discord, "_message_queue", queue),
            mock.patch.object(discord, "_process_message", side_effect=[ValueError("bad payload"), None]) as send,
            mock.patch.object(discord, "console") as console,
        ):
            task = asyncio.create_task(discord._handle_message_queue())
            try:
                await asyncio.wait_for(queue.join(), timeout=2)
                self.assertEqual(send.await_args_list, [mock.call(m) for m in messages])
                self.assertFalse(task.done())
                console.print.assert_called_once()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_success_sends_once(self):
        calls, _, console = await self.send([200])
        self.assertEqual(calls, 1)
        console.print.assert_not_called()

    async def test_client_error_is_not_retried(self):
        calls, sleep, console = await self.send([404])
        self.assertEqual(calls, 1)
        sleep.assert_not_awaited()
        console.print.assert_called_once()
        self.assertIn("HTTP 404", console.print.call_args.args[0])

    async def test_server_error_gives_up_after_three_attempts(self):
        calls, sleep, console = await self.send([500])
        self.assertEqual(calls, 3)
        self.assertGreaterEqual(sleep.await_count, 2)
        console.print.assert_called_once()
        self.assertIn("after 3 attempts", console.print.call_args.args[0])

    async def test_connection_error_gives_up_after_three_attempts(self):
        calls, _, console = await self.send([ConnectionError("no network")])
        self.assertEqual(calls, 3)
        console.print.assert_called_once()

    async def test_server_error_then_success(self):
        calls, _, console = await self.send([500, 204])
        self.assertEqual(calls, 2)
        console.print.assert_not_called()


if __name__ == "__main__":
    unittest.main()
