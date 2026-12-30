"""
What the bot's own stream (`modules/stream_output.py`) sends to ffmpeg besides the game's picture: the
overlay's pictures and the game's sound. Each goes through a pipe of its own, and a thread of its own
writes it (`PipeFeed`), so that a slow reader never holds up the game's frames.

ffmpeg goes by the amount it gets: one second of video is `fps` frames, one overlay picture and
`sample_rate` samples. So each feed is told about every frame that was sent, and adds its share. That
keeps picture and sound together for as long as the stream runs, also after the bot has stalled.
"""

import os
import queue
import threading
from typing import TYPE_CHECKING

import numpy

if TYPE_CHECKING:
    from modules.stream_overlay import OverlayPictures

# The overlay's pictures are this far ahead of the game's frames. ffmpeg only shows a picture once it
# has the next one, and only sees where a PNG ends when another one starts, so it would wait otherwise.
OVERLAY_PICTURES_AHEAD = 3

# One sample is 16 bits for the left and 16 for the right side.
BYTES_PER_SAMPLE = 4
# How much sound is kept ready. The game makes it in uneven steps, so without this there would be gaps.
# It is also how far the sound is behind the picture, which nobody notices below about a tenth of a second.
SOUND_TARGET_SECONDS = 0.07
# Outside of target ± this, the sound is played slightly faster or slower, by up to this part.
SOUND_TOLERANCE_SECONDS = 0.03
SOUND_LARGEST_STRETCH = 0.005
# With this much too much (the bot caught up after a pause), the oldest sound is left out.
SOUND_LIMIT_SECONDS = 0.25
# While ffmpeg takes nothing (the connection has a pause), up to this much is kept for afterwards. More than
# `MAX_LAG_SECONDS` in stream_output.py, up to which the stream catches up.
SOUND_KEPT_SECONDS = 3
# ffmpeg only starts to read the video once it has some sound, so the stream begins with this much silence.
SOUND_LEAD_SECONDS = 0.5


class PipeFeed:
    """Writes to one of ffmpeg's pipes on a thread of its own. Owns the pipe's descriptor from the start."""

    def __init__(self, descriptor: int, name: str):
        self._descriptor = descriptor
        self._queue: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._write, name=name, daemon=True)
        try:
            self._thread.start()
        except BaseException:
            os.close(descriptor)
            raise

    def before_frame(self, number: int, late_by: float = 0) -> None:
        """
        Called before every video frame with its number, from 1. Not after it: ffmpeg may be waiting for
        what this adds before it reads on, and then the frame could never be written.

        :param late_by: How many seconds ago the frame was due. The ones after it follow without a wait then.
        """
        raise NotImplementedError

    def close(self) -> None:
        self._queue.put(None)

    def _write(self) -> None:
        try:
            with os.fdopen(self._descriptor, "wb", buffering=0) as pipe:
                while (data := self._queue.get()) is not None:
                    remaining = memoryview(data)
                    while remaining:
                        remaining = remaining[pipe.write(remaining) :]
        except OSError:
            pass  # ffmpeg ended, which `StreamOutput` handles


class OverlayFeed(PipeFeed):
    """The newest overlay picture, once per second of video."""

    def __init__(self, descriptor: int, pictures: "OverlayPictures", fps: int):
        super().__init__(descriptor, "Stream overlay feed")
        self._pictures = pictures
        self._fps = fps
        for _ in range(OVERLAY_PICTURES_AHEAD):
            self._queue.put(pictures.latest)

    def before_frame(self, number: int, late_by: float = 0) -> None:
        if number % self._fps == 0:
            self._queue.put(self._pictures.latest)


