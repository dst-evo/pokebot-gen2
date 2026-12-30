import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from obsws_python.error import OBSSDKRequestError, OBSSDKTimeoutError

from modules.built_in_plugins import obs


class FakeObs:
    """Takes the place of `obs.ReqClient`: `connect()` is called for each connection, `replay()` for each request."""

    def __init__(self):
        self.connections = 0
        self.connect = mock.Mock()
        self.replay = mock.Mock()
        self.disconnected = mock.Mock()

    def client(self, **kwargs):
        self.connections += 1
        self.connect()
        return SimpleNamespace(
            save_replay_buffer=self.replay,
            disconnect=self.disconnected,
            get_version=lambda: SimpleNamespace(supported_image_formats=["png"]),
            get_video_settings=lambda: SimpleNamespace(base_width=2, base_height=2),
            get_current_program_scene=lambda: SimpleNamespace(current_program_scene_name="Game"),
            get_source_screenshot=lambda **_: SimpleNamespace(image_data="data:image/png;base64,UE5H"),
        )


class TestObsWorker(unittest.TestCase):
    def setUp(self):
        self.obs = FakeObs()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.context = self.enterContext(mock.patch.object(obs, "context"))
        self.context.profile.path = self.folder
        self.context.config.obs.discord_webhook_url = None
        self.output = self.enterContext(mock.patch.object(obs, "console")).print
        self.enterContext(mock.patch.object(obs.obs, "ReqClient", self.obs.client))
        self.enterContext(mock.patch.object(obs, "on_shutdown"))
        self.enterContext(mock.patch.object(obs.ObsWorker, "FIRST_BREAK", 0.02))
        self.worker = obs.ObsWorker()
        self.addCleanup(self.worker.stop)

    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def test_obs_that_is_started_later(self):
        self.obs.connect.side_effect = [ConnectionRefusedError(), ConnectionRefusedError(), None]
        self.worker.start()
        self.worker.add(obs.SAVE_REPLAY_BUFFER)
        self.wait_for(lambda: self.obs.replay.called)
        self.assertEqual(3, self.obs.connections)
        # The problem once, and that it is over.
        self.assertEqual(2, self.output.call_count)

    def test_a_restart_of_obs_does_not_lose_the_request(self):
        self.obs.replay.side_effect = [BrokenPipeError(), None]
        self.worker.start()
        self.worker.add(obs.SAVE_REPLAY_BUFFER)
        self.wait_for(lambda: self.obs.replay.call_count == 2)
        self.assertEqual(2, self.obs.connections)
        self.obs.disconnected.assert_called_once()

    def test_a_request_that_always_fails_is_tried_twice(self):
        self.obs.replay.side_effect = OBSSDKTimeoutError()
        self.worker.start()
        self.worker.add(obs.SAVE_REPLAY_BUFFER)
        self.wait_for(lambda: self.obs.connections == 3)
        time.sleep(0.1)
        self.assertEqual(2, self.obs.replay.call_count)

    def test_a_refused_request_does_not_affect_the_next(self):
        self.obs.replay.side_effect = OBSSDKRequestError("SaveReplayBuffer", 501, "not [active]")
        self.worker.start()
        self.worker.add(obs.SAVE_REPLAY_BUFFER)
        self.worker.add(obs.SAVE_SCREENSHOT)
        self.wait_for(lambda: list(self.folder.glob("screenshots/obs/*.png")))
        self.assertEqual(1, self.obs.connections)
        (picture,) = self.folder.glob("screenshots/obs/*.png")
        self.wait_for(lambda: picture.stat().st_size)
        self.assertEqual(b"PNG", picture.read_bytes())

    def test_old_requests_are_skipped(self):
        with mock.patch.object(obs.ObsWorker, "SECONDS_UNTIL_TOO_LATE", 0.01):
            self.worker.add(obs.SAVE_REPLAY_BUFFER)
            time.sleep(0.05)
            self.worker.start()
            self.wait_for(lambda: self.output.called)
        self.obs.replay.assert_not_called()

    def test_a_delay_does_not_hold_up_other_requests(self):
        done = threading.Event()
        self.obs.replay.side_effect = done.set
        self.worker.start()
        self.worker.add(obs.SAVE_REPLAY_BUFFER, delay=0.5)
        self.worker.add(obs.SAVE_SCREENSHOT)
        self.wait_for(lambda: list(self.folder.glob("screenshots/obs/*.png")))
        self.assertFalse(done.is_set())
        self.assertTrue(done.wait(10))

    def test_only_a_limited_number_of_requests_waits(self):
        for _ in range(100):
            self.worker.add(obs.SAVE_SCREENSHOT)
        self.assertEqual(obs.ObsWorker.MAX_WAITING_TASKS, len(self.worker._tasks))


if __name__ == "__main__":
    unittest.main()
