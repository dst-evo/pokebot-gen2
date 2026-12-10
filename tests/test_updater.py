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


def test_checks_this_fork_not_upstream(tmp_path):
    with mock.patch.object(updater, "get_base_path", return_value=tmp_path), mock.patch.object(
        updater.requests, "get", return_value=_response(404)
    ) as get:
        assert updater.get_most_recent_release_on_github() is None
    url = get.call_args.args[0]
    assert "dst-evo/pokebot-gen2" in url
    assert "pokebot-gen3" not in url.lower()


def test_no_release_yet_is_quiet_and_remembered(tmp_path):
    with mock.patch.object(updater, "get_base_path", return_value=tmp_path), mock.patch.object(
        updater.requests, "get", return_value=_response(404)
    ), mock.patch.object(updater, "input", create=True) as ask:
        updater.run_updater(ignore_last_update=False)
    ask.assert_not_called()
    assert (tmp_path / ".last-update-check").is_file()


def test_release_without_zip_is_not_offered(tmp_path):
    data = _release([{"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"}])
    with mock.patch.object(updater, "get_base_path", return_value=tmp_path), mock.patch.object(
        updater.requests, "get", return_value=_response(200, data)
    ):
        assert updater.get_most_recent_release_on_github() is None


def test_release_with_zip_is_offered(tmp_path):
    data = _release(
        [
            {"name": "checksums.txt", "browser_download_url": "https://example.invalid/checksums.txt"},
            {"name": "pokebot-gen2-v1.0.0.zip", "browser_download_url": "https://example.invalid/bot.zip"},
        ]
    )
    with mock.patch.object(updater, "get_base_path", return_value=tmp_path), mock.patch.object(
        updater.requests, "get", return_value=_response(200, data)
    ):
        release = updater.get_most_recent_release_on_github()
    assert release is not None
    assert release.download_filename == "pokebot-gen2-v1.0.0.zip"
    assert release.download_url == "https://example.invalid/bot.zip"
