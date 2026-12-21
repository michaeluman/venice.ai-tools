"""Project data and FFmpeg helpers for the scene-queue video tool."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from PIL import Image, ImageOps
from PySide6.QtCore import QLockFile

from modules.music_video import ProjectPaths, resolve_project_path, run_cancellable, stored_project_path


APP_DATA_DIR = Path.home() / ".local" / "share" / "venice-ai-video"
CHARACTERS_PATH = APP_DATA_DIR / "characters.json"
TAIL_DURATIONS = (10, 15, 30)
SCENE_DURATION_TOLERANCE_SECONDS = 1.0


@dataclass
class Character:
    """A reusable identity with up to three views for reference-based generation."""

    name: str
    description: str = ""
    image_path: str = ""
    generation_prompt: str = ""
    side_image_path: str = ""
    back_image_path: str = ""
    scope: str = field(default="global", compare=False, repr=False)

    @classmethod
    def from_dict(cls, value):
        """Restore a character, including older single-reference records."""
        return cls(**{
            key: str(value.get(key, "")).strip()
            for key in ("name", "description", "image_path", "generation_prompt",
                        "side_image_path", "back_image_path")
        })

    @property
    def selection_key(self):
        """Return the persisted scene-selection name, qualifying project-local names."""
        return f"project:{self.name}" if self.scope == "project" else self.name

    @property
    def display_name(self):
        """Return a label that distinguishes private characters from shared characters."""
        return f"{self.name} (Project)" if self.scope == "project" else self.name

    @property
    def reference_views(self):
        """Return the configured view names and paths in front, side, back order."""
        return [(view, Path(path).expanduser()) for view, path in (
            ("front", self.image_path), ("side", self.side_image_path), ("back", self.back_image_path),
        ) if path]

    @property
    def reference_sheet_instruction(self):
        """Describe a multi-view reference sheet for the generation prompt."""
        views = self.reference_views
        if len(views) < 2:
            return ""
        angles = ", ".join(view for view, _ in views)
        return (f" The reference sheet shows one character from {angles}, left to right."
                " Use the relevant view for identity and appearance in a single scene.")

    def reference_image(self):
        """Return one reference path, composing available views into a cached sheet when needed."""
        views = self.reference_views
        if not views:
            return None
        for view, path in views:
            if not path.is_file():
                raise FileNotFoundError(f"{self.name}: {view} reference image is missing:\n{path}")
        if len(views) == 1:
            return views[0][1].resolve()

        # Address the derived image by its source contents so edits automatically invalidate it.
        digest = hashlib.sha256(b"character-reference-sheet-v1")
        sources = []
        for view, path in views:
            data = path.read_bytes()
            digest.update(view.encode("ascii"))
            digest.update(hashlib.sha256(data).digest())
            sources.append(data)
        cache = views[0][1].resolve().parent / ".reference-sheets"
        sheet_path = cache / f"{digest.hexdigest()}.jpg"
        if sheet_path.is_file():
            return sheet_path

        # Fit each complete view into an equal panel without cropping or stretching.
        panel_width, panel_height, margin = 680, 1024, 12
        sheet = Image.new("RGB", (panel_width * len(sources), panel_height), "#d9d9d9")
        for index, data in enumerate(sources):
            with Image.open(io.BytesIO(data)) as source:
                image = ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"),
                                         (panel_width - 2 * margin, panel_height - 2 * margin))
                x = index * panel_width + (panel_width - image.width) // 2
                y = (panel_height - image.height) // 2
                sheet.paste(image, (x, y), image)

        cache.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=cache, suffix=".jpg", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                sheet.save(temporary, format="JPEG", quality=92, subsampling=0)
                temporary.close()
                temporary_path.replace(sheet_path)
            finally:
                temporary_path.unlink(missing_ok=True)
        return sheet_path


CHARACTER_IMAGE_FIELDS = ("image_path", "side_image_path", "back_image_path")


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


def _read_character_library(path):
    """Return the original JSON and resolved records without migrating files."""
    if not path.exists():
        return None, [], []
    try:
        contents = path.read_text(encoding="utf-8")
        data = json.loads(contents)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not load character library:\n{path}\n\n{exc}") from exc
    if not isinstance(data, list):
        raise ValueError(f"Character library must contain a JSON array:\n{path}")
    records = [item for item in data if isinstance(item, dict)]
    return contents, records, [_character_from_record(item, path.parent) for item in records]


def load_characters(path=CHARACTERS_PATH):
    """Load any character library and import available legacy references."""
    path = Path(path).expanduser().resolve()
    contents, records, characters = _read_character_library(path)
    images = (path.parent / "images").resolve()
    for character, record in zip(characters, records):
        for key in CHARACTER_IMAGE_FIELDS:
            value = getattr(character, key)
            if value and Path(value).is_file() and (
                not Path(value).is_relative_to(images)
                or Path(str(record.get(key, ""))).is_absolute()
            ):
                return save_characters(characters, path, expected_contents=contents)
    return characters


def _library_lock(path):
    """Acquire a cross-process lock for a short character-library transaction."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path.parent / f".{path.name}.lock"))
    if not lock.tryLock(5000):
        raise RuntimeError(f"Character library is busy. Try again shortly:\n{path}")
    return lock


