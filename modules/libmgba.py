import atexit
import io
import os
import queue
import time
import zlib
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from queue import Queue
from typing import Callable

import PIL.Image
import PIL.PngImagePlugin

try:
    import sounddevice
except OSError:
    # sounddevice raises this when the PortAudio library is not installed, which is common
    # on headless Linux machines (e.g. a Raspberry Pi). The bot then simply runs without sound.
    sounddevice = None

import mgba.audio
import mgba.core
import mgba.gb
import mgba.gba
import mgba.image
import mgba.log
import mgba.png
import mgba.vfs
from mgba import ffi, lib, libmgba_version_string
from modules.background_writer import BackgroundWriter
from modules.battery_save import battery_digest, saved_game_digest
from modules.console import console, print_if_possible
from modules.durable_files import remove_leftovers, sync_directory, write_atomically
from modules.profile_lock import lock_profile
from modules.profiles import Profile
from modules.recovery import Recovery, StartingPosition, choose_starting_position, put_battery_back, report_write_error
from modules.recovery_files import Position
from modules.save_backups import write_save_backup
from modules.save_state_file import SAVE_CHUNK, STATE_CHUNK, SaveStateError, emulator_state, open_backup
from modules.tasks import task_is_active

# The Game Boy (and GBA) refresh rate.
GB_FRAMES_PER_SECOND = 59.727500569606
SAMPLE_RATE_MULTIPLIER = GB_FRAMES_PER_SECOND / 60
# Without audio, how far the emulation may fall behind its schedule and still catch up afterwards.
MAX_CATCH_UP_SECONDS = 0.25

input_map = {
    "A": 0x1,
    "B": 0x2,
    "Select": 0x4,
    "Start": 0x8,
    "Right": 0x10,
    "Left": 0x20,
    "Up": 0x40,
    "Down": 0x80,
    "R": 0x100,
    "L": 0x200,
}


def inputs_to_strings(inputs: int) -> list[str]:
    """
    :return: Converts the bitfield representing the emulator's input state to a list
             of button names that are being pressed.
    """
    return [key for key in input_map if inputs & input_map[key]]


class PerformanceTracker:
    """
    This is a little helper utility used for measuring the FPS rate and allowing
    the emulator to calculate how long it needs to wait to hit a targeted FPS rate.
    """

    def __init__(self) -> None:
        self.last_render_time: int = 0
        self.last_frame_time: int = 0

        self.fps_history: deque[int] = deque([0], maxlen=60)
        self.frame_counter: int = 0
        self.frame_counter_time: int = 0

        self.time_spent_in_bot_fraction_history: deque[float] = deque([0.0], maxlen=60)
        self.time_spent_emulating: int = 0
        self.time_spent_total: int = 0

    def track_render(self) -> None:
        self.last_render_time = time.time_ns()

    def time_since_last_render(self) -> int:
        return time.time_ns() - self.last_render_time

    def track_frame(self) -> None:
        now = time.time_ns()
        self.time_spent_total += now - self.last_frame_time
        self.last_frame_time = now
        current_second = int(time.time())
        if self.frame_counter_time != current_second:
            self.fps_history.append(self.frame_counter)
            self.frame_counter = 0
            self.frame_counter_time = current_second

            if self.time_spent_total > 0:
                time_spent_in_bot = self.time_spent_total - self.time_spent_emulating
                self.time_spent_in_bot_fraction_history.append(time_spent_in_bot / self.time_spent_total)

            self.time_spent_total = 0
            self.time_spent_emulating = 0

        self.frame_counter += 1

    def time_since_last_frame(self) -> int:
        return time.time_ns() - self.last_frame_time


