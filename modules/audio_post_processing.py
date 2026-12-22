"""Portable audio remix projects and local Demucs/FFmpeg processing."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from modules.music_video import OperationCancelled, run_cancellable, stored_project_path
from modules.audio_timeline import (
    PRIMARY_RECORDING, SAMPLE_RATE, AudioTimeline, TimelineEdit, materialize_audio, source_frame_count,
    waveform_data,
)


STEM_MODELS = {
    "htdemucs": ("vocals", "drums", "bass", "other"),
    "htdemucs_6s": ("vocals", "drums", "bass", "guitar", "piano", "other"),
}
MAX_PEAK = 0.95
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aif", ".aiff", ".wma"}
GRAPHIC_EQ_FREQUENCIES = (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
GRAPHIC_EQ_GAIN_LIMIT = 18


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
    graphic_eq: tuple[int, ...] = (0,) * len(GRAPHIC_EQ_FREQUENCIES)
    graphic_eq_bypass: bool = False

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
        if (not isinstance(self.graphic_eq, (list, tuple))
                or len(self.graphic_eq) != len(GRAPHIC_EQ_FREQUENCIES)
                or any(type(value) is not int or abs(value) > GRAPHIC_EQ_GAIN_LIMIT
                       for value in self.graphic_eq)):
            raise ValueError("Graphic EQ requires ten integer gains between -18 and +18 dB.")
        # JSON stores the gains as a list; keep the in-memory settings immutable.
        object.__setattr__(self, "graphic_eq", tuple(self.graphic_eq))
        if type(self.graphic_eq_bypass) is not bool:
            raise ValueError("Graphic EQ bypass must be a Boolean value.")


@dataclass(frozen=True)
class AudioTrack:
    """A raw WAV source and its independently editable mixer settings."""

    name: str
    path: Path
    settings: TrackSettings = field(default_factory=TrackSettings)
    recording_id: str = PRIMARY_RECORDING


@dataclass(frozen=True)
class AudioRecording:
    """A project-owned recording with a stable identity and optional source asset."""

    id: str
    name: str
    path: Path
    model: str | None = None
    original_path: Path | None = None

    @property
    def lane_name(self):
        """Return the source reference's stable timeline name."""
        return "Original" if self.id == PRIMARY_RECORDING else self.name

    def stem_name(self, stem):
        """Return a stable, recording-qualified name for a separated stem."""
        return stem.capitalize() if self.id == PRIMARY_RECORDING else f"{self.name} · {stem.capitalize()}"


