"""
The RNG states that soft resets have started from already (see `wait_for_unique_rng_state()`.)

A hunt resets the game thousands of times, and there can be more than 60,000 states. So a new state is only added to
the end of the profile's `soft_reset_frames.bin`, two bytes each, instead of writing the whole list with every reset.
"""

import json
from pathlib import Path

from modules.console import console
from modules.durable_files import write_atomically

FILE_NAME = "soft_reset_frames.bin"
# What older versions of the bot have used.
OLD_FILE_NAME = "soft_reset_frames.json"
BYTES_PER_STATE = 2
STATE_COUNT = 1 << (8 * BYTES_PER_STATE)


class RngHistory:
    def __init__(self, profile_path: Path):
        self._path = profile_path / FILE_NAME
        self._old_path = profile_path / OLD_FILE_NAME
        self._states: set[int] = set()
        # As long as the files could not be read, they are left alone. What is added meanwhile waits in `_states`.
        self._is_read = False
        # Whether the file has to be written as a whole before anything can be added to its end.
        self._needs_rewrite = False
        # Whether the states of the old file are in `_states`, so that it is not needed any more.
        self._has_old_states = False
        self._reported_error: str | None = None
        self._try_to_read()

    def __contains__(self, state: int) -> bool:
        return state in self._states

    def __len__(self) -> int:
        return len(self._states)

    def add(self, state: int) -> None:
        if state in self._states:
            return
        self._states.add(state)
        if self._is_read or self._try_to_read():
            self._write(state)

    def start_over(self) -> None:
        self._states = set()
        self._needs_rewrite = True

    def _write(self, state: int) -> None:
        try:
            if self._needs_rewrite:
                write_atomically(self._path, b"".join(_encode(known) for known in sorted(self._states)))
                self._needs_rewrite = False
                if self._has_old_states:
                    self._old_path.unlink(missing_ok=True)
            else:
                # A crash can only cost the last few states. The game may then start from one of them again.
                with open(self._path, "ab") as file:
                    file.write(_encode(state))
            self._reported_error = None
        except OSError as error:
            # Half a state may have been written, so the next try writes the whole file.
            self._needs_rewrite = True
            self._report("written", error)

    def _try_to_read(self) -> bool:
        """:return: Whether that worked. A file that is not there counts as read."""
        try:
            states = self._read()
        except OSError as error:
            self._report("read", error)
            return False
        self._needs_rewrite = self._needs_rewrite or not self._states <= states
        self._states |= states
        self._is_read = True
        self._reported_error = None
        return True

    def _read(self) -> set[int]:
        """:raises OSError: if there is a file but it can't be read."""
        try:
            content = self._path.read_bytes()
        except FileNotFoundError:
            states = self._read_old_file()
            self._needs_rewrite = True
            return states
        # A power cut can leave half a state at the end. Anything added to that would be read wrongly.
        complete = len(content) - len(content) % BYTES_PER_STATE
        self._needs_rewrite = complete != len(content)
        return {
            int.from_bytes(content[position : position + BYTES_PER_STATE], "big")
            for position in range(0, complete, BYTES_PER_STATE)
        }

    def _read_old_file(self) -> set[int]:
        try:
            content = json.loads(self._old_path.read_text(encoding="utf-8"))
            states = {state for state in content if isinstance(state, int) and 0 <= state < STATE_COUNT}
        except FileNotFoundError:
            return set()
        except (TypeError, ValueError):
            # It is damaged for good, but that is no reason to delete it.
            return set()
        self._has_old_states = True
        return states

    def _report(self, what: str, error: OSError) -> None:
        """Says so once, and not again with every reset."""
        if self._reported_error != what:
            self._reported_error = what
            console.print(f"[bold yellow]The used RNG states could not be {what}: {error}[/]")


def _encode(state: int) -> bytes:
    return state.to_bytes(BYTES_PER_STATE, "big")


_histories: dict[Path, RngHistory] = {}


def rng_history(profile_path: Path) -> RngHistory:
    """:return: The history of a profile. It is only read from the disk once."""
    if profile_path not in _histories:
        _histories[profile_path] = RngHistory(profile_path)
    return _histories[profile_path]
