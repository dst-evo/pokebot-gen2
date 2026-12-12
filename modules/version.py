# Note: This file will get replaced when run in GitHub actions.
# In that case, the tagged version will be placed in here instead.
#
# So this file is only for development, or when someone just fetches
# the Git repository.
#
# It shows the checked-out tag (e.g. `v1.2.0`) or, for any other commit,
# `dev-` and the commit hash (e.g. `dev-a1b2c3d`), and just `dev` if neither
# can be found out.

import contextlib
import subprocess
from pathlib import Path

from modules.runtime import get_base_path

pokebot_name = "PokéBot Gen2"
pokebot_version = "dev"


def _version_from_git_command(base_path: Path) -> str | None:
    """Asks git itself, which understands packed refs and annotated tags."""

    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=base_path, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()

    with contextlib.suppress(Exception):
        return git("describe", "--tags", "--exact-match", "HEAD")
    with contextlib.suppress(Exception):
        return f"dev-{git('rev-parse', '--short=7', 'HEAD')}"
    return None


def _read_refs(git_dir: Path) -> dict[str, str]:
    """
    All refs and the commits they point to: the loose ones in `refs/` and the ones `git gc` moved
    to `packed-refs`. For an annotated tag, that file has the commit on a `^` line after it.
    """
    refs: dict[str, str] = {}
    packed_refs = git_dir / "packed-refs"
    if packed_refs.is_file():
        last_ref = None
        for line in packed_refs.read_text().splitlines():
            if line.startswith("#") or not line.strip():
                continue
            if line.startswith("^") and last_ref is not None:
                refs[last_ref] = line[1:].strip()
                continue
            commit, _, name = line.partition(" ")
            refs[name.strip()] = commit.strip()
            last_ref = name.strip()
    refs_dir = git_dir / "refs"
    if refs_dir.is_dir():
        for path in refs_dir.rglob("*"):
            if path.is_file():
                with contextlib.suppress(OSError):
                    refs[path.relative_to(git_dir).as_posix()] = path.read_text().strip()
    return refs


def _version_from_git_files(base_path: Path) -> str | None:
    """
    For a copy of the repository on a computer without git. (A loose annotated tag holds the tag
    object's id rather than the commit's, so it isn't recognised here; `git describe` does that.)
    """
    git_dir = base_path / ".git"
    if not git_dir.is_dir():
        return None
    refs = _read_refs(git_dir)
    head = (git_dir / "HEAD").read_text().strip()
    if head.startswith("ref: "):
        head = refs.get(head[5:].strip(), "")
    if len(head) != 40:
        return None
    for name, commit in sorted(refs.items()):
        if name.startswith("refs/tags/") and commit == head:
            return name[len("refs/tags/") :]
    return f"dev-{head[:7]}"


with contextlib.suppress(Exception):
    pokebot_version = (
        _version_from_git_command(get_base_path()) or _version_from_git_files(get_base_path()) or pokebot_version
    )
