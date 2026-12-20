"""The update check: it asks this fork's GitHub releases, only offers a release with the bot zip and its
checksum, and only keeps a download that matches the checksum."""

import hashlib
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


def _download(content: bytes):
    response = mock.Mock()
    response.status_code = 200
    response.content = content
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
                {
                    "name": "pokebot-gen2-v1.0.0.zip.sha256",
                    "browser_download_url": "https://example.invalid/bot.sha256",
                },
            ]
        )
        with mock.patch.object(updater.requests, "get", return_value=_response(200, data)):
            release = updater.get_most_recent_release_on_github()
        self.assertIsNotNone(release)
        self.assertEqual(release.download_filename, "pokebot-gen2-v1.0.0.zip")
        self.assertEqual(release.download_url, "https://example.invalid/bot.zip")
        self.assertEqual(release.checksum_url, "https://example.invalid/bot.sha256")

    def test_release_needs_the_named_zip_and_checksum(self):
        checksum = {
            "name": "pokebot-gen2-v1.0.0.zip.sha256",
            "browser_download_url": "https://example.invalid/bot.sha256",
        }
        other_zip = {"name": "other.zip", "browser_download_url": "https://example.invalid/other.zip"}
        bot_zip = {"name": "pokebot-gen2-v1.0.0.zip", "browser_download_url": "https://example.invalid/bot.zip"}
        for assets in ([other_zip, checksum], [bot_zip]):
            with mock.patch.object(updater.requests, "get", return_value=_response(200, _release(assets))):
                self.assertIsNone(updater.get_most_recent_release_on_github(), assets)

    def _fetch(self, checksum_of: bytes):
        release = updater.ReleaseInfo(
            tag_name="v1.0.0",
            release_url="https://example.invalid/release",
            download_url="https://example.invalid/bot.zip",
            download_filename="pokebot-gen2-v1.0.0.zip",
            created_at=None,
            checksum_url="https://example.invalid/bot.sha256",
        )
        checksum_file = f"{hashlib.sha256(checksum_of).hexdigest()}  pokebot-gen2-v1.0.0.zip\n".encode()
        downloads = {release.download_url: _download(b"zip bytes"), release.checksum_url: _download(checksum_file)}
        with mock.patch.object(updater.requests, "get", side_effect=lambda url, **kwargs: downloads[url]) as get:
            result = updater.fetch_release_from_github(release)
        return result, get

    def test_download_is_checked(self):
        result, _ = self._fetch(checksum_of=b"zip bytes")
        self.assertTrue(result)
        self.assertEqual((self.base_path / "pokebot-gen2-v1.0.0.zip").read_bytes(), b"zip bytes")

    def test_wrong_checksum_is_refused(self):
        result, _ = self._fetch(checksum_of=b"other bytes")
        self.assertFalse(result)
        self.assertFalse((self.base_path / "pokebot-gen2-v1.0.0.zip").exists())

    def test_downloads_have_a_timeout(self):
        result, get = self._fetch(checksum_of=b"zip bytes")
        self.assertTrue(result)
        self.assertEqual(get.call_count, 2)
        for call in get.call_args_list:
            self.assertIn("timeout", call.kwargs)


if __name__ == "__main__":
    unittest.main()
