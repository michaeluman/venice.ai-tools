"""Portable audio remix projects and local Demucs/FFmpeg processing."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from modules.music_video import OperationCancelled, run_cancellable, stored_project_path
from modules.audio_timeline import (
    SAMPLE_RATE, AudioTimeline, TimelineEdit, materialize_audio, source_frame_count,
    waveform_data,
)


STEM_MODELS = {
    "htdemucs": ("vocals", "drums", "bass", "other"),
    "htdemucs_6s": ("vocals", "drums", "bass", "guitar", "piano", "other"),
}
MAX_PEAK = 0.95


@dataclass(frozen=True)
class TrackSettings:
    """Non-destructive stereo mix settings, with gain and EQ measured in dB."""

    gain: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    noise_reduction: float = 0.0
    low_eq: float = 0.0
    mid_eq: float = 0.0
    high_eq: float = 0.0
    highpass: int = 0
    lowpass: int = 22050
    compression: bool = False

    def __post_init__(self):
        """Validate settings loaded from project files or supplied by callers."""
        ranges = {
            "gain": (-60, 24), "pan": (-100, 100),
            "noise_reduction": (0, 30), "low_eq": (-18, 18),
            "mid_eq": (-18, 18), "high_eq": (-18, 18),
            "highpass": (0, 20000), "lowpass": (20, 22050),
        }
        for name, (minimum, maximum) in ranges.items():
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f"Invalid {name}: {value}")
        if self.highpass >= self.lowpass:
            raise ValueError("High-pass cutoff must be below low-pass cutoff.")
        if any(type(value) is not bool for value in (self.mute, self.solo, self.compression)):
            raise ValueError("Mute, solo and compression must be Boolean values.")


@dataclass(frozen=True)
class AudioTrack:
    """A raw WAV source and its independently editable mixer settings."""

    name: str
    path: Path
    settings: TrackSettings = field(default_factory=TrackSettings)


@dataclass
class AudioProject:
    """A portable project with a copied original WAV and current mixer tracks."""

    root: Path
    source: Path
    tracks: list[AudioTrack]
    model: str = "htdemucs"
    master_gain: float = 0.0
    timeline: AudioTimeline = field(default_factory=AudioTimeline)

    @property
    def source_frames(self):
        """Return the original WAV duration at the project sample rate."""
        return source_frame_count(self.source)

    @property
    def timeline_tracks(self):
        """Return the original reference and each independent current stem."""
        if any(track.name == "Original" for track in self.tracks):
            return list(self.tracks)
        return [AudioTrack("Original", self.source), *self.tracks]

    @property
    def project_file(self):
        """Return the JSON document associated with this project."""
        return self.root / "project.json"

    def save(self):
        """Atomically save project-relative source paths and non-destructive settings."""
        if self.model not in STEM_MODELS:
            raise ValueError(f"Unknown stem model: {self.model}")
        _validate_master_gain(self.master_gain)
        if not self.tracks or len({track.name for track in self.tracks}) != len(self.tracks):
            raise ValueError("Project must contain uniquely named tracks.")
        root = self.root.resolve()
        _asset_path(root, stored_project_path(self.source, root))
        for track in self.tracks:
            _asset_path(root, stored_project_path(track.path, root))
        if self.timeline.edits:
            self.timeline.validate(self.source_frames)
        payload = {
            "version": 2,
            "source": stored_project_path(self.source, self.root),
            "model": self.model,
            "master_gain": self.master_gain,
            "timeline": {"edits": [asdict(edit) for edit in self.timeline.edits],
                         "cursor": self.timeline.cursor},
            "tracks": [
                {"name": track.name, "path": stored_project_path(track.path, self.root),
                 "settings": asdict(track.settings)}
                for track in self.tracks
            ],
        }
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root,
                                         suffix=".json.tmp", delete=False) as temporary:
            path = Path(temporary.name)
            try:
                json.dump(payload, temporary, indent=2)
                temporary.write("\n")
            except Exception:
                path.unlink(missing_ok=True)
                raise
        try:
            path.replace(self.project_file)
        finally:
            path.unlink(missing_ok=True)

    @classmethod
    def load(cls, project_file):
        """Load version-1 or version-2 projects with relative audio assets."""
        project_file = Path(project_file).resolve()
        with project_file.open(encoding="utf-8") as stream:
            data = json.load(stream)
        if data.get("version") not in (1, 2):
            raise ValueError("Unsupported audio project version.")
        model = data["model"]
        if model not in STEM_MODELS:
            raise ValueError(f"Unknown stem model: {model}")
        root = project_file.parent
        source = _asset_path(root, data["source"])
        tracks = [
            AudioTrack(item["name"], _asset_path(root, item["path"]),
                       TrackSettings(**item.get("settings", {})))
            for item in data["tracks"]
        ]
        if not tracks or len({track.name for track in tracks}) != len(tracks):
            raise ValueError("Project must contain uniquely named tracks.")
        gain = data.get("master_gain", 0.0)
        _validate_master_gain(gain)
        history = data.get("timeline", {})
        timeline = AudioTimeline(tuple(TimelineEdit(**item) for item in history.get("edits", [])),
                                 history.get("cursor", 0))
        if timeline.edits:
            timeline.validate(source_frame_count(source))
        return cls(root, source, tracks, model, gain, timeline)


def _asset_path(root, value):
    path = (root / value).resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise ValueError(f"Missing or external project audio: {value}")
    return path


def _validate_master_gain(gain):
    if not isinstance(gain, (int, float)) or not math.isfinite(gain) or not -60 <= gain <= 24:
        raise ValueError("Master gain must be between -60 and +24 dB.")


def _check_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Operation cancelled.")


def _tool(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} is required. Install FFmpeg and try again.")
    return path


def create_project(source, parent, cancel_event=None):
    """Copy a valid WAV into a new uniquely named project folder and save its JSON."""
    source = Path(source).expanduser().resolve()
    if source.suffix.lower() != ".wav" or not source.is_file():
        raise ValueError("Select an existing WAV audio file.")
    probe = subprocess.run(
        [_tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(source)],
        capture_output=True, text=True, check=False,
    )
    if probe.returncode or not probe.stdout:
        raise ValueError("The selected WAV could not be read.")
    data = json.loads(probe.stdout)
    if not data.get("streams") or float(data.get("format", {}).get("duration", 0)) <= 0:
        raise ValueError("The selected WAV does not contain playable audio.")
    _check_cancelled(cancel_event)
    parent = Path(parent).expanduser().resolve()
    root = Path(tempfile.mkdtemp(prefix=f"{source.stem}-audio-", dir=parent))
    try:
        audio_dir = root / "audio"
        audio_dir.mkdir()
        copied = audio_dir / "original.wav"
        shutil.copy2(source, copied)
        _check_cancelled(cancel_event)
        project = AudioProject(root, copied, [AudioTrack("Original", copied)])
        project.save()
    except Exception:
        shutil.rmtree(root)
        raise
    return project


def separate_project(project, model, cancel_event=None):
    """Run Demucs on the original and save a new stem set, retaining matching settings."""
    if model not in STEM_MODELS:
        raise ValueError(f"Unknown stem model: {model}")
    _check_cancelled(cancel_event)
    output = Path(tempfile.mkdtemp(prefix="stems-", dir=project.source.parent))
    try:
        run_cancellable(
            [sys.executable, "-m", "demucs", "-n", model, "--float32",
             "--clip-mode", "none", "--filename", "{stem}.{ext}", "-o", output,
             project.source],
            cancel_event,
        )
        _check_cancelled(cancel_event)
        previous = {track.name: track.settings for track in project.tracks}
        tracks = []
        for name in STEM_MODELS[model]:
            path = output / model / f"{name}.wav"
            if not path.is_file() or path.stat().st_size <= 44:
                raise RuntimeError(f"Demucs did not produce the {name} stem.")
            tracks.append(AudioTrack(name.capitalize(), path,
                                     previous.get(name.capitalize(), TrackSettings())))
        updated = replace(project, tracks=tracks, model=model)
        updated.save()
    except Exception:
        shutil.rmtree(output)
        raise
    return updated


def active_tracks(tracks):
    """Return audible tracks, with explicit mute taking priority over solo."""
    soloed = any(track.settings.solo for track in tracks)
    return [track for track in tracks if not track.settings.mute
            and (not soloed or track.settings.solo)]


def track_filters(settings):
    """Build the FFmpeg filter chain for a stereo track at the mix sample rate."""
    filters = [f"aresample={SAMPLE_RATE}", "aformat=sample_fmts=fltp:channel_layouts=stereo"]
    if settings.highpass:
        filters.append(f"highpass=f={settings.highpass}")
    if settings.lowpass < SAMPLE_RATE / 2:
        filters.append(f"lowpass=f={settings.lowpass}")
    if settings.noise_reduction:
        filters.append(f"afftdn=nr={settings.noise_reduction}:nf=-50:tn=1")
    for name, value, frequency in (
        ("lowshelf", settings.low_eq, 120),
        ("equalizer", settings.mid_eq, 2500),
        ("highshelf", settings.high_eq, 8000),
    ):
        if value:
            filters.append(f"{name}=f={frequency}:g={value}")
    if settings.compression:
        filters.append("acompressor=threshold=0.125:ratio=3:attack=10:release=150")
    if settings.gain:
        filters.append(f"volume={settings.gain}dB")
    if settings.pan:
        left = min(1.0, 1.0 - settings.pan / 100)
        right = min(1.0, 1.0 + settings.pan / 100)
        filters.append(f"pan=stereo|c0={left}*c0|c1={right}*c1")
    return ",".join(filters)


def _render(tracks, output, master_gain, cancel_event, timeline=None,
            source_frames=None, frame_range=None, *, enhancements=True):
    """Render filtered stems as float PCM, then protect peaks on 24-bit WAV export."""
    _validate_master_gain(master_gain)
    _check_cancelled(cancel_event)
    if not tracks:
        raise ValueError("No audible tracks. Unmute or change the soloed tracks.")
    ffmpeg = _tool("ffmpeg")
    output = Path(output).expanduser().resolve()
    if output.suffix.lower() != ".wav":
        raise ValueError("Choose a WAV output path.")
    if output in {track.path.resolve() for track in tracks}:
        raise ValueError("Choose an output path different from the raw audio.")
    with tempfile.TemporaryDirectory(prefix=".audio-render-", dir=output.parent) as directory:
        scratch = Path(directory)
        raw = scratch / "mix.f32"
        encoded = scratch / "mix.wav"
        command = [ffmpeg, "-nostdin", "-v", "error", "-y"]
        graph = []
        labels = []
        edited = timeline is not None and (frame_range is not None
                                           or any(timeline.changes_audio(track.name) for track in tracks))
        for index, track in enumerate(tracks):
            filters = track_filters(track.settings) if enhancements else track_filters(TrackSettings())
            if edited:
                pcm = scratch / f"track-{index}.f32"
                materialize_audio(track.path, pcm, timeline, track.name, source_frames,
                                  cancel_event, filters)
                command.extend(["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", pcm])
                filters = "anull"
            else:
                command.extend(["-i", track.path])
            label = f"t{index}"
            graph.append(f"[{index}:a:0]{filters}[{label}]")
            labels.append(f"[{label}]")
        if len(tracks) > 1:
            graph.append("".join(labels) + f"amix=inputs={len(tracks)}:normalize=0:duration=longest[mixed]")
            label = "[mixed]"
        else:
            label = labels[0]
        graph.append(f"{label}volume={master_gain}dB[out]")
        command.extend(["-filter_complex", ";".join(graph), "-map", "[out]",
                        "-ar", str(SAMPLE_RATE), "-ac", "2", "-f", "f32le", raw])
        run_cancellable(command, cancel_event)
        peak = 0.0
        with raw.open("rb") as stream:
            while True:
                _check_cancelled(cancel_event)
                samples = np.fromfile(stream, dtype="<f4", count=262144)
                if samples.size == 0:
                    break
                if not np.isfinite(samples).all():
                    raise RuntimeError("Audio processing produced invalid samples.")
                peak = max(peak, float(np.max(np.abs(samples))))
        if not raw.stat().st_size:
            raise RuntimeError("Audio processing produced no samples.")
        scale = min(1.0, MAX_PEAK / peak) if peak else 1.0
        final_filters = f"volume={scale:.12g}"
        if frame_range is not None:
            start, end = frame_range
            final_filters += f",atrim=start_sample={start}:end_sample={end},asetpts=PTS-STARTPTS"
        run_cancellable(
            [ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(SAMPLE_RATE),
             "-ac", "2", "-i", raw, "-af", final_filters,
             "-c:a", "pcm_s24le", encoded],
            cancel_event,
        )
        _check_cancelled(cancel_event)
        encoded.replace(output)
    return output


def _protected_output(project, output):
    output = Path(output).expanduser().resolve()
    raw_paths = {project.source.resolve(), *(track.path.resolve() for track in project.tracks)}
    if output in raw_paths or output.is_relative_to(project.source.parent.resolve()):
        raise ValueError("Choose a destination outside the project's raw audio folder.")
    return output


def _render_project_tracks(project, tracks, output, gain, cancel_event, frame_range=None,
                           *, enhancements=True):
    source_frames = project.source_frames if project.timeline.active or frame_range is not None else None
    if frame_range is not None:
        start, end = frame_range
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= project.timeline.length(source_frames)):
            raise ValueError("Choose a valid audio selection.")
    return _render(tracks, output, gain, cancel_event, project.timeline, source_frames,
                   frame_range, enhancements=enhancements)


def render_mix(project, output, cancel_event=None, *, frame_range=None):
    """Render the audible tracks to a stereo, peak-protected 24-bit WAV."""
    output = _protected_output(project, output)
    return _render_project_tracks(project, active_tracks(project.tracks), output,
                                  project.master_gain, cancel_event, frame_range)


def render_track(track, output, cancel_event=None, *, project=None, frame_range=None,
                 enhancements=True):
    """Render a track, optionally applying its project's timeline and selection."""
    if project is None:
        if frame_range is not None:
            raise ValueError("A project is required for selection rendering.")
        return _render([track], output, 0, cancel_event, enhancements=enhancements)
    output = _protected_output(project, output)
    return _render_project_tracks(project, [track], output, 0, cancel_event, frame_range,
                                  enhancements=enhancements)


