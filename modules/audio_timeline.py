"""Sample-based, non-destructive timeline edits and waveform PCM preparation."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

import numpy as np

from modules.music_video import OperationCancelled, run_cancellable

SAMPLE_RATE = 44100
BLOCK = 65536
EDIT_KINDS = {"silence", "split", "cut", "trim", "fade_in", "fade_out"}


@dataclass(frozen=True)
class TimelineEdit:
    """An operation in timeline frames, optionally limited to a named track."""

    kind: str
    start: int
    end: int
    track: str | None = None

    def __post_init__(self):
        """Reject invalid operations and incompatible scopes."""
        if (self.kind not in EDIT_KINDS or type(self.start) is not int
                or type(self.end) is not int or self.start < 0 or self.end < self.start):
            raise ValueError("Invalid audio timeline edit.")
        if (self.kind == "split") != (self.start == self.end):
            raise ValueError("Split needs a single position; other edits need a range.")
        if self.track is not None and (not isinstance(self.track, str) or not self.track):
            raise ValueError("Invalid edit track name.")
        if self.kind == "cut" and self.track is not None:
            raise ValueError("Ripple delete must apply to all tracks to preserve synchronization.")

    def resulting_length(self, length):
        """Validate the edit against the timeline and return its resulting frame count."""
        if self.end > length or (self.kind == "split" and self.start in (0, length)):
            raise ValueError("Edit is outside the audio timeline.")
        if self.kind == "cut":
            length -= self.end - self.start
        elif self.kind == "trim" and self.track is None:
            length = self.end - self.start
        if length <= 0:
            raise ValueError("The timeline must retain some audio.")
        return length

    def applies_to(self, name):
        """Return whether this edit affects the named audio lane."""
        return self.track is None or self.track == name


@dataclass(frozen=True)
class AudioTimeline:
    """Immutable edit history and undo/redo cursor, saved with the audio project."""

    edits: tuple[TimelineEdit, ...] = ()
    cursor: int = 0

    def __post_init__(self):
        """Validate the history cursor and operation types."""
        object.__setattr__(self, "edits", tuple(self.edits))
        if (type(self.cursor) is not int or not 0 <= self.cursor <= len(self.edits)
                or any(not isinstance(edit, TimelineEdit) for edit in self.edits)):
            raise ValueError("Invalid timeline history.")

    @property
    def active(self):
        """Operations currently applied, excluding the redo history."""
        return self.edits[:self.cursor]

    def length(self, source_frames):
        """Return the current timeline duration in frames."""
        length = source_frames
        for edit in self.active:
            length = edit.resulting_length(length)
        return length

    def validate(self, source_frames):
        """Validate the complete saved history, including redo operations."""
        length = source_frames
        for edit in self.edits:
            length = edit.resulting_length(length)

    def append(self, edit, source_frames):
        """Apply a new operation and discard any superseded redo history."""
        edit.resulting_length(self.length(source_frames))
        edits = (*self.active, edit)
        return AudioTimeline(edits, len(edits))

    def undo(self):
        """Return the history with one fewer applied operation."""
        return replace(self, cursor=max(0, self.cursor - 1))

    def redo(self):
        """Return the history with the next saved operation applied."""
        return replace(self, cursor=min(len(self.edits), self.cursor + 1))

    def split_points(self, name, source_frames):
        """Map split and ripple-join markers into the current lane's timeline."""
        points = set()
        for edit in self.active:
            if not edit.applies_to(name):
                continue
            if edit.kind == "split":
                points.add(edit.start)
            elif edit.kind == "cut":
                points = {point if point < edit.start else point - (edit.end - edit.start)
                          for point in points if point < edit.start or point >= edit.end}
                points.add(edit.start)
            elif edit.kind == "trim" and edit.track is None:
                points = {point - edit.start for point in points if edit.start < point < edit.end}
        length = self.length(source_frames)
        return sorted(point for point in points if 0 < point < length)

    def changes_audio(self, name):
        """Return whether the active operations change samples for this lane."""
        return any(edit.kind != "split" and edit.applies_to(name) for edit in self.active)


