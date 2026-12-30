"""
Streams the game screen through ffmpeg, straight to YouTube, Twitch or both, without OBS.

The bot and ffmpeg work like this:

- The main loop calls `StreamOutput.on_frame()` after every emulated frame. Most of the time it
  returns at once; a few dozen times per second it copies the screen (160x144 RGB, about 69 KB)
  into `_latest_frame`.
- A thread of its own (`_supervise()`) starts ffmpeg and writes the newest copied frame to its
  stdin at a fixed rate (`fps` in `stream.yml`). So the stream keeps its pace whatever the bot does:
  at 8x speed it shows the newest frame at each step, and while the bot stops for a moment (loading
  a save state, a slow bit of bot code) it repeats the last picture instead of stalling.
- ffmpeg scales the picture up with sharp pixels (nearest neighbour), puts it on a 1280x720 or
  1920x1080 frame (a colour or a picture) or under the stream overlay, adds the game's sound (or
  a silent track, as YouTube expects one), encodes it with x264 and sends it on as FLV (RTMP), or into a file.
- The overlay comes from `modules/stream_overlay.py` as one picture per second, and the sound from the
  emulator after every frame. ffmpeg reads each from a pipe of its own, see `modules/stream_feeds.py`.
- If ffmpeg ends (the network went away, YouTube closed the connection, ...), the thread starts it
  again after a short wait, which grows while it keeps failing. With several destinations, ffmpeg
  keeps running and reconnects each one by itself, so one that fails doesn't interrupt the others.

The stream keys are kept in `profiles/_stream_key` (YouTube) and `profiles/_stream_key_twitch`, not in
`stream.yml`, so that the dashboard's config editor never shows them, and they are replaced by `****`
in every message.
"""

import atexit
import itertools
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable

from modules.console import console
from modules.stream_feeds import OverlayFeed, PipeFeed, SoundBuffer, SoundFeed

if TYPE_CHECKING:
    from modules.config.schemas_v1 import Stream
    from modules.stream_overlay import OverlayPictures


# On Windows, ffmpeg can only get one pipe. The overlay and the sound need more.
CAN_PASS_PIPES = os.name == "posix"

STREAM_KEY_FILE_NAME = "_stream_key"
# `{stream_key}` in a URL of the user's own. Not one of the other keys: `stream.yml` can be edited on the
# dashboard, and a URL there must not be able to send the YouTube or Twitch key to another server.
CUSTOM_KEY_FILE_NAME = "_stream_key_custom"
# The names `destinations` in stream.yml accepts besides URLs and file names, with their key files.
SERVICES = {
    "youtube": ("rtmp://a.rtmp.youtube.com/live2/{stream_key}", STREAM_KEY_FILE_NAME),
    "twitch": ("rtmp://live.twitch.tv/app/{stream_key}", "_stream_key_twitch"),
}
STREAM_KEY_PLACEHOLDER = "{stream_key}"

# Waits (in seconds) before starting ffmpeg again after it ended. The last one repeats.
RETRY_DELAYS = (2, 5, 10, 30, 60)
# Once ffmpeg has run this long, the next failure starts again with the shortest wait.
STABLE_AFTER_SECONDS = 60
# A frame that ffmpeg takes this long to accept counts as a pause in the stream's state: the connection or the
# CPU was too slow. The first seconds don't count, as ffmpeg is still connecting.
PAUSE_SECONDS = 0.25
# How long ffmpeg must run before the stream counts as live.
LIVE_AFTER_SECONDS = 5
# If writing frames falls behind by more than this, the stream skips ahead instead of catching up.
MAX_LAG_SECONDS = 2
# How long ffmpeg gets to finish the stream after its input closes, before it is stopped.
STOP_TIMEOUT_SECONDS = 5
# How long ffmpeg may wait on the network before it gives up (and is started again.)
NETWORK_TIMEOUT_MICROSECONDS = 15_000_000
# With several destinations: how long ffmpeg waits before it connects a failed one again, and how many
# packets (a few seconds of video and sound) may wait for a slow one before some are dropped.
RECONNECT_SECONDS = 5
DESTINATION_QUEUE_PACKETS = 600
# How long a message from a running ffmpeg stays in the status.
WARNING_SECONDS = 120
# The game under the overlay, as in OBS: 6x as large at 1080p and 4x at 720p, in the top left corner.
OVERLAY_GAME_SCALES = {1080: 6, 720: 4}