def build_waveforms(project, directory, cancel_event=None, *, previous=None):
    """Prepare edited waveform data, reusing lanes with identical source and edits."""
    frames = project.source_frames
    result = {}
    created = []
    previous = previous or {}
    try:
        for track in project.timeline_tracks:
            _check_cancelled(cancel_event)
            stat = track.path.stat()
            edits = tuple(edit for edit in project.timeline.active
                          if edit.kind != "split" and edit.applies_to(track.name))
            key = (track.path.resolve(), stat.st_size, stat.st_mtime_ns, frames, edits)
            cached = previous.get(track.name)
            if cached and cached.cache_key == key and cached.path.is_file():
                result[track.name] = cached
                continue
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".f32", delete=False) as temporary:
                path = Path(temporary.name)
            created.append(path)
            materialize_audio(track.path, path, project.timeline, track.name, frames, cancel_event)
            result[track.name] = replace(waveform_data(path, cancel_event), cache_key=key)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return frames, result


def export_stems(project, parent, cancel_event=None):
    """Export every processed stem into a new folder, independently of mute and solo."""
    parent = _protected_output(project, parent)
    folder = Path(tempfile.mkdtemp(prefix="processed-stems-", dir=parent))
    try:
        for index, track in enumerate(project.tracks, start=1):
            _check_cancelled(cancel_event)
            name = "".join(char for char in track.name if char.isalnum() or char in "-_")
            render_track(track, folder / f"{index:02d}-{name or 'track'}.wav", cancel_event,
                         project=project)
    except Exception:
        shutil.rmtree(folder)
        raise
    return folder
