"""Sample-based, non-destructive timeline edits and waveform PCM preparation."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

import numpy as np

from modules.music_video import OperationCancelled, run_cancellable

SAMPLE_RATE = 44100
BLOCK = 65536
EDIT_KINDS = {"silence", "split", "cut", "trim", "fade_in", "fade_out", "import", "move"}
PLACEMENT_KINDS = {"import", "move"}
PRIMARY_RECORDING = "original"


@dataclass(frozen=True)
class TimelineEdit:
    """An operation in timeline frames, optionally limited to a named track."""

    kind: str
    start: int
    end: int
    track: str | None = None
    recording: str | None = None
    origin: int | None = None

    def __post_init__(self):
        """Reject invalid operations and incompatible scopes."""
        if (self.kind not in EDIT_KINDS or type(self.start) is not int
                or type(self.end) is not int or self.start < 0 or self.end < self.start):
            raise ValueError("Invalid audio timeline edit.")
        if (self.kind == "split") != (self.start == self.end):
            raise ValueError("Split needs a single position; other edits need a range.")
        if self.track is not None and (not isinstance(self.track, str) or not self.track):
            raise ValueError("Invalid edit track name.")
        if self.kind == "cut" and (self.track is not None or self.recording is not None):
            raise ValueError("Ripple delete must apply to all tracks to preserve synchronization.")
        if self.kind in PLACEMENT_KINDS:
            if self.track is not None or not isinstance(self.recording, str) or not self.recording:
                raise ValueError("Placement requires a recording identifier.")
            if self.kind == "move" and (type(self.origin) is not int or self.origin < 0):
                raise ValueError("Move requires the previous recording position.")
            if self.kind == "import" and (self.origin is not None or self.recording == PRIMARY_RECORDING):
                raise ValueError("Invalid recording import.")
        elif (self.origin is not None or (self.recording is not None and
              (not isinstance(self.recording, str) or not self.recording or self.track is not None))):
            raise ValueError("Use either a recording or a track as the edit scope.")

    def resulting_length(self, length):
        """Validate the edit against the timeline and return its resulting frame count."""
        if self.kind in PLACEMENT_KINDS:
            if self.kind == "move" and self.origin + self.end - self.start > length:
                raise ValueError("Recording move is outside the audio timeline.")
            return max(length, self.end)
        if self.end > length or (self.kind == "split" and self.start in (0, length)):
            raise ValueError("Edit is outside the audio timeline.")
        if self.kind == "cut":
            length -= self.end - self.start
        elif self.kind == "trim" and self.track is None and self.recording is None:
            length = self.end - self.start
        if length <= 0:
            raise ValueError("The timeline must retain some audio.")
        return length

    def applies_to(self, name, recording=PRIMARY_RECORDING):
        """Return whether this edit affects the named audio lane."""
        if self.kind in PLACEMENT_KINDS:
            return True
        return (self.track is None or self.track == name) and (self.recording is None or self.recording == recording)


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
        bounds = {PRIMARY_RECORDING: (0, source_frames)}
        for edit in self.edits:
            length = edit.resulting_length(length)
            if edit.kind == "import":
                if edit.recording in bounds:
                    raise ValueError("Recording was already imported.")
                bounds[edit.recording] = (edit.start, edit.end)
            elif edit.kind == "move":
                previous = (edit.origin, edit.origin + edit.end - edit.start)
                if bounds.get(edit.recording) != previous:
                    raise ValueError("Recording move does not match its previous position.")
                bounds[edit.recording] = (edit.start, edit.end)
            elif edit.recording is not None and edit.recording not in bounds:
                raise ValueError("Recording has not been imported.")
            elif edit.kind == "cut" or (edit.kind == "trim" and edit.track is None and edit.recording is None):
                bounds = {recording: _cut_bounds(span, edit) for recording, span in bounds.items()}

    def append(self, edit, source_frames):
        """Apply a new operation and discard any superseded redo history."""
        edits = (*self.active, edit)
        history = AudioTimeline(edits, len(edits))
        history.validate(source_frames)
        return history

    def undo(self):
        """Return the history with one fewer applied operation."""
        return replace(self, cursor=max(0, self.cursor - 1))

    def redo(self):
        """Return the history with the next saved operation applied."""
        return replace(self, cursor=min(len(self.edits), self.cursor + 1))

    def split_points(self, name, source_frames, recording=PRIMARY_RECORDING):
        """Map split and ripple-join markers into the current lane's timeline."""
        points = set()
        present = recording == PRIMARY_RECORDING
        for edit in self.active:
            if edit.kind == "import" and edit.recording == recording:
                present = True
                points = {edit.start, edit.end}
            if not present:
                continue
            if not edit.applies_to(name, recording):
                continue
            if edit.kind == "split":
                points.add(edit.start)
            elif edit.kind == "cut":
                points = {point if point < edit.start else point - (edit.end - edit.start)
                          for point in points if point < edit.start or point >= edit.end}
                points.add(edit.start)
            elif edit.kind == "trim" and edit.track is None and edit.recording is None:
                points = {point - edit.start for point in points if edit.start < point < edit.end}
            elif edit.kind == "move" and edit.recording == recording:
                delta = edit.start - edit.origin
                points = {point + delta for point in points
                          if edit.origin <= point <= edit.origin + edit.end - edit.start}
                points.update((edit.start, edit.end))
        length = self.length(source_frames)
        return sorted(point for point in points if 0 < point < length)

    def changes_audio(self, name, recording=PRIMARY_RECORDING):
        """Return whether the active operations change samples for this lane."""
        return any(edit.kind != "split" and edit.applies_to(name, recording) for edit in self.active)

    def recording_bounds(self, recording, source_frames):
        """Return the current recording span, or None for an undone import."""
        bounds = (0, source_frames) if recording == PRIMARY_RECORDING else None
        for edit in self.active:
            if edit.kind == "import" and edit.recording == recording:
                bounds = (edit.start, edit.end)
            elif bounds is not None:
                if edit.kind == "move" and edit.recording == recording:
                    bounds = (edit.start, edit.end)
                elif edit.kind == "cut" or (edit.kind == "trim" and edit.track is None and edit.recording is None):
                    bounds = _cut_bounds(bounds, edit)
        return bounds

    def move_recording(self, recording, position, source_frames):
        """Place the surviving recording and all its stems at a new timeline position."""
        bounds = self.recording_bounds(recording, source_frames)
        if bounds is None or bounds[0] == bounds[1]:
            raise ValueError("The recording has no remaining audio to position.")
        if position == bounds[0]:
            return self
        return self.append(TimelineEdit("move", position, position + bounds[1] - bounds[0],
                                        recording=recording, origin=bounds[0]), source_frames)


