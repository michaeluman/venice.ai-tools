"""Project data and FFmpeg helpers for the scene-queue video tool."""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from modules.music_video import ProjectPaths, run_cancellable, stored_project_path


APP_DATA_DIR = Path.home() / ".local" / "share" / "venice-ai-video"
CHARACTERS_PATH = APP_DATA_DIR / "characters.json"
TAIL_DURATIONS = (10, 15, 30)
SCENE_DURATION_TOLERANCE_SECONDS = 1.0


@dataclass
class Character:
    """A reusable character identity and optional visual reference."""

    name: str
    description: str = ""
    image_path: str = ""

    @classmethod
    def from_dict(cls, value):
        return cls(
            name=str(value.get("name", "")).strip(),
            description=str(value.get("description", "")).strip(),
            image_path=str(value.get("image_path", "")).strip(),
        )


@dataclass
class Scene:
    """One queued video clip."""

    number: int
    duration_seconds: int
    prompt: str = ""
    character_names: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, value):
        return cls(
            number=int(value.get("number", 0)),
            duration_seconds=int(value.get("duration_seconds", 30)),
            prompt=str(value.get("prompt", "")),
            character_names=[
                str(name) for name in value.get("character_names", [])
            ],
        )


def load_characters(path=CHARACTERS_PATH):
    """Load the persistent character library."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not load character library:\n{path}\n\n{exc}") from exc
    if not isinstance(data, list):
        raise ValueError(f"Character library must contain a JSON array:\n{path}")
    return [Character.from_dict(item) for item in data if isinstance(item, dict)]


def save_characters(characters, path=CHARACTERS_PATH):
    """Atomically save the persistent character library."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps([asdict(character) for character in characters], indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def probe_audio_duration(path):
    """Return an audio file duration in seconds using FFprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("FFprobe was not found on PATH. Install FFmpeg first.")
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio file does not exist:\n{path}")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not read the audio file.\n\n{result.stderr[-3000:]}")
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError("FFprobe did not return a valid audio duration.") from exc
    if duration <= 0:
        raise ValueError("The selected audio file has no positive duration.")
    return duration


def probe_video_duration(path):
    """Return a playable video file's duration in seconds using FFprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("FFprobe was not found on PATH. Install FFmpeg first.")
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Video file does not exist:\n{path}")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not read the video file.\n\n{result.stderr[-3000:]}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("FFprobe did not return valid JSON for the video file.") from exc
    video_streams = [
        stream
        for stream in data.get("streams", [])
        if isinstance(stream, dict) and stream.get("codec_type") == "video"
    ]
    if not video_streams:
        raise ValueError(f"The file contains no video stream:\n{path}")
    candidates = [data.get("format", {}).get("duration")]
    candidates.extend(stream.get("duration") for stream in video_streams)
    for value in candidates:
        try:
            duration = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            return duration
    raise ValueError(f"FFprobe did not report a positive video duration:\n{path}")


def scene_duration_matches(actual_seconds, expected_seconds, tolerance=SCENE_DURATION_TOLERANCE_SECONDS):
    """Return whether a scene clip duration is close enough to its plan."""
    return abs(float(actual_seconds) - float(expected_seconds)) <= float(tolerance)


def probe_video_dimensions(path):
    """Return the coded width and height of the first video stream."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("FFprobe was not found on PATH.")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    width, height = map(int, result.stdout.strip().split("x"))
    return width, height


def plan_scene_durations(audio_seconds, supported_durations=TAIL_DURATIONS):
    """Use the longest supported scenes and round the tail up as needed."""
    seconds = float(audio_seconds)
    if seconds <= 0:
        raise ValueError("Audio duration must be positive.")
    supported = sorted(set(supported_durations))
    if not supported or supported[0] <= 0:
        raise ValueError("The selected model has no supported scene durations.")
    longest = supported[-1]
    full_scenes = int(seconds // longest)
    remainder = seconds - (full_scenes * longest)
    durations = [longest] * full_scenes
    if remainder > 0.05 or not durations:
        tail = next(value for value in supported if remainder <= value)
        durations.append(tail)
    return durations


def supported_scene_durations(option):
    """Return the positive whole-second durations advertised by a video model."""
    return tuple(sorted({
        int(duration[:-1]) for duration in option.durations
        if re.fullmatch(r"[1-9][0-9]*s", duration)
    }))


def scene_clip_path(paths, slug, number, framing=None):
    """Locate an independent scene, keeping wizard profiles in separate caches."""
    filename = f"{slug}-scene-{number}.mp4"
    if framing is not None:
        digest = hashlib.sha256(json.dumps(framing).encode("utf-8")).hexdigest()[:16]
        return paths.scenes / digest / filename
    current_path = paths.scenes / filename
    legacy_path = paths.root / filename
    return legacy_path if not current_path.is_file() and legacy_path.is_file() else current_path


def project_slug(value):
    """Return a filesystem-safe project prefix."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value).strip())
    slug = re.sub(r"-+", "-", slug).strip("-._")
    if not slug:
        raise ValueError("Enter a project name containing letters or numbers.")
    return slug


