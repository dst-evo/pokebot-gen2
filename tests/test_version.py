import subprocess
import tempfile
import unittest
from pathlib import Path

from modules import version

COMMIT = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
OTHER = "ffffffffffffffffffffffffffffffffffffffff"


class TestVersionFromGitFiles(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.base = Path(self._temporary.name)
        self.git = self.base / ".git"
        (self.git / "refs" / "heads").mkdir(parents=True)

    def test_branch_in_packed_refs(self):
        (self.git / "HEAD").write_text("ref: refs/heads/main\n")
        (self.git / "packed-refs").write_text(
            f"# pack-refs with: peeled fully-peeled sorted\n{COMMIT} refs/heads/main\n"
        )
        self.assertEqual("dev-a1b2c3d", version._version_from_git_files(self.base))

    def test_annotated_tag_in_packed_refs(self):
        (self.git / "HEAD").write_text(COMMIT + "\n")
        (self.git / "packed-refs").write_text(f"{OTHER} refs/tags/v1.0.0\n^{COMMIT}\n")
        self.assertEqual("v1.0.0", version._version_from_git_files(self.base))

    def test_loose_branch(self):
        (self.git / "HEAD").write_text("ref: refs/heads/feature/x\n")
        (self.git / "refs" / "heads" / "feature").mkdir()
        (self.git / "refs" / "heads" / "feature" / "x").write_text(COMMIT + "\n")
        self.assertEqual("dev-a1b2c3d", version._version_from_git_files(self.base))

    def test_no_repository(self):
        self.assertIsNone(version._version_from_git_files(self.base / "elsewhere"))


class TestVersionFromGitCommand(unittest.TestCase):
    def test_tag_and_commit(self):
        with tempfile.TemporaryDirectory() as directory:

            def git(*arguments):
                subprocess.run(["git", *arguments], cwd=directory, check=True, capture_output=True)

            try:
                git("init", "-q")
            except (OSError, subprocess.CalledProcessError):
                self.skipTest("git is not installed")
            git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
            self.assertRegex(version._version_from_git_command(Path(directory)), r"^dev-[0-9a-f]{7}$")
            git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "tag", "-a", "v2.0.0", "-m", "v2")
            git("gc", "-q")
            self.assertEqual("v2.0.0", version._version_from_git_command(Path(directory)))


if __name__ == "__main__":
    unittest.main()