class LibmgbaEmulator:
    """
    This class wraps libmgba and handles the actual emulation of a game, and exposes some of the
    emulator's functions (such as memory access and I/O)
    """

    _video_enabled: bool = True
    _audio_enabled: bool = False
    _throttled: bool = True
    _speed_factor: float = 1
    # While `peek_frame()` runs ahead: the emulator state and the GB battery to go back to.
    _state_before_peek: tuple[bytes, bytes | None] | None = None
    # Without audio: when the next frame is due (`time.perf_counter()`), and the speed it was planned for.
    _next_frame_deadline: float | None = None
    _deadline_speed_factor: float | None = None
    # How often a frame should be drawn to the screen (can be less frequent than the emulation rate)
    _target_seconds_per_render = 1 / 60

    _audio_stream: "sounddevice.RawOutputStream | None" = None
    _audio_sample_rate: int = 32768
    _last_audio_data: Queue[bytes]
    # The sound of the last frame for `take_captured_sound()`, or `None` while nobody wants it.
    _captured_sound: bytes | None = None

    def __init__(
        self,
        profile: Profile,
        on_frame_callback: Callable[[], None],
        is_test_run: bool = False,
        *,
        load_current_state: bool = True,
    ):
        self._profile_lock = None if is_test_run else lock_profile(profile.path)
        self._background_writer = BackgroundWriter("save-files", report_write_error)
        try:
            if not is_test_run:
                remove_leftovers(profile.path)
            self._load_profile(profile, on_frame_callback, is_test_run, load_current_state)
        except BaseException:
            if self._profile_lock is not None:
                self._profile_lock.close()
            raise

    def _load_profile(self, profile, on_frame_callback, is_test_run, load_current_state):
        if not is_test_run:
            console.print(f"Running [cyan]{libmgba_version_string()}[/]")

        # Prevents relentless spamming to stdout by libmgba.
        mgba.log.silence()

        self._profile = profile
        self._core = mgba.core.load_path(str(profile.rom.file))
        if not self._core:
            raise RuntimeError(f"Could not load ROM file {str(profile.rom.file)}")

        self._current_save_path = profile.path / "current_save.sav"
        self._current_state_path = profile.path / "current_state.ss1"
        start = StartingPosition()
        if not is_test_run and load_current_state:
            start = choose_starting_position(profile)
            if start.save is not None:
                put_battery_back(profile, start.save)

        # libmgba needs a save file to be loaded, or otherwise it will not save anything
        # to disk if the player saves the game. This can be an empty file.
        self.initial_save_size = self._current_save_path.stat().st_size if self._current_save_path.exists() else 0
        if not is_test_run:
            if not self._current_save_path.exists():
                # Create an empty file if a save game does not exist yet.
                with open(self._current_save_path, "wb"):
                    pass
            self._save = mgba.vfs.open_path(str(self._current_save_path), "r+")
            self._core.load_save(self._save)
        self._last_audio_data = Queue(maxsize=128)

        if isinstance(self._core, mgba.gb.GB):
            # Before the first reset, mGBA does not know the GB model yet and reports the
            # 256x224 Super Game Boy frame size. After a reset it reports the real 160x144.
            self._core.reset()

        self._screen = mgba.image.Image(*self._core.desired_video_dimensions())
        self._core.set_video_buffer(self._screen)
        self._core.reset()
        self._frame_data = None

        # Whenever the emulator closes, it stores the current state in `current_state.ss1`.
        # Continue exactly where we left off, or after a crash from the last position that was noted.
        self.state_load_failed = False
        if start.state is not None:
            try:
                self.load_save_state(start.state)
            except SaveStateError as error:
                self.state_load_failed = True
                if start.is_checkpoint:
                    start = StartingPosition(problem=f"The last position could not be loaded: {error}")
                else:
                    start = StartingPosition()
                    self._keep_unreadable_state(error)

        self._memory: mgba.gba.GBAMemory | mgba.gb.GBMemory = self._core.memory
        self._is_gb: bool = isinstance(self._core, mgba.gb.GB)
        self._on_frame_callback = on_frame_callback
        self._performance_tracker = PerformanceTracker()

        self._gba_audio = self._core.get_audio_channels()
        self._reset_audio()

        self._prev_pressed_inputs: int = 0
        self._pressed_inputs: int = 0
        self._held_inputs: int = 0

        self._save_has_changed = False
        self._last_battery_digest: str | None = None
        self._last_saved_game: str | None = None
        self.recovery: Recovery | None = None
        if not is_test_run:
            self.recovery = Recovery(profile, self._capture_position, self._background_writer, start)
            self._last_saved_game = saved_game_digest(self.read_save_data(), profile.rom)
            atexit.register(self.shutdown)
            self._core._callbacks.savedata_updated.append(self._on_save_data_updated)

    def _keep_unreadable_state(self, error: SaveStateError) -> None:
        """
        `current_state.ss1` is replaced when the bot stops, but another mGBA version may be able to read it.
        It is not kept in `states/`, where the dashboard would offer it as the newest save state.
        """
        directory = self._profile.path / "backups" / "unreadable_states"
        directory.parent.mkdir(exist_ok=True)
        with open_backup(directory, time.strftime("%Y-%m-%d_%H-%M-%S"), ".ss1") as backup:
            backup.write(self._current_state_path.read_bytes())
        console.print(
            f"[yellow]Could not continue from `current_state.ss1`: {error} "
            "Starting the game from the beginning (the save game is loaded as usual.) "
            f"The file was kept as `backups/unreadable_states/{Path(backup.name).name}`.[/]"
        )

    def _capture_position(self) -> Position:
        # The bot can be stopped in the middle of `peek_frame()`. What it tried out there never happened.
        if self._state_before_peek is not None:
            state, battery = self._state_before_peek
            return Position(state, battery if battery is not None else self.read_save_data())
        return Position(self.get_save_state(), self.read_save_data())

    def _reset_audio(self) -> None:
        """
        This is called at the start of the emulation, as well as when there has been
        an error during playback. The latter can happen if the audio device suddenly
        disappears (e.g. a USB headset being unplugged.)

        In that case, we will attempt to re-start the audio stream (which should then
        use the new default device) or, if that fails, disable audio playback entirely.
        """
        if self._audio_stream is not None:
            self._audio_stream.stop(ignore_errors=True)
            self._audio_stream.close(ignore_errors=True)
            self._audio_stream = None

        if sounddevice is None:
            self._audio_sample_rate = 32768
            self._set_core_sample_rate()
            return

        try:
            default_sound_device = sounddevice.query_devices(device=sounddevice.default.device, kind="output")
            sample_rate = int(default_sound_device["default_samplerate"])

            if default_sound_device["max_output_channels"] < 2:
                raise sounddevice.PortAudioError(
                    "Your audio device does not support stereo. What on earth are you using, a yoghurt pot telephone?!"
                )

            self._audio_stream = sounddevice.RawOutputStream(channels=2, samplerate=sample_rate, dtype="int16")
            if self._throttled:
                self._audio_stream.start()
            self._audio_sample_rate = sample_rate
            # This must also happen after an audio error, or the speed silently drops to 1×.
            self._set_core_sample_rate()
        except sounddevice.PortAudioError as error:
            console.print(f"[red]{str(error)}[/]")
            console.print("[red bold]Failed to initialise sound![/] [red]Sound will be disabled.[/]")
            self._audio_stream = None
            self._audio_sample_rate = 32768
            self._set_core_sample_rate()

    def _set_core_sample_rate(self) -> None:
        """
        Makes the game produce `_audio_sample_rate` samples per second of real time, whatever the speed: at
        N× speed only 1/N of the samples per frame.

        With a sound device, playing them back is what paces the emulation, at 60 frames per second.
        Without one, `_wait_for_next_frame()` does so, at the Game Boy's own rate.
        """
        multiplier = SAMPLE_RATE_MULTIPLIER if self._audio_stream is not None else 1
        self._gba_audio.set_rate(int(self._audio_sample_rate * multiplier / self._speed_factor))

    def reset(self) -> None:
        self._core.reset()

    def create_save_state(self, suffix: str = "") -> None:
        states_directory = self._profile.path / "states"
        picture = self._make_state_file()

        # First, we store the current state as a new file inside the `states/` directory -- so that in case
        # anything goes wrong here (full disk or whatever) we catch it before overriding the current state.
        # This also serves as a backup directory -- in case the bot does something dumb, the user can just
        # restore one of the states from this directory.
        label = f"_{suffix}" if suffix else ""
        with open_backup(states_directory, time.strftime("%Y-%m-%d_%H-%M-%S"), label + ".ss1") as state_file:
            state_file.write(picture)
            state_file.flush()
            os.fsync(state_file.fileno())
        sync_directory(states_directory)

        print_if_possible(f"Save state {state_file.name} created!")

        # Once that succeeds, override `current_state.ss1` (which is what the bot loads on startup.)
        self._replace_current_state(picture)
        print_if_possible("Updated `current_state.ss1`!")

    def store_current_state(self) -> None:
        """Only replaces `current_state.ss1`, without another file in `states/`."""
        self._replace_current_state(self._make_state_file())

    def _make_state_file(self) -> bytes:
        """:return: A picture of the screen with the emulator state and the game's save in it."""
        position = self._capture_position()
        extra_chunks = PIL.PngImagePlugin.PngInfo()
        extra_chunks.add(STATE_CHUNK, zlib.compress(position.state))
        # The PC boxes are only in the save. mGBA ignores this chunk, but the bot can put both back together.
        extra_chunks.add(SAVE_CHUNK, zlib.compress(position.save))
        picture = io.BytesIO()
        self.get_screenshot().save(picture, format="PNG", pnginfo=extra_chunks)
        return picture.getvalue()

    def _replace_current_state(self, picture: bytes) -> None:
        # It is written to a temporary file that is then swapped in, so a crash never leaves it half written.
        write_atomically(self._current_state_path, picture)
        if self.recovery is not None:
            self.recovery.on_current_state_replaced(picture)

    def shutdown(self) -> None:
        """
        This method is called whenever the bot shuts down, either because and error occurred or because
        the user initiated the exit (by pressing Escape or closing the window.)

        It's saving the current emulator state into a save state file so that the next time the bot starts,
        it can just continue where it has been so rudely interrupted.
        """
        if self._profile_lock is None or self._profile_lock.closed:
            return
        print_if_possible("[yellow]Shutting down...[/]")
        try:
            self.save_before_exit()
        finally:
            self.release()

    def save_before_exit(self) -> None:
        """:raises OSError: if the state could not be written. The files from before are then still valid."""
        if self._state_before_peek is not None:
            # Both have to go back before the screenshot, which emulates another frame if video is off.
            self._restore(*self._state_before_peek)
        self.create_save_state()

    def release(self) -> None:
        """From here on, another bot can use the profile."""
        self._background_writer.close()
        if self._profile_lock is not None:
            self._profile_lock.close()

    def _on_save_data_updated(self) -> None:
        """
        mGBA calls this in the middle of a frame when the game has written to its save (with the 'Save' function,
        at the PC, or on a soft reset.) Files are only read and written once the frame is done.
        """
        self._save_has_changed = True

    def _handle_changed_save(self) -> None:
        self._save_has_changed = False
        save = self.read_save_data()
        contents = battery_digest(save, self._profile.rom)
        if contents != self._last_battery_digest:
            self._last_battery_digest = contents
            # With the clock that mGBA appends.
            content = self._current_save_path.read_bytes()
            directory = self._profile.path / "saves"
            self._background_writer.submit("backup", lambda: write_save_backup(directory, content))

        saved_game = saved_game_digest(save, self._profile.rom)
        if saved_game != self._last_saved_game:
            self._last_saved_game = saved_game
            if self.recovery is not None:
                self.recovery.on_game_saved()

    def get_frame_count(self) -> int:
        """
        :return: The number of frames since the start of this emulation session
        """
        return self._core.frame_counter

    def get_image_dimensions(self) -> tuple[int, int]:
        """
        :return: The screen resolution (width, height) of the GBA
        """
        return self._core.desired_video_dimensions()

    def get_current_fps(self) -> int:
        """
        :return: Number of frames emulated in the last second
        """
        return self._performance_tracker.fps_history[-1]

    def get_current_time_spent_in_bot_fraction(self) -> float:
        """
        This indicates what fraction of time per frame has been spent in bot processing code (i.e. outside of this
        class) compared

        Note that this only compares bot processing time to emulation time, while entirely ignoring video rendering
        and audio output. This is so the number stays consistent whether throttling is enabled and video is
        turned on or off.

        But it means that this number does not necessarily reflect how much _actual_ time is being spent in bot code,
        just how it compares to mGBA's processing time. It is meant to serve as an indicator whether bot processing
        performance improved or worsened during development, rather than the absolute number being meaningful.

        :return: Fraction of time spent in bot processing code in the last second compared to emulation
        """
        return self._performance_tracker.time_spent_in_bot_fraction_history[-1]

    def get_video_enabled(self) -> bool:
        return self._video_enabled

    def set_video_enabled(self, video_enabled: bool) -> None:
        """
        Enable or disable video.

        Apart from preventing the image from being rendered to the GUI, this will also toggle between
        the 'real' and the dummy renderer inside libmgba. The latter will just ignore any command that
        has to do with rendering, vastly speeding up the emulation.

        This also means that taking screenshots is not possible while video is disabled.

        :param video_enabled: Whether video output is enabled or not.
        """
        self._video_enabled = video_enabled

        if self._is_gb:
            self._core._native.video.renderer.disableBG = not video_enabled
            self._core._native.video.renderer.disableOBJ = not video_enabled
            self._core._native.video.renderer.disableWIN = not video_enabled
            return

        self._core._native.video.renderer.disableBG[0] = not video_enabled
        self._core._native.video.renderer.disableBG[1] = not video_enabled
        self._core._native.video.renderer.disableBG[2] = not video_enabled
        self._core._native.video.renderer.disableBG[3] = not video_enabled
        self._core._native.video.renderer.disableOBJ = not video_enabled

        self._core._native.video.renderer.disableWIN[0] = not video_enabled
        self._core._native.video.renderer.disableWIN[1] = not video_enabled
        self._core._native.video.renderer.disableOBJWIN = not video_enabled

    def get_audio_enabled(self) -> bool:
        return self._audio_enabled

    def set_audio_enabled(self, audio_enabled) -> None:
        self._audio_enabled = audio_enabled

    def get_throttle(self) -> bool:
        """
        :return: Whether the emulator currently runs at 1× speed (True) or unthrottled (False)
        """
        return self._throttled

    def set_throttle(self, is_throttled: bool) -> None:
        """
        :param is_throttled: True for 1× speed, False for unthrottled
        """
        was_throttled = self._throttled
        self._throttled = is_throttled

        try:
            if is_throttled and not was_throttled:
                self._reset_audio()
            elif self._audio_stream is not None and not is_throttled and was_throttled:
                self._audio_stream.stop()
                self._audio_stream.close()
                self._audio_stream = None
        except sounddevice.PortAudioError as error:
            action = "disabling" if was_throttled else "enabling"
            console.print(f"[bold red]Error while {action} audio:[/] [red]{str(error)}[/]")
            self._reset_audio()

    def get_speed_factor(self) -> float:
        return self._speed_factor

    def set_speed_factor(self, speed_factor: float) -> None:
        self._speed_factor = speed_factor
        self._set_core_sample_rate()

    def get_save_state(self) -> bytes:
        """
        Returns the current serialised emulator state (i.e. a save state in mGBA parlance)
        :return: The raw save state data
        """
        return self._core.save_state()

    def load_save_state(self, state: bytes) -> None:
        """
        Loads a serialised emulator state (i.e. a save state in mGBA parlance)
        :param state: The raw save state data (as `get_save_state()` returns it), or the contents
                      of a save state file (a PNG with the state in it, like the bot's `.ss1` files.)
        :raises SaveStateError: if there is no state in the file, or mGBA does not accept it.
        """
        state = emulator_state(state)
        vfile = mgba.vfs.VFile.fromEmpty()
        vfile.write(state, len(state))
        vfile.seek(0, whence=0)
        if not self._core.load_state(vfile):
            raise SaveStateError("mGBA could not load this save state. Is it from a different game?")

    def load_save_game(self, save_game: bytes) -> None:
        """
        Loads GBA save data from a string. This should only be used for testing
        because it means that save data will not be written out to a file after
        an in-game save.
        :param save_game: The raw save game data.
        """
        vfile = mgba.vfs.VFile.fromEmpty()
        vfile.write(save_game, len(save_game))
        vfile.seek(0, whence=0)
        self._core.load_save(vfile)

    def read_save_data(self) -> bytes:
        """
        Reads and returns the contents of the save game (SRAM/Flash)
        :return: Save data
        """
        if self._is_gb:
            return bytes(ffi.buffer(self._core._native.memory.sram, self._core._native.sramSize))

        vfile = mgba.vfs.VFile.fromEmpty()
        lib.GBASavedataClone(ffi.addressof(self._core._native.memory.savedata), vfile.handle)
        vfile.seek(0, whence=0)
        return vfile.read_all()

    def read_bytes(self, address: int, length: int = 1) -> bytes:
        """
        Reads a block of memory from an arbitrary address on the system
        bus. That means that you need to specify the full memory address
        rather than an offset relative to the start of a given memory
        area.

        This is helpful if you are working with the symbol table or
        pointers.

        :param address: Full memory address to read from
        :param length: Number of bytes to read
        :return: Data read from that memory location
        """
        if self._is_gb:
            pointer = self._get_gb_pointer(address, length)
            result = bytearray(length)
            ffi.memmove(result, pointer, length)
            return result

        bank = address >> 0x18
        result = bytearray(length)
        if bank == 0x2:
            offset = address & 0x3FFFF
            if offset + length > 0x3FFFF:
                raise RuntimeError("Illegal range: EWRAM only extends from 0x02000000 to 0x0203FFFF")
            ffi.memmove(result, ffi.cast("char*", self._core._native.memory.wram) + offset, length)
        elif bank == 0x3:
            offset = address & 0x7FFF
            if offset + length > 0x7FFF:
                raise RuntimeError("Illegal range: IWRAM only extends from 0x03000000 to 0x03007FFF")
            ffi.memmove(result, ffi.cast("char*", self._core._native.memory.iwram) + offset, length)
        elif bank >= 0x8:
            offset = address - 0x08000000
            ffi.memmove(result, ffi.cast("char*", self._core._native.memory.rom) + offset, length)
        else:
            raise RuntimeError(f"Invalid memory address for reading: {hex(address)}")
        return result

    def write_bytes(self, address: int, data: bytes) -> bool:
        """
        Writes to an arbitrary address on the system bus.

        This only allows writing to the EWRAM (memory addresses starting with 0x02) and
        IWRAM (memory addresses starting with 0x03.)

        :param address: The full memory address to write to
        :param data: Data to write
        """
        if self._is_gb:
            if (address & 0xFFFF) < 0x8000:
                raise RuntimeError(f"Invalid memory address for writing: {hex(address)}")
            ffi.memmove(self._get_gb_pointer(address, len(data)), data, len(data))
            return True

        bank = address >> 0x18
        length = len(data)
        if bank == 0x2:
            offset = address & 0x3FFFF
            if offset + length > 0x3FFFF:
                raise RuntimeError("Illegal range: EWRAM only extends from 0x02000000 to 0x0203FFFF")
            ffi.memmove(ffi.cast("char*", self._core._native.memory.wram) + offset, data, length)
            return True
        elif bank == 0x3:
            offset = address & 0x7FFF
            if offset + length > 0x7FFF:
                raise RuntimeError("Illegal range: IWRAM only extends from 0x03000000 to 0x03007FFF")
            ffi.memmove(ffi.cast("char*", self._core._native.memory.iwram) + offset, data, length)
            return True
        else:
            raise RuntimeError(f"Invalid memory address for writing: {hex(address)}")

    def _get_gb_pointer(self, address: int, length: int):
        """
        Game Boy memory is banked, so a 16-bit bus address is not enough to identify a byte.
        Gen 2 symbols are therefore encoded as `(bank << 16) | address`, and this resolves
        such a 'virtual' address to a pointer into mGBA's backing buffers -- independent of
        which bank happens to be mapped in at the moment.

        A bank of 0 for the switchable WRAM/SRAM regions means 'whatever is currently mapped'.

        :param address: Virtual address (`bank << 16 | address`)
        :param length: Number of bytes that will be accessed (for bounds checks)
        :return: A cffi `char*` pointing to the first byte
        """
        memory = self._core._native.memory
        bank = address >> 16
        address &= 0xFFFF

        if address < 0x4000:
            base, offset, region_end = memory.rom, address, 0x4000
        elif address < 0x8000:
            if bank == 0:
                bank = memory.currentBank
            base, offset, region_end = memory.rom, bank * 0x4000 + (address - 0x4000), (bank + 1) * 0x4000
        elif 0xA000 <= address < 0xC000:
            if bank == 0:
                bank = memory.sramCurrentBank
            base, offset, region_end = memory.sram, bank * 0x2000 + (address - 0xA000), (bank + 1) * 0x2000
        elif 0xC000 <= address < 0xD000:
            # mGBA stores WRAM bank 0 followed by banks 1-7, so while bank 1 is mapped at $D000
            # (always the case in Gen 1, which does not switch WRAM banks) a read may continue
            # from $CFFF into $D000. Gen 1 has structs that do, such as `wEnemyMon`.
            region_end = 0x2000 if max(1, memory.wramCurrentBank) == 1 else 0x1000
            base, offset = memory.wram, address - 0xC000
        elif 0xD000 <= address < 0xE000:
            if bank == 0:
                bank = max(1, memory.wramCurrentBank)
            base, offset, region_end = memory.wram, bank * 0x1000 + (address - 0xD000), (bank + 1) * 0x1000
        elif 0xFF80 <= address < 0xFFFF:
            base, offset, region_end = memory.hram, address - 0xFF80, 0x7F
        elif 0xFF00 <= address < 0xFF80:
            base, offset, region_end = memory.io, address - 0xFF00, 0x80
        else:
            raise RuntimeError(f"Invalid GB memory address: {hex(address)} (bank {bank})")

        if offset + length > region_end:
            raise RuntimeError(
                f"Illegal range: Accessing {length} bytes at {hex(address)} (bank {bank}) crosses a memory region."
            )

        return ffi.cast("char*", base) + offset

    def get_inputs(self) -> int:
        """
        :return: A bitfield with all the buttons that are currently being pressed
        """
        return self._core._core.getKeys(self._core._core)

    def set_inputs(self, inputs: int):
        """
        :param inputs: A bitfield with all the buttons that should now be pressed
        """
        self._core._core.setKeys(self._core._core, inputs)

    def press_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be pressed, if pressed on previous frame it will be released
        :param inputs: Alternate raw input bitfield
        """
        self._pressed_inputs |= (self._prev_pressed_inputs & input_map[button]) ^ input_map[button]

    def hold_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be held, will be held until ReleaseInput called
        :param inputs: Alternate raw input bitfield
        """
        self._held_inputs |= inputs or input_map[button]

    def is_button_held(self, button: str = None) -> bool:
        """
        :param button: The GBA button to be queried
        :return: Whether that button is currently being held down
        """
        return bool(input_map[button] & self._held_inputs)

    def release_button(self, button: str = None, inputs: int = 0):
        """
        :param button: A GBA button to be release if held
        :param inputs: Alternate raw input bitfield
        """
        self._held_inputs &= ~inputs if inputs else ~input_map[button]

    def reset_held_buttons(self) -> int:
        """
        Releases all held buttons and returns the bitfield of previously held ones.
        :return: Bitfield of all previously held buttons, can be used with `restore_held_buttons()`
        """
        previously_held_inputs = self._held_inputs
        self._held_inputs = 0
        return previously_held_inputs

    def restore_held_buttons(self, held_buttons: int) -> None:
        self._held_inputs = held_buttons

    def get_current_screen_image(self) -> PIL.Image.Image:
        return self._screen.to_pil()

    def get_screenshot(self) -> PIL.Image.Image:
        if self._video_enabled:
            return self.get_current_screen_image().convert("RGB")

        # If video has been disabled, it's not possible to receive the current screen content
        # because mGBA never rendered it at all.
        # So as a workaround, we enable video and then emulate a single frame (this is necessary
        # for mGBA to update the screen.) In order to not mess up emulation and frame timing (or the
        # battery, which that frame may write to), `peek_frame()` goes back afterwards.
        # So the screenshot will be 1 frame late, but the emulation will resume from the same
        # state.
        self.set_video_enabled(True)
        try:
            with self.peek_frame():
                return self.get_current_screen_image().convert("RGB")
        finally:
            self.set_video_enabled(False)

    def take_screenshot(self, suffix: str = "") -> None:
        """
        Saves the currently displayed image as a screenshot inside the profile's `screenshots/`
        directory.
        """
        png_directory = self._profile.path / "screenshots"
        if not png_directory.exists():
            png_directory.mkdir()
        current_timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        if suffix != "":
            suffix = f"_{suffix}"
        png_path = png_directory / f"{current_timestamp}_{str(self.get_frame_count())}{suffix}.png"
        with open(png_path, "wb") as file:
            self.get_screenshot().save(file, format="PNG")
            console.print(f"Screenshot saved to: {png_path}")

    def get_last_audio_data(self) -> Queue[bytes]:
        return self._last_audio_data

    def get_sample_rate(self) -> int:
        return self._audio_sample_rate

    def set_sound_captured(self, is_captured: bool) -> None:
        """
        :param is_captured: Whether to keep each frame's sound for `take_captured_sound()`. This also works
                            while audio is disabled, and does not make it audible.
        """
        self._captured_sound = b"" if is_captured else None

    def take_captured_sound(self) -> bytes:
        """
        :return: The sound of the last frame, once (16-bit stereo, `get_sample_rate()` samples per second of
                 real time.) Empty when unthrottled.
        """
        sound = self._captured_sound or b""
        self._captured_sound = b""
        return sound

    @contextmanager
    def peek_frame(self, frames_to_advance: int = 1) -> any:
        """
        Runs the emulation for a number of frames and then runs {callback()}, after which it restores
        the original emulator state.

        This can be used to check the emulator state in a given number of frames without actually
        advancing the emulation.

        :param frames_to_advance: Optional number of frames to advance (defaults to 1)
        """
        # mGBA's Game Boy states do not contain the battery, which the game may write to in the meantime.
        original_battery = self.read_save_data() if self._is_gb else None
        original_emulator_state = self.get_save_state()
        is_outermost = self._state_before_peek is None
        if is_outermost:
            self._state_before_peek = (original_emulator_state, original_battery)
        try:
            for _ in range(frames_to_advance):
                self._core.run_frame()
            yield
        finally:
            self._restore(original_emulator_state, original_battery)
            # What was tried out must not be heard.
            self._gba_audio.clear()
            if is_outermost:
                self._state_before_peek = None

    def load_position(self, position: Position) -> None:
        """
        Loads a save state together with the game's save. An empty save leaves the current one as it is.

        :raises SaveStateError: if mGBA does not accept the state. Everything is then as it was before.
        """
        before = self._capture_position()
        try:
            self._restore(position.state, position.save)
        except SaveStateError:
            self._restore(before.state, before.save)
            raise
        # The save is mapped into memory. This makes sure that the change is on the disk, too.
        with open(self._current_save_path, "rb+") as save_file:
            os.fsync(save_file.fileno())
        self._last_saved_game = saved_game_digest(self.read_save_data(), self._profile.rom)

    def _restore(self, state: bytes, battery: bytes | None) -> None:
        if battery and self.read_save_data() != battery:
            ffi.memmove(self._core._native.memory.sram, battery, len(battery))
        self.load_save_state(state)

    def run_peeked_frame(self, button: str | None = None) -> None:
        """
        Advances the emulation by one frame inside a `peek_frame()` block, optionally with a button held.
        This tries out what a button would do, without anything of it being heard or counted.
        """
        self.set_inputs(input_map[button] if button is not None else 0)
        self._core.run_frame()
        self._gba_audio.clear()

    def run_single_frame(self) -> None:
        """
        Runs the emulation for a single frame, and then waits if necessary to hit the target FPS rate.
        """
        self.set_inputs(self._pressed_inputs | self._held_inputs)

        begin = time.time_ns()
        self._core.run_frame()
        self._performance_tracker.time_spent_emulating += time.time_ns() - begin
        if self._save_has_changed:
            self._handle_changed_save()

        begin = time.time_ns()
        self._prev_pressed_inputs = self._pressed_inputs
        self._pressed_inputs = 0

        samples_available = self._gba_audio.available
        audio_data = bytearray(samples_available * 4)
        is_captured = self._captured_sound is not None
        if self._throttled and (self._audio_enabled or is_captured):
            # Not with `read()`: what it returns points to memory that is already free again.
            self._gba_audio.read_into(ffi.from_buffer("short[]", audio_data), samples_available)
            if is_captured:
                self._captured_sound = bytes(audio_data)
            if not self._audio_enabled:
                audio_data = bytearray(len(audio_data))
        else:
            self._gba_audio.clear()

        # When running unthrottled, the audio data is just silence and there would be far more of it
        # than could be played back in real time. So it is only made available when throttled.
        if self._throttled:
            try:
                self._last_audio_data.put_nowait(audio_data)
            except queue.Full:
                try:
                    self._last_audio_data.get_nowait()
                except queue.Empty:
                    pass
                self._last_audio_data.put_nowait(audio_data)

        self._on_frame_callback()

        # Limiting FPS is achieved by using a blocking API for audio playback -- meaning we give it
        # the audio data for one frame and the `write()` call will only return once it processed the
        # data, effectively halting the bot until it's time for a new frame.
        #
        # Using speeds other than 1× is achieved by changing the GBA's sample rate. If the GBA only
        # produces half the amount of samples per frame, then the audio system will play them in half
        # the time of a frame, effectively giving us a 2× speed.
        #
        # This all depends on audio actually _working_, though. So in case audio could, for whatever
        # reason, not be initialised, we fall back to a sleep-based throttling mechanism. This is less
        # reliable, though, as the OS does not guarantee `sleep()` to return after the specified amount
        # of time. It just will sleep for _at least_ that time.
        if self._throttled:
            if self._audio_stream:
                try:
                    self._audio_stream.write(audio_data)
                except sounddevice.PortAudioError as error:
                    console.print(f"[bold red]Error while playing audio:[/] [red]{str(error)}[/]")
                    self._reset_audio()
            else:
                self._wait_for_next_frame()
        else:
            self._next_frame_deadline = None

        self._performance_tracker.time_spent_total -= time.time_ns() - begin
        self._performance_tracker.track_frame()

    def _wait_for_next_frame(self) -> None:
        """
        Without audio, the emulation is paced by sleeping until the next frame is due. The deadlines
        follow one another (rather than being measured from the end of the previous frame), so a
        `sleep()` that wakes up a little late is made up for in the next frames instead of adding up.
        """
        frame_duration = 1 / (GB_FRAMES_PER_SECOND * self._speed_factor)
        now = time.perf_counter()
        deadline = self._next_frame_deadline
        if (
            deadline is None
            or now - deadline > MAX_CATCH_UP_SECONDS
            or self._speed_factor != self._deadline_speed_factor
        ):
            # First frame, a new speed, or far behind (paused, slow bot code): start counting afresh
            # instead of racing to catch up.
            deadline = now
            self._deadline_speed_factor = self._speed_factor
        deadline += frame_duration
        if deadline > now:
            time.sleep(deadline - now)
        self._next_frame_deadline = deadline

    def get_task_look_ahead(self, task: str, limit: int = 1000) -> tuple[int, int] | None:
        """
        Uses peek_frame to run the emulation ahead to get a range of when certain tasks become active, then inactive

        :param task: name of the task to check when active
        :param limit: stop searching frames after limit emulated when looking ahead
        :return: tuple of frame range while task active
        """
        task_started = None
        with self.peek_frame(0):
            for i in range(limit):
                if not task_started and task_is_active(task):
                    task_started = i
                if task_started and task_is_active(task):
                    while task_is_active(task) and i < limit:
                        i += 1
                        self._core.run_frame()
                    return task_started, i
                self._core.run_frame()
        return None
