"""Prepare and play independently switchable NLVE preview tracks.

The final export still uses the conventional FFmpeg composition. The interactive
preview renders small picture proxies and sample-aligned audio lanes once, then
selects the visible picture, captions and audible lanes at the current playhead.
"""

from __future__ import annotations

import copy
import shutil
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np
from PIL import Image
from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Qt, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QtAudio

from modules.music_video import SubtitleCue, format_srt, normalize_caption_text, run_cancellable, subtitle_filter
from modules.video_editor import (
    FPS, FRAME_SAMPLES, SAMPLE_RATE, VideoEditorProject, _check_cancel, _render_segment,
    audio_mix_inputs, preview_size, track_channel_gains,
)


@dataclass(frozen=True)
class TrackPreview:
    """Prepared local media for all available timeline tracks."""

    directory: Path
    project: VideoEditorProject
    size: tuple[int, int]
    pictures: dict[str, Path]
    audio: dict[str, Path]
    captions: dict[str, tuple[Path, int]]
    unavailable: frozenset[str]

    def reusable_for(self, project):
        """Allow track state, order and name changes without preparing media again."""
        return (self.project.assets == project.assets and self.project.clips == project.clips
                and (self.project.width, self.project.height) == (project.width, project.height)
                and {t.id: t.kind for t in self.project.tracks} == {t.id: t.kind for t in project.tracks})


def active_track_ids(project, solo_track=""):
    """Resolve the saved enable settings or the temporary solo audition."""
    if solo_track and any(track.id == solo_track for track in project.tracks):
        return frozenset((solo_track,))
    return frozenset(track.id for track in project.tracks if track.enabled)


def _caption_image(ffmpeg, clip, size, directory, output, cancel):
    cue = directory / "caption.srt"
    cue.write_text(format_srt([SubtitleCue(0, 1, normalize_caption_text(clip.text))]), encoding="utf-8")
    width, height = size
    run_cancellable([
        ffmpeg, "-nostdin", "-v", "error", "-y", "-filter_threads", "1",
        "-f", "lavfi", "-i", f"color=c=black@0.0:s={width}x{height}:r={FPS},format=rgba",
        "-vf", subtitle_filter(cue, "DejaVu Sans", 17) + ":alpha=1",
        "-frames:v", "1", "-threads", "1", output,
    ], cancel)
    with Image.open(output) as image:
        rgba = image.convert("RGBA")
        bounds = rgba.getchannel("A").getbbox()
        if bounds is None:
            return None
        cropped = rgba.crop(bounds)
    cropped.save(output)
    return output, height - bounds[3]


