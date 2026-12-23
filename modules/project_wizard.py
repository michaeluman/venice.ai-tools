"""Qt pages for creating a video project and choosing renderer settings."""

import re
from pathlib import Path

from bs4 import BeautifulSoup
from markdown import markdown
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QWizard, QWizardPage,
)

from modules.music_video import normalize_caption_text
from modules.slideshow_project import DEFAULT_TEXT_MODEL, TextImageModel
from modules.video_project import (
    loose_project_assets, new_project_paths, plan_scene_durations, probe_audio_duration,
    project_slug, supported_scene_durations,
)

MODEL_KIND_LABELS = {
    "reference": "Reference-to-video",
    "text": "Text-to-video",
    "image": "Image-to-video",
}
LYRICS_FILE_FILTER = "Lyrics (*.txt *.md *.markdown)"


class OrganizeProjectDialog(QDialog):
    """Let the user review and override destinations before moving project resources."""

    def __init__(self, parent, paths, assets, missing):
        super().__init__(parent)
        self.setWindowTitle("Organize Project Files")
        self.resize(820, 460)
        layout = QVBoxLayout(self)
        location = QLabel(str(paths.root))
        location.setTextFormat(Qt.PlainText)
        location.setWordWrap(True)
        layout.addWidget(location)
        instructions = QLabel("Review each suggested destination. Choose Leave in place to skip a file. "
                              "Existing filenames are preserved using numeric suffixes if needed.")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        if missing:
            folders = ", ".join(path.relative_to(paths.root).as_posix() + "/" for path in missing)
            label = QLabel(f"Folders to create: {folders}")
            label.setWordWrap(True)
            layout.addWidget(label)

        self.destinations = {}
        self.table = QTableWidget(len(assets), 2)
        self.table.setHorizontalHeaderLabels(["Current location", "Destination folder"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        for row, (source, suggested) in enumerate(sorted(assets.items())):
            name = source.relative_to(paths.root).as_posix()
            item = QTableWidgetItem(name)
            item.setToolTip(name)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, item)
            choice = QComboBox()
            choice.addItem("Leave in place", None)
            for directory in paths.resource_directories:
                if directory in (paths.characters, paths.character_images):
                    continue
                choice.addItem(directory.relative_to(paths.root).as_posix() + "/", str(directory))
            choice.setCurrentIndex(choice.findData(str(suggested)))
            self.table.setCellWidget(row, 1, choice)
            self.destinations[source] = choice
        if assets:
            layout.addWidget(self.table)
        else:
            layout.addWidget(QLabel("No misplaced files found."))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Organize Project")
        buttons.button(QDialogButtonBox.Cancel).setText("Skip")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_destinations(self):
        """Return only the files the user chose to relocate."""
        return {source: Path(choice.currentData()) for source, choice in self.destinations.items()
                if choice.currentData() is not None}


def read_lyrics_file(path):
    """Read UTF-8 lyrics and clean Markdown without joining distinct lyric lines."""
    path = Path(path).expanduser()
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() not in {".md", ".markdown"}:
        return text

    # Match both **Label:** and **Label**: at the start of a line.
    metadata_line = (
        r"^[ \t]*(?:[-+*][ \t]+)?(\*\*|__)[^:\n*_]+"
        r"(?::[ \t]*\1|\1[ \t]*:)[^\n]*\n?"
    )
    text = re.sub(metadata_line, "", text, flags=re.MULTILINE)
    text = re.sub(r"\\+[ \t]*$", "", text, flags=re.MULTILINE)
    html = markdown(text, extensions=["nl2br", "fenced_code"])
    html = re.sub(r"<br\s*/?>\n?", "\n", html, flags=re.IGNORECASE)
    document = BeautifulSoup(html, "html.parser")
    for heading in document.find_all(re.compile(r"^h[1-6]$")):
        heading.decompose()
    for paragraph in document.find_all("p"):
        paragraph.append("\n")

    direction = r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]"
    lyrics = re.sub(rf"^[ \t]*{direction}[ \t]*$\n?", "", document.get_text(), flags=re.MULTILINE)
    lyrics = re.sub(direction, "", lyrics)
    lyrics = "\n".join(" ".join(line.split()) for line in lyrics.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", lyrics).strip()


class RendererOptions(QWidget):
    """Display resolution, aspect ratio, and segment limits for a video model."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.resolution = QComboBox()
        self.aspect_ratio = QComboBox()
        self.segment = QComboBox()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Generation resolution", self.resolution)
        form.addRow("Aspect ratio", self.aspect_ratio)
        form.addRow("Maximum segment length", self.segment)
        for combo in (self.resolution, self.aspect_ratio, self.segment):
            combo.activated.connect(self.changed)

    def set_model(self, option, preferences=None):
        """Populate current capabilities and display any previously saved values."""
        preferences = preferences or {}
        durations = supported_scene_durations(option) if option else ()
        choices = (
            (self.resolution, "resolution", option.resolutions if option else (), "1080p"),
            (self.aspect_ratio, "aspect_ratio", option.aspect_ratios if option else (), "16:9"),
            (self.segment, "max_scene_seconds", tuple(reversed(durations)), max(durations, default=None)),
        )
        for combo, key, values, preferred in choices:
            combo.clear()
            for value in values:
                combo.addItem(f"{value} seconds" if combo is self.segment else str(value), value)
            if not values:
                combo.addItem("Model default", None)
            selected = preferences.get(key)
            if selected is not None and combo.findData(selected) < 0:
                label = f"{selected} seconds" if combo is self.segment else str(selected)
                combo.addItem(f"{label} (saved)", selected)
            if selected is None:
                selected = preferred if preferred in values else combo.itemData(0)
            combo.setCurrentIndex(combo.findData(selected))
            combo.setEnabled(combo.count() > 1)

    def settings(self):
        """Return the project's current renderer values."""
        return {
            "resolution": self.resolution.currentData(),
            "aspect_ratio": self.aspect_ratio.currentData(),
            "max_scene_seconds": self.segment.currentData(),
        }


class TitleVideoOptions(QWidget):
    """Choose a text-to-video model and one of its advertised title lengths."""

    def __init__(self):
        super().__init__()
        self.model = QComboBox()
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setMinimumContentsLength(22)
        self.duration = QComboBox()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Title video model", self.model)
        form.addRow("Title duration", self.duration)
        self.model.currentIndexChanged.connect(lambda _: self._set_durations())
        self.set_models([])

    def set_models(self, models, model_id=None, duration=None):
        """Refresh available text models and preserve the saved selection."""
        if model_id is None:
            model_id, _ = self.model.currentData() or ("", None)
            duration = self.duration.currentData()
        self.model.blockSignals(True)
        self.model.clear()
        selected = -1
        for option, kind in models:
            if kind == "text" and supported_scene_durations(option):
                self.model.addItem(option.label, (option.model_id, option))
                if option.model_id == model_id:
                    selected = self.model.count() - 1
        if model_id and selected < 0:
            self.model.addItem(f"{model_id} (saved)", (model_id, None))
            selected = self.model.count() - 1
        if not self.model.count():
            self.model.addItem("Refresh Models to find a text-to-video model", ("", None))
        self.model.setCurrentIndex(max(selected, 0))
        self.model.blockSignals(False)
        self._set_durations(duration)

    def selection(self):
        """Return the model ID, live model metadata, and selected duration."""
        model_id, option = self.model.currentData()
        return model_id, option, self.duration.currentData()

    def _set_durations(self, preferred=None):
        _, option = self.model.currentData()
        durations = supported_scene_durations(option) if option else ()
        self.duration.clear()
        for seconds in durations:
            self.duration.addItem(f"{seconds} seconds", seconds)
        if preferred and preferred not in durations:
            self.duration.addItem(f"{preferred} seconds (saved)", preferred)
        if not self.duration.count():
            self.duration.addItem("Choose a title video model", None)
        if preferred:
            self.duration.setCurrentIndex(self.duration.findData(preferred))
        elif 5 in durations:
            self.duration.setCurrentIndex(self.duration.findData(5))


class TitleImageOptions(QComboBox):
    """Choose a text-to-image title model, including a previously saved selection."""

    def __init__(self):
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(22)
        self.set_models([])

    def set_models(self, models, model_id=None):
        """Refresh the image catalog while retaining the current or saved model ID."""
        if model_id is None:
            model_id, _ = self.currentData() or (DEFAULT_TEXT_MODEL, None)
        model_id = model_id or DEFAULT_TEXT_MODEL
        models = models or [TextImageModel(DEFAULT_TEXT_MODEL, "Venice SD3.5")]
        previous = self.blockSignals(True)
        self.clear()
        selected = -1
        for option in models:
            self.addItem(f"{option.name} ({option.model_id})", (option.model_id, option))
            if option.model_id == model_id:
                selected = self.count() - 1
        if selected < 0:
            self.addItem(f"{model_id} (saved; refresh models)", (model_id, None))
            selected = self.count() - 1
        self.setCurrentIndex(selected)
        self.blockSignals(previous)

    def selection(self):
        """Return the selected model ID and its available generation metadata."""
        return self.currentData()


class _PathField(QWidget):
    """A path field with a file or directory picker."""

    def __init__(self, title, filters=None):
        super().__init__()
        self.edit = QLineEdit()
        self.title = title
        self.filters = filters
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(browse)

    def text(self):
        """Return the entered path with surrounding whitespace removed."""
        return self.edit.text().strip()

    def _browse(self):
        wizard = self.window()
        name = wizard.name.text()
        initial = self.text() or wizard.parent_folder.text()
        if self.filters and not self.text() and name.strip():
            try:
                paths, _ = new_project_paths(wizard.parent_folder.text(), name)
                if paths.root.is_dir():
                    initial = str(paths.root)
            except (OSError, ValueError, RuntimeError):
                pass
        if self.filters:
            path, _ = QFileDialog.getOpenFileName(self, self.title, initial, self.filters)
        else:
            path = QFileDialog.getExistingDirectory(self, self.title, initial)
        if path:
            self.edit.setText(path)


class NewProjectWizard(QWizard):
    """Collect project location, renderer settings, and optional media."""

    refresh_requested = Signal()

    def __init__(self, parent, parent_folder, default_model, create_project):
        super().__init__(parent)
        self.setWindowTitle("New Video Project")
        self.setButtonText(QWizard.WizardButton.FinishButton, "Create Project")
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.resize(700, 530)
        self.default_model = default_model
        self.create_project = create_project
        self.loading_models = False

        self.location_page = QWizardPage()
        self.location_page.setTitle("Project location")
        self.parent_folder = _PathField("Choose Parent Directory")
        self.parent_folder.edit.setText(parent_folder)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Enter project name")
        self.folder_preview = QLabel()
        self.folder_preview.setTextFormat(Qt.PlainText)
        self.folder_preview.setWordWrap(True)
        location = QFormLayout(self.location_page)
        location.addRow("Parent directory", self.parent_folder)
        location.addRow("Project name", self.name)
        location.addRow("Project folder", self.folder_preview)
        self.parent_folder.edit.textChanged.connect(self._update_folder_preview)
        self.name.textChanged.connect(self._update_folder_preview)
        self.addPage(self.location_page)

        self.style_page = QWizardPage()
        self.style_page.setTitle("Overall video style")
        self.style = QPlainTextEdit()
        self.style.setPlaceholderText("Enter a short description of video to generate.")
        QVBoxLayout(self.style_page).addWidget(self.style)
        self.addPage(self.style_page)

        self.renderer_page = QWizardPage()
        self.renderer_page.setTitle("Video renderer")
        self.model = QComboBox()
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setMinimumContentsLength(22)
        self.renderer = RendererOptions()
        self.model_note = QLabel()
        self.model_note.setWordWrap(True)
        self.model_note.setTextFormat(Qt.PlainText)
        self.refresh = QPushButton("Refresh Models…")
        self.refresh.clicked.connect(self.refresh_requested)
        renderer = QFormLayout(self.renderer_page)
        renderer.addRow("Video model", self.model)
        renderer.addRow(self.renderer)
        renderer.addRow(self.model_note)
        renderer.addRow(self.refresh)
        self.addPage(self.renderer_page)

        self.media_page = QWizardPage()
        self.media_page.setTitle("Project media")
        self.source = QComboBox()
        self.source.addItem("Generate from the first scene during rendering", "generate")
        self.source.addItem("Use an existing image", "file")
        filters = "Images (*.png *.jpg *.jpeg *.webp)"
        self.opening = _PathField("Choose Starting Image", filters)
        self.opening_note = QLabel("Generating the starting image uses a separate Venice image request.")
        self.opening_note.setWordWrap(True)
        self.title_enabled = QCheckBox("Add an opening title card")
        self.title_source = QComboBox()
        self.title_source.addItem("Still image", "image")
        self.title_source.addItem("Generate a video", "generate")
        self.title_video = TitleVideoOptions()
        self.title_image_model = TitleImageOptions()
        self.title_prompt = QPlainTextEdit()
        self.title_prompt.setReadOnly(True)
        self.title_prompt.setMaximumHeight(74)
        self.title_prompt.setPlaceholderText("Enter a description on the Overall video style page.")
        self.title = _PathField("Choose Title Image", filters)
        self.title.edit.setPlaceholderText("Leave blank to generate from the overall video style")
        self.title_duration = QSpinBox()
        self.title_duration.setRange(5, 10)
        self.title_duration.setSuffix(" seconds")
        self.title_caption = QPlainTextEdit()
        self.title_caption.setPlaceholderText("Press Enter for another centered line")
        self.title_caption.setMaximumHeight(80)
        self.soundtrack = _PathField("Choose Soundtrack", "Audio (*.mp3 *.wav)")
        self.soundtrack.edit.setPlaceholderText("Optional MP3 or WAV")
        self.lyrics = _PathField("Choose Lyrics File", LYRICS_FILE_FILTER)
        self.lyrics.edit.setPlaceholderText("Optional text or Markdown file")
        self.strip_audio = QCheckBox("Remove audio from generated clips")
        self.strip_audio.setChecked(True)
        self.media = QFormLayout(self.media_page)
        self.media.addRow("Starting image", self.source)
        self.media.addRow("Image file", self.opening)
        self.media.addRow(self.opening_note)
        self.media.addRow(self.title_enabled)
        self.media.addRow("Title card source", self.title_source)
        self.media.addRow("Title image", self.title)
        self.media.addRow("Title image model", self.title_image_model)
        self.media.addRow("Title duration", self.title_duration)
        self.media.addRow(self.title_video)
        self.media.addRow("Title prompt", self.title_prompt)
        self.media.addRow("Title caption (optional)", self.title_caption)
        self.media.addRow("Soundtrack", self.soundtrack)
        self.media.addRow("Lyrics file", self.lyrics)
        self.media.addRow(self.strip_audio)
        self.source.currentIndexChanged.connect(self._update_media)
        self.title_enabled.toggled.connect(self._update_media)
        self.title_source.currentIndexChanged.connect(self._update_media)
        self.title.edit.textChanged.connect(self._update_media)
        self.style.textChanged.connect(self._update_title_prompt)
        self.model.currentIndexChanged.connect(self._model_changed)
        self.addPage(self.media_page)
        self.set_models([])

    def set_models(self, models, message=""):
        """Show available models, keeping the selected model and its settings when possible."""
        current = self.model.currentData()
        previous_id = current[0].model_id if current else self.default_model.model_id
        settings = self.renderer.settings() if current and self.model.count() else {}
        self.model.blockSignals(True)
        self.model.clear()
        for option, kind in models or [(self.default_model, "reference")]:
            self.model.addItem(f"{option.label} [{MODEL_KIND_LABELS[kind]}]", (option, kind))
            if option.model_id == previous_id:
                self.model.setCurrentIndex(self.model.count() - 1)
        self.model.blockSignals(False)
        option, _ = self.model.currentData()
        if models:
            allowed = {
                "resolution": option.resolutions, "aspect_ratio": option.aspect_ratios,
                "max_scene_seconds": supported_scene_durations(option),
            }
            settings = {
                key: value for key, value in settings.items()
                if value in allowed[key]
            }
        self.renderer.set_model(option, settings if option.model_id == previous_id else {})
        self.title_video.set_models(models)
        self.model_note.setText(message or ("" if models else "Refresh Models to choose from the live Venice catalog."))
        self._update_media()

    def set_image_models(self, models):
        """Refresh text-to-image choices for generated still title cards."""
        self.title_image_model.set_models(models)

    def set_loading(self, loading):
        """Reflect the status of an in-flight catalog request."""
        self.loading_models = loading
        self.refresh.setDisabled(loading)
        if loading:
            self.model_note.setText("Loading models…")

    def validateCurrentPage(self):
        """Validate each page and save the project only when the wizard finishes."""
        try:
            if self.currentPage() is self.location_page:
                new_project_paths(self.parent_folder.text(), self.name.text())
            if self.currentPage() is self.renderer_page and self.loading_models:
                return False
            if self.currentPage() is self.media_page:
                return self._finish_project()
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Cannot create project", str(exc))
            return False
        return True

    def _update_folder_preview(self):
        try:
            if not self.parent_folder.text():
                self.folder_preview.clear()
                return
            root = Path(self.parent_folder.text()).expanduser() / project_slug(self.name.text())
            self.folder_preview.setText(str(root))
        except (OSError, RuntimeError, ValueError):
            self.folder_preview.clear()

    def _model_changed(self):
        option, _ = self.model.currentData()
        self.renderer.set_model(option)
        self._update_media()

    def _update_title_prompt(self):
        self.title_prompt.setPlainText(self.style.toPlainText().strip())

    def _update_media(self):
        model = self.model.currentData()
        kind = model[1]
        self.media_page.setSubTitle({
            "image": "Choose how to supply the first frame. Each later scene starts from the preceding final frame.",
            "reference": "Choose recurring characters and their reference images in Scenes & Characters after setup.",
            "text": "Write scene prompts and character descriptions in Scenes & Characters after setup.",
        }[kind])
        opening_needed = kind == "image"
        choose_file = self.source.currentData() == "file"
        self.media.setRowVisible(self.source, opening_needed)
        self.media.setRowVisible(self.opening, opening_needed and choose_file)
        self.media.setRowVisible(self.opening_note, opening_needed and not choose_file)
        title_enabled = self.title_enabled.isChecked()
        generate_title = title_enabled and self.title_source.currentData() == "generate"
        self.media.setRowVisible(self.title_source, title_enabled)
        self.media.setRowVisible(self.title_caption, title_enabled)
        for widget in (self.title, self.title_duration):
            self.media.setRowVisible(widget, title_enabled and not generate_title)
        self.media.setRowVisible(self.title_image_model, title_enabled and not generate_title and not self.title.text())
        self.media.setRowVisible(self.title_video, generate_title)
        self.media.setRowVisible(self.title_prompt, title_enabled and (generate_title or not self.title.text()))

    def _finish_project(self):
        paths, project_file = new_project_paths(self.parent_folder.text(), self.name.text())
        option, kind = self.model.currentData()
        render_settings = self.renderer.settings()
        maximum = render_settings["max_scene_seconds"]
        durations = [duration for duration in supported_scene_durations(option) if duration <= maximum]
        opening = self.opening.text() if kind == "image" and self.source.currentData() == "file" else ""
        if kind == "image" and self.source.currentData() == "file":
            if not opening or not QImageReader(str(Path(opening).expanduser())).canRead():
                raise ValueError("Choose a readable starting image or select automatic generation.")
        style = self.style.toPlainText().strip()
        title_enabled = self.title_enabled.isChecked()
        title_source = self.title_source.currentData() if title_enabled else "none"
        title_image = ""
        title_model = ""
        title_image_model = ""
        title_duration = self.title_duration.value()
        if title_source == "generate":
            title_model, title_option, title_duration = self.title_video.selection()
            if title_option is None or title_duration not in supported_scene_durations(title_option):
                raise ValueError("Choose a current text-to-video model and title duration.")
            if not style:
                raise ValueError("Enter an overall video style to use as the title video prompt.")
        elif title_enabled:
            title_image = self.title.text()
            if title_image:
                if not QImageReader(str(Path(title_image).expanduser())).canRead():
                    raise ValueError("Choose a readable title image or clear the field to generate one.")
            else:
                if not style:
                    raise ValueError("Enter an overall video style to use as the title image prompt.")
                title_image_model, option_image = self.title_image_model.selection()
                if option_image is None:
                    raise ValueError("Refresh Models and choose an available title image model.")
                title_source = "generate_image"
        soundtrack = self.soundtrack.text()
        if soundtrack and Path(soundtrack).suffix.lower() not in {".mp3", ".wav"}:
            raise ValueError("Choose an MP3 or WAV soundtrack.")
        audio_seconds = probe_audio_duration(Path(soundtrack).expanduser()) if soundtrack else 0.0
        lengths = plan_scene_durations(audio_seconds, durations) if soundtrack else [maximum]
        lyrics_file = self.lyrics.text()
        lyrics_text = read_lyrics_file(lyrics_file) if lyrics_file else ""
        existing = loose_project_assets(paths)
        if existing and QMessageBox.question(
            self, "Organize existing files?",
            f"Move {len(existing)} loose media and metadata files in this folder into the new project's subfolders?",
            QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Ok:
            return False
        data = {
            "version": 2,
            "project_name": self.name.text().strip(),
            "output_directory": str(paths.root),
            "audio_path": soundtrack,
            "audio_seconds": audio_seconds,
            "remove_generated_audio": self.strip_audio.isChecked(),
            "video_model": option.model_id,
            "video_model_kind": kind,
            "render_settings": render_settings,
            "starting_image_path": opening,
            "overall_style": style,
            "scenes": [{"number": index, "duration_seconds": length} for index, length in enumerate(lengths, 1)],
            "music_video": {
                "lyrics_text": lyrics_text,
                "title_source": title_source,
                "title_video_model": title_model,
                "title_image_model": title_image_model,
                "title_image_path": title_image,
                "title_duration_seconds": title_duration,
                "title_caption": normalize_caption_text(self.title_caption.toPlainText()) if title_enabled else "",
            },
        }
        self.create_project(paths, project_file, data, bool(existing))
        return True
