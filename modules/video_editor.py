"""Frame-based non-linear editing, project persistence and local FFmpeg rendering."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps

from modules.music_video import (
    OperationCancelled, SubtitleCue, format_srt, normalize_caption_text, parse_srt,
    run_cancellable, stored_project_path, subtitle_filter,
)

FPS = 30
SAMPLE_RATE = 48000
FRAME_SAMPLES = SAMPLE_RATE // FPS
TRACK_KINDS = ("video", "still", "audio", "subtitle")
AUDIO_TRACK_KINDS = ("video", "audio")
MIN_GAIN_DB = -60
MAX_GAIN_DB = 12
MAX_BALANCE = 100
MAX_REVERB_MIX = 100
MIN_REVERB_DECAY = 0.1
MAX_REVERB_DECAY = 5.0
DEFAULT_REVERB_DECAY = 1.2
EFFECTS = {
    "None": "",
    "Grayscale": "hue=s=0",
    "Sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "High contrast": "eq=contrast=1.3:saturation=1.15",
    "Soft blur": "gblur=sigma=5",
    "Mirror": "hflip",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


def _id():
    return uuid.uuid4().hex


def seconds_to_frames(seconds):
    """Convert finite, nonnegative timeline seconds to the nearest 30 fps frame."""
    seconds = float(seconds)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Time must be finite and nonnegative.")
    return round(seconds * FPS)


def _seconds(frames):
    return f"{frames / FPS:.9f}"


@dataclass(frozen=True)
class Asset:
    """A referenced source file and the stream information needed for editing."""

    path: str
    kind: str
    frames: int = 0
    video_stream: int | None = None
    audio_stream: int | None = None
    channels: int = 0
    id: str = field(default_factory=_id)

    @property
    def name(self):
        """Return the source filename for the media bin."""
        return Path(self.path).name


def probe_asset(path):
    """Inspect a local still, video or audio file using Pillow and FFprobe."""
    path = Path(path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Choose a media file: {path}")
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        with Image.open(path) as image:
            if getattr(image, "n_frames", 1) == 1:
                image.verify()
                return Asset(str(path), "still")
    probe = shutil.which("ffprobe")
    if not probe:
        raise RuntimeError("FFprobe is required to import video and audio.")
    completed = subprocess.run(
        [probe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    data = json.loads(completed.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    stream = video or audio
    if not stream:
        raise ValueError(f"No video or audio stream in {path.name}.")
    duration = stream.get("duration")
    if duration in (None, "N/A"):
        duration = data.get("format", {}).get("duration")
    try:
        duration = float(duration)
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Could not determine the duration of {path.name}.") from exc
    # Round down so a source trim never requests a full frame beyond its end.
    frames = max(1, math.floor(duration * FPS + 1e-6))
    return Asset(str(path), "video" if video else "audio", frames,
                 video["index"] if video else None, audio["index"] if audio else None,
                 int(audio.get("channels", 0)) if audio else 0)


@dataclass(frozen=True)
class Track:
    """A named timeline lane of a single media type, ordered from top to bottom."""

    kind: str
    name: str
    enabled: bool = True
    id: str = field(default_factory=_id)
    gain_db: float = 0.0
    balance: float = 0.0


@dataclass(frozen=True)
class Clip:
    """A non-destructive source interval or generated element on one timeline lane."""

    track_id: str
    start: int
    duration: int
    asset_id: str = ""
    source_in: int = 0
    text: str = ""
    color: str = "#171f30"
    effect: str = "None"
    gain_db: float = 0.0
    use_audio: bool = True
    id: str = field(default_factory=_id)
    fade_in_frames: int = 0
    fade_out_frames: int = 0
    reverb_mix: float = 0.0
    reverb_decay: float = DEFAULT_REVERB_DECAY

    @property
    def end(self):
        """Return the first timeline frame after this clip."""
        return self.start + self.duration


def _bounded_number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def track_channel_gains(track):
    """Return left/right linear gain for a track's dB volume and stereo balance."""
    volume = 10 ** (track.gain_db / 20)
    balance = track.balance / MAX_BALANCE
    return volume * min(1, 1 - balance), volume * min(1, 1 + balance)


def _default_tracks():
    return [Track("subtitle", "Subtitles"), Track("video", "Video 1"),
            Track("still", "Stills 1"), Track("audio", "Audio 1"), Track("audio", "Audio 2")]