def _cut_bounds(bounds, edit):
    if edit.kind == "cut":
        return tuple(point if point <= edit.start else
                     max(edit.start, point - (edit.end - edit.start)) for point in bounds)
    return tuple(max(0, min(edit.end - edit.start, point - edit.start)) for point in bounds)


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


def _copy_recording(decoded, samples, start, length, cancel_event):
    count = min(length, len(decoded))
    for offset in range(0, count, BLOCK):
        _check_cancelled(cancel_event)
        stop = min(offset + BLOCK, count)
        samples[start + offset:start + stop] = decoded[offset:stop]


def _relocate_recording(samples, edit, cancel_event):
    length = edit.end - edit.start
    origin = edit.origin
    if edit.start > origin:
        for stop in range(length, 0, -BLOCK):
            _check_cancelled(cancel_event)
            start = max(0, stop - BLOCK)
            samples[edit.start + start:edit.start + stop] = samples[origin + start:origin + stop].copy()
        _silence(samples, origin, min(origin + length, edit.start), cancel_event)
    elif edit.start < origin:
        _move_frames(samples, edit.start, origin, origin + length, cancel_event)
        _silence(samples, max(origin, edit.end), origin + length, cancel_event)


def materialize_audio(source, output, timeline, name, source_frames, cancel_event=None, filters=None,
                      *, recording=PRIMARY_RECORDING):
    """Decode stereo PCM and replay imports, group placements and timeline edits.

    The primary recording begins at zero. Other recordings enter at their
    historical import operation, so earlier timeline cuts cannot affect them.
    Optional enhancement filters run before edits. All lanes share the final
    timeline length.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required. Install FFmpeg and try again.")
    _check_cancelled(cancel_event)
    output = Path(output)
    if output.resolve() == Path(source).resolve():
        raise ValueError("Choose a scratch file separate from the source audio.")
    length = maximum = source_frames
    for edit in timeline.active:
        length = edit.resulting_length(length)
        maximum = max(maximum, length)
    with tempfile.TemporaryDirectory(prefix=".decoded-", dir=output.parent) as directory:
        pcm = Path(directory) / "source.f32"
        command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", source]
        if filters:
            command.extend(["-af", filters])
        command.extend(["-ar", str(SAMPLE_RATE), "-ac", "2", "-f", "f32le", pcm])
        run_cancellable(command, cancel_event)
        frames = pcm.stat().st_size // 8
        if not frames:
            raise ValueError("Recording contains no playable audio samples.")
        decoded = np.memmap(pcm, dtype="<f4", mode="r", shape=(frames, 2))
        with output.open("wb") as stream:
            stream.truncate(maximum * 8)
        samples = np.memmap(output, dtype="<f4", mode="r+", shape=(maximum, 2))
        present = recording == PRIMARY_RECORDING
        length = source_frames
        try:
            if present:
                _copy_recording(decoded, samples, 0, source_frames, cancel_event)
            for edit in timeline.active:
                _check_cancelled(cancel_event)
                next_length = edit.resulting_length(length)
                if next_length > length:
                    _silence(samples, length, next_length, cancel_event)
                start, end = edit.start, edit.end
                if edit.kind == "import" and edit.recording == recording:
                    present = True
                    _copy_recording(decoded, samples, start, end - start, cancel_event)
                elif present and edit.kind == "move" and edit.recording == recording:
                    _relocate_recording(samples, edit, cancel_event)
                elif present and edit.applies_to(name, recording):
                    if edit.kind == "silence":
                        _silence(samples, start, end, cancel_event)
                    elif edit.kind == "cut":
                        _move_frames(samples, start, end, length, cancel_event)
                    elif edit.kind == "trim":
                        if edit.track is None and edit.recording is None:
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
                length = next_length
            samples.flush()
        finally:
            del samples, decoded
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

    def view(self, start, end, target=1500, *, channel=None):
        """Return time and peaks for left (0), right (1), or combined stereo."""
        if channel not in (None, 0, 1):
            raise ValueError("Select the left or right audio channel.")
        start = max(0, min(self.frames - 1, int(start)))
        end = max(start + 1, min(self.frames, int(end)))
        stride = max(1, (end - start + target - 1) // target)
        if stride >= self.block_size:
            first = start // self.block_size
            last = min(len(self.peaks), (end + self.block_size - 1) // self.block_size)
            blocks = self.peaks[first:last]
            step = max(1, stride // self.block_size)
            x = (np.arange(first, last, step) * self.block_size) / SAMPLE_RATE
            low = blocks[:, 0]
            high = blocks[:, 1]
            offsets = np.arange(0, len(blocks), step)
            lows = np.minimum.reduceat(low.min(axis=1) if channel is None else low[:, channel], offsets)
            highs = np.maximum.reduceat(high.max(axis=1) if channel is None else high[:, channel], offsets)
        else:
            samples = np.memmap(self.path, dtype="<f4", mode="r", shape=(self.frames, 2))
            visible = samples[start:end]
            offsets = np.arange(0, len(visible), stride)
            lows = np.minimum.reduceat(visible.min(axis=1) if channel is None else visible[:, channel], offsets)
            highs = np.maximum.reduceat(visible.max(axis=1) if channel is None else visible[:, channel], offsets)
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
        lows = np.minimum.reduceat(chunk, offsets, axis=0)
        highs = np.maximum.reduceat(chunk, offsets, axis=0)
        peaks.append(np.stack((lows, highs), axis=1))
    del samples
    return WaveformData(path, frames, block_size, np.concatenate(peaks))
