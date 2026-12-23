"""Directory queue and review panel for the Image to Text desktop application."""

from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from modules.image_catalog import (
    DATABASE_NAME, CatalogSuggestion, apply_catalog, scan_directory, suggest_image, unique_suggestion,
)
from modules.image_edit_gui import ImagePreview, RequestWorker
from modules.image_to_text import load_image


@dataclass
class _QueueImage:
    source: Path
    suggestion: CatalogSuggestion | None = None
    error: str = ""
    applied: bool = False


class _SuggestionWorker(QThread):
    """Generate one suggestion at a time and signal the result for each queue row."""

    row_ready = Signal(int, object, str)

    def __init__(self, rows, occupied, generation, parent):
        super().__init__(parent)
        self.rows = rows
        self.occupied = occupied
        self.generation = generation

    def run(self):
        """Continue through per-image request failures until the queue is finished or stopped."""
        for index, source in self.rows:
            if self.isInterruptionRequested():
                break
            try:
                suggestion = unique_suggestion(suggest_image(source, **self.generation), self.occupied)
                self.occupied.add(suggestion.filename)
                self.row_ready.emit(index, suggestion, "")
            except Exception as exc:
                self.row_ready.emit(index, None, str(exc))


class ImageCatalogWidget(QWidget):
    """Scan one directory, generate suggestions in order, and review before applying."""

    busy_changed = Signal()
    applied = Signal(object)

    def __init__(self, settings, generation_settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.generation_settings = generation_settings
        self.directory = None
        self.rows = []
        self.worker = None
        self._available = True
        self._has_key = False
        self.directory_label = QLabel("Choose a directory of images.")
        self.directory_label.setTextFormat(Qt.TextFormat.PlainText)
        self.directory_label.setWordWrap(True)
        self.scan_button = QPushButton("Scan Directory…")
        self.generate_button = QPushButton("Generate Suggestions")
        self.stop_button = QPushButton("Stop After Current")
        self.apply_button = QPushButton("Approve && Apply…")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Include", "Original filename", "Suggested filename", "Description", "Status"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 210)
        self.table.verticalHeader().hide()
        self.preview = ImagePreview("Select an image in the queue.")
        self.filename_edit = QLineEdit()
        self.filename_edit.setAccessibleName("Suggested filename")
        self.fingerprint_edit = QLineEdit()
        self.fingerprint_edit.setAccessibleName("SHA-256 fingerprint")
        self.fingerprint_edit.setReadOnly(True)
        self.fingerprint_edit.setToolTip("SHA-256 digest of the original image bytes.")
        self.description_edit = QPlainTextEdit()
        self.description_edit.setAccessibleName("Suggested description")
        self.detail_label = QLabel()
        self.detail_label.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_label.setWordWrap(True)
        self.status = QLabel("Scan a directory to queue PNG, JPEG, and WebP images.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)

        layout = QVBoxLayout(self)
        directory_row = QHBoxLayout()
        directory_row.addWidget(self.directory_label, 1)
        directory_row.addWidget(self.scan_button)
        layout.addLayout(directory_row)
        actions = QHBoxLayout()
        actions.addWidget(self.generate_button)
        actions.addWidget(self.stop_button)
        actions.addStretch()
        actions.addWidget(self.apply_button)
        layout.addLayout(actions)
        panels = QSplitter(Qt.Orientation.Vertical)
        panels.addWidget(self.table)
        details = QSplitter()
        details.addWidget(self.preview)
        editor = QWidget()
        form = QFormLayout(editor)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.detail_label)
        form.addRow("Suggested filename", self.filename_edit)
        form.addRow("SHA-256 fingerprint", self.fingerprint_edit)
        form.addRow("Description", self.description_edit)
        details.addWidget(editor)
        details.setSizes([320, 640])
        panels.addWidget(details)
        panels.setSizes([260, 300])
        panels.setChildrenCollapsible(False)
        layout.addWidget(panels, 1)
        layout.addWidget(self.status)

        self.scan_button.clicked.connect(self.choose_directory)
        self.generate_button.clicked.connect(self._generate)
        self.stop_button.clicked.connect(self._stop)
        self.apply_button.clicked.connect(self._apply)
        self.table.currentCellChanged.connect(self._selection_changed)
        self.table.itemChanged.connect(self._update_controls)
        self.filename_edit.textChanged.connect(self._edit_suggestion)
        self.description_edit.textChanged.connect(self._edit_suggestion)
        self._update_controls()

    @property
    def busy(self):
        """Indicate whether local application or network generation is in progress."""
        return self.worker is not None

    def set_available(self, available, has_key):
        """Synchronize the panel with the main window's shared request controls."""
        self._available = available
        self._has_key = has_key
        self._update_controls()

    def choose_directory(self):
        """Open the directory picker and replace the queue after a successful scan."""
        directory = QFileDialog.getExistingDirectory(self, "Scan Image Directory",
                                                      self.settings.value("paths/catalog", "", str))
        if not directory or not self.confirm_discard():
            return
        try:
            self.scan(directory)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not scan directory: {exc}")

    def confirm_discard(self):
        """Confirm before leaving a queue containing unapplied suggestions."""
        return not any(row.suggestion and not row.applied for row in self.rows) or QMessageBox.question(
            self, "Unapplied suggestions", "Discard the unapplied directory catalog suggestions?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def scan(self, directory):
        """Populate a new in-memory queue without sending requests or modifying files."""
        paths = scan_directory(directory)
        self.directory = Path(directory).expanduser().resolve(strict=True)
        self.settings.setValue("paths/catalog", str(self.directory))
        self.directory_label.setText(str(self.directory))
        self.rows = [_QueueImage(path) for path in paths]
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self.rows))
            for index in range(len(self.rows)):
                item = QTableWidgetItem()
                item.setCheckState(Qt.CheckState.Checked)
                self.table.setItem(index, 0, item)
                self._render_row(index)
        if self.rows:
            self.table.selectRow(0)
        self._selection_changed()
        self.status.setText(f"Queued {len(self.rows)} image(s). Generate Suggestions sends one Venice request per included image.")
        self._update_controls()

    def _render_row(self, index):
        row = self.rows[index]
        suggestion = row.suggestion
        state = "Saved" if row.applied else "Ready" if suggestion else "Failed" if row.error else "Queued"
        with QSignalBlocker(self.table):
            for column, value in enumerate((row.source.name, suggestion.filename if suggestion else "",
                                            suggestion.description if suggestion else "", state), 1):
                item = QTableWidgetItem(value)
                item.setToolTip(row.error if column == 4 and row.error else value)
                self.table.setItem(index, column, item)
            if row.applied:
                item = self.table.item(index, 0)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)

    def _included(self):
        return [index for index, row in enumerate(self.rows)
                if not row.applied and self.table.item(index, 0).checkState() == Qt.CheckState.Checked]

    def _selection_changed(self, *_args):
        index = self.table.currentRow()
        row = self.rows[index] if 0 <= index < len(self.rows) else None
        self.preview.set_image(None)
        self.detail_label.setText((row.error or row.source.name) if row else "")
        if row:
            path = self.directory / row.suggestion.filename if row.applied else row.source
            try:
                self.preview.set_image(load_image(path))
            except (OSError, ValueError) as exc:
                self.detail_label.setText(f"Could not preview {path.name}: {exc}")
        self._show_suggestion(row)
        self._update_controls()

    def _show_suggestion(self, row):
        suggestion = row.suggestion if row else None
        with QSignalBlocker(self.filename_edit), QSignalBlocker(self.description_edit):
            self.filename_edit.setText(suggestion.filename if suggestion else "")
            self.description_edit.setPlainText(suggestion.description if suggestion else "")
        self.fingerprint_edit.setText(suggestion.sha256 if suggestion else "")

    def _edit_suggestion(self, *_args):
        index = self.table.currentRow()
        if 0 <= index < len(self.rows) and self.rows[index].suggestion and not self.rows[index].applied:
            row = self.rows[index]
            row.suggestion = replace(row.suggestion, filename=self.filename_edit.text(),
                                     description=self.description_edit.toPlainText())
            self._render_row(index)
            self._update_controls()

    def _update_controls(self, *_args):
        idle = self._available and not self.busy
        included = self._included()
        self.scan_button.setEnabled(idle)
        self.table.setEnabled(idle)
        self.generate_button.setEnabled(idle and self._has_key and any(not self.rows[i].suggestion for i in included))
        self.stop_button.setEnabled(isinstance(self.worker, _SuggestionWorker) and not self.worker.isInterruptionRequested())
        self.apply_button.setEnabled(idle and bool(included) and all(self.rows[i].suggestion for i in included))
        index = self.table.currentRow()
        editable = idle and 0 <= index < len(self.rows) and bool(self.rows[index].suggestion) and not self.rows[index].applied
        self.filename_edit.setReadOnly(not editable)
        self.description_edit.setReadOnly(not editable)

    def _generate(self):
        rows = [(index, self.rows[index].source) for index in self._included() if not self.rows[index].suggestion]
        try:
            occupied = {path.name for path in self.directory.iterdir()}
        except OSError as exc:
            self.status.setText(f"Could not read directory: {exc}")
            return
        occupied.update(row.suggestion.filename for row in self.rows if row.suggestion)
        self.worker = _SuggestionWorker(rows, occupied, self.generation_settings(), self)
        self.worker.row_ready.connect(self._row_ready)
        self.worker.finished.connect(self._generation_finished)
        self.status.setText(f"Generating suggestions for {len(rows)} image(s)…")
        self.busy_changed.emit()
        self.worker.start()

    def _row_ready(self, index, suggestion, error):
        row = self.rows[index]
        row.suggestion, row.error = suggestion, error
        self._render_row(index)
        if index == self.table.currentRow():
            self.detail_label.setText(error or row.source.name)
            self._show_suggestion(row)
        ready = sum(row.suggestion is not None and not row.applied for row in self.rows)
        failed = sum(bool(row.error) for row in self.rows)
        self.status.setText(f"{ready} ready · {failed} failed · {len(self.rows)} total")

    def _stop(self):
        if isinstance(self.worker, _SuggestionWorker):
            self.worker.requestInterruption()
            self.stop_button.setEnabled(False)
            self.status.setText("Stopping after the current Venice request…")

    def _generation_finished(self):
        ready = sum(row.suggestion is not None and not row.applied for row in self.rows)
        failed = sum(bool(row.error) for row in self.rows)
        message = f"{ready} ready for review · {failed} failed."
        if any(not self.rows[index].suggestion for index in self._included()):
            message += " Retry unfinished included images or uncheck them before approval."
        self.status.setText(message)
        self._finished()

    def _apply(self):
        indices = self._included()
        suggestions = [self.rows[index].suggestion for index in indices]
        if QMessageBox.question(self, "Approve image catalog",
                                f"Apply the reviewed filenames and store {len(suggestions)} description(s) in\n"
                                f"{self.directory / DATABASE_NAME}?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.worker = RequestWorker(partial(apply_catalog, self.directory, suggestions), self)
        self.worker.result_ready.connect(partial(self._applied, indices))
        self.worker.failed.connect(self._apply_failed)
        self.worker.finished.connect(self._finished)
        self.status.setText("Applying approved filenames and saving descriptions…")
        self.busy_changed.emit()
        self.worker.start()

    def _applied(self, indices, database):
        renames = {}
        for index in indices:
            row = self.rows[index]
            row.applied = True
            renames[row.source] = self.directory / row.suggestion.filename
            self._render_row(index)
        self._selection_changed()
        self.status.setText(f"Saved {len(indices)} image description(s) in {database}.")
        self.applied.emit(renames)

    def _apply_failed(self, error):
        self.status.setText(f"Could not apply catalog: {error}")

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._update_controls()
        self.busy_changed.emit()