def save_characters(characters, path=CHARACTERS_PATH, *, expected_contents=None):
    """Import images and atomically save the library, checking migration's prior contents."""
    path = Path(path).expanduser().resolve()
    lock = _library_lock(path)
    try:
        if expected_contents is None or (path.exists() and path.read_text(encoding="utf-8") == expected_contents):
            return _save_character_records(characters, path)
    finally:
        lock.unlock()
    return load_characters(path)


def _save_character_records(characters, path):
    """Publish the library while its caller holds the write lock."""
    images = (path.parent / "images").resolve()
    images.mkdir(parents=True, exist_ok=True)
    records = []
    for character in characters:
        record = asdict(character)
        record.pop("scope")
        for key in CHARACTER_IMAGE_FIELDS:
            if not record[key]:
                continue
            source = Path(record[key]).expanduser().resolve()
            if source.is_file() and not source.is_relative_to(images):
                source = _install_project_asset(source, images, reuse=True)
            if source.is_relative_to(images):
                record[key] = (Path("images") / source.relative_to(images)).as_posix()
            else:
                # Keep missing legacy references so they can be repaired in the editor.
                record[key] = str(source)
        records.append(record)

    with NamedTemporaryFile(dir=path.parent, prefix=".characters-", delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(json.dumps(records, indent=2).encode("utf-8"))
            temporary.close()
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
    return [_character_from_record(record, path.parent) for record in records]


def update_character(original, updated, path=CHARACTERS_PATH):
    """Create, replace or delete one character without overwriting unrelated edits.

    Pass None for original when creating, or None for updated when deleting.
    An existing character must still match the caller's original snapshot.
    Return the saved character with resolved paths, or None after deletion.
    """
    path = Path(path).expanduser().resolve()
    lock = _library_lock(path)
    try:
        _, _, characters = _read_character_library(path)
        index = len(characters)
        if original is not None:
            index = next((i for i, item in enumerate(characters) if item.name == original.name), -1)
            if index < 0 or characters[index] != original:
                raise RuntimeError("This character changed in another editor. Reload the library and try again.")
        if updated is None:
            if original is None:
                raise ValueError("Choose a character to delete.")
            characters.pop(index)
        else:
            if not updated.name.strip():
                raise ValueError("Enter a character name.")
            if any(i != index and item.name.casefold() == updated.name.casefold()
                   for i, item in enumerate(characters)):
                raise ValueError("A character with that name already exists in this library.")
            if original is None:
                characters.append(updated)
            else:
                characters[index] = updated
        saved = _save_character_records(characters, path)
        return replace(saved[index], scope=updated.scope) if updated is not None else None
    finally:
        lock.unlock()


def load_project_characters(paths, global_characters=None):
    """Return shared characters and the current project's separately selectable characters."""
    shared = load_characters() if global_characters is None else list(global_characters)
    local = [replace(character, scope="project") for character in load_characters(paths.character_library)]
    combined = [*shared, *local]
    if len({character.selection_key for character in combined}) != len(combined):
        raise ValueError("Character selection names conflict. Rename the conflicting character in its library.")
    return combined


def project_document_root(project_file, data):
    """Resolve the media root recorded in a saved video project document."""
    project_file = Path(project_file)
    value = str(data.get("output_directory", "")).strip()
    root = Path(value).expanduser() if value else project_file.parent
    if not root.is_absolute():
        root = project_file.parent / root
    return root.resolve()


def _character_from_record(record, directory):
    """Resolve library-relative image paths for use by all the applications."""
    character = Character.from_dict(record)
    for key in CHARACTER_IMAGE_FIELDS:
        value = getattr(character, key)
        if value:
            image = Path(value).expanduser()
            if not image.is_absolute() and image.parts[:1] == ("images",):
                image = directory / image
            setattr(character, key, str(image.resolve()))
    return character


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


def trim_overlong_video(path, expected_seconds, cancel_event=None):
    """Trim surplus footage atomically and retain the original file if trimming fails."""
    path = Path(path)
    expected = float(expected_seconds)
    if not math.isfinite(expected) or expected <= 0:
        raise ValueError("The planned video duration must be positive.")
    actual = probe_video_duration(path)
    if scene_duration_matches(actual, expected) or actual < expected:
        return actual
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH. Install FFmpeg before trimming video.")
    with TemporaryDirectory(prefix="trim-", dir=path.parent) as directory:
        trimmed = Path(directory) / "trimmed.mp4"
        run_cancellable([
            ffmpeg, "-nostdin", "-y", "-i", path, "-t", f"{expected:.6f}",
            "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", trimmed,
        ], cancel_event)
        duration = probe_video_duration(trimmed)
        if not scene_duration_matches(duration, expected):
            raise RuntimeError(f"Trimmed clip is {duration:.2f}s; expected {expected:g}s: {path}")
        trimmed.replace(path)
    return duration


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
        if source.name.startswith(".") or source.is_symlink() or not source.is_file():
            continue
        destination = project_asset_directory(paths, source)
        if destination is not None:
            assets[source] = destination
    return assets


def project_asset_directory(paths, source):
    """Suggest the canonical persistent folder for a recognized project file."""
    suffix = source.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}:
        return paths.images
    if suffix in {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aiff", ".aif"}:
        return paths.audio
    if suffix in {".mp4", ".mov", ".webm", ".mkv", ".avi"}:
        if (source.is_relative_to(paths.scenes)
                or re.search(r"(?:^|-)scene-\d+(?:-[a-f0-9]+)?\.mp4$", source.name, re.IGNORECASE)
                or re.search(r"-title-[a-f0-9]+\.mp4$", source.name, re.IGNORECASE)):
            return paths.scenes
        return paths.output
    if suffix in {".txt", ".md", ".markdown", ".lrc", ".srt", ".vtt", ".ass", ".ssa", ".json", ".csv"}:
        if suffix != ".json" or not _is_project_document(source):
            return paths.metadata
    return None


def misplaced_project_assets(paths, project_file):
    """Find recognized resources outside their expected persistent folders."""
    assets = {}
    for folder, subdirs, filenames in os.walk(paths.root):
        directory = Path(folder)
        subdirs[:] = sorted(name for name in subdirs if not name.startswith(".")
                            and not (directory / name).is_symlink()
                            and directory / name not in (paths.temporary, paths.characters))
        if directory != paths.root and any(_is_project_document(directory / name)
                                           for name in filenames if name.lower().endswith(".json")):
            # A nested project owns its own resources.
            subdirs.clear()
            continue
        for name in sorted(filenames):
            source = directory / name
            if name.startswith(".") or source == project_file or source.is_symlink() or not source.is_file():
                continue
            destination = project_asset_directory(paths, source)
            if destination is not None and not source.is_relative_to(destination):
                assets[source] = destination
    return assets


def remap_project_assets(data, paths, project_file, moved):
    """Return a project document with resource references updated, preserving its version."""
    updated = deepcopy(data)
    version = int(updated.get("version", 1))
    base = paths.root if version >= 2 else project_file.parent
    music = updated.get("music_video", {})
    fields = [(updated, "audio_path"), (updated, "starting_image_path")]
    if isinstance(music, dict):
        fields.extend((music, key) for key in ("lyrics_path", "vocals_path", "srt_path",
                                                "title_image_path", "title_video_path"))
    for owner, key in fields:
        if owner.get(key):
            source = Path(resolve_project_path(owner[key], paths.root, project_file, version))
            if source in moved:
                owner[key] = stored_project_path(moved[source], base)
    # Older documents could omit the SRT path and rely on a conventional name.
    if isinstance(music, dict) and not music.get("srt_path"):
        try:
            filename = f"{project_slug(updated.get('project_name', ''))}.srt"
        except ValueError:
            pass
        else:
            for source in (paths.output / filename, paths.root / filename):
                if source in moved:
                    updated.setdefault("music_video", {})["srt_path"] = stored_project_path(moved[source], base)
                    break
    if isinstance(music, dict) and music.get("lyrics_text") and not music.get("lyrics_path"):
        for source in (paths.audio / "lyrics.txt", paths.root / "lyrics.txt"):
            if source in moved:
                music["lyrics_path"] = stored_project_path(moved[source], base)
                break
    return updated


def organize_project_document(paths, project_file, data, destinations):
    """Create the project layout and safely relocate selected resources and references."""
    created_dirs, installed = [], []
    moved, original_versions = {}, {}
    try:
        _create_project_directories(paths, created_dirs)
        candidates = misplaced_project_assets(paths, project_file)
        for source, directory in destinations.items():
            if (source not in candidates or directory not in paths.resource_directories
                    or directory in (paths.characters, paths.character_images)):
                raise ValueError(f"The selected resource or destination is unavailable:\n{source}")
            if source.parent == directory:
                continue
            original_versions[source] = _asset_version(source)
            destination = _install_project_asset(source, directory, link=True)
            installed.append(destination)
            moved[source] = destination
        updated = remap_project_assets(data, paths, project_file, moved)
        if json.loads(project_file.read_text(encoding="utf-8")) != data:
            raise RuntimeError("The project changed on disk. Reopen it before organizing.")
        if updated != data:
            save_project(project_file, updated)
    except BaseException:
        _rollback_project_assets(installed, created_dirs)
        raise
    remaining = _remove_original_assets(moved, original_versions)
    return updated, moved, remaining


def _create_project_directories(paths, created_dirs):
    """Create project directories in parent-first order for rollback."""
    for directory in (paths.root, paths.scenes.parent, *paths.resource_directories, paths.temporary):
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


def _rollback_project_assets(installed, created_dirs):
    """Remove newly installed copies and empty directories following a failure."""
    for resource in reversed(installed):
        resource.unlink(missing_ok=True)
    for directory in reversed(created_dirs):
        if not any(directory.iterdir()):
            directory.rmdir()


def _remove_original_assets(sources, original_versions):
    """Remove originals only after the destination files have been published."""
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


def _install_project_asset(source, directory, *, link=False, reuse=False):
    """Install an asset without overwriting files, optionally reusing identical copies."""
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
            if reuse and destination.is_file() and not destination.is_symlink():
                if source.read_bytes() == destination.read_bytes():
                    return destination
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
    created_dirs = []
    installed = []
    sources = {}
    original_versions = {}
    try:
        _create_project_directories(paths, created_dirs)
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
        _rollback_project_assets(installed, created_dirs)
        raise
    return _remove_original_assets(sources, original_versions)


def build_scene_prompt(overall_style, scene, characters, model_id, *, include_reference_images=True):
    """Compose one scene prompt, using image tags when references are supplied."""
    character_map = {character.selection_key: character for character in characters}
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
            if include_reference_images and character.reference_views:
                tag = f"<Image {image_index}>" if "seedance" in model_id.lower() else f"@Image{image_index}"
                detail += f". Match identity and appearance to {tag}."
                detail += character.reference_sheet_instruction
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
