"""
Tests that the start-up checks never wait for an answer when no one can give one (headless, or
under systemd, where stdin is /dev/null). These do not need a ROM.

Run with: python -m unittest tests.test_headless_start
"""

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requirements
import updater
from modules import runtime


def no_input(*args, **kwargs):
    raise EOFError("input() was called")


class TestIsInteractive(unittest.TestCase):
    def test_headless_or_no_terminal(self):
        terminal = mock.Mock(isatty=lambda: True)
        with mock.patch.object(runtime.sys, "stdin", terminal), mock.patch.object(runtime.sys, "argv", ["pokebot.py"]):
            self.assertTrue(runtime.is_interactive())
        for argv in (["pokebot.py", "x", "--headless"], ["pokebot.py", "-hl"]):
            with mock.patch.object(runtime.sys, "stdin", terminal), mock.patch.object(runtime.sys, "argv", argv):
                self.assertFalse(runtime.is_interactive())
        with mock.patch.object(runtime.sys, "stdin", io.StringIO()), mock.patch.object(runtime.sys, "argv", ["x"]):
            self.assertFalse(runtime.is_interactive())
        with mock.patch.object(runtime.sys, "stdin", None):
            self.assertFalse(runtime.is_interactive())


class TestNoQuestionsWhenHeadless(unittest.TestCase):
    def test_updater_only_says_there_is_an_update(self):
        release = updater.ReleaseInfo(
            "v9.9.9", "https://example.org/release", "https://example.org/x.zip", "x.zip", None
        )
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            updater, "get_base_path", return_value=Path(directory)
        ), mock.patch.object(updater, "get_most_recent_release_on_github", return_value=release), mock.patch.object(
            updater, "is_interactive", return_value=False
        ), mock.patch(
            "builtins.input", no_input
        ), mock.patch.object(
            updater, "fetch_release_from_github"
        ) as fetch:
            updater.run_updater(ignore_last_update=True)
        fetch.assert_not_called()

    def test_requirements_outside_a_virtualenv_are_not_installed(self):
        with mock.patch.object(requirements, "is_interactive", return_value=False), mock.patch.object(
            requirements, "is_virtualenv", return_value=False
        ), mock.patch("builtins.input", no_input), mock.patch("subprocess.check_call") as pip, mock.patch.object(
            requirements.platform, "python_version_tuple", return_value=("3", "13", "0")
        ):
            self.assertFalse(requirements.update_requirements())
        pip.assert_not_called()

    def test_an_untested_newer_python_carries_on(self):
        newer = requirements.supported_python_versions[-1].split(".")
        version = (newer[0], str(int(newer[1]) + 1), "0")
        with mock.patch.object(requirements, "is_interactive", return_value=False), mock.patch.object(
            requirements, "is_virtualenv", return_value=False
        ), mock.patch("builtins.input", no_input), mock.patch.object(
            requirements.platform, "python_version_tuple", return_value=version
        ), mock.patch(
            "subprocess.check_call"
        ):
            # It doesn't exit: it goes on to the (refused) installation.
            self.assertFalse(requirements.update_requirements())


if __name__ == "__main__":
    unittest.main()
