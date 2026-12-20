"""Qt desktop workspace for separating, enhancing, previewing and remixing WAV audio."""

from __future__ import annotations

import sys
import tempfile
import threading
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QSlider, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from modules.audio_post_processing import (
    AudioProject, TrackSettings, create_project, export_stems, render_mix,
    render_track, separate_project,
)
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

    def __init__(self):
        super().__init__()
        self.project = None
        self.worker = None
        self._on_job_success = None
        self.dirty = False
        self._pending_position = None
        self._preview_files = tempfile.TemporaryDirectory(prefix="audio-preview-")
        self._preview_number = 0

        self.setWindowTitle("Audio Post-Processing")
        self.resize(1120, 670)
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

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        project_bar = QHBoxLayout()
        self.new_button = QPushButton("New from WAV…")
        self.open_button = QPushButton("Open project…")
        self.save_button = QPushButton("Save project")
        self.new_button.clicked.connect(self._new_project)
        self.open_button.clicked.connect(self._open_project)
        self.save_button.clicked.connect(self._save_project)
        for button in (self.new_button, self.open_button, self.save_button):
            project_bar.addWidget(button)
        project_bar.addStretch()
        self.project_label = QLabel("No project open")
        self.project_label.setWordWrap(True)
        project_bar.addWidget(self.project_label, 1)
        layout.addLayout(project_bar)

        separation = QGroupBox("Source separation")
        separation_layout = QHBoxLayout(separation)
        self.model_combo = QComboBox()
        self.model_combo.addItem("4 stems · vocals, drums, bass, other", "htdemucs")
        self.model_combo.addItem("6 stems · adds guitar and piano", "htdemucs_6s")
        self.separate_button = QPushButton("Extract stems")
        self.separate_button.clicked.connect(self._separate)
        self.source_folder_button = QPushButton("Open raw audio folder")
        self.source_folder_button.clicked.connect(self._open_source_folder)
        separation_layout.addWidget(QLabel("Demucs model"))
        separation_layout.addWidget(self.model_combo, 1)
        separation_layout.addWidget(self.separate_button)
        separation_layout.addWidget(self.source_folder_button)
        layout.addWidget(separation)

        workspace = QHBoxLayout()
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
        mixer_controls.addWidget(self.preview_track_button)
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
        layout.addLayout(workspace, 1)

        transport = QGroupBox("Listen and compare")
        transport_layout = QVBoxLayout(transport)
        playback_buttons = QHBoxLayout()
        self.original_button = QPushButton("Play original")
        self.mix_button = QPushButton("Render && play mix")
        self.pause_button = QPushButton("Play / Pause")
        self.stop_button = QPushButton("Stop")
        self.original_button.clicked.connect(self._preview_original)
        self.mix_button.clicked.connect(self._preview_mix)
        self.pause_button.clicked.connect(self._toggle_playback)
        self.stop_button.clicked.connect(self.player.stop)
        for button in (self.original_button, self.mix_button, self.pause_button, self.stop_button):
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
        self.seek.sliderMoved.connect(self.player.setPosition)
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

    def _refresh_controls(self):
        idle = self.worker is None
        ready = self.project is not None and idle
        for widget in (self.new_button, self.open_button):
            widget.setEnabled(idle)
        for widget in (self.save_button, self.model_combo, self.separate_button,
                       self.source_folder_button, self.table, self.master,
                       self.original_button, self.mix_button, self.export_stems_button,
                       self.export_mix_button):
            widget.setEnabled(ready)
        selected = ready and self.table.currentRow() >= 0
        self.effects.setEnabled(selected)
        self.preview_track_button.setEnabled(selected)
        self.cancel_button.setEnabled(not idle)
        self.progress.setVisible(not idle)

    def _project_changed(self):
        self.dirty = True
        self._display_project()

    def _display_project(self):
        if self.project:
            mark = " *" if self.dirty else ""
            self.project_label.setText(f"{self.project.root.name}{mark}")
            self.project_label.setToolTip(str(self.project.project_file))

    def _apply_project(self, project):
        self.player.stop()
        self.player.setSource(QUrl())
        self.playback_label.setText("Ready")
        self.project = project
        self.dirty = False
        self._display_project()
        self.model_combo.setCurrentIndex(self.model_combo.findData(project.model))
        with QSignalBlocker(self.master):
            self.master.setValue(project.master_gain)
        self._populate_tracks()
        self._refresh_controls()

    def _populate_tracks(self):
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self.project.tracks))
            for row, track in enumerate(self.project.tracks):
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
            self.table.setCurrentCell(0, 0)
        self._select_track()

    def _select_track(self, *_):
        row = self.table.currentRow()
        if self.project is None or not 0 <= row < len(self.project.tracks):
            self.effect_track.setText("Select a mixer track")
            self._refresh_controls()
            return
        track = self.project.tracks[row]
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
        track = self.project.tracks[row]
        settings = replace(track.settings, **{key: value})
        self.project.tracks[row] = replace(track, settings=settings)
        self._project_changed()

    def _effect_changed(self, key, value):
        row = self.table.currentRow()
        if row < 0:
            return
        self._track_changed(row, key, value)
        if key in ("highpass", "lowpass"):
            self._update_cutoff_ranges()

    def _reset_effects(self):
        row = self.table.currentRow()
        track = self.project.tracks[row]
        previous = track.settings
        settings = TrackSettings(gain=previous.gain, pan=previous.pan,
                                 mute=previous.mute, solo=previous.solo)
        self.project.tracks[row] = replace(track, settings=settings)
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
            self, "Save mixer settings?", "Save changes to the current audio project?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if result == QMessageBox.Save:
            return self._save_project()
        return result == QMessageBox.Discard

    def _new_project(self):
        if not self._confirm_leave():
            return
        source, _ = QFileDialog.getOpenFileName(self, "Choose source WAV", "", "WAV audio (*.wav *.WAV)")
        if not source:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose parent folder for audio project",
                                                   str(Path(source).parent))
        if parent:
            self._start_job("Importing original audio…",
                            lambda cancel: create_project(source, parent, cancel),
                            self._new_project_ready)

    def _new_project_ready(self, project):
        self._apply_project(project)
        self.status.setText("Original audio imported. Extract stems or enhance the full recording.")

    def _open_project(self):
        if not self._confirm_leave():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open audio project", "", "Audio project (project.json);;JSON (*.json)")
        if path:
            try:
                self._apply_project(AudioProject.load(path))
                self.status.setText("Project opened.")
            except Exception as exc:
                QMessageBox.critical(self, "Open failed", str(exc))

    def _separate(self):
        model = self.model_combo.currentData()
        self._start_job("Separating audio with Demucs… First use may download model weights.",
                        lambda cancel: separate_project(self.project, model, cancel),
                        self._stems_ready)

    def _stems_ready(self, project):
        self._apply_project(project)
        self.status.setText(f"Extracted {len(project.tracks)} tracks. Select a track to enhance its sound.")

    def _open_source_folder(self):
        from PySide6.QtGui import QDesktopServices

        target = self.project.tracks[0].path.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _start_job(self, text, operation, on_success):
        if self.worker is not None:
            return
        self.player.stop()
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
        if text != "Operation cancelled.":
            QMessageBox.critical(self, "Audio processing failed", text)

    @Slot()
    def _job_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._on_job_success = None
        self._refresh_controls()

    def _cancel_job(self):
        if self.worker:
            self.worker.cancel()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling…")

    def _preview_path(self):
        self._preview_number += 1
        return Path(self._preview_files.name) / f"preview-{self._preview_number}.wav"

    def _preview_original(self):
        self._play(self.project.source, "Original", self.player.position())

    def _preview_mix(self):
        path = self._preview_path()
        position = self.player.position()
        self._start_job("Rendering current mix…",
                        lambda cancel: render_mix(self.project, path, cancel),
                        lambda result: self._mix_ready(result, position))

    def _mix_ready(self, path, position):
        self._play(path, "Remix", position)

    def _preview_track(self):
        track = self.project.tracks[self.table.currentRow()]
        path = self._preview_path()
        self._start_job(f"Rendering {track.name}…",
                        lambda cancel: render_track(track, path, cancel),
                        lambda result: self._play(result, track.name))

    def _play(self, path, label, position=0):
        self.player.stop()
        self.playback_label.setText(label)
        self.status.setText(f"Playing {label.lower()}.")
        self._pending_position = max(0, position)
        url = QUrl.fromLocalFile(str(path))
        if self.player.source() == url:
            self.player.setPosition(min(position, self.player.duration()))
            self._pending_position = None
        else:
            self.player.setSource(url)
        self.player.play()
        self._prune_previews(path)

    def _prune_previews(self, current):
        for path in Path(self._preview_files.name).glob("preview-*.wav"):
            if path != current:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _media_status(self, status):
        if self._pending_position is not None and status in (
            QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia,
        ):
            self.player.setPosition(min(self._pending_position, self.player.duration()))
            self._pending_position = None

    def _toggle_playback(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif not self.player.source().isEmpty():
            self.player.play()

    def _duration_changed(self, duration):
        self.seek.setMaximum(duration)
        self._position_changed(self.player.position())

    def _position_changed(self, position):
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        self.time_label.setText(f"{self._format_time(position)} / {self._format_time(self.player.duration())}")

    @staticmethod
    def _format_time(milliseconds):
        minutes, seconds = divmod(max(0, milliseconds) // 1000, 60)
        return f"{minutes}:{seconds:02d}"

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


def main():
    """Start the local audio post-processing desktop application."""
    app = QApplication(sys.argv)
    app.setApplicationName("Audio Post-Processing")
    app.setStyle("Fusion")
    app.setPalette(theme_palette("dark"))
    window = AudioPostProcessingWindow()
    window.show()
    return app.exec()
