"""
Tests for how messages get to Discord. They need no ROM and no network connection, except to this computer.

Run with: python -m unittest tests.test_discord
"""

import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from requests.exceptions import ConnectionError

from modules import discord, discord_sender
from modules.discord import DiscordMessage, DiscordMessageEmbed

SECRET = "https://example.invalid/secret-token"


def message(content: str, url: str = SECRET, **kwargs) -> DiscordMessage:
    return DiscordMessage(webhook_url=url, content=content, **kwargs)


class TestSender(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(discord_sender, "PAUSES_BETWEEN_TRIES", (0.02, 0.02)))
        self.output = self.enterContext(mock.patch.object(discord_sender, "console")).print
        self.sent: list[str] = []
        self.outcomes: list = []

        self.sender = discord_sender.DiscordSender(self.post)
        self.addCleanup(self.sender.close, 0)

    def post(self, sent: DiscordMessage):
        self.sent.append(sent.content)
        outcome = self.outcomes.pop(0) if self.outcomes else 204
        if isinstance(outcome, Exception):
            raise outcome
        status, headers = outcome if isinstance(outcome, tuple) else (outcome, {})
        return SimpleNamespace(status_code=status, headers=headers)

    def deliver(self, *messages: DiscordMessage):
        for entry in messages:
            self.sender.send(entry)
        self.assertTrue(self.sender.flush(10))

    def test_messages_keep_their_order(self):
        self.deliver(*(message(str(number)) for number in range(20)))
        self.assertEqual([str(number) for number in range(20)], self.sent)
        self.output.assert_not_called()

    def test_client_errors_are_not_tried_again(self):
        self.outcomes = [404]
        self.deliver(message("a"), message("b"))
        self.assertEqual(["a", "b"], self.sent)
        self.assertIn("HTTP 404", self.output.call_args.args[0])

    def test_other_errors_are_tried_a_few_times(self):
        for failure in (500, ConnectionError(f"no route to {SECRET}")):
            with self.subTest(failure):
                self.sent.clear()
                self.output.reset_mock()
                self.outcomes = [failure] * 3
                self.deliver(message("a"), message("b"))
                self.assertEqual(["a", "a", "a", "b"], self.sent)
                self.output.assert_called_once()

    def test_no_output_contains_the_address(self):
        self.outcomes = [ConnectionError(SECRET)] * 3 + [ValueError(SECRET), 404]
        self.deliver(message("a"), message("b"), message("c"))
        self.assertEqual(3, self.output.call_count)
        self.assertNotIn("secret", str(self.output.call_args_list))
        self.assertNotIn("secret", repr(message("a")))

    def test_an_unexpected_error_does_not_stop_the_next_message(self):
        self.outcomes = [ValueError("bad payload")]
        self.deliver(message("a"), message("b"))
        self.assertEqual(["a", "b"], self.sent)

    def test_rate_limits_are_waited_out_and_are_not_failures(self):
        self.outcomes = [(429, {"Retry-After": "0.1"})] * 4
        started = time.monotonic()
        self.deliver(message("a"))
        self.assertGreater(time.monotonic() - started, 0.4)
        self.assertEqual(["a"] * 5, self.sent)
        self.output.assert_not_called()

    def test_strange_rate_limits(self):
        for header, expected in (("", 5.25), ("soon", 5.25), ("nan", 5), ("-1", 5), ("1e9", 3600.25)):
            with self.subTest(header):
                response = SimpleNamespace(headers={"Retry-After": header})
                self.assertEqual(expected, discord_sender._retry_after(response))

    def test_a_slow_webhook_does_not_hold_up_another(self):
        release = threading.Event()
        self.addCleanup(release.set)
        healthy = threading.Event()

        def post(sent):
            if sent.webhook_url == "slow":
                release.wait(30)
            else:
                healthy.set()
            return SimpleNamespace(status_code=204, headers={})

        self.sender._post = post
        self.sender.send(message("a", "slow"))
        self.sender.send(message("b", "healthy"))
        self.assertTrue(healthy.wait(5))

    def test_urgent_messages_go_first(self):
        # The first message waits for its picture, which never comes.
        with mock.patch.object(discord_sender, "SECONDS_TO_WAIT_FOR_PICTURES", 1):
            self.sender.send(message("picture", image=Path("missing.png")))
            self.sender.send(message("next"))
            time.sleep(0.1)
            self.sender.send(message("stopped", is_urgent=True))
            self.assertTrue(self.sender.flush(10))
        self.assertEqual(["stopped", "picture", "next"], self.sent)

    def test_urgent_messages_are_tried_until_they_arrive(self):
        self.outcomes = [500] * 6
        delivered = mock.Mock()
        self.deliver(message("stopped", is_urgent=True, on_delivered=delivered))
        self.assertEqual(7, len(self.sent))
        delivered.assert_called_once_with()

    def test_closing_sends_what_is_left_but_does_not_wait_for_long_pauses(self):
        with mock.patch.object(discord_sender, "PAUSES_BETWEEN_TRIES", (600,)):
            self.outcomes = [500]
            self.sender.send(message("a"))
            self.sender.send(message("b", delay=600))
            started = time.monotonic()
            self.assertTrue(self.sender.close(5))
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual("b", self.sent[-1])

    def test_too_many_messages_drop_the_oldest(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.sender._post = lambda sent: release.wait(30)
        with mock.patch.object(discord_sender, "MAX_WAITING_MESSAGES", 5):
            for number in range(20):
                self.sender.send(message(str(number)))
        self.assertLessEqual(len(self.sender._destinations[SECRET]), 5)
        self.assertEqual("19", self.sender._destinations[SECRET].messages[-1].content)
        self.output.assert_called_once()

    def test_urgent_messages_are_limited_too_but_go_last(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.sender._post = lambda sent: release.wait(30)

        def waiting() -> list[str]:
            destination = self.sender._destinations[SECRET]
            return [waiting.content for waiting in (*destination.urgent, *destination.messages)]

        self.sender.send(message("being sent", is_urgent=True))
        with self.sender._changed:
            self.assertTrue(
                self.sender._changed.wait_for(lambda: not self.sender._destinations[SECRET].urgent, timeout=10)
            )
        with mock.patch.object(discord_sender, "MAX_WAITING_MESSAGES", 5):
            for number in range(5):
                self.sender.send(message(f"ordinary {number}"))
            for number in range(3):
                self.sender.send(message(f"urgent {number}", is_urgent=True))
            self.assertEqual(["urgent 0", "urgent 1", "urgent 2", "ordinary 3", "ordinary 4"], waiting())
            for number in range(3, 10):
                self.sender.send(message(f"urgent {number}", is_urgent=True))
            newest = [f"urgent {number}" for number in range(5, 10)]
            self.assertEqual(newest, waiting())
            # An ordinary one does not push out an urgent one.
            self.sender.send(message("ordinary"))
            self.assertEqual(newest, waiting())


class TestSend(unittest.TestCase):
    def test_the_global_webhook_and_delay_are_the_default(self):
        with (
            mock.patch.object(discord, "context") as context,
            mock.patch.object(discord.discord_sender, "send") as send,
        ):
            context.config.discord.global_webhook_url = ""
            discord.discord_send(DiscordMessage(content="nowhere"))
            send.assert_not_called()
            context.config.discord.global_webhook_url = "global"
            context.config.discord.delay = 7
            discord.discord_send(DiscordMessage(content="a"))
            discord.discord_send(DiscordMessage(content="b", is_urgent=True))
        first, second = (call.args[0] for call in send.call_args_list)
        self.assertEqual(("global", 7), (first.webhook_url, first.delay))
        self.assertEqual(0, second.delay)


class TestRequest(unittest.TestCase):
    """What really goes over the wire, to a stand-in for Discord on this computer."""

    def test_pictures_and_the_time_of_the_event(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "a.png").write_bytes(b"thumbnail bytes")
        (folder / "a.gif").write_bytes(b"gif bytes")
        embed = DiscordMessageEmbed(title="Shiny", thumbnail=folder / "a.png", image=folder / "a.gif")
        event = message(
            "found",
            f"http://127.0.0.1:{server.server_port}/",
            embed=embed,
            created_at=datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc),
        )
        with mock.patch.object(discord, "context") as context:
            context.config.discord.bot_id = "Bot"
            context.rom.game_name = "Crystal"
            # Twice, because a second try has to include the pictures as well.
            for _ in range(2):
                self.assertEqual(200, discord._post_message(event).status_code)
        for body in requests:
            self.assertIn(b"thumbnail bytes", body)
            self.assertIn(b"gif bytes", body)
            start = body.index(b'{"')
            payload, _ = json.JSONDecoder().raw_decode(body[start:].decode("latin-1"))
            (sent,) = payload["embeds"]
            self.assertEqual("attachment://embed.gif", sent["image"]["url"])
            self.assertTrue(sent["timestamp"].startswith("2026-01-02T03:04"))


class TestRichPresence(unittest.TestCase):
    def run_loop(self, clients: list, rounds: int) -> tuple[list, mock.Mock]:
        """Runs `rounds` updates. :return: The pauses in between, and the mock for the output."""
        pauses = []
        stop = mock.Mock()
        stop.is_set.side_effect = lambda: len(pauses) >= rounds
        stop.wait.side_effect = pauses.append
        with (
            mock.patch.object(discord, "Presence", side_effect=clients),
            mock.patch.object(discord, "context"),
            mock.patch.object(discord, "console") as console,
            mock.patch("modules.main.submit_to_work_queue", side_effect=RuntimeError),
        ):
            discord.discord_rich_presence_loop(stop)
        return pauses, console.print

    def test_discord_that_is_started_later_and_restarted(self):
        absent = [mock.Mock(**{"connect.side_effect": ConnectionRefusedError()}) for _ in range(6)]
        first = mock.Mock(**{"update.side_effect": [None, BrokenPipeError()]})
        second = mock.Mock()
        pauses, output = self.run_loop([*absent, first, second], 9)
        self.assertEqual([30, 60, 120, 240, 300, 300, 15, 30, 15], pauses)
        self.assertEqual(2, output.call_count)
        first.sock_writer.close.assert_called_once()
        button = second.update.call_args.kwargs["buttons"][0]
        self.assertEqual("https://github.com/dst-evo/pokebot-gen2", button["url"])


if __name__ == "__main__":
    unittest.main()