def prepare_track_preview(project, directory, cancel=None, progress=None):
    """Prepare picture proxies, caption masks and stereo PCM lanes.

    Disabled tracks with available media are prepared too, so enabling them
    during playback needs no additional render. Missing disabled tracks remain
    unavailable for audition until their sources are relinked.
    """
    project.validate()
    if not project.duration:
        raise ValueError("Add at least one clip before building a preview.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required to build a preview.")
    directory = Path(directory)
    size = preview_size(project)
    pictures, audio, captions = {}, {}, {}
    unavailable = frozenset(clip.track_id for clip in project.clips
                            if clip.asset_id and not Path(project.asset(clip.asset_id).path).is_file())
    for track in project.tracks:
        if track.enabled and track.id in unavailable:
            raise FileNotFoundError(f"Missing media on {track.name}. Relink its sources first.")
    notify = progress or (lambda _message: None)
    directory.mkdir(parents=True, exist_ok=False)
    try:
        for track in project.tracks:
            _check_cancel(cancel)
            if track.id in unavailable:
                continue
            clips = [clip for clip in project.clips if clip.track_id == track.id]
            for clip in clips:
                _check_cancel(cancel)
                if track.kind in ("video", "still"):
                    notify(f"Preparing picture: {track.name}…")
                    asset = project.asset(clip.asset_id)
                    count = clip.duration if asset and asset.kind == "video" else 1
                    path = directory / f"picture-{len(pictures)}.mp4"
                    _render_segment(ffmpeg, project, (clip.start, clip.start + count, clip),
                                    size, directory, path, cancel, True)
                    pictures[clip.id] = path
                elif track.kind == "subtitle":
                    notify(f"Preparing captions: {track.name}…")
                    path = directory / f"caption-{len(captions)}.png"
                    result = _caption_image(ffmpeg, clip, size, directory, path, cancel)
                    if result:
                        captions[clip.id] = result

            # Embedded video audio belongs to the same lane as its picture.
            if any(clip.use_audio and clip.asset_id
                   and project.asset(clip.asset_id).audio_stream is not None for clip in clips):
                notify(f"Preparing audio: {track.name}…")
                inputs, filters = audio_mix_inputs(project, clips, silence_input=0, limit=False,
                                                   apply_track_mix=False, ffmpeg=ffmpeg)
                path = directory / f"audio-{len(audio)}.f32"
                run_cancellable([
                    ffmpeg, "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1",
                    "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                    *inputs, "-filter_complex", filters, "-map", "[mix]", "-c:a", "pcm_f32le",
                    "-f", "f32le", path,
                ], cancel)
                expected = project.duration * FRAME_SAMPLES * 2 * 4
                if path.stat().st_size != expected:
                    raise RuntimeError(f"Unexpected preview audio duration on {track.name}.")
                audio[track.id] = path
        _check_cancel(cancel)
        return TrackPreview(directory, copy.deepcopy(project), size, pictures, audio, captions, unavailable)
    except BaseException:
        shutil.rmtree(directory)
        raise


