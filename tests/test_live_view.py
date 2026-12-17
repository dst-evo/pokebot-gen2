import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from modules.web import live_view


@unittest.skipUnless(hasattr(os, "getuid"), "ownership checks only exist on POSIX systems")
class TestLiveViewDirectory(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.addCleanup(self._temporary.cleanup)

    def use(self, path: Path):
        patch = mock.patch.dict(os.environ, {live_view.DIRECTORY_ENVIRONMENT_VARIABLE: str(path)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_creates_a_folder_only_this_user_can_open(self):
        self.use(self.root / "live")
        directory = live_view.live_view_directory("my profile")
        self.assertEqual(self.root / "live" / "my_profile", directory)
        self.assertEqual(0o700, (self.root / "live").stat().st_mode & 0o777)

    def test_without_settings_the_folder_is_named_after_the_user(self):
        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in (live_view.DIRECTORY_ENVIRONMENT_VARIABLE, "XDG_RUNTIME_DIR")
        }
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(
            live_view.tempfile, "gettempdir", return_value=str(self.root)
        ):
            base = live_view.live_view_base_directory()
        self.assertEqual(self.root / f"pokebot-live-view-{os.getuid()}", base)

    def test_a_symlink_is_refused(self):
        target = self.root / "somewhere-else"
        target.mkdir(mode=0o700)
        (self.root / "live").symlink_to(target)
        self.use(self.root / "live")
        with self.assertRaises(live_view.LiveViewDirectoryError):
            live_view.live_view_directory("profile")

    def test_a_folder_others_can_write_to_is_refused(self):
        (self.root / "live").mkdir()
        os.chmod(self.root / "live", 0o777)
        self.use(self.root / "live")
        with self.assertRaises(live_view.LiveViewDirectoryError):
            live_view.live_view_directory("profile")

    def test_a_folder_of_another_user_is_refused(self):
        (self.root / "live").mkdir(mode=0o700)
        self.use(self.root / "live")
        with mock.patch.object(live_view.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(live_view.LiveViewDirectoryError):
                live_view.live_view_directory("profile")

    def test_the_reader_only_turns_the_video_off(self):
        (self.root / "live").mkdir()
        os.chmod(self.root / "live", 0o777)
        self.use(self.root / "live")
        reader = live_view.LiveViewReader("profile")
        self.assertIsNone(reader.get_frame())
        self.assertFalse((self.root / "live" / "profile").exists())

    def test_reader_and_writer_meet_in_the_same_folder(self):
        self.use(self.root / "live")
        reader = live_view.LiveViewReader("profile")
        writer = live_view.LiveViewWriter("profile", fps=1)
        self.assertIsNone(reader.get_frame())
        self.assertTrue(writer.is_watched(time.time()))


if __name__ == "__main__":
    unittest.main()
