"""Buffered audio preview playback with adjustable FFmpeg graphic EQ filters."""

from __future__ import annotations

import shutil
from dataclasses import replace
from fractions import Fraction

import av
import numpy as np
from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QtAudio

from modules.audio_post_processing import (
    MAX_PEAK, TrackSettings, after_graphic_eq_filters, graphic_eq_filters,
)
from modules.audio_timeline import SAMPLE_RATE


BLOCK_FRAMES = 1024
QUEUE_FRAMES = SAMPLE_RATE // 12
BYTES_PER_FRAME = 4  # Stereo signed 16-bit playback PCM.


class _TrackFilter:
    """Keep FFmpeg filter state across successive preview blocks."""

    def __init__(self, settings, enhancements):
        self.settings = settings
        self.graph = av.filter.Graph()
        self.graph.threads = 1
        source = self.graph.add_abuffer(sample_rate=SAMPLE_RATE, format="fltp", layout="stereo",
                                        time_base=Fraction(1, SAMPLE_RATE))
        self.bands = [self.graph.add("equalizer", args)
                      for args in graphic_eq_filters(settings, include_flat=True)] if enhancements else []
        downstream = []
        for expression in after_graphic_eq_filters(settings):
            name, _, args = expression.partition("=")
            downstream.append(self.graph.add(name, args))
        output_format = self.graph.add("aformat", "sample_fmts=fltp:channel_layouts=stereo")
        sink = self.graph.add("abuffersink")
        self.graph.link_nodes(source, *self.bands, *downstream, output_format, sink)
        self.graph.configure()
        self.offset = 0

    def update_eq(self, settings):
        old = TrackSettings().graphic_eq if self.settings.graphic_eq_bypass else self.settings.graphic_eq
        new = TrackSettings().graphic_eq if settings.graphic_eq_bypass else settings.graphic_eq
        for node, previous, gain in zip(self.bands, old, new):
            if gain != previous:
                node.process_command("g", str(gain))
        self.settings = settings

    def process(self, samples):
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(samples.T), format="fltp", layout="stereo")
        frame.sample_rate = SAMPLE_RATE
        frame.time_base = Fraction(1, SAMPLE_RATE)
        frame.pts = self.offset
        self.offset += len(samples)
        self.graph.push(frame)
        return self.graph.pull().to_ndarray().T


class PlaybackMixer:
    """Read prepared lanes in blocks, applying current EQ and mixing stereo samples."""

    def __init__(self, preview):
        self.preview = preview
        self._sources = [np.memmap(track.path, dtype="<f4", mode="r", shape=(track.frames, 2))
                         for track in preview.tracks]
        self._settings = [track.settings for track in preview.tracks]
        self.reset()

    def reset(self):
        """Clear filter history at a transport discontinuity, retaining current band gains."""
        self._filters = [_TrackFilter(settings, self.preview.enhancements) for settings in self._settings]
        self._peak_gain = 1.0

    def update_eq(self, name, settings):
        """Update one audible lane without rebuilding the graph or stopping playback."""
        if not self.preview.enhancements:
            return
        for index, track in enumerate(self.preview.tracks):
            if track.name == name:
                updated = replace(self._settings[index], graphic_eq=settings.graphic_eq,
                                  graphic_eq_bypass=settings.graphic_eq_bypass)
                self._settings[index] = updated
                self._filters[index].update_eq(updated)

    def read(self, start, count, *, loop=False):
        """Return a stereo block, wrapping at the playable interval when looping."""
        mixed = np.zeros((count, 2), dtype=np.float32)
        if loop:
            indices = self.preview.start + (start - self.preview.start + np.arange(count)) % self.preview.frames
        for source, filters in zip(self._sources, self._filters):
            if loop:
                valid = indices < len(source)
                samples = np.zeros((count, 2), dtype=np.float32)
                samples[valid] = source[indices[valid]]
            else:
                samples = source[start:start + count]
            if len(samples):
                mixed[:len(samples)] += filters.process(samples)
        mixed *= 10 ** (self.preview.master_gain / 20)
        if not np.isfinite(mixed).all():
            raise RuntimeError("Audio processing produced invalid samples.")
        peak = float(np.max(np.abs(mixed))) if count else 0.0
        target = min(1.0, MAX_PEAK / peak) if peak else 1.0
        # Attenuate immediately for overloads, then recover gradually between blocks.
        start_gain = min(target, self._peak_gain)
        end_gain = min(target, start_gain + 0.02)
        if end_gain != start_gain:
            mixed *= np.linspace(start_gain, end_gain, count, dtype=np.float32)[:, None]
        else:
            mixed *= end_gain
        self._peak_gain = end_gain
        return mixed


