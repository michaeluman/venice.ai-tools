#!/usr/bin/env python3
"""Edit and render soundtrack-driven still-image video projects with Venice AI."""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QSettings, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QActionGroup, QDesktopServices, QFont, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFontComboBox, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from modules.image_edit import EditImage, EditModel
from modules.music_video import OperationCancelled, TITLE_CAPTION_POSITIONS, parse_srt, validate_cues
from modules.project_wizard import read_lyrics_file
from modules.qt_window import fit_window_to_available_screen
from modules.qt_theme import theme_palette
from modules.slideshow_project import (
    ASPECT_RATIOS, DEFAULT_REFERENCE_MODEL, DEFAULT_TEXT_MODEL, FPS, PROJECT_SUFFIX, TRANSITIONS,
    Slide, SlideshowProject, TextImageModel, fetch_image_models, generate_still,
    frame_size, image_plan, plan_slides, prepare_music, render_slideshow, timeline_frames,
    title_plan, usable_image, validate_still_request,
)
from modules.title_preview import StillTitlePreview
from modules.tts import get_venice_api_key
from modules.video_project import load_project_characters, probe_audio_duration

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp)"
PROJECT_FILTER = f"Slideshow projects (*{PROJECT_SUFFIX});;JSON files (*.json)"


class MediaWorker(QThread):
    """Execute a single background media operation with cancellation and progress."""

    progress = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.cancel_event = threading.Event()

    def run(self):
        """Execute the operation and relay its outcome to the main thread."""
        try:
            self.succeeded.emit(self.operation(self.cancel_event, self.progress.emit))
        except OperationCancelled as exc:
            self.cancelled.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")

    def request_cancel(self):
        """Signal the operation to stop at its next safe cancellation point."""
        self.cancel_event.set()


class ImagePreview(QLabel):
    """Display a selected or generated still, preserving its aspect ratio."""

    def __init__(self):
        super().__init__("No image selected or generated")
        self.pixmap_source = QPixmap()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(220, 160)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: #202124; color: #d1d5db; border: 1px solid #666;")
        self.setWordWrap(True)

    def set_path(self, path):
        """Load a still or reset the preview if it is missing."""
        self.pixmap_source = QPixmap()
        if path and Path(path).is_file():
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            self.pixmap_source = QPixmap.fromImage(reader.read())
        self._update_image()

    def resizeEvent(self, event):
        """Scale the current preview to the available area."""
        super().resizeEvent(event)
        self._update_image()

    def _update_image(self):
        if self.pixmap_source.isNull():
            self.clear()
            self.setText("No image selected or generated")
        else:
            self.setPixmap(self.pixmap_source.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))


def button(label, callback):
    """Create a push button connected to its action."""
    widget = QPushButton(label)
    widget.clicked.connect(callback)
    return widget


def row(*widgets):
    """Place related controls in a compact horizontal layout."""
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def spin(minimum, maximum, decimals=2, suffix=" s"):
    """Create a decimal duration or numeric setting input."""
    widget = QDoubleSpinBox()
    widget.setRange(minimum, maximum)
    widget.setDecimals(decimals)
    widget.setSuffix(suffix)
    return widget


def combo(options):
    """Create a choice widget containing display labels and stored values."""
    widget = QComboBox()
    for label, value in options:
        widget.addItem(label, value)
    return widget


def choose(widget, value):
    """Select a saved combo value, retaining model IDs missing from the live list."""
    index = widget.findData(value)
    if index < 0:
        widget.addItem(str(value), value)
        index = widget.count() - 1
    widget.setCurrentIndex(index)


def plain(placeholder="", height=100):
    """Create a multi-line plain-text editor."""
    widget = QPlainTextEdit()
    widget.setPlaceholderText(placeholder)
    widget.setMinimumHeight(height)
    return widget


def scroll_panel(layout):
    """Return a resizable scroll area containing a page layout."""
    body = QWidget()
    body.setLayout(layout)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(body)
    return scroll


