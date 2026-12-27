"""Recoverable zip installs. Keep this module usable before importing modules or any dependencies."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

# Replace only packaged code and documentation. Profiles, plugins, ROMs and local settings stay put.
APP = "pokebot"
LIBRARY = "mgba"
MANAGED = {
    APP: (
        "modules",
        "utility",
        "tests",
        "wiki",
        "docs",
        "pi",
        "Readme.md",
        "LICENSE.txt",
        "control.py",
        "dashboard.py",
        "requirements.py",
        "trade.py",
        "updater.py",
        "installation.py",
        "pokebot.py",
    ),
    LIBRARY: ("mgba",),
}
REQUIRED = (
    "pokebot.py",
    "installation.py",
    "requirements.py",
    "updater.py",
    "modules/version.py",
    "modules/runtime.py",
    "modules/main.py",
    "modules/libmgba.py",
)
MGBA_MODULES = ("__init__", "audio", "core", "gb", "gba", "image", "log", "png", "vfs")


def mgba_works(root: Path) -> bool:
    """Probe the actual local binding in a fresh process so no DLL remains loaded by the installer."""
    if not all((root / "mgba" / (name + ".py")).is_file() for name in MGBA_MODULES):
        return False
    probe = (
        "from pathlib import Path\nimport mgba\n"
        "assert Path(mgba.__file__).resolve().parent == Path('mgba').resolve()\n"
        "from mgba import ffi, lib, libmgba_version_string, " + ", ".join(MGBA_MODULES[1:])
    )
    try:
        result = subprocess.run([sys.executable, "-B", "-c", probe], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Could not check libmgba-py: {error}")
        return False
    if result.returncode:
        print("libmgba-py failed to load:", result.stderr.decode(errors="replace").strip().split("\n")[-1])
    return result.returncode == 0


def _stage(archive: ZipFile, dest: Path, package: str) -> None:
    for item in archive.infolist():
        parts = item.filename.removeprefix("./").split("/")
        if parts[0] not in MANAGED[package] or item.is_dir():
            continue
        if any(p in ("", ".", "..") or "\\" in p or ":" in p for p in parts):
            raise ValueError(f"Invalid package path {item.filename}")
        target = dest.joinpath(*parts)
        target.parent.mkdir(exist_ok=True, parents=True)
        with archive.open(item) as source, target.open("xb") as output:
            shutil.copyfileobj(source, output)
        if item.external_attr >> 16 & 0o111:
            target.chmod(0o755)

    if package == LIBRARY:
        if not mgba_works(dest):
            raise ValueError("The downloaded libmgba-py is incomplete or incompatible.")
    else:
        for name in REQUIRED:
            if not (dest / name).is_file() or not (dest / name).stat().st_size:
                raise ValueError(f"Missing required release file {name}")
        for script in dest.rglob("*.py"):
            compile(script.read_bytes(), str(script), "exec")


def _journal(root: Path, package: str) -> Path:
    return root / f".{package}-update"


def _move(source: Path, target: Path, *, replace: bool = False) -> None:
    # Windows can briefly deny a rename while another process has the file open.
    move = source.replace if replace else source.rename
    for delay in (0.05, 0.1, 0.2, 0.4):
        try:
            move(target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    move(target)


def _phase(work: Path, phase: str) -> None:
    temp = work / "phase.tmp"
    temp.write_text(phase, encoding="ascii")
    _move(temp, work / "phase", replace=True)


def _discard(work: Path) -> None:
    # Detach the journal first. A crash during cleanup must never trigger a partial rollback.
    retired = work.with_name(f"{work.name}-done-{uuid4().hex}")
    _move(work, retired)
    shutil.rmtree(retired, ignore_errors=True)


def _restore(root: Path, package: str) -> None:
    work = _journal(root, package)
    originals = json.loads((work / "originals.json").read_text(encoding="utf-8"))
    for name in reversed(MANAGED[package]):
        live, old, new = root / name, work / "old" / name, work / "new" / name
        if name not in originals or (old.is_file() and new.exists()):
            continue
        # Moves are also the progress record. Repeating an interrupted rollback is safe.
        if old.exists():
            if live.is_dir():
                _move(live, new)
            _move(old, live, replace=True)
        elif not originals[name] and not new.exists() and live.exists():
            _move(live, new)
    _discard(work)


def install(root: Path, archive: ZipFile, package: str) -> None:
    """Keep the last working application until its replacement successfully starts."""
    work = _journal(root, package)
    if work.exists():
        raise RuntimeError("An update is pending. Restart pokebot.py before trying again.")
    with tempfile.TemporaryDirectory(dir=root, prefix=f".{package}-stage-") as temp:
        staged = Path(temp)
        (staged / "old").mkdir()
        (staged / "new").mkdir()
        _stage(archive, staged / "new", package)
        originals = {}
        for name in MANAGED[package]:
            live, new = root / name, staged / "new" / name
            if new.exists():
                originals[name] = live.exists()
                if live.is_file():
                    # Never move the running bootstrap scripts out of the way.
                    shutil.copy2(live, staged / "old" / name)
        (staged / "originals.json").write_text(json.dumps(originals), encoding="utf-8")
        _phase(staged, "installing")
        _move(staged, work)

    try:
        for name in originals:
            live = root / name
            if live.is_dir():
                _move(live, work / "old" / name)
            _move(work / "new" / name, live, replace=True)
        if package == LIBRARY:
            if not mgba_works(root):
                raise RuntimeError("Installed libmgba-py failed to load.")
            _discard(work)
        else:
            _phase(work, "ready")
    except Exception:
        _restore(root, package)
        raise


def recover_library(root: Path) -> None:
    if _journal(root, LIBRARY).exists():
        _restore(root, LIBRARY)


def before_start(root: Path, *, launching: bool = True) -> bool:
    """Return True when the caller must re-exec the restored launcher."""
    recover_library(root)
    work = _journal(root, APP)
    if work.exists():
        if (work / "phase").read_text(encoding="ascii") == "ready":
            if launching:
                _phase(work, "starting")
        else:
            _restore(root, APP)
            return True
    return False


def startup_succeeded(root: Path) -> None:
    work = _journal(root, APP)
    if work.exists() and (work / "phase").read_text(encoding="ascii") == "starting":
        _discard(work)
