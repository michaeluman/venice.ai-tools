#!/usr/bin/env python3
"""Build an audio-length video from an editable queue of Venice scenes."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import threading
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

import requests
from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QImageReader, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from modules.music_video import (
    OperationCancelled,
    ProjectPaths,
    align_lyrics_to_words,
    burn_subtitles,
    copy_project_asset,
    cues_from_words,
    extract_vocals,
    format_srt,
    normalize_video_1080p,
    offset_cues,
    parse_srt,
    prepend_title_card,
    resolve_project_path,
    stored_project_path,
    transcribe_words,
    validate_cues,
)

from modules.video_project import (
    CHARACTERS_PATH,
    TAIL_DURATIONS,
    Character,
    Scene,
    build_scene_prompt,
    load_characters,
    mux_project_audio,
    plan_scene_durations,
    probe_audio_duration,
    probe_video_duration,
    project_slug,
    save_characters,
    save_project,
    scene_duration_matches,
)


def load_video_module():
    """Load the existing generator so this tool shares its API plumbing."""
    path = Path(__file__).with_name("venice-ai-video.py")
    spec = importlib.util.spec_from_file_location("venice_ai_video_base", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


video = load_video_module()
DEFAULT_PROJECT_MODEL = "seedance-2-5-reference-to-video-basic"
OPENING_IMAGE_MODEL = "venice-sd35"
IMAGE_GENERATE_URL = f"{video.API_BASE_URL}/image/generate"
MODEL_KIND_LABELS = {
    "reference": "Reference-to-video",
    "text": "Text-to-video",
    "image": "Image-to-video",
}


def model_kind(model):
    """Return the supported project mode for live model metadata."""
    model_id = video.model_identifier(model).lower()
    mode = str(video.model_constraints(model).get("model_type", "")).lower()
    reference_metadata = f"{model_id} {mode}" if mode else video.model_text(model)
    reference_markers = ("reference-to-video", "reference to video", "reference_to_video", "r2v")
    if any(marker in reference_metadata for marker in reference_markers):
        return "reference"
    if video.is_text_to_video_model(model):
        return "text"
    if "-transition" in model_id or "-first-last-frame-" in model_id:
        return ""
    if video.is_image_to_video_model(model):
        return "image"
    return ""


def supported_scene_durations(option, kind):
    """Return selectable scene lengths for the current model kind."""
    if kind != "image":
        return TAIL_DURATIONS
    return tuple(sorted({
        int(duration[:-1])
        for duration in option.durations
        if duration.endswith("s") and duration[:-1].isascii()
        and duration[:-1].isdecimal() and int(duration[:-1]) > 0
    }))


def project_model_framing(option):
    """Choose the resolution and aspect ratio for both quotes and renders."""
    resolution = "1080p" if "1080p" in option.resolutions else next(iter(option.resolutions), None)
    aspect_ratio = "16:9" if "16:9" in option.aspect_ratios else next(iter(option.aspect_ratios), None)
    return resolution, aspect_ratio


def project_scene_prompt(overall_style, scene, characters, model_id, kind):
    """Build the scene prompt, omitting character image tags in Image-to-video."""
    return build_scene_prompt(
        overall_style, scene, characters, model_id, include_reference_images=kind != "image"
    )


def starting_image_data_url(path):
    """Read a supported opening image and encode it for Venice."""
    if not path:
        raise ValueError("Choose a starting image for Image-to-video.")
    path = Path(path).expanduser()
    if not QImageReader(str(path)).canRead():
        raise ValueError(f"Could not read the starting image:\n{path}")
    return video.VeniceVideoWorker.image_to_data_url(path)


def opening_image_request(paths, slug, scene, characters, overall_style, aspect_ratio):
    """Build a first-scene still request and its project cache path."""
    try:
        ratio = Fraction((aspect_ratio or "16:9").replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        ratio = Fraction(16, 9)
    ratio = min(Fraction(4), max(Fraction(1, 4), ratio))
    character_details = "\n".join(
        f"{character.name}: {character.description}"
        for character in characters
        if character.name in scene.character_names and character.description
    )
    prompt = "\n\n".join(part for part in (
        "Create a single still showing the opening moment before this scene's action. "
        "Use the opening composition and character appearances. Omit captions, text, and logos.",
        scene.prompt.strip(),
        overall_style.strip(),
        character_details,
    ) if part)
    payload = {
        "model": OPENING_IMAGE_MODEL,
        "prompt": prompt[:1500].rstrip(),
        "width": round(16 * min(1, ratio)) * 64,
        "height": round(16 / max(1, ratio)) * 64,
        "format": "png",
        "variants": 1,
        "return_binary": False,
        "hide_watermark": True,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    return paths.images / f"{slug}-generated-starting-image-{digest}.png", payload


def cached_opening_image(path):
    """Read a generated opening image if it can still be reused."""
    if path.is_file() and not QImageReader(str(path), b"png").read().isNull():
        try:
            return starting_image_data_url(path)
        except (OSError, ValueError):
            pass
    return None


class ImageSceneClips:
    """Locate chained scene clips by their render inputs and predecessor."""

    def __init__(self, paths, slug, source_data_url, model_id, resolution, aspect_ratio):
        self.directory = paths.scenes / "image-to-video"
        self.slug = slug
        self.source_digest = hashlib.sha256(source_data_url.encode("ascii")).hexdigest()
        self.framing = (model_id, resolution, aspect_ratio)

    def path_for(self, scene, prompt, previous_clip):
        """Return a cache path tied to the actual predecessor used for this clip."""
        source = self.source_digest
        if previous_clip is not None:
            stat = previous_clip.stat()
            source = (previous_clip.name, stat.st_size, stat.st_mtime_ns)
        inputs = json.dumps((self.framing, scene.duration_seconds, prompt, source)).encode("utf-8")
        digest = hashlib.sha256(inputs).hexdigest()[:24]
        return self.directory / f"{self.slug}-scene-{scene.number}-{digest}.mp4"


class ProjectModelsWorker(QObject):
    """Discover Venice models that can render the supported scene workflows."""

    finished = Signal(object, str)
    failed = Signal(str)

    def __init__(self, api_key):
        super().__init__()
        self.api_key = api_key

    def run(self):
        """Fetch the live catalog and emit usable project video models."""
        try:
            response = requests.get(
                video.MODELS_URL,
                headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
                params={"type": "video"},
                timeout=video.HTTP_TIMEOUT,
            )
            if not response.ok:
                raise video.VeniceAPIError(
                    response.status_code,
                    video.MODELS_URL,
                    video.VeniceVideoWorker.response_diagnostic(response),
                )
            options = []
            for model in video.normalize_model_list(response.json()):
                kind = model_kind(model)
                option = video.model_option(model)
                if kind == "image" and supported_scene_durations(option, kind):
                    options.append((option, kind))
                elif kind in ("text", "reference") and "30s" in option.durations:
                    options.append((option, kind))
            options.sort(
                key=lambda item: (
                    item[1] != "reference",
                    item[0].model_id != DEFAULT_PROJECT_MODEL,
                    item[0].label.lower(),
                )
            )
            if not options:
                raise RuntimeError("No compatible project video models were found.")
            self.finished.emit(options, f"Loaded {len(options)} project video models.")
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ProjectCostWorker(QObject):
    """Request a quote for the current scene plan without queuing video."""

    finished = Signal(float, bool)
    failed = Signal(str)

    def __init__(
        self, api_key, model_id, durations, resolution, aspect_ratio,
        source_data_url=None, opening_image_pending=False,
    ):
        super().__init__()
        self.api_key = api_key
        self.model_id = model_id
        self.durations = list(durations)
        self.resolution = resolution
        self.aspect_ratio = aspect_ratio
        self.source_data_url = source_data_url
        self.opening_image_pending = opening_image_pending

    def run(self):
        """Fetch and sum the per-scene quotes for the selected model."""
        session = requests.Session()
        session.headers.update(
            {
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        try:
            total = 0.0
            for duration in self.durations:
                payload = {
                    "model": self.model_id,
                    "duration": f"{duration}s",
                }
                if self.resolution:
                    payload["resolution"] = self.resolution
                if self.aspect_ratio:
                    payload["aspect_ratio"] = self.aspect_ratio
                if self.source_data_url:
                    payload["image_url"] = self.source_data_url
                try:
                    response = session.post(
                        video.VIDEO_QUOTE_URL,
                        json=payload,
                        timeout=video.HTTP_TIMEOUT,
                    )
                except requests.RequestException as exc:
                    raise RuntimeError(
                        f"Could not connect to Venice:\n{video.VIDEO_QUOTE_URL}\n\n{exc}"
                    ) from exc
                if not response.ok:
                    raise video.VeniceAPIError(
                        response.status_code,
                        video.VIDEO_QUOTE_URL,
                        video.VeniceVideoWorker.response_diagnostic(response),
                    )
                try:
                    data = response.json()
                except ValueError as exc:
                    raise RuntimeError("Venice returned a non-JSON quote response.") from exc
                quote = video.VeniceVideoWorker.find_first_value(
                    data,
                    {"quote", "cost", "price", "amount"},
                )
                if quote is None:
                    raise RuntimeError("The quote response did not include a quote.")
                total += float(quote)
            self.finished.emit(total, self.opening_image_pending)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            session.close()


class ProjectGenerationWorker(video.VeniceVideoWorker):
    """Generate user-authored scenes, stitch them, and install final audio."""

    scene_ready = Signal(int, str, bool, float)
    project_saved = Signal(str)
    billing_state = Signal(bool)
    cancelled = Signal(str)

    @staticmethod
    def format_generation_cost(total):
        """Display the USD quote in equivalent Venice account credits."""
        return f"Estimated video generation cost: {total:.4f} credits"

    def __init__(
        self,
        api_key,
        scenes,
        characters,
        overall_style,
        project_paths,
        project_name,
        audio_path,
        remove_generated_audio,
        video_option,
        model_kind_value,
        resolution,
        aspect_ratio,
        title_image="",
        title_duration=5,
        srt_path="",
        burn_srt=False,
        subtitle_font="DejaVu Sans",
        subtitle_size=22,
        starting_image="",
        project_file=None,
        project_data=None,
    ):
        self.scenes = scenes
        self.characters = characters
        self.overall_style = overall_style
        self.project_name = project_name
        self.project_paths = project_paths
        self.audio_path = audio_path
        self.remove_generated_audio = remove_generated_audio
        self.video_option = video_option
        self.model_kind_value = model_kind_value
        self.project_file = project_file
        self.project_data = project_data
        self.title_image = title_image
        self.title_duration = float(title_duration)
        self.srt_path = srt_path
        self.burn_srt = bool(burn_srt)
        self.subtitle_font = subtitle_font
        self.subtitle_size = int(subtitle_size)
        final_path = project_paths.output / f"{project_name}.mp4"
        super().__init__(
            api_key=api_key,
            prompt=overall_style,
            source_file=starting_image if model_kind_value == "image" else "",
            output_file=str(final_path),
            video_model=video_option.model_id,
            generation_mode=video.IMAGE_TO_VIDEO_MODE if model_kind_value == "image" else video.TEXT_TO_VIDEO_MODE,
            total_seconds=sum(scene.duration_seconds for scene in scenes),
            segment_durations=[scene.duration_seconds for scene in scenes],
            video_resolution=resolution,
            video_aspect_ratio=aspect_ratio,
            reference_files=[],
            retain_intermediate_files=True,
        )

    def generate_starting_image(self, path, payload):
        """Generate and persist the opening image for a new Image-to-video chain."""
        self.check_cancelled()
        self.progress.emit(0, f"Generating a starting image from scene 1 with {OPENING_IMAGE_MODEL}...")
        self.billing_state.emit(True)
        try:
            response = self.post_json(IMAGE_GENERATE_URL, payload)
        finally:
            self.billing_state.emit(False)
        images = response.get("images") if isinstance(response, dict) else None
        if not isinstance(images, list) or not images or not isinstance(images[0], str):
            raise RuntimeError("Venice did not return a starting image.")
        try:
            image = base64.b64decode(images[0].split(",", 1)[-1], validate=True)
        except ValueError as exc:
            raise RuntimeError("Venice returned invalid starting image data.") from exc

        temporary_image = self.project_paths.temporary / "generated-starting-image.png"
        temporary_image.write_bytes(image)
        if QImageReader(str(temporary_image), b"png").read().isNull():
            raise RuntimeError("Venice returned an unreadable starting image.")
        source_data_url = starting_image_data_url(temporary_image)
        temporary_image.replace(path)
        self.source_file = path
        self.progress.emit(0, f"Saved starting image: {path}")
        return source_data_url

    def validate_pending_scenes(self, scenes):
        """Validate the scenes still needing generation before any billed request."""
        for scene in scenes:
            if not scene.prompt.strip():
                raise ValueError(f"Enter a prompt for scene {scene.number}.")
            if f"{scene.duration_seconds}s" not in self.video_option.durations:
                raise ValueError(f"The selected model does not support {scene.duration_seconds}-second scenes.")
        if self.is_image_to_video:
            return

        selected_names = {name for scene in scenes for name in scene.character_names}
        selected = [character for character in self.characters if character.name in selected_names]
        images = {character.name: character.image_path for character in selected if character.image_path}
        for path in images.values():
            if not Path(path).is_file():
                raise FileNotFoundError(f"A character reference image is missing:\n{path}")
        limit = self.video_option.max_reference_images
        if self.model_kind_value == "reference" and limit and any(
            sum(name in images for name in set(scene.character_names)) > limit for scene in scenes
        ):
            raise ValueError(f"The selected model supports at most {limit} character images per scene.")
        if self.model_kind_value == "text" and images:
            self.progress.emit(0, "The text-to-video model uses character descriptions.")

    def scan_reusable_scenes(self, prompts, image_clips):
        """Validate existing clips and find which scenes still need rendering."""
        self.progress.emit(0, "Checking existing scene clips...")
        reusable = {}
        pending = []
        previous_clip = None
        for index, scene in enumerate(self.scenes):
            self.check_cancelled()
            if image_clips:
                path = image_clips.path_for(scene, prompts[scene.number], previous_clip)
            else:
                filename = f"{self.project_name}-scene-{scene.number}.mp4"
                path = self.project_paths.scenes / filename
                legacy = self.project_paths.root / filename
                if not path.exists() and legacy.is_file():
                    path = legacy
            if path.exists():
                try:
                    duration = probe_video_duration(path)
                    if not scene_duration_matches(duration, scene.duration_seconds):
                        raise ValueError(f"duration is {duration:.2f}s; expected {scene.duration_seconds}s")
                except Exception as exc:
                    self.progress.emit(len(reusable), f"Scene {scene.number}: regenerating {path.name} ({exc}).")
                else:
                    reusable[scene.number] = path
                    previous_clip = path
                    self.scene_ready.emit(scene.number, str(path), True, duration)
                    continue
            if image_clips:
                # The new final frame will determine the rest of the chain.
                return reusable, self.scenes[index:]
            pending.append(scene)
        return reusable, pending

    @Slot()
    def run(self):
        """Reuse or generate the scene queue, then render the final project video."""
        temp_dir = self.project_paths.temporary
        try:
            if not self.scenes:
                raise ValueError("Add at least one scene to the queue.")
            self.project_paths.clean_temporary()
            self.project_paths.create()
            self.verify_dependencies()
            character_map = {character.name: character for character in self.characters}
            prompts = {
                scene.number: project_scene_prompt(
                    self.overall_style, scene, self.characters, self.video_model, self.model_kind_value
                )
                for scene in self.scenes
            }
            source_data_url = None
            opening_request = None
            if self.is_image_to_video:
                if self.source_file:
                    source_data_url = starting_image_data_url(self.source_file)
                else:
                    path, payload = opening_image_request(
                        self.project_paths, self.project_name, self.scenes[0], self.characters,
                        self.overall_style, self.video_aspect_ratio,
                    )
                    source_data_url = cached_opening_image(path)
                    if source_data_url:
                        self.source_file = path
                        self.progress.emit(0, f"Reusing starting image: {path.name}")
                    else:
                        opening_request = (path, payload)
            image_clips = None
            if source_data_url:
                image_clips = ImageSceneClips(
                    self.project_paths, self.project_name, source_data_url,
                    self.video_model, self.video_resolution, self.video_aspect_ratio,
                )
            if opening_request:
                segment_files, scenes_to_generate = {}, self.scenes
            else:
                segment_files, scenes_to_generate = self.scan_reusable_scenes(prompts, image_clips)
            self.check_cancelled()
            self.validate_pending_scenes(scenes_to_generate)
            if self.project_file is not None:
                save_project(self.project_file, self.project_data)
                self.project_saved.emit(str(self.project_file))
            if opening_request:
                source_data_url = self.generate_starting_image(*opening_request)
                image_clips = ImageSceneClips(
                    self.project_paths, self.project_name, source_data_url,
                    self.video_model, self.video_resolution, self.video_aspect_ratio,
                )
            if image_clips:
                image_clips.directory.mkdir(parents=True, exist_ok=True)
            previous_clip = next(reversed(segment_files.values()), None)
            self.check_cancelled()

            self.segment_durations = [scene.duration_seconds for scene in scenes_to_generate]
            if scenes_to_generate:
                self.estimate_generation_cost()
            else:
                self.progress.emit(0, "Estimated video generation cost: 0.0000 credits (all scene clips reused).")

            for scene in scenes_to_generate:
                self.check_cancelled()
                self.progress.emit(scene.number - 1, f"Preparing scene {scene.number} of {len(self.scenes)}...")
                if image_clips:
                    output_path = image_clips.path_for(scene, prompts[scene.number], previous_clip)
                    download_path = temp_dir / f"scene-{scene.number}.mp4"
                    if previous_clip is not None:
                        self.progress.emit(scene.number - 1, "Extracting the preceding scene's final frame...")
                        continuation_frame = temp_dir / "continuation.jpg"
                        self.extract_final_frame(previous_clip, continuation_frame, exact=True)
                        source_data_url = self.image_to_data_url(continuation_frame)
                    self.check_cancelled()
                else:
                    output_path = self.project_paths.scenes / f"{self.project_name}-scene-{scene.number}.mp4"
                    download_path = output_path
                selected = [
                    character_map[name]
                    for name in scene.character_names
                    if name in character_map
                ]
                reference_paths = [
                    Path(character.image_path)
                    for character in selected
                    if character.image_path
                ]
                reference_urls = []
                if self.model_kind_value == "reference":
                    reference_urls = [self.image_to_data_url(path) for path in reference_paths]
                segment = video.Segment(
                    number=scene.number,
                    duration_seconds=scene.duration_seconds,
                    description=prompts[scene.number],
                )
                self.reference_files = reference_paths if reference_urls else []
                self.billing_state.emit(True)
                try:
                    self.generate_video_segment(
                        segment=segment,
                        output_path=download_path,
                        source_data_url=source_data_url,
                        reference_data_urls=reference_urls,
                    )
                finally:
                    self.billing_state.emit(False)
                self.validate_media_file(download_path, f"scene {scene.number}")
                duration = probe_video_duration(download_path)
                if not scene_duration_matches(duration, scene.duration_seconds):
                    raise RuntimeError(
                        f"Generated scene {scene.number} is {duration:.2f}s; expected "
                        f"{scene.duration_seconds}s (±1.00s):\n{download_path}"
                    )
                if image_clips:
                    download_path.replace(output_path)
                segment_files[scene.number] = output_path
                previous_clip = output_path
                self.scene_ready.emit(scene.number, str(output_path), False, duration)
                self.progress.emit(scene.number, f"Saved {output_path.name} ({duration:.2f}s)")

            stitched = temp_dir / "stitched-scenes.mp4"
            self.progress.emit(len(self.scenes), "Stitching generated scenes...")
            ordered_segment_files = [segment_files[scene.number] for scene in self.scenes]
            self.stitch_segments(ordered_segment_files, stitched, self.cancel_event)
            self.check_cancelled()
            visual_input = stitched
            audio_delay = 0
            if self.title_image:
                self.progress.emit(len(self.scenes), "Prepending the title card...")
                visual_input = temp_dir / "title-and-scenes.mp4"
                prepend_title_card(
                    stitched,
                    self.title_image,
                    visual_input,
                    self.title_duration,
                    self.cancel_event,
                    preserve_audio=not self.remove_generated_audio,
                )
                audio_delay = self.title_duration
            else:
                self.progress.emit(len(self.scenes), "Normalizing the final video to 1920x1080...")
                visual_input = temp_dir / "normalized-scenes.mp4"
                normalize_video_1080p(
                    stitched, visual_input, self.cancel_event,
                    preserve_audio=not self.remove_generated_audio,
                )
            self.progress.emit(len(self.scenes), "Installing the project audio track...")
            mux_project_audio(
                visual_input,
                self.output_file,
                self.audio_path,
                self.remove_generated_audio,
                audio_delay_seconds=audio_delay,
                cancel_event=self.cancel_event,
                timeout=video.FFMPEG_STITCH_TIMEOUT_SECONDS,
            )
            self.validate_media_file(self.output_file, "final video")
            final_output = self.output_file
            if self.burn_srt:
                self.check_cancelled()
                self.progress.emit(len(self.scenes), "Burning subtitles into the final video...")
                captioned = self.project_paths.output / f"{self.project_name}-captioned.mp4"
                burn_subtitles(
                    self.output_file,
                    self.srt_path,
                    captioned,
                    self.subtitle_font,
                    self.subtitle_size,
                    self.cancel_event,
                )
                final_output = captioned
            self.finished.emit(str(final_output))
        except (video.GenerationCancelled, OperationCancelled) as exc:
            self.cancelled.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.billing_state.emit(False)
            self.session.close()
            self.project_paths.clean_temporary()


class MusicPreparationWorker(QObject):
    """Extract vocals and create a draft SRT without blocking the GUI."""

    progress = Signal(str)
    finished = Signal(str, str, str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(
        self,
        mode,
        audio_path,
        vocal_path,
        audio_directory,
        temporary_directory,
        srt_path,
        lyrics,
        whisper_model,
        subtitle_offset,
    ):
        super().__init__()
        self.mode = mode
        self.audio_path = Path(audio_path)
        self.vocal_path = Path(vocal_path) if vocal_path else None
        self.audio_directory = Path(audio_directory)
        self.temporary_directory = Path(temporary_directory)
        self.srt_path = Path(srt_path)
        self.lyrics = lyrics
        self.whisper_model = whisper_model
        self.subtitle_offset = float(subtitle_offset)
        self.cancel_event = threading.Event()
        self.active_process = None

    def cancel(self):
        self.cancel_event.set()
        process = self.active_process
        if process is not None and process.poll() is None:
            process.terminate()

    def _set_process(self, process):
        self.active_process = process

    def run(self):
        try:
            vocals = self.vocal_path
            if self.mode in {"vocals", "subtitles"} and (not vocals or not vocals.is_file()):
                self.progress.emit("Separating the vocal stem with Demucs...")
                temporary_vocals = extract_vocals(
                    self.audio_path,
                    self.temporary_directory,
                    self.cancel_event,
                    self._set_process,
                )
                vocals = copy_project_asset(
                    temporary_vocals,
                    self.audio_directory,
                    f"{self.audio_path.stem}-vocals.wav",
                )
            if self.mode == "vocals":
                self.finished.emit(str(vocals), "", "")
                return

            self.progress.emit(f"Transcribing vocals with faster-whisper ({self.whisper_model})...")
            words = transcribe_words(vocals, self.whisper_model, self.cancel_event)
            if self.lyrics.strip():
                cues = align_lyrics_to_words(self.lyrics, words)
                transcript = self.lyrics.strip()
            else:
                cues = cues_from_words(words)
                transcript = "\n".join(cue.text for cue in cues)
            if self.subtitle_offset:
                cues = offset_cues(cues, self.subtitle_offset)
            text = format_srt(cues)
            self.srt_path.parent.mkdir(parents=True, exist_ok=True)
            self.srt_path.write_text(text, encoding="utf-8")
            self.finished.emit(str(vocals), str(self.srt_path), transcript)
        except OperationCancelled as exc:
            self.cancelled.emit(str(exc))
        except Exception as exc:
            if self.cancel_event.is_set():
                self.cancelled.emit("Operation cancelled.")
            else:
                self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            shutil.rmtree(self.temporary_directory, ignore_errors=True)


class CharacterDialog(QDialog):
    """Edit one reusable character."""

    def __init__(self, parent=None, character=None):
        super().__init__(parent)
        self.setWindowTitle("Character")
        self.name_edit = QLineEdit(character.name if character else "")
        self.description_edit = QTextEdit(character.description if character else "")
        self.description_edit.setMinimumHeight(130)
        self.image_edit = QLineEdit(character.image_path if character else "")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.choose_image)
        image_row = QHBoxLayout()
        image_row.addWidget(self.image_edit, 1)
        image_row.addWidget(browse)
        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Description", self.description_edit)
        form.addRow("Reference image", image_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Character Image", self.image_edit.text(), "Images (*.png *.jpg *.jpeg *.webp)"
        )
        if path:
            self.image_edit.setText(path)

    def validate_and_accept(self):
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Missing name", "Enter a character name.")
            return
        path = self.image_edit.text().strip()
        if path and not Path(path).is_file():
            QMessageBox.warning(self, "Invalid image", f"The reference image does not exist:\n{path}")
            return
        self.accept()

    def character(self):
        return Character(
            name=self.name_edit.text().strip(),
            description=self.description_edit.toPlainText().strip(),
            image_path=self.image_edit.text().strip(),
        )


class ProjectWindow(QMainWindow):
    """Edit, preview, and render a scene-based Venice video project."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Venice AI Video Project Builder")
        self.resize(1180, 820)
        self.api_key = os.environ.get("VENICE_API_KEY", "").strip()
        self.characters = []
        self.scenes = []
        self.ready_scene_paths = {}
        self.current_scene_index = -1
        self.thread = None
        self.worker = None
        self.model_thread = None
        self.model_worker = None
        self.cost_thread = None
        self.cost_worker = None
        self.music_thread = None
        self.music_worker = None
        self.billed_generation_active = False
        self.build_controls()
        self.build_menu()
        self.build_layout()
        self.apply_style()
        self.reload_characters()
        self._reset_project()
        if self.api_key:
            self.load_models()

    def build_menu(self):
        """Add project file commands and model refresh to the menu bar."""
        file_menu = self.menuBar().addMenu("&File")
        self.new_action = QAction("&New Project", self)
        self.open_action = QAction("&Open Project…", self)
        self.save_action = QAction("&Save Project", self)
        self.new_action.setShortcuts(QKeySequence.StandardKey.New)
        self.open_action.setShortcuts(QKeySequence.StandardKey.Open)
        self.save_action.setShortcuts(QKeySequence.StandardKey.Save)
        self.new_action.triggered.connect(self.new_project)
        self.open_action.triggered.connect(self.load_project_dialog)
        self.save_action.triggered.connect(self.save_project_dialog)
        file_menu.addActions([self.new_action, self.open_action, self.save_action])
        tools_menu = self.menuBar().addMenu("&Tools")
        self.refresh_models_action = QAction("&Refresh Models", self)
        self.refresh_models_action.triggered.connect(self.load_models)
        tools_menu.addAction(self.refresh_models_action)

    def build_controls(self):
        """Create the project editor widgets and connect their controls."""
        self.project_name_edit = QLineEdit()
        self.project_name_edit.setPlaceholderText("Enter project name")
        self.project_name_edit.textChanged.connect(self.clear_scene_file_status)
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.textChanged.connect(self.clear_scene_file_status)
        output_button = QPushButton("Browse...")
        output_button.clicked.connect(self.choose_output_dir)
        self.output_row = QHBoxLayout()
        self.output_row.addWidget(self.output_dir_edit, 1)
        self.output_row.addWidget(output_button)
        self.audio_edit = QLineEdit()
        audio_button = QPushButton("Choose MP3...")
        audio_button.clicked.connect(self.choose_audio)
        self.audio_row = QHBoxLayout()
        self.audio_row.addWidget(self.audio_edit, 1)
        self.audio_row.addWidget(audio_button)
        self.audio_info = QLabel()
        self.remove_audio_checkbox = QCheckBox("Remove generated clip audio; use MP3 as the stereo soundtrack")
        self.model_combo = QComboBox()
        self.model_combo.addItem(DEFAULT_PROJECT_MODEL, None)
        self.style_edit = QTextEdit()
        self.style_edit.setPlaceholderText("Cinematography, visual language, palette, period, lens, lighting, pacing...")
        self.style_edit.setMaximumHeight(130)

        self.scene_list = QListWidget()
        self.scene_list.currentRowChanged.connect(self.scene_changed)
        add_scene_button = QPushButton("Add Scene")
        add_scene_button.clicked.connect(lambda: self.add_scene(self.scene_duration_choices()[-1]))
        remove_scene_button = QPushButton("Remove Scene")
        remove_scene_button.clicked.connect(self.remove_scene)
        rebuild_button = QPushButton("Rebuild from Audio")
        rebuild_button.clicked.connect(self.rebuild_from_audio)
        self.scene_buttons = QHBoxLayout()
        self.scene_buttons.addWidget(add_scene_button)
        self.scene_buttons.addWidget(remove_scene_button)
        self.scene_buttons.addWidget(rebuild_button)

        self.duration_combo = QComboBox()
        self.duration_combo.currentIndexChanged.connect(self.scene_editor_changed)
        self.scene_prompt_edit = QTextEdit()
        self.scene_prompt_edit.setPlaceholderText("Describe this cut-scene's action, camera movement, composition, and end state...")
        self.scene_prompt_edit.textChanged.connect(self.scene_editor_changed)
        self.scene_characters = QListWidget()
        self.scene_characters.itemChanged.connect(self.scene_editor_changed)

        self.character_list = QListWidget()
        self.character_list.itemDoubleClicked.connect(lambda _item: self.edit_character())
        new_character = QPushButton("New")
        new_character.clicked.connect(self.new_character)
        edit_character = QPushButton("Inspect / Edit")
        edit_character.clicked.connect(self.edit_character)
        delete_character = QPushButton("Delete")
        delete_character.clicked.connect(self.delete_character)
        self.character_buttons = QHBoxLayout()
        self.character_buttons.addWidget(new_character)
        self.character_buttons.addWidget(edit_character)
        self.character_buttons.addWidget(delete_character)

        self.log = QTextBrowser()
        self.progress = QProgressBar()
        self.new_button = QPushButton("New Project")
        self.new_button.clicked.connect(self.new_project)
        self.estimate_button = QPushButton("Estimate Cost")
        self.estimate_button.clicked.connect(self.estimate_cost)
        self.generate_button = QPushButton("Start Generation")
        self.generate_button.clicked.connect(self.generate)
        self.cancel_button = QPushButton("Cancel Generation")
        self.cancel_button.clicked.connect(self.cancel_generation)
        self.cancel_button.setEnabled(False)

        self.starting_image_edit = QLineEdit()
        self.starting_image_edit.setPlaceholderText("Leave blank to generate from the first scene")
        self.starting_image_edit.setToolTip("Generating an opening image uses a separate Venice image request.")
        starting_image_button = QPushButton("Browse...")
        starting_image_button.clicked.connect(self.choose_starting_image)
        self.starting_image_row = QHBoxLayout()
        self.starting_image_row.addWidget(self.starting_image_edit, 1)
        self.starting_image_row.addWidget(starting_image_button)

        self.title_image_edit = QLineEdit()
        title_button = QPushButton("Browse...")
        title_button.clicked.connect(self.choose_title_image)
        self.title_image_row = QHBoxLayout()
        self.title_image_row.addWidget(self.title_image_edit, 1)
        self.title_image_row.addWidget(title_button)
        self.title_duration_spin = QSpinBox()
        self.title_duration_spin.setRange(5, 10)
        self.title_duration_spin.setSuffix(" seconds")

        self.lyrics_edit = QTextEdit()
        self.lyrics_edit.setPlaceholderText(
            "Enter the actual sung lyrics, with one desired subtitle phrase per line."
        )
        self.srt_edit = QTextEdit()
        self.srt_edit.setPlaceholderText("Generated or imported SRT can be reviewed and edited here.")
        self.vocal_edit = QLineEdit()
        self.vocal_edit.setReadOnly(True)
        self.srt_path_edit = QLineEdit()
        self.srt_path_edit.setReadOnly(True)
        self.whisper_model_combo = QComboBox()
        for model_name in ("tiny", "base", "small", "medium", "large-v3"):
            self.whisper_model_combo.addItem(model_name)
        self.import_lyrics_button = QPushButton("Import Lyrics...")
        self.import_lyrics_button.clicked.connect(self.import_lyrics)
        self.import_srt_button = QPushButton("Import SRT...")
        self.import_srt_button.clicked.connect(self.import_srt)
        self.extract_vocals_button = QPushButton("Extract Vocals")
        self.extract_vocals_button.clicked.connect(lambda: self.start_music_preparation("vocals"))
        self.prepare_srt_button = QPushButton("Transcribe / Align SRT")
        self.prepare_srt_button.clicked.connect(lambda: self.start_music_preparation("subtitles"))
        self.export_srt_button = QPushButton("Export Edited SRT")
        self.export_srt_button.clicked.connect(self.export_srt)

        self.subtitle_font_combo = QFontComboBox()
        self.subtitle_size_spin = QSpinBox()
        self.subtitle_size_spin.setRange(8, 144)
        self.burn_subtitles_checkbox = QCheckBox("Burn approved subtitles into a captioned final MP4")
        self.preview_button = QPushButton("Preview Selected Scene")
        self.preview_button.clicked.connect(self.preview_selected_scene)
        self.preview_video = QVideoWidget()
        self.preview_video.setMinimumHeight(220)
        self.preview_audio = QAudioOutput(self)
        self.preview_player = QMediaPlayer(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoOutput(self.preview_video)

    def build_layout(self):
        """Arrange the editor tabs and buttons that apply across the window."""
        self.tabs = QTabWidget()

        self.project_tab = QWidget()
        project_form = self.project_form = QFormLayout()
        project_form.addRow("Project name", self.project_name_edit)
        project_form.addRow("Project directory", self.output_row)
        project_form.addRow("Soundtrack", self.audio_row)
        project_form.addRow("Audio duration", self.audio_info)
        project_form.addRow("", self.remove_audio_checkbox)
        project_form.addRow("Video model", self.model_combo)
        project_form.addRow("Starting image (optional)", self.starting_image_row)
        project_form.setRowVisible(self.starting_image_row, False)
        self.model_combo.currentIndexChanged.connect(self.model_changed)
        self.starting_image_edit.textChanged.connect(self.clear_image_scene_status)
        self.style_edit.textChanged.connect(self.clear_image_scene_status)
        project_layout = QVBoxLayout(self.project_tab)
        project_layout.addLayout(project_form)
        project_layout.addWidget(QLabel("Overall video style (prepended to every scene prompt)"))
        project_layout.addWidget(self.style_edit)
        project_layout.addStretch(1)
        self.tabs.addTab(self.project_tab, "Project")

        scenes_tab = QWidget()
        scene_left = QWidget()
        scene_left_layout = QVBoxLayout(scene_left)
        scene_left_layout.addWidget(QLabel("Scene queue"))
        scene_left_layout.addWidget(self.scene_list, 1)
        scene_left_layout.addLayout(self.scene_buttons)
        scene_left_layout.addWidget(self.preview_button)
        scene_left_layout.addWidget(self.preview_video, 1)
        scene_right = QWidget()
        scene_right_layout = QVBoxLayout(scene_right)
        scene_right_layout.addWidget(QLabel("Selected scene duration"))
        scene_right_layout.addWidget(self.duration_combo)
        scene_right_layout.addWidget(QLabel("Scene prompt"))
        scene_right_layout.addWidget(self.scene_prompt_edit, 2)
        scene_right_layout.addWidget(QLabel("Characters in this scene"))
        scene_right_layout.addWidget(self.scene_characters, 1)
        scenes_splitter = QSplitter(Qt.Horizontal)
        scenes_splitter.addWidget(scene_left)
        scenes_splitter.addWidget(scene_right)
        scenes_splitter.setStretchFactor(1, 2)

        character_widget = QWidget()
        character_layout = QVBoxLayout(character_widget)
        character_layout.addWidget(QLabel(f"Character library — {CHARACTERS_PATH}"))
        character_layout.addWidget(self.character_list, 1)
        character_layout.addLayout(self.character_buttons)

        content_splitter = QSplitter(Qt.Horizontal)
        content_splitter.addWidget(scenes_splitter)
        content_splitter.addWidget(character_widget)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 1)
        scenes_layout = QVBoxLayout(scenes_tab)
        scenes_layout.addWidget(content_splitter)
        self.tabs.addTab(scenes_tab, "Scenes & Characters")

        music_tab = QWidget()
        music_layout = QVBoxLayout(music_tab)
        music_actions = QHBoxLayout()
        music_actions.addWidget(self.import_lyrics_button)
        music_actions.addWidget(self.extract_vocals_button)
        music_actions.addWidget(self.prepare_srt_button)
        music_actions.addWidget(self.import_srt_button)
        music_actions.addWidget(self.export_srt_button)
        music_actions.addStretch(1)
        music_layout.addLayout(music_actions)
        music_form = QFormLayout()
        music_form.addRow("Whisper model", self.whisper_model_combo)
        music_form.addRow("Vocal stem", self.vocal_edit)
        music_form.addRow("SRT file", self.srt_path_edit)
        music_layout.addLayout(music_form)
        lyric_splitter = QSplitter(Qt.Horizontal)
        lyrics_widget = QWidget()
        lyrics_layout = QVBoxLayout(lyrics_widget)
        lyrics_layout.addWidget(QLabel("Authoritative lyrics (one cue per line)"))
        lyrics_layout.addWidget(self.lyrics_edit)
        srt_widget = QWidget()
        srt_layout = QVBoxLayout(srt_widget)
        srt_layout.addWidget(QLabel("Editable SRT"))
        srt_layout.addWidget(self.srt_edit)
        lyric_splitter.addWidget(lyrics_widget)
        lyric_splitter.addWidget(srt_widget)
        music_layout.addWidget(lyric_splitter, 1)
        self.tabs.addTab(music_tab, "Music & Subtitles")

        render_tab = QWidget()
        render_layout = QVBoxLayout(render_tab)
        render_form = QFormLayout()
        render_form.addRow("Still title image (optional)", self.title_image_row)
        render_form.addRow("Title duration", self.title_duration_spin)
        render_form.addRow("Subtitle font", self.subtitle_font_combo)
        render_form.addRow("Subtitle size", self.subtitle_size_spin)
        render_form.addRow("", self.burn_subtitles_checkbox)
        render_layout.addLayout(render_form)
        render_layout.addWidget(
            QLabel(
                "The title card is prepended before the song. The original soundtrack is delayed by the title duration, "
                "and generated SRT timing includes that offset."
            )
        )
        render_layout.addStretch(1)
        self.tabs.addTab(render_tab, "Render")

        self.status_tab = QWidget()
        status_layout = QVBoxLayout(self.status_tab)
        status_layout.addWidget(QLabel("Status log"))
        status_layout.addWidget(self.log, 1)
        status_layout.addWidget(self.progress)
        self.tabs.addTab(self.status_tab, "Status")

        actions = QHBoxLayout()
        actions.addWidget(self.new_button)
        actions.addStretch(1)
        actions.addWidget(self.estimate_button)
        actions.addWidget(self.generate_button)
        actions.addWidget(self.cancel_button)
        layout = QVBoxLayout()
        layout.addWidget(self.tabs, 1)
        layout.addLayout(actions)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

    def apply_style(self):
        """Apply the editor's dark palette to its controls and menus."""
        self.setStyleSheet(
            """
            QMainWindow, QWidget { background: #202124; color: #f1f3f4; font-size: 14px; }
            QMenu { border: 1px solid #4b4f58; }
            QMenuBar::item:selected, QMenu::item:selected { background: #4b4f58; }
            QMenu::item:disabled { color: #8b9098; }
            QLineEdit, QComboBox, QTextEdit, QTextBrowser, QListWidget {
                background: #2f3136; border: 1px solid #4b4f58; border-radius: 4px;
                color: #f1f3f4; padding: 6px; selection-background-color: #2f80ed;
            }
            QPushButton { background: #3c4043; border: 1px solid #5f6368; border-radius: 4px; padding: 7px 12px; }
            QPushButton:hover { background: #4b4f58; }
            QPushButton:disabled { color: #8b9098; }
            QProgressBar { background: #2f3136; border: 1px solid #4b4f58; text-align: center; min-height: 21px; }
            QProgressBar::chunk { background: #2f80ed; }
            """
        )

    def ensure_api_key(self):
        if self.api_key:
            return True
        value, accepted = QInputDialog.getText(self, "Venice API Key", "Enter VENICE_API_KEY:", QLineEdit.Password)
        if accepted and value.strip():
            self.api_key = value.strip()
            return True
        return False

    def choose_output_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Choose Output Directory", self.output_dir_edit.text())
        if path:
            self.output_dir_edit.setText(path)

    def choose_audio(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Soundtrack",
            self.audio_edit.text(),
            "Audio (*.mp3 *.wav *.flac *.m4a *.aac)",
        )
        if not path:
            return
        try:
            self.audio_seconds = probe_audio_duration(path)
        except Exception as exc:
            QMessageBox.critical(self, "Could not read audio", str(exc))
            return
        self.audio_edit.setText(path)
        self.audio_info.setText(f"{self.audio_seconds:.2f} seconds")
        self.rebuild_from_audio()

    def project_paths(self, create=False):
        root_text = self.output_dir_edit.text().strip()
        if not root_text:
            raise ValueError("Choose a project directory.")
        paths = ProjectPaths(Path(root_text).expanduser().resolve())
        return paths.create() if create else paths

    def prepare_project_assets(self):
        """Copy selected external resources into the canonical project layout."""
        paths = self.project_paths(create=True)
        audio_text = self.audio_edit.text().strip()
        if audio_text:
            audio = copy_project_asset(audio_text, paths.audio)
            self.audio_edit.setText(str(audio))
        title_text = self.title_image_edit.text().strip()
        if title_text:
            title = copy_project_asset(title_text, paths.images, "title" + Path(title_text).suffix.lower())
            self.title_image_edit.setText(str(title))
        source_text = self.starting_image_edit.text().strip()
        if self.uses_image_model() and source_text:
            source = copy_project_asset(
                source_text, paths.images, "starting-image" + Path(source_text).suffix.lower()
            )
            self.starting_image_edit.setText(str(source))
        lyrics = self.lyrics_edit.toPlainText().strip()
        if lyrics:
            (paths.audio / "lyrics.txt").write_text(lyrics + "\n", encoding="utf-8")
        return paths

    def choose_starting_image(self):
        """Choose the opening frame for an Image-to-video project."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Starting Image",
            self.starting_image_edit.text(),
            "Images (*.png *.jpg *.jpeg *.webp)",
        )
        if path:
            self.starting_image_edit.setText(path)

    def choose_title_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Still Title Image",
            self.title_image_edit.text(),
            "Images (*.png *.jpg *.jpeg *.webp)",
        )
        if path:
            self.title_image_edit.setText(path)

    def import_lyrics(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Lyrics", self.output_dir_edit.text(), "Text files (*.txt);;All files (*)"
        )
        if not path:
            return
        try:
            self.lyrics_edit.setPlainText(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "Could not import lyrics", str(exc))

    def import_srt(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import SRT", self.output_dir_edit.text(), "SubRip subtitles (*.srt)"
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
            cues = parse_srt(text)
            validate_cues(cues)
            paths = self.prepare_project_assets()
            destination = paths.output / f"{project_slug(self.project_name_edit.text())}.srt"
            destination.write_text(format_srt(cues), encoding="utf-8")
            self.srt_path_edit.setText(str(destination))
            self.srt_edit.setPlainText(format_srt(cues))
        except Exception as exc:
            QMessageBox.critical(self, "Could not import SRT", str(exc))

    def export_srt(self):
        """Validate the edited subtitles and write them to an SRT file."""
        try:
            cues = parse_srt(self.srt_edit.toPlainText())
            if not cues:
                raise ValueError("There are no subtitle cues to export.")
            maximum = self.audio_seconds + (
                self.title_duration_spin.value() if self.title_image_edit.text().strip() else 0
            )
            validate_cues(cues, maximum or None)
            paths = self.prepare_project_assets()
            default = paths.output / f"{project_slug(self.project_name_edit.text())}.srt"
        except Exception as exc:
            QMessageBox.warning(self, "Cannot export SRT", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export SRT", str(default), "SubRip subtitles (*.srt)")
        if path:
            Path(path).write_text(format_srt(cues), encoding="utf-8")
            self.srt_path_edit.setText(str(Path(path).resolve()))
            self.srt_edit.document().setModified(False)
            self.append_log(f"Exported subtitles: {path}")

    def preview_selected_scene(self):
        row = self.scene_list.currentRow()
        if row < 0 or row >= len(self.scenes):
            QMessageBox.information(self, "No scene selected", "Select a scene to preview.")
            return
        try:
            slug = project_slug(self.project_name_edit.text())
            paths = self.project_paths()
        except Exception as exc:
            QMessageBox.warning(self, "Cannot preview", str(exc))
            return
        scene_number = self.scenes[row].number
        if self.uses_image_model():
            self.scan_existing_scene_clips(log_results=False)
            clip = self.ready_scene_paths.get(scene_number)
        else:
            candidates = [
                paths.scenes / f"{slug}-scene-{scene_number}.mp4",
                paths.root / f"{slug}-scene-{scene_number}.mp4",
            ]
            clip = next((path for path in candidates if path.is_file()), None)
        if clip is None:
            QMessageBox.information(self, "No clip", "This scene does not have an existing video clip.")
            return
        self.preview_player.setSource(QUrl.fromLocalFile(str(clip)))
        self.preview_player.play()

    def start_music_preparation(self, mode):
        if self.music_thread is not None or self.thread is not None:
            return
        try:
            paths = self.prepare_project_assets()
            slug = project_slug(self.project_name_edit.text())
            audio_path = Path(self.audio_edit.text())
            if not audio_path.is_file():
                raise FileNotFoundError("Choose a valid soundtrack first.")
            vocal_path = self.vocal_edit.text().strip()
            srt_path = paths.output / f"{slug}.srt"
        except Exception as exc:
            QMessageBox.warning(self, "Cannot prepare music", str(exc))
            return
        self.music_thread = QThread(self)
        self.music_worker = MusicPreparationWorker(
            mode,
            audio_path,
            vocal_path,
            paths.audio,
            paths.temporary,
            srt_path,
            self.lyrics_edit.toPlainText(),
            self.whisper_model_combo.currentText(),
            self.title_duration_spin.value() if self.title_image_edit.text().strip() else 0,
        )
        self.music_worker.moveToThread(self.music_thread)
        self.music_thread.started.connect(self.music_worker.run)
        self.music_worker.progress.connect(self.append_log)
        self.music_worker.finished.connect(self.music_preparation_finished)
        self.music_worker.failed.connect(self.music_preparation_failed)
        self.music_worker.cancelled.connect(self.music_preparation_cancelled)
        self.music_worker.finished.connect(self.music_thread.quit)
        self.music_worker.failed.connect(self.music_thread.quit)
        self.music_worker.cancelled.connect(self.music_thread.quit)
        self.music_thread.finished.connect(self.clear_music_worker)
        self.set_generating(True)
        self.append_log("Starting vocal preparation..." if mode == "vocals" else "Starting subtitle preparation...")
        self.music_thread.start()

    def music_preparation_finished(self, vocal_path, srt_path, transcript):
        self.vocal_edit.setText(vocal_path)
        if transcript and not self.lyrics_edit.toPlainText().strip():
            self.lyrics_edit.setPlainText(transcript)
        if srt_path:
            self.srt_path_edit.setText(srt_path)
            self.srt_edit.setPlainText(Path(srt_path).read_text(encoding="utf-8"))
            self.append_log(f"Created subtitles: {srt_path}")
        else:
            self.append_log(f"Created vocal stem: {vocal_path}")

    def music_preparation_failed(self, message):
        self.append_log("FAILED: " + message)
        QMessageBox.critical(self, "Music preparation failed", message)

    def music_preparation_cancelled(self, message):
        self.append_log(message)

    def clear_music_worker(self):
        if self.music_worker:
            self.music_worker.deleteLater()
        if self.music_thread:
            self.music_thread.deleteLater()
        self.music_worker = None
        self.music_thread = None
        self.set_generating(False)

    def add_scene(self, duration, prompt="", character_names=None):
        self.commit_scene_editor()
        self.scenes.append(Scene(len(self.scenes) + 1, duration, prompt, list(character_names or [])))
        self.refresh_scene_list()
        self.scene_list.setCurrentRow(len(self.scenes) - 1)

    def remove_scene(self):
        row = self.scene_list.currentRow()
        if row < 0 or len(self.scenes) <= 1:
            return
        self.scenes.pop(row)
        self.ready_scene_paths.clear()
        for index, scene in enumerate(self.scenes, 1):
            scene.number = index
        self.current_scene_index = -1
        self.refresh_scene_list()
        self.scene_list.setCurrentRow(min(row, len(self.scenes) - 1))

    def rebuild_from_audio(self):
        """Rebuild the scene queue using the soundtrack and current model lengths."""
        path = self.audio_edit.text().strip()
        if not path:
            QMessageBox.information(self, "No audio", "Choose an MP3 soundtrack first.")
            return
        try:
            self.audio_seconds = probe_audio_duration(path)
            durations = plan_scene_durations(self.audio_seconds, self.scene_duration_choices())
        except Exception as exc:
            QMessageBox.critical(self, "Could not plan scenes", str(exc))
            return
        self.commit_scene_editor()
        old = self.scenes
        self.scenes = []
        self.ready_scene_paths.clear()
        for index, duration in enumerate(durations, 1):
            previous = old[index - 1] if index <= len(old) else None
            self.scenes.append(
                Scene(index, duration, previous.prompt if previous else "", list(previous.character_names) if previous else [])
            )
        self.audio_info.setText(
            f"{self.audio_seconds:.2f} seconds → " + ", ".join(f"{value}s" for value in durations)
        )
        self.current_scene_index = -1
        self.refresh_scene_list()
        self.scene_list.setCurrentRow(0)

    def refresh_scene_list(self):
        self.scene_list.blockSignals(True)
        self.scene_list.clear()
        for scene in self.scenes:
            if scene.number in self.ready_scene_paths:
                marker = "✓"
            else:
                marker = "•" if scene.prompt.strip() else "○"
            self.scene_list.addItem(f"{marker} Scene {scene.number} — {scene.duration_seconds}s")
        self.scene_list.blockSignals(False)

    def clear_scene_file_status(self, *_args):
        """Clear clip checkmarks when their project path may have changed."""
        if not self.ready_scene_paths:
            return
        self.ready_scene_paths.clear()
        if hasattr(self, "scene_list"):
            self.refresh_scene_list_preserving_row()

    def clear_image_scene_status(self, *_args):
        """Clear image scene checkmarks when a render input is edited."""
        if self.uses_image_model():
            self.clear_scene_file_status()

    def cached_project_opening_image(self, aspect_ratio):
        """Find the generated first frame for the current editor settings."""
        if not self.scenes or not self.output_dir_edit.text().strip():
            return None
        try:
            slug = project_slug(self.project_name_edit.text())
        except ValueError:
            return None
        path, _payload = opening_image_request(
            self.project_paths(), slug, self.scenes[0], self.characters,
            self.style_edit.toPlainText().strip(), aspect_ratio,
        )
        return cached_opening_image(path)

    def scan_existing_scene_clips(self, log_results=True):
        """Inventory reusable scene files for the current project."""
        self.commit_scene_editor()
        reusable = {}
        missing = []
        invalid = []
        try:
            slug = project_slug(self.project_name_edit.text())
        except ValueError:
            self.clear_scene_file_status()
            return list(self.scenes)
        output_text = self.output_dir_edit.text().strip()
        if not output_text:
            self.clear_scene_file_status()
            return list(self.scenes)
        paths = self.project_paths()
        image_clips = None
        previous_clip = None
        if self.model_combo.currentData() is None and self.starting_image_edit.text().strip():
            self.clear_scene_file_status()
            return list(self.scenes)
        if self.uses_image_model():
            option, _kind = self.model_combo.currentData()
            resolution, aspect_ratio = project_model_framing(option)
            starting_image = self.starting_image_edit.text().strip()
            try:
                if starting_image:
                    source_data_url = starting_image_data_url(starting_image)
                else:
                    source_data_url = self.cached_project_opening_image(aspect_ratio)
            except (OSError, ValueError):
                source_data_url = None
            if not source_data_url:
                self.clear_scene_file_status()
                return list(self.scenes)
            image_clips = ImageSceneClips(
                paths, slug, source_data_url, option.model_id, resolution, aspect_ratio
            )
            overall_style = self.style_edit.toPlainText().strip()
        for scene in self.scenes:
            if image_clips:
                prompt = project_scene_prompt(overall_style, scene, self.characters, option.model_id, "image")
                path = image_clips.path_for(scene, prompt, previous_clip)
            else:
                candidates = [
                    paths.scenes / f"{slug}-scene-{scene.number}.mp4",
                    paths.root / f"{slug}-scene-{scene.number}.mp4",
                ]
                path = next((item for item in candidates if item.is_file()), candidates[0])
            if not path.is_file():
                missing.append(scene)
                if image_clips:
                    break
                continue
            try:
                duration = probe_video_duration(path)
                if not scene_duration_matches(duration, scene.duration_seconds):
                    raise ValueError(
                        f"duration is {duration:.2f}s; expected {scene.duration_seconds}s"
                    )
            except Exception as exc:
                invalid.append((scene, path, exc))
                if image_clips:
                    break
            else:
                reusable[scene.number] = path
                previous_clip = path
        self.ready_scene_paths = reusable
        self.refresh_scene_list_preserving_row()
        pending = [scene for scene in self.scenes if scene.number not in reusable]
        if log_results:
            detail = f"{len(missing)} missing, {len(invalid)} invalid"
            if image_clips:
                detail = "reusing the contiguous Image-to-video sequence"
            self.append_log(f"Scene file scan: {len(reusable)} reusable, {len(pending)} need generation ({detail}).")
            for scene, path, exc in invalid:
                self.append_log(f"Scene {scene.number} is not reusable ({path.name}): {exc}")
        return pending

    def scene_changed(self, row):
        """Show the selected scene and its duration choices."""
        self.commit_scene_editor()
        self.current_scene_index = row
        enabled = 0 <= row < len(self.scenes)
        self.duration_combo.setEnabled(enabled)
        self.scene_prompt_edit.setEnabled(enabled)
        self.scene_characters.setEnabled(enabled)
        if not enabled:
            return
        scene = self.scenes[row]
        self.set_scene_duration_choices(scene.duration_seconds)
        self.scene_prompt_edit.blockSignals(True)
        self.scene_prompt_edit.setPlainText(scene.prompt)
        self.scene_prompt_edit.blockSignals(False)
        self.populate_scene_characters(scene.character_names)

    def scene_editor_changed(self, *_args):
        self.commit_scene_editor()
        self.refresh_scene_list_preserving_row()

    def commit_scene_editor(self):
        """Save scene controls and invalidate affected clip checkmarks."""
        row = self.current_scene_index
        if row < 0 or row >= len(self.scenes):
            return
        scene = self.scenes[row]
        duration = self.duration_combo.currentData() or scene.duration_seconds
        prompt = self.scene_prompt_edit.toPlainText().strip()
        characters = [
            self.scene_characters.item(index).text()
            for index in range(self.scene_characters.count())
            if self.scene_characters.item(index).checkState() == Qt.Checked
        ]
        if self.uses_image_model() and (duration, prompt, characters) != (
            scene.duration_seconds, scene.prompt, scene.character_names
        ):
            for affected in self.scenes[row:]:
                self.ready_scene_paths.pop(affected.number, None)
        elif duration != scene.duration_seconds:
            self.ready_scene_paths.pop(scene.number, None)
        scene.duration_seconds = duration
        scene.prompt = prompt
        scene.character_names = characters

    def refresh_scene_list_preserving_row(self):
        row = self.current_scene_index
        self.refresh_scene_list()
        if row >= 0:
            self.scene_list.blockSignals(True)
            self.scene_list.setCurrentRow(row)
            self.scene_list.blockSignals(False)

    def populate_scene_characters(self, selected):
        self.scene_characters.blockSignals(True)
        self.scene_characters.clear()
        for character in self.characters:
            item = QListWidgetItem(character.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if character.name in selected else Qt.Unchecked)
            self.scene_characters.addItem(item)
        self.scene_characters.blockSignals(False)

    def reload_characters(self):
        """Refresh the character library and any affected image scene status."""
        try:
            self.characters = load_characters()
        except Exception as exc:
            QMessageBox.critical(self, "Character library error", str(exc))
            self.characters = []
        self.character_list.clear()
        for character in self.characters:
            suffix = f" — {Path(character.image_path).name}" if character.image_path else ""
            self.character_list.addItem(character.name + suffix)
        selected = self.scenes[self.current_scene_index].character_names if 0 <= self.current_scene_index < len(self.scenes) else []
        self.populate_scene_characters(selected)
        self.clear_image_scene_status()

    def new_character(self):
        dialog = CharacterDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        character = dialog.character()
        if any(item.name.casefold() == character.name.casefold() for item in self.characters):
            QMessageBox.warning(self, "Duplicate character", "A character with that name already exists.")
            return
        self.characters.append(character)
        save_characters(self.characters)
        self.reload_characters()

    def edit_character(self):
        row = self.character_list.currentRow()
        if row < 0:
            return
        old_name = self.characters[row].name
        dialog = CharacterDialog(self, self.characters[row])
        if dialog.exec() != QDialog.Accepted:
            return
        updated = dialog.character()
        if any(index != row and item.name.casefold() == updated.name.casefold() for index, item in enumerate(self.characters)):
            QMessageBox.warning(self, "Duplicate character", "A character with that name already exists.")
            return
        self.characters[row] = updated
        for scene in self.scenes:
            scene.character_names = [updated.name if name == old_name else name for name in scene.character_names]
        save_characters(self.characters)
        self.reload_characters()

    def delete_character(self):
        row = self.character_list.currentRow()
        if row < 0:
            return
        character = self.characters[row]
        if QMessageBox.question(self, "Delete character", f"Delete '{character.name}' from the library?") != QMessageBox.Yes:
            return
        self.characters.pop(row)
        for scene in self.scenes:
            scene.character_names = [name for name in scene.character_names if name != character.name]
        save_characters(self.characters)
        self.reload_characters()

    def load_models(self):
        """Start a background refresh of the available Venice models."""
        if self.model_thread is not None or not self.ensure_api_key():
            return
        self.model_thread = QThread(self)
        self.model_worker = ProjectModelsWorker(self.api_key)
        self.model_worker.moveToThread(self.model_thread)
        self.model_thread.started.connect(self.model_worker.run)
        self.model_worker.finished.connect(self.models_loaded)
        self.model_worker.failed.connect(self.models_failed)
        self.model_worker.finished.connect(self.model_thread.quit)
        self.model_worker.failed.connect(self.model_thread.quit)
        self.model_thread.finished.connect(self.clear_model_worker)
        self._update_project_actions()
        self.model_thread.start()

    def uses_image_model(self):
        """Return whether the selected live model takes a starting frame."""
        model_data = self.model_combo.currentData()
        return bool(model_data and model_data[1] == "image")

    def scene_duration_choices(self):
        """Return supported lengths for new scenes and soundtrack planning."""
        model_data = self.model_combo.currentData()
        return supported_scene_durations(*model_data) if model_data else TAIL_DURATIONS

    def set_scene_duration_choices(self, selected_duration):
        """Refresh the duration menu while retaining the scene's saved duration."""
        self.duration_combo.blockSignals(True)
        self.duration_combo.clear()
        durations = self.scene_duration_choices()
        for seconds in reversed(durations):
            self.duration_combo.addItem(f"{seconds} seconds", seconds)
        if selected_duration not in durations:
            self.duration_combo.addItem(f"{selected_duration} seconds (unsupported)", selected_duration)
        self.duration_combo.setCurrentIndex(self.duration_combo.findData(selected_duration))
        self.duration_combo.blockSignals(False)

    def model_changed(self, *_args):
        """Show the starting-image picker and update duration choices."""
        self.project_form.setRowVisible(self.starting_image_row, self.uses_image_model())
        if 0 <= self.current_scene_index < len(self.scenes):
            self.set_scene_duration_choices(self.scenes[self.current_scene_index].duration_seconds)
        if self.thread is None:
            self.clear_scene_file_status()

    def current_model_id(self):
        """Return the live model ID or the saved ID awaiting refresh."""
        model_data = self.model_combo.currentData()
        return model_data[0].model_id if model_data else self.model_combo.currentText()

    def select_project_model(self, model_id):
        """Restore a saved model, retaining its ID until the catalog loads it."""
        for index in range(self.model_combo.count()):
            model_data = self.model_combo.itemData(index)
            if model_data and model_data[0].model_id == model_id:
                self.model_combo.setCurrentIndex(index)
                return
        if self.model_combo.findText(model_id) < 0:
            self.model_combo.addItem(model_id, None)
        self.model_combo.setCurrentIndex(self.model_combo.findText(model_id))

    def models_loaded(self, options, message):
        """Install refreshed model options and keep the saved selection."""
        wanted_model = self.current_model_id()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for option, kind in options:
            self.model_combo.addItem(f"{option.label} [{MODEL_KIND_LABELS[kind]}]", (option, kind))
        if wanted_model and (wanted_model != DEFAULT_PROJECT_MODEL or self.current_project_file):
            self.select_project_model(wanted_model)
        self.model_combo.blockSignals(False)
        self.model_changed()
        if self.current_project_file is None and wanted_model == self.saved_project_data["video_model"]:
            self.saved_project_data["video_model"] = self.current_model_id()
        self.append_log(message)
        if self.current_project_file and self.thread is None and self.music_thread is None:
            self.scan_existing_scene_clips()

    def models_failed(self, message):
        self.append_log("Model refresh failed: " + message)
        QMessageBox.warning(self, "Could not load models", message)

    def clear_model_worker(self):
        """Release the finished model refresh and reenable its menu action."""
        if self.model_worker:
            self.model_worker.deleteLater()
        if self.model_thread:
            self.model_thread.deleteLater()
        self.model_worker = None
        self.model_thread = None
        self._update_project_actions()

    def new_project(self):
        """Start a blank project after checking for unsaved edits."""
        if self._confirm_replace_project():
            self._reset_project()

    def _reset_project(self):
        """Reset project data and show the same editor used at startup."""
        self.current_project_file = None
        self.current_scene_index = -1
        self.scenes.clear()
        self.ready_scene_paths.clear()
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())

        self.project_name_edit.clear()
        self.output_dir_edit.setText(str(Path.home() / "Videos"))
        self.audio_edit.clear()
        self.audio_seconds = 0.0
        self.audio_info.setText("No audio selected")
        self.remove_audio_checkbox.setChecked(True)
        self.model_combo.setCurrentIndex(0)
        self.starting_image_edit.clear()
        self.style_edit.clear()

        self.lyrics_edit.clear()
        self.srt_edit.clear()
        self.vocal_edit.clear()
        self.srt_path_edit.clear()
        self.whisper_model_combo.setCurrentText("small")
        self.title_image_edit.clear()
        self.title_duration_spin.setValue(5)
        self.burn_subtitles_checkbox.setChecked(False)
        self.subtitle_font_combo.setCurrentFont(self.subtitle_font_combo.font())
        self.subtitle_size_spin.setValue(22)

        self.log.clear()
        self.progress.setRange(0, 100)
        self.progress.resetFormat()
        self.progress.reset()
        self.add_scene(self.scene_duration_choices()[-1])
        self.tabs.setCurrentWidget(self.project_tab)
        self.project_name_edit.setFocus()
        self.saved_project_data = self.project_payload()

    def _confirm_replace_project(self):
        """Give the user a chance to keep unsaved project or subtitle edits."""
        try:
            unchanged = self.project_payload() == self.saved_project_data
        except (OSError, RuntimeError, ValueError):
            unchanged = False
        if unchanged and not self.srt_edit.document().isModified():
            return True
        return QMessageBox.warning(
            self,
            "Unsaved project changes",
            "Discard the changes to the current project?",
            QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Cancel,
        ) == QMessageBox.Discard

    def project_payload(self):
        """Serialize the editable project and its project-relative asset paths."""
        self.commit_scene_editor()
        root = Path(self.output_dir_edit.text()).expanduser().resolve()

        return {
            "version": 2,
            "project_name": self.project_name_edit.text().strip(),
            "output_directory": str(root),
            "audio_path": stored_project_path(self.audio_edit.text(), root),
            "audio_seconds": self.audio_seconds,
            "remove_generated_audio": self.remove_audio_checkbox.isChecked(),
            "video_model": self.current_model_id(),
            "starting_image_path": stored_project_path(self.starting_image_edit.text(), root),
            "overall_style": self.style_edit.toPlainText(),
            "scenes": [asdict(scene) for scene in self.scenes],
            "music_video": {
                "lyrics_text": self.lyrics_edit.toPlainText(),
                "lyrics_path": "audio/lyrics.txt" if self.lyrics_edit.toPlainText().strip() else "",
                "vocals_path": stored_project_path(self.vocal_edit.text(), root),
                "srt_path": stored_project_path(self.srt_path_edit.text(), root),
                "whisper_model": self.whisper_model_combo.currentText(),
                "subtitle_enabled": self.burn_subtitles_checkbox.isChecked(),
                "subtitle_style": {
                    "font_name": self.subtitle_font_combo.currentFont().family(),
                    "font_size": self.subtitle_size_spin.value(),
                },
                "title_image_path": stored_project_path(self.title_image_edit.text(), root),
                "title_duration_seconds": self.title_duration_spin.value(),
            },
        }

    def save_project_dialog(self):
        """Save to the active project file, prompting only for the first save."""
        try:
            slug = project_slug(self.project_name_edit.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid project name", str(exc))
            return
        try:
            project_file = self.current_project_file
            if project_file is None:
                default = self.project_paths().root / f"{slug}.venice-video-project.json"
                selected, _ = QFileDialog.getSaveFileName(
                    self, "Save Video Project", str(default), "Video project (*.json)"
                )
                if not selected:
                    return
                project_file = Path(selected).resolve()
            self.prepare_project_assets()
            payload = self.project_payload()
            save_project(project_file, payload)
        except Exception as exc:
            QMessageBox.warning(self, "Cannot save project", str(exc))
            return
        self.current_project_file = project_file
        self.saved_project_data = payload
        self.append_log(f"Saved project: {project_file}")

    def load_project_dialog(self):
        """Restore a saved project, its assets, and its model selection."""
        path, _ = QFileDialog.getOpenFileName(self, "Open Video Project", self.output_dir_edit.text(), "Video project (*.json)")
        if not path:
            return
        try:
            project_file = Path(path).resolve()
            data = json.loads(project_file.read_text(encoding="utf-8"))
            scenes = [Scene.from_dict(item) for item in data.get("scenes", [])]
            if not scenes:
                raise ValueError("The project contains no scenes.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not load project", str(exc))
            return
        version = int(data.get("version", 1))
        root_value = str(data.get("output_directory", "")).strip()
        root = Path(root_value).expanduser() if root_value else project_file.parent
        if not root.is_absolute():
            root = project_file.parent / root
        root = root.resolve()

        def loaded_path(value):
            return resolve_project_path(value, root, project_file, version)

        if not self._confirm_replace_project():
            return
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        self.current_project_file = project_file
        self.project_name_edit.setText(str(data.get("project_name", "")))
        self.output_dir_edit.setText(str(root))
        self.audio_edit.setText(loaded_path(data.get("audio_path", "")))
        self.starting_image_edit.setText(loaded_path(data.get("starting_image_path", "")))
        self.audio_seconds = float(data.get("audio_seconds", 0))
        self.audio_info.setText(f"{self.audio_seconds:.2f} seconds" if self.audio_seconds else "No audio selected")
        self.remove_audio_checkbox.setChecked(bool(data.get("remove_generated_audio", True)))
        self.style_edit.setPlainText(str(data.get("overall_style", "")))
        music = data.get("music_video", {}) if isinstance(data.get("music_video", {}), dict) else {}
        self.lyrics_edit.setPlainText(str(music.get("lyrics_text", "")))
        self.vocal_edit.setText(loaded_path(music.get("vocals_path", "")))
        srt_path = loaded_path(music.get("srt_path", ""))
        self.srt_path_edit.setText(srt_path)
        self.srt_edit.clear()
        if srt_path and Path(srt_path).is_file():
            try:
                self.srt_edit.setPlainText(Path(srt_path).read_text(encoding="utf-8-sig"))
            except OSError as exc:
                self.append_log(f"Could not read saved SRT: {exc}")
        self.title_image_edit.setText(loaded_path(music.get("title_image_path", "")))
        self.title_duration_spin.setValue(int(music.get("title_duration_seconds", 5)))
        whisper = str(music.get("whisper_model", "small"))
        if self.whisper_model_combo.findText(whisper) >= 0:
            self.whisper_model_combo.setCurrentText(whisper)
        self.burn_subtitles_checkbox.setChecked(bool(music.get("subtitle_enabled", False)))
        subtitle_style = music.get("subtitle_style", {}) if isinstance(music.get("subtitle_style", {}), dict) else {}
        font_name = str(subtitle_style.get("font_name", "DejaVu Sans"))
        self.subtitle_font_combo.setCurrentFont(self.subtitle_font_combo.currentFont())
        for index in range(self.subtitle_font_combo.count()):
            if self.subtitle_font_combo.itemText(index) == font_name:
                self.subtitle_font_combo.setCurrentIndex(index)
                break
        self.subtitle_size_spin.setValue(int(subtitle_style.get("font_size", 22)))
        self.scenes = scenes
        self.ready_scene_paths.clear()
        for index, scene in enumerate(self.scenes, 1):
            scene.number = index
        self.current_scene_index = -1
        self.refresh_scene_list()
        self.scene_list.setCurrentRow(0)
        wanted_model = str(data.get("video_model", ""))
        if wanted_model:
            self.select_project_model(wanted_model)
        self.saved_project_data = self.project_payload()
        self.append_log(f"Loaded project: {path}")
        self.scan_existing_scene_clips()

    def validate_generation(self):
        """Validate the editor settings before starting the background renderer."""
        self.commit_scene_editor()
        slug = project_slug(self.project_name_edit.text())
        output_text = self.output_dir_edit.text().strip()
        if not output_text:
            raise ValueError("Choose an output directory.")
        audio_path = self.audio_edit.text().strip()
        if audio_path and not Path(audio_path).is_file():
            raise FileNotFoundError(f"The soundtrack does not exist:\n{audio_path}")
        title_path = self.title_image_edit.text().strip()
        if title_path and not Path(title_path).is_file():
            raise FileNotFoundError(f"The title image does not exist:\n{title_path}")
        if self.burn_subtitles_checkbox.isChecked():
            srt_text = self.srt_edit.toPlainText().strip()
            if not srt_text:
                raise ValueError("Create or import subtitles before enabling subtitle burn-in.")
            cues = parse_srt(srt_text)
            media_duration = self.audio_seconds + (self.title_duration_spin.value() if title_path else 0)
            validate_cues(cues, media_duration or None)
        if not self.scenes:
            raise ValueError("Add at least one scene to the queue.")
        model_data = self.model_combo.currentData()
        if not model_data:
            raise ValueError("Refresh and select a current video model.")
        option, kind = model_data
        return slug, audio_path, option, kind

    def quote_configuration(self, scenes=None):
        """Return the live model settings needed for a preflight quote."""
        self.commit_scene_editor()
        target_scenes = list(self.scenes if scenes is None else scenes)
        if not target_scenes:
            raise ValueError("Add at least one scene before estimating cost.")
        model_data = self.model_combo.currentData()
        if not model_data:
            raise ValueError("Refresh and select a current video model.")
        option, _kind = model_data
        unsupported = [
            scene.duration_seconds
            for scene in target_scenes
            if f"{scene.duration_seconds}s" not in option.durations
        ]
        if unsupported:
            raise ValueError(f"The selected model does not support {unsupported[0]}-second scenes.")
        resolution, aspect_ratio = project_model_framing(option)
        return option, resolution, aspect_ratio

    def estimate_cost(self):
        """Quote scenes that need generation, using the opening frame for auto framing."""
        if self.cost_thread is not None or self.thread is not None:
            return
        pending_scenes = self.scan_existing_scene_clips()
        if not pending_scenes:
            message = "Estimated video generation cost: 0.0000 credits"
            self.append_log(message + " (all scene clips are reusable).")
            QMessageBox.information(
                self,
                "Cost estimate",
                message + "\n\nAll scene clips already exist and passed validation.",
            )
            return
        if not self.ensure_api_key():
            return
        try:
            option, resolution, aspect_ratio = self.quote_configuration(pending_scenes)
            source_data_url = None
            opening_image_pending = False
            starting_image = self.starting_image_edit.text().strip()
            if self.uses_image_model():
                if not starting_image:
                    source_data_url = self.cached_project_opening_image(aspect_ratio)
                    opening_image_pending = source_data_url is None
                elif aspect_ratio == "auto":
                    source_data_url = starting_image_data_url(starting_image)
        except Exception as exc:
            QMessageBox.warning(self, "Cannot estimate cost", str(exc))
            return
        durations = [scene.duration_seconds for scene in pending_scenes]
        self.append_log(
            f"Requesting estimate for {len(durations)} scenes needing generation with {option.model_id}: "
            + ", ".join(f"{duration}s" for duration in durations)
        )
        if opening_image_pending:
            self.append_log("The video quote excludes the separate opening-image charge.")
        self.cost_thread = QThread(self)
        self.cost_worker = ProjectCostWorker(
            self.api_key,
            option.model_id,
            durations,
            resolution,
            aspect_ratio,
            source_data_url if aspect_ratio == "auto" else None,
            opening_image_pending,
        )
        self.cost_worker.moveToThread(self.cost_thread)
        self.cost_thread.started.connect(self.cost_worker.run)
        self.cost_worker.finished.connect(self.cost_estimate_finished)
        self.cost_worker.failed.connect(self.cost_estimate_failed)
        self.cost_worker.finished.connect(self.cost_thread.quit)
        self.cost_worker.failed.connect(self.cost_thread.quit)
        self.cost_thread.finished.connect(self.clear_cost_worker)
        self._update_project_actions()
        self.cost_thread.start()

    def cost_estimate_finished(self, total, opening_image_pending):
        """Display the live video quote and any separate opening-image charge."""
        message = f"Estimated video generation cost: {total:.4f} credits"
        self.append_log(message)
        image_note = ""
        if opening_image_pending:
            image_note = "\n\nGenerating the opening image is a separate charge."
        QMessageBox.information(
            self,
            "Cost estimate",
            message
            + "\n\nVenice quotes video in USD; account credits are valued 1:1 with USD. "
            "This is a live estimate, so the amount charged may differ."
            + image_note,
        )

    def cost_estimate_failed(self, message):
        self.append_log("Cost estimate unavailable: " + message)
        QMessageBox.warning(self, "Cost estimate unavailable", message)

    def clear_cost_worker(self):
        """Release the finished quote and update the available commands."""
        if self.cost_worker:
            self.cost_worker.deleteLater()
        if self.cost_thread:
            self.cost_thread.deleteLater()
        self.cost_worker = None
        self.cost_thread = None
        self._update_project_actions()

    def generate(self):
        """Start the project renderer using the validated scene plan."""
        if self.thread is not None or self.cost_thread is not None or not self.ensure_api_key():
            return
        try:
            paths = self.prepare_project_assets()
            slug, audio_path, option, kind = self.validate_generation()
            srt_path = ""
            if self.srt_edit.toPlainText().strip():
                cues = parse_srt(self.srt_edit.toPlainText())
                srt_file = paths.output / f"{slug}.srt"
                srt_file.write_text(format_srt(cues), encoding="utf-8")
                self.srt_path_edit.setText(str(srt_file))
                self.srt_edit.document().setModified(False)
                srt_path = str(srt_file)
        except Exception as exc:
            QMessageBox.warning(self, "Cannot start generation", str(exc))
            return
        paths.create()
        final_output = paths.output / f"{slug}.mp4"
        if final_output.exists():
            accepted = QMessageBox.question(
                self,
                "Replace existing final video?",
                "Generation will replace the final project video:\n\n"
                + final_output.name
                + "\n\nExisting valid scene clips will be reused.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) == QMessageBox.Yes
            if not accepted:
                return
        project_file = self.current_project_file or paths.root / f"{slug}.venice-video-project.json"
        project_data = self.project_payload()
        resolution, aspect_ratio = project_model_framing(option)
        self.log.clear()
        self.progress.setRange(0, len(self.scenes))
        self.progress.setValue(0)
        self.progress.setFormat("%v of %m scenes")
        self.ready_scene_paths.clear()
        self.refresh_scene_list_preserving_row()
        self.thread = QThread(self)
        self.set_generating(True)
        self.append_log(f"Model: {option.model_id} ({kind})")
        self.append_log(f"Plan: {len(self.scenes)} scenes, " + ", ".join(f"{scene.duration_seconds}s" for scene in self.scenes))
        self.append_log("Final audio: " + ("MP3 replaces generated audio (stereo)" if self.remove_audio_checkbox.isChecked() else "MP3 mixed with generated audio (stereo)"))
        self.worker = ProjectGenerationWorker(
            self.api_key,
            list(self.scenes),
            list(self.characters),
            self.style_edit.toPlainText().strip(),
            paths,
            slug,
            audio_path,
            self.remove_audio_checkbox.isChecked(),
            option,
            kind,
            resolution,
            aspect_ratio,
            self.title_image_edit.text().strip(),
            self.title_duration_spin.value(),
            srt_path,
            self.burn_subtitles_checkbox.isChecked(),
            self.subtitle_font_combo.currentFont().family(),
            self.subtitle_size_spin.value(),
            starting_image=self.starting_image_edit.text().strip(),
            project_file=project_file,
            project_data=project_data,
        )
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.update_progress)
        self.worker.scene_ready.connect(self.scene_clip_ready)
        self.worker.project_saved.connect(self.generation_project_saved)
        self.worker.billing_state.connect(self.set_billing_state)
        self.worker.seedance_consent_required.connect(self.handle_consent)
        self.worker.finished.connect(self.generation_finished)
        self.worker.failed.connect(self.generation_failed)
        self.worker.cancelled.connect(self.generation_cancelled)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.worker.cancelled.connect(self.thread.quit)
        self.thread.finished.connect(self.clear_worker)
        self.thread.start()

    def handle_consent(self, scene_number, message, terms_url, privacy_url):
        detail = message
        if terms_url:
            detail += f"\n\nTerms: {terms_url}"
        if privacy_url:
            detail += f"\nPrivacy: {privacy_url}"
        accepted = QMessageBox.question(
            self,
            f"Consent required for scene {scene_number}",
            detail + "\n\nDo you consent and want to continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) == QMessageBox.Yes
        if self.worker:
            self.worker.set_seedance_consent_response(accepted)

    @Slot(int, str)
    def update_progress(self, value, message):
        """Display the latest render message and keep scene progress monotonic."""
        self.progress.setValue(max(self.progress.value(), value))
        self.append_log(message)

    @Slot(int, str, bool, float)
    def scene_clip_ready(self, scene_number, path, reused, duration):
        """Record a validated scene clip on the main GUI thread."""
        self.ready_scene_paths[scene_number] = Path(path)
        self.progress.setValue(max(self.progress.value(), len(self.ready_scene_paths)))
        item = self.scene_list.item(scene_number - 1)
        if item is not None:
            seconds = self.scenes[scene_number - 1].duration_seconds
            item.setText(f"✓ Scene {scene_number} — {seconds}s")
        action = "Reused" if reused else "Generated"
        self.append_log(f"{action}: {path} ({duration:.2f}s)")

    @Slot(str)
    def generation_project_saved(self, path):
        """Keep the render's autosave file as the active project document."""
        self.current_project_file = Path(path)
        self.saved_project_data = self.worker.project_data
        self.append_log(f"Saved project: {path}")

    def generation_finished(self, path):
        self.progress.setValue(len(self.scenes))
        self.append_log(f"Complete: {path}")
        QMessageBox.information(self, "Video complete", f"Saved final video:\n{path}")

    def generation_failed(self, message):
        self.append_log("FAILED: " + message)
        QMessageBox.critical(self, "Generation failed", message)

    def generation_cancelled(self, message):
        self.append_log(message or "Generation cancelled.")

    def set_billing_state(self, active):
        self.billed_generation_active = bool(active)

    def cancel_generation(self):
        """Request cancellation, confirming if a billable request is active."""
        worker = self.worker or self.music_worker
        if worker is None:
            return
        if self.billed_generation_active:
            accepted = QMessageBox.warning(
                self,
                "Cancel billed generation?",
                "A Venice request is already in progress and may still be billed. "
                "Cancelling stops the project before it starts another request.\n\nCancel anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) == QMessageBox.Yes
            if not accepted:
                return
        self.cancel_button.setEnabled(False)
        self.append_log("Cancellation requested; stopping active work and cleaning temporary files...")
        worker.cancel()

    def clear_worker(self):
        if self.worker:
            self.worker.deleteLater()
        if self.thread:
            self.thread.deleteLater()
        self.worker = None
        self.thread = None
        self.billed_generation_active = False
        self.set_generating(False)

    def set_generating(self, generating):
        """Keep the Status tab interactive while locking project edits."""
        if generating:
            self.preview_player.stop()
            self.tabs.setCurrentWidget(self.status_tab)
        for index in range(self.tabs.count()):
            if self.tabs.widget(index) is not self.status_tab:
                self.tabs.setTabEnabled(index, not generating)
        self._update_project_actions()

    def _update_project_actions(self):
        """Keep the button and menu states aligned with background work."""
        generating = self.thread is not None or self.music_thread is not None
        busy = generating or self.cost_thread is not None
        self.new_button.setDisabled(busy)
        self.new_action.setDisabled(busy)
        self.open_action.setDisabled(busy)
        self.save_action.setDisabled(generating)
        self.refresh_models_action.setDisabled(generating or self.model_thread is not None)
        self.generate_button.setDisabled(busy)
        self.estimate_button.setDisabled(busy)
        self.cancel_button.setEnabled(generating)

    def append_log(self, message):
        self.log.append(str(message).replace("\n", "<br>"))

    def closeEvent(self, event):
        if self.thread is not None and self.thread.isRunning():
            QMessageBox.information(self, "Generation active", "Wait for the active generation to finish before closing.")
            event.ignore()
            return
        if self.model_thread is not None and self.model_thread.isRunning():
            QMessageBox.information(self, "Models loading", "Wait for model loading to finish before closing.")
            event.ignore()
            return
        if self.cost_thread is not None and self.cost_thread.isRunning():
            QMessageBox.information(self, "Estimate active", "Wait for the cost estimate to finish before closing.")
            event.ignore()
            return
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = ProjectWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