@dataclass
class VideoEditorProject:
    """Editable media bin, ordered timeline tracks, clips and output dimensions."""

    assets: list[Asset] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=_default_tracks)
    clips: list[Clip] = field(default_factory=list)
    width: int = 1920
    height: int = 1080

    @property
    def duration(self):
        """Return project length in frames, including gaps and disabled tracks."""
        return max((clip.end for clip in self.clips), default=0)

    def asset(self, asset_id):
        """Return an asset by ID, or None for a generated element or unknown ID."""
        return next((asset for asset in self.assets if asset.id == asset_id), None)

    def track(self, track_id):
        """Return the track with the specified ID."""
        return next(track for track in self.tracks if track.id == track_id)

    def clip(self, clip_id):
        """Return the clip with the specified ID, or None if absent."""
        return next((clip for clip in self.clips if clip.id == clip_id), None)

    def clip_name(self, clip):
        """Return a media filename or descriptive label for a generated clip."""
        asset = self.asset(clip.asset_id)
        if asset:
            return asset.name
        if clip.text:
            return clip.text.splitlines()[0]
        return f"Color {clip.color}"

    def track_end(self, track_id):
        """Return the first free frame following every clip on a track."""
        return max((clip.end for clip in self.clips if clip.track_id == track_id), default=0)

    def add_asset(self, asset):
        """Register a probed asset once per source path and return the bin entry."""
        existing = next((item for item in self.assets if item.path == asset.path), None)
        if existing:
            return existing
        if asset.id in {item.id for item in self.assets}:
            raise ValueError("Duplicate asset ID.")
        self.assets.append(asset)
        return asset

    def add_track(self, kind, name):
        """Insert a new track above the existing tracks of its type."""
        if kind not in TRACK_KINDS or not name.strip():
            raise ValueError("A track needs a supported type and a name.")
        track = Track(kind, name.strip())
        group = ("subtitle", "video", "still", "audio")
        index = next((i for i, item in enumerate(self.tracks)
                      if group.index(item.kind) >= group.index(kind)), len(self.tracks))
        self.tracks.insert(index, track)
        return track

    def put_clip(self, clip):
        """Insert or replace a clip, rejecting out-of-bounds trims and lane overlaps."""
        self._validate_clip(clip)
        if any(other.id != clip.id and other.track_id == clip.track_id
               and other.start < clip.end and clip.start < other.end for other in self.clips):
            raise ValueError("Clips cannot overlap on the same track. Choose another track or time.")
        self.clips = [other for other in self.clips if other.id != clip.id] + [clip]

    def _validate_clip(self, clip):
        if any(type(value) is not int for value in (clip.start, clip.duration, clip.source_in)):
            raise ValueError("Clip times must be whole timeline frames.")
        if min(clip.start, clip.source_in) < 0 or clip.duration < 1:
            raise ValueError("Start and source-in must be nonnegative and duration positive.")
        track = next((track for track in self.tracks if track.id == clip.track_id), None)
        if track is None:
            raise ValueError("The clip track is missing.")
        asset = self.asset(clip.asset_id)
        if clip.asset_id and not asset:
            raise ValueError("The clip source is missing from the media bin.")
        if asset and track.kind != asset.kind:
            raise ValueError(f"Select a {asset.kind} track for this asset.")
        if not asset and track.kind not in ("still", "video", "subtitle"):
            raise ValueError("Audio tracks require a source file.")
        if track.kind == "subtitle" and not normalize_caption_text(clip.text):
            raise ValueError("Enter subtitle text.")
        if asset and asset.kind in ("audio", "video"):
            if clip.source_in + clip.duration > asset.frames:
                raise ValueError("The source trim extends beyond the media duration.")
        elif clip.source_in:
            raise ValueError("Stills, colors, titles and subtitles have no source-in offset.")
        if clip.effect not in EFFECTS or (clip.effect != "None" and track.kind not in ("video", "still")):
            raise ValueError("Choose a supported effect for a visual track.")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", clip.color):
            raise ValueError("Choose a color in #RRGGBB format.")
        if not math.isfinite(clip.gain_db) or not MIN_GAIN_DB <= clip.gain_db <= MAX_GAIN_DB:
            raise ValueError("Audio gain must be between -60 and +12 dB.")
        if any(type(value) is not int or not 0 <= value <= clip.duration
               for value in (clip.fade_in_frames, clip.fade_out_frames)):
            raise ValueError("Audio fades must be whole frames within the clip duration.")
        if not _bounded_number(clip.reverb_mix, 0, MAX_REVERB_MIX):
            raise ValueError("Reverb mix must be between 0 and 100 percent.")
        if not _bounded_number(clip.reverb_decay, MIN_REVERB_DECAY, MAX_REVERB_DECAY):
            raise ValueError("Reverb decay must be between 0.1 and 5 seconds.")
        if (clip.fade_in_frames or clip.fade_out_frames or clip.reverb_mix) and not (
                asset and asset.audio_stream is not None):
            raise ValueError("Audio effects require a clip with an audio stream.")

    def split(self, clip_id, frame):
        """Split a clip at an interior timeline frame, preserving both source intervals."""
        clip = self.clip(clip_id)
        if not clip or type(frame) is not int or not clip.start < frame < clip.end:
            raise ValueError("Place the playhead inside the selected clip to split it.")
        left = self._slice(clip, clip.start, frame)
        right = self._slice(clip, frame, clip.end, new_id=True)
        self.put_clip(left)
        self.put_clip(right)
        return right

    def _slice(self, clip, start, end, *, new_id=False):
        asset = self.asset(clip.asset_id)
        offset = start - clip.start if asset and asset.kind in ("video", "audio") else 0
        duration = end - start
        # Fades remain on the surviving outside edges of the original clip.
        # A newly cut edge does not acquire an additional fade.
        fade_in = min(clip.fade_in_frames, duration) if start == clip.start else 0
        fade_out = min(clip.fade_out_frames, duration) if end == clip.end else 0
        return replace(clip, start=start, duration=duration, source_in=clip.source_in + offset,
                       fade_in_frames=fade_in, fade_out_frames=fade_out,
                       id=_id() if new_id else clip.id)

    def ripple_cut(self, start, end):
        """Remove a frame interval across every track, closing time and preserving sync."""
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= self.duration:
            raise ValueError("Choose a positive cut interval within the timeline.")
        length = end - start
        result = []
        for clip in self.clips:
            if clip.end <= start:
                result.append(clip)
            elif clip.start >= end:
                result.append(replace(clip, start=clip.start - length))
            else:
                if clip.start < start:
                    result.append(self._slice(clip, clip.start, start))
                if clip.end > end:
                    right = self._slice(clip, end, clip.end, new_id=clip.start < start)
                    result.append(replace(right, start=start))
        self.clips = result

    def import_subtitles(self, path, track_id, offset=0):
        """Add SRT cues to a subtitle track at a frame offset, atomically."""
        if self.track(track_id).kind != "subtitle" or type(offset) is not int or offset < 0:
            raise ValueError("Choose a subtitle track and nonnegative offset.")
        cues = parse_srt(Path(path).read_text(encoding="utf-8-sig"))
        if not cues:
            raise ValueError("The SRT contains no subtitle cues.")
        original = self.clips.copy()
        try:
            for cue in cues:
                start = seconds_to_frames(cue.start)
                end = max(start + 1, seconds_to_frames(cue.end))
                self.put_clip(Clip(track_id, offset + start, end - start, text=cue.text))
        except Exception:
            self.clips = original
            raise

    def validate(self):
        """Check the complete timeline's IDs, dimensions, source trims and lane intervals."""
        if any(type(side) is not int or side < 2 or side % 2 for side in (self.width, self.height)):
            raise ValueError("Output dimensions must be positive even integers.")
        for records in (self.assets, self.tracks, self.clips):
            if len({record.id for record in records}) != len(records):
                raise ValueError("Duplicate project IDs.")
        for asset in self.assets:
            if asset.kind not in ("video", "still", "audio") or not asset.path:
                raise ValueError("Invalid asset type or path.")
            if asset.kind != "still" and (type(asset.frames) is not int or asset.frames < 1):
                raise ValueError("Invalid asset duration.")
            if asset.kind == "video" and asset.video_stream is None:
                raise ValueError("Missing video stream.")
            if asset.kind == "audio" and asset.audio_stream is None:
                raise ValueError("Missing audio stream.")
        for track in self.tracks:
            if track.kind not in TRACK_KINDS or not track.name.strip():
                raise ValueError("Invalid track type or name.")
            if not _bounded_number(track.gain_db, MIN_GAIN_DB, MAX_GAIN_DB):
                raise ValueError("Track gain must be between -60 and +12 dB.")
            if not _bounded_number(track.balance, -MAX_BALANCE, MAX_BALANCE):
                raise ValueError("Track balance must be between -100 and +100.")
            if track.kind not in AUDIO_TRACK_KINDS and (track.gain_db or track.balance):
                raise ValueError("Only video and audio tracks have mixer controls.")
            previous_end = 0
            for clip in sorted((c for c in self.clips if c.track_id == track.id), key=lambda c: c.start):
                if clip.start < previous_end:
                    raise ValueError("Clips overlap on the same track.")
                previous_end = clip.end
        for clip in self.clips:
            self._validate_clip(clip)

    def save(self, path):
        """Atomically write a versioned JSON project, referencing its original media files."""
        self.validate()
        path = Path(path).expanduser().resolve()
        if path in {Path(asset.path).resolve() for asset in self.assets}:
            raise ValueError("A project cannot overwrite its source media.")
        data = asdict(self)
        data.update({"format": "venice-nlve", "version": 1})
        for asset in data["assets"]:
            asset["path"] = stored_project_path(asset["path"], path.parent)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            temporary = Path(directory) / "project.json"
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            temporary.replace(path)

    @classmethod
    def load(cls, path):
        """Read a saved editor project and resolve paths relative to the document."""
        path = Path(path).expanduser().resolve()
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("format") != "venice-nlve" or data.get("version") != 1:
            raise ValueError("This is not a supported non-linear editor project.")
        project = cls(
            assets=[Asset(**{**record, "path": str((path.parent / record["path"]).resolve())})
                    for record in data["assets"]],
            tracks=[Track(**record) for record in data["tracks"]],
            clips=[Clip(**record) for record in data["clips"]],
            width=data["width"], height=data["height"],
        )
        project.validate()
        return project


