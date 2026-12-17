"""The update check: it asks this fork's GitHub releases, and only offers a release with a zip file."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import updater


def _response(status_code: int, data: dict | None = None):
    response = mock.Mock()
    response.status_code = status_code
    response.json.return_value = data or {}
    return response


def _release(assets: list[dict]) -> dict:
    return {
        "tag_name": "v1.0.0",
        "html_url": "https://github.com/dst-evo/pokebot-gen2/releases/tag/v1.0.0",
        "created_at": "2026-12-01T10:00:00Z",
        "assets": assets,
    }


class TestUpdater(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base_path = Path(directory.name)
        patch = mock.patch.object(updater, "get_base_path", return_value=self.base_path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_checks_this_fork_not_upstream(self):
        with mock.patch.object(updater.requests, "get", return_value=_response(404)) as get:
            self.assertIsNone(updater.get_most_recent_release_on_github())
        url = get.call_args.args[0]
        self.assertIn("dst-evo/pokebot-gen2", url)
        self.assertNotIn("pokebot-gen3", url.lower())

    def test_no_release_yet_is_quiet_and_remembered(self):
        with (
            mock.patch.object(updater.requests, "get", return_value=_response(404)),
            mock.patch.object(updater, "input", create=True) as ask,
        ):
            updater.run_updater(ignore_last_update=False)
        ask.assert_not_called()
        self.assertTrue((self.base_path / ".last-update-check").is_file())

    def test_release_without_zip_is_not_offered(self):
        data = _release([{"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"}])
        with mock.patch.object(updater.requests, "get", return_value=_response(200, data)):
            self.assertIsNone(updater.get_most_recent_release_on_github())

    def test_release_with_zip_is_offered(self):
        data = _release(
            [
                {"name": "checksums.txt", "browser_download_url": "https://example.invalid/checksums.txt"},
                {"name": "pokebot-gen2-v1.0.0.zip", "browser_download_url": "https://example.invalid/bot.zip"},
            ]
        )
        with mock.patch.object(updater.requests, "get", return_value=_response(200, data)):
            release = updater.get_most_recent_release_on_github()
        self.assertIsNotNone(release)
        self.assertEqual(release.download_filename, "pokebot-gen2-v1.0.0.zip")
        self.assertEqual(release.download_url, "https://example.invalid/bot.zip")


if __name__ == "__main__":
    unittest.main()
