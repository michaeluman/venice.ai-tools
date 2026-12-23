#!/usr/bin/env python3
"""PySide6 GUI for Venice AI image generation models."""

import base64
import json
import subprocess
import struct
import sys
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests
from PySide6.QtCore import QIODevice, QObject, QSaveFile, QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from modules.tts import get_venice_api_key
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.qt_theme import add_theme_menu, theme_stylesheet
from modules.venice_pricing import image_unit_price, model_pricing
from modules.video_project import Character, load_characters


API_BASE_URL = "https://api.venice.ai/api/v1"
IMAGE_GENERATE_URL = f"{API_BASE_URL}/image/generate"
IMAGE_EDIT_URL = f"{API_BASE_URL}/image/edit"
IMAGE_MULTI_EDIT_URL = f"{API_BASE_URL}/image/multi-edit"
IMAGE_STYLES_URL = f"{API_BASE_URL}/image/styles"
MODELS_URL = f"{API_BASE_URL}/models"

DEFAULT_MODEL = "venice-sd35"
HTTP_TIMEOUT = (30, 240)
SETTINGS_ORG = "VeniceAI"
SETTINGS_APP = "ImageGeneration"
OUTPUT_DIR_SETTING = "paths/output_dir"
PROMPT_DIR_SETTING = "paths/prompt_dir"
GENERATION_LOG_FILENAME = "venice-image-gen.log"
FORM_SETTINGS_GROUP = "generation_form"
WINDOW_GEOMETRY_SETTING = "window/geometry"
WINDOW_STATE_SETTING = "window/state"
WINDOW_MAXIMIZED_SETTING = "window/maximized"

VIDEO_EXTENSIONS = {
    ".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm",
}

SIZING_WIDTH_HEIGHT = "width_height"
SIZING_ASPECT_RATIO = "aspect_ratio"
SIZING_RESOLUTION_ASPECT = "resolution_aspect"

FORMAT_EXTENSIONS = {
    "jpeg": "jpg",
    "png": "png",
    "webp": "webp",
}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass
class ImageModelOption:
    """One selectable Venice image model."""

    model_id: str
    label: str
    pricing: object = None
    edit_constraints: dict | None = None

    @property
    def max_input_images(self):
        """Return the advertised or documented fallback reference limit."""
        constraints = self.edit_constraints or {}
        fallback = 1 if constraints.get("combineImages") is False else 3
        return constraints.get("maxInputImages") or fallback


class WidePopupComboBox(QComboBox):
    """A normal-sized combo box whose opened list fits long item labels."""

    def showPopup(self):
        font_metrics = self.view().fontMetrics()
        content_width = max(
            (font_metrics.horizontalAdvance(self.itemText(index)) for index in range(self.count())),
            default=0,
        ) + 56

        screen = self.screen() or QApplication.primaryScreen()
        screen_limit = screen.availableGeometry().width() - 64 if screen else 900
        popup_width = min(max(self.width(), 600, content_width), screen_limit)
        self.view().setMinimumWidth(popup_width)
        self.view().setTextElideMode(Qt.ElideNone)
        super().showPopup()


class VeniceAPIError(RuntimeError):
    """An HTTP error returned by the Venice API."""

    def __init__(self, status_code, url, body):
        super().__init__(
            f"Venice API returned HTTP {status_code} for:\n"
            f"{url}\n\n"
            f"{body or '<empty response>'}"
        )


def response_diagnostic(response):
    """Return readable response details for API errors."""
    content_type = response.headers.get("content-type", "")
    text = response.text.strip()
    if "application/json" not in content_type.lower():
        return text

    try:
        return json.dumps(response.json(), indent=2, sort_keys=True)
    except ValueError:
        return text


def normalize_model_list(data):
    """Return a list from Venice's model-list response shapes."""
    models = data.get("data", data) if isinstance(data, dict) else data
    if isinstance(models, dict):
        return list(models.values())
    if isinstance(models, list):
        return models
    return []


def model_identifier(model):
    """Return the model ID from a Venice model metadata object."""
    if not isinstance(model, dict):
        return ""
    value = model.get("id") or model.get("model")
    return str(value).strip() if value else ""


def model_display_name(model):
    """Return the human-readable model name when available."""
    if not isinstance(model, dict):
        return ""

    model_spec = model.get("model_spec")
    if isinstance(model_spec, dict) and model_spec.get("name"):
        return str(model_spec["name"]).strip()

    value = model.get("name")
    return str(value).strip() if value else ""


def extract_image_models(data, model_type="image"):
    """Extract image model options, including constraints for edit models."""
    options = []
    for model in normalize_model_list(data):
        if not isinstance(model, dict):
            continue
        if str(model.get("type", "")).lower() not in {"", model_type}:
            continue

        model_id = model_identifier(model)
        if not model_id:
            continue

        display_name = model_display_name(model)
        label = model_id if not display_name else f"{display_name} ({model_id})"
        constraints = None
        if model_type == "inpaint":
            spec = model.get("model_spec") or {}
            constraints = spec.get("constraints") or {}
            label = f"{label} [Image-to-image]"
        options.append(ImageModelOption(model_id, label, model_pricing(model), constraints))

    options.sort(key=lambda option: option.label.lower())
    return options


def normalize_styles(data):
    """Return image style names from Venice's style-list response."""
    styles = data.get("data", data) if isinstance(data, dict) else data
    if not isinstance(styles, list):
        return []
    return sorted(str(style) for style in styles if str(style).strip())


