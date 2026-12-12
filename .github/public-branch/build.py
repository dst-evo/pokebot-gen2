"""
Builds the `public` branch's files from a commit of `main`: everything except the parts of the
private setup (login portal, Play roles, the hosting details of the Raspberry Pi).

    python .github/public-branch/build.py <empty output folder> [<commit, default HEAD>]

1. Exports the commit's files (`git archive`) into the output folder.
2. Deletes the paths listed under `remove` in rules.toml.
3. Applies the markers in the remaining text files:

       public-branch: remove-start         these lines (and the two marker lines) are left out
       ...
       public-branch: remove-end

       public-branch: public-only-start    these lines are commented out on main; the public branch
       # ...                               gets them without the comment sign (`#` or `//`)
       public-branch: public-only-end

   A marker is found anywhere in a line, so it can sit in any kind of comment (`#`, `//`, `<!-- -->`).
   The marker lines themselves never reach the public branch.
4. Fails if a marker is unbalanced, or if anything matching `forbidden` in rules.toml is left.

It only writes into the output folder; the checkout it runs in stays as it is.
"""

import fnmatch
import re
import subprocess
import sys
import tomllib
from pathlib import Path

MARKER = re.compile(r"public-branch:\s*(remove-start|remove-end|public-only-start|public-only-end)\b")
ANY_MARKER = re.compile(r"public-branch:\s*\S+")
COMMENT = re.compile(r"^(\s*)(#|//) ?")


class BuildError(Exception):
    pass


def is_removed(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern.endswith("/"):
            if path.startswith(pattern) or fnmatch.fnmatch(path, pattern + "*"):
                return True
        elif path == pattern or fnmatch.fnmatch(path, pattern):
            return True
    return False


def apply_markers(text: str, name: str) -> str:
    out = []
    block = None  # (kind, line number)
    for number, line in enumerate(text.splitlines(keepends=True), start=1):
        match = MARKER.search(line)
        if match is None:
            if ANY_MARKER.search(line):
                raise BuildError(f"{name}:{number}: unknown marker: {line.strip()}")
            if block is None:
                out.append(line)
            elif block[0] == "public-only":
                uncommented, count = COMMENT.subn(r"\1", line, count=1)
                if count == 0 and line.strip():
                    raise BuildError(f"{name}:{number}: line in a public-only block is not commented out")
                out.append(uncommented)
            continue
        kind, edge = match.group(1).rsplit("-", 1)
        if edge == "start":
            if block is not None:
                raise BuildError(f"{name}:{number}: {kind} block starts inside the block from line {block[1]}")
            block = (kind, number)
        else:
            if block is None or block[0] != kind:
                raise BuildError(f"{name}:{number}: {kind}-end without a matching {kind}-start")
            block = None
    if block is not None:
        raise BuildError(f"{name}:{block[1]}: {block[0]}-start is never closed")
    return "".join(out)


def build(output: Path, commit: str = "HEAD") -> list[str]:
    """Builds the public tree into `output` and returns what was changed, for the log."""
    repository = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    rules = tomllib.loads(
        subprocess.check_output(
            ["git", "show", f"{commit}:.github/public-branch/rules.toml"], text=True, cwd=repository
        )
    )
    remove = rules.get("remove", [])
    forbidden = [re.compile(pattern, re.IGNORECASE) for pattern in rules.get("forbidden", [])]

    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise BuildError(f"{output} is not empty")
    archive = subprocess.run(
        ["git", "archive", "--format=tar", commit], cwd=repository, check=True, capture_output=True
    )
    subprocess.run(["tar", "-x", "-C", str(output)], input=archive.stdout, check=True)

    log = []
    for path in sorted(p for p in output.rglob("*") if p.is_file() or p.is_symlink()):
        name = path.relative_to(output).as_posix()
        if is_removed(name, remove):
            path.unlink()
            log.append(f"removed  {name}")
    for folder in sorted((p for p in output.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()

    problems = []
    for path in sorted(p for p in output.rglob("*") if p.is_file() and not p.is_symlink()):
        name = path.relative_to(output).as_posix()
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue  # binary file
        if "public-branch:" in text:
            new_text = apply_markers(text, name)
            if new_text != text:
                path.write_bytes(new_text.encode("utf-8"))
                log.append(f"stripped {name}")
            text = new_text
        for number, line in enumerate(text.splitlines(), start=1):
            for pattern in forbidden:
                if pattern.search(line):
                    problems.append(f"{name}:{number}: matches {pattern.pattern!r}: {line.strip()[:120]}")
    if problems:
        raise BuildError("Forbidden text left in the public branch:\n  " + "\n  ".join(problems))
    return log


def main() -> None:
    if len(sys.argv) not in (2, 3):
        print(__doc__.strip().splitlines()[3], file=sys.stderr)
        sys.exit(2)
    try:
        log = build(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) == 3 else "HEAD")
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
    print("\n".join(log))


if __name__ == "__main__":
    main()
