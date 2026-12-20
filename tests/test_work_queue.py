import unittest
from unittest import mock


def _raise_bad_ram():
    raise ValueError("bad RAM")


class TestWorkQueue(unittest.TestCase):
    def setUp(self):
        import modules.main

        modules.main._reported_work_queue_errors.clear()

    def test_a_failing_callback_does_not_stop_the_others(self):
        from modules.main import work_queue, run_work_queue_callbacks

        ran: list[str] = []
        work_queue.put_nowait(_raise_bad_ram)
        work_queue.put_nowait(lambda: ran.append("second"))

        with mock.patch("modules.main.console.print"):
            run_work_queue_callbacks()

        self.assertEqual(["second"], ran)
        self.assertTrue(work_queue.empty())

    def test_the_same_error_is_reported_only_once(self):
        from modules.main import work_queue, run_work_queue_callbacks

        work_queue.put_nowait(_raise_bad_ram)
        work_queue.put_nowait(_raise_bad_ram)

        with mock.patch("modules.main.console.print", new=mock.Mock()) as print_mock:
            run_work_queue_callbacks()

        print_mock.assert_called_once()

    def test_submitted_callbacks_still_return_their_result(self):
        from modules.main import run_work_queue_callbacks, submit_to_work_queue

        future = submit_to_work_queue(lambda: 42)
        run_work_queue_callbacks()

        self.assertEqual(42, future.result(timeout=1))


if __name__ == "__main__":
    unittest.main()