def source_frame_count(path):
    """Probe WAV duration and convert it to the project sample rate."""
    tool = shutil.which("ffprobe")
    if not tool:
        raise RuntimeError("ffprobe is required. Install FFmpeg and try again.")
    result = subprocess.run(
        [tool, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=duration_ts,time_base,duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    stream = json.loads(result.stdout)["streams"][0]
    if "duration_ts" in stream and "time_base" in stream:
        duration = Fraction(stream["duration_ts"]) * Fraction(stream["time_base"])
    else:
        duration = Fraction(stream["duration"])
    frames = round(duration * SAMPLE_RATE)
    if frames <= 0:
        raise ValueError("Audio has no playable frames.")
    return frames


def _check_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Operation cancelled.")


def _move_frames(samples, destination, start, end, cancel_event):
    """Move overlapping data toward the start in bounded-memory blocks."""
    if destination == start:
        return
    for offset in range(start, end, BLOCK):
        _check_cancelled(cancel_event)
        block = samples[offset:min(offset + BLOCK, end)].copy()
        target = destination + offset - start
        samples[target:target + len(block)] = block


def _silence(samples, start, end, cancel_event):
    for offset in range(start, end, BLOCK):
        _check_cancelled(cancel_event)
        samples[offset:min(offset + BLOCK, end)] = 0


def materialize_audio(source, output, timeline, name, source_frames, cancel_event=None, filters=None):
    """Decode stereo float PCM at 44.1 kHz and apply timeline edits in a scratch file.

    Optional FFmpeg enhancement filters run before the edits. All lanes are
    padded or clipped to the original duration before replaying shared cuts.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required. Install FFmpeg and try again.")
    timeline.length(source_frames)
    _check_cancelled(cancel_event)
    output = Path(output)
    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", source]
    if filters:
        command.extend(["-af", filters])
    command.extend(["-ar", str(SAMPLE_RATE), "-ac", "2", "-f", "f32le", output])
    run_cancellable(command, cancel_event)
    with output.open("r+b") as stream:
        stream.truncate(source_frames * 8)
    length = source_frames
    samples = np.memmap(output, dtype="<f4", mode="r+", shape=(source_frames, 2))
    try:
        for edit in timeline.active:
            _check_cancelled(cancel_event)
            if not edit.applies_to(name):
                continue
            start, end = edit.start, edit.end
            if edit.kind == "silence":
                _silence(samples, start, end, cancel_event)
            elif edit.kind == "cut":
                _move_frames(samples, start, end, length, cancel_event)
            elif edit.kind == "trim":
                if edit.track is None:
                    _move_frames(samples, 0, start, end, cancel_event)
                else:
                    _silence(samples, 0, start, cancel_event)
                    _silence(samples, end, length, cancel_event)
            elif edit.kind in ("fade_in", "fade_out"):
                for offset in range(start, end, BLOCK):
                    _check_cancelled(cancel_event)
                    stop = min(offset + BLOCK, end)
                    gain = (np.arange(offset, stop) - start) / max(1, end - start - 1)
                    if edit.kind == "fade_out":
                        gain = 1 - gain
                    samples[offset:stop] *= gain[:, None]
            length = edit.resulting_length(length)
        samples.flush()
    finally:
        del samples
    with output.open("r+b") as stream:
        stream.truncate(length * 8)
    _check_cancelled(cancel_event)
    return output


@dataclass(frozen=True)
class WaveformData:
    """Disk-backed stereo PCM and its compact peak envelope for interactive plots."""

    path: Path
    frames: int
    block_size: int
    peaks: np.ndarray
    cache_key: tuple | None = None

    def view(self, start, end, target=1500):
        """Return time coordinates and min/max peaks for a visible frame range."""
        start = max(0, min(self.frames - 1, int(start)))
        end = max(start + 1, min(self.frames, int(end)))
        stride = max(1, (end - start + target - 1) // target)
        if stride >= self.block_size:
            first = start // self.block_size
            last = min(len(self.peaks), (end + self.block_size - 1) // self.block_size)
            blocks = self.peaks[first:last]
            step = max(1, stride // self.block_size)
            x = (np.arange(first, last, step) * self.block_size) / SAMPLE_RATE
            lows = np.minimum.reduceat(blocks[:, 0], np.arange(0, len(blocks), step))
            highs = np.maximum.reduceat(blocks[:, 1], np.arange(0, len(blocks), step))
        else:
            samples = np.memmap(self.path, dtype="<f4", mode="r", shape=(self.frames, 2))
            visible = samples[start:end]
            offsets = np.arange(0, len(visible), stride)
            lows = np.minimum.reduceat(visible.min(axis=1), offsets)
            highs = np.maximum.reduceat(visible.max(axis=1), offsets)
            x = (start + offsets) / SAMPLE_RATE
            del visible, samples
        return np.repeat(x, 2), np.column_stack((lows, highs)).ravel()


def waveform_data(path, cancel_event=None, block_size=256):
    """Build a stereo peak envelope from a materialized float PCM file."""
    path = Path(path)
    frames = path.stat().st_size // 8
    if frames <= 0:
        raise ValueError("Waveform has no audio samples.")
    samples = np.memmap(path, dtype="<f4", mode="r", shape=(frames, 2))
    peaks = []
    chunk_size = block_size * 256
    for start in range(0, frames, chunk_size):
        _check_cancelled(cancel_event)
        chunk = samples[start:min(start + chunk_size, frames)]
        if not np.isfinite(chunk).all():
            raise ValueError("Audio waveform contains invalid samples.")
        offsets = np.arange(0, len(chunk), block_size)
        lows = np.minimum.reduceat(chunk.min(axis=1), offsets)
        highs = np.maximum.reduceat(chunk.max(axis=1), offsets)
        peaks.append(np.column_stack((lows, highs)))
    del samples
    return WaveformData(path, frames, block_size, np.concatenate(peaks))
