import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPOSITORY = Path(__file__).resolve().parent.parent

# A bot without a game: a real `run_until_the_end()` with a stand-in for the emulator.
PRELUDE = """
import sys, threading, time
sys.path.insert(0, {repository!r})
from pathlib import Path
import modules.shutdown as shutdown
from modules.context import context

class Emulator:
    saved = released = 0
    def reset_held_buttons(self): pass
    def save_before_exit(self): report("saved")
    def release(self): report("released")

def report(text):
    with open({log!r}, "a") as file:
        file.write(text + "\\n")

context.emulator = Emulator()
"""


class BotProcess(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.folder / "log"

    def start(self, code: str, **options) -> subprocess.Popen:
        prelude = PRELUDE.format(repository=str(REPOSITORY), log=str(self.log))
        process = subprocess.Popen(
            [sys.executable, "-c", prelude + textwrap.dedent(code)],
            **{"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **options},
        )
        self.addCleanup(process.kill)
        return process

    def wait_for_log(self, text: str) -> None:
        deadline = time.monotonic() + 30
        while text not in self.reported():
            self.assertLess(time.monotonic(), deadline, f"{text} has not been reported")
            time.sleep(0.02)

    def reported(self) -> list[str]:
        return self.log.read_text().split() if self.log.exists() else []


class TestEndOfTheProcess(BotProcess):
    def test_a_fatal_error_ends_the_process_although_threads_refuse_to(self):
        process = self.start("""
            shutdown.SECONDS_FOR_WORKERS = 1
            shutdown.stop_workers.__defaults__ = (1,)
            threading.Thread(target=lambda: time.sleep(600)).start()
            shutdown.on_shutdown("Stuck", lambda seconds: time.sleep(600))
            def loop():
                raise shutdown.FatalError("broken")
            shutdown.run_until_the_end(loop)
            """)
        self.assertEqual(1, process.wait(30))
        self.assertEqual(["saved", "released"], self.reported())

    def test_any_other_error_ends_with_an_error_code_too(self):
        process = self.start("shutdown.run_until_the_end(lambda: 1 / 0)")
        self.assertEqual(1, process.wait(30))
        self.assertEqual(["saved", "released"], self.reported())

    def test_a_position_that_cannot_be_saved_is_an_error(self):
        process = self.start("""
            def fail(): raise OSError("disk full")
            context.emulator.save_before_exit = fail
            shutdown.request_stop()
            shutdown.run_until_the_end(shutdown.raise_if_requested)
            """)
        self.assertEqual(1, process.wait(30))
        self.assertEqual(["released"], self.reported())

    def test_a_clean_up_that_hangs_is_cut_short(self):
        process = self.start("""
            shutdown.SECONDS_TO_STOP = 1
            context.emulator.save_before_exit = lambda: time.sleep(600)
            shutdown.run_until_the_end(lambda: None)
            """)
        self.assertEqual(1, process.wait(30))


@unittest.skipIf(os.name == "nt", "Windows has no SIGTERM")
class TestSigterm(BotProcess):
    LOOP = """
        import signal
        signal.signal(signal.SIGTERM, lambda *_: shutdown.request_stop())
        def loop():
            while True:
                shutdown.raise_if_requested()
                frame()
        """

    def run_loop(self, frame: str, **options) -> subprocess.Popen:
        code = textwrap.dedent(self.LOOP) + textwrap.dedent(frame) + "\nshutdown.run_until_the_end(loop)\n"
        process = self.start(code, **options)
        self.wait_for_log("running")
        return process

    def test_repeated_signals_clean_up_once(self):
        process = self.run_loop("""
            def frame():
                report("running")
                time.sleep(0.01)
            """)
        for _ in range(5):
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        self.assertEqual(0, process.wait(30))
        self.assertEqual(["saved", "released"], [line for line in self.reported() if line != "running"])

    def test_a_signal_does_not_interrupt_a_file_that_is_being_written(self):
        process = self.run_loop("""
            def frame():
                report("running")
                time.sleep(0.5)
                report("written")
            """)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(0, process.wait(30))
        self.assertEqual("written", self.reported()[-3])

    def test_a_signal_while_nobody_reads_the_output(self):
        read_end, write_end = os.pipe()
        process = self.run_loop(
            """
            def frame():
                report("running")
                time.sleep(0.01)
            """,
            stdout=write_end,
            stderr=write_end,
        )
        os.close(write_end)
        os.close(read_end)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(0, process.wait(30))
        self.assertEqual(["saved", "released"], self.reported()[-2:])

    def test_a_signal_while_the_stats_database_is_locked(self):
        from modules.stats import StatsDatabase

        profile = SimpleNamespace(path=self.folder)
        with mock.patch("modules.stats.console.print"):
            StatsDatabase(profile)._connection.close()
        other_program = sqlite3.connect(self.folder / "stats.db", isolation_level=None)
        self.addCleanup(other_program.close)
        process = self.run_loop(f"""
            from types import SimpleNamespace
            from modules.stats import StatsDatabase
            context.stats = StatsDatabase(SimpleNamespace(path=Path({str(self.folder)!r})))
            while not Path({str(self.folder / "locked")!r}).exists():
                report("running")
                time.sleep(0.02)
            def frame():
                report("waiting")
                context.stats._wait_for_lock(lambda: context.stats._connection.execute("BEGIN IMMEDIATE"))
                report("written")
            """)
        other_program.execute("BEGIN IMMEDIATE")
        (self.folder / "locked").touch()
        self.wait_for_log("waiting")
        time.sleep(0.5)
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        process.wait(30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertNotIn("written", self.reported())
        self.assertEqual(["saved", "released"], self.reported()[-2:])


class TestLockedDatabase(unittest.TestCase):
    def setUp(self):
        from modules.stats import StatsDatabase

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch("modules.stats.console.print"))
        self.stats = StatsDatabase(SimpleNamespace(path=folder))
        self.addCleanup(self.stats._connection.close)
        self.other_program = sqlite3.connect(folder / "stats.db", isolation_level=None, check_same_thread=False)
        self.addCleanup(self.other_program.close)
        self.other_program.execute("BEGIN IMMEDIATE")

    def begin(self):
        self.stats._wait_for_lock(lambda: self.stats._connection.execute("BEGIN IMMEDIATE"))

    def test_a_lock_that_stays_is_fatal(self):
        from modules.shutdown import FatalError

        with mock.patch("modules.stats.LOCK_TIMEOUT", 1), self.assertRaises(FatalError):
            self.begin()

    def test_a_lock_that_goes_away_is_waited_for(self):
        timer = threading.Timer(1.5, lambda: self.other_program.execute("ROLLBACK"))
        timer.start()
        self.addCleanup(timer.join)
        self.begin()
        self.assertTrue(self.stats._connection.in_transaction)
        self.assertEqual((30_000,), self.stats._connection.execute("PRAGMA busy_timeout").fetchone())
        self.stats.roll_back()
        self.assertFalse(self.stats._connection.in_transaction)


class TestWorkers(unittest.TestCase):
    def setUp(self):
        import modules.shutdown

        self.shutdown = modules.shutdown
        self.enterContext(mock.patch.dict(modules.shutdown._workers, clear=True))

    def test_they_share_one_deadline(self):
        release = threading.Event()
        self.addCleanup(release.set)
        stopped = []
        for name in ("one", "two", "three"):
            self.shutdown.on_shutdown(name, lambda seconds: release.wait(30))
        self.shutdown.on_shutdown("quick", stopped.append)
        started = time.monotonic()
        self.assertEqual(["one", "two", "three"], self.shutdown.stop_workers(0.5))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual([0.5], stopped)

    def test_a_worker_that_fails_to_stop_does_not_matter(self):
        self.shutdown.on_shutdown("broken", mock.Mock(side_effect=ValueError))
        with mock.patch("modules.shutdown.print_if_possible") as output:
            self.assertEqual([], self.shutdown.stop_workers(5))
        output.assert_called_once()

    def test_background_jobs_are_waited_for(self):
        done = []
        self.shutdown.run_until_done("job", lambda: (time.sleep(0.2), done.append(True)))
        self.assertEqual([], self.shutdown.stop_workers(10))
        self.assertEqual([True], done)


class TestFrameConsumer(unittest.TestCase):
    def test_errors_do_not_reach_the_main_loop_and_lead_to_longer_breaks(self):
        from modules.main import FrameConsumer

        callback = mock.Mock(side_effect=ValueError("broken"))
        consumer = FrameConsumer("The stream", callback)
        with mock.patch("modules.main.console.print") as output, mock.patch("modules.main.time.monotonic") as clock:
            for second in range(8):
                clock.return_value = 100 + second
                consumer.on_frame(None)
            # At 100, 101, 103 and 107.
            self.assertEqual(4, callback.call_count)
            output.assert_called_once()
            callback.side_effect = None
            clock.return_value = 200
            consumer.on_frame(None)
            consumer.on_frame(None)
        self.assertEqual(6, callback.call_count)

    def test_fatal_errors_are_not_held_back(self):
        from modules.main import FrameConsumer
        from modules.shutdown import FatalError

        with self.assertRaises(FatalError):
            FrameConsumer("The stream", mock.Mock(side_effect=FatalError("broken"))).on_frame(None)


class TestRequestsAndTheMainLoop(unittest.TestCase):
    def tearDown(self):
        from modules.main import cancel_work_queue

        cancel_work_queue()

    def test_a_flood_of_requests_is_spread_over_frames(self):
        from modules.main import run_work_queue_callbacks, submit_to_work_queue, work_queue

        for _ in range(50):
            submit_to_work_queue(lambda: time.sleep(0.002))
        started = time.perf_counter()
        run_work_queue_callbacks(0.005)
        self.assertLess(time.perf_counter() - started, 0.05)
        self.assertGreater(work_queue.qsize(), 30)

    def test_a_request_that_waited_too_long_is_not_run_later(self):
        from modules.main import run_work_queue_callbacks
        from modules.web import http

        callback = mock.Mock()
        with mock.patch.object(http, "WORK_QUEUE_TIMEOUT", 0.05), self.assertRaises(http.web.HTTPServiceUnavailable):
            asyncio.run(http._run_via_work_queue(callback))
        run_work_queue_callbacks()
        callback.assert_not_called()

    def test_waiting_requests_are_told_when_the_bot_ends(self):
        from modules.main import cancel_work_queue
        from modules.web import http

        async def request():
            asyncio.get_running_loop().call_later(0.05, cancel_work_queue)
            await http._run_via_work_queue(mock.Mock())

        with self.assertRaises(http.web.HTTPServiceUnavailable):
            asyncio.run(request())


if __name__ == "__main__":
    unittest.main()
