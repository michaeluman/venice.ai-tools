"""Qt desktop workspace for separating, enhancing, previewing and remixing WAV audio."""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QSlider, QSpinBox,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from modules.audio_post_processing import (
    AUDIO_EXTENSIONS, AudioProject, AudioTrack, TrackSettings, build_waveforms, create_project, export_stems,
    import_recordings, render_mix,
    render_track, separate_project,
)
from modules.audio_timeline import PRIMARY_RECORDING, SAMPLE_RATE, TimelineEdit
from modules.audio_timeline_gui import AudioTimelineWidget
from modules.music_video import OperationCancelled
from modules.qt_theme import theme_palette


class AudioWorker(QThread):
    """Run a cancellable audio operation away from the Qt event loop."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.cancel_event = threading.Event()

    def run(self):
        """Execute the operation and report its result or failure."""
        try:
            self.succeeded.emit(self.operation(self.cancel_event))
        except OperationCancelled:
            self.failed.emit("Operation cancelled.")
        except Exception as exc:
            self.failed.emit(str(exc))

    def cancel(self):
        """Request cancellation of the current operation."""
        self.cancel_event.set()


def _spin(minimum, maximum, suffix="", *, integer=False):
    widget = QSpinBox() if integer else QDoubleSpinBox()
    widget.setRange(minimum, maximum)
    widget.setSuffix(suffix)
    if not integer:
        widget.setDecimals(1)
        widget.setSingleStep(1)
    widget.setKeyboardTracking(False)
    return widget


class AudioPostProcessingWindow(QMainWindow):
    """Standalone mixer for original recordings and Demucs-separated audio stems."""

    def __init__(self, project_path=None):
        super().__init__()
        self.project = None
        self.worker = None
        self._on_job_success = None
        self.dirty = False
        self._pending_position = None
        self._preview_files = tempfile.TemporaryDirectory(prefix="audio-preview-")
        self._preview_number = 0
        self._waveforms_pending = False
        self._waveforms_loading = False
        self._waveform_range = None
        self._cached_waveforms = {}
        self._source_frames = 0
        self._cursor_frame = 0
        self._playback_offset = 0
        self._ignore_position = False
        self._selection_playback = False
        self._mixer_indices = []

        self.setWindowTitle("Audio Post-Processing")
        self.resize(1320, 900)
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.audio_output.setVolume(0.8)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.positionChanged.connect(self._position_changed)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.errorOccurred.connect(self._playback_error)

        self._build_ui()
        self._refresh_controls()
        if project_path is not None:
            self._load_project(project_path)

    def _build_ui(self):
        self._build_menus()
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        project_bar = QHBoxLayout()
        self.new_button = QPushButton("New from audio…")
        self.import_button = QPushButton("Import audio tracks…")
        self.open_button = QPushButton("Open project…")
        self.save_button = QPushButton("Save project")
        self.new_button.clicked.connect(self._new_project)
        self.import_button.clicked.connect(self._import_audio)
        self.open_button.clicked.connect(self._open_project)
        self.save_button.clicked.connect(self._save_project)
        for button in (self.new_button, self.open_button, self.import_button, self.save_button):
            project_bar.addWidget(button)
        project_bar.addStretch()
        self.project_label = QLabel("No project open")
        self.project_label.setWordWrap(True)
        project_bar.addWidget(self.project_label, 1)
        layout.addLayout(project_bar)

        separation = QGroupBox("Recording and source separation")
        separation_layout = QHBoxLayout(separation)
        self.recording_combo = QComboBox()
        self.recording_combo.setMinimumWidth(145)
        self.recording_combo.currentIndexChanged.connect(self._recording_changed)
        self.position_label = QLabel("Start 0.000 s")
        self.position_button = QPushButton("Position…")
        self.position_button.clicked.connect(self._position_recording)
        self.at_playhead_button = QPushButton("Move to playhead")
        self.at_playhead_button.clicked.connect(lambda: self._move_recording(self._cursor_frame))
        self.model_combo = QComboBox()
        self.model_combo.addItem("4 stems · vocals, drums, bass, other", "htdemucs")
        self.model_combo.addItem("6 stems · adds guitar and piano", "htdemucs_6s")
        self.separate_button = QPushButton("Extract stems")
        self.separate_button.clicked.connect(self._separate)
        self.source_folder_button = QPushButton("Open raw audio folder")
        self.source_folder_button.clicked.connect(self._open_source_folder)
        separation_layout.addWidget(QLabel("Recording"))
        separation_layout.addWidget(self.recording_combo, 1)
        separation_layout.addWidget(self.position_label)
        separation_layout.addWidget(self.position_button)
        separation_layout.addWidget(self.at_playhead_button)
        separation_layout.addWidget(self.model_combo, 1)
        separation_layout.addWidget(self.separate_button)
        separation_layout.addWidget(self.source_folder_button)
        layout.addWidget(separation)

        self.tabs = QTabWidget()
        self.timeline = AudioTimelineWidget()
        self.timeline.seekRequested.connect(self._seek_frame)
        self.timeline.trackSelected.connect(self._timeline_track_selected)
        self.timeline.trackStateChanged.connect(self._timeline_track_changed)
        self.timeline.editRequested.connect(self._edit_timeline)
        self.timeline.undoRequested.connect(self._undo_timeline)
        self.timeline.redoRequested.connect(self._redo_timeline)
        self.timeline.playSelectionRequested.connect(self._play_selection)
        self.timeline.exportSelectionRequested.connect(self._export_selection)
        self.timeline.refreshRequested.connect(self._queue_waveforms)
        self.timeline.loop.toggled.connect(self._update_loop)
        self.tabs.addTab(self.timeline, "Timeline")
        mixer_page = QWidget()
        workspace = QHBoxLayout(mixer_page)
        workspace.setContentsMargins(0, 4, 0, 0)
        mixer = QGroupBox("Mixer")
        mixer_layout = QVBoxLayout(mixer)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Track", "Gain (dB)", "Balance", "Mute", "Solo"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(41)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in ((1, 105), (2, 105), (3, 58), (4, 58)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.setMinimumWidth(530)
        self.table.currentCellChanged.connect(self._select_track)
        mixer_layout.addWidget(self.table, 1)
        mixer_controls = QHBoxLayout()
        self.master = _spin(-60, 24, " dB")
        self.master.valueChanged.connect(self._master_changed)
        mixer_controls.addWidget(QLabel("Master gain"))
        mixer_controls.addWidget(self.master)
        mixer_controls.addStretch()
        self.preview_track_button = QPushButton("Preview selected track")
        self.preview_track_button.clicked.connect(self._preview_track)
        mixer_layout.addLayout(mixer_controls)
        workspace.addWidget(mixer, 3)

        self.effects = QGroupBox("Selected track enhancement")
        effects_layout = QFormLayout(self.effects)
        self.effect_track = QLabel("Select a mixer track")
        effects_layout.addRow(self.effect_track)
        self.effect_widgets = {
            "noise_reduction": _spin(0, 30, " dB"),
            "low_eq": _spin(-18, 18, " dB"),
            "mid_eq": _spin(-18, 18, " dB"),
            "high_eq": _spin(-18, 18, " dB"),
            "highpass": _spin(0, 20000, " Hz", integer=True),
            "lowpass": _spin(20, 22050, " Hz", integer=True),
            "compression": QCheckBox("Even out loud peaks"),
        }
        self.effect_widgets["highpass"].setSpecialValueText("Off")
        self.effect_widgets["lowpass"].setValue(22050)
        labels = {
            "noise_reduction": "Noise reduction",
            "low_eq": "Bass · 120 Hz",
            "mid_eq": "Presence · 2.5 kHz",
            "high_eq": "Treble · 8 kHz",
            "highpass": "High-pass cutoff",
            "lowpass": "Low-pass cutoff",
            "compression": "Compression",
        }
        for key, widget in self.effect_widgets.items():
            effects_layout.addRow(labels[key], widget)
            signal = widget.toggled if key == "compression" else widget.valueChanged
            signal.connect(partial(self._effect_changed, key))
        self.effect_widgets["lowpass"].setToolTip("22050 Hz leaves the upper frequency range open.")
        self.reset_button = QPushButton("Reset track enhancements")
        self.reset_button.clicked.connect(self._reset_effects)
        effects_layout.addRow(self.reset_button)
        effects_layout.addRow(QLabel("Select a track to shape its sound.\nEdits are applied when previewing or exporting."))
        workspace.addWidget(self.effects, 2)
        self.tabs.addTab(mixer_page, "Mixer")
        layout.addWidget(self.tabs, 1)
        for keys, callback in (("Ctrl+Z", self._undo_timeline),
                               ("Ctrl+Shift+Z", self._redo_timeline),
                               ("Ctrl+Y", self._redo_timeline)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(callback)

        transport = QGroupBox("Listen and compare")
        transport_layout = QVBoxLayout(transport)
        playback_buttons = QHBoxLayout()
        self.original_button = QPushButton("Play recording source")
        self.mix_button = QPushButton("Render && play mix")
        self.pause_button = QPushButton("Play / Pause")
        self.stop_button = QPushButton("Stop")
        self.original_button.clicked.connect(self._preview_original)
        self.mix_button.clicked.connect(self._preview_mix)
        self.pause_button.clicked.connect(self._toggle_playback)
        self.stop_button.clicked.connect(self._stop_playback)
        for button in (self.original_button, self.mix_button, self.preview_track_button,
                       self.pause_button, self.stop_button):
            playback_buttons.addWidget(button)
        playback_buttons.addStretch()
        playback_buttons.addWidget(QLabel("Playback volume"))
        volume = QSlider(Qt.Horizontal)
        volume.setRange(0, 100)
        volume.setValue(80)
        volume.setMaximumWidth(140)
        volume.valueChanged.connect(lambda value: self.audio_output.setVolume(value / 100))
        playback_buttons.addWidget(volume)
        transport_layout.addLayout(playback_buttons)
        seek_layout = QHBoxLayout()
        self.playback_label = QLabel("Ready")
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(lambda ms: self._seek_frame(round(ms * SAMPLE_RATE / 1000)))
        self.time_label = QLabel("0:00 / 0:00")
        seek_layout.addWidget(self.playback_label)
        seek_layout.addWidget(self.seek, 1)
        seek_layout.addWidget(self.time_label)
        transport_layout.addLayout(seek_layout)
        layout.addWidget(transport)

        export_bar = QHBoxLayout()
        self.status = QLabel("Import a recorded or AI-generated WAV to begin.")
        self.status.setWordWrap(True)
        export_bar.addWidget(self.status, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(110)
        self.progress.hide()
        export_bar.addWidget(self.progress)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._cancel_job)
        export_bar.addWidget(self.cancel_button)
        self.export_stems_button = QPushButton("Export processed stems…")
        self.export_stems_button.clicked.connect(self._export_stems)
        self.export_mix_button = QPushButton("Export mix WAV…")
        self.export_mix_button.clicked.connect(self._export_mix)
        self.export_mix_button.setDefault(True)
        export_bar.addWidget(self.export_stems_button)
        export_bar.addWidget(self.export_mix_button)
        layout.addLayout(export_bar)

    def _build_menus(self):
        project_menu = self.menuBar().addMenu("&Project")
        self.new_action = project_menu.addAction("&New Project…")
        self.new_action.setShortcut(QKeySequence.New)
        self.new_action.triggered.connect(self._new_project)
        self.open_action = project_menu.addAction("&Open Project…")
        self.open_action.setShortcut(QKeySequence.Open)
        self.open_action.triggered.connect(self._open_project)
        self.save_action = project_menu.addAction("&Save Project")
        self.save_action.setShortcut(QKeySequence.Save)
        self.save_action.triggered.connect(self._save_project)
        project_menu.addSeparator()
        self.quit_action = project_menu.addAction("&Quit")
        self.quit_action.setShortcut(QKeySequence("Ctrl+Q"))
        self.quit_action.triggered.connect(self.close)

        help_menu = self.menuBar().addMenu("&Help")
        self.about_action = help_menu.addAction("&About Audio Post-Processing…")
        self.about_action.triggered.connect(self._show_about)

    def _show_about(self):
        QMessageBox.about(self, "About Audio Post-Processing",
                          "<h3>Audio Post-Processing</h3>"
                          "<p>Author: Michael Uman</p>"
                          "<p>Local audio waveform editing, stem separation, mixing and enhancement.</p>")

    def _refresh_controls(self):
        idle = self.worker is None
        ready = self.project is not None and idle
        for widget in (self.new_button, self.open_button, self.new_action, self.open_action):
            widget.setEnabled(idle)
        for widget in (self.save_button, self.save_action, self.import_button, self.recording_combo,
                       self.model_combo, self.separate_button, self.source_folder_button, self.table, self.master,
                       self.original_button, self.mix_button, self.export_stems_button,
                       self.export_mix_button):
            widget.setEnabled(ready)
        selected = ready and self.table.currentRow() >= 0
        self.effects.setEnabled(selected)
        self.preview_track_button.setEnabled(selected)
        self.cancel_button.setEnabled(not idle)
        self.progress.setVisible(not idle)
        self.timeline.setEnabled(ready)
        self.timeline.refresh_controls()
        self.pause_button.setEnabled(ready)
        self.stop_button.setEnabled(ready)
        self.position_button.setEnabled(ready and self.timeline.ready)
        self.at_playhead_button.setEnabled(ready and self.timeline.ready)

    def _project_changed(self):
        self.dirty = True
        self._display_project()

    def _display_project(self):
        if self.project:
            mark = " *" if self.dirty else ""
            self.project_label.setText(f"{self.project.root.name}{mark}")
            self.project_label.setToolTip(str(self.project.project_file))

    def _apply_project(self, project, *, keep_position=False, selected_recording=None):
        position = self._cursor_frame if keep_position else 0
        self._clear_playback()
        self.playback_label.setText("Ready")
        self.project = project
        self._source_frames = 0
        self.dirty = False
        self._display_project()
        self.model_combo.setCurrentIndex(self.model_combo.findData(project.model))
        with QSignalBlocker(self.master):
            self.master.setValue(project.master_gain)
        self._populate_recordings(selected_recording)
        if selected_recording:
            record = project.recording(selected_recording)
            self.timeline.selected_name = record.lane_name
        else:
            self.timeline.selected_name = ""
        self._populate_tracks()
        if selected_recording:
            self.timeline.selected_name = project.recording(selected_recording).lane_name
            self.recording_combo.setCurrentIndex(self.recording_combo.findData(selected_recording))
        self._cursor_frame = position
        self.seek.setRange(0, 0)
        self.time_label.setText("0:00.000 / 0:00.000")
        self.timeline.cursor = position
        self.timeline.selection = None
        self._queue_waveforms(reset=True)
        self._refresh_controls()

    def _populate_recordings(self, selected=None):
        selected = selected or self.recording_combo.currentData()
        with QSignalBlocker(self.recording_combo):
            self.recording_combo.clear()
            for record in self.project.active_recordings:
                self.recording_combo.addItem(record.name, record.id)
            index = self.recording_combo.findData(selected)
            self.recording_combo.setCurrentIndex(max(0, index))
        self._recording_changed()

    def _recording_changed(self, *_):
        if self.project and self.recording_combo.currentData():
            record = self.project.recording(self.recording_combo.currentData())
            if record.model:
                self.model_combo.setCurrentIndex(self.model_combo.findData(record.model))
            self._update_recording_position()

    def _update_recording_position(self):
        if self.project and self._source_frames and self.recording_combo.currentData():
            bounds = self.project.timeline.recording_bounds(self.recording_combo.currentData(),
                                                            self._source_frames)
            self.position_label.setText(f"Start {bounds[0] / SAMPLE_RATE:.3f} s" if bounds else "Not placed")
        else:
            self.position_label.setText("Start —")

    def _position_recording(self):
        if not self.timeline.ready or self.worker:
            return
        bounds = self.project.timeline.recording_bounds(self.recording_combo.currentData(), self._source_frames)
        if not bounds or bounds[0] == bounds[1]:
            self.status.setText("The recording has no remaining audio to position.")
            return
        seconds, accepted = QInputDialog.getDouble(
            self, "Position recording", "Start time (seconds)", bounds[0] / SAMPLE_RATE,
            0, max(86400, self.timeline.frames / SAMPLE_RATE), 3,
        )
        if accepted:
            self._move_recording(round(seconds * SAMPLE_RATE))

    def _move_recording(self, position):
        if not self.timeline.ready or self.worker:
            return
        try:
            history = self.project.timeline.move_recording(self.recording_combo.currentData(),
                                                          position, self._source_frames)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if history != self.project.timeline:
            self._cursor_frame = position
            self.timeline.selection = None
            self._change_history(history)

    def _populate_tracks(self):
        selected = self.timeline.selected_name
        names = {track.name for track in self.project.mixer_tracks}
        self._mixer_indices = [index for index, track in enumerate(self.project.tracks)
                               if track.name in names]
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self._mixer_indices))
            for row, index in enumerate(self._mixer_indices):
                track = self.project.tracks[index]
                self.table.setItem(row, 0, QTableWidgetItem(track.name))
                for column, key in ((1, "gain"), (2, "pan")):
                    widget = _spin(-60, 24) if key == "gain" else _spin(-100, 100)
                    widget.setValue(getattr(track.settings, key))
                    widget.valueChanged.connect(partial(self._track_changed, row, key))
                    self.table.setCellWidget(row, column, widget)
                for column, key in ((3, "mute"), (4, "solo")):
                    widget = QCheckBox()
                    widget.setStyleSheet("QCheckBox { padding-left: 18px; }")
                    widget.setChecked(getattr(track.settings, key))
                    widget.toggled.connect(partial(self._track_changed, row, key))
                    self.table.setCellWidget(row, column, widget)
            row = next((row for row, index in enumerate(self._mixer_indices)
                        if self.project.tracks[index].name == selected), None)
            if row is None:
                recording_id = self.recording_combo.currentData()
                row = next((row for row, index in enumerate(self._mixer_indices)
                            if self.project.tracks[index].recording_id == recording_id), 0)
            self.table.setCurrentCell(row, 0)
        self._select_track()

    def _select_track(self, *_):
        row = self.table.currentRow()
        if self.project is None or not 0 <= row < len(self._mixer_indices):
            self.effect_track.setText("Select a mixer track")
            self._refresh_controls()
            return
        track = self.project.tracks[self._mixer_indices[row]]
        self.timeline.select_track(track.name)
        if self.tabs.currentIndex() == 1:
            self.recording_combo.setCurrentIndex(self.recording_combo.findData(track.recording_id))
        self.effect_track.setText(track.name)
        blockers = [QSignalBlocker(widget) for widget in self.effect_widgets.values()]
        try:
            self.effect_widgets["highpass"].setMaximum(20000)
            self.effect_widgets["lowpass"].setMinimum(20)
            for key, widget in self.effect_widgets.items():
                value = getattr(track.settings, key)
                if key == "compression":
                    widget.setChecked(value)
                else:
                    widget.setValue(value)
            self._update_cutoff_ranges()
        finally:
            for blocker in blockers:
                blocker.unblock()
        self._refresh_controls()

    def _update_cutoff_ranges(self):
        highpass = self.effect_widgets["highpass"]
        lowpass = self.effect_widgets["lowpass"]
        highpass.setMaximum(min(20000, lowpass.value() - 1))
        lowpass.setMinimum(max(20, highpass.value() + 1))

    def _track_changed(self, row, key, value):
        index = self._mixer_indices[row]
        track = self.project.tracks[index]
        settings = replace(track.settings, **{key: value})
        self.project.tracks[index] = replace(track, settings=settings)
        self.timeline.update_track_settings(self.project.tracks[index])
        self._project_changed()

    def _effect_changed(self, key, value):
        row = self.table.currentRow()
        if row < 0:
            return
        self._track_changed(row, key, value)
        if key in ("highpass", "lowpass"):
            self._update_cutoff_ranges()

    def _reset_effects(self):
        index = self._mixer_indices[self.table.currentRow()]
        track = self.project.tracks[index]
        previous = track.settings
        settings = TrackSettings(gain=previous.gain, pan=previous.pan,
                                 mute=previous.mute, solo=previous.solo)
        self.project.tracks[index] = replace(track, settings=settings)
        self._select_track()
        self._project_changed()

    def _master_changed(self, value):
        if self.project:
            self.project.master_gain = value
            self._project_changed()

    def _save_project(self):
        if not self.project:
            return True
        try:
            self.project.save()
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return False
        self.dirty = False
        self._display_project()
        self.status.setText(f"Saved {self.project.project_file}")
        return True

    def _confirm_leave(self):
        if not self.dirty:
            return True
        result = QMessageBox.question(
            self, "Save project changes?", "Save changes to the current audio project?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if result == QMessageBox.Save:
            return self._save_project()
        return result == QMessageBox.Discard

    def _new_project(self):
        if not self._confirm_leave():
            return
        sources, _ = QFileDialog.getOpenFileNames(self, "Choose audio recordings", "", self._audio_filter())
        if not sources:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose parent folder for audio project",
                                                   str(Path(sources[0]).parent))
        if parent:
            self._start_job("Importing audio recordings…",
                            lambda cancel: create_project(sources[0], parent, cancel, additional_sources=sources[1:]),
                            self._new_project_ready)

    @staticmethod
    def _audio_filter():
        extensions = " ".join(f"*{suffix} *{suffix.upper()}" for suffix in sorted(AUDIO_EXTENSIONS))
        return f"Audio files ({extensions})"

    def _import_audio(self):
        sources, _ = QFileDialog.getOpenFileNames(self, "Import audio tracks", "", self._audio_filter())
        if not sources:
            return
        seconds, accepted = QInputDialog.getDouble(
            self, "Place imported recordings", "Start time (seconds)", self._cursor_frame / SAMPLE_RATE,
            0, max(86400, self.timeline.frames / SAMPLE_RATE), 3,
        )
        if accepted:
            position = round(seconds * SAMPLE_RATE)
            self._start_job("Importing audio recordings…",
                            lambda cancel: import_recordings(self.project, sources, position, cancel),
                            lambda project: self._apply_project(project, keep_position=True,
                                                                selected_recording=project.active_recordings[-1].id))

    def _new_project_ready(self, project):
        self._apply_project(project)
        self.status.setText("Original audio imported. Extract stems or enhance the full recording.")

    def _open_project(self):
        if not self._confirm_leave():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open audio project", "", "Audio project (project.json);;JSON (*.json)")
        if path:
            self._load_project(path)

    def _load_project(self, path):
        try:
            self._apply_project(AudioProject.load(path))
            self.status.setText("Project opened.")
        except Exception as exc:
            QMessageBox.critical(self, "Open failed", str(exc))

    def _separate(self):
        model = self.model_combo.currentData()
        recording_id = self.recording_combo.currentData()
        self._start_job("Separating audio with Demucs… First use may download model weights.",
                        lambda cancel: separate_project(self.project, model, cancel, recording_id=recording_id),
                        lambda project: self._stems_ready(project, recording_id))

    def _stems_ready(self, project, recording_id):
        self._apply_project(project, keep_position=True, selected_recording=recording_id)
        self.status.setText(f"Extracted stems for {project.recording(recording_id).name}.")

    def _open_source_folder(self):
        from PySide6.QtGui import QDesktopServices

        record = self.project.recording(self.recording_combo.currentData())
        tracks = [track for track in self.project.mixer_tracks if track.recording_id == record.id]
        target = tracks[0].path.parent if tracks else record.path.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _start_job(self, text, operation, on_success):
        if self.worker is not None:
            return
        self._ignore_position = True
        self.player.stop()
        self._ignore_position = False
        self.status.setText(text)
        self._on_job_success = on_success
        self.worker = AudioWorker(operation, self)
        self.worker.succeeded.connect(self._job_succeeded)
        self.worker.failed.connect(self._job_failed)
        self.worker.finished.connect(self._job_finished)
        self.worker.start()
        self._refresh_controls()

    @Slot(object)
    def _job_succeeded(self, result):
        self._on_job_success(result)

    @Slot(str)
    def _job_failed(self, text):
        self.status.setText(text.splitlines()[0])
        if self._waveforms_loading:
            self.timeline.set_busy("Waveforms unavailable. Use Refresh waveforms to retry.")
        if text != "Operation cancelled.":
            QMessageBox.critical(self, "Audio processing failed", text)

    @Slot()
    def _job_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._on_job_success = None
        self._waveforms_loading = False
        self._refresh_controls()
        if self._waveforms_pending:
            self._load_waveforms()

    def _cancel_job(self):
        if self.worker:
            self.worker.cancel()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling…")

    def _queue_waveforms(self, *, reset=False):
        if self.project is None:
            return
        visible = self.timeline.visible_range()
        fit_all = visible and visible[0] <= 0 and visible[1] >= self.timeline.frames / SAMPLE_RATE - 0.001
        self._waveform_range = None if reset or fit_all else visible
        self._waveforms_pending = True
        self.timeline.set_busy("Preparing synchronized waveforms…")
        if self.worker is None:
            self._load_waveforms()

    def _load_waveforms(self):
        self._waveforms_pending = False
        self._waveforms_loading = True
        directory = Path(self._preview_files.name) / "waveforms"
        directory.mkdir(exist_ok=True)
        self._start_job("Preparing synchronized waveforms…",
                        lambda cancel: build_waveforms(self.project, directory, cancel,
                                                       previous=self._cached_waveforms),
                        self._waveforms_ready)

    def _waveforms_ready(self, result):
        self._source_frames, data = result
        length = self.project.timeline.length(self._source_frames)
        self._cursor_frame = min(self._cursor_frame, length)
        self.timeline.cursor = self._cursor_frame
        self.timeline.set_waveforms(self.project, self._source_frames, data,
                                    visible_range=self._waveform_range)
        current = {waveform.path for waveform in data.values()}
        for waveform in self._cached_waveforms.values():
            if waveform.path not in current:
                waveform.path.unlink(missing_ok=True)
        self._cached_waveforms = data
        self.seek.setMaximum(round(length * 1000 / SAMPLE_RATE))
        self._set_cursor(self._cursor_frame)
        self._update_recording_position()
        self.status.setText("Waveforms ready. Select a range or click to seek.")

    def _timeline_track_selected(self, name):
        if self.project:
            lane = next((track for track in self.project.timeline_tracks if track.name == name), None)
            if lane:
                self.recording_combo.setCurrentIndex(self.recording_combo.findData(lane.recording_id))
            for row, index in enumerate(self._mixer_indices):
                track = self.project.tracks[index]
                if track.name == name:
                    if row != self.table.currentRow():
                        self.table.setCurrentCell(row, 0)
                    return

    def _timeline_track_changed(self, name, key, value):
        for row, index in enumerate(self._mixer_indices):
            track = self.project.tracks[index]
            if track.name == name:
                column = 3 if key == "mute" else 4
                self.table.cellWidget(row, column).setChecked(value)
                return

    def _edit_timeline(self, kind):
        if self.worker or not self.timeline.ready:
            return
        if kind == "split":
            start = end = self._cursor_frame
        elif self.timeline.selection:
            start, end = self.timeline.selection
        else:
            return
        scope = self.timeline.scope.currentData()
        track = self.timeline.selected_name if scope is False else None
        recording = None
        if scope == "recording":
            lane = next(item for item in self.project.timeline_tracks if item.name == self.timeline.selected_name)
            recording = lane.recording_id
        try:
            edit = TimelineEdit(kind, start, end, track, recording)
            history = self.project.timeline.append(edit, self._source_frames)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if kind == "cut":
            self._cursor_frame = start
            self.timeline.selection = None
        elif kind == "trim" and track is None and recording is None:
            self._cursor_frame = 0
            self.timeline.selection = None
        self._change_history(history)

    def _undo_timeline(self):
        if self.project and self.worker is None and self.project.timeline.cursor:
            self.timeline.selection = None
            self._change_history(self.project.timeline.undo())

    def _redo_timeline(self):
        if self.project and self.worker is None and self.project.timeline.cursor < len(self.project.timeline.edits):
            self.timeline.selection = None
            self._change_history(self.project.timeline.redo())

    def _change_history(self, history):
        self._clear_playback()
        self.playback_label.setText("Ready")
        before = {record.id for record in self.project.active_recordings}
        self.project.timeline = history
        if before != {record.id for record in self.project.active_recordings}:
            self._populate_recordings()
            self._populate_tracks()
        self._project_changed()
        self._queue_waveforms()

    def _preview_path(self):
        self._preview_number += 1
        return Path(self._preview_files.name) / f"preview-{self._preview_number}.wav"

    def _preview_original(self):
        position = self._cursor_frame
        record = self.project.recording(self.recording_combo.currentData())
        if not self.project.timeline.active and record.id == PRIMARY_RECORDING:
            self._play(record.path, record.lane_name, position)
            return
        track = AudioTrack(record.lane_name, record.path, recording_id=record.id)
        self._render_preview(record.lane_name, position, track, enhancements=False)

    def _preview_mix(self):
        self._render_preview("Remix", self._cursor_frame)

    def _preview_track(self):
        if self.tabs.currentWidget() == self.timeline and self.timeline.ready:
            name = self.timeline.selected_name
            track = next((track for track in self.project.mixer_tracks if track.name == name), None)
            if track is None:
                lane = next(item for item in self.project.timeline_tracks if item.name == name)
                self._render_preview(lane.name, self._cursor_frame, lane, enhancements=False)
                return
        else:
            track = self.project.tracks[self._mixer_indices[self.table.currentRow()]]
        self._render_preview(track.name, self._cursor_frame, track)

    def _render_preview(self, label, position, track=None, *, frame_range=None, enhancements=True):
        path = self._preview_path()
        self._start_job(f"Rendering {label.lower()}…",
                        lambda cancel: self._render_target(path, cancel, track, frame_range, enhancements),
                        lambda result: self._play(result, label, position, frame_range))

    def _render_target(self, path, cancel, track, frame_range, enhancements):
        if track is None:
            return render_mix(self.project, path, cancel, frame_range=frame_range)
        return render_track(track, path, cancel, project=self.project, frame_range=frame_range,
                            enhancements=enhancements)

    def _selection_target(self):
        target = self.timeline.play_target.currentData()
        if target == "mix":
            return "Remix", None, True
        if target == "original":
            record = self.project.recording(self.recording_combo.currentData())
            return record.lane_name, AudioTrack(record.lane_name, record.path, recording_id=record.id), False
        name = self.timeline.selected_name
        track = next((track for track in self.project.mixer_tracks if track.name == name), None)
        if track is None:
            lane = next(track for track in self.project.timeline_tracks if track.name == name)
            return lane.name, lane, False
        return track.name, track, True

    def _play_selection(self):
        if self.worker or not self.timeline.selection:
            return
        label, track, enhancements = self._selection_target()
        self._render_preview(f"{label} selection", self.timeline.selection[0], track,
                             frame_range=self.timeline.selection, enhancements=enhancements)

    def _export_selection(self):
        if self.worker or not self.timeline.selection:
            return
        label, track, enhancements = self._selection_target()
        frame_range = self.timeline.selection
        default = self.project.root / f"{label.lower()}-selection.wav"
        path, _ = QFileDialog.getSaveFileName(self, "Export selected audio", str(default), "WAV (*.wav)")
        if path:
            if not path.lower().endswith(".wav"):
                path += ".wav"
            self._start_job("Exporting selected audio…",
                            lambda cancel: self._render_target(path, cancel, track, frame_range, enhancements),
                            lambda result: self.status.setText(f"Exported {result}"))

    def _play(self, path, label, position=0, frame_range=None):
        self._clear_playback()
        self.playback_label.setText(label)
        self.status.setText(f"Playing {label.lower()}.")
        self._selection_playback = frame_range is not None
        self._playback_offset = frame_range[0] if frame_range else 0
        self._pending_position = max(0, round((position - self._playback_offset) * 1000 / SAMPLE_RATE))
        self._set_cursor(position)
        self._update_loop()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()
        self._prune_previews(path)

    def _prune_previews(self, current):
        for path in Path(self._preview_files.name).glob("preview-*.wav"):
            if path != current:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _clear_playback(self):
        self._ignore_position = True
        self.player.stop()
        self.player.setSource(QUrl())
        self._ignore_position = False
        self._playback_offset = 0
        self._selection_playback = False
        self._pending_position = None
        self.player.setLoops(QMediaPlayer.Loops.Once)

    def _update_loop(self, *_):
        loops = QMediaPlayer.Loops.Infinite if self._selection_playback and self.timeline.loop.isChecked() else QMediaPlayer.Loops.Once
        self.player.setLoops(loops)

    def _media_status(self, status):
        if self._pending_position is not None and status in (
            QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
        ):
            position = min(self._pending_position, self.player.duration())
            self._pending_position = None
            self.player.setPosition(position)

    def _toggle_playback(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif not self.player.source().isEmpty():
            self.player.play()
        elif self.project and self.worker is None:
            self._preview_mix()

    def _stop_playback(self):
        self.player.stop()
        self._set_cursor(self._playback_offset)

    def _seek_frame(self, frame):
        local_frame = frame - self._playback_offset
        duration = round(self.player.duration() * SAMPLE_RATE / 1000)
        if not self.player.source().isEmpty():
            if 0 <= local_frame <= duration:
                self.player.setPosition(round(local_frame * 1000 / SAMPLE_RATE))
            else:
                self._clear_playback()
                self.playback_label.setText("Ready")
        self._set_cursor(frame)

    def _duration_changed(self, duration):
        if not self._source_frames and not self._ignore_position:
            self.seek.setMaximum(duration)
        self._position_changed(self.player.position())

    def _position_changed(self, position):
        if self._ignore_position or self._pending_position is not None or self.player.source().isEmpty():
            return
        self._set_cursor(self._playback_offset + round(position * SAMPLE_RATE / 1000))

    def _set_cursor(self, frame):
        limit = (self.project.timeline.length(self._source_frames) if self._source_frames
                 else round(self.player.duration() * SAMPLE_RATE / 1000))
        self._cursor_frame = min(limit, max(0, frame))
        self.timeline.set_cursor(self._cursor_frame)
        position = round(self._cursor_frame * 1000 / SAMPLE_RATE)
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        self.time_label.setText(f"{self._format_time(position)} / {self._format_time(round(limit * 1000 / SAMPLE_RATE))}")

    @staticmethod
    def _format_time(milliseconds):
        minutes, seconds = divmod(max(0, milliseconds) / 1000, 60)
        return f"{int(minutes)}:{seconds:06.3f}"

    def _playback_error(self, error, message):
        if error != QMediaPlayer.NoError:
            self.status.setText(f"Playback unavailable: {message}")

    def _export_mix(self):
        default = self.project.root / "remix.wav"
        path, _ = QFileDialog.getSaveFileName(self, "Export mix WAV", str(default), "WAV (*.wav)")
        if path:
            if not path.lower().endswith(".wav"):
                path += ".wav"
            self._start_job("Exporting mix…",
                            lambda cancel: render_mix(self.project, path, cancel),
                            lambda result: self.status.setText(f"Exported {result}"))

    def _export_stems(self):
        parent = QFileDialog.getExistingDirectory(self, "Choose processed stem destination", str(self.project.root))
        if parent:
            self._start_job("Exporting processed stems…",
                            lambda cancel: export_stems(self.project, parent, cancel),
                            lambda result: self.status.setText(f"Exported stems to {result}"))

    def closeEvent(self, event):
        """Keep active operations safe and prompt for unsaved mixer settings."""
        if self.worker:
            self._cancel_job()
            event.ignore()
        elif not self._confirm_leave():
            event.ignore()
        else:
            self.player.stop()
            self.player.setSource(QUrl())
            self._preview_files.cleanup()
            event.accept()


def main(argv=None):
    """Start Audio Post-Processing, optionally with a native project document."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, help="Existing audio project.json to open")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Audio Post-Processing")
    app.setStyle("Fusion")
    app.setPalette(theme_palette("dark"))
    window = AudioPostProcessingWindow(args.project)
    window.show()
    return app.exec()