def decode_image_data(value):
    """Decode a base64 image string, accepting plain base64 or data URLs."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Image response contained an empty image value.")

    image_data = value.strip()
    if image_data.startswith("data:"):
        _, separator, image_data = image_data.partition(",")
        if not separator:
            raise ValueError("Image response contained an invalid data URL.")

    return base64.b64decode(image_data, validate=True)


def png_chunk(chunk_type, payload):
    """Return one encoded PNG chunk."""
    return (
        struct.pack(">I", len(payload))
        + chunk_type
        + payload
        + struct.pack(">I", zlib.crc32(chunk_type + payload) & 0xffffffff)
    )


def add_png_description(image_bytes, description):
    """Return PNG bytes with a Description iTXt chunk inserted before IEND."""
    if not description or not image_bytes.startswith(PNG_SIGNATURE):
        return image_bytes

    offset = len(PNG_SIGNATURE)
    while offset + 12 <= len(image_bytes):
        chunk_length = struct.unpack(">I", image_bytes[offset:offset + 4])[0]
        chunk_type = image_bytes[offset + 4:offset + 8]
        chunk_end = offset + 12 + chunk_length
        if chunk_end > len(image_bytes):
            return image_bytes

        if chunk_type == b"IEND":
            payload = (
                b"Description\x00"
                b"\x00"
                b"\x00"
                b"\x00"
                b"\x00"
                + description.encode("utf-8")
            )
            return image_bytes[:offset] + png_chunk(b"iTXt", payload) + image_bytes[offset:]

        offset = chunk_end

    return image_bytes


def embedded_file_metadata(filename):
    """Return human-readable embedded metadata for an image or video file."""
    path = Path(filename)
    if not path.is_file():
        return ""

    if path.suffix.lower() in VIDEO_EXTENSIONS:
        return embedded_video_metadata(path)

    metadata = png_text_metadata(path) if path.suffix.lower() == ".png" else {}
    reader = QImageReader(str(path))
    for key in reader.textKeys():
        value = reader.text(key)
        if value:
            metadata[str(key)] = value
    return json.dumps(metadata, indent=2, ensure_ascii=False) if metadata else ""


def png_text_metadata(path):
    """Read PNG tEXt, zTXt, and iTXt fields without image-plugin limitations."""
    try:
        image_bytes = path.read_bytes()
    except OSError:
        return {}
    if not image_bytes.startswith(PNG_SIGNATURE):
        return {}

    metadata = {}
    offset = len(PNG_SIGNATURE)
    while offset + 12 <= len(image_bytes):
        length = struct.unpack(">I", image_bytes[offset:offset + 4])[0]
        chunk_type = image_bytes[offset + 4:offset + 8]
        payload_start = offset + 8
        chunk_end = payload_start + length
        if chunk_end + 4 > len(image_bytes):
            break
        payload = image_bytes[payload_start:chunk_end]

        try:
            keyword_bytes, separator, remainder = payload.partition(b"\x00")
            if not separator:
                raise ValueError
            keyword = keyword_bytes.decode("latin-1")
            if chunk_type == b"tEXt":
                value = remainder.decode("latin-1")
            elif chunk_type == b"zTXt" and len(remainder) >= 2:
                value = zlib.decompress(remainder[1:]).decode("latin-1")
            elif chunk_type == b"iTXt" and len(remainder) >= 2:
                compressed = remainder[0] == 1
                text_fields = remainder[2:]
                _, separator, text_fields = text_fields.partition(b"\x00")
                if not separator:
                    raise ValueError
                _, separator, text_bytes = text_fields.partition(b"\x00")
                if not separator:
                    raise ValueError
                if compressed:
                    text_bytes = zlib.decompress(text_bytes)
                value = text_bytes.decode("utf-8")
            else:
                value = ""
            if value:
                metadata[keyword] = value
        except (UnicodeDecodeError, ValueError, zlib.error):
            pass

        offset = chunk_end + 4
        if chunk_type == b"IEND":
            break

    return metadata


def embedded_video_metadata(path):
    """Return container and stream tags reported by ffprobe."""
    try:
        result = subprocess.run(
            (
                "ffprobe", "-v", "error", "-show_entries",
                "format_tags:stream=index,codec_type:stream_tags",
                "-of", "json", str(path),
            ),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""

    if result.returncode != 0:
        return ""
    try:
        probe = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError):
        return ""

    metadata = {}
    format_tags = probe.get("format", {}).get("tags", {})
    if format_tags:
        metadata["container"] = format_tags

    stream_tags = []
    for stream in probe.get("streams", []):
        tags = stream.get("tags", {})
        if tags:
            stream_tags.append(
                {
                    "index": stream.get("index"),
                    "type": stream.get("codec_type"),
                    "tags": tags,
                }
            )
    if stream_tags:
        metadata["streams"] = stream_tags

    return json.dumps(metadata, indent=2, ensure_ascii=False) if metadata else ""


def generation_cost_summary(pricing, payload):
    """Return estimated cost details for an image generation payload."""
    unit_price, basis = image_unit_price(pricing, payload)
    variants = max(1, int(payload.get("variants") or 1))
    if unit_price is None:
        return {
            "available": False,
            "basis": basis,
            "variants": variants,
            "unit_price": None,
            "total": None,
            "display": f"unavailable ({basis})",
        }

    total = unit_price * variants
    if variants == 1:
        display = f"${total:.4f} ({basis})"
    else:
        display = f"${total:.4f} ({variants} x ${unit_price:.4f}, {basis})"

    return {
        "available": True,
        "basis": basis,
        "variants": variants,
        "unit_price": unit_price,
        "total": total,
        "display": display,
    }


def append_generation_log(output_dir, entry):
    """Append a completed generation entry to the output directory log."""
    log_path = Path(output_dir) / GENERATION_LOG_FILENAME
    lines = [
        "Venice image generation",
        f"Timestamp: {entry['timestamp']}",
        f"Model: {entry['model']}",
        f"Estimated cost: {entry['estimated_cost']['display']}",
    ]

    if entry.get("enhanced_prompt"):
        lines.append(f"Enhanced prompt: {entry['enhanced_prompt']}")

    lines.extend(
        (
            "Parameters:",
            json.dumps(entry["parameters"], indent=2, sort_keys=True),
            "Generated files:",
        )
    )
    lines.extend(f"- {path}" for path in entry["generated_files"])
    lines.append("")
    lines.append("")

    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write("\n".join(lines))

    return log_path


class MetadataWorker(QObject):
    """Load model and style metadata without blocking the GUI."""

    finished = Signal(object, object)
    failed = Signal(str)

    def __init__(self, api_key):
        super().__init__()
        self.api_key = api_key

    def run(self):
        """Fetch image models and style presets."""
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
            }

            models_response = requests.get(
                MODELS_URL,
                headers=headers,
                params={"type": "image"},
                timeout=HTTP_TIMEOUT,
            )
            if not models_response.ok:
                raise VeniceAPIError(
                    models_response.status_code,
                    MODELS_URL,
                    response_diagnostic(models_response),
                )
            models = extract_image_models(models_response.json())
            edits_response = requests.get(
                MODELS_URL, headers=headers, params={"type": "inpaint"}, timeout=HTTP_TIMEOUT
            )
            if not edits_response.ok:
                raise VeniceAPIError(
                    edits_response.status_code, MODELS_URL, response_diagnostic(edits_response)
                )
            models.extend(extract_image_models(edits_response.json(), "inpaint"))

            styles_response = requests.get(
                IMAGE_STYLES_URL,
                headers=headers,
                timeout=HTTP_TIMEOUT,
            )
            if not styles_response.ok:
                raise VeniceAPIError(
                    styles_response.status_code,
                    IMAGE_STYLES_URL,
                    response_diagnostic(styles_response),
                )
            styles = normalize_styles(styles_response.json())

            self.finished.emit(models, styles)
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ImageGenerationWorker(QObject):
    """Generate images without blocking the GUI."""

    finished = Signal(object, str)
    failed = Signal(str)

    def __init__(
        self, api_key, payload, output_dir, filename_prefix, output_format, description,
        reference_paths=(), endpoint=IMAGE_GENERATE_URL,
    ):
        super().__init__()
        self.api_key = api_key
        self.payload = payload
        self.output_dir = Path(output_dir)
        self.filename_prefix = filename_prefix
        self.output_format = output_format
        self.description = description
        self.reference_paths = reference_paths
        self.endpoint = endpoint

    def run(self):
        """Call Venice image generation and save returned image variants."""
        try:
            payload = dict(self.payload)
            if self.reference_paths:
                encoded = []
                for path in self.reference_paths:
                    image = path.read_bytes()
                    if not image or len(image) >= 25_000_000:
                        raise ValueError(f"Reference image must be nonempty and smaller than 25 MB: {path}")
                    encoded.append(base64.b64encode(image).decode("ascii"))
                if self.endpoint == IMAGE_EDIT_URL:
                    payload["image"] = encoded[0]
                else:
                    payload["images"] = encoded

            response = requests.post(
                self.endpoint,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": f"image/{self.output_format}" if self.reference_paths else "application/json",
                },
                json=payload,
                timeout=HTTP_TIMEOUT,
            )
            if not response.ok:
                raise VeniceAPIError(
                    response.status_code,
                    self.endpoint,
                    response_diagnostic(response),
                )

            if self.reference_paths:
                content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if content_type != f"image/{self.output_format}" or not response.content:
                    raise RuntimeError(f"Unexpected image edit response type: {content_type or 'missing'}")
                images = [response.content]
            else:
                images = response.json().get("images")
                if not isinstance(images, list) or not images:
                    raise RuntimeError("The image generation response did not include any images.")
                images = [decode_image_data(image) for image in images]

            self.output_dir.mkdir(parents=True, exist_ok=True)
            extension = FORMAT_EXTENSIONS.get(self.output_format, self.output_format)
            paths = []
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            for index, image_bytes in enumerate(images, start=1):
                suffix = f"-{index}" if len(images) > 1 else ""
                output_path = self.output_dir / f"{self.filename_prefix}-{timestamp}{suffix}.{extension}"
                if extension == "png" and self.description:
                    image_bytes = add_png_description(image_bytes, self.description)
                output_path.write_bytes(image_bytes)
                paths.append(str(output_path))

            enhanced_prompt = response.headers.get("x-venice-enhanced-prompt", "")
            self.finished.emit(paths, enhanced_prompt)
        except (OSError, requests.RequestException, RuntimeError, ValueError) as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ImageGenerationWindow(QMainWindow):
    """Main window for Venice AI image generation."""

    def __init__(self):
        super().__init__()
        self.metadata_thread = None
        self.metadata_worker = None
        self.generation_thread = None
        self.generation_worker = None
        self.active_generation_log = None
        self.generated_paths = []
        self.project_path = None
        self.standalone_output = None
        self.settings = QSettings(SETTINGS_ORG, SETTINGS_APP)

        self.setWindowTitle("Venice AI Image Generator")
        self.resize(1180, 720)
        self.build_menu()

        self.api_key_edit = QLineEdit(get_venice_api_key() or "")
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_edit.setPlaceholderText("VENICE_API_KEY")

        self.model_combo = WidePopupComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItem(DEFAULT_MODEL, ImageModelOption(DEFAULT_MODEL, DEFAULT_MODEL))
        self.model_combo.currentIndexChanged.connect(self.update_cost_estimate)
        self.model_combo.editTextChanged.connect(self.update_cost_estimate)
        self.model_combo.currentTextChanged.connect(self.model_combo.setToolTip)

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_metadata)

        self.prompt_edit = QTextEdit()
        self.prompt_edit.setAcceptRichText(False)
        self.prompt_edit.setMinimumHeight(110)
        self.prompt_edit.setPlaceholderText("Describe the image to generate.")

        self.negative_prompt_edit = QTextEdit()
        self.negative_prompt_edit.setAcceptRichText(False)
        self.negative_prompt_edit.setFixedHeight(58)
        self.negative_prompt_edit.setPlaceholderText("Optional negative prompt.")

        self.description_check = QCheckBox("Add PNG description metadata")
        self.description_check.toggled.connect(self.update_description_controls)

        self.description_edit = QTextEdit()
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setFixedHeight(58)
        self.description_edit.setPlaceholderText("Description saved as PNG metadata when the output format is PNG.")

        self.style_combo = QComboBox()
        self.style_combo.addItem("None", "")

        self.sizing_mode_combo = QComboBox()
        self.sizing_mode_combo.addItem("Size", SIZING_WIDTH_HEIGHT)
        self.sizing_mode_combo.addItem("Aspect ratio", SIZING_ASPECT_RATIO)
        self.sizing_mode_combo.addItem("Res + aspect", SIZING_RESOLUTION_ASPECT)
        self.sizing_mode_combo.currentIndexChanged.connect(self.update_cost_estimate)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(64, 1280)
        self.width_spin.setSingleStep(64)
        self.width_spin.setValue(1024)
        self.width_spin.valueChanged.connect(self.update_cost_estimate)

        self.height_spin = QSpinBox()
        self.height_spin.setRange(64, 1280)
        self.height_spin.setSingleStep(64)
        self.height_spin.setValue(1024)
        self.height_spin.valueChanged.connect(self.update_cost_estimate)

        self.aspect_ratio_combo = QComboBox()
        self.aspect_ratio_combo.addItems(("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"))
        self.aspect_ratio_combo.currentIndexChanged.connect(self.update_cost_estimate)

        self.resolution_combo = QComboBox()
        self.resolution_combo.addItems(("1K", "2K", "4K"))
        self.resolution_combo.currentIndexChanged.connect(self.update_cost_estimate)

        self.format_combo = QComboBox()
        self.format_combo.addItems(("webp", "png", "jpeg"))

        self.quality_combo = QComboBox()
        self.quality_combo.addItem("Default", "")
        self.quality_combo.addItems(("low", "medium", "high"))
        self.quality_combo.currentIndexChanged.connect(self.update_cost_estimate)

        self.variants_spin = QSpinBox()
        self.variants_spin.setRange(1, 4)
        self.variants_spin.setValue(1)
        self.variants_spin.valueChanged.connect(self.update_cost_estimate)

        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(1, 150)
        self.steps_spin.setValue(8)

        self.cfg_spin = QSpinBox()
        self.cfg_spin.setRange(1, 20)
        self.cfg_spin.setValue(7)

        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(-999999999, 999999999)
        self.seed_spin.setValue(0)

        self.safe_mode_check = QCheckBox("Safe mode")
        self.safe_mode_check.setChecked(False)
        self.hide_watermark_check = QCheckBox("Hide watermark")
        self.enhance_prompt_check = QCheckBox("Enhance prompt")
        self.embed_exif_check = QCheckBox("Embed EXIF metadata")

        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setReadOnly(True)
        self.output_dir_edit.setText(self.settings.value(OUTPUT_DIR_SETTING, "", str))

        self.output_dir_button = QPushButton("Choose")
        self.output_dir_button.clicked.connect(self.choose_output_dir)

        self.filename_prefix_edit = QLineEdit("venice-image")

        self.reference_group = QGroupBox("Image-to-image references")
        self.reference_list = QListWidget()
        self.reference_list.setMaximumHeight(110)
        self.reference_list.setDragDropMode(QListWidget.InternalMove)
        self.reference_hint = QLabel()
        reference_actions = QHBoxLayout()
        for label, callback in (
            ("Add Character…", self.add_character),
            ("Add Images…", self.add_reference_images),
            ("Remove Selected", self.remove_reference),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            reference_actions.addWidget(button)
        reference_layout = QVBoxLayout(self.reference_group)
        reference_layout.addWidget(self.reference_hint)
        reference_layout.addWidget(self.reference_list)
        reference_layout.addLayout(reference_actions)

        self.generate_button = QPushButton("Generate Image")
        self.generate_button.clicked.connect(self.generate_image)

        self.open_output_button = QPushButton("Open Selected")
        self.open_output_button.clicked.connect(self.open_selected_image)
        self.open_output_button.setEnabled(False)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)

        self.status_label = QLabel("Ready")
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.cost_label = QLabel("Estimated cost: unavailable until model metadata loads.")
        self.cost_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.preview_label = QLabel("Generated image preview")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumSize(260, 160)
        # Ignore a loaded pixmap's size hint so resizing cannot push the
        # preview over the generated-files section below it.
        self.preview_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

        self.metadata_label = QLabel("Embedded metadata")
        self.metadata_edit = QTextEdit()
        self.metadata_edit.setReadOnly(True)
        self.metadata_edit.setMaximumHeight(150)
        self.metadata_label.hide()
        self.metadata_edit.hide()

        self.output_list = QListWidget()
        self.output_list.setMinimumHeight(120)
        self.output_list.currentRowChanged.connect(self.preview_selected_image)
        self.output_list.itemDoubleClicked.connect(self.open_output_item)

        self.build_layout()
        add_theme_menu(self, self.settings, on_change=self.apply_style)
        self.restore_settings()
        fit_window_to_available_screen(
            self,
            center=not self.settings.contains(WINDOW_GEOMETRY_SETTING),
        )
        self.update_description_controls()
        self.update_cost_estimate()
        # Automatically refresh model/style metadata on startup when an API key is available
        try:
            if self.api_key_edit.text().strip():
                self.refresh_metadata()
        except Exception:
            # Do not let metadata refresh failures prevent the UI from starting
            pass

    def build_menu(self):
        """Create project and prompt file actions."""
        project_menu = self.menuBar().addMenu("&File")
        self.project_actions = []
        for label, callback, shortcut in (
            ("New Project…", self.new_project, "Ctrl+N"),
            ("Open Project…", self.open_project, "Ctrl+O"),
            ("Save Project", self.save_project, "Ctrl+S"),
            ("Save Project As…", self.save_project_as, "Ctrl+Shift+S"),
            ("Close Project", self.close_project, None),
        ):
            action = QAction(label, self)
            action.triggered.connect(callback)
            if shortcut:
                action.setShortcut(shortcut)
            project_menu.addAction(action)
            self.project_actions.append(action)
        add_quit_action(self, project_menu)
        add_full_screen_menu(self)

        prompt_menu = self.menuBar().addMenu("Prompt")

        save_action = QAction("Save Prompt...", self)
        save_action.triggered.connect(self.save_prompt)
        prompt_menu.addAction(save_action)

        save_txt_action = QAction("Save Prompt as TXT...", self)
        save_txt_action.triggered.connect(self.save_prompt_txt)
        prompt_menu.addAction(save_txt_action)

        load_action = QAction("Load Prompt...", self)
        load_action.triggered.connect(self.load_prompt)
        prompt_menu.addAction(load_action)
        add_about_menu(self, "Venice AI Image Generator",
                       "Generate images with Venice models and organize outputs into image projects.")

    def build_layout(self):
        """Assemble the form and preview area."""
        api_key_row = QHBoxLayout()
        api_key_row.addWidget(self.api_key_edit, 1)
        api_key_row.addWidget(self.refresh_button)

        output_row = QHBoxLayout()
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(self.output_dir_button)

        api_form = QFormLayout()
        api_form.addRow("API key", self.wrap_layout(api_key_row))
        api_form.addRow(QLabel("Model"))
        api_form.addRow(self.model_combo)

        api_group = QGroupBox("Connection")
        api_group.setLayout(api_form)

        prompt_form = QVBoxLayout()
        prompt_form.setContentsMargins(8, 8, 8, 8)
        prompt_form.setSpacing(6)
        prompt_form.addWidget(QLabel("Prompt"))
        prompt_form.addWidget(self.prompt_edit)
        prompt_form.addWidget(QLabel("Negative"))
        prompt_form.addWidget(self.negative_prompt_edit)
        prompt_form.addWidget(QLabel("Description"))
        prompt_form.addWidget(self.description_edit)

        prompt_group = QGroupBox("Prompt")
        prompt_group.setLayout(prompt_form)

        params_grid = QGridLayout()
        params_grid.addWidget(QLabel("Style"), 0, 0)
        params_grid.addWidget(self.style_combo, 0, 1)
        params_grid.addWidget(QLabel("Sizing"), 0, 2)
        params_grid.addWidget(self.sizing_mode_combo, 0, 3)
        params_grid.addWidget(QLabel("Width"), 0, 4)
        params_grid.addWidget(self.width_spin, 0, 5)
        params_grid.addWidget(QLabel("Height"), 1, 0)
        params_grid.addWidget(self.height_spin, 1, 1)
        params_grid.addWidget(QLabel("Aspect"), 1, 2)
        params_grid.addWidget(self.aspect_ratio_combo, 1, 3)
        params_grid.addWidget(QLabel("Resolution"), 1, 4)
        params_grid.addWidget(self.resolution_combo, 1, 5)
        params_grid.addWidget(QLabel("Format"), 2, 0)
        params_grid.addWidget(self.format_combo, 2, 1)
        params_grid.addWidget(QLabel("Quality"), 2, 2)
        params_grid.addWidget(self.quality_combo, 2, 3)
        params_grid.addWidget(QLabel("Variants"), 2, 4)
        params_grid.addWidget(self.variants_spin, 2, 5)
        params_grid.addWidget(QLabel("Steps"), 3, 0)
        params_grid.addWidget(self.steps_spin, 3, 1)
        params_grid.addWidget(QLabel("CFG"), 3, 2)
        params_grid.addWidget(self.cfg_spin, 3, 3)
        params_grid.addWidget(QLabel("Seed"), 3, 4)
        params_grid.addWidget(self.seed_spin, 3, 5)
        params_grid.addWidget(QLabel("Cost"), 4, 0)
        params_grid.addWidget(self.cost_label, 4, 1, 1, 5)
        params_grid.setColumnStretch(1, 1)
        params_grid.setColumnStretch(3, 1)
        params_grid.setColumnStretch(5, 1)

        params_group = QGroupBox("Image Parameters")
        params_group.setLayout(params_grid)

        output_form = QFormLayout()
        output_form.addRow("Directory", self.wrap_layout(output_row))
        output_form.addRow("Filename prefix", self.filename_prefix_edit)

        output_group = QGroupBox("Output")
        output_group.setLayout(output_form)

        toggles = QGridLayout()
        toggles.setHorizontalSpacing(16)
        toggles.setVerticalSpacing(4)
        toggles.addWidget(self.description_check, 0, 0)
        toggles.addWidget(self.safe_mode_check, 0, 1)
        toggles.addWidget(self.hide_watermark_check, 0, 2)
        toggles.addWidget(self.enhance_prompt_check, 1, 0)
        toggles.addWidget(self.embed_exif_check, 1, 1, 1, 2)
        toggles.setColumnStretch(2, 1)

        controls = QHBoxLayout()
        controls.addWidget(self.generate_button)
        controls.addWidget(self.open_output_button)
        controls.addStretch(1)

        top_controls = QHBoxLayout()
        top_controls.addWidget(api_group, 1)
        top_controls.addWidget(output_group, 1)

        left_layout = QVBoxLayout()
        left_layout.addLayout(top_controls)
        left_layout.addWidget(params_group)
        left_layout.addWidget(prompt_group, 1)
        left_layout.addWidget(self.reference_group)
        left_layout.addLayout(toggles)

        left_contents = QWidget()
        left_contents.setLayout(left_layout)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QScrollArea.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setWidget(left_contents)

        # Keep the primary action and feedback visible even when a short display
        # needs to scroll the form above it.
        left_panel_layout = QVBoxLayout()
        left_panel_layout.setContentsMargins(0, 0, 0, 0)
        left_panel_layout.addWidget(left_scroll, 1)
        left_panel_layout.addWidget(self.progress)
        left_panel_layout.addWidget(self.status_label)
        left_panel_layout.addLayout(controls)

        left_panel = QWidget()
        left_panel.setLayout(left_panel_layout)

        preview_layout = QVBoxLayout()
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(self.preview_label, 1)
        preview_layout.addWidget(self.metadata_label)
        preview_layout.addWidget(self.metadata_edit)

        preview_panel = QWidget()
        preview_panel.setLayout(preview_layout)

        files_layout = QVBoxLayout()
        files_layout.setContentsMargins(0, 0, 0, 0)
        files_layout.addWidget(QLabel("Generated files"))
        files_layout.addWidget(self.output_list, 1)

        files_panel = QWidget()
        files_panel.setLayout(files_layout)

        right_splitter = QSplitter(Qt.Vertical)
        right_splitter.addWidget(preview_panel)
        right_splitter.addWidget(files_panel)
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setStretchFactor(0, 2)
        right_splitter.setStretchFactor(1, 1)
        right_splitter.setSizes((420, 220))

        right_layout = QVBoxLayout()
        right_layout.addWidget(right_splitter)

        right = QWidget()
        right.setLayout(right_layout)
        right.setMinimumWidth(280)
        right.setMaximumWidth(560)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_panel)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes((840, 340))

        layout = QVBoxLayout()
        layout.addWidget(splitter)

        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

    @staticmethod
    def wrap_layout(layout):
        """Return a widget wrapper for a row layout."""
        widget = QWidget()
        widget.setLayout(layout)
        return widget

    def apply_style(self, theme="dark"):
        """Apply the selected GUI style."""
        self.setStyleSheet(theme_stylesheet(
            """
            QMainWindow,
            QWidget {
                background: #202124;
                color: #f1f3f4;
                font-size: 13px;
            }

            QLineEdit,
            QTextEdit,
            QComboBox,
            QSpinBox,
            QListWidget {
                background: #2f3136;
                border: 1px solid #4b4f58;
                border-radius: 4px;
                color: #f1f3f4;
                padding: 6px;
                selection-background-color: #2f80ed; selection-color: palette(highlighted-text);
            }

            QLineEdit:read-only {
                background: #292b2f;
                color: #d6d9df;
            }

            QTextEdit:disabled {
                background: #292b2f;
                color: #8b9098;
            }

            QMenuBar {
                background: #202124;
                color: #f1f3f4;
            }

            QMenuBar::item:selected,
            QMenu {
                background: #2f3136;
                color: #f1f3f4;
            }

            QMenu::item:selected {
                background: #2f80ed;
                color: palette(highlighted-text);
            }

            QPushButton {
                background: #3c4043;
                border: 1px solid #5f6368;
                border-radius: 4px;
                color: #f1f3f4;
                padding: 7px 12px;
            }

            QPushButton:hover {
                background: #4b4f58;
            }

            QPushButton:disabled {
                color: #8b9098;
                background: #2a2c30;
            }

            QLabel,
            QCheckBox {
                color: #c9d1d9;
            }

            QGroupBox {
                border: 1px solid #4b4f58;
                border-radius: 4px;
                color: #f1f3f4;
                margin-top: 12px;
                padding: 10px 8px 8px 8px;
            }

            QGroupBox::title {
                subcontrol-origin: margin;
                left: 8px;
                padding: 0 4px;
            }

            QProgressBar {
                background: #2f3136;
                border: 1px solid #4b4f58;
                border-radius: 4px;
                color: #f1f3f4;
                min-height: 22px;
                text-align: center;
            }

            QProgressBar::chunk {
                background: #2f80ed;
                border-radius: 3px;
            }

            QSplitter::handle {
                background: #3c4043;
                width: 4px;
            }

            QScrollArea {
                border: none;
            }
            """, theme
        ))

    def refresh_metadata(self):
        """Load current image models and style presets."""
        if self.metadata_thread:
            return

        api_key = self.api_key_edit.text().strip()
        if not api_key:
            QMessageBox.warning(self, "Missing API key", "Enter your Venice AI API key first.")
            return

        self.status_label.setText("Loading image models and styles...")
        self.refresh_button.setEnabled(False)

        self.metadata_thread = QThread(self)
        self.metadata_worker = MetadataWorker(api_key)
        self.metadata_worker.moveToThread(self.metadata_thread)
        self.metadata_thread.started.connect(self.metadata_worker.run)
        self.metadata_worker.finished.connect(self.metadata_loaded)
        self.metadata_worker.failed.connect(self.metadata_failed)
        self.metadata_worker.finished.connect(self.metadata_thread.quit)
        self.metadata_worker.failed.connect(self.metadata_thread.quit)
        self.metadata_thread.finished.connect(self.metadata_worker.deleteLater)
        self.metadata_thread.finished.connect(self.metadata_thread.deleteLater)
        self.metadata_thread.finished.connect(self.clear_metadata_worker)
        self.metadata_thread.start()

    def metadata_loaded(self, models, styles):
        """Populate model and style controls."""
        current_model = self.selected_model()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        if models:
            for option in models:
                self.model_combo.addItem(option.label, option)
            if current_model:
                index = self.find_model_index(current_model)
                if index >= 0:
                    self.model_combo.setCurrentIndex(index)
        else:
            self.model_combo.addItem(DEFAULT_MODEL, ImageModelOption(DEFAULT_MODEL, DEFAULT_MODEL))
        self.model_combo.blockSignals(False)

        self.style_combo.clear()
        self.style_combo.addItem("None", "")
        for style in styles:
            self.style_combo.addItem(style, style)
        saved_style = self.settings.value(f"{FORM_SETTINGS_GROUP}/style", "", str)
        style_index = self.style_combo.findData(saved_style)
        if style_index >= 0:
            self.style_combo.setCurrentIndex(style_index)

        self.refresh_button.setEnabled(True)
        self.status_label.setText(f"Loaded {self.model_combo.count()} image models and {len(styles)} styles.")
        self.update_cost_estimate()

    def metadata_failed(self, message):
        """Show metadata loading errors."""
        self.refresh_button.setEnabled(True)
        self.status_label.setText("Metadata load failed.")
        QMessageBox.critical(self, "Metadata load failed", message)

    def clear_metadata_worker(self):
        """Clear finished metadata worker references."""
        self.metadata_thread = None
        self.metadata_worker = None

    def choose_output_dir(self):
        """Prompt for an output directory."""
        dirname = QFileDialog.getExistingDirectory(
            self,
            "Choose output directory",
            self.output_dir_edit.text() or str(Path.cwd()),
        )
        if not dirname:
            return
        self.output_dir_edit.setText(dirname)
        if self.project_path is None:
            self.settings.setValue(OUTPUT_DIR_SETTING, dirname)

    def project_output(self):
        """Return the output settings currently shown in the form."""
        return self.output_dir_edit.text().strip(), self.filename_prefix_edit.text().strip() or "venice-image"

    def confirm_project_change(self):
        """Offer to save project changes before switching or closing."""
        if self.project_path is None or self.project_output() == self.saved_project_output:
            return True
        answer = QMessageBox.question(
            self, "Unsaved project settings", f"Save changes to {self.project_path.name}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
        return answer == QMessageBox.Discard or (answer == QMessageBox.Save and self.save_project())

    def open_project(self):
        """Load the output directory and filename prefix from a project file."""
        filename, _ = QFileDialog.getOpenFileName(self, "Open image project", "", "Image projects (*.json)")
        if not filename:
            return
        if not self.confirm_project_change():
            return
        path = Path(filename)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                raise ValueError("Expected a version 1 image project.")
            directory = data.get("output_dir")
            prefix = data.get("filename_prefix")
            if not isinstance(directory, str) or not directory.strip():
                raise ValueError("The project needs an output directory.")
            if not isinstance(prefix, str) or not prefix.strip() or "/" in prefix or chr(92) in prefix:
                raise ValueError("The project needs a filename prefix without path separators.")
            output = (str((path.parent / Path(directory).expanduser()).resolve()), prefix.strip())
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Open project failed", str(exc))
            return
        self.activate_project(path, output)

    def new_project(self):
        """Create a new image project using the current output directory and prefix."""
        filename, _ = QFileDialog.getSaveFileName(
            self, "New image project", "image-project.json", "Image projects (*.json)",
        )
        if not filename or not self.confirm_project_change():
            return False
        path = Path(filename)
        path = path if path.suffix else path.with_suffix(".json")
        directory, prefix = self.project_output()
        return self.write_project(path, output=(directory or str(path.parent.resolve()), prefix))

    def activate_project(self, path, output):
        """Apply project output settings and remember the standalone defaults."""
        if self.project_path is None:
            self.standalone_output = self.project_output()
        self.project_path = path
        self.saved_project_output = output
        directory, prefix = output
        self.output_dir_edit.setText(directory)
        self.filename_prefix_edit.setText(prefix)
        self.setWindowTitle(f"Venice AI Image Generator — {path.stem}")

    def save_project(self):
        """Save the active project or prompt for its filename."""
        if self.project_path is None:
            return self.save_project_as()
        return self.write_project(self.project_path)

    def save_project_as(self):
        """Save the current output settings in a separate project file."""
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save image project", str(self.project_path or "image-project.json"),
            "Image projects (*.json)",
        )
        if not filename:
            return False
        path = Path(filename)
        return self.write_project(path if path.suffix else path.with_suffix(".json"))

    def write_project(self, path, *, output=None):
        """Atomically write project settings and activate the saved file."""
        directory, prefix = self.project_output() if output is None else output
        if not directory or "/" in prefix or chr(92) in prefix:
            QMessageBox.warning(self, "Invalid project settings", "Choose a directory and enter a filename prefix without path separators.")
            return False
        data = json.dumps({"version": 1, "output_dir": directory, "filename_prefix": prefix}, indent=2)
        project_file = QSaveFile(str(path))
        encoded = (data + "\n").encode("utf-8")
        if (
            not project_file.open(QIODevice.WriteOnly)
            or project_file.write(encoded) != len(encoded)
            or not project_file.commit()
        ):
            QMessageBox.critical(self, "Save project failed", project_file.errorString())
            return False
        self.activate_project(path, (directory, prefix))
        self.status_label.setText(f"Saved project: {path}")
        return True

    def close_project(self):
        """Return to the standalone output settings."""
        if self.project_path is None or not self.confirm_project_change():
            return
        directory, prefix = self.standalone_output
        self.project_path = None
        self.standalone_output = None
        self.output_dir_edit.setText(directory)
        self.filename_prefix_edit.setText(prefix)
        self.setWindowTitle("Venice AI Image Generator")

    def add_character(self):
        """Select a character from the video project's reusable library."""
        try:
            characters = load_characters()
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Character library", str(exc))
            return
        if not characters:
            QMessageBox.information(self, "Character library", "Add characters in the Venice AI Video Project app first.")
            return
        name, accepted = QInputDialog.getItem(
            self, "Add character", "Character", [character.name for character in characters], editable=False,
        )
        if accepted:
            character = next(character for character in characters if character.name == name)
            views = character.reference_views
            tooltip = str(views[0][1]) if views else character.description
            self.add_reference_item(character.name, character, tooltip)

    def add_reference_images(self):
        """Append local reference images in the order selected."""
        filenames, _ = QFileDialog.getOpenFileNames(
            self, "Add reference images", "", "Images (*.png *.jpg *.jpeg *.webp)",
        )
        for filename in filenames:
            self.add_reference_item(Path(filename).name, filename, filename)

    def add_reference_item(self, label, value, tooltip):
        """Add a character or file once to the ordered request list."""
        for row in range(self.reference_list.count()):
            if self.reference_list.item(row).data(Qt.UserRole) == value:
                return
        item = QListWidgetItem(label)
        item.setData(Qt.UserRole, value)
        item.setToolTip(tooltip)
        self.reference_list.addItem(item)

    def remove_reference(self):
        """Remove the selected reference from the request."""
        row = self.reference_list.currentRow()
        if row >= 0:
            self.reference_list.takeItem(row)

    def edit_inputs(self, prompt):
        """Resolve ordered image paths and add numbered character descriptions to the prompt."""
        paths = []
        character_notes = []
        for row in range(self.reference_list.count()):
            value = self.reference_list.item(row).data(Qt.UserRole)
            filename = value.reference_image() if isinstance(value, Character) else value
            image_number = None
            if filename:
                path = Path(filename).expanduser().resolve()
                if not path.is_file():
                    raise ValueError(f"Reference image file is missing: {path}")
                if path not in paths:
                    paths.append(path)
                image_number = paths.index(path) + 1
            if isinstance(value, Character):
                note = value.name
                if image_number is not None:
                    note += f" (reference image {image_number})"
                if value.description:
                    note += f": {value.description}"
                note += value.reference_sheet_instruction
                character_notes.append(note)
        if character_notes:
            prompt += "\n\nCharacters:\n" + "\n".join(f"- {note}" for note in character_notes)
        return prompt, paths

    def save_prompt(self):
        """Save prompt fields to a JSON or text file."""
        prompt_dir = self.settings.value(PROMPT_DIR_SETTING, str(Path.cwd()), str)
        filename, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save prompt",
            str(Path(prompt_dir) / "image-prompt.json"),
            "Prompt JSON (*.json);;Text files (*.txt);;All files (*)",
        )
        if not filename:
            return

        try:
            path = Path(filename)
            if not path.suffix:
                if selected_filter.startswith("Text"):
                    path = path.with_suffix(".txt")
                elif selected_filter.startswith("Prompt JSON"):
                    path = path.with_suffix(".json")
            self.settings.setValue(PROMPT_DIR_SETTING, str(path.parent))
            if path.suffix.lower() == ".txt":
                path.write_text(self.prompt_edit.toPlainText(), encoding="utf-8")
            else:
                data = {
                    "prompt": self.prompt_edit.toPlainText(),
                    "negative_prompt": self.negative_prompt_edit.toPlainText(),
                    "use_description": self.description_check.isChecked(),
                    "description": self.description_edit.toPlainText(),
                }
                path.write_text(json.dumps(data, indent=2), encoding="utf-8")

            self.status_label.setText(f"Saved prompt: {path}")
        except OSError as exc:
            QMessageBox.critical(self, "Save prompt failed", str(exc))

    def save_prompt_txt(self):
        """Save only the image prompt as a plain text file."""
        prompt_dir = self.settings.value(PROMPT_DIR_SETTING, str(Path.cwd()), str)
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save prompt as TXT",
            str(Path(prompt_dir) / "image-prompt.txt"),
            "Text files (*.txt);;All files (*)",
        )
        if not filename:
            return

        try:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(".txt")
            self.settings.setValue(PROMPT_DIR_SETTING, str(path.parent))
            path.write_text(self.prompt_edit.toPlainText(), encoding="utf-8")
            self.status_label.setText(f"Saved prompt TXT: {path}")
        except OSError as exc:
            QMessageBox.critical(self, "Save prompt TXT failed", str(exc))

    def load_prompt(self):
        """Load prompt fields from a JSON or plain text file."""
        prompt_dir = self.settings.value(PROMPT_DIR_SETTING, str(Path.cwd()), str)
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Load prompt",
            prompt_dir,
            "Prompt files (*.json *.txt);;All files (*)",
        )
        if not filename:
            return

        try:
            path = Path(filename)
            self.settings.setValue(PROMPT_DIR_SETTING, str(path.parent))
            text = path.read_text(encoding="utf-8")
            if path.suffix.lower() == ".json":
                data = json.loads(text)
                if not isinstance(data, dict):
                    raise ValueError("Prompt JSON must contain an object.")
                self.prompt_edit.setPlainText(str(data.get("prompt", "")))
                self.negative_prompt_edit.setPlainText(str(data.get("negative_prompt", "")))
                self.description_check.setChecked(bool(data.get("use_description", False)))
                self.description_edit.setPlainText(str(data.get("description", "")))
            else:
                self.prompt_edit.setPlainText(text)

            self.status_label.setText(f"Loaded prompt: {path}")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Load prompt failed", str(exc))

    def update_description_controls(self):
        """Enable description text only when PNG metadata is requested."""
        self.description_edit.setEnabled(self.description_check.isChecked())

    def selected_model(self):
        """Return the selected or typed model ID."""
        data = self.model_combo.currentData()
        if isinstance(data, ImageModelOption):
            current_text = self.model_combo.currentText().strip()
            if current_text and current_text not in {data.label, data.model_id}:
                return current_text
            return data.model_id
        if data:
            return str(data).strip()
        return self.model_combo.currentText().strip()

    def selected_model_option(self):
        """Return pricing metadata for the selected model when available."""
        model_id = self.selected_model()
        data = self.model_combo.currentData()
        if isinstance(data, ImageModelOption) and data.model_id == model_id:
            return data

        index = self.find_model_index(model_id)
        if index >= 0:
            option = self.model_combo.itemData(index)
            if isinstance(option, ImageModelOption):
                return option

        return ImageModelOption(model_id, model_id, edit_constraints={} if model_id.endswith("-edit") else None)

    def find_model_index(self, model_id):
        """Find a loaded model option by ID."""
        for index in range(self.model_combo.count()):
            option = self.model_combo.itemData(index)
            if isinstance(option, ImageModelOption):
                if option.model_id == model_id:
                    return index
            elif option == model_id:
                return index
        return -1

    def update_cost_estimate(self, *_args):
        """Display the estimated image generation cost."""
        if not hasattr(self, "cost_label"):
            return

        option = self.selected_model_option()
        editing = option.edit_constraints is not None
        self.reference_group.setVisible(editing)
        self.reference_hint.setText(f"Up to {option.max_input_images} images. The first image is the base image.")
        for control in (
            self.negative_prompt_edit, self.style_combo, self.sizing_mode_combo, self.quality_combo,
            self.variants_spin, self.steps_spin, self.cfg_spin, self.seed_spin,
            self.hide_watermark_check, self.embed_exif_check,
        ):
            control.setEnabled(not editing)
        mode = self.sizing_mode_combo.currentData()
        self.width_spin.setEnabled(not editing and mode == SIZING_WIDTH_HEIGHT)
        self.height_spin.setEnabled(not editing and mode == SIZING_WIDTH_HEIGHT)
        self.aspect_ratio_combo.setEnabled(not editing and mode != SIZING_WIDTH_HEIGHT)
        self.resolution_combo.setEnabled(not editing and mode == SIZING_RESOLUTION_ASPECT)

        payload = self.edit_payload() if editing else self.generation_payload()
        cost = generation_cost_summary(option.pricing, payload)
        self.cost_label.setText(f"Estimated cost: {cost['display']}")

    def edit_payload(self):
        """Build the common Venice image edit fields without uploading images."""
        payload = {
            "modelId": self.selected_model(),
            "prompt": self.prompt_edit.toPlainText().strip(),
            "output_format": self.format_combo.currentText(),
            "safe_mode": self.safe_mode_check.isChecked(),
        }
        if self.enhance_prompt_check.isChecked():
            payload["enhance_prompt"] = True
        return payload

    def generation_payload(self):
        """Build a Venice /image/generate JSON payload from the form."""
        payload = {
            "model": self.selected_model(),
            "prompt": self.prompt_edit.toPlainText().strip(),
            "format": self.format_combo.currentText(),
            "return_binary": False,
            "variants": self.variants_spin.value(),
            "safe_mode": self.safe_mode_check.isChecked(),
            "hide_watermark": self.hide_watermark_check.isChecked(),
            "embed_exif_metadata": self.embed_exif_check.isChecked(),
            "steps": self.steps_spin.value(),
            "cfg_scale": self.cfg_spin.value(),
        }

        negative_prompt = self.negative_prompt_edit.toPlainText().strip()
        if negative_prompt:
            payload["negative_prompt"] = negative_prompt

        style = self.style_combo.currentData()
        if style:
            payload["style_preset"] = str(style)

        quality = self.quality_combo.currentText().strip().lower()
        if quality and quality != "default":
            payload["quality"] = quality

        seed = self.seed_spin.value()
        if seed:
            payload["seed"] = seed

        if self.enhance_prompt_check.isChecked():
            payload["enhance_prompt"] = True

        mode = self.sizing_mode_combo.currentData()
        if mode == SIZING_WIDTH_HEIGHT:
            payload["width"] = self.width_spin.value()
            payload["height"] = self.height_spin.value()
        elif mode == SIZING_ASPECT_RATIO:
            payload["aspect_ratio"] = self.aspect_ratio_combo.currentText()
        elif mode == SIZING_RESOLUTION_ASPECT:
            payload["aspect_ratio"] = self.aspect_ratio_combo.currentText()
            payload["resolution"] = self.resolution_combo.currentText()

        return payload

    def generate_image(self):
        """Validate input and start image generation."""
        if self.generation_thread:
            return

        api_key = self.api_key_edit.text().strip()
        output_dir, prefix = self.project_output()
        option = self.selected_model_option()
        editing = option.edit_constraints is not None
        payload = self.edit_payload() if editing else self.generation_payload()
        description = ""
        if self.description_check.isChecked():
            description = self.description_edit.toPlainText().strip()

        if not api_key:
            QMessageBox.warning(self, "Missing API key", "Enter your Venice AI API key first.")
            return
        if not option.model_id:
            QMessageBox.warning(self, "Missing model", "Choose or enter a Venice image model first.")
            return
        if not payload["prompt"]:
            QMessageBox.warning(self, "Missing prompt", "Enter an image prompt first.")
            return
        if not output_dir:
            QMessageBox.warning(self, "Missing output directory", "Choose an output directory first.")
            return

        if "/" in prefix or chr(92) in prefix:
            QMessageBox.warning(self, "Invalid filename prefix", "Enter a filename prefix without path separators.")
            return

        endpoint = IMAGE_GENERATE_URL
        reference_paths = []
        if editing:
            try:
                payload["prompt"], reference_paths = self.edit_inputs(payload["prompt"])
                if not reference_paths:
                    raise ValueError("Add at least one reference image or a character with an image.")
                if len(reference_paths) > option.max_input_images:
                    raise ValueError(f"{option.model_id} accepts up to {option.max_input_images} input images.")
                prompt_limit = option.edit_constraints.get("promptCharacterLimit")
                if prompt_limit and len(payload["prompt"]) > prompt_limit:
                    raise ValueError(f"The prompt and character descriptions exceed {prompt_limit} characters.")
            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(self, "Invalid image edit request", str(exc))
                return
            endpoint = IMAGE_EDIT_URL if len(reference_paths) == 1 else IMAGE_MULTI_EDIT_URL

        parameters = dict(payload)
        if editing:
            parameters["reference_files"] = [str(path) for path in reference_paths]
        self.active_generation_log = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "model": option.model_id,
            "parameters": parameters,
            "estimated_cost": generation_cost_summary(option.pricing, payload),
            "output_dir": output_dir,
        }

        self.set_generating(True)
        self.progress.setRange(0, 0)
        self.status_label.setText("Generating image...")

        self.generation_thread = QThread(self)
        self.generation_worker = ImageGenerationWorker(
            api_key,
            payload,
            output_dir,
            prefix,
            self.format_combo.currentText(),
            description,
            reference_paths,
            endpoint,
        )
        self.generation_worker.moveToThread(self.generation_thread)
        self.generation_thread.started.connect(self.generation_worker.run)
        self.generation_worker.finished.connect(self.generation_finished)
        self.generation_worker.failed.connect(self.generation_failed)
        self.generation_worker.finished.connect(self.generation_thread.quit)
        self.generation_worker.failed.connect(self.generation_thread.quit)
        self.generation_thread.finished.connect(self.generation_worker.deleteLater)
        self.generation_thread.finished.connect(self.generation_thread.deleteLater)
        self.generation_thread.finished.connect(self.clear_generation_worker)
        self.generation_thread.start()

    def generation_finished(self, paths, enhanced_prompt):
        """Handle successful image generation."""
        new_paths = list(paths)
        self.generated_paths.extend(new_paths)

        first_new_row = self.output_list.count()
        self.output_list.blockSignals(True)
        self.output_list.addItems(new_paths)
        self.output_list.blockSignals(False)

        if new_paths:
            self.output_list.setCurrentRow(first_new_row)
            self.output_list.scrollToItem(self.output_list.item(first_new_row))

        log_path = None
        log_error = None
        if self.active_generation_log and new_paths:
            try:
                entry = dict(self.active_generation_log)
                entry["enhanced_prompt"] = enhanced_prompt
                entry["generated_files"] = new_paths
                log_path = append_generation_log(entry["output_dir"], entry)
            except OSError as exc:
                log_error = str(exc)

        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.open_output_button.setEnabled(bool(self.output_list.currentItem()))
        self.set_generating(False)

        message = f"Saved {len(new_paths)} image file(s)."
        if log_path:
            message += f" Log: {log_path}"
        if enhanced_prompt:
            message += " Enhanced prompt returned in the response headers."
        if log_error:
            message += " Log write failed."
        self.status_label.setText(message)
        if log_error:
            QMessageBox.warning(self, "Log write failed", log_error)

    def generation_failed(self, message):
        """Display image generation errors."""
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.set_generating(False)
        self.status_label.setText("Generation failed.")
        QMessageBox.critical(self, "Generation failed", message)

    def clear_generation_worker(self):
        """Clear finished generation worker references."""
        self.generation_thread = None
        self.generation_worker = None
        self.active_generation_log = None

    def preview_selected_image(self, _row=None):
        """Preview the selected generated image."""
        item = self.output_list.currentItem()
        if not item:
            self.preview_label.setText("Generated image preview")
            self.show_metadata("")
            self.open_output_button.setEnabled(False)
            return

        path = item.text()
        previewed = self.display_image(path)
        if not previewed and Path(path).suffix.lower() in VIDEO_EXTENSIONS:
            self.preview_label.setText(f"Video selected:\n{path}")
            self.open_output_button.setEnabled(Path(path).is_file())
        self.show_metadata(embedded_file_metadata(path))

    def show_metadata(self, metadata):
        """Show the embedded-metadata field only when metadata is present."""
        self.metadata_edit.setPlainText(metadata)
        visible = bool(metadata)
        self.metadata_label.setVisible(visible)
        self.metadata_edit.setVisible(visible)

    def display_image(self, image_path):
        """Load an image path into the preview."""
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            self.preview_label.setText(f"Could not preview:\n{image_path}")
            self.open_output_button.setEnabled(False)
            return False

        scaled = pixmap.scaled(
            self.preview_label.size(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.preview_label.setPixmap(scaled)
        self.open_output_button.setEnabled(True)
        return True

    def open_selected_image(self):
        """Open the selected generated image with the desktop handler."""
        item = self.output_list.currentItem()
        if not item:
            return
        self.open_output_item(item)

    def open_output_item(self, item, *_args):
        """Open a generated file with its operating-system default viewer."""
        path = Path(item.text())
        if not path.is_file():
            QMessageBox.warning(self, "Missing file", f"The selected file does not exist:\n{path}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            QMessageBox.warning(self, "Open failed", f"Could not open the selected file:\n{path}")

    def restore_settings(self):
        """Restore generation controls saved by the previous session."""
        settings = self.settings
        group = FORM_SETTINGS_GROUP

        text_controls = {
            "model": self.model_combo,
            "prompt": self.prompt_edit,
            "negative_prompt": self.negative_prompt_edit,
            "description": self.description_edit,
            "filename_prefix": self.filename_prefix_edit,
        }
        for name, control in text_controls.items():
            value = settings.value(f"{group}/{name}", None)
            if value is None:
                continue
            if isinstance(control, QTextEdit):
                control.setPlainText(str(value))
            elif isinstance(control, QComboBox):
                control.setCurrentText(str(value))
            else:
                control.setText(str(value))

        combo_controls = {
            "sizing_mode": self.sizing_mode_combo,
            "aspect_ratio": self.aspect_ratio_combo,
            "resolution": self.resolution_combo,
            "format": self.format_combo,
            "quality": self.quality_combo,
        }
        for name, control in combo_controls.items():
            value = settings.value(f"{group}/{name}", None)
            if value is None:
                continue
            index = control.findData(value) if name == "sizing_mode" else control.findText(str(value))
            if index >= 0:
                control.setCurrentIndex(index)

        spin_controls = {
            "width": self.width_spin,
            "height": self.height_spin,
            "variants": self.variants_spin,
            "steps": self.steps_spin,
            "cfg": self.cfg_spin,
            "seed": self.seed_spin,
        }
        for name, control in spin_controls.items():
            value = settings.value(f"{group}/{name}", None)
            if value is not None:
                control.setValue(int(value))

        check_controls = {
            "use_description": self.description_check,
            "safe_mode": self.safe_mode_check,
            "hide_watermark": self.hide_watermark_check,
            "enhance_prompt": self.enhance_prompt_check,
            "embed_exif": self.embed_exif_check,
        }
        for name, control in check_controls.items():
            control.setChecked(settings.value(f"{group}/{name}", control.isChecked(), bool))

        geometry = settings.value(WINDOW_GEOMETRY_SETTING)
        if geometry is not None:
            self.restoreGeometry(geometry)
        state = settings.value(WINDOW_STATE_SETTING)
        if state is not None:
            self.restoreState(state)

    def save_settings(self):
        """Persist generation controls and window state."""
        settings = self.settings
        group = FORM_SETTINGS_GROUP
        values = {
            "model": self.selected_model(),
            "style": self.style_combo.currentData() or "",
            "prompt": self.prompt_edit.toPlainText(),
            "negative_prompt": self.negative_prompt_edit.toPlainText(),
            "description": self.description_edit.toPlainText(),
            "filename_prefix": self.standalone_output[1] if self.standalone_output else self.filename_prefix_edit.text(),
            "sizing_mode": self.sizing_mode_combo.currentData(),
            "width": self.width_spin.value(),
            "height": self.height_spin.value(),
            "aspect_ratio": self.aspect_ratio_combo.currentText(),
            "resolution": self.resolution_combo.currentText(),
            "format": self.format_combo.currentText(),
            "quality": self.quality_combo.currentText(),
            "variants": self.variants_spin.value(),
            "steps": self.steps_spin.value(),
            "cfg": self.cfg_spin.value(),
            "seed": self.seed_spin.value(),
            "use_description": self.description_check.isChecked(),
            "safe_mode": self.safe_mode_check.isChecked(),
            "hide_watermark": self.hide_watermark_check.isChecked(),
            "enhance_prompt": self.enhance_prompt_check.isChecked(),
            "embed_exif": self.embed_exif_check.isChecked(),
        }
        for name, value in values.items():
            settings.setValue(f"{group}/{name}", value)
        settings.setValue(WINDOW_GEOMETRY_SETTING, self.saveGeometry())
        settings.setValue(WINDOW_STATE_SETTING, self.saveState())
        settings.setValue(WINDOW_MAXIMIZED_SETTING, self.isMaximized())
        settings.sync()

    def set_generating(self, generating):
        """Enable or disable controls while generation is running."""
        for action in self.project_actions:
            action.setEnabled(not generating)
        self.generate_button.setEnabled(not generating)
        self.refresh_button.setEnabled(not generating and self.metadata_thread is None)
        self.open_output_button.setEnabled(False if generating else bool(self.output_list.currentItem()))

    def closeEvent(self, event):
        """Prevent closing while generation is active."""
        if self.generation_thread:
            QMessageBox.warning(
                self,
                "Generation in progress",
                "Wait for image generation to finish before closing.",
            )
            event.ignore()
            return
        if self.metadata_thread:
            QMessageBox.warning(
                self,
                "Metadata refresh in progress",
                "Wait for image model refresh to finish before closing.",
            )
            event.ignore()
            return
        if not self.confirm_project_change():
            event.ignore()
            return
        self.save_settings()
        super().closeEvent(event)


def main():
    """Run the Venice AI image-generation GUI."""
    app = QApplication(sys.argv)
    window = ImageGenerationWindow()
    if window.settings.value(WINDOW_MAXIMIZED_SETTING, True, bool):
        window.showMaximized()
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