class AudioPreviewPlayer(QObject):
    """Push a small buffer of live-filtered PCM to Qt's system audio output."""

    positionChanged = Signal(int)
    playingChanged = Signal(bool)
    samplesReady = Signal(object)
    errorOccurred = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.preview = None
        self.mixer = None
        self.position = 0
        self.playing = False
        self.loop = False
        self.volume = 0.8
        self._sink = None
        self._device = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(12)
        self._timer.timeout.connect(self._pump)

    @property
    def frames(self):
        """Return the duration of the active preview in frames."""
        return self.preview.frames if self.preview else 0

    def load(self, preview):
        """Replace the prepared preview and take ownership of its temporary files."""
        self.clear()
        try:
            self.mixer = PlaybackMixer(preview)
        except Exception:
            shutil.rmtree(preview.directory, ignore_errors=True)
            raise
        self.preview = preview
        self.position = 0

    def clear(self):
        """Stop playback and release the preview's disk-backed audio lanes."""
        self.stop()
        self.mixer = None
        if self.preview:
            shutil.rmtree(self.preview.directory, ignore_errors=True)
            self.preview = None
        self.loop = False

    def set_volume(self, volume):
        """Set the system playback gain without impacting the analyzed PCM."""
        self.volume = volume
        if self._sink is not None:
            self._sink.setVolume(volume)

    def set_loop(self, loop):
        """Toggle looping, discarding any queued audio from the previous mode."""
        if loop != self.loop:
            playing = self.playing
            self.pause()
            self.loop = loop
            if playing:
                self.play()

    def update_eq(self, name, settings):
        """Apply new graphic EQ controls to the currently prepared track or mix."""
        if self.mixer:
            try:
                self.mixer.update_eq(name, settings)
            except Exception as exc:
                self._stop_sink()
                self.errorOccurred.emit(str(exc))

    def play(self):
        """Start or resume the prepared preview at its current position."""
        if self.preview is None or self.playing:
            return
        if self.position >= self.frames:
            self.position = 0
        try:
            self.mixer.reset()
            audio_format = QAudioFormat()
            audio_format.setSampleRate(SAMPLE_RATE)
            audio_format.setChannelCount(2)
            audio_format.setSampleFormat(QAudioFormat.Int16)
            self._sink = QAudioSink(audio_format, self)
            self._sink.setBufferSize(QUEUE_FRAMES * BYTES_PER_FRAME)
            self._sink.setVolume(self.volume)
            self._device = self._sink.start()
            if self._device is None or self._sink.error() != QtAudio.Error.NoError:
                raise RuntimeError("Could not open the audio output device.")
            self._origin = self.position
            self._last_reported = self.position
            self._generated = 0
            self._submitted = 0
            self._pending = b""
            self.playing = True
            self.playingChanged.emit(True)
            self._timer.start()
            self._pump()
        except Exception as exc:
            self._stop_sink()
            self.errorOccurred.emit(str(exc))

    def pause(self):
        """Pause at the latest played position and discard queued samples."""
        if self.playing:
            self._update_position(force=True)
            self._stop_sink()

    def stop(self):
        """Stop playback and return to the beginning of the prepared interval."""
        self._stop_sink()
        self.position = 0
        self.positionChanged.emit(0)

    def seek(self, position):
        """Seek within the preview, resuming playback if previously playing."""
        playing = self.playing
        self._stop_sink()
        self.position = max(0, min(int(position), self.frames))
        self.positionChanged.emit(self.position)
        if playing and self.position < self.frames:
            self.play()

    def _stop_sink(self):
        self._timer.stop()
        if self._sink is not None:
            self._sink.reset()
            self._sink.deleteLater()
            self._sink = None
        self._device = None
        self._pending = b""
        if self.playing:
            self.playing = False
            self.playingChanged.emit(False)

    def _processed_frames(self):
        return min(self._submitted // BYTES_PER_FRAME,
                   round(self._sink.processedUSecs() * SAMPLE_RATE / 1_000_000))

    def _update_position(self, *, force=False):
        position = self._origin + self._processed_frames()
        self.position = position % self.frames if self.loop else min(position, self.frames)
        if (force or self.position < self._last_reported
                or self.position - self._last_reported >= SAMPLE_RATE // 30):
            self._last_reported = self.position
            self.positionChanged.emit(self.position)

    def _next_block(self, count):
        position = self._origin + self._generated
        if self.loop:
            position %= self.frames
        else:
            count = min(count, self.frames - position)
        if count <= 0:
            return False
        samples = self.mixer.read(self.preview.start + position, count, loop=self.loop)
        self._pending = np.rint(samples * 32767).astype(np.int16).tobytes()
        self._pending_samples = samples
        self._generated += count
        return True

    def _pump(self):
        if not self.playing:
            return
        try:
            if self._sink.state() == QtAudio.State.StoppedState:
                raise RuntimeError("Audio output stopped unexpectedly.")
            processed = self._processed_frames()
            queued = self._submitted - processed * BYTES_PER_FRAME
            free = min(self._sink.bytesFree(), QUEUE_FRAMES * BYTES_PER_FRAME - queued)
            while free >= BYTES_PER_FRAME:
                if not self._pending and not self._next_block(min(BLOCK_FRAMES, free // BYTES_PER_FRAME)):
                    break
                written = self._device.write(self._pending[:free])
                if written <= 0:
                    break
                self._pending = self._pending[written:]
                self._submitted += written
                free -= written
                if not self._pending:
                    self.samplesReady.emit(self._pending_samples)
            self._update_position()
            if (not self.loop and not self._pending and self._origin + self._generated >= self.frames
                    and self._sink.state() == QtAudio.State.IdleState):
                self.position = self.frames
                self.positionChanged.emit(self.position)
                self._stop_sink()
        except Exception as exc:
            self._stop_sink()
            self.errorOccurred.emit(str(exc))