def new_project_paths(parent, name):
    """Resolve a new project folder and reject an existing project document."""
    if not str(parent).strip():
        raise ValueError("Choose a parent directory for your projects.")
    slug = project_slug(name)
    parent = Path(parent).expanduser().resolve(strict=True)
    if not parent.is_dir():
        raise NotADirectoryError(f"Choose an existing parent directory:\n{parent}")
    root = parent / slug
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError(f"The project folder cannot be used:\n{root}")
    project_file = root / f"{slug}.venice-video-project.json"
    if any(_is_project_document(candidate) for candidate in root.glob("*.json")):
        raise FileExistsError(f"A project already exists in {root}. Use Open Project to work on it.")
    return ProjectPaths(root), project_file


def _is_project_document(candidate):
    if candidate.name.endswith(".venice-video-project.json"):
        return True
    if candidate.is_symlink() or not candidate.is_file():
        return False
    try:
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and "scenes" in payload and ("project_name" in payload or "video_model" in payload)


def loose_project_assets(paths):
    """Find top-level project media and sidecars by their recognizable file types."""
    if not paths.root.is_dir():
        return {}
    assets = {}
    for source in sorted(paths.root.iterdir()):
        if source.is_symlink() or not source.is_file():
            continue
        suffix = source.suffix.lower()
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}:
            destination = paths.images
        elif suffix in {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".lrc"} or source.name.lower() == "lyrics.txt":
            destination = paths.audio
        elif re.search(r"-scene-\d+\.mp4$", source.name, re.IGNORECASE):
            destination = paths.scenes
        elif suffix in {".mp4", ".mov", ".webm", ".mkv", ".avi", ".srt", ".vtt"}:
            destination = paths.output
        elif suffix == ".json":
            destination = paths.metadata
        else:
            continue
        assets[source] = destination
    return assets


def _install_project_asset(source, directory, *, link=False):
    """Place an asset at the first available name, preserving any existing files."""
    if source.parent == directory:
        return source
    count = 1
    destination = directory / source.name
    while True:
        try:
            if link:
                _publish_new_file(source, destination)
            else:
                _copy_new_file(source, destination)
            return destination
        except FileExistsError:
            count += 1
            destination = directory / f"{source.stem}-{count}{source.suffix}"


def _copy_new_file(source, destination):
    with source.open("rb") as original:
        output = destination.open("xb")
        try:
            with output:
                shutil.copyfileobj(original, output)
            shutil.copystat(source, destination)
        except BaseException:
            destination.unlink()
            raise


def _publish_new_file(source, destination):
    try:
        os.link(source, destination)
    except OSError as exc:
        if exc.errno not in {errno.EXDEV, errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM}:
            raise
        _copy_new_file(source, destination)


