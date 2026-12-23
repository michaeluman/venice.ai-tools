"""PySide6 interface for comparing and iteratively editing images with Venice."""

import sys
from functools import partial
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSettings, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QSizePolicy, QSplitter, QTextEdit,
    QVBoxLayout, QWidget,
)

from modules.image_edit import DEFAULT_MODEL, EditImage, EditModel, EditSession, edit_image, fetch_edit_models
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.qt_theme import add_theme_menu
from modules.tts import get_venice_api_key


IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp)"
SAVE_FILTER = "PNG (*.png);;JPEG (*.jpg *.jpeg);;WebP (*.webp)"


class RequestWorker(QThread):
    """Run a synchronous Venice request in a background thread."""

    result_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation

    def run(self):
        """Execute the request and communicate its result on the GUI thread."""
        try:
            self.result_ready.emit(self.operation())
        except Exception as exc:
            self.failed.emit(str(exc))


class ImagePreview(QLabel):
    """Display a full image scaled to its pane while preserving its aspect ratio."""

    def __init__(self, placeholder):
        super().__init__(placeholder)
        self.placeholder = placeholder
        self.source = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(150, 200)
        self.setStyleSheet("background: palette(base); color: palette(text); border-radius: 3px;")

    def set_image(self, image):
        """Load a revision, honoring EXIF orientation for the on-screen preview."""
        self.source = QPixmap()
        if image is not None:
            buffer = QBuffer()
            buffer.setData(QByteArray(image.data))
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            reader.setAutoTransform(True)
            self.source = QPixmap.fromImage(reader.read())
        self.update_preview()

    def update_preview(self):
        """Fit the original pixmap into the current widget dimensions."""
        if self.source.isNull():
            self.setText(self.placeholder)
        else:
            self.setPixmap(self.source.scaled(
                self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def resizeEvent(self, event):
        """Rescale the full-resolution pixmap after resizing the preview."""
        super().resizeEvent(event)
        self.update_preview()


class ImageEditorWindow(QMainWindow):
    """Provide an editing session with side-by-side previews and revision history."""

    def __init__(self, *, theme_settings=None, on_theme_change=None):
        super().__init__()
        self.setWindowTitle("Venice AI Image Editor")
        self.resize(1180, 800)
        file_menu = self.menuBar().addMenu("&File")
        self.open_action = file_menu.addAction("Open Image…", self.open_image, "Ctrl+O")
        self.save_action = file_menu.addAction("Save Image…", self.save_image, "Ctrl+S")
        add_quit_action(self, file_menu)
        add_full_screen_menu(self)
        add_about_menu(self, "Venice AI Image Editor",
                       "Compare and iteratively edit images with Venice image models and export revisions.")
        self.settings = QSettings("VeniceAI", "ImageEditor")
        self.session = None
        self.source_path = None
        self.saved_revisions = set()
        self.worker = None
        self.request_callback = None

        self.api_key_edit = QLineEdit(get_venice_api_key() or "")
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("VENICE_API_KEY")
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model_combo.setMinimumWidth(320)
        saved_model = self.settings.value("model", DEFAULT_MODEL, str)
        self.model_combo.addItem(saved_model, EditModel(saved_model, saved_model))
        self.refresh_button = QPushButton("Refresh Models")
        self.resolution_combo = QComboBox()
        self.ratio_combo = QComboBox()
        self.cost_label = QLabel()
        self.enhance_check = QCheckBox("Enhance prompt (extra charge)")

        config = QFormLayout()
        config.addRow("API key", self.api_key_edit)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(self.refresh_button)
        config.addRow("Editing model", model_row)
        options = QHBoxLayout()
        options.addWidget(QLabel("Resolution"))
        options.addWidget(self.resolution_combo)
        options.addWidget(QLabel("Aspect ratio"))
        options.addWidget(self.ratio_combo)
        options.addWidget(self.enhance_check)
        options.addStretch()
        options.addWidget(self.cost_label)
        config.addRow(options)

        self.open_button = QPushButton("Open Image…")
        self.save_button = QPushButton("Save Image As…")
        self.undo_button = QPushButton("Undo")
        self.redo_button = QPushButton("Redo")
        self.reset_button = QPushButton("Reset to Original")
        self.compare_combo = QComboBox()
        self.compare_combo.addItem("Original image", "original")
        self.compare_combo.addItem("Previous revision", "previous")
        toolbar = QHBoxLayout()
        for button in (self.open_button, self.save_button, self.undo_button, self.redo_button, self.reset_button):
            toolbar.addWidget(button)
        toolbar.addStretch()
        toolbar.addWidget(QLabel("Compare with"))
        toolbar.addWidget(self.compare_combo)

        self.left_preview = ImagePreview("Open an image to start")
        self.right_preview = ImagePreview("Edited image will appear here")
        self.left_details = QLabel()
        self.right_details = QLabel()
        self.left_group = QGroupBox("Original image")
        self.right_group = QGroupBox("Current image")
        for group, preview, details in (
            (self.left_group, self.left_preview, self.left_details),
            (self.right_group, self.right_preview, self.right_details),
        ):
            layout = QVBoxLayout(group)
            layout.addWidget(preview, 1)
            layout.addWidget(details)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.left_group)
        splitter.addWidget(self.right_group)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([1, 1])

        self.prompt_edit = QTextEdit()
        self.prompt_edit.setPlaceholderText("Describe the change to make to the current image…")
        self.prompt_edit.setAcceptRichText(False)
        self.prompt_edit.setMinimumHeight(78)
        self.prompt_edit.setMaximumHeight(125)
        self.prompt_count = QLabel()
        self.apply_button = QPushButton("Apply Edit")
        self.apply_button.setShortcut("Ctrl+Return")
        self.apply_button.setDefault(True)
        prompt_layout = QVBoxLayout()
        prompt_layout.addWidget(QLabel("Edit prompt"))
        prompt_layout.addWidget(self.prompt_edit)
        prompt_buttons = QHBoxLayout()
        prompt_buttons.addWidget(self.prompt_count)
        prompt_buttons.addStretch()
        prompt_buttons.addWidget(self.apply_button)
        prompt_layout.addLayout(prompt_buttons)

        self.history_list = QListWidget()
        self.history_list.setMinimumWidth(280)
        self.history_list.setMaximumHeight(146)
        history_layout = QVBoxLayout()
        history_layout.addWidget(QLabel("Edit history (select any revision to continue editing)"))
        history_layout.addWidget(self.history_list)
        bottom = QHBoxLayout()
        bottom.addLayout(prompt_layout, 3)
        bottom.addLayout(history_layout, 2)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout = QVBoxLayout()
        layout.addLayout(config)
        layout.addLayout(toolbar)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)
        layout.addWidget(self.progress)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

        self.refresh_button.clicked.connect(self.refresh_models)
        self.model_combo.currentTextChanged.connect(self.model_changed)
        self.resolution_combo.currentIndexChanged.connect(self.update_cost)
        self.enhance_check.toggled.connect(self.update_cost)
        self.api_key_edit.textChanged.connect(self.update_controls)
        self.open_button.clicked.connect(self.open_image)
        self.save_button.clicked.connect(self.save_image)
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        self.reset_button.clicked.connect(self.reset)
        self.compare_combo.currentIndexChanged.connect(self.update_previews)
        self.history_list.currentRowChanged.connect(self.select_revision)
        self.prompt_edit.textChanged.connect(self.update_controls)
        self.apply_button.clicked.connect(self.apply_edit)

        add_theme_menu(self, theme_settings if theme_settings is not None else self.settings,
                       default="light", on_change=on_theme_change)
        geometry = self.settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        fit_window_to_available_screen(self, center=not bool(geometry))
        self.model_changed()
        self.statusBar().showMessage("Open a PNG, JPEG, or WebP image to begin.")
        if self.api_key_edit.text():
            QTimer.singleShot(0, self.refresh_models)

    def selected_model(self):
        """Return the selected catalog model or a manually entered model ID."""
        value = self.model_combo.currentText().strip()
        option = self.model_combo.currentData()
        if isinstance(option, EditModel) and value == self.model_combo.itemText(self.model_combo.currentIndex()):
            return option
        return EditModel(value, value)

    def refresh_models(self):
        """Retrieve the current list of editing models with live pricing."""
        key = self.api_key_edit.text().strip()
        if not key or self.worker:
            return
        self.start_request(partial(fetch_edit_models, api_key=key), self.models_loaded, "Loading edit models…")

    def models_loaded(self, models):
        """Populate the model selector, retaining the previously selected ID if possible."""
        previous = self.selected_model().model_id
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for model in models:
            self.model_combo.addItem(model.model_id, model)
            self.model_combo.setItemData(self.model_combo.count() - 1, model.name, Qt.ItemDataRole.ToolTipRole)
        index = self.model_combo.findText(previous)
        if index < 0:
            index = self.model_combo.findText(DEFAULT_MODEL)
        self.model_combo.setCurrentIndex(max(0, index))
        self.model_combo.blockSignals(False)
        self.model_changed()
        self.statusBar().showMessage(f"Loaded {len(models)} image-editing models.")

    def model_changed(self, *_args):
        """Show only the model's supported resolution tiers and aspect ratios."""
        model = self.selected_model()
        self.resolution_combo.blockSignals(True)
        self.ratio_combo.blockSignals(True)
        self.resolution_combo.clear()
        self.ratio_combo.clear()
        self.resolution_combo.addItem("Model default", None)
        self.ratio_combo.addItem("Match input (auto)", None)
        for resolution in model.resolutions:
            self.resolution_combo.addItem(resolution, resolution)
        for ratio in model.aspect_ratios:
            if ratio != "auto":
                self.ratio_combo.addItem(ratio, ratio)
        self.resolution_combo.blockSignals(False)
        self.ratio_combo.blockSignals(False)
        self.update_cost()
        self.update_controls()

    def update_cost(self, *_args):
        """Display the base price and identify separate possible API charges."""
        model = self.selected_model()
        price = model.base_price(self.resolution_combo.currentData())
        text = "Base edit: unavailable" if price is None else f"Base edit: ${price:.4f}"
        if self.enhance_check.isChecked():
            text += " + enhancement"
        self.cost_label.setText(text)
        self.cost_label.setToolTip("Venice may also charge for input images and prompt enhancement.")

    def update_controls(self, *_args):
        """Enable controls according to the current session and request state."""
        ready = self.worker is None
        has_image = self.session is not None
        has_key = bool(self.api_key_edit.text().strip())
        model = self.selected_model()
        prompt_length = len(self.prompt_edit.toPlainText().strip())
        self.prompt_count.setText(f"{prompt_length:,} / {model.prompt_limit:,} characters")
        for widget in (self.api_key_edit, self.model_combo, self.enhance_check, self.open_button,
                       self.open_action, self.prompt_edit):
            widget.setEnabled(ready)
        self.refresh_button.setEnabled(ready and has_key)
        self.resolution_combo.setEnabled(ready and bool(model.resolutions))
        self.ratio_combo.setEnabled(ready and bool(model.aspect_ratios))
        self.apply_button.setEnabled(ready and has_image and has_key and bool(model.model_id)
                                     and 0 < prompt_length <= model.prompt_limit)
        self.history_list.setEnabled(ready and has_image)
        self.compare_combo.setEnabled(has_image)
        self.save_button.setEnabled(ready and has_image)
        self.save_action.setEnabled(ready and has_image)
        self.undo_button.setEnabled(ready and has_image and self.session.current.parent is not None)
        self.redo_button.setEnabled(ready and has_image and self.session.can_redo)
        self.reset_button.setEnabled(ready and has_image and self.session.current_index != 0)

    def confirm_discard(self):
        """Ask before closing a session with unsaved generated images."""
        if not self.session or all(index in self.saved_revisions for index in range(1, len(self.session.revisions))):
            return True
        answer = QMessageBox.question(
            self, "Unsaved edits", "Some edited revisions have not been saved. Close this image session?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def open_image(self):
        """Load an original image and begin a new revision history."""
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open Image", self.settings.value("paths/input", "", str), IMAGE_FILTER,
        )
        if filename:
            self.load_image(filename)

    def load_image(self, filename):
        """Validate and load an image path, keeping the previous session if loading fails."""
        if self.worker:
            return
        try:
            original = EditImage.from_file(filename)
            original.validate_input()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not open image", str(exc))
            return
        if not self.confirm_discard():
            return
        self.source_path = Path(filename).resolve()
        self.settings.setValue("paths/input", str(self.source_path.parent))
        self.session = EditSession(original)
        self.saved_revisions = {0}
        self.history_list.blockSignals(True)
        self.history_list.clear()
        self.history_list.addItem(f"Original — {self.source_path.name}")
        self.history_list.blockSignals(False)
        self.prompt_edit.clear()
        self.show_current_revision()
        self.statusBar().showMessage(f"Opened {self.source_path.name}.")

    def show_current_revision(self):
        """Synchronize the history selection and both previews with the active revision."""
        self.history_list.blockSignals(True)
        self.history_list.setCurrentRow(self.session.current_index)
        self.history_list.blockSignals(False)
        self.update_previews()
        self.update_controls()

    def update_previews(self, *_args):
        """Compare the active revision with the original or its immediate parent."""
        if self.session is None:
            return
        current = self.session.current
        parent = current.parent
        left_index = parent if self.compare_combo.currentData() == "previous" and parent is not None else 0
        left = self.session.revisions[left_index].image
        self.left_group.setTitle("Original image" if left_index == 0 else f"Previous revision — Edit {left_index}")
        self.right_group.setTitle("Current image — Original" if self.session.current_index == 0
                                  else f"Current image — Edit {self.session.current_index}")
        self.left_preview.set_image(left)
        self.right_preview.set_image(current.image)
        self.left_details.setText(f"{left.width} × {left.height} · {left.format}")
        self.right_details.setText(f"{current.image.width} × {current.image.height} · {current.image.format}")

    def select_revision(self, index):
        """Switch to an earlier or alternate edit in the history list."""
        if self.session and index >= 0 and not self.worker:
            self.session.select(index)
            self.show_current_revision()

    def undo(self):
        """Return to the previous image in this branch."""
        self.session.undo()
        self.show_current_revision()

    def redo(self):
        """Restore an undone edit."""
        self.session.redo()
        self.show_current_revision()

    def reset(self):
        """Select the original image, retaining the session's other revisions."""
        self.session.select(0)
        self.show_current_revision()

    def apply_edit(self):
        """Send the current revision and entered directions to Venice."""
        if not self.apply_button.isEnabled():
            return
        model = self.selected_model()
        prompt = self.prompt_edit.toPlainText().strip()
        operation = partial(
            edit_image, self.session.current.image, prompt, model=model,
            api_key=self.api_key_edit.text().strip(), resolution=self.resolution_combo.currentData(),
            aspect_ratio=self.ratio_combo.currentData(), enhance_prompt=self.enhance_check.isChecked(),
        )
        self.start_request(operation, partial(self.edit_finished, prompt, model.model_id), "Applying edit…")

    def edit_finished(self, prompt, model, image):
        """Append the new edit and select it as the source for future requests."""
        self.session.add(image, prompt, model)
        index = self.session.current_index
        parent = self.session.current.parent
        parent_label = "Original" if parent == 0 else f"Edit {parent}"
        preview = " ".join(prompt.split())
        item = QListWidgetItem(f"Edit {index} ← {parent_label}: {preview[:75]}")
        item.setToolTip(f"Model: {model}\nFrom: {parent_label}\n\n{prompt}")
        self.history_list.addItem(item)
        self.show_current_revision()
        self.history_list.scrollToItem(item)
        self.statusBar().showMessage(f"Edit {index} completed. Enter a new prompt to continue editing this image.")

    def save_image(self):
        """Export the selected revision to a user-chosen file."""
        index = self.session.current_index
        filename = f"{self.source_path.stem}-edit-{index:02d}.png" if index else f"{self.source_path.stem}-original.png"
        directory = self.settings.value("paths/output", str(self.source_path.parent), str)
        path, selected_filter = QFileDialog.getSaveFileName(self, "Save Image", str(Path(directory) / filename), SAVE_FILTER)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            extension = {"PNG": ".png", "JPEG": ".jpg", "WebP": ".webp"}.get(selected_filter.partition(" ")[0], ".png")
            target = target.with_suffix(extension)
            if target.exists() and QMessageBox.question(
                self, "Replace image", f"Replace the existing file {target.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
        if target.resolve() == self.source_path:
            QMessageBox.warning(self, "Choose another name", "Choose a filename other than the original image.")
            return
        try:
            self.session.current.image.save(target)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self.saved_revisions.add(index)
        self.settings.setValue("paths/output", str(target.parent))
        self.statusBar().showMessage(f"Saved {target}.")

    def start_request(self, operation, on_success, message):
        """Launch a model-discovery or editing request without blocking the UI."""
        self.worker = RequestWorker(operation, self)
        self.request_callback = on_success
        self.worker.result_ready.connect(self.request_succeeded)
        self.worker.failed.connect(self.request_failed)
        self.worker.finished.connect(self.request_finished)
        self.progress.show()
        self.statusBar().showMessage(message)
        self.update_controls()
        self.worker.start()

    @Slot(object)
    def request_succeeded(self, result):
        """Handle a successful request on the main GUI thread."""
        self.request_callback(result)

    @Slot(str)
    def request_failed(self, message):
        """Report a request error, leaving the active revision available to retry."""
        self.statusBar().showMessage("Venice request failed.")
        QMessageBox.warning(self, "Venice request failed", message)

    @Slot()
    def request_finished(self):
        """Release the completed thread and re-enable the editing controls."""
        self.worker.deleteLater()
        self.worker = None
        self.request_callback = None
        self.progress.hide()
        self.update_controls()

    def closeEvent(self, event):
        """Persist preferences after outstanding requests and unsaved edits are resolved."""
        if self.worker:
            self.statusBar().showMessage("Wait for the current Venice request to finish before closing.")
            event.ignore()
            return
        if not self.confirm_discard():
            event.ignore()
            return
        self.settings.setValue("model", self.selected_model().model_id)
        self.settings.setValue("window/geometry", self.saveGeometry())
        super().closeEvent(event)


def main():
    """Launch the standalone Venice AI Image Editor."""
    app = QApplication(sys.argv)
    window = ImageEditorWindow()
    window.show()
    return app.exec()