class SlideshowWindow(QMainWindow):
    """Manage a portable slideshow project, its timed slides and final video."""

    def __init__(self, project_path=None):
        super().__init__()
        self.setWindowTitle("Venice AI Music Slideshow")
        self.resize(1150, 840)
        self.preferences = QSettings("VeniceAI", "MusicSlideshowProject")
        self.project = None
        self.selected_index = -1
        self.worker = None
        self.worker_callback = None
        self.api_key = get_venice_api_key()
        self.text_models = [TextImageModel(DEFAULT_TEXT_MODEL, DEFAULT_TEXT_MODEL)]
        self.edit_models = [EditModel(DEFAULT_REFERENCE_MODEL, DEFAULT_REFERENCE_MODEL)]
        self.characters = []
        self.updating = False
        self._build_ui()
        self.set_theme(self.preferences.value("appearance/theme", "light", type=str))
        fit_window_to_available_screen(self, center=True)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(300)
        self.preview_timer.timeout.connect(self._refresh_previews)
        for widget in (self.overall_style, self.slide_prompt, self.title_prompt, self.title_caption):
            widget.textChanged.connect(self._schedule_preview)
        for widget in (self.text_model, self.ref_model, self.aspect, self.sizing, self.image_resolution,
                       self.slide_mode, self.title_alignment, self.video_resolution):
            widget.currentIndexChanged.connect(self._schedule_preview)
        self.character_list.itemChanged.connect(self._schedule_preview)
        self.title_enabled.toggled.connect(self._schedule_preview)
        self.font.currentFontChanged.connect(self._schedule_preview)
        self.font_size.valueChanged.connect(self._schedule_preview)
        self._enable_project(False)
        if project_path:
            self._guard(lambda: self._open_project(project_path))

    def _build_ui(self):
        central = QWidget()
        layout = QVBoxLayout(central)
        self.setCentralWidget(central)
        self.new_button = button("New Project", self._new_project)
        self.open_button = button("Open Project", self._choose_project)
        self.save_button = button("Save Project", lambda: self._guard(self._save))
        self.folder_button = button("Open Folder", self._open_folder)
        layout.addLayout(row(self.new_button, self.open_button, self.save_button, self.folder_button))
        self.project_label = QLabel("Create or open a slideshow project to begin.")
        self.project_label.setWordWrap(True)
        layout.addWidget(self.project_label)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tabs.addTab(self._project_page(), "Soundtrack && Style")
        self.tabs.addTab(self._slides_page(), "Slides")
        self.tabs.addTab(self._music_page(), "Lyrics && Subtitles")
        self.tabs.addTab(self._render_page(), "Title && Render")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        layout.addWidget(self.log)
        self.cancel_button = button("Cancel Operation", self._cancel)
        self.cancel_button.setEnabled(False)
        layout.addWidget(self.cancel_button)
        menu = self.menuBar().addMenu("File")
        self.file_actions = []
        for label, callback, shortcut in (("New Project", self._new_project, "Ctrl+N"),
                                          ("Open Project…", self._choose_project, "Ctrl+O"),
                                          ("Save Project", lambda: self._guard(self._save), "Ctrl+S")):
            action = menu.addAction(label, callback)
            action.setShortcut(shortcut)
            self.file_actions.append(action)
        menu.addSeparator()
        menu.addAction("Quit", self.close, "Ctrl+Q")
        settings_menu = self.menuBar().addMenu("Settings")
        self.key_action = settings_menu.addAction("Venice API Key…", self._change_key)
        theme_menu = settings_menu.addMenu("Theme")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self.theme_actions = {}
        for theme in ("light", "dark"):
            action = theme_menu.addAction(theme.title())
            action.setCheckable(True)
            theme_group.addAction(action)
            action.triggered.connect(lambda _checked, value=theme: self.set_theme(value))
            self.theme_actions[theme] = action

    def set_theme(self, theme):
        """Apply and remember the selected application theme."""
        if theme not in self.theme_actions:
            theme = "light"
        app = QApplication.instance()
        app.setStyle("Fusion")
        app.setPalette(theme_palette(theme))
        self.theme_actions[theme].setChecked(True)
        self.preferences.setValue("appearance/theme", theme)
        self.preferences.sync()

    def _project_page(self):
        form = QFormLayout()
        self.audio = QLineEdit()
        self.audio.setReadOnly(True)
        form.addRow("Soundtrack", row(self.audio, button("Choose WAV / MP3…", self._choose_audio)))
        self.duration_label = QLabel("No soundtrack selected")
        form.addRow("Song duration", self.duration_label)
        self.interval = spin(0.1, 3600)
        form.addRow("Seconds per slide", row(self.interval, button("Build Slide Plan", lambda: self._guard(self._build_plan))))
        self.overall_style = plain("Visual style shared by all generated slides", 160)
        form.addRow("Overall visual style", self.overall_style)
        self.text_model = combo([(DEFAULT_TEXT_MODEL, DEFAULT_TEXT_MODEL)])
        self.ref_model = combo([(DEFAULT_REFERENCE_MODEL, DEFAULT_REFERENCE_MODEL)])
        form.addRow("Text-to-image model", self.text_model)
        form.addRow("Reference image model", self.ref_model)
        form.addRow("", button("Refresh Venice Models…", self._refresh_models))
        self.aspect = combo([(value, value) for value in ASPECT_RATIOS])
        form.addRow("Aspect ratio", self.aspect)
        self.sizing = combo([("Automatic", "auto"), ("Width and height (pixels)", "pixels"),
                             ("Aspect ratio", "aspect"), ("Aspect ratio + resolution", "resolution")])
        form.addRow("Image sizing method", self.sizing)
        self.image_resolution = combo([(value, value) for value in ("1K", "2K", "4K")])
        form.addRow("Image resolution tier (when supported)", self.image_resolution)
        note = QLabel("The slide plan covers the soundtrack. Edit individual prompts, durations and character references on the Slides page.")
        note.setWordWrap(True)
        form.addRow(note)
        return scroll_panel(form)

    def _slides_page(self):
        layout = QVBoxLayout()
        self.slide_summary = QLabel()
        layout.addWidget(self.slide_summary)
        splitter = QSplitter()
        side = QWidget()
        side_layout = QVBoxLayout(side)
        self.slide_list = QListWidget()
        self.slide_list.currentRowChanged.connect(self._select_slide)
        side_layout.addWidget(self.slide_list)
        side_layout.addLayout(row(button("Add", self._add_slide), button("Remove", self._remove_slide)))
        side_layout.addLayout(row(button("Move Up", lambda: self._move_slide(-1)),
                                  button("Move Down", lambda: self._move_slide(1))))
        splitter.addWidget(side)
        form = QFormLayout()
        self.slide_duration = spin(0.01, 7200)
        form.addRow("Duration", self.slide_duration)
        self.slide_mode = combo([("Automatic (use selected references)", "auto"),
                                 ("Text-to-image", "text"), ("Reference-to-image", "reference")])
        form.addRow("Generation mode", self.slide_mode)
        self.slide_prompt = plain("Describe this scene…", 110)
        self.slide_prompt.setMaximumHeight(175)
        form.addRow("Image prompt", self.slide_prompt)
        self.character_list = QListWidget()
        self.character_list.setMaximumHeight(130)
        form.addRow("Characters (global / project)", self.character_list)
        form.addRow("", button("Reload Character Library", self._reload_characters))
        form.addRow("", button("Character Editor…", self._open_character_editor))
        self.slide_image = QLineEdit()
        self.slide_image.setReadOnly(True)
        form.addRow("Local still (optional)", self.slide_image)
        form.addRow("", row(button("Choose Image…", self._choose_slide_image),
                            button("Clear", self._clear_slide_image)))
        splitter.addWidget(scroll_panel(form))
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        self.slide_preview = ImagePreview()
        preview_layout.addWidget(self.slide_preview, 1)
        self.slide_status = QLabel()
        self.slide_status.setWordWrap(True)
        preview_layout.addWidget(self.slide_status)
        preview_layout.addWidget(button("Generate / Regenerate Selected", self._generate_selected))
        preview_layout.addWidget(button("Generate Missing Images", self._generate_missing))
        splitter.addWidget(preview_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 2)
        splitter.setSizes([210, 490, 390])
        layout.addWidget(splitter, 1)
        self.slide_duration.valueChanged.connect(self._update_slide_description)
        self.slide_prompt.textChanged.connect(self._update_slide_description)
        panel = QWidget()
        panel.setLayout(layout)
        return panel

    def _music_page(self):
        form = QFormLayout()
        self.vocals = QLineEdit()
        self.vocals.setReadOnly(True)
        form.addRow("Vocal stem", self.vocals)
        form.addRow("", row(button("Extract Vocals", lambda: self._prepare_music("vocals")),
                            button("Import Vocal Stem…", self._choose_vocals)))
        self.whisper_model = combo([(value, value) for value in ("tiny", "base", "small", "medium", "large-v3")])
        form.addRow("Whisper model", self.whisper_model)
        self.lyrics = plain("Paste the song lyrics here or import the lyrics saved by Suno.", 210)
        form.addRow("Song lyrics", self.lyrics)
        form.addRow("", button("Import Lyrics…", self._import_lyrics))
        self.srt = plain("Generate or import an SRT. Times are relative to the start of the song.", 210)
        form.addRow("Song-relative SRT", self.srt)
        form.addRow("", row(button("Generate Subtitles", lambda: self._prepare_music("subtitles")),
                            button("Import SRT…", self._import_srt), button("Export SRT…", self._export_srt)))
        return scroll_panel(form)

    def _render_page(self):
        form = QFormLayout()
        self.title_enabled = QCheckBox("Include an opening still title card")
        form.addRow(self.title_enabled)
        self.title_image = QLineEdit()
        self.title_image.setReadOnly(True)
        form.addRow("Title image", self.title_image)
        form.addRow("", row(button("Choose Image…", self._choose_title_image),
                            button("Clear", self._clear_title_image)))
        form.addRow("", button("Generate / Regenerate Title", self._generate_title))
        self.title_prompt = plain("Describe the title-card background, or use the overall style", 70)
        self.title_prompt.setMaximumHeight(120)
        form.addRow("Title image prompt", self.title_prompt)
        self.title_caption = plain("Enter the title caption (multiple lines allowed)", 75)
        self.title_caption.setMaximumHeight(120)
        form.addRow("Title caption", self.title_caption)
        self.title_alignment = combo([(label, value) for value, label in TITLE_CAPTION_POSITIONS])
        form.addRow("Title caption placement", self.title_alignment)
        self.title_duration = spin(0.1, 120)
        form.addRow("Title duration (before music)", self.title_duration)
        self.font = QFontComboBox()
        self.font_size = spin(8, 100, 0, "")
        form.addRow("Caption font and size", row(self.font, self.font_size))
        left = QWidget()
        left.setLayout(form)

        right = QWidget()
        preview_layout = QVBoxLayout(right)
        preview_layout.addWidget(QLabel("Title card preview"))
        self.title_preview = StillTitlePreview()
        preview_layout.addWidget(self.title_preview, 1)
        self.title_preview_status = QLabel()
        self.title_preview.status_changed.connect(self.title_preview_status.setText)
        preview_layout.addWidget(self.title_preview_status)
        options = QFormLayout()
        self.transition = combo([(label, value) for value, label in TRANSITIONS.items()])
        options.addRow("Transition effect", self.transition)
        self.fade = spin(0, 30)
        self.fade.setToolTip("Fade in / fade out uses this time at each end of a still. Other effects blend into "
                             "the next still before its scheduled start, including after the title. "
                             "Short stills automatically reduce the duration.")
        options.addRow("Transition duration", self.fade)
        self.transition.currentIndexChanged.connect(lambda: self.fade.setEnabled(self.transition.currentData() != "cut"))
        self.video_resolution = combo([(value, value) for value in ("1080p", "720p")])
        options.addRow("Video resolution", self.video_resolution)
        self.burn_subtitles = QCheckBox("Burn timed lyrics into the video")
        options.addRow(self.burn_subtitles)
        preview_layout.addLayout(options)
        self.render_button = button("Generate Missing Images && Render Video", self._render)
        self.open_video_button = button("Open Rendered Video", self._open_video)
        preview_layout.addWidget(self.render_button)
        preview_layout.addWidget(self.open_video_button)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([540, 560])
        return splitter

    def _guard(self, operation):
        try:
            return operation()
        except Exception as exc:
            self._message(f"{type(exc).__name__}: {exc}")
        return None

    def _message(self, message):
        self.log.appendPlainText(message)
        QMessageBox.warning(self, "Music Slideshow", message)

    def _enable_project(self, enabled):
        self.tabs.setEnabled(enabled)
        self.save_button.setEnabled(enabled)
        self.folder_button.setEnabled(enabled)
        self.file_actions[2].setEnabled(enabled)

    def _new_project(self):
        def create():
            name, okay = QInputDialog.getText(self, "New Slideshow Project", "Project name")
            if not okay or not name.strip():
                return
            parent = QFileDialog.getExistingDirectory(self, "Choose parent folder", self.preferences.value("last_parent", str(Path.home())))
            if not parent:
                return
            if self.project:
                self._save()
            self.project = SlideshowProject.create(parent, name)
            self.preferences.setValue("last_parent", parent)
            self._populate_project()
        self._guard(create)

    def _choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Slideshow Project", self.preferences.value("last_parent", str(Path.home())), PROJECT_FILTER)
        if path:
            self._guard(lambda: self._open_project(path))

    def _open_project(self, path):
        if self.project:
            self._save()
        self.project = SlideshowProject.load(path)
        self.preferences.setValue("last_parent", str(self.project.file.parent.parent))
        self._populate_project()

    def _populate_project(self):
        self.updating = True
        self.selected_index = -1
        settings = self.project.settings
        self.project_label.setText(f"{settings['project_name']}  —  {self.project.file}")
        self.audio.setText(settings["audio_path"])
        self.interval.setValue(settings["seconds_per_slide"])
        self.overall_style.setPlainText(settings["overall_style"])
        for widget, key in ((self.text_model, "text_model"), (self.ref_model, "reference_model"),
                            (self.aspect, "aspect_ratio"), (self.sizing, "image_sizing"),
                            (self.image_resolution, "image_resolution"), (self.whisper_model, "whisper_model"),
                            (self.title_alignment, "title_alignment"), (self.video_resolution, "video_resolution"),
                            (self.transition, "transition")):
            choose(widget, settings[key])
        self.lyrics.setPlainText(settings["lyrics_text"])
        self.srt.setPlainText(settings["srt_text"])
        self.vocals.setText(settings["vocal_path"])
        self.title_enabled.setChecked(settings["title_enabled"])
        self.title_image.setText(settings["title_image_path"])
        self.title_prompt.setPlainText(settings["title_prompt"])
        self.title_caption.setPlainText(settings["title_caption"])
        self.title_duration.setValue(settings["title_seconds"])
        self.fade.setValue(settings["fade_seconds"])
        self.burn_subtitles.setChecked(settings["burn_subtitles"])
        saved_font = settings["font_name"] or "DejaVu Sans"
        self.font.setCurrentFont(QFont(saved_font))
        if self.font.currentFont().family() != saved_font:
            self.font.setEditText(saved_font)
        self.font_size.setValue(settings["font_size"])
        try:
            self.characters = load_project_characters(self.project.paths)
        except Exception as exc:
            self.characters = []
            self.log.appendPlainText(str(exc))
        self.updating = False
        self._refresh_slides(0)
        self._update_title_preview()
        self._update_duration()
        self._enable_project(True)
        self.tabs.setCurrentIndex(0)
        self.log.appendPlainText(f"Opened {self.project.file.name}")

    def _sync_settings(self):
        settings = self.project.settings
        for widget, key in ((self.text_model, "text_model"), (self.ref_model, "reference_model"),
                            (self.aspect, "aspect_ratio"), (self.sizing, "image_sizing"),
                            (self.image_resolution, "image_resolution"), (self.whisper_model, "whisper_model"),
                            (self.title_alignment, "title_alignment"), (self.video_resolution, "video_resolution"),
                            (self.transition, "transition")):
            settings[key] = widget.currentData()
        for widget, key in ((self.overall_style, "overall_style"), (self.lyrics, "lyrics_text"),
                            (self.srt, "srt_text"), (self.title_prompt, "title_prompt"), (self.title_caption, "title_caption")):
            settings[key] = widget.toPlainText()
        settings.update(seconds_per_slide=self.interval.value(), title_enabled=self.title_enabled.isChecked(),
                        title_seconds=self.title_duration.value(), fade_seconds=self.fade.value(),
                        burn_subtitles=self.burn_subtitles.isChecked(), font_name=self.font.currentFont().family().strip() or "DejaVu Sans",
                        font_size=int(self.font_size.value()))

    def _save(self):
        if self.project:
            self._sync_settings()
            self._commit_slide()
            self.project.save()
            self._update_title_preview()
            self._update_slide_preview()
            self.statusBar().showMessage("Project saved", 2000)

    def _start_directory(self):
        return str(self.project.paths.root)

    def _open_folder(self):
        if self.project:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._start_directory()))

    def _choose_audio(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Soundtrack", self._start_directory(), "Audio (*.wav *.mp3)")
        if path:
            self._guard(lambda: self._set_audio(path))

    def _set_audio(self, path):
        self._save()
        seconds = probe_audio_duration(path)
        old_path = self.project.resolve(self.project.settings["audio_path"])
        if old_path and old_path != Path(path).resolve() and (self.srt.toPlainText().strip() or self.vocals.text()):
            if QMessageBox.question(self, "Replace Soundtrack", "Clear the current vocal stem and song subtitle timings for the new soundtrack?") != QMessageBox.Yes:
                return
        imported = self.project.import_asset(path, self.project.paths.audio)
        if self.project.settings["audio_path"] != imported:
            self.project.settings.update(audio_path=imported, audio_seconds=seconds, vocal_path="", srt_text="")
            self.vocals.clear()
            self.srt.clear()
        else:
            self.project.settings["audio_seconds"] = seconds
        self.audio.setText(imported)
        if (len(self.project.slides) == 1 and not self.project.slides[0].prompt
                and not self.project.slides[0].image_path and not self.project.slides[0].character_names):
            self.project.slides = plan_slides(seconds, self.interval.value())
            self._refresh_slides(0)
        self._update_duration()
        self._save()

    def _update_duration(self):
        seconds = self.project.settings["audio_seconds"]
        self.duration_label.setText(f"{seconds:.2f} seconds ({int(seconds) // 60}:{int(seconds) % 60:02d})" if seconds else "No soundtrack selected")
        self._update_summary()

    def _build_plan(self):
        self._save()
        if not self.project.settings["audio_seconds"]:
            raise ValueError("Choose a soundtrack first.")
        if any(slide.prompt or slide.image_path or slide.character_names for slide in self.project.slides):
            if QMessageBox.question(self, "Rebuild Slide Plan", "Replace the current slide plan and its scene prompts?") != QMessageBox.Yes:
                return
        self.project.slides = plan_slides(self.project.settings["audio_seconds"], self.interval.value())
        self._refresh_slides(0)
        self._save()

    def _slide_description(self, index):
        slide = self.project.slides[index]
        brief = " ".join(slide.prompt.split())[:54] or (Path(slide.image_path).name if slide.image_path else "Untitled slide")
        return f"{index + 1:02d}  ·  {slide.duration_seconds:.2f}s  ·  {brief}"

    def _refresh_slides(self, index):
        self.updating = True
        self.slide_list.clear()
        for number in range(len(self.project.slides)):
            self.slide_list.addItem(self._slide_description(number))
        self.selected_index = -1
        self.updating = False
        self.slide_list.setCurrentRow(max(0, min(index, len(self.project.slides) - 1)))
        self._update_summary()

    def _update_summary(self):
        if not self.project:
            return
        slides = self.project.slides
        seconds = self.project.settings["audio_seconds"]
        planned = sum(slide.duration_seconds for slide in slides)
        suffix = ""
        if seconds:
            try:
                counts = timeline_frames(slides, seconds)
                suffix = f" · final slide renders {counts[-1] / FPS:.2f}s to cover the song"
            except ValueError as exc:
                suffix = f" · {exc}"
        label = "slide" if len(slides) == 1 else "slides"
        self.slide_summary.setText(f"{len(slides)} {label} · {planned:.2f}s planned{suffix}")
        self.slide_summary.setWordWrap(True)

    def _commit_slide(self):
        if self.updating or self.selected_index < 0:
            return
        slide = self.project.slides[self.selected_index]
        slide.duration_seconds = self.slide_duration.value()
        slide.prompt = self.slide_prompt.toPlainText()
        slide.mode = self.slide_mode.currentData()
        checked = [self.character_list.item(index).data(Qt.UserRole)
                   for index in range(self.character_list.count())
                   if self.character_list.item(index).checkState() == Qt.Checked]
        slide.character_names = [name for name in slide.character_names if name in checked]
        slide.character_names.extend(name for name in checked if name not in slide.character_names)

    def _select_slide(self, index):
        if self.updating:
            return
        self._commit_slide()
        if index < 0:
            self.selected_index = -1
            return
        self.selected_index = index
        slide = self.project.slides[index]
        self.updating = True
        self.slide_duration.setValue(slide.duration_seconds)
        self.slide_prompt.setPlainText(slide.prompt)
        choose(self.slide_mode, slide.mode)
        self.slide_image.setText(slide.image_path)
        self._set_character_checks(slide.character_names)
        self.updating = False
        self._sync_settings()
        self._update_slide_preview()

    def _set_character_checks(self, names):
        self.character_list.clear()
        known = {character.selection_key: character for character in self.characters}
        for name in dict.fromkeys([*known, *names]):
            char = known.get(name)
            label = char.display_name if char else f"{name} (missing)"
            if char and char.image_path:
                label += " (reference image)"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, name)
            item.setCheckState(Qt.Checked if name in names else Qt.Unchecked)
            if char:
                item.setToolTip(char.description)
            self.character_list.addItem(item)

    def _open_character_editor(self):
        QProcess.startDetached(sys.executable, [str(Path(__file__).with_name("venice-ai-character-editor.py")),
                                                str(self.project.file)])

    def _reload_characters(self):
        def reload():
            self._commit_slide()
            self.characters = load_project_characters(self.project.paths)
            self._set_character_checks(self.project.slides[self.selected_index].character_names)
            self._update_slide_preview()
        self._guard(reload)

    def _update_slide_description(self, *_):
        if self.updating or self.selected_index < 0:
            return
        self._commit_slide()
        item = self.slide_list.item(self.selected_index)
        if item:
            item.setText(self._slide_description(self.selected_index))
        self._update_summary()

    def _update_slide_preview(self):
        path = None
        if self.project and self.selected_index >= 0:
            try:
                plan = image_plan(self.project, self.project.slides[self.selected_index], self.characters)
                if usable_image(plan[0]):
                    path = plan[0]
                self.slide_status.setText(str(path.name) if path else "Image has not been generated for this prompt.")
            except (ValueError, OSError) as exc:
                self.slide_status.setText(str(exc))
        self.slide_preview.set_path(path)

    def _add_slide(self):
        self._commit_slide()
        self.project.slides.insert(self.selected_index + 1, Slide(self.interval.value()))
        self._refresh_slides(self.selected_index + 1)

    def _remove_slide(self):
        if len(self.project.slides) == 1:
            self._message("Keep at least one slide in the project.")
            return
        self._commit_slide()
        index = self.selected_index
        del self.project.slides[index]
        self._refresh_slides(index)

    def _move_slide(self, direction):
        self._commit_slide()
        index = self.selected_index
        target = index + direction
        if 0 <= target < len(self.project.slides):
            slides = self.project.slides
            slides[index], slides[target] = slides[target], slides[index]
            self._refresh_slides(target)

    def _select_image(self, label):
        path, _ = QFileDialog.getOpenFileName(self, label, self._start_directory(), IMAGE_FILTER)
        if path:
            EditImage.from_file(path)
            return self.project.import_asset(path, self.project.paths.images)
        return None

    def _choose_slide_image(self):
        def select():
            path = self._select_image("Choose Slide Image")
            if path:
                self._commit_slide()
                self.project.slides[self.selected_index].image_path = path
                self.slide_image.setText(path)
                self._update_slide_description()
                self._save()
        self._guard(select)

    def _clear_slide_image(self):
        self.project.slides[self.selected_index].image_path = ""
        self.slide_image.clear()
        self._update_slide_description()
        self._guard(self._save)

    def _choose_title_image(self):
        def select():
            path = self._select_image("Choose Title Background")
            if path:
                self.project.settings["title_image_path"] = path
                self.title_image.setText(path)
                self.title_enabled.setChecked(True)
                self._save()
        self._guard(select)

    def _clear_title_image(self):
        self.project.settings["title_image_path"] = ""
        self.title_image.clear()
        self._guard(self._save)

    def _update_title_preview(self):
        path = None
        try:
            plan = title_plan(self.project)
            if plan and usable_image(plan[0]):
                path = plan[0]
        except (ValueError, OSError):
            pass
        if self.title_preview.path != path:
            self.title_preview.set_path(path)
        settings = self.project.settings
        self.title_preview.set_caption(settings["title_caption"], settings["font_name"], settings["font_size"],
                                       settings["title_alignment"], frame_size(settings))

    def _schedule_preview(self, *_):
        if self.project and not self.updating and not self.worker:
            self.preview_timer.start()

    def _refresh_previews(self):
        if self.project and not self.worker:
            self._sync_settings()
            self._commit_slide()
            self._update_slide_preview()
            self._update_title_preview()

    def _choose_vocals(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Vocal Stem", self._start_directory(), "Audio (*.wav *.mp3 *.flac)")
        if path:
            def import_vocals():
                probe_audio_duration(path)
                self.project.settings["vocal_path"] = self.project.import_asset(path, self.project.paths.audio)
                self.vocals.setText(self.project.settings["vocal_path"])
                self._save()
            self._guard(import_vocals)

    def _import_lyrics(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Lyrics", self._start_directory(), "Lyrics (*.txt *.md *.markdown);;All files (*)")
        if path:
            self._guard(lambda: (self.lyrics.setPlainText(read_lyrics_file(path)), self._save()))

    def _import_srt(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Song Subtitles", self._start_directory(), "SRT subtitles (*.srt)")
        if path:
            def read():
                text = Path(path).read_text(encoding="utf-8-sig")
                validate_cues(parse_srt(text), self.project.settings["audio_seconds"] or None)
                self.srt.setPlainText(text)
                self._save()
            self._guard(read)

    def _export_srt(self):
        def export():
            text = self.srt.toPlainText()
            if not text.strip():
                raise ValueError("Generate or enter subtitles first.")
            validate_cues(parse_srt(text), self.project.settings["audio_seconds"] or None)
            destination, _ = QFileDialog.getSaveFileName(self, "Export Song-relative SRT", str(self.project.paths.metadata / "slideshow-song.srt"), "SRT subtitles (*.srt)")
            if destination:
                Path(destination).write_text(text.rstrip() + "\n", encoding="utf-8")
                self._save()
        self._guard(export)

    def _prepare_music(self, mode):
        def start():
            self._save()
            project = self.project
            self._start_worker(lambda cancel, progress: prepare_music(project, mode, cancel, progress))
        self._guard(start)

    def _get_key(self):
        if not self.api_key:
            self._change_key()
        return self.api_key

    def _change_key(self):
        key, okay = QInputDialog.getText(self, "Venice API Key", "Enter VENICE_API_KEY", QLineEdit.Password)
        if okay and key.strip():
            self.api_key = key.strip()

    def _refresh_models(self):
        def start():
            key = self._get_key()
            if key:
                self._save()
                self._start_worker(lambda cancel, progress: fetch_image_models(key), self._models_loaded)
        self._guard(start)

    def _models_loaded(self, result):
        self.text_models, self.edit_models = result
        for widget, models in ((self.text_model, self.text_models), (self.ref_model, self.edit_models)):
            selected = widget.currentData()
            widget.clear()
            for model in models:
                widget.addItem(f"{model.name} ({model.model_id})", model.model_id)
            choose(widget, selected)
        self.log.appendPlainText(f"Loaded {len(self.text_models)} text-to-image and {len(self.edit_models)} reference models.")

    def _generate_selected(self):
        def start():
            self._save()
            slide = self.project.slides[self.selected_index]
            plan = image_plan(self.project, slide, self.characters)
            if slide.image_path:
                raise ValueError("Clear the local still to generate an AI image for this slide.")
            callback = None
            if usable_image(plan[0]):
                if not self._get_key():
                    return
                revised = replace(slide, revision=slide.revision + 1)
                plan = image_plan(self.project, revised, self.characters)

                def select_revision(_result):
                    slide.revision = revised.revision
                    self.project.save()

                callback = select_revision
            self._start_generation([plan], callback=callback)
        self._guard(start)

    def _generate_missing(self):
        def start():
            self._save()
            self._start_generation(self._slide_plans())
        self._guard(start)

    def _generate_title(self):
        def start():
            self.title_enabled.setChecked(True)
            self._save()
            if self.project.settings["title_image_path"]:
                raise ValueError("Clear the local title image to generate an AI title background.")
            plan = title_plan(self.project)
            callback = None
            if usable_image(plan[0]):
                if not self._get_key():
                    return
                revision = self.project.settings["title_revision"] + 1
                revised = replace(self.project, settings={**self.project.settings, "title_revision": revision})
                plan = title_plan(revised)

                def select_revision(_result):
                    self.project.settings["title_revision"] = revision
                    self.project.save()

                callback = select_revision
            self._start_generation([plan], callback=callback)
        self._guard(start)

    def _slide_plans(self):
        plans = []
        for index, slide in enumerate(self.project.slides, 1):
            try:
                plans.append(image_plan(self.project, slide, self.characters))
            except Exception as exc:
                raise ValueError(f"Slide {index}: {exc}") from exc
        return plans

    def _start_generation(self, plans, render=False, title=None, callback=None):
        all_plans = [*plans, *([title] if title else [])]
        missing = []
        for plan in all_plans:
            if not usable_image(plan[0]):
                if not plan[1]:
                    raise ValueError(f"Could not read local still: {plan[0]}")
                missing.append(plan)
        if not missing and not render:
            self.log.appendPlainText("All requested images are ready.")
            if callback:
                callback(None)
                self._refresh_previews()
            return
        key = self._get_key() if missing else None
        if missing and not key:
            return
        if missing:
            self.log.appendPlainText(f"Generating {len(missing)} missing still image(s) with Venice.")
        project = self.project
        text_models, edit_models = self.text_models, self.edit_models

        def operation(cancel, progress):
            for plan in missing:
                if cancel.is_set():
                    raise OperationCancelled("Image generation cancelled.")
                validate_still_request(project, plan, text_models, edit_models)
            for index, plan in enumerate(all_plans, 1):
                if cancel.is_set():
                    raise OperationCancelled("Image generation cancelled.")
                if not usable_image(plan[0]):
                    progress(f"Generating image {index} of {len(all_plans)}…")
                    generate_still(project, plan, key, text_models, edit_models, cancel)
            if render:
                return render_slideshow(project, [plan[0] for plan in plans], title[0] if title else None, cancel, progress)
            return None
        self._start_worker(operation, callback)

    def _render(self):
        def start():
            self._save()
            if not shutil.which("ffmpeg"):
                raise RuntimeError("Install FFmpeg before rendering.")
            settings = self.project.settings
            audio = self.project.resolve(settings["audio_path"])
            if not audio or not audio.is_file():
                raise ValueError("Choose a soundtrack before rendering.")
            seconds = probe_audio_duration(audio)
            timeline_frames(self.project.slides, seconds)
            settings["audio_seconds"] = seconds
            self.project.save()
            self._update_duration()
            cues = parse_srt(settings["srt_text"]) if settings["srt_text"].strip() else []
            if cues:
                validate_cues(cues, seconds)
            if settings["burn_subtitles"] and not cues:
                raise ValueError("Generate or import subtitles before enabling burn-in.")
            plans = self._slide_plans()
            title = title_plan(self.project)
            if self._video_path().exists():
                if QMessageBox.question(self, "Replace Rendered Video", "Replace the existing final video after a successful render?") != QMessageBox.Yes:
                    return
            self._start_generation(plans, render=True, title=title)
        self._guard(start)

    def _video_path(self):
        return self.project.paths.output / f"{self.project.slug}.mp4"

    def _open_video(self):
        if self._video_path().is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._video_path())))
        else:
            self._message("Render the project first.")

    def _start_worker(self, operation, callback=None):
        self.preview_timer.stop()
        self.worker = MediaWorker(operation, self)
        self.worker_callback = callback
        self._enable_project(False)
        self.new_button.setEnabled(False)
        self.open_button.setEnabled(False)
        for action in self.file_actions:
            action.setEnabled(False)
        self.key_action.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.worker.progress.connect(self.log.appendPlainText, Qt.QueuedConnection)
        self.worker.succeeded.connect(self._operation_succeeded, Qt.QueuedConnection)
        self.worker.failed.connect(self._message, Qt.QueuedConnection)
        self.worker.cancelled.connect(self.log.appendPlainText, Qt.QueuedConnection)
        self.worker.finished.connect(self._worker_finished, Qt.QueuedConnection)
        self.worker.start()

    @Slot(object)
    def _operation_succeeded(self, result):
        if self.worker_callback:
            self._guard(lambda: self.worker_callback(result))
        if isinstance(result, Path):
            self.log.appendPlainText(f"Rendered video: {result}")
        else:
            self.log.appendPlainText("Operation complete.")

    @Slot()
    def _worker_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.worker_callback = None
        self.new_button.setEnabled(True)
        self.open_button.setEnabled(True)
        for action in self.file_actions:
            action.setEnabled(True)
        self.key_action.setEnabled(True)
        self._enable_project(True)
        self.cancel_button.setEnabled(False)
        settings = self.project.settings
        self.vocals.setText(settings["vocal_path"])
        self.lyrics.setPlainText(settings["lyrics_text"])
        self.srt.setPlainText(settings["srt_text"])
        self._update_slide_preview()
        self._update_title_preview()

    def _cancel(self):
        if self.worker:
            self.worker.request_cancel()
            self.cancel_button.setEnabled(False)
            self.log.appendPlainText("Cancellation requested. Waiting for the active operation to stop…")

    def closeEvent(self, event):
        """Save the project before closing and keep active work recoverable."""
        if self.worker:
            self._message("Cancel or wait for the current operation before closing.")
            event.ignore()
            return
        try:
            self._save()
        except Exception as exc:
            self._message(str(exc))
            event.ignore()
            return
        self.preview_timer.stop()
        self.title_preview.stop()
        event.accept()


def main():
    """Launch the slideshow editor, optionally opening a project JSON file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", help="Slideshow project JSON to open")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Venice AI Music Slideshow")
    window = SlideshowWindow(args.project)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