def _asset_version(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def create_project_document(paths, project_file, data, *, organize_assets=False):
    """Create folders, install media, and publish a new project without replacing an existing project."""
    locations = (paths.root, paths.audio, paths.images, paths.scenes.parent,
                 paths.scenes, paths.output, paths.temporary, paths.metadata)
    created_dirs = []
    installed = []
    sources = {}
    original_versions = {}
    try:
        for directory in locations:
            if directory.is_symlink():
                raise ValueError(f"Project directories cannot be symbolic links:\n{directory}")
            if not directory.is_dir():
                try:
                    directory.mkdir()
                except FileExistsError:
                    if not directory.is_dir():
                        raise
                else:
                    created_dirs.append(directory)
        if organize_assets:
            for source, directory in loose_project_assets(paths).items():
                original_versions[source] = _asset_version(source)
                destination = _install_project_asset(source, directory, link=True)
                installed.append(destination)
                sources[source] = destination

        for owner, key, directory in (
            (data, "audio_path", paths.audio),
            (data, "starting_image_path", paths.images),
            (data["music_video"], "title_image_path", paths.images),
        ):
            if owner[key]:
                source = Path(owner[key]).expanduser().resolve(strict=True)
                destination = sources.get(source)
                if destination is None:
                    move = organize_assets and source.parent == paths.root
                    if move:
                        original_versions[source] = _asset_version(source)
                    destination = _install_project_asset(source, directory, link=move)
                    if destination != source:
                        installed.append(destination)
                    sources[source] = destination
                owner[key] = stored_project_path(destination, paths.root)

        # Publish exclusively while all original files are still present.
        with NamedTemporaryFile(dir=paths.root, prefix=".project-", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                temporary.write(json.dumps(data, indent=2).encode("utf-8"))
                temporary.close()
                _publish_new_file(temporary_path, project_file)
            finally:
                temporary_path.unlink()
    except BaseException:
        for resource in reversed(installed):
            resource.unlink(missing_ok=True)
        for directory in reversed(created_dirs):
            if not any(directory.iterdir()):
                directory.rmdir()
        raise

    remaining = []
    for source, version in original_versions.items():
        destination = sources[source]
        try:
            if source != destination and destination.is_file() and _asset_version(source) == version:
                source.unlink()
            else:
                remaining.append(source)
        except OSError:
            remaining.append(source)
    return remaining


def build_scene_prompt(overall_style, scene, characters, model_id, *, include_reference_images=True):
    """Compose one scene prompt, using image tags when references are supplied."""
    character_map = {character.name: character for character in characters}
    selected = [
        character_map[name]
        for name in scene.character_names
        if name in character_map
    ]
    lines = []
    if overall_style.strip():
        lines.append("OVERALL VIDEO STYLE (apply consistently):\n" + overall_style.strip())
    if selected:
        details = []
        image_index = 1
        for character in selected:
            detail = character.name
            if character.description:
                detail += ": " + character.description
            if include_reference_images and character.image_path:
                tag = f"<Image {image_index}>" if "seedance" in model_id.lower() else f"@Image{image_index}"
                detail += f". Match identity and appearance to {tag}."
                image_index += 1
            details.append(detail)
        lines.append("CHARACTER CONTINUITY:\n" + "\n".join(f"- {item}" for item in details))
    lines.append(f"SCENE {scene.number} ({scene.duration_seconds} seconds):\n{scene.prompt.strip()}")
    lines.append(
        "Keep every named character visually consistent with prior scenes. "
        "Do not render captions, subtitles, logos, watermarks, or other visible text."
    )
    return "\n\n".join(lines)


def save_project(path, payload):
    """Atomically save a project JSON document."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def mux_project_audio(
    input_video,
    output_video,
    audio_path="",
    remove_generated_audio=True,
    audio_delay_seconds=0,
    cancel_event=None,
    timeout=1800,
):
    """Create the final MP4, replacing or mixing audio and forcing stereo."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH.")
    input_video = Path(input_video)
    output_video = Path(output_video)
    output_video.unlink(missing_ok=True)

    command = [ffmpeg, "-nostdin", "-y", "-i", str(input_video)]
    if audio_path:
        audio_seconds = probe_audio_duration(audio_path)
        audio_delay_seconds = max(0.0, float(audio_delay_seconds))
        output_seconds = audio_seconds + audio_delay_seconds
        command.extend(["-i", str(audio_path)])
        if remove_generated_audio or not media_has_audio(input_video):
            if audio_delay_seconds:
                delay_ms = round(audio_delay_seconds * 1000)
                command.extend(
                    [
                        "-filter_complex", f"[1:a:0]adelay={delay_ms}:all=1[audio]",
                        "-map", "0:v:0", "-map", "[audio]",
                    ]
                )
            else:
                command.extend(["-map", "0:v:0", "-map", "1:a:0"])
            command.extend(
                [
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-shortest",
                ]
            )
        else:
            music_filter = "[1:a:0]aformat=channel_layouts=stereo[music]"
            if audio_delay_seconds:
                delay_ms = round(audio_delay_seconds * 1000)
                music_filter = (
                    "[1:a:0]aformat=channel_layouts=stereo,"
                    f"adelay={delay_ms}:all=1[music]"
                )
            command.extend(
                [
                    "-filter_complex",
                    "[0:a:0]aformat=channel_layouts=stereo[clip];"
                    + music_filter + ";"
                    "[clip][music]amix=inputs=2:duration=shortest:normalize=0[mix]",
                    "-map", "0:v:0", "-map", "[mix]",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-shortest",
                ]
            )
        command.extend(["-t", f"{output_seconds:.6f}"])
    elif remove_generated_audio:
        command.extend(["-map", "0:v:0", "-c:v", "copy", "-an"])
    else:
        command.extend(["-map", "0:v:0", "-map", "0:a?", "-c", "copy"])
    command.extend(["-movflags", "+faststart", str(output_video)])

    if cancel_event is not None:
        try:
            run_cancellable(command, cancel_event)
        except Exception:
            output_video.unlink(missing_ok=True)
            raise
        result = None
    else:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    if (result is not None and result.returncode != 0) or not output_video.exists() or output_video.stat().st_size == 0:
        output_video.unlink(missing_ok=True)
        stderr = result.stderr[-6000:] if result is not None else ""
        raise RuntimeError(f"FFmpeg could not create the final audio mix.\n\n{stderr}")


def media_has_audio(path):
    """Return whether FFprobe finds an audio stream in a media file."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("FFprobe was not found on PATH. Install FFmpeg first.")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"FFprobe could not inspect media streams.\n\n{result.stderr[-3000:]}")
    return bool(result.stdout.strip())