class SoundFeed(PipeFeed):
    """The game's sound, as long as the video (up to the start of the newest frame.)"""

    def __init__(self, descriptor: int, buffer: "SoundBuffer", fps: int):
        super().__init__(descriptor, "Stream sound feed")
        self._buffer = buffer
        self._fps = fps
        self._samples_sent = int(SOUND_LEAD_SECONDS * buffer.sample_rate)
        self._queue.put(bytes(self._samples_sent * BYTES_PER_SAMPLE))

    def before_frame(self, number: int, late_by: float = 0) -> None:
        # Everything up to the moment this frame is shown. The game has yet to make what is heard during it.
        # Not every frame rate divides the sample rate, so count from the start instead of rounding each time.
        samples = (number - 1) * self._buffer.sample_rate // self._fps - self._samples_sent
        # The first frames already have their sound: the silence that was sent ahead.
        if samples > 0:
            self._queue.put(self._buffer.take(samples, late_by))
            self._samples_sent += samples


class SoundBuffer:
    """
    Sits between the game, which makes sound at its own pace, and the stream, which needs the same amount
    for every video frame. If the game makes none (paused, unthrottled), the stream gets silence.
    """

    def __init__(self, sample_rate: int, fps: int):
        self.sample_rate = sample_rate
        self._seconds_per_frame = 1 / fps
        self._lock = threading.Lock()
        self._sound = bytearray()
        # Silence until the target is reached, at the start and after the sound ran out.
        self._filling = True

    def add(self, sound: bytes) -> None:
        """Called by the main thread after every emulated frame."""
        with self._lock:
            self._sound += sound
            self._remove(max(0, len(self._sound) - self._bytes(self._seconds_per_frame + SOUND_KEPT_SECONDS)))

    def take(self, samples: int, late_by: float = 0) -> bytes:
        """
        :param late_by: How many seconds of sound the stream is about to ask for in one go, to catch up.
        :return: Exactly this many samples.
        """
        wanted = samples * BYTES_PER_SAMPLE
        target = self._bytes(SOUND_TARGET_SECONDS)
        with self._lock:
            left_over = len(self._sound) - wanted
            if left_over < (target if self._filling else 0):
                # While filling, what is there stays for later. Otherwise the sound has just run out.
                rest = b"" if self._filling else self._remove(len(self._sound))
                self._filling = True
                return rest.ljust(wanted, b"\0")
            surplus = left_over - self._bytes(late_by) - target
            if surplus > 0 and (self._filling or surplus > self._bytes(SOUND_LIMIT_SECONDS)):
                # Too much has gathered, which would keep the sound behind the picture.
                self._remove(surplus)
                surplus = 0
            self._filling = False
            return self._remove_stretched(samples, surplus // BYTES_PER_SAMPLE)

    def _remove_stretched(self, samples: int, surplus: int) -> bytes:
        """
        Takes a few samples more or less than asked for if the surplus is outside of the tolerance, and
        spreads the difference evenly. Leaving out or repeating single samples would be heard as crackling.
        """
        tolerance = int(SOUND_TOLERANCE_SECONDS * self.sample_rate)
        largest = max(1, int(samples * SOUND_LARGEST_STRETCH))
        outside = max(0, surplus - tolerance) + min(0, surplus + tolerance)
        used = samples + max(-largest, min(largest, outside))
        if used == samples or used < 1:
            return self._remove(samples * BYTES_PER_SAMPLE)
        # With the first sample of what comes next, as the last ones may lie between the two.
        sound = numpy.frombuffer(bytes(self._sound[: (used + 1) * BYTES_PER_SAMPLE]), dtype="<i2").reshape(-1, 2)
        positions = numpy.arange(samples) * (used / samples)
        channels = [numpy.interp(positions, numpy.arange(len(sound)), sound[:, side]) for side in (0, 1)]
        self._remove(used * BYTES_PER_SAMPLE)
        return numpy.stack(channels, axis=1).round().astype("<i2").tobytes()

    def _bytes(self, seconds: float) -> int:
        return int(seconds * self.sample_rate) * BYTES_PER_SAMPLE

    def _remove(self, count: int) -> bytes:
        sound = bytes(self._sound[:count])
        del self._sound[:count]
        return sound