class StreamConfigError(ValueError):
    """`stream.yml` (or the stream key) is not usable, so the stream cannot start."""


@dataclass(frozen=True)
class StreamLayout:
    width: int
    height: int
    scale: int
    game_width: int
    game_height: int
    x: int
    y: int


def compute_layout(resolution: str, game_position: str, screen_size: tuple[int, int] = (160, 144)) -> StreamLayout:
    """
    Where the game goes in the frame: scaled by the largest whole number that fits (so every Game
    Boy pixel becomes the same square), centred vertically, and on the left, in the middle or on
    the right with the same margin as above and below. Offsets are even, as YUV 4:2:0 likes them.
    """
    height = 1080 if resolution == "1080p" else 720
    width = height * 16 // 9
    screen_width, screen_height = screen_size
    scale = max(1, min(height // screen_height, width // screen_width))
    game_width = screen_width * scale
    game_height = screen_height * scale
    y = (height - game_height) // 2
    margin = y
    if game_position == "center":
        x = (width - game_width) // 2
    elif game_position == "right":
        x = width - game_width - margin
    else:
        x = margin
    return StreamLayout(width, height, scale, game_width, game_height, x - x % 2, y - y % 2)


def compute_overlay_layout(resolution: str, screen_size: tuple[int, int] = (160, 144)) -> StreamLayout:
    """Where the game goes under the stream overlay: into the overlay's transparent window."""
    height = 1080 if resolution == "1080p" else 720
    scale = OVERLAY_GAME_SCALES[height]
    return StreamLayout(height * 16 // 9, height, scale, screen_size[0] * scale, screen_size[1] * scale, 0, 0)


def read_stream_key(profiles_path: Path, file_name: str) -> str | None:
    """:return: The stream key from its file in `profiles/`, or `None` if there is none."""
    try:
        key = (profiles_path / file_name).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    except UnicodeError as error:
        raise StreamConfigError(f"{profiles_path / file_name} is not a plain text (UTF-8) file.") from error
    return key or None


def resolve_destination(destination: str, profiles_path: Path) -> tuple[str, str | None]:
    """:return: The URL to send the stream to, and the stream key in it (to hide in messages.)"""
    url, key_file_name = SERVICES.get(destination, (destination, CUSTOM_KEY_FILE_NAME))
    if STREAM_KEY_PLACEHOLDER not in url:
        return url, None
    key = read_stream_key(profiles_path, key_file_name)
    if key is None:
        raise StreamConfigError(
            f"There is no stream key for {destination}. Put it into {profiles_path / key_file_name} "
            "(a file with only the key in it)."
        )
    return url.replace(STREAM_KEY_PLACEHOLDER, key), key


def is_recording(url: str) -> bool:
    return "://" not in url


def reserve_recording(file_name: str) -> str:
    """
    Creates an empty file for a recording. Every start of ffmpeg, also after a failure, gets a new one,
    so that it never replaces an earlier recording, or one that something else is writing right now.

    :return: The file's name, which has `-2`, `-3`, ... added if the wanted one was taken.
    """
    wanted = Path(file_name)
    for number in itertools.count(1):
        path = wanted if number == 1 else wanted.with_stem(f"{wanted.stem}-{number}")
        try:
            # Looks and creates in one step, so nothing else can take the name in between.
            path.open("xb").close()
        except FileExistsError:
            continue
        return str(path)


def remove_empty_recordings(recordings: list[str]) -> None:
    """
    Removes the files that ffmpeg never wrote to, or a full disk would fill the folder with them.

    :param recordings: Files from `reserve_recording()` whose ffmpeg has ended.
    """
    for recording in map(Path, recordings):
        try:
            if recording.stat().st_size == 0:
                recording.unlink()
        except FileNotFoundError:
            # Someone has moved it.
            continue
        except OSError as error:
            console.print(f"Stream: can't tidy up {recording}: {error}", markup=False, highlight=False)


def resolve_background(config: "Stream", profiles_path: Path) -> Path | None:
    if not config.background_image.strip():
        return None
    path = Path(config.background_image.strip()).expanduser()
    if not path.is_absolute():
        path = profiles_path / path
    if not path.is_file():
        raise StreamConfigError(f"The background picture {path} does not exist.")
    return path


def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise StreamConfigError("ffmpeg was not found. Install it (for example: sudo apt install ffmpeg).")
    return found


def stream_overlay_url(ip: str, port: int) -> str:
    """The overlay page on the bot's own HTTP server, which may listen on every address."""
    host = {"0.0.0.0": "127.0.0.1", "::": "[::1]"}.get(ip, f"[{ip}]" if ":" in ip else ip)
    return f"http://{host}:{port}/static/stream-overlay/index.html"


def hide_secrets(text: str, secrets: Iterable[str]) -> str:
    # The longest first, in case one key is part of another.
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "****")
    return text


def build_output_arguments(urls: list[str]) -> list[str]:
    """Where ffmpeg sends the encoded stream. It is encoded once, however many destinations there are."""
    if len(urls) == 1:
        return ["-rw_timeout", str(NETWORK_TIMEOUT_MICROSECONDS), "-f", "flv", urls[0]]
    # ffmpeg's "tee" passes the stream on to a "fifo" per destination, which has its own thread and
    # connects again after a failure. A recording goes without: connecting again would erase it.
    recording_options = "f=flv:onfail=ignore"
    options = ":".join(
        (
            "f=fifo",
            "fifo_format=flv",
            f"queue_size={DESTINATION_QUEUE_PACKETS}",
            "drop_pkts_on_overflow=1",
            "attempt_recovery=1",
            "recover_any_error=1",
            "restart_with_keyframe=1",
            f"recovery_wait_time={RECONNECT_SECONDS}",
            f"format_opts=rw_timeout={NETWORK_TIMEOUT_MICROSECONDS}",
            "onfail=ignore",
        )
    )
    outputs = "|".join(
        f"[{recording_options if is_recording(url) else options}]" + re.sub(r"([\\'|\[\] ])", r"\\\1", url)
        for url in urls
    )
    return ["-flags", "+global_header", "-f", "tee", outputs]


def build_ffmpeg_command(
    config: "Stream",
    ffmpeg: str,
    urls: list[str],
    layout: StreamLayout,
    background: Path | None = None,
    screen_size: tuple[int, int] = (160, 144),
    overlay_descriptor: int | None = None,
    sound_input: tuple[int, int] | None = None,
) -> list[str]:
    """
    The ffmpeg command line: raw RGB frames on stdin in, FLV (H.264 and AAC) out. With
    `overlay_descriptor`, one PNG per second of video from that pipe is laid over the game.

    :param sound_input: The pipe with the game's sound and its sample rate. Without it, the stream is silent.
    """
    fps = config.fps
    screen_width, screen_height = screen_size
    # A keyframe every 2 seconds, as YouTube asks for.
    keyframe_interval = str(2 * fps)
    bitrate = config.video_bitrate
    command = [
        ffmpeg,
        "-hide_banner",
        # The file of a recording exists, because `reserve_recording()` has just created it.
        "-y",
        "-nostats",
        "-loglevel",
        "error",
        # Input 0: the game, as raw frames at a fixed rate.
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-video_size",
        f"{screen_width}x{screen_height}",
        "-framerate",
        str(fps),
        "-thread_queue_size",
        "64",
        "-i",
        "pipe:0",
    ]
    if sound_input is not None:
        # Input 1: the game's sound.
        sound_descriptor, sample_rate = sound_input
        command += ["-f", "s16le", "-ar", str(sample_rate), "-ac", "2"]
        command += ["-probesize", "32", "-analyzeduration", "0", "-thread_queue_size", "64"]
        command += ["-i", f"pipe:{sound_descriptor}"]
    else:
        # Input 1: silence. YouTube complains about streams without audio.
        command += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    game = f"[0:v]scale={layout.game_width}:{layout.game_height}:flags=neighbor"
    if overlay_descriptor is not None:
        # Input 2: the overlay. One decoder thread, as each further one would hold back a picture.
        command += ["-f", "image2pipe", "-framerate", "1", "-c:v", "png", "-threads", "1"]
        command += ["-probesize", "32", "-analyzeduration", "0", "-thread_queue_size", "8"]
        command += ["-i", f"pipe:{overlay_descriptor}"]
        video_filter = (
            f"{game},pad={layout.width}:{layout.height}:{layout.x}:{layout.y},format=yuv420p[game];"
            f"[2:v]format=yuva420p[overlay];[game][overlay]overlay=0:0,format=yuv420p[video]"
        )
    elif background is not None:
        # Input 2: the background picture, repeated (decoded once per second of video.) ffmpeg reads it
        # ahead of time, so a new picture only shows up when the stream starts again.
        command += ["-loop", "1", "-framerate", "1", "-i", str(background)]
        video_filter = (
            f"[2:v]scale={layout.width}:{layout.height},fps={fps},format=yuv420p[background];"
            f"{game}[game];"
            f"[background][game]overlay={layout.x}:{layout.y}:eof_action=endall,format=yuv420p[video]"
        )
    else:
        color = "0x" + config.background_color.lstrip("#")
        video_filter = (
            f"{game},pad={layout.width}:{layout.height}:{layout.x}:{layout.y}:color={color},format=yuv420p[video]"
        )
    command += [
        "-filter_complex",
        video_filter,
        "-map",
        "[video]",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        config.encoder_preset,
        "-b:v",
        f"{bitrate}k",
        "-maxrate",
        f"{bitrate}k",
        "-bufsize",
        f"{2 * bitrate}k",
        "-g",
        keyframe_interval,
        "-keyint_min",
        keyframe_interval,
        "-sc_threshold",
        "0",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "44100",
        # The silent audio never ends, so end with the video (when the bot closes ffmpeg's input.)
        "-shortest",
    ]
    return command + build_output_arguments(urls)


class StreamOutput:
    """Runs (and re-runs) ffmpeg and feeds it the game's frames. See the module's description."""

    def __init__(
        self,
        get_config: Callable[[], "Stream"],
        profiles_path: Path,
        screen_size: tuple[int, int] = (160, 144),
        overlay_url: str | None = None,
        get_sample_rate: Callable[[], int] | None = None,
    ):
        """
        :param overlay_url: The overlay page, or `None` if the bot's HTTP server is off.
        :param get_sample_rate: How many samples per second the emulator makes, or `None` for a silent stream.
        """
        self._get_sample_rate = get_sample_rate
        self._get_config = get_config
        self._overlay_url = overlay_url
        self._overlay: "OverlayPictures | None" = None
        self._config: "Stream | None" = None
        self._profiles_path = profiles_path
        self._screen_size = screen_size
        self._black_frame = bytes(screen_size[0] * screen_size[1] * 3)

        self._lock = threading.RLock()
        # Held for all of `start()` and `stop()`, so that a new stream never meets the end of the last.
        self._start_stop_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._process: subprocess.Popen | None = None

        # Read by the main thread on every frame, so plain attributes (a reference swap is atomic.)
        self._capturing = False
        self._capture_interval = 1 / 60
        self._next_capture = 0.0
        self._latest_frame: bytes | None = None
        self._video_turned_on = False
        # The sound for the current ffmpeg process, if the stream has any.
        self._sound: SoundBuffer | None = None
        self._sound_captured = False

        self._state = "off"
        self._message = ""
        self._since: datetime | None = None
        self._restarts = 0
        self._pauses = 0
        self._longest_pause = 0.0
        self._fps = 0
        self._resolution = ""
        self._destinations: list[str] = []
        self._warning = ""
        self._warning_time = 0.0
        # The recordings that this run of ffmpeg goes without.
        self._unavailable = ""

        atexit.register(self.stop)

    # --- Main thread --------------------------------------------------------------------------

    def on_frame(self, emulator) -> None:
        """Called by the main loop after every emulated frame. Returns at once unless a copy is due."""
        self._collect_sound(emulator)
        if not self._capturing:
            if self._video_turned_on:
                # The stream turned video on, and has stopped: back to how the bot ran before.
                self._video_turned_on = False
                emulator.set_video_enabled(False)
            return
        now = time.monotonic()
        if now < self._next_capture:
            return
        # Copy twice as often as frames are sent, so a sent frame is never more than half a step old.
        self._next_capture += self._capture_interval
        if self._next_capture <= now:
            # Behind (the first copy, or the bot was busy): start counting from now.
            self._next_capture = now + self._capture_interval
        if not emulator.get_video_enabled():
            # Without video mGBA draws nothing (`--no-video`, as the Raspberry Pi service starts the
            # bot), and a screenshot would cost a save state each time. The stream needs the picture.
            emulator.set_video_enabled(True)
            if not self._video_turned_on:
                self._video_turned_on = True
                console.print("[cyan]Stream:[/] video turned on while streaming, so there is something to stream.")
            return
        self._latest_frame = emulator.get_current_screen_image().convert("RGB").tobytes()

    def _collect_sound(self, emulator) -> None:
        sound = self._sound if self._capturing else None
        if (sound is not None) != self._sound_captured:
            self._sound_captured = sound is not None
            emulator.set_sound_captured(self._sound_captured)
        elif sound is not None and sound.sample_rate == emulator.get_sample_rate():
            sound.add(emulator.take_captured_sound())

    # --- Any thread ---------------------------------------------------------------------------

    def start(self) -> None:
        """
        Starts streaming (in the background) with the current `stream.yml`. Does nothing if the
        stream is already running.

        :raises StreamConfigError: If the settings or the stream key are not usable.
        """
        with self._start_stop_lock, self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            config = self._get_config()
            # Checked here, so that the caller hears about it, and again on every (re)start.
            urls, secrets = self._prepare_urls(config)
            self._build_command(config, urls)
            overlay = self._prepare_overlay(config)
            # Restarts use the same settings (only the stream key and the picture are read again.)
            self._config = config
            self._fps = config.fps
            self._resolution = config.resolution
            self._destinations = [hide_secrets(url, secrets) for url in urls]
            self._warning = ""
            self._unavailable = ""
            self._overlay = overlay
            self._capture_interval = 1 / min(60, 2 * config.fps)
            self._next_capture = 0.0
            self._latest_frame = None
            self._restarts = 0
            self._pauses = 0
            self._longest_pause = 0.0
            self._stop_event = threading.Event()
            self._set_state("starting", "Starting ffmpeg ...")
            self._capturing = True
            if overlay is not None:
                overlay.start()
            self._thread = threading.Thread(target=self._supervise, name="Stream output", daemon=True)
            self._thread.start()
        console.print(
            f"Stream: starting ({config.resolution}, {config.fps} fps) to {', '.join(self._destinations)}",
            style="cyan",
            markup=False,
            highlight=False,
        )

    def stop(self) -> None:
        """Stops streaming, and waits (a few seconds, usually) for ffmpeg to finish."""
        with self._start_stop_lock:
            thread = self._thread
            self._stop_event.set()
            self._capturing = False
            if thread is not None:
                thread.join(timeout=STOP_TIMEOUT_SECONDS)
                # Stuck writing to an ffmpeg that no longer reads (a stalled network connection.)
                for end_process in (subprocess.Popen.terminate, subprocess.Popen.kill):
                    process = self._process
                    if thread.is_alive() and process is not None:
                        end_process(process)
                        thread.join(timeout=STOP_TIMEOUT_SECONDS)
                # The overlay's browser gets some time of its own.
                thread.join(timeout=3 * STOP_TIMEOUT_SECONDS)
                if thread.is_alive():
                    # Kept, so that `start()` can't run a second ffmpeg next to it.
                    console.print("[yellow]Stream: still stopping in the background.[/]")
                    self._set_state("stopping", "The stream is still stopping.")
                    return
                console.print("[cyan]Stream:[/] stopped.")
            self._thread = None
            self._set_state("off", "")

    def status(self) -> dict:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            if self._state == "stopping" and not running:
                # It has ended after `stop()` gave up waiting for it.
                self._state, self._message = "off", ""
            return {
                "enabled": running,
                "state": self._state,
                "message": self._message or self._current_warning(),
                "since": self._since.isoformat() if self._since else None,
                "restarts": self._restarts,
                "pauses": self._pauses,
                "longest_pause_seconds": round(self._longest_pause, 1),
                "fps": self._fps if running else None,
                "resolution": self._resolution if running else None,
                "destinations": self._destinations if running else [],
                "overlay": running and self._overlay is not None,
                "overlay_browser": self._overlay.status() if running and self._overlay is not None else None,
            }

    def _current_warning(self) -> str:
        """What is wrong while the stream runs: the overlay, or one of several destinations."""
        if self._overlay is not None and self._overlay.problem:
            problem = self._overlay.problem
        else:
            problem = self._warning if time.monotonic() - self._warning_time < WARNING_SECONDS else ""
        return " ".join(filter(None, (self._unavailable, problem)))

    # --- The stream's own thread --------------------------------------------------------------

    def _prepare_urls(self, config: "Stream") -> tuple[list[str], list[str]]:
        """:return: The URLs to send the stream to, and the stream keys in them."""
        resolved = [resolve_destination(destination, self._profiles_path) for destination in config.destinations]
        return [url for url, _ in resolved], [key for _, key in resolved if key is not None]

    def _reserve_recordings(self, urls: list[str]) -> tuple[list[str], list[str]]:
        """
        Leaves out (and reports) the recordings that can't be created, such as on a missing drive. They
        are tried again with the next start of ffmpeg.

        :return: The URLs and files to send the stream to, and only the files.
        :raises StreamConfigError: If nothing is left to send the stream to.
        """
        available, recordings, problems = [], [], []
        for url in urls:
            if is_recording(url):
                try:
                    url = reserve_recording(url)
                except OSError as error:
                    problems.append(f"Can't record to {url}: {error.strerror}.")
                    continue
                recordings.append(url)
            available.append(url)
        self._unavailable = " ".join(problems)
        if not available:
            raise StreamConfigError(self._unavailable)
        if problems:
            console.print(f"Stream: {self._unavailable}", style="yellow", markup=False, highlight=False)
        return available, recordings

    def _build_command(
        self,
        config: "Stream",
        urls: list[str],
        overlay_descriptor: int | None = None,
        sound_input: tuple[int, int] | None = None,
    ) -> list[str]:
        ffmpeg = find_ffmpeg()
        if config.overlay:
            layout, background = compute_overlay_layout(config.resolution, self._screen_size), None
        else:
            layout = compute_layout(config.resolution, config.game_position, self._screen_size)
            background = resolve_background(config, self._profiles_path)
        return build_ffmpeg_command(
            config, ffmpeg, urls, layout, background, self._screen_size, overlay_descriptor, sound_input
        )

    def _prepare_overlay(self, config: "Stream") -> "OverlayPictures | None":
        if not config.overlay:
            return None
        if os.name != "posix":
            raise StreamConfigError(
                "The overlay in the bot's own stream needs Linux or macOS. Set `overlay: false` in stream.yml, "
                "or stream with OBS."
            )
        if self._overlay_url is None:
            raise StreamConfigError("The overlay needs the bot's HTTP server: set `http_server.enable` in http.yml.")
        from modules.stream_overlay import OverlayPictures, find_browser

        browser = find_browser()
        if browser is None:
            raise StreamConfigError(
                "The overlay needs Chromium, which was not found. Install it (for example: sudo apt install "
                "chromium), or set `overlay: false` in stream.yml."
            )
        layout = compute_overlay_layout(config.resolution, self._screen_size)
        return OverlayPictures(browser, self._overlay_url, layout.width, layout.height)

    def _start_ffmpeg(self, urls: list[str]) -> list[PipeFeed]:
        """Sets `_process` as soon as it runs, so that it is also ended if something fails right after."""
        overlay, sound = self._overlay, None
        if self._config.sound and self._get_sample_rate is not None and CAN_PASS_PIPES:
            sound = SoundBuffer(self._get_sample_rate(), self._fps)
        read_ends, write_ends = [], []
        feeds: list[PipeFeed] = []
        try:
            for _ in filter(None, (overlay, sound)):
                read_end, write_end = os.pipe()
                read_ends.append(read_end)
                write_ends.append(write_end)
            overlay_input = read_ends[0] if overlay is not None else None
            sound_input = (read_ends[-1], sound.sample_rate) if sound is not None else None
            command = self._build_command(self._config, urls, overlay_input, sound_input)
            self._process = self._popen(command, **({"pass_fds": read_ends} if read_ends else {}))
            # A feed owns its pipe as soon as it is created.
            if overlay is not None:
                feeds.append(OverlayFeed(write_ends.pop(0), overlay, self._fps))
            if sound is not None:
                feeds.append(SoundFeed(write_ends.pop(0), sound, self._fps))
        except BaseException:
            for feed in feeds:
                feed.close()
            for write_end in write_ends:
                os.close(write_end)
            raise
        finally:
            for read_end in read_ends:
                os.close(read_end)
        self._sound = sound
        return feeds

    @staticmethod
    def _popen(command: list[str], **options) -> subprocess.Popen:
        return subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **options
        )

    def _set_state(self, state: str, message: str) -> None:
        with self._lock:
            if state != self._state:
                self._since = datetime.now(timezone.utc)
            self._state = state
            self._message = message

    def _supervise(self) -> None:
        stop_event = self._stop_event
        failures = 0
        try:
            while not stop_event.is_set():
                started = time.monotonic()
                reason = self._run_ffmpeg(stop_event, started)
                if stop_event.is_set():
                    break

                ran_for = time.monotonic() - started
                if ran_for >= STABLE_AFTER_SECONDS:
                    failures = 0
                delay = RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)]
                failures += 1
                self._restarts += 1
                self._set_state("retrying", f"{reason} Trying again in {delay} s.")
                console.print(
                    f"Stream: ffmpeg ended after {ran_for:.0f} s: {reason} Trying again in {delay} s.",
                    style="yellow",
                    markup=False,
                    highlight=False,
                )
                stop_event.wait(delay)
        finally:
            self._capturing = False
            self._process = None
            if self._overlay is not None:
                self._overlay.stop()

    def _run_ffmpeg(self, stop_event: threading.Event, started: float) -> str:
        """
        Runs ffmpeg once, until it ends or the stream stops, and tidies up after it. Nothing that goes wrong
        in here may end the thread, or the stream would be gone for good.

        :return: Why it ended.
        """
        error_lines: deque[str] = deque(maxlen=10)
        problem = ""
        secrets: list[str] = []
        recordings: list[str] = []
        feeds: list[PipeFeed] = []
        reader: threading.Thread | None = None
        self._process = None
        try:
            urls, secrets = self._prepare_urls(self._config)
            urls, recordings = self._reserve_recordings(urls)
            self._destinations = [hide_secrets(url, secrets) for url in urls]
            feeds = self._start_ffmpeg(urls)
            reader = threading.Thread(target=self._read_errors, args=(self._process, error_lines, secrets), daemon=True)
            reader.start()
            self._feed(self._process, stop_event, started, feeds)
        except (StreamConfigError, OSError) as error:
            # `start()` has checked the settings, so this may pass, such as an update of ffmpeg.
            problem = hide_secrets(str(error), secrets)
        except Exception as error:
            problem = hide_secrets(f"Unexpected error ({type(error).__name__}: {error}).", secrets)

        def close_errors() -> None:
            if reader is not None and reader.ident is not None:
                reader.join(timeout=1)
            process.stderr.close()

        process = self._process
        steps: list[Callable[[], None]] = [feed.close for feed in feeds]
        if process is not None:
            steps += [lambda: self._finish(process), close_errors]
        steps.append(lambda: remove_empty_recordings(recordings))
        for step in steps:
            # Each on its own, so that ffmpeg is also ended when something before that fails.
            try:
                step()
            except Exception as error:
                message = hide_secrets(f"{type(error).__name__}: {error}", secrets)
                console.print(f"Stream: can't tidy up: {message}", style="yellow", markup=False, highlight=False)

        if problem:
            return problem
        exit_code = process.returncode if process is not None else None
        return error_lines[-1] if error_lines else f"ffmpeg ended (exit code {exit_code})."

    def _feed(
        self,
        process: subprocess.Popen,
        stop_event: threading.Event,
        started: float,
        feeds: Iterable[PipeFeed] = (),
    ) -> None:
        """
        Writes the newest frame to ffmpeg at a fixed rate, until ffmpeg ends or the stream stops.

        :raises StreamConfigError: If ffmpeg has to start again because the sound's sample rate changed.
        """
        interval = 1 / self._fps
        next_frame = time.monotonic()
        warned_about_lag = False
        frames_sent = 0
        while not stop_event.is_set() and process.poll() is None:
            late_by = max(0.0, time.monotonic() - next_frame)
            for feed in feeds:
                feed.before_frame(frames_sent + 1, late_by)
            write_started = time.monotonic()
            try:
                process.stdin.write(self._latest_frame or self._black_frame)
            except (BrokenPipeError, OSError, ValueError):
                return
            frames_sent += 1
            if self._sound is not None and self._sound.sample_rate != self._get_sample_rate():
                # Another sound device, such as after plugging in a headset.
                raise StreamConfigError("The sound device has changed.")
            now = time.monotonic()
            if self._state == "live" and now - write_started >= PAUSE_SECONDS:
                self._pauses += 1
                self._longest_pause = max(self._longest_pause, now - write_started)
            if self._state != "live" and now - started >= LIVE_AFTER_SECONDS:
                self._set_state("live", "")
            next_frame += interval
            if next_frame > now:
                stop_event.wait(next_frame - now)
            elif now - next_frame > MAX_LAG_SECONDS:
                # ffmpeg can't keep up (CPU too slow for the preset, or the network.) Skip ahead
                # rather than send a burst of old frames.
                next_frame = now
                if not warned_about_lag:
                    warned_about_lag = True
                    console.print(
                        "[yellow]Stream: ffmpeg can't keep up. Try a faster `encoder_preset`, a lower `fps` "
                        "or `resolution` in stream.yml, or check the upload speed.[/]"
                    )

    @staticmethod
    def _finish(process: subprocess.Popen) -> None:
        """Closes ffmpeg's input (so it finishes the stream properly), and stops it if it doesn't."""
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def _read_errors(self, process: subprocess.Popen, lines: deque, secrets: list[str]) -> None:
        for raw_line in process.stderr:
            line = hide_secrets(raw_line.decode("utf-8", errors="replace").strip(), secrets)
            if not line:
                continue
            lines.append(line)
            if len(self._destinations) > 1:
                self._warn(line)

    def _warn(self, line: str) -> None:
        """
        With several destinations ffmpeg keeps running when one fails, so its messages are the only
        sign of that. They repeat with every new try, so the console gets one now and then.
        """
        now = time.monotonic()
        if not self._warning or now - self._warning_time >= WARNING_SECONDS:
            console.print(f"Stream: {line}", style="yellow", markup=False, highlight=False)
        self._warning = line
        self._warning_time = now


_stream_output: StreamOutput | None = None


def get_stream_output() -> StreamOutput | None:
    """The bot's stream output (set up by the main loop once the profile is loaded), or `None`."""
    return _stream_output


def set_stream_output(stream_output: StreamOutput | None) -> None:
    global _stream_output
    _stream_output = stream_output
