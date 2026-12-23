"""PySide6 desktop interface for describing local images with Venice."""

from functools import partial
from pathlib import Path
import sys

from PySide6.QtCore import QEvent, QIODevice, QSaveFile, QSettings, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFontDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from modules.image_edit import IMAGE_FORMATS
from modules.image_edit_gui import IMAGE_FILTER, ImagePreview, RequestWorker
from modules.image_catalog_gui import ImageCatalogWidget
from modules.image_to_text import (
    DEFAULT_MAX_TOKENS, DEFAULT_MODEL, DEFAULT_MODEL_NAME, DEFAULT_PROMPT, VisionModel,
    describe_image, estimate_cost, fetch_vision_models, format_estimate, load_image,
)
from modules.image_to_text_project import ImageToTextProject, ProjectSettings
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.qt_theme import add_theme_menu
from modules.tts import get_venice_api_key


_DEFAULT_PROMPT_NAME = "Default instructions"
_PROMPT_PREFIX = "prompts/custom/"
_NO_PROJECT_IMAGE_HINT = "Open a PNG, JPEG, or WebP image.\nOpen a project to enable drag and drop."


class ImageToTextWindow(QMainWindow):
    """Describe local images using editable instructions and saved custom prompts."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Venice AI Image to Text")
        self.resize(980, 650)
        self.settings = QSettings("VeniceAI", "ImageToText")
        file_menu = self.menuBar().addMenu("&File")
        self.new_project_action = file_menu.addAction("New Project…", self._new_project, "Ctrl+N")
        self.open_project_action = file_menu.addAction("Open Project…", self._open_project, "Ctrl+Shift+O")
        self.save_project_action = file_menu.addAction("Save Project", self._save_project)
        self.save_project_as_action = file_menu.addAction("Save Project As…", self._save_project_as, "Ctrl+Shift+S")
        self.close_project_action = file_menu.addAction("Close Project", self._close_project)
        file_menu.addSeparator()
        self.open_action = file_menu.addAction("Open Image…", self._choose_image, "Ctrl+O")
        self.scan_directory_action = file_menu.addAction("Scan Directory…", self._scan_directory)
        self.save_action = file_menu.addAction("Save Text…", self._save_text, "Ctrl+S")
        self.save_prompt_action = file_menu.addAction("Save Prompt…", self._save_prompt)
        add_quit_action(self, file_menu)
        add_full_screen_menu(self)
        self.settings_menu = self.menuBar().addMenu("&Settings")
        self.description_font_action = self.settings_menu.addAction("Description Font…", self._choose_description_font)
        add_about_menu(self, "Venice AI Image to Text",
                       "Describe images, generate alt text and transcribe visible text using Venice vision models.")
        self.image = None
        self.image_path = None
        self._source_picker_path = None
        self.project = None
        self.current_description = None
        self._pending_description = None
        self.worker = None

        self.key_edit = QLineEdit(get_venice_api_key() or "")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("VENICE_API_KEY")

        self.model_combo = QComboBox()
        self.model_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model_combo.setMinimumContentsLength(25)
        self.model_combo.addItem(DEFAULT_MODEL_NAME, VisionModel(DEFAULT_MODEL, DEFAULT_MODEL_NAME))
        self._model_catalog_loaded = False
        saved_model = self.settings.value("generation/model", DEFAULT_MODEL, str)
        if saved_model:
            self._select_model(saved_model, self.settings.value("generation/model_name", saved_model, str))
        self.refresh_button = QPushButton("Refresh Models")
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(1, 8192)
        self.max_tokens.setValue(self.settings.value("generation/max_tokens", DEFAULT_MAX_TOKENS, int))
        self.max_tokens.setToolTip("Maximum completion tokens, including reasoning when the model uses it.")
        self.cost_label = QLabel()
        self.cost_label.setWordWrap(True)
        self.cost_label.setToolTip("Image tokens are approximate and vary by model. The estimate uses the full completion limit.")

        self.open_button = QPushButton("Open Image…")
        self.image_label = QLabel()
        self.image_label.setTextFormat(Qt.TextFormat.PlainText)
        self.image_label.setWordWrap(True)
        self.preview = ImagePreview(_NO_PROJECT_IMAGE_HINT)
        self.preview.setWordWrap(True)
        self.preview.installEventFilter(self)
        self.drop_hint = QLabel("Drop another image on the preview.")
        self.drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_hint.setWordWrap(True)

        self.prompt = QPlainTextEdit(DEFAULT_PROMPT)
        self.prompt.setAccessibleName("Instructions")
        self.prompt.setMaximumHeight(96)
        self.prompt_combo = QComboBox()
        self.prompt_combo.setAccessibleName("Saved prompt")
        self.prompt_combo.setPlaceholderText("Choose saved prompt")
        self.prompt_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.prompt_combo.setMinimumContentsLength(16)
        self.save_prompt_button = QPushButton("Save Prompt…")
        self.delete_prompt_button = QPushButton("Delete…")
        self.delete_prompt_button.setToolTip("Delete the selected saved prompt")
        self.response = QPlainTextEdit()
        self.response.setAccessibleName("Description")
        self.response.setReadOnly(True)

        self.describe_button = QPushButton("Describe Image")
        self.copy_button = QPushButton("Copy Text")
        self.save_button = QPushButton("Save Text…")
        self.billing_label = QLabel()
        self.billing_label.setWordWrap(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)

        self._build_layout()
        self.key_edit.textChanged.connect(self._update_controls)
        self.key_edit.editingFinished.connect(self._refresh_models)
        self.model_combo.currentIndexChanged.connect(self._generation_settings_changed)
        self.max_tokens.valueChanged.connect(self._generation_settings_changed)
        self.prompt.textChanged.connect(self._update_estimate)
        self.prompt_combo.currentIndexChanged.connect(self._load_prompt)
        self.prompt_combo.activated.connect(self._load_prompt)
        self.save_prompt_button.clicked.connect(self._save_prompt)
        self.delete_prompt_button.clicked.connect(self._delete_prompt)
        self.open_button.clicked.connect(self._choose_image)
        self.refresh_button.clicked.connect(self._refresh_models)
        self.describe_button.clicked.connect(self._describe)
        self.copy_button.clicked.connect(self._copy_text)
        self.save_button.clicked.connect(self._save_text)
        self._reload_prompts(_DEFAULT_PROMPT_NAME)
        self._update_estimate()
        add_theme_menu(self, self.settings, default="light")
        saved_font = self.settings.value("appearance/description_font", "", str)
        font = QFont()
        if saved_font and font.fromString(saved_font):
            self._apply_description_font(font)
        fit_window_to_available_screen(self, center=True)

        if self.key_edit.text().strip():
            QTimer.singleShot(0, self._refresh_models)

    def _build_layout(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        project_row = QHBoxLayout()
        self.project_label = QLabel("No project open")
        self.project_label.setTextFormat(Qt.TextFormat.PlainText)
        self.project_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.new_project_button = QPushButton("New Project…")
        self.open_project_button = QPushButton("Open Project…")
        self.new_project_button.clicked.connect(self._new_project)
        self.open_project_button.clicked.connect(self._open_project)
        project_row.addWidget(self.project_label, 1)
        project_row.addWidget(self.new_project_button)
        project_row.addWidget(self.open_project_button)
        layout.addLayout(project_row)
        self.generation_controls = QWidget()
        form = QFormLayout(self.generation_controls)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Venice API key", self.key_edit)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(self.refresh_button)
        form.addRow("Vision model", model_row)
        form.addRow("Max tokens", self.max_tokens)
        layout.addWidget(self.generation_controls)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        describe_tab = QWidget()
        describe_layout = QVBoxLayout(describe_tab)
        self.tabs.addTab(describe_tab, "Describe")
        cost_row = QFormLayout()
        cost_row.addRow("Cost", self.cost_label)
        describe_layout.addLayout(cost_row)

        panels = QSplitter()
        source = QWidget()
        source_layout = QVBoxLayout(source)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(self.open_button)
        source_layout.addWidget(self.image_label)
        source_layout.addWidget(self.preview, 1)
        source_layout.addWidget(self.drop_hint)
        panels.addWidget(source)

        text_panel = QWidget()
        text_layout = QVBoxLayout(text_panel)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.addWidget(QLabel("Instructions"))
        prompt_row = QHBoxLayout()
        prompt_row.addWidget(self.prompt_combo, 1)
        prompt_row.addWidget(self.save_prompt_button)
        prompt_row.addWidget(self.delete_prompt_button)
        text_layout.addLayout(prompt_row)
        text_layout.addWidget(self.prompt)
        text_layout.addWidget(QLabel("Description"))
        text_layout.addWidget(self.response, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.describe_button)
        buttons.addStretch()
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.save_button)
        text_layout.addLayout(buttons)
        text_layout.addWidget(self.billing_label)
        panels.addWidget(text_panel)
        panels.setChildrenCollapsible(False)
        panels.setSizes([450, 530])
        describe_layout.addWidget(panels, 1)
        self._build_history_tab()
        self.tabs.setTabEnabled(1, False)
        self.catalog = ImageCatalogWidget(self.settings, self._catalog_generation_settings, self)
        self.catalog.busy_changed.connect(self._update_controls)
        self.catalog.applied.connect(self._catalog_applied)
        self.tabs.addTab(self.catalog, "Directory Catalog")
        self.tabs.currentChanged.connect(self._tab_changed)
        layout.addWidget(self.status)

    def _tab_changed(self, index):
        self.generation_controls.setVisible(index != 1)
        self._update_controls()

    def _scan_directory(self):
        self.tabs.setCurrentWidget(self.catalog)
        self.catalog.choose_directory()

    def _catalog_generation_settings(self):
        return {"model": self.model_combo.currentData().model_id,
                "api_key": self.key_edit.text().strip(), "max_tokens": self.max_tokens.value()}

    def _catalog_applied(self, renames):
        if self.image_path in renames:
            self.image_path = renames[self.image_path]
            self.image_label.setText(f"{self.image_path.name} ({self.image.width:,} × {self.image.height:,})")
            self.image_label.setToolTip(str(self.image_path))
        if self._source_picker_path in renames:
            self._source_picker_path = renames[self._source_picker_path]

    def _build_history_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        panels = QSplitter()
        images = QWidget()
        image_layout = QVBoxLayout(images)
        image_layout.setContentsMargins(0, 0, 0, 0)
        self.history_image_label = QLabel("Project images")
        self.history_images = QListWidget()
        self.history_images.setAccessibleName("Project images")
        self.history_open_button = QPushButton("Open in Describe")
        image_layout.addWidget(self.history_image_label)
        image_layout.addWidget(self.history_images, 1)
        image_layout.addWidget(self.history_open_button)
        panels.addWidget(images)
        self.history_preview = ImagePreview("Select a project image.")
        panels.addWidget(self.history_preview)

        stories = QWidget()
        story_layout = QVBoxLayout(stories)
        story_layout.setContentsMargins(0, 0, 0, 0)
        story_layout.addWidget(QLabel("Descriptions"))
        self.history_descriptions = QListWidget()
        self.history_descriptions.setAccessibleName("Image descriptions")
        self.history_descriptions.setMaximumHeight(110)
        story_layout.addWidget(self.history_descriptions)
        self.history_details = QLabel()
        self.history_details.setTextFormat(Qt.TextFormat.PlainText)
        self.history_details.setWordWrap(True)
        story_layout.addWidget(self.history_details)
        self.history_instructions = QPlainTextEdit()
        self.history_instructions.setReadOnly(True)
        self.history_instructions.setAccessibleName("Original instructions")
        self.history_instructions.setMaximumHeight(76)
        story_layout.addWidget(self.history_instructions)
        self.history_response = QPlainTextEdit()
        self.history_response.setReadOnly(True)
        self.history_response.setAccessibleName("Saved description")
        story_layout.addWidget(self.history_response, 1)
        buttons = QHBoxLayout()
        self.history_copy_button = QPushButton("Copy Text")
        self.history_save_button = QPushButton("Save Text")
        buttons.addStretch()
        buttons.addWidget(self.history_copy_button)
        buttons.addWidget(self.history_save_button)
        story_layout.addLayout(buttons)
        panels.addWidget(stories)
        panels.setChildrenCollapsible(False)
        panels.setSizes([190, 330, 450])
        layout.addWidget(panels)
        self.tabs.addTab(tab, "Project History")
        self.history_images.currentItemChanged.connect(self._history_image_changed)
        self.history_descriptions.currentItemChanged.connect(self._history_description_changed)
        self.history_open_button.clicked.connect(self._open_history_image)
        self.history_save_button.clicked.connect(self._save_history_text)
        self.history_copy_button.clicked.connect(self._copy_history_text)

    def _confirm_pending(self):
        return self._pending_description is None or QMessageBox.question(
            self, "Unrecorded description",
            "The current description has not been added to the project. Save Project or Save Text retries the archive. Discard it?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _choose_project_directory(self, title):
        start = self.settings.value("paths/project", "", str)
        return QFileDialog.getExistingDirectory(self, title, start)

    def _new_project(self):
        if not self._confirm_pending():
            return
        directory = self._choose_project_directory("Choose Project Parent Directory")
        if not directory:
            return
        name, accepted = QInputDialog.getText(self, "New Project", "Project name")
        if accepted:
            try:
                self._set_project(ImageToTextProject.create(directory, name, settings=self._current_project_settings()))
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not create project: {exc}")

    def _open_project(self):
        if not self._confirm_pending():
            return
        directory = self._choose_project_directory("Open Image to Text Project Directory")
        if directory:
            try:
                project = ImageToTextProject.load(directory)
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not open project: {exc}")
                return
            try:
                restored = project.restore_missing_descriptions()
            except (OSError, ValueError, RuntimeError) as exc:
                self._set_project(project)
                self.status.setText(f"Opened {project.name}, but could not save missing descriptions: {exc}. Save Project to retry.")
                return
            self._set_project(project)
            if restored:
                self.status.setText(f"{self.status.text()} Restored {restored} description file(s).")

    def _close_project(self):
        if self._confirm_pending():
            self._set_project(None)

    def _current_project_settings(self):
        model = self.model_combo.currentData()
        return ProjectSettings(model.model_id, self.max_tokens.value(), self.prompt.toPlainText(), model.name)

    def _save_project(self):
        if self.project is None:
            return
        archive_message = ""
        if self._pending_description is not None:
            if not self._archive_pending_description():
                return
            archive_message = self.status.text()
        try:
            self.project.save(self._current_project_settings())
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(f"Could not save project: {exc}")
            return
        self._refresh_history()
        self.status.setText(f"Saved project {self.project.name}. {archive_message}".strip())

    def _save_project_as(self):
        if self.project is None:
            return
        directory = self._choose_project_directory("Choose Parent Directory for Project Copy")
        if not directory:
            return
        name, accepted = QInputDialog.getText(self, "Save Project As", "Project name", text=f"{self.project.name} Copy")
        if not accepted:
            return
        settings = self._current_project_settings()
        operation = partial(self.project.save_as, directory, name, settings=settings)
        self._start_request("Saving project copy…", operation, partial(self._show_project_copy, settings=settings))

    def _show_project_copy(self, duplicate, *, settings):
        image_number = next((item.number for item in self.project.images
                             if self.project.root / item.path == self.image_path), None)
        self.project = duplicate
        self._update_project_identity()
        if image_number is not None:
            previous_path = self.image_path
            image = next(item for item in duplicate.images if item.number == image_number)
            self.image_path = duplicate.image_path(image)
            self.image_label.setText(f"{self.image_path.name} ({self.image.width:,} × {self.image.height:,})")
            self.image_label.setToolTip(str(self.image_path))
            if self._source_picker_path == previous_path:
                self._source_picker_path = self.image_path
        self._refresh_history()
        message = f"Saved project as {duplicate.name}."
        if self._pending_description is not None:
            if not self._archive_pending_description():
                return
            message += f" {self.status.text()}"
            try:
                duplicate.save(settings)
            except (OSError, ValueError, RuntimeError) as exc:
                self.status.setText(f"{message} Could not save generation settings: {exc}")
                return
        self.status.setText(message)
        self._update_controls()

    def _update_project_identity(self):
        project = self.project
        self.project_label.setText(project.name if project else "No project open")
        self.project_label.setToolTip(str(project.root) if project else "")
        self.save_button.setText("Save Text" if project else "Save Text…")
        self.save_action.setText(self.save_button.text())
        self.save_action.setShortcut("Ctrl+Alt+S" if project else "Ctrl+S")
        self.save_project_action.setShortcut("Ctrl+S" if project else "")
        self.setWindowTitle(f"Venice AI Image to Text — {project.name}" if project else "Venice AI Image to Text")
        if project:
            self.settings.setValue("paths/project", str(project.root.parent))
            self.settings.sync()

    def _set_project(self, project):
        self.project = project
        self.image = self.image_path = self._source_picker_path = None
        self.current_description = self._pending_description = None
        self.preview.set_image(None)
        self.image_label.clear()
        self.image_label.setToolTip("")
        self.response.clear()
        self.billing_label.clear()
        self._update_project_identity()
        message = f"Opened project {project.name}." if project else "Project closed."
        if project and project.settings is not None:
            settings = project.settings
            with (QSignalBlocker(self.model_combo), QSignalBlocker(self.max_tokens),
                  QSignalBlocker(self.prompt_combo), QSignalBlocker(self.prompt)):
                restored = self._select_model(settings.model, settings.model_name)
                self.max_tokens.setValue(settings.max_tokens)
                self.prompt_combo.setCurrentIndex(self.prompt_combo.findData(settings.prompt))
                self.prompt.setPlainText(settings.prompt)
            self._generation_settings_changed()
            if not restored:
                message += f" Model {settings.model} is unavailable; using {self.model_combo.currentText()}."
        self._refresh_history()
        self.tabs.setTabEnabled(1, project is not None)
        self.tabs.setCurrentIndex(1 if project and project.images else 0)
        self.status.setText(message)
        self._update_estimate()

    def _selected_history_image(self):
        item = self.history_images.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selected_history_description(self):
        item = self.history_descriptions.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _refresh_history(self, image_number=None, description_number=None):
        if image_number is None:
            selected = self._selected_history_image()
            image_number = selected.number if selected else None
        if description_number is None:
            selected = self._selected_history_description()
            description_number = selected.number if selected else None
        with QSignalBlocker(self.history_images):
            self.history_images.clear()
            records = self.project.images if self.project else ()
            self.history_image_label.setText(f"Project images ({len(records)})")
            for image in records:
                item = QListWidgetItem(Path(image.path).name)
                item.setToolTip(f"Original: {image.original_name}")
                item.setData(Qt.ItemDataRole.UserRole, image)
                self.history_images.addItem(item)
                if image.number == image_number:
                    self.history_images.setCurrentItem(item)
            if self.history_images.currentRow() < 0 and records:
                self.history_images.setCurrentRow(0)
        self._history_image_changed(description_number=description_number)

    def _history_image_changed(self, *_args, description_number=None):
        image = self._selected_history_image()
        self.history_preview.set_image(None)
        if image:
            try:
                self.history_preview.set_image(load_image(self.project.image_path(image)))
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not preview project image: {exc}")
        with QSignalBlocker(self.history_descriptions):
            self.history_descriptions.clear()
            for description in self.project.descriptions if image else ():
                if description.image_number != image.number:
                    continue
                label = self.project.story_name(description)
                if not description.export_path:
                    label += " (not exported)"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, description)
                self.history_descriptions.addItem(item)
                if description.number == description_number:
                    self.history_descriptions.setCurrentItem(item)
            if self.history_descriptions.currentRow() < 0 and self.history_descriptions.count():
                self.history_descriptions.setCurrentRow(0)
        self._history_description_changed()

    def _history_description_changed(self, *_args):
        description = self._selected_history_description()
        self.history_response.setPlainText(description.result.text if description else "")
        self.history_instructions.setPlainText(description.prompt if description else "")
        self.history_details.setText(f"{description.model} · {description.result.billing_summary()}".rstrip(" ·")
                                     if description else "")
        self._update_controls()

    def _open_history_image(self):
        image = self._selected_history_image()
        if image and self._confirm_pending():
            try:
                self.open_image(self.project.image_path(image), remember_source=False)
                self.tabs.setCurrentIndex(0)
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not open project image: {exc}")

    def _save_history_text(self):
        description = self._selected_history_description()
        if description:
            self._export_project_text(description.number)

    def _copy_history_text(self):
        QApplication.clipboard().setText(self.history_response.toPlainText())
        self.status.setText("Description copied.")

    @staticmethod
    def _prompt_key(name):
        # Encode names so punctuation, slashes and Unicode are safe settings keys.
        return _PROMPT_PREFIX + name.casefold().encode("utf-8").hex()

    def _reload_prompts(self, selected=None):
        self.settings.sync()
        custom = {}
        for key in self.settings.allKeys():
            if not key.startswith(_PROMPT_PREFIX):
                continue
            entry = self.settings.value(key)
            if not isinstance(entry, dict):
                continue
            name, text = entry.get("name"), entry.get("text")
            if (isinstance(name, str) and name.strip() and name.casefold() != _DEFAULT_PROMPT_NAME.casefold()
                    and key == self._prompt_key(name) and isinstance(text, str) and text.strip()):
                custom[name] = text
        with QSignalBlocker(self.prompt_combo):
            self.prompt_combo.clear()
            self.prompt_combo.addItem(_DEFAULT_PROMPT_NAME, DEFAULT_PROMPT)
            for name in sorted(custom, key=str.casefold):
                self.prompt_combo.addItem(name, custom[name])
            self.prompt_combo.setCurrentIndex(self.prompt_combo.findText(selected) if selected else -1)
        self._update_controls()

    def _load_prompt(self, index):
        if index >= 0:
            text = self.prompt_combo.itemData(index)
            if self.prompt.toPlainText() != text:
                self.prompt.setPlainText(text)
        self._update_controls()

    def _save_prompt(self):
        text = self.prompt.toPlainText()
        if not text.strip():
            return
        current = self.prompt_combo.currentText() if self.prompt_combo.currentIndex() > 0 else ""
        name, accepted = QInputDialog.getText(self, "Save Prompt", "Prompt name", text=current)
        if not accepted:
            return
        name = name.strip()
        if not name or not name.isprintable() or name.casefold() == _DEFAULT_PROMPT_NAME.casefold():
            self.status.setText("Choose a non-empty name different from Default instructions.")
            return
        key = self._prompt_key(name)
        self.settings.sync()
        if self.settings.contains(key) and QMessageBox.question(
                self, "Replace Prompt", f"Replace the saved prompt {name!r}?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.settings.setValue(key, {"name": name, "text": text})
        self.settings.sync()
        if self.settings.status() != self.settings.Status.NoError:
            self.status.setText("Could not save the prompt to your preferences.")
            return
        self._reload_prompts(name)
        self.status.setText(f"Saved prompt {name!r}.")

    def _delete_prompt(self):
        if self.prompt_combo.currentIndex() <= 0:
            return
        name = self.prompt_combo.currentText()
        if QMessageBox.question(self, "Delete Prompt", f"Delete the saved prompt {name!r}?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.settings.remove(self._prompt_key(name))
        self.settings.sync()
        if self.settings.status() != self.settings.Status.NoError:
            self.status.setText("Could not delete the prompt from your preferences.")
            return
        self._reload_prompts()
        self.status.setText(f"Deleted prompt {name!r}.")

    def open_image(self, path, *, remember_source=True):
        """Preview a valid image, optionally remembering its external source directory."""
        path = Path(path).absolute()
        image = load_image(path)
        self.image = image
        self.image_path = path
        self.current_description = self._pending_description = None
        self.preview.set_image(image)
        self.image_label.setText(f"{path.name} ({image.width:,} × {image.height:,})")
        self.image_label.setToolTip(str(path))
        self.response.clear()
        self.billing_label.clear()
        self.status.clear()
        self._update_estimate()
        if remember_source:
            self._source_picker_path = path
            self.settings.setValue("paths/input", str(path.parent))
            self.settings.sync()

    def _choose_image(self):
        start = self.settings.value("paths/input", "", str)
        if self._source_picker_path and self._source_picker_path.is_file():
            # A full filename makes Qt preselect the currently loaded image.
            start = str(self._source_picker_path)
        elif start and not Path(start).is_dir():
            start = ""
        dialog = QFileDialog(self, "Open Image", start, IMAGE_FILTER)
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        selected = dialog.selectedFiles() if dialog.exec() else []
        dialog.deleteLater()
        if selected and self._confirm_pending():
            try:
                self.open_image(selected[0])
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not open image: {exc}")

    def eventFilter(self, watched, event):
        """Accept a single supported local image dropped on the active project's preview."""
        if watched is not getattr(self, "preview", None) or event.type() not in (
                QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return super().eventFilter(watched, event)
        event.ignore()
        if self.project is None or self.worker is not None or self.catalog.busy or not event.possibleActions() & Qt.DropAction.CopyAction:
            return True
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            return True
        path = Path(urls[0].toLocalFile())
        if path.suffix.lower() not in IMAGE_FORMATS or not path.is_file():
            return True
        if event.type() == QEvent.Type.Drop:
            if not self._confirm_pending():
                return True
            try:
                self.open_image(path)
            except (OSError, ValueError) as exc:
                self.status.setText(f"Could not open dropped image: {exc}")
                return True
        # Loading a file is a copy-style drop. The project archives it after a successful description.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        return True

    def _refresh_models(self):
        key = self.key_edit.text().strip()
        if key and self.worker is None and not self.catalog.busy:
            self._start_request("Loading vision models and pricing…",
                                partial(fetch_vision_models, api_key=key), self._set_models)

    def _select_model(self, model_id, display_name=None):
        for index in range(self.model_combo.count()):
            if self.model_combo.itemData(index).model_id == model_id:
                self.model_combo.setCurrentIndex(index)
                return True
        if self._model_catalog_loaded:
            self.model_combo.setCurrentIndex(0)
            return False
        # Restore a saved ID before the asynchronous catalog supplies names and pricing.
        model = VisionModel(model_id, display_name or model_id)
        self.model_combo.addItem(model.name, model)
        self.model_combo.setCurrentIndex(self.model_combo.count() - 1)
        return True

    def _generation_settings_changed(self):
        model = self.model_combo.currentData()
        self.settings.setValue("generation/model", model.model_id)
        self.settings.setValue("generation/model_name", model.name)
        self.settings.setValue("generation/max_tokens", self.max_tokens.value())
        self.settings.sync()
        self._update_estimate()

    def _set_models(self, models):
        selected_id = self.model_combo.currentData().model_id
        self._model_catalog_loaded = bool(models)
        available = {model.model_id: model for model in models}
        default_model = available.pop(DEFAULT_MODEL, VisionModel(DEFAULT_MODEL, DEFAULT_MODEL_NAME))
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for model in (default_model, *available.values()):
            self.model_combo.addItem(model.name, model)
            self.model_combo.setItemData(self.model_combo.count() - 1, model.model_id, Qt.ItemDataRole.ToolTipRole)
            if model.model_id == selected_id:
                self.model_combo.setCurrentIndex(self.model_combo.count() - 1)
        self.model_combo.blockSignals(False)
        self._update_estimate()
        if models:
            message = f"Loaded {len(models)} vision models."
            if self.model_combo.currentData().model_id != selected_id:
                message += f" Model {selected_id} is unavailable; using {self.model_combo.currentText()}."
            self.status.setText(message)
        else:
            self.status.setText("Venice returned no online vision models.")

    def _update_estimate(self):
        if self.image is None:
            self.cost_label.setText("Open an image to estimate cost.")
        else:
            estimate = estimate_cost(self.model_combo.currentData(), self.image,
                                     self.prompt.toPlainText(), max_tokens=self.max_tokens.value())
            self.cost_label.setText(format_estimate(estimate, self.max_tokens.value()))
        self._update_controls()

    def _update_controls(self):
        idle = self.worker is None and not self.catalog.busy
        has_key = bool(self.key_edit.text().strip())
        self.catalog.set_available(self.worker is None, has_key)
        drop_enabled = idle and self.project is not None
        if self.preview.acceptDrops() != drop_enabled:
            self.preview.setAcceptDrops(drop_enabled)
        if drop_enabled:
            placeholder = "Drag and drop a PNG, JPEG, or WebP image here."
        elif self.project is not None:
            placeholder = "Drag and drop an image here when the current operation finishes."
        else:
            placeholder = _NO_PROJECT_IMAGE_HINT
        self.preview.placeholder = placeholder
        if self.preview.source.isNull():
            self.preview.setText(placeholder)
        self.drop_hint.setVisible(self.project is not None and self.image is not None)
        self.drop_hint.setEnabled(drop_enabled)
        for control in (self.key_edit, self.model_combo, self.open_button, self.open_action, self.scan_directory_action,
                        self.prompt, self.prompt_combo, self.max_tokens, self.new_project_action,
                        self.open_project_action, self.new_project_button, self.open_project_button):
            control.setEnabled(idle)
        for control in (self.close_project_action, self.save_project_action, self.save_project_as_action):
            control.setEnabled(idle and self.project is not None)
        self.refresh_button.setEnabled(idle and has_key)
        has_prompt = bool(self.prompt.toPlainText().strip())
        self.save_prompt_button.setEnabled(idle and has_prompt)
        self.save_prompt_action.setEnabled(idle and has_prompt)
        self.delete_prompt_button.setEnabled(idle and self.prompt_combo.currentIndex() > 0)
        self.describe_button.setEnabled(idle and has_key and self.image is not None
                                        and has_prompt)
        has_text = bool(self.response.toPlainText())
        self.copy_button.setEnabled(has_text)
        self.save_button.setEnabled(idle and has_text)
        has_history_text = self._selected_history_description() is not None
        self.history_open_button.setEnabled(idle and self._selected_history_image() is not None)
        self.history_copy_button.setEnabled(has_history_text)
        self.history_save_button.setEnabled(idle and has_history_text)
        self.save_action.setEnabled(idle and (has_history_text if self.tabs.currentIndex() == 1 else
                                             has_text if self.tabs.currentIndex() == 0 else False))

    def _describe(self):
        if not self._confirm_pending():
            return
        self._generation_settings_changed()
        self._pending_description = None
        prompt = self.prompt.toPlainText()
        selected_model = self.model_combo.currentData()
        model = selected_model.model_id
        max_tokens = self.max_tokens.value()
        operation = partial(
            describe_image, self.image, prompt, model=model, api_key=self.key_edit.text().strip(),
            max_tokens=max_tokens,
        )
        on_result = self._show_description
        if self.project:
            on_result = partial(self._show_project_description, prompt=prompt, model=model,
                                max_tokens=max_tokens, model_name=selected_model.name)
        self._start_request("Waiting for Venice…", operation, on_result)

    def _start_request(self, status, operation, on_result):
        self.status.setText(status)
        self.worker = RequestWorker(operation, self)
        self.worker.result_ready.connect(on_result)
        self.worker.failed.connect(self._show_error)
        self.worker.finished.connect(self._request_finished)
        self._update_controls()
        self.worker.start()

    def _show_error(self, message):
        self.status.setText(message)

    def _request_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._update_controls()

    def _show_description(self, result):
        self.response.setPlainText(result.text)
        self.billing_label.setText(result.billing_summary())
        if result.truncated:
            self.status.setText("Venice reached the token limit. The description may be incomplete.")
        else:
            self.status.setText("Description ready.")

    def _show_project_description(self, result, *, prompt, model, max_tokens, model_name):
        self._show_description(result)
        self._pending_description = (result, prompt, model, max_tokens, model_name)
        self.current_description = None
        self._archive_pending_description()

    def _archive_pending_description(self):
        result, prompt, model, max_tokens, model_name = self._pending_description
        try:
            image, description, warning = self.project.record_description(
                self.image_path, self.image, result, prompt=prompt, model=model, max_tokens=max_tokens, model_name=model_name)
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(f"Description ready, but project archive failed: {exc}. Save Text to retry, or use Save Project.")
            return False
        self.image_path = self.project.image_path(image)
        self.image_label.setText(f"{self.image_path.name} ({self.image.width:,} × {self.image.height:,})")
        self.image_label.setToolTip(str(self.image_path))
        self.current_description = description.number
        self._pending_description = None
        self._refresh_history(image.number, description.number)
        message = f"Saved {Path(description.export_path).name} in descriptions."
        if result.truncated:
            message += " Venice reached the token limit."
        if warning:
            message += f" {warning}"
        self.status.setText(message)
        return True

    def _export_project_text(self, number, archive_message=""):
        try:
            path = self.project.export_description(number)
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(f"Could not save project text: {exc}")
            return
        self._refresh_history()
        message = f"Saved {path.name} in {path.parent.name}."
        self.status.setText(f"{message} {archive_message}".strip())

    def _copy_text(self):
        QApplication.clipboard().setText(self.response.toPlainText())
        self.status.setText("Description copied.")

    def _apply_description_font(self, font):
        self.response.setFont(font)
        self.history_response.setFont(font)
        self.catalog.description_edit.setFont(font)

    def _choose_description_font(self):
        accepted, font = QFontDialog.getFont(self.response.font(), self, "Description Font")
        if accepted:
            self._apply_description_font(font)
            self.settings.setValue("appearance/description_font", font.toString())
            self.settings.sync()

    def _save_text(self):
        if self.tabs.currentIndex() == 1:
            self._save_history_text()
            return
        if self.project:
            archive_message = ""
            if self._pending_description is not None:
                if not self._archive_pending_description():
                    return
                archive_message = self.status.text()
            if self.current_description is not None:
                self._export_project_text(self.current_description, archive_message)
            return
        directory = Path(self.settings.value("paths/output", str(self.image_path.parent), str))
        if not directory.is_dir():
            directory = self.image_path.parent
        suggested = str(directory / self.image_path.with_suffix(".txt").name)
        path, _ = QFileDialog.getSaveFileName(self, "Save Description", suggested, "Text files (*.txt)")
        if not path:
            return
        if Path(path).suffix.lower() != ".txt":
            self.status.setText("Choose a filename ending in .txt.")
            return
        if Path(path).resolve() == self.image_path.resolve():
            self.status.setText("Choose a different filename from the source image.")
            return
        output = QSaveFile(path)
        data = (self.response.toPlainText() + "\n").encode("utf-8")
        if not output.open(QIODevice.OpenModeFlag.WriteOnly) or output.write(data) != len(data) or not output.commit():
            self.status.setText(f"Could not save text: {output.errorString()}")
        else:
            self.settings.setValue("paths/output", str(Path(path).absolute().parent))
            self.settings.sync()
            self.status.setText(f"Saved {Path(path).name}.")

    def closeEvent(self, event):
        """Keep the window alive until a background request has finished."""
        if self.worker is not None or self.catalog.busy:
            self.status.setText("Wait for the current operation to finish before closing.")
            event.ignore()
            return
        if not self._confirm_pending():
            event.ignore()
            return
        if not self.catalog.confirm_discard():
            event.ignore()
            return
        super().closeEvent(event)


def main():
    """Start the Image to Text desktop application."""
    app = QApplication(sys.argv)
    window = ImageToTextWindow()
    window.show()
    return app.exec()