class PreviewPictureReader:
    """Decode the currently dominant picture proxy and overlay active captions."""

    def __init__(self, prepared):
        self.prepared = prepared
        self._container = None
        self._clip_id = ""
        self._last_index = -1
        self._last_image = None
        self._captions = {}
        for clip_id, (path, margin) in prepared.captions.items():
            with Image.open(path) as image:
                self._captions[clip_id] = (image.convert("RGBA"), margin)

    def close(self):
        """Release the active proxy decoder and cached picture."""
        if self._container is not None:
            self._container.close()
        self._container = None
        self._clip_id = ""
        self._last_index = -1
        self._last_image = None

    def _picture(self, project, clip, position):
        asset = project.asset(clip.asset_id)
        target = position - clip.start if asset and asset.kind == "video" else 0
        if self._clip_id != clip.id:
            self.close()
            self._container = av.open(str(self.prepared.pictures[clip.id]))
            self._stream = self._container.streams.video[0]
            self._decoder = iter(self._container.decode(self._stream))
            self._clip_id = clip.id
        if target == self._last_index:
            return self._last_image.copy()
        if target < self._last_index or target > self._last_index + FPS:
            timestamp = int(target / FPS / self._stream.time_base)
            self._container.seek(timestamp, stream=self._stream, backward=True)
            self._decoder = iter(self._container.decode(self._stream))
            self._last_index = -1
        for frame in self._decoder:
            index = round(float(frame.pts * frame.time_base) * FPS)
            if index >= target:
                self._last_index = index
                self._last_image = frame.to_image().convert("RGB")
                return self._last_image.copy()
        raise RuntimeError(f"Preview picture is missing frame {target}.")

    def frame(self, project, position, active):
        """Compose the highest visible picture and enabled caption cues."""
        position = min(max(0, position), project.duration - 1)
        clips = [clip for track in project.tracks if track.id in active
                 for clip in project.clips if clip.track_id == track.id and clip.start <= position < clip.end]
        picture = next((clip for clip in clips if clip.id in self.prepared.pictures), None)
        image = self._picture(project, picture, position) if picture else Image.new("RGB", self.prepared.size)
        overlays = [self._captions[clip.id] for clip in clips if clip.id in self._captions]
        if overlays:
            # The bottom cue keeps libass's bottom margin. Additional enabled
            # cues stack above it in track order.
            y = image.height - overlays[-1][1]
            for overlay, _margin in reversed(overlays):
                y -= overlay.height
                image.paste(overlay, ((image.width - overlay.width) // 2, y), overlay)
                y -= max(1, image.height // 100)
        return image


class PreviewAudioMixer:
    """Mix prepared stereo lanes in short blocks using the current track states."""

    def __init__(self, prepared):
        self.samples = {track_id: np.memmap(path, dtype="<f4", mode="r").reshape(-1, 2)
                        for track_id, path in prepared.audio.items()}
        self.gain = 1.0
        self.update_tracks(prepared.project)

    def update_tracks(self, project):
        """Apply current track faders and stereo balance to subsequent PCM blocks."""
        self.channel_gains = {track.id: np.array(track_channel_gains(track), dtype=np.float32)
                              for track in project.tracks if track.id in self.samples}

    def reset(self):
        """Reset the peak limiter at a transport discontinuity."""
        self.gain = 1.0

    def read(self, start, count, active):
        """Return a peak-protected stereo block for the current enabled lanes."""
        result = np.zeros((count, 2), dtype=np.float32)
        for track_id, samples in self.samples.items():
            if track_id in active:
                result += samples[start:start + count] * self.channel_gains[track_id]
        if not np.isfinite(result).all():
            raise RuntimeError("Preview audio contains invalid samples.")
        peak = float(np.max(np.abs(result))) if count else 0.0
        target = min(1.0, 0.95 / peak) if peak else 1.0
        if target < self.gain:
            self.gain = target
        end_gain = min(target, self.gain + 0.02)
        result *= np.linspace(self.gain, end_gain, count, dtype=np.float32)[:, None]
        self.gain = end_gain
        return result


class LivePreviewPlayer(QObject):
    """Drive picture and audio from one transport with live track selection."""

    frameReady = Signal(object)
    positionChanged = Signal(int)
    playingChanged = Signal(bool)
    errorOccurred = Signal(str)
    warningOccurred = Signal(str)

    BLOCK = 1024
    QUEUE = SAMPLE_RATE // 12
    FRAME_BYTES = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.prepared = None
        self.project = None
        self.reader = None
        self.mixer = None
        self.active = frozenset()
        self.position = 0
        self.playing = False
        self._sink = None
        self._device = None
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(12)
        self._timer.timeout.connect(self._pump)

    def load(self, prepared, project, position, solo_track=""):
        """Load prepared media and display the current frame without playing audio."""
        self.clear()
        self.prepared = prepared
        try:
            self.reader = PreviewPictureReader(prepared)
            self.mixer = PreviewAudioMixer(prepared)
            self.position = min(position, project.duration)
            self.update_tracks(project, solo_track)
        except Exception:
            self.clear()
            raise

    def update_tracks(self, project, solo_track=""):
        """Switch picture, subtitle and audio tracks without interrupting transport."""
        active = active_track_ids(project, solo_track)
        if self.prepared and not self.prepared.reusable_for(project):
            raise ValueError("Timeline media changed. Build a new preview.")
        if self.prepared and self.prepared.unavailable & active:
            raise FileNotFoundError("A selected track has missing media. Relink it and rebuild the preview.")
        picture_changed = self.project is None or self.active != active or (
            [track.id for track in self.project.tracks] != [track.id for track in project.tracks])
        self.project = project
        self.active = active
        if self.mixer:
            self.mixer.update_tracks(project)
        if self.reader and picture_changed:
            self._display()

    def clear(self):
        """Stop playback, close decoder and release the temporary media."""
        self._stop_transport()
        if self.reader:
            self.reader.close()
        self.reader = self.mixer = None
        if self.prepared:
            shutil.rmtree(self.prepared.directory, ignore_errors=True)
        self.prepared = self.project = None

    def _display(self):
        self.frameReady.emit(self.reader.frame(self.project, self.position, self.active))

    def _set_position(self, frame):
        if frame != self.position:
            self.position = frame
            self.positionChanged.emit(frame)
            self._display()

    def play(self):
        """Start playback at the current frame using the audio clock when available."""
        if not self.prepared or self.playing:
            return
        if self.position >= self.project.duration:
            self._set_position(0)
        self.mixer.reset()
        self._origin = self.position * FRAME_SAMPLES
        self._generated = self._submitted = 0
        self._pending = b""
        self._clock.start()
        audio_format = QAudioFormat()
        audio_format.setSampleRate(SAMPLE_RATE)
        audio_format.setChannelCount(2)
        audio_format.setSampleFormat(QAudioFormat.Int16)
        self._sink = QAudioSink(audio_format, self)
        self._sink.setBufferSize(self.QUEUE * self.FRAME_BYTES)
        self._sink.setVolume(0.8)
        self._device = self._sink.start()
        if self._device is None or self._sink.error() != QtAudio.Error.NoError:
            self._sink.reset()
            self._sink.deleteLater()
            self._sink = self._device = None
            self.warningOccurred.emit("Audio output unavailable. Playing picture only.")
        self.playing = True
        self.playingChanged.emit(True)
        self._timer.start()
        self._pump()

    def _processed(self):
        if self._sink is None:
            return round(self._clock.elapsed() * SAMPLE_RATE / 1000)
        return min(self._submitted // self.FRAME_BYTES,
                   round(self._sink.processedUSecs() * SAMPLE_RATE / 1_000_000))

    def _update_position(self):
        frame = min(self.project.duration, (self._origin + self._processed()) // FRAME_SAMPLES)
        self._set_position(frame)

    def pause(self):
        """Pause and discard queued audio while retaining the current frame."""
        if self.playing:
            self._update_position()
            self._stop_transport()

    def seek(self, frame):
        """Change the playhead, preserving whether playback was active."""
        if not self.prepared:
            return
        playing = self.playing
        self._stop_transport()
        self._set_position(max(0, min(frame, self.project.duration)))
        if playing and self.position < self.project.duration:
            self.play()

    def _stop_transport(self):
        self._timer.stop()
        if self._sink is not None:
            self._sink.reset()
            self._sink.deleteLater()
            self._sink = None
        self._device = None
        if self.playing:
            self.playing = False
            self.playingChanged.emit(False)

    def _queue_audio(self):
        total = self.project.duration * FRAME_SAMPLES - self._origin
        queued = self._submitted - self._processed() * self.FRAME_BYTES
        free = min(self._sink.bytesFree(), self.QUEUE * self.FRAME_BYTES - queued)
        while free >= self.FRAME_BYTES:
            if not self._pending:
                count = min(self.BLOCK, free // self.FRAME_BYTES, total - self._generated)
                if count <= 0:
                    break
                samples = self.mixer.read(self._origin + self._generated, count, self.active)
                self._pending = np.rint(samples * 32767).astype("<i2").tobytes()
                self._generated += count
            written = self._device.write(self._pending[:free])
            if written <= 0:
                break
            self._pending = self._pending[written:]
            self._submitted += written
            free -= written
        return (not self._pending and self._generated >= total and
                self._sink.state() == QtAudio.State.IdleState)

    def _pump(self):
        if not self.playing:
            return
        try:
            ended = False
            if self._sink is not None:
                if self._sink.state() == QtAudio.State.StoppedState:
                    raise RuntimeError("Audio output stopped unexpectedly.")
                ended = self._queue_audio()
            self._update_position()
            if ended or self.position >= self.project.duration:
                self._set_position(self.project.duration)
                self._stop_transport()
        except Exception as exc:
            self._stop_transport()
            self.errorOccurred.emit(str(exc))