@dataclass
class AudioProject:
    """A portable project containing recordings, their mixer tracks and edit history."""

    root: Path
    source: Path
    tracks: list[AudioTrack]
    model: str = "htdemucs"
    master_gain: float = 0.0
    timeline: AudioTimeline = field(default_factory=AudioTimeline)
    recordings: list[AudioRecording] = field(default_factory=list)

    @property
    def source_frames(self):
        """Return the initial recording's duration at the project sample rate."""
        return source_frame_count(self.source)

    @property
    def recording_list(self):
        """Return all retained recordings, synthesizing the primary entry for old projects."""
        if self.recordings:
            return list(self.recordings)
        model = self.model if any(track.path != self.source for track in self.tracks) else None
        return [AudioRecording(PRIMARY_RECORDING, "Original", self.source, model)]

    def recording(self, recording_id):
        """Find a recording by its stable project identifier."""
        record = next((record for record in self.recording_list if record.id == recording_id), None)
        if record is None:
            raise ValueError(f"Unknown recording: {recording_id}")
        return record

    @property
    def active_recordings(self):
        """Return the primary recording and imports currently present in history."""
        identifiers = {PRIMARY_RECORDING, *(edit.recording for edit in self.timeline.active
                                           if edit.kind == "import")}
        return [record for record in self.recording_list if record.id in identifiers]

    @property
    def mixer_tracks(self):
        """Return mixer lanes for recordings whose imports are currently applied."""
        identifiers = {record.id for record in self.active_recordings}
        return [track for track in self.tracks if track.recording_id in identifiers]

    @property
    def timeline_tracks(self):
        """Return grouped source references and active mixer lanes."""
        lanes = []
        for record in self.active_recordings:
            tracks = [track for track in self.mixer_tracks if track.recording_id == record.id]
            if not any(track.name == record.lane_name for track in tracks):
                lanes.append(AudioTrack(record.lane_name, record.path, recording_id=record.id))
            lanes.extend(tracks)
        return lanes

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
        records = self.recording_list
        record_ids = {record.id for record in records}
        if len(record_ids) != len(records) or PRIMARY_RECORDING not in record_ids:
            raise ValueError("Project must contain uniquely identified recordings.")
        if self.recording(PRIMARY_RECORDING).path != self.source:
            raise ValueError("The primary recording must match the original source.")
        if any(track.recording_id not in record_ids for track in self.tracks):
            raise ValueError("Mixer track references an unknown recording.")
        for record in records:
            _asset_path(root, stored_project_path(record.path, root))
            if record.original_path:
                _asset_path(root, stored_project_path(record.original_path, root))
        if self.timeline.edits:
            self.timeline.validate(self.source_frames)
            if any(edit.recording is not None and edit.recording not in record_ids for edit in self.timeline.edits):
                raise ValueError("Timeline references an unknown recording.")
        payload = {
            "version": 3,
            "source": stored_project_path(self.source, self.root),
            "model": self.model,
            "master_gain": self.master_gain,
            "timeline": {"edits": [asdict(edit) for edit in self.timeline.edits],
                         "cursor": self.timeline.cursor},
            "recordings": [
                {"id": record.id, "name": record.name,
                 "path": stored_project_path(record.path, self.root), "model": record.model,
                 "original_path": (stored_project_path(record.original_path, self.root)
                                   if record.original_path else None)}
                for record in records
            ],
            "tracks": [
                {"name": track.name, "path": stored_project_path(track.path, self.root),
                 "settings": asdict(track.settings), "recording_id": track.recording_id}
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
        """Load version-1, version-2 or version-3 projects with relative audio assets."""
        project_file = Path(project_file).resolve()
        with project_file.open(encoding="utf-8") as stream:
            data = json.load(stream)
        if data.get("version") not in (1, 2, 3):
            raise ValueError("Unsupported audio project version.")
        model = data["model"]
        if model not in STEM_MODELS:
            raise ValueError(f"Unknown stem model: {model}")
        root = project_file.parent
        source = _asset_path(root, data["source"])
        tracks = [
            AudioTrack(item["name"], _asset_path(root, item["path"]),
                       TrackSettings(**item.get("settings", {})),
                       item.get("recording_id", PRIMARY_RECORDING))
            for item in data["tracks"]
        ]
        if not tracks or len({track.name for track in tracks}) != len(tracks):
            raise ValueError("Project must contain uniquely named tracks.")
        gain = data.get("master_gain", 0.0)
        _validate_master_gain(gain)
        history = data.get("timeline", {})
        timeline = AudioTimeline(tuple(TimelineEdit(**item) for item in history.get("edits", [])),
                                 history.get("cursor", 0))
        records = [
            AudioRecording(item["id"], item["name"], _asset_path(root, item["path"]),
                           item.get("model"), _asset_path(root, item["original_path"])
                           if item.get("original_path") else None)
            for item in data.get("recordings", [])
        ]
        project = cls(root, source, tracks, model, gain, timeline, records)
        record_ids = {record.id for record in project.recording_list}
        if (len(record_ids) != len(project.recording_list) or PRIMARY_RECORDING not in record_ids
                or project.recording(PRIMARY_RECORDING).path != source
                or any(track.recording_id not in record_ids for track in tracks)
                or any(edit.recording is not None and edit.recording not in record_ids for edit in timeline.edits)):
            raise ValueError("Invalid project recording references.")
        if timeline.edits:
            timeline.validate(project.source_frames)
        return project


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


def _validate_input(source):
    source = Path(source).expanduser().resolve()
    if source.suffix.lower() not in AUDIO_EXTENSIONS or not source.is_file():
        raise ValueError("Select an existing supported audio file.")
    probe = subprocess.run(
        [_tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(source)],
        capture_output=True, text=True, check=False,
    )
    if probe.returncode or not probe.stdout:
        raise ValueError(f"Audio could not be read: {source.name}")
    data = json.loads(probe.stdout)
    if not data.get("streams") or float(data.get("format", {}).get("duration", 0)) <= 0:
        raise ValueError(f"Audio contains no playable samples: {source.name}")
    return source


def _copy_input(source, destination, cancel_event):
    """Copy WAVs exactly; retain and decode other audio formats to a project WAV."""
    _check_cancelled(cancel_event)
    if source.suffix.lower() == ".wav":
        shutil.copy2(source, destination)
        _check_cancelled(cancel_event)
        return None
    original = destination.with_name(f"input{source.suffix.lower()}")
    shutil.copy2(source, original)
    run_cancellable([_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", original,
                     "-map", "0:a:0", "-ar", str(SAMPLE_RATE), "-ac", "2",
                     "-c:a", "pcm_f32le", destination], cancel_event)
    return original


def create_project(source, parent, cancel_event=None, *, additional_sources=()):
    """Create a portable project from one or more recordings placed at time zero."""
    source = _validate_input(source)
    _check_cancelled(cancel_event)
    parent = Path(parent).expanduser().resolve()
    root = Path(tempfile.mkdtemp(prefix=f"{source.stem}-audio-", dir=parent))
    try:
        audio_dir = root / "audio"
        audio_dir.mkdir()
        copied = audio_dir / "original.wav"
        original = _copy_input(source, copied, cancel_event)
        record = AudioRecording(PRIMARY_RECORDING, source.stem, copied, original_path=original)
        project = AudioProject(root, copied, [AudioTrack("Original", copied)], recordings=[record])
        if additional_sources:
            project = import_recordings(project, additional_sources, 0, cancel_event)
        else:
            project.save()
    except Exception:
        shutil.rmtree(root)
        raise
    return project


def _unique_recording_name(source, records, tracks):
    used = {track.name for track in tracks}
    used.update(["Original", *(stem.capitalize() for stems in STEM_MODELS.values() for stem in stems)])
    for record in records:
        used.add(record.name)
        used.add(record.lane_name)
        used.update(record.stem_name(stem) for stems in STEM_MODELS.values() for stem in stems)
    base = source.stem
    name = base
    number = 2
    while name in used or any(f"{name} · {stem.capitalize()}" in used
                              for stems in STEM_MODELS.values() for stem in stems):
        name = f"{base} ({number})"
        number += 1
    return name


def import_recordings(project, sources, position, cancel_event=None):
    """Copy recordings into a project and place each at the specified timeline frame.

    The import is transactional across the selected files. Previously applied
    cuts and trims precede the imports, and therefore leave their new audio intact.
    """
    if type(position) is not int or position < 0:
        raise ValueError("Recording position must be a non-negative frame count.")
    sources = [_validate_input(source) for source in sources]
    if not sources:
        raise ValueError("Select at least one audio file.")
    records = project.recording_list
    tracks = list(project.tracks)
    history = project.timeline
    initial_frames = project.source_frames
    directories = []
    try:
        for source in sources:
            _check_cancelled(cancel_event)
            identifier = uuid.uuid4().hex
            folder = project.source.parent / f"recording-{identifier}"
            folder.mkdir()
            directories.append(folder)
            path = folder / "source.wav"
            original = _copy_input(source, path, cancel_event)
            frames = source_frame_count(path)
            name = _unique_recording_name(source, records, tracks)
            record = AudioRecording(identifier, name, path, original_path=original)
            records.append(record)
            tracks.append(AudioTrack(record.lane_name, path, recording_id=identifier))
            history = history.append(TimelineEdit("import", position, position + frames,
                                                  recording=identifier), initial_frames)
        _check_cancelled(cancel_event)
        updated = replace(project, tracks=tracks, recordings=records, timeline=history)
        updated.save()
    except Exception:
        for folder in directories:
            shutil.rmtree(folder)
        raise
    return updated


def separate_project(project, model, cancel_event=None, *, recording_id=PRIMARY_RECORDING):
    """Separate one recording into stems, retaining the rest of the project and its history."""
    if model not in STEM_MODELS:
        raise ValueError(f"Unknown stem model: {model}")
    record = next((record for record in project.active_recordings if record.id == recording_id), None)
    if record is None:
        raise ValueError("Select an active recording to extract stems.")
    _check_cancelled(cancel_event)
    output = Path(tempfile.mkdtemp(prefix="stems-", dir=record.path.parent))
    try:
        run_cancellable(
            [sys.executable, "-m", "demucs", "-n", model, "--float32",
             "--clip-mode", "none", "--filename", "{stem}.{ext}", "-o", output,
             record.path], cancel_event,
        )
        _check_cancelled(cancel_event)
        previous = {track.name: track.settings for track in project.tracks if track.recording_id == recording_id}
        stems = []
        for name in STEM_MODELS[model]:
            path = output / model / f"{name}.wav"
            if not path.is_file() or path.stat().st_size <= 44:
                raise RuntimeError(f"Demucs did not produce the {name} stem.")
            title = record.stem_name(name)
            stems.append(AudioTrack(title, path, previous.get(title, TrackSettings()), recording_id))
        tracks = []
        inserted = False
        for track in project.tracks:
            if track.recording_id != recording_id:
                tracks.append(track)
            elif not inserted:
                tracks.extend(stems)
                inserted = True
        records = [replace(item, model=model) if item.id == recording_id else item
                   for item in project.recording_list]
        updated = replace(project, tracks=tracks, recordings=records, model=model)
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


def _before_graphic_eq(settings):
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
    return filters


def graphic_eq_filters(settings, *, include_flat=False):
    """Return peaking filter arguments, optionally including all ten adjustable bands."""
    gains = TrackSettings().graphic_eq if settings.graphic_eq_bypass else settings.graphic_eq
    return [f"f={frequency}:t=q:w=1.414:g={gain}"
            for frequency, gain in zip(GRAPHIC_EQ_FREQUENCIES, gains) if include_flat or gain]


def after_graphic_eq_filters(settings):
    """Return the compressor, gain and balance filters downstream of graphic EQ."""
    filters = []
    if settings.compression:
        filters.append("acompressor=threshold=0.125:ratio=3:attack=10:release=150")
    if settings.gain:
        filters.append(f"volume={settings.gain}dB")
    if settings.pan:
        left = min(1.0, 1.0 - settings.pan / 100)
        right = min(1.0, 1.0 + settings.pan / 100)
        filters.append(f"pan=stereo|c0={left}*c0|c1={right}*c1")
    return filters


def track_filters(settings):
    """Build the FFmpeg filter chain for a stereo track at the mix sample rate."""
    return ",".join([*_before_graphic_eq(settings),
                     *(f"equalizer={args}" for args in graphic_eq_filters(settings)),
                     *after_graphic_eq_filters(settings)])


@dataclass(frozen=True)
class PlaybackTrack:
    """Prepared stereo float PCM with track settings for the live filter graph."""

    name: str
    path: Path
    frames: int
    settings: TrackSettings


@dataclass(frozen=True)
class PlaybackAudio:
    """A temporary preview with its full audio lanes and playable frame interval."""

    directory: Path
    tracks: tuple[PlaybackTrack, ...]
    start: int
    end: int
    master_gain: float
    enhancements: bool

    @property
    def frames(self):
        """Return the preview duration in frames, relative to its start."""
        return self.end - self.start


def prepare_playback(project, parent, cancel_event=None, *, track=None, frame_range=None, enhancements=True):
    """Prepare editable preview lanes, leaving graphic EQ and downstream filters for playback.

    The caller owns the returned scratch directory. Mix selection, source reference,
    and individual track previews use the same project timeline and source decoding.
    """
    master_gain = project.master_gain if track is None else 0.0
    _validate_master_gain(master_gain)
    _check_cancelled(cancel_event)
    tracks = active_tracks(project.mixer_tracks) if track is None else [track]
    if not tracks:
        raise ValueError("No audible tracks. Unmute or change the soloed tracks.")
    source_frames = project.source_frames
    if frame_range is not None:
        start, end = frame_range
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= project.timeline.length(source_frames)):
            raise ValueError("Choose a valid audio selection.")
    directory = Path(tempfile.mkdtemp(prefix="preview-", dir=parent))
    prepared = []
    try:
        edited = frame_range is not None or any(project.timeline.changes_audio(item.name, item.recording_id)
                                                for item in tracks)
        for index, item in enumerate(tracks):
            _check_cancelled(cancel_event)
            settings = item.settings if enhancements else TrackSettings()
            pcm = directory / f"track-{index}.f32"
            filters = ",".join(_before_graphic_eq(settings))
            if edited:
                materialize_audio(item.path, pcm, project.timeline, item.name, source_frames,
                                  cancel_event, filters, recording=item.recording_id)
            else:
                run_cancellable([_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", item.path,
                                 "-af", filters, "-ar", str(SAMPLE_RATE), "-ac", "2", "-f", "f32le", pcm],
                                cancel_event)
            frames = pcm.stat().st_size // 8
            if not frames:
                raise ValueError("Recording contains no playable audio samples.")
            prepared.append(PlaybackTrack(item.name, pcm, frames, settings))
        start, end = frame_range if frame_range is not None else (0, max(item.frames for item in prepared))
        _check_cancelled(cancel_event)
        return PlaybackAudio(directory, tuple(prepared), start, end, master_gain, enhancements)
    except Exception:
        shutil.rmtree(directory)
        raise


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
                                           or any(timeline.changes_audio(track.name, track.recording_id) for track in tracks))
        for index, track in enumerate(tracks):
            filters = track_filters(track.settings) if enhancements else track_filters(TrackSettings())
            if edited:
                pcm = scratch / f"track-{index}.f32"
                materialize_audio(track.path, pcm, timeline, track.name, source_frames,
                                  cancel_event, filters, recording=track.recording_id)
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
    return _render_project_tracks(project, active_tracks(project.mixer_tracks), output,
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
                          if edit.kind != "split" and edit.applies_to(track.name, track.recording_id))
            key = (track.path.resolve(), stat.st_size, stat.st_mtime_ns, frames, track.recording_id, edits)
            cached = previous.get(track.name)
            if cached and cached.cache_key == key and cached.path.is_file():
                result[track.name] = cached
                continue
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".f32", delete=False) as temporary:
                path = Path(temporary.name)
            created.append(path)
            materialize_audio(track.path, path, project.timeline, track.name, frames, cancel_event,
                              recording=track.recording_id)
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
        for index, track in enumerate(project.mixer_tracks, start=1):
            _check_cancelled(cancel_event)
            name = "".join(char for char in track.name if char.isalnum() or char in "-_")
            render_track(track, folder / f"{index:02d}-{name or 'track'}.wav", cancel_event,
                         project=project)
    except Exception:
        shutil.rmtree(folder)
        raise
    return folder
