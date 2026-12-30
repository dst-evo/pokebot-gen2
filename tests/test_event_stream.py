"""
Tests for the HTTP API's event stream (`/stream_events`): the watcher's thread, subscribing from several
threads, and clients that are too slow. None of them need a ROM.

Run with: python -m unittest tests.test_event_stream
"""

import asyncio
import threading
import time
import unittest
from contextvars import ContextVar
from types import SimpleNamespace
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from modules.context import context
from modules.state_cache import StateCache
from modules.web import http_stream as stream

# Set for requests whose client doesn't read, so that nothing more can be sent to it.
is_blocked: ContextVar[bool] = ContextVar("is_blocked", default=False)


def watcher_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "HTTP event watcher"]


async def wait_until(condition, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


class EventStreamTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(
            mock.patch.object(context, "stats", SimpleNamespace(last_encounter=None, current_shiny_phase=None))
        )
        self.enterContext(mock.patch.object(context, "_current_message", ""))
        self.enterContext(mock.patch.object(context, "state_cache", StateCache()))
        self.enterContext(
            mock.patch.object(context, "emulator", mock.Mock(**{"get_frame_count.return_value": 1}), create=True)
        )
        self.enterContext(mock.patch.object(stream, "console"))
        self.addCleanup(self.assert_nothing_is_left)

    def assert_nothing_is_left(self):
        self.assertTrue(stream.stop_event_stream(timeout=5))
        self.assertEqual([], watcher_threads())
        self.assertEqual([], stream.subscribers)
        self.assertEqual({0}, set(stream.subscriptions.values()))


class TestWatcher(EventStreamTestCase):
    async def test_fast_reconnects_leave_one_watcher_and_one_copy_of_each_event(self):
        most_watchers = 0
        for _ in range(200):
            stream.remove_subscriber(stream.add_subscriber(["Message"]))
            most_watchers = max(most_watchers, len(watcher_threads()))
        self.assertEqual(1, most_watchers)

        subscriber = stream.add_subscriber(["Message"])
        await asyncio.sleep(0.1)
        context.message = "Hello"
        self.assertTrue(await wait_until(lambda: not subscriber.messages.empty()))
        await asyncio.sleep(0.2)
        events = [subscriber.messages.get_nowait() for _ in range(subscriber.messages.qsize())]
        self.assertEqual(['event: Message\ndata: "Hello"'], [event for event in events if "Ping" not in event])

    async def test_the_watcher_rests_without_subscribers_and_goes_on_with_the_next(self):
        with mock.patch.object(stream, "watch_game", wraps=stream.watch_game) as watch_game:
            stream.remove_subscriber(stream.add_subscriber(["Message"]))
            await asyncio.sleep(0.1)
            [thread] = watcher_threads()
            calls = watch_game.call_count
            await asyncio.sleep(0.1)
            self.assertEqual(calls, watch_game.call_count)
            stream.add_subscriber(["Message"])
            self.assertTrue(await wait_until(lambda: watch_game.call_count > calls))
            self.assertEqual([thread], watcher_threads())

    async def test_stopping_does_not_wait_for_a_main_thread_that_has_ended(self):
        waiting = threading.Event()

        def watch_game(stop_event):
            waiting.set()
            stream._wait_for_main_thread(stream.Future(), stop_event)

        with mock.patch.object(stream, "watch_game", watch_game):
            stream.add_subscriber(["Message"])
            self.assertTrue(waiting.wait(5))
            self.assertTrue(await asyncio.to_thread(stream.stop_event_stream, 5))

    async def test_nobody_can_subscribe_while_the_watcher_is_stopping(self):
        release = threading.Event()
        with mock.patch.object(stream, "watch_game", lambda _: release.wait(5)):
            subscriber = stream.add_subscriber(["Message"])
            await asyncio.sleep(0.05)
            self.assertFalse(stream.stop_event_stream(timeout=0.05))
            await asyncio.wait_for(subscriber.closed.wait(), 1)
            with self.assertRaises(stream.EventStreamStoppedError):
                stream.add_subscriber(["Message"])
            release.set()


class TestSubscriptions(EventStreamTestCase):
    async def test_removing_twice_counts_once(self):
        subscriber = stream.add_subscriber(["Party", "Party", "Message"])
        self.assertEqual((1, 1), (stream.subscriptions["Party"], stream.subscriptions["Message"]))
        self.assertTrue(stream.remove_subscriber(subscriber))
        self.assertFalse(stream.remove_subscriber(subscriber))
        self.assertEqual(0, stream.subscriptions["Party"])

    async def test_an_unknown_topic_leaves_nothing_behind(self):
        with self.assertRaises(ValueError):
            stream.add_subscriber(["Party", "Nonsense"])
        self.assertEqual(0, stream.subscriptions["Party"])

    async def test_custom_events_without_a_listener_are_not_kept(self):
        stream.send_custom_http_stream_event("old")
        self.assertTrue(stream.custom_events_queue.empty())

    async def test_adding_removing_and_sending_at_the_same_time(self):
        with mock.patch.object(stream, "watch_game", lambda stop_event: stop_event.wait(0.01)):
            party = stream.add_subscriber(["Party"])
            message = stream.add_subscriber(["Message"])
            finished = threading.Event()
            errors = []

            def send():
                try:
                    while not finished.is_set():
                        stream.send_message(stream.DataSubscription.Party, data=1, event_type="Party")
                        party.messages.get_nowait()
                except Exception as error:
                    errors.append(error)

            loop = asyncio.get_running_loop()

            def add_and_remove():
                # `ThreadSafeEvent` needs a running event loop.
                async def run():
                    for _ in range(300):
                        subscriber = stream.add_subscriber(["Party", "Pokedex"])
                        stream.remove_subscriber(subscriber)

                try:
                    asyncio.run(run())
                except Exception as error:
                    errors.append(error)

            sender = threading.Thread(target=send)
            sender.start()
            await asyncio.gather(*(loop.run_in_executor(None, add_and_remove) for _ in range(4)))
            finished.set()
            sender.join()

        self.assertEqual([], errors)
        self.assertTrue(message.messages.empty())
        self.assertEqual([party, message], stream.subscribers)
        self.assertEqual((1, 0), (stream.subscriptions["Party"], stream.subscriptions["Pokedex"]))
        stream.remove_subscriber(party)
        stream.remove_subscriber(message)


class TestClients(EventStreamTestCase):
    async def asyncSetUp(self):
        self.enterContext(mock.patch.object(stream, "watch_game", lambda stop_event: stop_event.wait(0.01)))
        self.ended_requests = 0

        # How much a real connection takes before it blocks depends on the system.
        for name in ("write", "write_eof"):
            self.enterContext(mock.patch.object(web.StreamResponse, name, self.blockable(name)))

        async def handler(request):
            is_blocked.set("blocked" in request.query)
            try:
                return await stream.event_stream_response(request, stream.add_subscriber(request.query.getall("topic")))
            finally:
                # Also when aiohttp's test server cancels the request, which it does once a client is gone.
                self.ended_requests += 1

        app = web.Application()
        app.router.add_get("/stream_events", handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)

    @staticmethod
    def blockable(name: str):
        send = getattr(web.StreamResponse, name)

        async def send_unless_blocked(*arguments):
            if is_blocked.get():
                await asyncio.Event().wait()
            return await send(*arguments)

        return send_unless_blocked

    async def connect(self, blocked: bool = False):
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port, limit=1024)
        self.addCleanup(writer.close)
        clients = len(stream.subscribers)
        path = "/stream_events?topic=Message" + ("&blocked" if blocked else "")
        writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
        self.assertTrue(await wait_until(lambda: len(stream.subscribers) > clients))
        return reader, writer

    async def test_a_slow_client_is_disconnected_and_the_others_go_on(self):
        slow, _ = await self.connect(blocked=True)
        healthy, _ = await self.connect()
        received = bytearray()

        async def read_all():
            while data := await healthy.read(1 << 20):
                received.extend(data)

        reading = asyncio.create_task(read_all())
        with mock.patch.object(stream, "CLOSE_TIMEOUT_SECONDS", 0.1):
            # A full queue, and one too many.
            for number in range(stream.queue_size + 1):
                self.assertEqual(2, len(stream.subscribers))
                stream.send_message(stream.DataSubscription.Message, data=number, event_type=f"Event{number}")
                self.assertTrue(await wait_until(lambda: f"event: Event{number}\n".encode() in received))
            # Its request ends although it's still in the middle of sending.
            self.assertTrue(await wait_until(lambda: self.ended_requests == 1))
        self.assertEqual(1, len(stream.subscribers))
        self.assertEqual(1, stream.subscriptions["Message"])
        with self.assertRaises((ConnectionError, asyncio.IncompleteReadError)):
            while True:
                await asyncio.wait_for(slow.readexactly(1 << 16), 5)

        # It comes back, and gets new events.
        again, _ = await self.connect()
        stream.send_message(stream.DataSubscription.Message, data="new", event_type="Message")
        self.assertIn(b"event: Message\n", await asyncio.wait_for(again.readuntil(b"event: Message\n"), 5))
        self.assertTrue(await wait_until(lambda: b'data: "new"' in received))
        reading.cancel()

    async def test_a_client_that_leaves_is_forgotten(self):
        _, writer = await self.connect()
        writer.close()
        await writer.wait_closed()

        def ping():
            stream.send_message(None, data=None, event_type="Ping")
            return not stream.subscribers

        self.assertTrue(await wait_until(ping))

    async def test_a_response_that_can_not_start_leaves_no_subscription(self):
        with mock.patch.object(web.StreamResponse, "prepare", side_effect=ConnectionResetError):
            await stream.event_stream_response(mock.Mock(), stream.add_subscriber(["Message"]))
        self.assertEqual([], stream.subscribers)

    async def test_stopping_ends_the_open_requests(self):
        reader, _ = await self.connect()
        await asyncio.to_thread(stream.stop_event_stream)
        self.assertIn(b"text/event-stream", await asyncio.wait_for(reader.read(), 5))


if __name__ == "__main__":
    unittest.main()
