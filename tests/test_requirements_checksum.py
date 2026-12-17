import hashlib
import unittest
from unittest import mock

import requirements

URL = f"https://github.com/hanzi/libmgba-py/releases/download/{requirements.libmgba_tag}/libmgba-py_{requirements.libmgba_ver}_ubuntu-lunar.zip"


class TestLibmgbaChecksum(unittest.TestCase):
    def test_every_platform_has_a_checksum(self):
        self.assertEqual({"win64", "ubuntu-lunar", "macos-arm64", "macos-x86_64"}, set(requirements.libmgba_sha256))
        for digest in requirements.libmgba_sha256.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_matching_download_is_accepted(self):
        content = b"a zip file"
        with mock.patch.dict(requirements.libmgba_sha256, {"ubuntu-lunar": hashlib.sha256(content).hexdigest()}):
            self.assertTrue(requirements.libmgba_download_is_genuine(URL, content))

    def test_other_content_is_refused(self):
        self.assertFalse(requirements.libmgba_download_is_genuine(URL, b"something else"))

    def test_unknown_file_is_refused(self):
        self.assertFalse(requirements.libmgba_download_is_genuine(URL.replace("ubuntu-lunar", "riscv"), b""))
        self.assertFalse(requirements.libmgba_download_is_genuine("https://example.invalid/other.zip", b""))


if __name__ == "__main__":
    unittest.main()
