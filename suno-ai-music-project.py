#!/usr/bin/env python3
"""Create and manage Suno song projects through the official authenticated MCP API."""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTextEdit,
    QVBoxLayout, QWidget,
)

from modules.qt_theme import theme_palette
from modules.qt_window import fit_window_to_available_screen
from modules.suno_guitar_drums import (
    DEFAULT_DRUM_STYLE, guitar_drum_paths, import_guitar, parse_alignment, run_guitar_drums,
)
from modules.suno_mcp import (
    authorization_chrome_profile, chrome_profiles, credentials_path, describe_error,
    set_authorization_chrome_profile,
)
from modules.suno_music_project import (
    DEFAULT_DRAFT, PROJECT_SUFFIX, MusicProject, account_models, run_generation, valid_audio_file,
)
from modules.tts import get_venice_api_key
from modules.venice_songwriting import SongwritingModel, fetch_songwriting_models, generate_songwriting


class VeniceModelsWorker(QThread):
    """Load Venice text model choices without blocking the music editor."""

    models_ready = Signal(list)
    failed = Signal(str)

    def __init__(self, api_key, parent=None):
        super().__init__(parent)
        self.api_key = api_key

    def run(self):
        """Fetch the current text model catalog on the worker thread."""
        try:
            self.models_ready.emit(fetch_songwriting_models(self.api_key))
        except Exception as exc:
            self.failed.emit(str(exc).replace(self.api_key, "[redacted]"))


class SongwritingWorker(QThread):
    """Generate a pair of editable Suno inputs through Venice AI."""

    song_ready = Signal(dict)
    failed = Signal(str)

    def __init__(self, api_key, model, draft, parent=None):
        super().__init__(parent)
        self.api_key = api_key
        self.model = model
        self.draft = draft

    def run(self):
        """Request lyrics and style without blocking the music editor."""
        try:
            self.song_ready.emit(generate_songwriting(self.api_key, self.model, self.draft))
        except Exception as exc:
            self.failed.emit(str(exc).replace(self.api_key, "[redacted]"))


class AccountWorker(QThread):
    """Authenticate and discover the user's available music models off the GUI thread."""

    models_ready = Signal(list)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cancel = threading.Event()

    def request_cancel(self):
        """Stop waiting for browser authorization and release its callback port."""
        self.cancel.set()

    def run(self):
        """Read model choices while keeping the application responsive."""
        try:
            models = asyncio.run(account_models(cancel=self.cancel))
            if not self.cancel.is_set():
                self.models_ready.emit(models)
        except Exception as exc:
            if not self.cancel.is_set():
                self.failed.emit(describe_error(exc))


class GenerationWorker(QThread):
    """Run one resumable Suno request and obtain consent for any download credit."""

    progress = Signal(str)
    credit_requested = Signal(str, str)
    failed = Signal(str)

    def __init__(self, project, record, parent=None, *, operation=run_generation):
        super().__init__(parent)
        self.project = project
        self.record = record
        self.operation = operation
        self.cancel = threading.Event()
        self.credit_answered = threading.Event()
        self.credit_approved = False

    def request_pause(self):
        """Stop local waiting or downloading after the current API request."""
        self.cancel.set()
        self.credit_answered.set()

    def credit_answer(self, approved):
        """Send the user's download-credit decision back to the worker."""
        self.credit_approved = approved
        self.credit_answered.set()

    def approve_credit(self, title, format):
        """Ask the user before confirming a Suno download-credit charge."""
        self.credit_approved = False
        self.credit_answered.clear()
        if self.cancel.is_set():
            return False
        self.credit_requested.emit(title, format)
        self.credit_answered.wait()
        return self.credit_approved and not self.cancel.is_set()

    def run(self):
        """Submit, wait and download using the project's persisted request."""
        try:
            asyncio.run(self.operation(self.project, self.record, self.cancel,
                                       self.approve_credit, self.progress.emit))
        except Exception as exc:
            self.failed.emit(describe_error(exc))


