"""Desktop launcher for importing Suno takes, publishing mixes and opening NLVE."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QSettings, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from modules.audio_post_processing_gui import AudioWorker
from modules.production_project import PROJECT_FILE, ProductionProject, owned_path, read_suno_takes
from modules.qt_theme import add_theme_menu
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.suno_music_project import PROJECT_SUFFIX


class ProductionWindow(QMainWindow):
    """Open and manage a production through the existing audio and video tools."""

    def __init__(self, project=None):
        super().__init__()
        self.settings = QSettings("VeniceAI", "ProductionProject")
        self.project = None
        self.worker = None
        self.resize(800, 580)
        self.setWindowTitle("Venice.ai Production Project")

        menu = self.menuBar().addMenu("&File")
        self.new_action = menu.addAction("New Production…", self._new, "Ctrl+N")
        self.open_action = menu.addAction("Open Production…", self._open, "Ctrl+O")
        add_quit_action(self, menu)
        add_full_screen_menu(self)
        add_about_menu(self, "Venice AI Production Project",
                       "Organize Suno recordings, editable audio mixes, and portable non-linear video timelines.")

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        controls = QHBoxLayout()
        self.title = QLabel("Open or create a production")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        font = self.title.font()
        font.setPointSize(17)
        font.setBold(True)
        self.title.setFont(font)
        controls.addWidget(self.title, 1)
        self.import_button = QPushButton("Import Suno Take…")
        self.import_button.clicked.connect(self._import)
        controls.addWidget(self.import_button)
        layout.addLayout(controls)

        form = QFormLayout()
        self.take = QComboBox()
        self.take.currentIndexChanged.connect(self._select_take)
        form.addRow("Suno take", self.take)
        self.audio_button = QPushButton("Open Audio Post-Processing")
        self.audio_button.clicked.connect(self._open_audio)
        self.publish_button = QPushButton("Publish Saved Mix")
        self.publish_button.clicked.connect(self._publish)
        audio_actions = QHBoxLayout()
        audio_actions.addWidget(self.audio_button)
        audio_actions.addWidget(self.publish_button)
        audio_actions.addStretch()
        form.addRow(audio_actions)
        self.mix = QComboBox()
        self.mix.currentIndexChanged.connect(self._update_controls)
        form.addRow("Published mix", self.mix)
        self.editor_button = QPushButton("Open NLVE Timeline")
        self.editor_button.clicked.connect(self._open_editor)
        form.addRow(self.editor_button)
        layout.addLayout(form)

        lyrics_label = QLabel("Lyrics from the selected Suno generation")
        self.lyrics = QPlainTextEdit()
        self.lyrics.setReadOnly(True)
        lyrics_label.setBuddy(self.lyrics)
        layout.addWidget(lyrics_label)
        layout.addWidget(self.lyrics, 1)

        progress_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._cancel)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.cancel_button)
        layout.addLayout(progress_row)

        add_theme_menu(self, self.settings)
        self.statusBar().showMessage("Create or open a production from the File menu.")
        if project is not None:
            self._set_project(project)
        else:
            self._update_controls()

    def _new(self):
        name, accepted = QInputDialog.getText(self, "New Production", "Production name")
        if not accepted:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose the parent folder", str(Path.home()))
        if parent:
            try:
                self._set_project(ProductionProject.create(parent, name))
            except (OSError, ValueError) as exc:
                self._error(exc)

    def _open(self):
        starting_dir = str(self.project.root) if self.project else str(Path.home())
        file, _ = QFileDialog.getOpenFileName(self, "Open Production", starting_dir,
                                             f"Production manifest ({PROJECT_FILE})")
        if file:
            try:
                self._set_project(ProductionProject.load(file))
            except (OSError, ValueError) as exc:
                self._error(exc)

    def _set_project(self, project):
        self.project = project
        self.title.setText(project.name)
        self._refresh_takes()
        self.statusBar().showMessage(f"Opened {project.name}.")

    def _refresh_takes(self, take_id=None):
        with QSignalBlocker(self.take):
            self.take.clear()
            for take in self.project.takes:
                self.take.addItem(f"{take.title}  ·  Generation {take.generation}, take {take.number}", take)
            if take_id is not None:
                self.take.setCurrentIndex(next(index for index in range(self.take.count())
                                               if self.take.itemData(index).id == take_id))
        self._select_take()

    def _select_take(self):
        take = self.take.currentData()
        with QSignalBlocker(self.mix):
            self.mix.clear()
            if take is not None:
                for mix in reversed(self.project.mixes):
                    if mix.take_id == take.id:
                        self.mix.addItem(f"Mix {mix.revision}", mix)
        lyrics = ""
        if take is not None:
            try:
                lyrics = self.project.lyrics_text(take)
            except OSError as exc:
                self.statusBar().showMessage(str(exc))
        self.lyrics.setPlaceholderText("This take has no saved lyrics." if take else "Import a Suno take to see its lyrics.")
        self.lyrics.setPlainText(lyrics)
        self._update_controls()

    def _update_controls(self):
        busy = self.worker is not None
        has_take = self.take.currentIndex() >= 0
        self.new_action.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.import_button.setEnabled(self.project is not None and not busy)
        self.take.setEnabled(has_take and not busy)
        self.audio_button.setEnabled(has_take and not busy)
        self.publish_button.setEnabled(has_take and not busy)
        self.mix.setEnabled(self.mix.count() > 0 and not busy)
        self.editor_button.setEnabled(self.mix.count() > 0 and not busy)
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)

    def _import(self):
        file, _ = QFileDialog.getOpenFileName(self, "Choose a Suno Music Project", "",
                                             f"Suno Music Project (*{PROJECT_SUFFIX});;JSON (*.json)")
        if not file:
            return
        try:
            takes = read_suno_takes(file)
            if not takes:
                raise ValueError("Open the song in Suno Music Project and download a take first.")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._error(exc)
            return
        choices = {f"{take.title}  ·  Generation {take.generation}, take {take.number} "
                   f"({take.audio.suffix[1:].upper()})": take for take in takes}
        label, accepted = QInputDialog.getItem(self, "Import Suno Take", "Downloaded take",
                                                list(choices), editable=False)
        if accepted:
            self._start("Importing Suno audio and lyrics…",
                        lambda cancel: self.project.import_take(choices[label], cancel), self._imported)

    def _imported(self, take):
        self._refresh_takes(take.id)
        self.statusBar().showMessage(f"Imported {take.title}.")

    def _open_audio(self):
        take = self.take.currentData()
        try:
            self._launch("venice-ai-audio-post-processing.py", self.project.audio_document(take))
            self.statusBar().showMessage("Save your audio edits before choosing Publish Saved Mix.")
        except (OSError, RuntimeError, ValueError) as exc:
            self._error(exc)

    def _publish(self):
        take = self.take.currentData()
        self._start("Rendering a WAV from the saved audio project…",
                    lambda cancel: self.project.publish_mix(take.id, cancel), self._published)

    def _published(self, mix):
        self._select_take()
        self.statusBar().showMessage(f"Published Mix {mix.revision}. Open its NLVE timeline to begin editing.")

    def _open_editor(self):
        try:
            path = self.project.timeline_document(self.mix.currentData().id)
            options = ["--production-root", self.project.root]
            take = self.take.currentData()
            if take.lyrics:
                options.extend(["--lyrics", owned_path(self.project.root, take.lyrics)])
            self._launch("venice-ai-nlve.py", path, *options)
        except (OSError, RuntimeError, ValueError) as exc:
            self._error(exc)

    def _launch(self, script, path, *options):
        if not path.is_file():
            raise FileNotFoundError(f"The project document is missing: {path}")
        entry = Path(__file__).resolve().parents[1] / script
        started, _ = QProcess.startDetached(sys.executable, [str(entry), str(path), *map(str, options)])
        if not started:
            raise RuntimeError(f"Could not launch {script}.")

    def _start(self, status, operation, on_success):
        self.worker = AudioWorker(operation, self)
        self.worker.succeeded.connect(on_success)
        self.worker.failed.connect(self._job_failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()
        self._update_controls()
        self.statusBar().showMessage(status)

    def _job_failed(self, message):
        if self.worker.cancel_event.is_set():
            self.statusBar().showMessage(message)
        else:
            self._error(message)

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._update_controls()

    def _cancel(self):
        self.worker.cancel()
        self.cancel_button.setEnabled(False)
        self.statusBar().showMessage("Cancelling…")

    def _error(self, error):
        QMessageBox.warning(self, "Production Project", str(error))

    def closeEvent(self, event):
        """Keep the window available until any active media operation finishes."""
        if self.worker is not None:
            self._cancel()
            event.ignore()
        else:
            super().closeEvent(event)


def main(argv=None):
    """Launch the project manager, optionally opening a production manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, help="Production manifest to open")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Venice.ai Production Project")
    app.setStyle("Fusion")
    try:
        project = ProductionProject.load(args.project) if args.project is not None else None
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    window = ProductionWindow(project)
    fit_window_to_available_screen(window, center=True)
    window.show()
    return app.exec()
