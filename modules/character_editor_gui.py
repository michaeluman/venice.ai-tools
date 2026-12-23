"""Desktop character library manager and three-view generation workspace."""

import argparse
import sys
import tempfile
import uuid
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from modules.character_editor import VIEWS, character_project_paths, generate_character_view, generate_character_views
from modules.image_edit import EditImage, EditModel
from modules.image_edit_gui import IMAGE_FILTER, ImageEditorWindow, ImagePreview, RequestWorker
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.qt_theme import add_theme_menu
from modules.slideshow_project import DEFAULT_REFERENCE_MODEL, DEFAULT_TEXT_MODEL, TextImageModel, fetch_image_models
from modules.tts import get_venice_api_key
from modules.video_project import CHARACTERS_PATH, Character, load_characters, project_slug, update_character


class CharacterViewEditor(ImageEditorWindow):
    """Reuse the Image Editor's complete revision workflow for one character view."""

    def __init__(self, parent, view, path, api_key, model, on_accept):
        super().__init__(theme_settings=parent.preferences, on_theme_change=parent.set_theme)
        self.setParent(parent, Qt.Window)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Edit Character — {view} View")
        self.on_accept = on_accept
        self.api_key_edit.setText(api_key)
        self.model_combo.clear()
        self.model_combo.addItem(model.model_id, model)
        self.open_button.hide()
        self.open_action.setVisible(False)
        self.open_action.setShortcut("")
        self.save_button.setText("Use This View")
        self.save_action.setText("Use This View")
        self.load_image(path)

    def save_image(self):
        """Return the selected revision to the character draft and close the editor."""
        if self.on_accept(self.session.current.image):
            # The user explicitly selected which revision to retain in the character.
            self.saved_revisions.update(range(len(self.session.revisions)))
            self.close()