class GuitarDrumsDialog(QDialog):
    """Import guitar WAVs and export separate drums from resumable Suno jobs."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.worker = None
        self.setWindowTitle("Guitar to Drums")
        self.setMinimumWidth(680)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.recordings = QComboBox()
        self.recordings.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.recordings.setMinimumContentsLength(24)
        self.recordings.currentIndexChanged.connect(self._select_recording)
        self.import_button = QPushButton("Import Guitar WAV…")
        self.import_button.clicked.connect(self._import)
        source_row = QHBoxLayout()
        source_row.addWidget(self.recordings, 1)
        source_row.addWidget(self.import_button)
        form.addRow("Guitar recording", source_row)
        self.style = QLineEdit(DEFAULT_DRUM_STYLE)
        self.style.setMaxLength(500)
        form.addRow("Drum style", self.style)
        self.guitar_times = QLineEdit()
        self.guitar_times.setPlaceholderText("e.g. 0.40, 8.40")
        form.addRow("Guitar beat times (s)", self.guitar_times)
        self.drum_times = QLineEdit()
        self.drum_times.setPlaceholderText("e.g. 0.75, 9.10")
        form.addRow("Suno drum beat times (s)", self.drum_times)
        self.alignment_help = QLabel("Leave beat times blank for automatic alignment. "
                                    "For manual alignment, enter matching beats in order using comma-separated seconds.")
        self.alignment_help.setWordWrap(True)
        form.addRow(self.alignment_help)
        layout.addLayout(form)
        self.progress = QLabel()
        self.progress.setWordWrap(True)
        self.progress.setTextFormat(Qt.PlainText)
        self.progress.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.run_button = QPushButton("Generate Drums")
        self.run_button.clicked.connect(self._run)
        self.pause_button = QPushButton("Pause")
        self.pause_button.clicked.connect(self._pause)
        self.export_button = QPushButton("Export Drum WAV…")
        self.export_button.clicked.connect(self._export)
        self.files_button = QPushButton("Open Audio Folder")
        self.files_button.clicked.connect(self._open_audio_folder)
        for button in (self.run_button, self.pause_button, self.export_button, self.files_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        for record in self.project.data.get("guitar_drums", []):
            self.recordings.addItem(record["name"], record["id"])
        self.recordings.setCurrentIndex(self.recordings.count() - 1)
        self._select_recording()

    def _record(self):
        selected = self.recordings.currentData()
        return next((record for record in self.project.data.get("guitar_drums", [])
                     if record["id"] == selected), None)

    def _select_recording(self, *_args):
        record = self._record()
        self.style.setText(record["style"] if record else DEFAULT_DRUM_STYLE)
        self.style.setCursorPosition(0)
        stored = record.get("anchors", []) if record and record.get("manual_alignment") else []
        self.guitar_times.setText(", ".join(f"{target:g}" for _, target in stored))
        self.drum_times.setText(", ".join(f"{source:g}" for source, _ in stored))
        self._update_controls()

    def _update_controls(self):
        record = self._record()
        idle = self.worker is None
        raw = output = False
        if record:
            _, _, stem, aligned = guitar_drum_paths(self.project, record)
            raw = valid_audio_file(stem, "mp3")
            output = valid_audio_file(aligned, "wav")
        self.recordings.setEnabled(idle and record is not None)
        self.import_button.setEnabled(idle)
        self.style.setEnabled(idle and bool(record and not record.get("audio-covers-create_started_at")))
        self.guitar_times.setEnabled(idle and raw)
        self.drum_times.setEnabled(idle and raw)
        self.run_button.setEnabled(idle and record is not None)
        self.run_button.setText("Align Drums" if raw else "Resume" if record and
                                record["status"] != "imported" else "Generate Drums")
        self.pause_button.setEnabled(not idle and not self.worker.cancel.is_set())
        self.export_button.setEnabled(idle and output)
        self.files_button.setEnabled(idle and record is not None)
        if not idle:
            return
        if not record:
            message = "Import a guitar WAV to start."
        elif record.get("last_error"):
            message = record["last_error"]
        elif output:
            mode = "manual beat markers" if record.get("manual_alignment") else "Suno's beat maps"
            message = (f"Drum WAV ready · {record['duration']:.2f} s · Aligned using {mode}. "
                       "Place it at the guitar file’s start.")
        elif raw:
            message = "The Suno drum stem is ready. Align it to the guitar to export a WAV."
        elif record["status"] == "imported":
            message = (f"{record['duration']:.2f} s · Generate Drums uploads the guitar to Suno "
                       "and uses cover and stem credits.")
        else:
            message = "Resume to continue the saved Suno job."
        self.progress.setText(message)

    def _import(self):
        source, _ = QFileDialog.getOpenFileName(self, "Import Guitar WAV", "", "WAV audio (*.wav)")
        if not source:
            return
        try:
            record = import_guitar(self.project, source)
        except Exception as exc:
            QMessageBox.warning(self, "Cannot import guitar", str(exc))
            return
        self.recordings.addItem(record["name"], record["id"])
        self.recordings.setCurrentIndex(self.recordings.count() - 1)

    def _run(self):
        record = self._record()
        if record is None or self.worker:
            return
        try:
            anchors = parse_alignment(self.guitar_times.text(), self.drum_times.text())
        except ValueError as exc:
            self.progress.setText(str(exc))
            return
        if not record.get("audio-covers-create_started_at"):
            record["style"] = self.style.text().strip() or DEFAULT_DRUM_STYLE
        self.worker = GenerationWorker(
            self.project, record, self, operation=partial(run_guitar_drums, anchors=anchors),
        )
        self.worker.progress.connect(self.progress.setText)
        self.worker.credit_requested.connect(self._ask_credit)
        self.worker.failed.connect(lambda error: QMessageBox.warning(self, "Drum generation failed", error))
        self.worker.finished.connect(self._finished)
        self.worker.start()
        self._update_controls()

    def _pause(self):
        if self.worker:
            self.worker.request_pause()
            self.pause_button.setEnabled(False)
            self.progress.setText("Pausing after the current Suno request…")

    def _ask_credit(self, title, format):
        if self.worker and not self.worker.cancel.is_set():
            answer = QMessageBox.question(
                self, "Suno download credit",
                f"Suno requires a download credit for the {title.lower()} ({format.upper()}). Spend the credit?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if self.worker:
                self.worker.credit_answer(answer == QMessageBox.Yes)

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._update_controls()

    def _export(self):
        record = self._record()
        if not record or self.worker:
            return
        directory, _, _, output = guitar_drum_paths(self.project, record)
        destination, _ = QFileDialog.getSaveFileName(
            self, "Export Drum WAV", str(directory / (Path(record["name"]).stem + "-drums.wav")),
            "WAV audio (*.wav)",
        )
        if not destination:
            return
        path = Path(destination)
        if path.suffix.lower() != ".wav":
            path = path.with_name(path.name + ".wav")
            if path.exists() and QMessageBox.question(
                self, "Replace WAV?", f"Replace {path.name}?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        try:
            if path.resolve() in {guitar_drum_paths(self.project, item)[1]
                                  for item in self.project.data.get("guitar_drums", [])}:
                raise ValueError("Choose a different path to preserve the project's guitar recording.")
            if path.resolve() != output:
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as target:
                    temporary = Path(target.name)
                try:
                    shutil.copyfile(output, temporary)
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Cannot export drums", str(exc))
            return
        self.progress.setText(f"Exported {path.name}. Place it at the guitar file’s start.")

    def _open_audio_folder(self):
        record = self._record()
        if record:
            directory, *_ = guitar_drum_paths(self.project, record)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def reject(self):
        """Pause the active job before the dialog can close."""
        if self.worker:
            self._pause()
        else:
            super().reject()


class MusicProjectWindow(QMainWindow):
    """Standalone editor for Suno project settings, generations and audio files."""

    def __init__(self, project_path=None):
        super().__init__()
        self.setWindowTitle("Suno AI Music Project")
        self.resize(1160, 760)
        self.project = None
        self.worker = None
        self.models = []
        self.venice_models = []
        self.venice_api_key = None
        self.songwriting = None
        self.rows = []
        self.settings = QSettings("MultimediaAITools", "SunoMusicProject")
        self.player = None
        self.audio_output = None
        self._build_window()
        self.set_theme(self.settings.value("appearance/theme", "light", type=str))
        self._set_draft(DEFAULT_DRAFT)
        self._update_controls()
        fit_window_to_available_screen(self, center=True)
        if project_path:
            self.open_project(project_path)

    def _action(self, label, handler, shortcut=None):
        action = QAction(label, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(handler)
        self.file_menu.addAction(action)
        return action

    def _build_window(self):
        self.file_menu = self.menuBar().addMenu("&File")
        self.new_action = self._action("New Project…", self.new_project, QKeySequence.New)
        self.open_action = self._action("Open Project…", self.choose_project, QKeySequence.Open)
        self.save_action = self._action("Save Project", self.save_project, QKeySequence.Save)
        self.file_menu.addSeparator()
        self.drums_action = self._action("Guitar to Drums…", self.open_guitar_drums)
        self.folder_action = self._action("Open Project Folder", self.open_folder)
        self._action("Quit", self.close, QKeySequence.Quit)

        settings_menu = self.menuBar().addMenu("&Settings")
        self.browser_action = settings_menu.addAction("Suno Authorization Browser…")
        self.browser_action.triggered.connect(self.choose_authorization_browser)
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

        central = QWidget()
        layout = QVBoxLayout(central)
        top = QHBoxLayout()
        self.new_button = QPushButton("New Project…")
        self.new_button.clicked.connect(self.new_project)
        self.open_button = QPushButton("Open Project…")
        self.open_button.clicked.connect(self.choose_project)
        self.save_button = QPushButton("Save Project")
        self.save_button.clicked.connect(self.save_project)
        self.folder_button = QPushButton("Open Folder")
        self.folder_button.clicked.connect(self.open_folder)
        for button in (self.new_button, self.open_button, self.save_button, self.folder_button):
            top.addWidget(button)
        top.addStretch()
        self.account_label = QLabel("Suno account: not checked")
        self.connect_button = QPushButton("Connect / Refresh Models")
        self.connect_button.clicked.connect(self.connect_account)
        top.addWidget(self.account_label)
        top.addWidget(self.connect_button)
        layout.addLayout(top)
        self.project_label = QLabel("Create or open a project to start.")
        self.project_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.project_label.setWordWrap(True)
        layout.addWidget(self.project_label)

        splitter = QSplitter(Qt.Horizontal)
        self.editor = QWidget()
        form_layout = QVBoxLayout(self.editor)
        self.form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem("Simple — describe the song", "simple")
        self.mode.addItem("Custom — enter lyrics and style", "custom")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.form.addRow("Mode", self.mode)
        self.title = QLineEdit()
        self.title.setPlaceholderText("Optional song title")
        self.form.addRow("Song title", self.title)
        self.description = QTextEdit()
        self.description.setPlaceholderText("Describe the genre, atmosphere, instruments, and song idea…")
        self.form.addRow("Song prompt", self.description)
        self.venice_model = QComboBox()
        self.venice_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.venice_model.setMinimumContentsLength(16)
        self.venice_model.currentIndexChanged.connect(self._update_songwriting_controls)
        self.refresh_venice_button = QPushButton("Refresh Models")
        self.refresh_venice_button.clicked.connect(self.refresh_venice_models)
        venice_row = QHBoxLayout()
        venice_row.addWidget(self.venice_model, 1)
        venice_row.addWidget(self.refresh_venice_button)
        self.form.addRow("Venice text model", venice_row)
        self.songwriting_button = QPushButton("Generate Lyrics and Style")
        self.songwriting_button.clicked.connect(self.generate_song_draft)
        self.form.addRow("", self.songwriting_button)
        self.description.textChanged.connect(self._update_songwriting_controls)
        self.style = QTextEdit()
        self.style.setPlaceholderText("Genre, tempo, arrangement, instruments, and vocal style…")
        self.style.setMaximumHeight(88)
        self.form.addRow("Music style", self.style)
        self.lyrics = QTextEdit()
        self.lyrics.setPlaceholderText("[Verse]\nEnter custom lyrics here…\n\n[Chorus]\n…")
        self.form.addRow("Lyrics", self.lyrics)
        self.instrumental = QCheckBox("Instrumental (no vocals)")
        self.instrumental.toggled.connect(self._mode_changed)
        self.form.addRow("", self.instrumental)
        self.model = QComboBox()
        self.model.addItem("Account default", "")
        self.form.addRow("Suno model", self.model)
        self.duration = QSpinBox()
        self.duration.setRange(0, 360)
        self.duration.setSpecialValueText("Auto")
        self.duration.setSuffix(" seconds")
        self.form.addRow("Target duration", self.duration)
        self.format = QComboBox()
        self.format.addItem("MP3", "mp3")
        self.format.addItem("WAV (plan permitting)", "wav")
        self.format.addItem("MP3 and WAV", "both")
        self.form.addRow("Download format", self.format)
        form_layout.addLayout(self.form, 1)
        self.generate_button = QPushButton("Generate Songs (2 takes)")
        self.generate_button.clicked.connect(self.generate)
        self.generate_button.setMinimumHeight(36)
        form_layout.addWidget(self.generate_button)
        splitter.addWidget(self.editor)

        history_panel = QWidget()
        history_layout = QVBoxLayout(history_panel)
        history_layout.addWidget(QLabel("Generation history"))
        self.history = QTableWidget(0, 6)
        self.history.setHorizontalHeaderLabels(["Request", "Take", "Song / prompt", "Status", "MP3", "WAV"])
        self.history.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history.setSelectionBehavior(QTableWidget.SelectRows)
        self.history.setSelectionMode(QTableWidget.SingleSelection)
        self.history.verticalHeader().setVisible(False)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.history.itemSelectionChanged.connect(self._update_controls)
        self.history.cellDoubleClicked.connect(lambda _row, _column: self.play_selected())
        history_layout.addWidget(self.history, 1)
        controls = QHBoxLayout()
        self.resume_button = QPushButton("Resume / Download")
        self.resume_button.clicked.connect(self.resume)
        self.pause_button = QPushButton("Pause")
        self.pause_button.clicked.connect(self.pause)
        self.play_button = QPushButton("Play Audio")
        self.play_button.clicked.connect(self.play_selected)
        self.stop_button = QPushButton("Stop Playback")
        self.stop_button.clicked.connect(self.stop_playback)
        for button in (self.resume_button, self.pause_button, self.play_button, self.stop_button):
            controls.addWidget(button)
        history_layout.addLayout(controls)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(145)
        self.detail.setPlaceholderText("Select a generation to view its prompt and output details.")
        self.history.itemSelectionChanged.connect(self._show_detail)
        history_layout.addWidget(self.detail)
        splitter.addWidget(history_panel)
        splitter.setSizes([460, 680])
        layout.addWidget(splitter, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setMinimumSize(0, 0)
        scroll.setWidget(central)
        self.setCentralWidget(scroll)
        self.statusBar().showMessage("Ready")

    def _mode_changed(self, *_args):
        custom = self.mode.currentData() == "custom"
        self.description.setMaximumHeight(110 if custom else 16777215)
        self.form.setRowVisible(self.style, custom)
        self.form.setRowVisible(self.lyrics, custom)
        self.lyrics.setEnabled(not self.instrumental.isChecked())
        self.songwriting_button.setText("Generate Music Style" if self.instrumental.isChecked() else "Generate Lyrics and Style")

    def set_theme(self, theme):
        """Apply the theme immediately to the application and remember the selection."""
        if theme not in self.theme_actions:
            theme = "light"
        app = QApplication.instance()
        app.setStyle("Fusion")
        app.setPalette(theme_palette(theme))
        self.theme_actions[theme].setChecked(True)
        self.settings.setValue("appearance/theme", theme)
        self.settings.sync()

    def _update_songwriting_controls(self, *_args):
        self.songwriting_button.setEnabled(bool(self.venice_model.currentData() and self.description.toPlainText().strip()))

    def _draft(self):
        return {
            "mode": self.mode.currentData(), "title": self.title.text(),
            "description": self.description.toPlainText(), "style": self.style.toPlainText(),
            "lyrics": self.lyrics.toPlainText(), "instrumental": self.instrumental.isChecked(),
            "model": self.model.currentData(), "duration": self.duration.value(),
            "format": self.format.currentData(),
            "venice_model": self.venice_model.currentData() or "",
            "songwriting": self.songwriting,
        }

    def _set_models(self, models, selected):
        self.model.clear()
        self.model.addItem("Account default", "")
        for model in models:
            self.model.addItem(model, model)
        if selected and self.model.findData(selected) < 0:
            self.model.addItem(f"{selected} (saved)", selected)
        self.model.setCurrentIndex(max(0, self.model.findData(selected)))

    def _set_venice_models(self, selected):
        self.venice_model.clear()
        if not self.venice_models:
            self.venice_model.addItem("Refresh to load Venice models", "")
        for model in self.venice_models:
            self.venice_model.addItem(model.label, model.id)
        if selected and self.venice_model.findData(selected) < 0:
            self.venice_model.addItem(f"{selected} (saved)", selected)
        self.venice_model.setCurrentIndex(max(0, self.venice_model.findData(selected)))

    def _set_draft(self, draft):
        self.mode.setCurrentIndex(max(0, self.mode.findData(draft["mode"])))
        self.title.setText(draft["title"])
        self.description.setPlainText(draft["description"])
        self.style.setPlainText(draft["style"])
        self.lyrics.setPlainText(draft["lyrics"])
        self.instrumental.setChecked(draft["instrumental"])
        self._set_models(self.models, draft["model"])
        self._set_venice_models(draft.get("venice_model", ""))
        self.songwriting = draft.get("songwriting")
        self.duration.setValue(draft["duration"])
        self.format.setCurrentIndex(max(0, self.format.findData(draft["format"])))
        self._mode_changed()

    def _current_selection(self):
        row = self.history.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) else (None, None)

    def _update_controls(self):
        busy = self.worker is not None
        active = self.project is not None
        record, clip = self._current_selection()
        self.new_action.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.open_button.setEnabled(not busy)
        self.save_action.setEnabled(active and not busy)
        self.save_button.setEnabled(active and not busy)
        self.folder_action.setEnabled(active)
        self.drums_action.setEnabled(active and not busy)
        self.folder_button.setEnabled(active)
        self.editor.setEnabled(active and not busy)
        self._update_songwriting_controls()
        connecting = isinstance(self.worker, AccountWorker)
        self.connect_button.setText("Cancel Connection" if connecting else "Connect / Refresh Models")
        self.connect_button.setEnabled(not busy or (connecting and not self.worker.cancel.is_set()))
        self.browser_action.setEnabled(not busy)
        self.resume_button.setEnabled(record is not None and not busy)
        self.pause_button.setEnabled(isinstance(self.worker, GenerationWorker))
        self.play_button.setEnabled(bool(clip and any(output.get("path") for output in clip.get("outputs", {}).values())))

    def _show_detail(self):
        record, clip = self._current_selection()
        if record is None:
            self.detail.clear()
            return
        request = record["request"]
        lines = [f"Request {record['number']} • {record['created_at']} • {record['status']}"]
        if record.get("lyrics_path"):
            lines.append(f"Lyrics file: {record['lyrics_path']}")
        if songwriting := record.get("songwriting"):
            lines.append(f"Venice text model: {songwriting['model']}\nSong prompt: {songwriting['prompt']}")
        for key in ("title", "description", "style", "lyrics", "model", "duration"):
            if key in request:
                lines.append(f"{key.title()}: {request[key]}")
        if record.get("last_error"):
            lines.append(record["last_error"])
        if clip:
            if clip.get("error"):
                lines.append(str(clip["error"]))
            if clip.get("moderation_warning"):
                lines.append(str(clip["moderation_warning"]))
            for format, output in clip.get("outputs", {}).items():
                lines.append(f"{format.upper()}: {output.get('path') or output.get('error') or output.get('status')}")
        self.detail.setPlainText("\n\n".join(lines))

    def _refresh_history(self, select_number=None):
        self.rows = []
        self.history.setRowCount(0)
        if self.project is None:
            return
        selected_row = 0
        for record in reversed(self.project.data["generations"]):
            for index, clip in enumerate(record.get("clips") or [None], 1):
                row = self.history.rowCount()
                self.history.insertRow(row)
                self.rows.append((record, clip))
                if record["number"] == select_number and index == 1:
                    selected_row = row
                name = (clip or {}).get("title") or record["request"].get("title") or record["request"].get("description") or record["request"].get("style") or "Untitled song"
                status = (clip or {}).get("status") or record["status"]
                if record["status"] in ("paused", "interrupted"):
                    status = record["status"]
                output_values = []
                for format in ("mp3", "wav"):
                    output = (clip or {}).get("outputs", {}).get(format, {})
                    output_values.append("Saved" if output.get("path") else output.get("status", ""))
                values = [str(record["number"]), str(index) if clip else "", name, status, *output_values]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setToolTip(str(value))
                    self.history.setItem(row, column, item)
        if self.rows:
            self.history.selectRow(selected_row)
        self._show_detail()
        self._update_controls()

    def _show_project(self, project):
        self.stop_playback()
        self.project = project
        self.setWindowTitle(f"{project.data['project_name']} — Suno AI Music Project")
        self._update_project_label()
        self.settings.setValue("project_parent", str(project.file.parent.parent))
        self._set_draft(project.data["draft"])
        self._refresh_history()
        self._update_controls()

    def _update_project_label(self):
        project = self.project
        lines = [f"Project: {project.file}", f"Audio output: {project.paths.audio}"]
        lyrics = project.data.get("lyrics_export", {}).get("path")
        if lyrics:
            lines.append(f"Lyrics file: {project.paths.root / lyrics}")
        self.project_label.setText("\n".join(lines))

    def save_project(self):
        """Persist the current song form and generation history to the active JSON file."""
        if self.project is None or self.worker is not None:
            return False
        try:
            self.project.data["draft"] = self._draft()
            self.project.save()
        except Exception as exc:
            QMessageBox.warning(self, "Save project failed", str(exc))
            return False
        self._update_project_label()
        self.statusBar().showMessage(f"Saved {self.project.file.name}", 5000)
        return True

    def new_project(self):
        """Ask for a project name and parent directory, then create the manifest."""
        if self.project and not self.save_project():
            return
        name, accepted = QInputDialog.getText(self, "New Suno Music Project", "Project name")
        if not accepted:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose project parent directory",
                   self.settings.value("project_parent", str(Path.home())))
        if not parent:
            return
        try:
            self._show_project(MusicProject.create(parent, name))
        except Exception as exc:
            QMessageBox.warning(self, "Cannot create project", str(exc))

    def choose_project(self):
        """Choose an existing Suno project document from the filesystem."""
        if self.project and not self.save_project():
            return
        file, _ = QFileDialog.getOpenFileName(self, "Open Suno Music Project",
                  self.settings.value("project_parent", str(Path.home())), f"Suno Music Projects (*{PROJECT_SUFFIX})")
        if file:
            self.open_project(file)

    def open_project(self, path):
        """Load and display the given music project document."""
        try:
            self._show_project(MusicProject.load(path))
        except Exception as exc:
            QMessageBox.warning(self, "Cannot open project", str(exc))

    def open_guitar_drums(self):
        """Open the project's independent guitar-to-drums workflow."""
        if self.project is not None and self.worker is None and self.save_project():
            GuitarDrumsDialog(self.project, self).exec()

    def open_folder(self):
        """Reveal the active output directory using the system file manager."""
        if self.project:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.project.paths.root)))

    def connect_account(self):
        """Connect the account and refresh its available generation models."""
        if isinstance(self.worker, AccountWorker):
            self.worker.request_cancel()
            self.account_label.setText("Cancelling Suno connection…")
            self._update_controls()
            return
        if self.worker:
            return
        self.account_label.setText("Connecting to Suno…")
        self.worker = AccountWorker(self)
        self.worker.models_ready.connect(self.models_ready)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()
        self._update_controls()

    def choose_authorization_browser(self):
        """Choose and remember the Chrome profile for Suno sign-in."""
        current = authorization_chrome_profile()
        profiles = chrome_profiles()
        if current and current not in profiles:
            profiles[current] = f"{current} (unavailable)"
        choices = {"System default browser": ""}
        choices.update({f"Chrome — {name} ({directory})": directory for directory, name in profiles.items()})
        labels = list(choices)
        selected = list(choices.values()).index(current) if current in choices.values() else 0
        label, accepted = QInputDialog.getItem(self, "Suno Authorization Browser",
            "Choose the browser profile for future Suno sign-ins:", labels, selected, False)
        if accepted:
            set_authorization_chrome_profile(choices[label])
            self.statusBar().showMessage(f"Suno authorization browser: {label}", 5000)

    def models_ready(self, models):
        """Update model choices while retaining the current project's selection."""
        current = self.model.currentData()
        self.models = models
        self._set_models(models, current)
        self.account_label.setText("Suno account: connected")
        self.statusBar().showMessage(f"Connected to Suno — {len(models)} available models.", 5000)

    def _ensure_venice_key(self):
        if not self.venice_api_key:
            try:
                self.venice_api_key = get_venice_api_key()
            except OSError as exc:
                QMessageBox.warning(self, "Cannot read Venice API key", str(exc))
        if not self.venice_api_key:
            key, accepted = QInputDialog.getText(self, "Venice API Key", "Enter VENICE_API_KEY:", QLineEdit.Password)
            if accepted:
                self.venice_api_key = key.strip()
        return bool(self.venice_api_key)

    def refresh_venice_models(self):
        """Retrieve Venice's available text-to-text models using the user's API key."""
        if not self.project or self.worker or not self._ensure_venice_key():
            return
        self.worker = VeniceModelsWorker(self.venice_api_key, self)
        self.worker.models_ready.connect(self.venice_models_ready)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(self._worker_finished)
        self.statusBar().showMessage("Loading Venice text models…")
        self._update_controls()
        self.worker.start()

    def venice_models_ready(self, models):
        """Refresh the Venice model list while preserving the project's selection."""
        selected = self.venice_model.currentData()
        self.venice_models = models
        self._set_venice_models(selected)
        self.statusBar().showMessage(f"Loaded {len(models)} Venice text models.", 5000)

    def generate_song_draft(self):
        """Generate Suno-compatible lyrics and style from the current song prompt."""
        if not self.project or self.worker:
            return
        draft = self._draft()
        if not draft["description"].strip() or not draft["venice_model"]:
            return
        if not self._ensure_venice_key():
            return
        if draft["style"].strip() or (draft["lyrics"].strip() and not draft["instrumental"]):
            answer = QMessageBox.question(self, "Replace song draft",
                "Replace the existing music style and, for vocal songs, lyrics with a new Venice draft?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        model_id = draft["venice_model"]
        model = next((item for item in self.venice_models if item.id == model_id), SongwritingModel(model_id, model_id))
        self.worker = SongwritingWorker(self.venice_api_key, model, draft, self)
        self.worker.song_ready.connect(self.songwriting_ready)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(self._worker_finished)
        self.statusBar().showMessage(f"Writing song draft with {model.id}…")
        self._update_controls()
        self.worker.start()

    def songwriting_ready(self, result):
        """Apply the finished Venice draft and save its source prompt and model."""
        source = self.worker.draft
        self.songwriting = {"prompt": source["description"], "model": source["venice_model"]}
        self.style.setPlainText(result["style"])
        if not source["instrumental"]:
            self.lyrics.setPlainText(result["lyrics"])
        self.mode.setCurrentIndex(self.mode.findData("custom"))
        self.project.data["draft"] = self._draft()
        try:
            self.project.save()
        except Exception as exc:
            QMessageBox.warning(self, "Save project failed", str(exc))
            return
        self._update_project_label()
        self.statusBar().showMessage("Venice song draft ready. Review the draft before generating songs.")

    def _worker_error(self, error):
        if isinstance(self.worker, (VeniceModelsWorker, SongwritingWorker)):
            self.statusBar().showMessage("Venice request failed")
            QMessageBox.warning(self, "Venice request failed", error)
            return
        if isinstance(self.worker, AccountWorker):
            self.account_label.setText("Suno account: connection failed")
        QMessageBox.warning(self, "Suno request failed", error)

    def _worker_finished(self):
        worker = self.worker
        self.worker = None
        if isinstance(worker, GenerationWorker):
            record = worker.record
            self._refresh_history(record["number"])
            self.statusBar().showMessage(f"Request {record['number']}: {record['status']}")
        elif isinstance(worker, AccountWorker) and worker.cancel.is_set():
            self.account_label.setText("Suno account: connection cancelled")
            self.statusBar().showMessage("Suno connection cancelled.", 5000)
        worker.deleteLater()
        self._update_controls()

    def _start_generation(self, record):
        self.worker = GenerationWorker(self.project, record, self)
        self.worker.progress.connect(self.statusBar().showMessage)
        self.worker.credit_requested.connect(self._ask_download_credit)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()
        self._update_controls()

    def generate(self):
        """Persist the form and start a new two-take Suno request."""
        if self.project is None or self.worker:
            return
        try:
            record = self.project.new_generation(self._draft())
        except Exception as exc:
            QMessageBox.warning(self, "Cannot generate songs", str(exc))
            return
        self._update_project_label()
        self._refresh_history(record["number"])
        self._start_generation(record)

    def resume(self):
        """Continue a selected request or re-download its missing output files."""
        record, _ = self._current_selection()
        if record is not None and self.worker is None:
            self._start_generation(record)

    def pause(self):
        """Pause local work while retaining the remote clip IDs and project history."""
        if isinstance(self.worker, GenerationWorker):
            self.worker.request_pause()
            self.statusBar().showMessage("Pausing after the current Suno request…")
            self.pause_button.setEnabled(False)

    def _ask_download_credit(self, title, format):
        if not isinstance(self.worker, GenerationWorker):
            return
        answer = QMessageBox.question(self, "Suno download credit",
            f"Suno requires one download credit to unlock “{title}” ({format.upper()}). Spend the credit?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        self.worker.credit_answer(answer == QMessageBox.Yes)

    def play_selected(self):
        """Play a selected local MP3 or WAV using the system's Qt audio backend."""
        _, clip = self._current_selection()
        if not clip or not self.project:
            return
        outputs = clip.get("outputs", {})
        preferred = "wav" if self.history.currentColumn() == 5 else "mp3"
        formats = (preferred, "wav" if preferred == "mp3" else "mp3")
        for format in formats:
            relative = outputs.get(format, {}).get("path")
            if relative:
                path = self.project.resolve_output(relative)
                if path.is_file():
                    if self.player is None:
                        self.player = QMediaPlayer(self)
                        self.audio_output = QAudioOutput(self)
                        self.player.setAudioOutput(self.audio_output)
                        self.audio_output.setVolume(0.75)
                        self.player.errorOccurred.connect(
                            lambda _error, message: self.statusBar().showMessage(message))
                    self.player.setSource(QUrl.fromLocalFile(str(path)))
                    self.player.play()
                    self.statusBar().showMessage(f"Playing {path.name}")
                    return
        QMessageBox.information(self, "Audio unavailable", "Resume the request to download the missing audio.")

    def stop_playback(self):
        """Stop playback if the audio backend has been initialized."""
        if self.player is not None:
            self.player.stop()

    def closeEvent(self, event):
        """Save the form and preserve resumable state before exiting."""
        if self.worker:
            if isinstance(self.worker, GenerationWorker):
                self.pause()
            elif isinstance(self.worker, (VeniceModelsWorker, SongwritingWorker)):
                self.statusBar().showMessage("Wait for the current Venice request to finish before closing.")
            else:
                self.worker.request_cancel()
                self.account_label.setText("Cancelling Suno connection…")
                self._update_controls()
                self.statusBar().showMessage("Cancelling Suno connection. Close the window again when it finishes.")
            event.ignore()
            return
        if self.project and not self.save_project():
            event.ignore()
            return
        self.stop_playback()
        event.accept()


def main():
    """Start the standalone PySide6 project application."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", help="Optional Suno music project JSON to open")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    window = MusicProjectWindow(args.project)
    window.show()
    if credentials_path().exists():
        window.connect_account()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