def _intervals(clips, duration):
    boundaries = sorted({0, duration, *(point for clip in clips for point in (clip.start, clip.end))})
    for start, end in zip(boundaries, boundaries[1:]):
        yield start, end, [clip for clip in clips if clip.start <= start < clip.end]


def _ordered_clips(project, kinds):
    return [clip for track in project.tracks if track.enabled and track.kind in kinds
            for clip in project.clips if clip.track_id == track.id]


def _visual_segments(project):
    segments = []
    for start, end, active in _intervals(_ordered_clips(project, ("video", "still")), project.duration):
        clip = active[0] if active else None
        if segments and segments[-1][2] == clip:
            segments[-1] = (segments[-1][0], end, clip)
        else:
            segments.append((start, end, clip))
    return segments


def _subtitle_cues(project):
    cues = []
    for start, end, active in _intervals(_ordered_clips(project, ("subtitle",)), project.duration):
        if active:
            text = "\n".join(normalize_caption_text(clip.text) for clip in active)
            if cues and cues[-1].end == start / FPS and cues[-1].text == text:
                cues[-1] = replace(cues[-1], end=end / FPS)
            else:
                cues.append(SubtitleCue(start / FPS, end / FPS, text))
    return cues


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise OperationCancelled("Operation cancelled.")