class CharacterEditorWindow(QMainWindow):
    """Manage either character library and generate, review and edit turnaround views."""

    generated_view = Signal(str, object)

    def __init__(self, project_file=None, global_library=CHARACTERS_PATH):
        super().__init__()
        self.setWindowTitle("Venice AI Character Editor")
        self.resize(1380, 850)
        self.preferences = QSettings("VeniceAI", "CharacterEditor")
        self.global_library = Path(global_library).expanduser().resolve()
        self.project_file = None
        self.project_paths = None
        self.scope = "global"
        self.characters = []
        self.original = None
        self.draft_active = False
        self.paths = {view: "" for view in VIEWS}
        self.temporary = tempfile.TemporaryDirectory(prefix="venice-character-")
        self.worker = None
        self.request_callback = None
        self.replace_turnaround = False
        self.failed_staging = False
        self.view_editor = None
        self._build_ui()
        self._apply_theme = add_theme_menu(self, self.preferences, default="light")
        fit_window_to_available_screen(self, center=True)
        self.generated_view.connect(self._received_view)
        if project_file:
            self._set_project(project_file)
        else:
            self._load_library()

    def _build_ui(self):
        file_menu = self.menuBar().addMenu("&File")
        self.new_action = file_menu.addAction("New Character…", self._new_character, "Ctrl+N")
        self.open_action = file_menu.addAction("Open Project…", self._open_project, "Ctrl+O")
        self.save_action = file_menu.addAction("Save Character", self._save, "Ctrl+S")
        add_quit_action(self, file_menu)
        add_full_screen_menu(self)
        add_about_menu(self, "Venice AI Character Editor",
                       "Create, edit and manage reusable character reference images in global and project libraries.")
        self.library_combo = QComboBox()
        self.library_combo.addItem("Global Library", "global")
        self.library_combo.currentIndexChanged.connect(self._switch_library)
        self.project_button = QPushButton("Open Project…")
        self.project_button.clicked.connect(self._open_project)
        self.library_location = QLabel()
        self.library_location.setWordWrap(True)
        self.character_list = QListWidget()
        self.character_list.currentRowChanged.connect(self._select_character)
        self.new_button = QPushButton("New Character")
        self.new_button.clicked.connect(self._new_character)
        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self._reload)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete)
        self.copy_button = QPushButton("Copy to Other Library")
        self.copy_button.clicked.connect(self._copy_character)
        library = QWidget()
        library.setMinimumWidth(220)
        library_layout = QVBoxLayout(library)
        library_layout.addWidget(QLabel("Character library"))
        library_layout.addWidget(self.library_combo)
        library_layout.addWidget(self.project_button)
        library_layout.addWidget(self.library_location)
        library_layout.addWidget(self.character_list, 1)
        library_layout.addWidget(self.new_button)
        library_layout.addWidget(self.copy_button)
        library_actions = QHBoxLayout()
        library_actions.addWidget(self.reload_button)
        library_actions.addWidget(self.delete_button)
        library_layout.addLayout(library_actions)

        self.name_edit = QLineEdit()
        self.description_edit = QPlainTextEdit()
        self.description_edit.setPlaceholderText("Appearance, age, clothing, distinguishing features…")
        self.description_edit.setFixedHeight(86)
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText("Art direction, visual style, materials, lighting…")
        self.prompt_edit.setFixedHeight(86)
        details = QFormLayout()
        details.addRow("Name", self.name_edit)
        details.addRow("Description", self.description_edit)
        details.addRow("Generation prompt", self.prompt_edit)
        for field in (self.name_edit, self.description_edit, self.prompt_edit):
            field.textChanged.connect(self._update_controls)

        self.api_key_edit = QLineEdit(get_venice_api_key() or "")
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_edit.setPlaceholderText("VENICE_API_KEY")
        self.text_model = QComboBox()
        self.edit_model = QComboBox()
        for combo, default, cls in ((self.text_model, DEFAULT_TEXT_MODEL, TextImageModel),
                                    (self.edit_model, DEFAULT_REFERENCE_MODEL, EditModel)):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            model_id = self.preferences.value(f"models/{default}", default, str)
            combo.addItem(model_id, cls(model_id, model_id))
            combo.currentTextChanged.connect(self._update_controls)
        self.refresh_models_button = QPushButton("Refresh Venice Models")
        self.refresh_models_button.clicked.connect(self._refresh_models)
        self.aspect = QComboBox()
        self.aspect.addItems(["9:16", "2:3", "3:4", "1:1", "16:9"])
        self.aspect.setCurrentText(self.preferences.value("aspect", "9:16", str))
        self.api_key_edit.textChanged.connect(self._update_controls)
        options = QFormLayout()
        options.addRow("API key", self.api_key_edit)
        options.addRow("Text-to-image model", self.text_model)
        options.addRow("Image-to-image model", self.edit_model)
        model_actions = QHBoxLayout()
        model_actions.addWidget(QLabel("Aspect ratio"))
        model_actions.addWidget(self.aspect)
        model_actions.addStretch()
        model_actions.addWidget(self.refresh_models_button)
        options.addRow(model_actions)
        generation = QGroupBox("View generation")
        generation.setLayout(options)

        self.previews = {}
        self.view_actions = {}
        view_layout = QHBoxLayout()
        for view in VIEWS:
            group = QGroupBox(view + " view" + (" — primary reference" if view == "Front" else ""))
            layout = QVBoxLayout(group)
            preview = ImagePreview("No image")
            preview.setMinimumHeight(230)
            self.previews[view] = preview
            layout.addWidget(preview, 1)
            actions = QHBoxLayout()
            buttons = []
            for label, callback in (("Import…", self._import_view), ("Edit…", self._edit_view), ("Clear", self._clear_view)):
                button = QPushButton(label)
                button.clicked.connect(partial(callback, view))
                actions.addWidget(button)
                buttons.append(button)
            reference_button = QPushButton("Generate from Image…")
            reference_button.setToolTip(f"Generate the {view.lower()} view from an existing view or image file.")
            reference_button.clicked.connect(partial(self._generate_from_image, view))
            layout.addWidget(reference_button)
            self.view_actions[view] = [*buttons, reference_button]
            layout.addLayout(actions)
            view_layout.addWidget(group, 1)

        self.generate_button = QPushButton("Generate All 3 Views")
        self.generate_button.clicked.connect(partial(self._generate, False))
        self.complete_button = QPushButton("Generate Missing Views")
        self.complete_button.clicked.connect(partial(self._generate, True))
        self.save_button = QPushButton("Save Character")
        self.save_button.clicked.connect(self._save)
        actions = QHBoxLayout()
        actions.addWidget(self.generate_button)
        actions.addWidget(self.complete_button)
        actions.addStretch()
        actions.addWidget(self.save_button)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()

        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.addLayout(details)
        editor_layout.addWidget(generation)
        editor_layout.addLayout(view_layout, 1)
        editor_layout.addLayout(actions)
        editor_layout.addWidget(self.progress)
        editor_scroll = QScrollArea()
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setFrameShape(QScrollArea.NoFrame)
        editor_scroll.setWidget(editor)
        editor_scroll.setMinimumSize(0, 0)
        editor_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        splitter = QSplitter()
        splitter.addWidget(library)
        splitter.addWidget(editor_scroll)
        splitter.setSizes([255, 1125])
        self.setCentralWidget(splitter)

    def set_theme(self, theme):
        """Apply the shared light or dark application palette and remember the choice."""
        self._apply_theme(theme)

    @property
    def library_path(self):
        """Return the selected global or project-local character definitions path."""
        return self.project_paths.character_library if self.scope == "project" else self.global_library

    def _draft(self):
        return Character(self.name_edit.text().strip(), self.description_edit.toPlainText().strip(),
                         self.paths["Front"], self.prompt_edit.toPlainText().strip(),
                         self.paths["Side"], self.paths["Back"], self.scope)

    def _dirty(self):
        return self.draft_active and self._draft() != (self.original or Character("", scope=self.scope))

    def _confirm_leave(self):
        if not self._dirty():
            return True
        answer = QMessageBox.question(self, "Unsaved character", "Save changes to this character?",
                                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        return (answer == QMessageBox.Discard or (answer == QMessageBox.Save and self._save()))

    def _show_draft(self, character, *, new=False):
        self.original = None if new else character
        self.draft_active = character is not None
        value = character or Character("")
        self.name_edit.setText(value.name)
        self.description_edit.setPlainText(value.description)
        self.prompt_edit.setPlainText(value.generation_prompt)
        self.paths = {view: getattr(value, field) for view, field in VIEWS.items()}
        for view in VIEWS:
            self._preview(view)
        self._update_controls()

    def _load_library(self, selected_name=None):
        try:
            self.characters = load_characters(self.library_path)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Character library error", str(exc))
            self.characters = []
        self.library_location.setText(str(self.library_path))
        with QSignalBlocker(self.character_list):
            self.character_list.clear()
            self.character_list.addItems([character.name for character in self.characters])
            row = next((i for i, item in enumerate(self.characters) if item.name == selected_name), 0)
            row = row if self.characters else -1
            self.character_list.setCurrentRow(row)
        self._show_draft(self.characters[row] if row >= 0 else None)
        self.statusBar().showMessage(f"{len(self.characters)} characters in the {self.scope} library.")

    def _select_character(self, row):
        if self.worker or row < 0:
            return
        name = self.characters[row].name
        if not self._confirm_leave():
            with QSignalBlocker(self.character_list):
                self.character_list.setCurrentRow(next((i for i, item in enumerate(self.characters)
                                                       if self.original and item.name == self.original.name), -1))
            return
        row = next((i for i, item in enumerate(self.characters) if item.name == name), -1)
        with QSignalBlocker(self.character_list):
            self.character_list.setCurrentRow(row)
        self._show_draft(self.characters[row] if row >= 0 else None)

    def _new_character(self):
        if not self._confirm_leave():
            return
        with QSignalBlocker(self.character_list):
            self.character_list.setCurrentRow(-1)
        self._show_draft(Character("", scope=self.scope), new=True)
        self.name_edit.setFocus()

    def _save(self):
        if not self.draft_active or self.worker:
            return False
        try:
            saved = update_character(self.original, self._draft(), self.library_path)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Save character", str(exc))
            return False
        self._load_library(saved.name)
        self.statusBar().showMessage(f"Saved {saved.name} to the {self.scope} library.")
        return True

    def _delete(self):
        if self.original is None or not self._confirm_leave():
            return
        character = self.original
        if QMessageBox.question(self, "Delete character", f"Delete {character.name!r} from the {self.scope} library?\n"
                                "Projects using this character may need their selections updated.") != QMessageBox.Yes:
            return
        try:
            update_character(character, None, self.library_path)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Delete character", str(exc))
            return
        self._load_library()

    def _reload(self):
        if self._confirm_leave():
            self._load_library(self.original.name if self.original else None)

    def _switch_library(self):
        requested = self.library_combo.currentData()
        if requested == self.scope:
            return
        if not self._confirm_leave():
            with QSignalBlocker(self.library_combo):
                self.library_combo.setCurrentIndex(self.library_combo.findData(self.scope))
            return
        self.scope = requested
        self._load_library()

    def _open_project(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Open Project Library", str(self.project_file or Path.home()),
                                                 "Venice and Suno projects (*.json)")
        if filename and self._confirm_leave():
            try:
                self._set_project(filename)
            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(self, "Open project", str(exc))

    def _set_project(self, filename):
        paths = character_project_paths(filename)
        self.project_file = Path(filename).resolve()
        self.project_paths = paths
        with QSignalBlocker(self.library_combo):
            self.library_combo.clear()
            self.library_combo.addItem("Global Library", "global")
            self.library_combo.addItem(f"Project: {paths.root.name}", "project")
            self.library_combo.setCurrentIndex(1)
        self.scope = "project"
        self._load_library()

    def _copy_character(self):
        if not self.original or not self._confirm_leave():
            return
        character = replace(self.original)
        self.scope = "project" if self.scope == "global" else "global"
        with QSignalBlocker(self.library_combo):
            self.library_combo.setCurrentIndex(self.library_combo.findData(self.scope))
        self._load_library()
        with QSignalBlocker(self.character_list):
            self.character_list.setCurrentRow(-1)
        character.scope = self.scope
        self._show_draft(character, new=True)
        self.statusBar().showMessage("Review the copy and save it to this library.")

    def _preview(self, view):
        preview = self.previews[view]
        path = self.paths[view]
        preview.placeholder = "No image"
        image = None
        if path:
            try:
                image = EditImage.from_file(path)
            except (OSError, ValueError):
                preview.placeholder = "Missing or unreadable image"
        preview.set_image(image)
        preview.setToolTip(path)

    def _stage_image(self, view, image):
        try:
            prefix = project_slug(self.name_edit.text())
        except ValueError:
            prefix = "character"
        target = Path(self.temporary.name) / f"{prefix}-{view.lower()}-{uuid.uuid4().hex[:10]}.png"
        image.save(target)
        self.paths[view] = str(target)
        self._preview(view)
        self._update_controls()

    def _import_view(self, view):
        filename, _ = QFileDialog.getOpenFileName(self, f"Import {view} View", self.paths[view], IMAGE_FILTER)
        if filename:
            try:
                # Snapshot the file so changes to the original cannot affect the draft.
                self._stage_image(view, EditImage.from_file(filename))
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Import image", str(exc))

    def _clear_view(self, view):
        self.paths[view] = ""
        self._preview(view)
        self._update_controls()

    def _choose_reference_path(self, view):
        other_views = [source for source in VIEWS if source != view]
        sources = {f"{source} view": self.paths[source] for source in (*other_views, view)
                   if not self.previews[source].source.isNull()}
        if sources:
            reference, accepted = QInputDialog.getItem(
                self, f"Generate {view} View from Image", "Reference image",
                [*sources, "Image file…"], 0, False,
            )
            if not accepted:
                return ""
            if reference in sources:
                return sources[reference]
        filename, _ = QFileDialog.getOpenFileName(self, f"Choose Reference for {view} View", "", IMAGE_FILTER)
        return filename

    def _generate_from_image(self, view):
        path = self._choose_reference_path(view)
        if not path:
            return
        try:
            reference = EditImage.from_file(path)
            reference.validate_input()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Reference image", str(exc))
            return
        operation = partial(generate_character_view, self._draft(), view, reference,
                            self._model(self.edit_model, EditModel), self.api_key_edit.text().strip(),
                            aspect_ratio=self.aspect.currentText())
        self._start_request(operation, partial(self._single_view_finished, view),
                            f"Generating {view.lower()} view from reference image…")

    def _single_view_finished(self, view, image):
        if self._accept_view(view, image):
            self.statusBar().showMessage(f"{view} view generated. Review the image and Save Character.")

    def _edit_view(self, view):
        try:
            EditImage.from_file(self.paths[view]).validate_input()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Edit view", str(exc))
            return
        self.view_editor = CharacterViewEditor(self, view, self.paths[view], self.api_key_edit.text().strip(),
                                               self._model(self.edit_model, EditModel), partial(self._accept_view, view))
        self.view_editor.destroyed.connect(self._view_editor_closed)
        self.view_editor.show()
        self._update_controls()

    def _accept_view(self, view, image):
        try:
            self._stage_image(view, image)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Store character view", str(exc))
            return False
        return True

    def _view_editor_closed(self):
        self.view_editor = None
        self._update_controls()

    def _model(self, combo, cls):
        value = combo.currentText().strip()
        model = combo.currentData()
        return model if isinstance(model, cls) and model.model_id == value else cls(value, value)

    def _refresh_models(self):
        self._start_request(partial(fetch_image_models, self.api_key_edit.text().strip()), self._models_loaded,
                            "Loading Venice image models…")

    def _models_loaded(self, result):
        for combo, models in zip((self.text_model, self.edit_model), result):
            previous = combo.currentText()
            with QSignalBlocker(combo):
                combo.clear()
                for model in models:
                    combo.addItem(model.model_id, model)
                    combo.setItemData(combo.count() - 1, model.name, Qt.ToolTipRole)
                if combo.findText(previous) >= 0:
                    combo.setCurrentText(previous)
        self.statusBar().showMessage("Venice models refreshed.")

    def _generate(self, missing_only):
        if not missing_only and any(self.paths.values()):
            if QMessageBox.question(self, "Regenerate turnaround", "Generate a new front, side and back view? "
                                    "Save the character after reviewing the new images.") != QMessageBox.Yes:
                return
        existing = {}
        if missing_only:
            for view, path in self.paths.items():
                if path:
                    try:
                        existing[view] = EditImage.from_file(path)
                    except (OSError, ValueError):
                        continue
        self.replace_turnaround = not missing_only
        self.failed_staging = False
        operation = partial(generate_character_views, self._draft(), self._model(self.text_model, TextImageModel),
                            self._model(self.edit_model, EditModel), self.api_key_edit.text().strip(),
                            aspect_ratio=self.aspect.currentText(), existing=existing, on_view=self.generated_view.emit)
        self._start_request(operation, self._generation_finished, "Generating character views…")

    @Slot(str, object)
    def _received_view(self, view, image):
        try:
            self._stage_image(view, image)
            if view == "Front" and self.replace_turnaround:
                self._clear_view("Side")
                self._clear_view("Back")
        except (OSError, ValueError) as exc:
            self.failed_staging = True
            QMessageBox.warning(self, "Store generated view", str(exc))
            return
        self.statusBar().showMessage(f"{view} view generated. Working on remaining views…")

    def _generation_finished(self, _result):
        if self.failed_staging:
            self.statusBar().showMessage("Some generated views could not be stored. Review the available images.")
        else:
            self.statusBar().showMessage("Generation complete. Review the views and Save Character.")

    def _start_request(self, operation, callback, message):
        if self.worker:
            return
        self.worker = RequestWorker(operation, self)
        self.request_callback = callback
        self.worker.result_ready.connect(self._request_succeeded)
        self.worker.failed.connect(self._request_failed)
        self.worker.finished.connect(self._request_finished)
        self.progress.show()
        self.statusBar().showMessage(message)
        self._update_controls()
        self.worker.start()

    @Slot(object)
    def _request_succeeded(self, result):
        self.request_callback(result)

    @Slot(str)
    def _request_failed(self, message):
        self.statusBar().showMessage("Request failed. Completed views can still be saved or used to generate missing views.")
        QMessageBox.warning(self, "Venice request failed", message)

    @Slot()
    def _request_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.request_callback = None
        self.progress.hide()
        self._update_controls()

    def _update_controls(self, *_args):
        if not hasattr(self, "save_button"):
            return
        ready = self.worker is None and self.view_editor is None
        active = ready and self.draft_active
        for widget in (self.library_combo, self.project_button, self.character_list, self.new_button, self.reload_button,
                       self.new_action, self.open_action, self.api_key_edit, self.text_model, self.edit_model, self.aspect):
            widget.setEnabled(ready)
        for widget in (self.name_edit, self.description_edit, self.prompt_edit):
            widget.setEnabled(active)
        self.delete_button.setEnabled(active and self.original is not None)
        self.copy_button.setEnabled(active and self.original is not None and self.project_paths is not None)
        self.save_button.setEnabled(active and bool(self.name_edit.text().strip()))
        self.save_action.setEnabled(self.save_button.isEnabled())
        has_key = bool(self.api_key_edit.text().strip())
        self.refresh_models_button.setEnabled(ready and has_key)
        can_generate_from_text = (active and has_key and bool(self.name_edit.text().strip())
                                  and bool(self.description_edit.toPlainText().strip() or self.prompt_edit.toPlainText().strip())
                                  and bool(self.text_model.currentText().strip()))
        can_generate_from_image = active and has_key and bool(self.edit_model.currentText().strip())
        self.generate_button.setEnabled(can_generate_from_text and can_generate_from_image)
        missing = {view for view in VIEWS if self.previews[view].source.isNull()}
        self.complete_button.setEnabled(active and has_key and bool(missing)
                                        and ("Front" not in missing or can_generate_from_text)
                                        and (not missing.intersection(("Side", "Back")) or can_generate_from_image))
        for view, (import_button, edit_button, clear_button, reference_button) in self.view_actions.items():
            import_button.setEnabled(active)
            edit_button.setEnabled(active and not self.previews[view].source.isNull())
            clear_button.setEnabled(active and bool(self.paths[view]))
            reference_button.setEnabled(can_generate_from_image)

    def closeEvent(self, event):
        """Allow closing after generation and unsaved changes have been resolved."""
        if self.worker or self.view_editor or not self._confirm_leave():
            event.ignore()
            return
        self.preferences.setValue(f"models/{DEFAULT_TEXT_MODEL}", self.text_model.currentText())
        self.preferences.setValue(f"models/{DEFAULT_REFERENCE_MODEL}", self.edit_model.currentText())
        self.preferences.setValue("aspect", self.aspect.currentText())
        self.temporary.cleanup()
        super().closeEvent(event)


def main(argv=None):
    """Start the standalone character editor, optionally opening a project's local library."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", help="Existing video, slideshow or Suno project JSON file")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    try:
        window = CharacterEditorWindow(args.project)
    except (OSError, ValueError, RuntimeError) as exc:
        QMessageBox.critical(None, "Could not open character editor", str(exc))
        return 1
    window.show()
    return app.exec()