def _render_segment(ffmpeg, project, segment, size, directory, output, cancel, preview):
    start, end, clip = segment
    count = end - start
    width, height = size
    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-filter_threads", "1",
               "-abort_on", "empty_output"]
    asset = project.asset(clip.asset_id) if clip else None
    if asset and asset.kind == "video":
        source_start = clip.source_in + start - clip.start
        # Preserve the decoded frames from the preceding keyframe. The FPS
        # filter discards negative output times while retaining a held frame
        # when a source trim falls between native video frames.
        command += ["-ss", _seconds(source_start), "-noaccurate_seek", "-i", asset.path,
                    "-map", f"0:{asset.video_stream}"]
    elif asset:
        still = directory / "still.png"
        with Image.open(asset.path) as image:
            image = ImageOps.exif_transpose(image).convert("RGBA")
            background = Image.new("RGB", image.size, "black")
            background.paste(image, mask=image.getchannel("A"))
            background.save(still)
        command += ["-loop", "1", "-framerate", str(FPS), "-i", still]
    else:
        color = clip.color if clip else "#000000"
        command += ["-f", "lavfi", "-i", f"color=c=0x{color[1:]}:s={width}x{height}:r={FPS}"]
    # Respect display aspect ratio of non-square-pixel video before letterboxing.
    filters = ["scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1",
               f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2",
               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2", "setsar=1", f"fps={FPS}:start_time=0"]
    if asset and asset.kind == "video":
        filters.append(f"tpad=stop_mode=clone:stop_duration={_seconds(count)}")
    if clip and EFFECTS[clip.effect]:
        filters.append(EFFECTS[clip.effect])
    if clip and not asset and clip.text:
        title = directory / "title.srt"
        title.write_text(format_srt([SubtitleCue(0, count / FPS, clip.text)]), encoding="utf-8")
        filters.append(subtitle_filter(title, "DejaVu Sans", 30, 5))
    command += ["-vf", ",".join(filters), "-frames:v", str(count), "-an", "-sn",
                "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast" if preview else "fast",
                "-crf", "28" if preview else "18", "-pix_fmt", "yuv420p",
                "-video_track_timescale", str(FPS * 1000)]
    if preview:
        command += ["-g", str(FPS)]
    command.append(output)
    run_cancellable(command, cancel)


def preview_size(project):
    """Return the even dimensions of the project's aspect-preserving preview."""
    scale = min(1, 640 / project.width, 360 / project.height)
    return tuple(max(2, round(side * scale / 2) * 2) for side in (project.width, project.height))


@lru_cache(maxsize=4)
def _afir_normalization(ffmpeg):
    """Disable impulse normalization across FFmpeg's old and new afir options."""
    result = subprocess.run([ffmpeg, "-hide_banner", "-h", "filter=afir"],
                            capture_output=True, text=True, check=True, timeout=10)
    options = result.stdout + result.stderr
    return "irnorm=-1" if re.search(r"^\s+irnorm\s", options, re.MULTILINE) else "gtype=none"


def _room_impulse(decay):
    # A deterministic diffuse response with a short predelay and 60 dB decay.
    # Scale its energy with length so the wet level stays comparable between rooms.
    amplitude = 0.65 * math.sqrt(18 * math.log(10) / (SAMPLE_RATE * decay))
    return (f"anoisesrc=r={SAMPLE_RATE}:d={decay:.6f}:a={amplitude:.9f}:c=white:s=421,"
            f"aeval=val(0)*exp(-{3 * math.log(10):.9f}*t/{decay:.6f}),adelay=15:all=1")


def audio_mix_inputs(project, clips, *, silence_input, limit, apply_track_mix=True, ffmpeg=None):
    """Build FFmpeg inputs and a sample-aligned stereo mix for timeline clips.

    Clip effects are processed before the track gain and balance. Set
    apply_track_mix=False when preparing PCM for adjustable live faders.
    A silent input establishes the timeline duration. The optional executable
    selects the matching FFmpeg convolution-filter options when reverb is used.
    """
    total_samples = project.duration * FRAME_SAMPLES
    inputs = []
    filters = [f"[{silence_input}:a]atrim=end_sample={total_samples},asetpts=PTS-STARTPTS[silence]"]
    labels = ["[silence]"]
    next_input = silence_input + 1
    for clip in clips:
        asset = project.asset(clip.asset_id)
        if not (asset and asset.audio_stream is not None and clip.use_audio):
            continue
        input_index = next_input
        next_input += 1
        name = f"audio{input_index}"
        label = f"[{name}]"
        samples = clip.duration * FRAME_SAMPLES
        inputs += ["-ss", _seconds(clip.source_in), "-t", _seconds(clip.duration), "-i", asset.path]
        chain = (f"[{input_index}:{asset.audio_stream}]aresample={SAMPLE_RATE}:async=1:first_pts=0,"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                 f"atrim=end_sample={samples}")
        if clip.reverb_mix:
            ir_index = next_input
            next_input += 1
            inputs += ["-f", "lavfi", "-i", _room_impulse(clip.reverb_decay)]
            normalization = _afir_normalization(ffmpeg or shutil.which("ffmpeg") or "ffmpeg")
            wet = clip.reverb_mix / MAX_REVERB_MIX
            # Pad short embedded streams so their reverberation can decay
            # into the remaining clip interval; the timeline length is fixed.
            filters.append(f"{chain},apad=whole_len={samples},atrim=end_sample={samples},"
                           f"asplit=2[{name}dry][{name}source]")
            filters.append(f"[{name}source][{ir_index}:a]afir=dry=1:wet=1:irfmt=mono:"
                           f"{normalization}:minp=256:maxp=1024[{name}wet]")
            chain = (f"[{name}dry][{name}wet]amix=inputs=2:duration=first:normalize=0:"
                     f"weights='{1 - wet:.8g} {wet:.8g}',atrim=end_sample={samples}")
        if clip.fade_in_frames:
            chain += f",afade=t=in:ss=0:ns={clip.fade_in_frames * FRAME_SAMPLES}"
        if clip.fade_out_frames:
            fade_samples = clip.fade_out_frames * FRAME_SAMPLES
            chain += f",afade=t=out:ss={samples - fade_samples}:ns={fade_samples}"
        chain += f",volume={clip.gain_db}dB"
        if apply_track_mix:
            left, right = track_channel_gains(project.track(clip.track_id))
            if (left, right) != (1.0, 1.0):
                chain += f",pan=stereo|c0={left:.12g}*c0|c1={right:.12g}*c1"
        filters.append(f"{chain},adelay={clip.start * FRAME_SAMPLES}S:all=1{label}")
        labels.append(label)
    mix = "".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0"
    if limit:
        mix += ",alimiter=limit=0.95:level=0:latency=1"
    filters.append(mix + "[mix]")
    return inputs, ";".join(filters)


def render_project(project, output, cancel=None, progress=None, *, preview=False):
    """Render an H.264/AAC MP4 from the timeline, publishing only after success.

    Higher enabled visual lanes cover lower ones. Embedded video audio and audio
    lanes mix independently, with stereo output and silent gaps. Subtitles are
    burned in. Preview uses the same composition at reduced size and quality.
    """
    project.validate()
    if not project.duration:
        raise ValueError("Add at least one clip before rendering.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required to render a project.")
    output = Path(output).expanduser().resolve()
    if output in {Path(asset.path).resolve() for asset in project.assets}:
        raise ValueError("The render cannot overwrite its source media.")
    if output.suffix.lower() != ".mp4":
        raise ValueError("Choose an MP4 output filename.")
    enabled_clips = _ordered_clips(project, TRACK_KINDS)
    for clip in enabled_clips:
        asset = project.asset(clip.asset_id)
        if asset and not Path(asset.path).is_file():
            raise FileNotFoundError(f"Missing media: {asset.path}")
    size = (project.width, project.height)
    if preview:
        size = preview_size(project)
    output.parent.mkdir(parents=True, exist_ok=True)
    notify = progress or (lambda message: None)
    with tempfile.TemporaryDirectory(prefix="venice-nlve-") as work:
        directory = Path(work)
        segments = _visual_segments(project)
        concat = []
        for index, segment in enumerate(segments):
            _check_cancel(cancel)
            notify(f"Rendering picture {index + 1} of {len(segments)}…")
            filename = f"segment-{index:05d}.mp4"
            _render_segment(ffmpeg, project, segment, size, directory, directory / filename, cancel, preview)
            # Explicit durations use frame boundaries even if MP4 reports rounded milliseconds.
            concat.extend([f"file '{filename}'", f"duration {_seconds(segment[1] - segment[0])}"])
        playlist = directory / "picture.ffconcat"
        playlist.write_text("\n".join(concat) + "\n", encoding="utf-8")
        notify("Mixing sound and applying subtitles…")
        _check_cancel(cancel)
        command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-filter_threads", "1",
                   "-filter_complex_threads", "1", "-f", "concat", "-safe", "0", "-i", playlist,
                   "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        inputs, filters = audio_mix_inputs(project, _ordered_clips(project, ("video", "audio")),
                                          silence_input=1, limit=True, ffmpeg=ffmpeg)
        command += inputs + ["-filter_complex", filters, "-map", "0:v:0", "-map", "[mix]"]
        cues = _subtitle_cues(project)
        if cues:
            subtitles = directory / "subtitles.srt"
            subtitles.write_text(format_srt(cues), encoding="utf-8")
            command += ["-vf", subtitle_filter(subtitles, "DejaVu Sans", 17), "-c:v", "libx264",
                        "-threads", "2", "-preset", "ultrafast" if preview else "fast",
                        "-crf", "28" if preview else "18", "-pix_fmt", "yuv420p"]
        else:
            command += ["-c:v", "copy"]
        # Rebase the joined segments onto an exact duration, including silent tail audio.
        with tempfile.TemporaryDirectory(dir=output.parent) as staging:
            temporary = Path(staging) / "render.mp4"
            command += ["-t", _seconds(project.duration), "-c:a", "aac", "-b:a", "192k",
                        "-ar", str(SAMPLE_RATE), "-ac", "2", "-movflags", "+faststart", temporary]
            run_cancellable(command, cancel)
            _check_cancel(cancel)
            temporary.replace(output)
    return output
