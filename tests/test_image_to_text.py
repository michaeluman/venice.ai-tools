"""Offline checks for vision requests, pricing, and desktop file selection."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QFontDialog, QInputDialog, QMessageBox
from requests import Response

from modules import image_to_text, image_to_text_gui, image_to_text_project


def response(data, status=200):
    """Create a Requests response with a fixture body."""
    result = Response()
    result.status_code = status
    result._content = json.dumps(data).encode("utf-8")
    return result


def model_entry(model_id, *, vision=True, offline=False):
    """Return vision model metadata with a fixture USD token rate."""
    return {
        "id": model_id, "type": "text",
        "model_spec": {
            "name": model_id.title(), "offline": offline, "capabilities": {"supportsVision": vision},
            "pricing": {"input": {"usd": 2, "diem": 3}, "output": {"usd": 5}},
        },
    }


class ImageToTextTests(unittest.TestCase):
    """Exercise the tool without a Venice account or network connection."""

    def setUp(self):
        """Create one small PNG to use for both cost prediction and requests."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.image_path = Path(directory.name) / "fixture.png"
        Image.new("RGB", (64, 96), "steelblue").save(self.image_path)

    def test_vision_model_discovery_filters_catalog_and_reads_usd_rates(self):
        """Offer online vision-capable text models and use their advertised USD prices."""
        with patch.object(image_to_text.requests, "get", return_value=response({"data": [
            model_entry("z-vision"), model_entry("offline", offline=True),
            model_entry("text-only", vision=False), model_entry("a-vision"),
        ]})) as get:
            models = image_to_text.fetch_vision_models(api_key="test-key")
        self.assertEqual(models, [
            image_to_text.VisionModel("a-vision", "A-Vision", 2, 5),
            image_to_text.VisionModel("z-vision", "Z-Vision", 2, 5),
        ])
        self.assertEqual(get.call_args.kwargs["params"], {"type": "text"})

    def test_estimate_only_never_uploads(self):
        """Use the selected model, prompt, image dimensions, and token cap for the estimate."""
        with (
            patch.object(image_to_text, "get_venice_api_key", return_value="test-key"),
            patch.object(image_to_text.requests, "get",
                         return_value=response({"data": [model_entry("other-vision")]})),
            patch.object(image_to_text.requests, "post") as post,
            redirect_stdout(io.StringIO()) as output,
        ):
            exit_code = image_to_text.main([
                str(self.image_path), "--model", "other-vision", "--prompt", "Test",
                "--max-tokens", "100", "--estimate-only",
            ])
        self.assertEqual(exit_code, 0)
        self.assertIn("$0.000526 USD", output.getvalue())
        self.assertIn("~13 input tokens", output.getvalue())
        post.assert_not_called()

    def test_cli_sends_selected_model_and_prints_only_description_to_stdout(self):
        """Build one chat message with the selected model and original local image bytes."""
        answer = {
            "choices": [{"message": {"content": "A blue rectangle."}, "finish_reason": "length"}],
            "cost": {"usd": 0.0003, "diem": 0},
        }
        with (
            patch.object(image_to_text, "get_venice_api_key", return_value="test-key"),
            patch.object(image_to_text.requests, "get",
                         return_value=response({"data": [model_entry("other-vision")]})),
            patch.object(image_to_text.requests, "post", return_value=response(answer)) as post,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as status,
        ):
            exit_code = image_to_text.main([
                str(self.image_path), "--model", "other-vision", "--prompt", "Name the color.",
                "--max-tokens", "700",
            ])
        self.assertEqual(exit_code, 0)
        self.assertEqual(output.getvalue(), "A blue rectangle.\n")
        self.assertIn("Estimated cost", status.getvalue())
        self.assertIn("Venice reported: $0.000300 USD", status.getvalue())
        self.assertIn("token limit", status.getvalue())
        self.assertTrue(post.call_args.args[0].endswith("/chat/completions"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "other-vision")
        self.assertEqual(payload["max_completion_tokens"], 700)
        self.assertEqual(payload["messages"], [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Name the color."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,"
                                                    + base64.b64encode(self.image_path.read_bytes()).decode("ascii")}},
            ],
        }])

    def test_default_model_and_service_error(self):
        """Report Venice's reason for a failed request without silently changing models."""
        image = image_to_text.load_image(self.image_path)
        with patch.object(image_to_text.requests, "post",
                          return_value=response({"error": "Unsupported image"}, 400)) as post:
            with self.assertRaisesRegex(image_to_text.ImageToTextError, r"HTTP 400.*Unsupported image"):
                image_to_text.describe_image(image, api_key="test-key")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "venice-uncensored-1-2")

    def test_missing_rates_and_invalid_image(self):
        """Handle missing model prices and reject unreadable local images."""
        model = image_to_text.VisionModel("vision-model", "Vision Model")
        image = image_to_text.load_image(self.image_path)
        self.assertIsNone(image_to_text.estimate_cost(model, image))
        self.image_path.write_bytes(b"not an image")
        with self.assertRaisesRegex(ValueError, "Cannot decode image"):
            image_to_text.load_image(self.image_path)


class ImageToTextDesktopTests(unittest.TestCase):
    """Check local desktop workflows and preferences without service requests."""

    @classmethod
    def setUpClass(cls):
        """Create the Qt application required by the desktop window."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        """Create independent image and export directories and isolated settings."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.first = root / "images" / "first.png"
        self.second = root / "other-images" / "second.png"
        self.destination = root / "descriptions"
        self.destination.mkdir()
        for path in (self.first, self.second):
            path.parent.mkdir()
            Image.new("RGB", (32, 32), "steelblue").save(path)
        for mock in (
            patch.object(image_to_text_gui, "get_venice_api_key", return_value=""),
            patch.object(image_to_text_gui, "QSettings", side_effect=lambda *_: QSettings(
                str(root / "preferences.ini"), QSettings.IniFormat)),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def _window(self):
        window = image_to_text_gui.ImageToTextWindow()
        self.addCleanup(window.close)
        return window

    def _select_image(self, action, path):
        initial = []

        def choose(dialog):
            initial.append((dialog.directory().absolutePath(), dialog.selectedFiles()))
            if path:
                dialog.selectFile(str(path))
            return bool(path)

        with patch.object(QFileDialog, "exec", choose):
            action()
        return initial[0]

    def test_open_preselects_current_image_and_remembers_source_directory(self):
        """Reopen the selected file and restore its directory in a new session."""
        window = self._window()
        self._select_image(window.open_action.trigger, self.first)
        self.assertEqual(window.image_path, self.first)
        self.assertEqual(self._select_image(window.open_button.click, self.second),
                         (str(self.first.parent), [str(self.first)]))
        self.assertEqual(window.image_path, self.second)
        invalid = self.first.parent / "invalid.png"
        invalid.write_bytes(b"not an image")
        for selection in (None, invalid):
            self.assertEqual(self._select_image(window.open_action.trigger, selection),
                             (str(self.second.parent), [str(self.second)]))
            self.assertEqual(window.image_path, self.second)
        window.close()
        reopened = self._window()
        directory, _ = self._select_image(reopened.open_action.trigger, None)
        self.assertEqual(directory, str(self.second.parent))

    def test_image_preview_accepts_project_drops_and_archives_after_description(self):
        """Load image drops only in an idle project, using copy semantics until described."""
        window = self._window()
        window.show()

        def drag_and_drop(urls, actions=Qt.DropAction.CopyAction | Qt.DropAction.MoveAction):
            mime = QMimeData()
            mime.setUrls(urls)
            enter = QDragEnterEvent(QPoint(20, 20), actions, mime, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.ShiftModifier)
            enter.ignore()
            QApplication.sendEvent(window.preview, enter)
            drop = QDropEvent(QPointF(20, 20), actions, mime, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.ShiftModifier)
            drop.ignore()
            QApplication.sendEvent(window.preview, drop)
            return enter.isAccepted(), drop.isAccepted(), drop.dropAction()

        first_url = QUrl.fromLocalFile(str(self.first))
        second_url = QUrl.fromLocalFile(str(self.second))
        self.assertFalse(window.preview.acceptDrops())
        self.assertEqual(drag_and_drop([first_url])[:2], (False, False))
        self.assertIsNone(window.image_path)
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Drop Project", True))):
            window.new_project_action.trigger()
        self.assertTrue(window.preview.acceptDrops())
        self.assertIn("Drag and drop", window.preview.text())

        self.assertEqual(drag_and_drop([first_url]), (True, True, Qt.DropAction.CopyAction))
        self.assertEqual(window.image_path, self.first)
        self.assertTrue(self.first.exists())
        self.assertEqual(window.project.images, ())
        self.assertEqual(window.settings.value("paths/input"), str(self.first.parent))
        self.assertTrue(window.drop_hint.isVisible())

        unsupported = self.first.parent / "story.txt"
        unsupported.write_text("Text")
        for urls in ([first_url, second_url], [QUrl("https://example.com/image.png")],
                     [QUrl.fromLocalFile(str(unsupported))], [QUrl.fromLocalFile(str(self.first.parent))]):
            self.assertEqual(drag_and_drop(urls)[:2], (False, False))
            self.assertEqual(window.image_path, self.first)
        self.assertEqual(drag_and_drop([second_url], Qt.DropAction.MoveAction)[:2], (False, False))
        invalid = self.first.parent / "invalid.png"
        invalid.write_bytes(b"not an image")
        self.assertEqual(drag_and_drop([QUrl.fromLocalFile(str(invalid))])[:2], (True, False))
        self.assertEqual(window.image_path, self.first)

        window.worker = object()
        window._update_controls()
        try:
            self.assertFalse(window.preview.acceptDrops())
            self.assertEqual(drag_and_drop([second_url])[:2], (False, False))
        finally:
            window.worker = None
            window._update_controls()
        window.key_edit.setText("offline-test-key")
        with patch.object(window, "_start_request") as request:
            window.describe_button.click()
            request.call_args.args[2](image_to_text.ImageDescription("A blue square.", False))
        self.assertFalse(self.first.exists())
        self.assertEqual(window.image_path.name, "Drop Project-001-r01.png")
        self.assertEqual((window.project.root / "descriptions" / "Drop Project-001.txt").read_text(), "A blue square.\n")
        self.assertTrue(window.preview.acceptDrops())
        self.assertEqual(drag_and_drop([second_url])[:2], (True, True))
        self.assertTrue(self.second.exists())
        window.close_project_action.trigger()
        self.assertFalse(window.preview.acceptDrops())
        self.assertEqual(drag_and_drop([second_url])[:2], (False, False))

    def test_save_reuses_successful_destination_and_current_image_name(self):
        """Remember the last export directory through image changes and relaunches."""
        window = self._window()
        window.open_image(self.first)
        window.response.setPlainText("First description.")
        window._update_controls()
        output = self.destination / "custom-name.txt"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")) as dialog:
            window.save_action.trigger()
            self.assertEqual(dialog.call_args.args[2], str(self.first.with_suffix(".txt")))
        self.assertEqual(output.read_text(), "First description.\n")

        window.open_image(self.second)
        window.response.setPlainText("Second description.")
        window._update_controls()
        suggested = self.destination / "second.txt"
        failed = self.first.parent / "missing-folder" / "failed.txt"
        for selection in ("", str(self.first.with_suffix(".csv")), str(failed)):
            with patch.object(QFileDialog, "getSaveFileName", return_value=(selection, "")) as dialog:
                window.save_button.click()
                self.assertEqual(dialog.call_args.args[2], str(suggested))
            self.assertEqual(window.settings.value("paths/output"), str(self.destination))
        window.close()

        reopened = self._window()
        reopened.open_image(self.second)
        reopened.response.setPlainText("Second description.")
        reopened._update_controls()
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(suggested), "")) as dialog:
            reopened.save_action.trigger()
            self.assertEqual(dialog.call_args.args[2], str(suggested))
        self.assertEqual(suggested.read_text(), "Second description.\n")

    def test_named_prompts_persist_and_can_be_selected_for_description(self):
        """Save separate named multiline prompts and reuse one in a new window."""
        window = self._window()
        prompts = {"Alt text": "Write concise alt text.",
                   "OCR / עברית": "Transcribe text in its original language.\nPreserve line breaks."}
        for index, (name, prompt) in enumerate(prompts.items()):
            window.prompt.setPlainText(prompt)
            with patch.object(QInputDialog, "getText", return_value=(name, True)):
                if index == 0:
                    window.save_prompt_button.click()
                else:
                    window.save_prompt_action.trigger()
            self.assertEqual(window.prompt_combo.currentText(), name)
            self.assertEqual(window.prompt.toPlainText(), prompt)
        window.close()

        reopened = self._window()
        self.assertEqual(reopened.prompt.toPlainText(), image_to_text.DEFAULT_PROMPT)
        for name, prompt in prompts.items():
            reopened.prompt_combo.setCurrentIndex(reopened.prompt_combo.findText(name))
            self.assertEqual(reopened.prompt.toPlainText(), prompt)
        reopened.open_image(self.first)
        reopened.key_edit.setText("offline-test-key")
        with patch.object(reopened, "_start_request") as request:
            reopened.describe_button.click()
            request.assert_called_once()
            operation = request.call_args.args[1]
            self.assertEqual(operation.args[1], prompts["OCR / עברית"])
        reopened.prompt_combo.setCurrentIndex(0)
        self.assertEqual(reopened.prompt.toPlainText(), image_to_text.DEFAULT_PROMPT)
        self.assertFalse(reopened.delete_prompt_button.isEnabled())

    def test_prompt_replacement_and_deletion_require_confirmation(self):
        """Preserve named presets when canceled, and persist confirmed changes."""
        window = self._window()
        window.prompt.setPlainText("Original prompt")
        with patch.object(QInputDialog, "getText", return_value=("Caption", True)):
            window.save_prompt_button.click()
        window.prompt.setPlainText("Updated prompt")
        with patch.object(QInputDialog, "getText", return_value=("caption", True)) as name_dialog:
            with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                window.save_prompt_button.click()
            self.assertEqual(name_dialog.call_args.kwargs["text"], "Caption")
            self.assertEqual(window.prompt_combo.currentData(), "Original prompt")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                window.save_prompt_button.click()
        self.assertEqual(window.prompt_combo.count(), 2)
        self.assertEqual(window.prompt_combo.currentData(), "Updated prompt")
        window.close()

        reopened = self._window()
        reopened.prompt_combo.setCurrentIndex(1)
        self.assertEqual(reopened.prompt.toPlainText(), "Updated prompt")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            reopened.delete_prompt_button.click()
        self.assertEqual(reopened.prompt_combo.count(), 2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            reopened.delete_prompt_button.click()
        self.assertEqual(reopened.prompt_combo.count(), 1)
        self.assertEqual(reopened.prompt.toPlainText(), "Updated prompt")
        reopened.close()
        self.assertEqual(self._window().prompt_combo.count(), 1)

    def test_blank_and_canceled_prompt_saves_do_not_create_presets(self):
        """Protect the built-in prompt and avoid storing empty or canceled entries."""
        window = self._window()
        for name, accepted in (("", True), ("Default instructions", True), ("Canceled", False)):
            with patch.object(QInputDialog, "getText", return_value=(name, accepted)):
                window.save_prompt_button.click()
            self.assertEqual(window.prompt_combo.count(), 1)
        window.prompt.setPlainText("  \n")
        self.assertFalse(window.save_prompt_button.isEnabled())
        self.assertFalse(window.save_prompt_action.isEnabled())

    def test_project_archives_named_images_and_browses_multiple_descriptions(self):
        """Create and reopen a project through File, export stories, and browse history."""
        root = self.destination / "Cedar Lake"
        window = self._window()
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Cedar Lake", True))):
            window.new_project_action.trigger()
        self.assertIsNotNone(window.project)
        self.assertEqual(window.project.root, root)
        self.assertTrue(window.project.file.is_file())
        self.assertTrue((root / "images").is_dir())
        self.assertTrue((root / "descriptions").is_dir())

        def describe(text):
            window.key_edit.setText("offline-test-key")
            result = image_to_text.ImageDescription(text, False)
            with patch.object(window, "_start_request") as request:
                window.describe_button.click()
                request.assert_called_once()
                request.call_args.args[2](result)
            window._update_controls()

        first_bytes = self.first.read_bytes()
        self._select_image(window.open_action.trigger, self.first)
        self.assertTrue(self.first.exists(), "Loading alone must leave the source in place")
        describe("First description")
        self.assertFalse(self.first.exists())
        self.assertEqual(window.image_path, root / "images" / "Cedar Lake-001-r01.png")
        self.assertEqual(window.image_path.read_bytes(), first_bytes)
        self.assertEqual(window.history_images.count(), 1)
        self.assertEqual((root / "descriptions" / "Cedar Lake-001.txt").read_text(), "First description\n")
        window.save_action.trigger()
        self.assertEqual(len(list((root / "descriptions").glob("*.txt"))), 1)

        # A second request for the same archived image creates a separate story.
        describe("Another description of the first image")
        self.assertEqual(len(window.project.images), 1)
        self.assertEqual((root / "descriptions" / "Cedar Lake-002.txt").read_text(),
                         "Another description of the first image\n")
        start, _ = self._select_image(window.open_action.trigger, self.second)
        self.assertEqual(start, str(self.first.parent))
        model = image_to_text.VisionModel("other-vision", "Other Vision", 1, 2)
        window._set_models([model])
        window.model_combo.setCurrentIndex(1)
        window.max_tokens.setValue(2048)
        describe("Second image")
        self.assertFalse(self.second.exists())
        self.assertEqual(window.image_path, root / "images" / "Cedar Lake-002-r01.png")
        self.assertEqual(window.history_images.count(), 2)
        self.assertEqual((root / "descriptions" / "Cedar Lake-003.txt").read_text(), "Second image\n")
        project_file = window.project.file
        window.close()

        # Simulate an older record with no export, and a missing previously exported file.
        (root / "descriptions" / "Cedar Lake-002.txt").unlink()
        (root / "descriptions" / "Cedar Lake-003.txt").unlink()
        (root / "descriptions" / "Cedar Lake-001.txt").write_text("User-edited text")
        payload = json.loads(project_file.read_text(encoding="utf-8"))
        payload["descriptions"][2]["export_path"] = ""
        project_file.write_text(json.dumps(payload), encoding="utf-8")

        reopened = self._window()
        reopened._set_models([model])
        reopened.model_combo.setCurrentIndex(0)
        reopened.max_tokens.setValue(512)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(root)):
            reopened.open_project_action.trigger()
        self.assertEqual(reopened.model_combo.currentData(), model)
        self.assertEqual(reopened.max_tokens.value(), 2048)
        self.assertEqual(reopened.tabs.currentIndex(), 1)
        self.assertIn("Restored 2 description file", reopened.status.text())
        self.assertEqual((root / "descriptions" / "Cedar Lake-001.txt").read_text(), "User-edited text")
        self.assertEqual((root / "descriptions" / "Cedar Lake-002.txt").read_text(),
                         "Another description of the first image\n")
        self.assertEqual((root / "descriptions" / "Cedar Lake-003.txt").read_text(), "Second image\n")
        reopened.history_images.setCurrentRow(0)
        self.assertEqual(reopened.history_descriptions.count(), 2)
        reopened.history_descriptions.setCurrentRow(1)
        self.assertEqual(reopened.history_response.toPlainText(), "Another description of the first image")
        reopened.history_images.setCurrentRow(1)
        self.assertEqual(reopened.history_response.toPlainText(), "Second image")
        reopened.save_action.trigger()
        self.assertEqual((root / "descriptions" / "Cedar Lake-003.txt").read_text(), "Second image\n")
        reopened.history_open_button.click()
        self.assertEqual(reopened.tabs.currentIndex(), 0)
        self.assertEqual(reopened.image_path, root / "images" / "Cedar Lake-002-r01.png")
        reopened.close_project_action.trigger()
        self.assertIsNone(reopened.project)
        self.assertFalse(reopened.tabs.isTabEnabled(1))

    def test_project_failed_request_and_archive_retry_keep_source_safe(self):
        """Only remove the image after a successful request and committed project history."""
        root = self.destination / "Retry Project"
        window = self._window()
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Retry Project", True))):
            window.new_project_action.trigger()
        window.open_image(self.first)
        window.key_edit.setText("offline-test-key")

        def wait_for_request():
            for _ in range(100):
                QTest.qWait(10)
                if window.worker is None:
                    return
            self.fail("Description request did not finish")

        with patch.object(image_to_text_gui, "describe_image", side_effect=image_to_text.ImageToTextError("offline")):
            window.describe_button.click()
            wait_for_request()
        self.assertTrue(self.first.exists())
        self.assertEqual(window.project.images, ())
        result = image_to_text.ImageDescription("A successful result.", False)
        with patch.object(image_to_text_gui, "describe_image", return_value=result):
            with patch.object(image_to_text_project, "save_project", side_effect=OSError("disk full")):
                window.describe_button.click()
                wait_for_request()
        self.assertTrue(self.first.exists())
        self.assertEqual(window.response.toPlainText(), result.text)
        self.assertIn("Save Text to retry", window.status.text())
        with patch.object(image_to_text_gui, "describe_image") as request:
            window.save_button.click()
            request.assert_not_called()
        self.assertFalse(self.first.exists())
        self.assertEqual((root / "descriptions" / "Retry Project-001.txt").read_text(), result.text + "\n")

    def test_new_project_name_is_requested_only_after_directory_selection(self):
        """Cancel either wizard step without creating anything and preserve an existing project."""
        window = self._window()
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=""),
              patch.object(QInputDialog, "getText") as name_dialog):
            window.new_project_action.trigger()
            name_dialog.assert_not_called()
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Canceled", False))):
            window.new_project_action.trigger()
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertIsNone(window.project)
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Named Project", True))):
            window.new_project_button.click()
            existing = window.project
            window.new_project_button.click()
        self.assertIs(window.project, existing)
        self.assertTrue(existing.file.is_file())

    def test_model_and_token_preferences_restore_before_and_after_model_refresh(self):
        """Persist the selected model identity and token size across sessions."""
        window = self._window()
        model = image_to_text.VisionModel("other-vision", "Other Vision", 1, 2)
        window._set_models([model])
        window.model_combo.setCurrentIndex(1)
        window.max_tokens.setValue(4096)
        window.close()

        reopened = self._window()
        self.assertEqual(reopened.model_combo.currentData().model_id, model.model_id)
        self.assertEqual(reopened.model_combo.currentText(), model.name)
        self.assertEqual(reopened.max_tokens.value(), 4096)
        reopened._set_models([model])
        self.assertEqual(reopened.model_combo.currentData(), model)
        self.assertEqual(reopened.max_tokens.value(), 4096)
        reopened._set_models([image_to_text.VisionModel("another-model", "Another Model")])
        self.assertEqual(reopened.model_combo.currentData().model_id, image_to_text.DEFAULT_MODEL)
        self.assertIn("unavailable", reopened.status.text())

    def test_description_font_setting_applies_to_both_views_and_persists(self):
        """Select the description font and size through Settings and restore it on relaunch."""
        window = self._window()
        window.response.setPlainText("Generated description")
        window.history_response.setPlainText("Earlier description")
        instructions_font = window.prompt.font()
        history_instructions_font = window.history_instructions.font()
        font = QFont("DejaVu Serif", 16)
        menu_bar = window.menuBar()
        menu_actions = menu_bar.actions()
        menus = {action.text().replace("&", ""): action.menu() for action in menu_actions}
        action = next(item for item in menus["Settings"].actions() if item.text() == "Description Font…")
        with patch.object(QFontDialog, "getFont", return_value=(True, font)) as dialog:
            action.trigger()
            dialog.assert_called_once()
        for control in (window.response, window.history_response):
            self.assertEqual(control.font().family(), font.family())
            self.assertEqual(control.font().pointSize(), 16)
            self.assertEqual(control.document().defaultFont().pointSize(), 16)
        self.assertEqual(window.response.toPlainText(), "Generated description")
        self.assertEqual(window.history_response.toPlainText(), "Earlier description")
        self.assertEqual(window.prompt.font(), instructions_font)
        self.assertEqual(window.history_instructions.font(), history_instructions_font)
        with patch.object(QFontDialog, "getFont", return_value=(False, QFont("DejaVu Sans", 12))):
            action.trigger()
        for theme in ("dark", "light"):
            window.theme_actions[theme].trigger()
            self.assertEqual(window.response.font().pointSize(), 16)
        window.close()

        reopened = self._window()
        for control in (reopened.response, reopened.history_response):
            self.assertEqual(control.font().family(), font.family())
            self.assertEqual(control.font().pointSize(), 16)

    def test_save_and_save_as_project_actions_preserve_working_settings_and_image(self):
        """Save editable settings before generation, then copy a project from the File menu."""
        window = self._window()
        self.assertFalse(window.save_project_action.isEnabled())
        self.assertFalse(window.save_project_as_action.isEnabled())
        self.assertEqual(window.save_action.shortcut().toString(), "Ctrl+S")
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Original", True))):
            window.new_project_action.trigger()
        original = window.project
        self.assertEqual(window.save_project_action.shortcut().toString(), "Ctrl+S")
        self.assertEqual(window.save_project_as_action.shortcut().toString(), "Ctrl+Shift+S")
        self.assertEqual(window.save_action.shortcut().toString(), "Ctrl+Alt+S")
        model = image_to_text.VisionModel("custom-vision", "Custom Vision", 1, 2)
        window._set_models([model])
        window.model_combo.setCurrentIndex(1)
        window.max_tokens.setValue(3000)
        window.prompt.setPlainText("Project draft prompt")
        window.save_project_action.trigger()
        saved = image_to_text_project.ImageToTextProject.load(original.root)
        self.assertEqual(saved.settings, image_to_text_project.ProjectSettings(
            model.model_id, 3000, "Project draft prompt", model.name))
        self.assertEqual(saved.descriptions, ())
        window.close()

        reopened = self._window()
        reopened._set_models([model])
        reopened.model_combo.setCurrentIndex(0)
        reopened.max_tokens.setValue(1024)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(original.root)):
            reopened.open_project_action.trigger()
        self.assertEqual(reopened.model_combo.currentData(), model)
        self.assertEqual(reopened.max_tokens.value(), 3000)
        self.assertEqual(reopened.prompt.toPlainText(), "Project draft prompt")
        original_bytes = self.first.read_bytes()
        reopened.open_image(self.first)
        reopened.key_edit.setText("offline-test-key")
        with patch.object(reopened, "_start_request") as request:
            reopened.describe_button.click()
            request.call_args.args[2](image_to_text.ImageDescription("Generated text", False))
        reopened._update_controls()
        reopened.save_action.trigger()
        original_file = original.root / "images" / "Original-001-r01.png"
        self.assertEqual(original_file.read_bytes(), original_bytes)
        reopened.prompt.setPlainText("Copy-only draft")
        reopened.max_tokens.setValue(4000)
        with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.destination)),
              patch.object(QInputDialog, "getText", return_value=("Duplicate", True))):
            reopened.save_project_as_action.trigger()
            for _ in range(100):
                QTest.qWait(10)
                if reopened.worker is None:
                    break
            self.assertIsNone(reopened.worker)
        self.assertEqual(reopened.project.name, "Duplicate")
        self.assertEqual(reopened.image_path, reopened.project.root / "images" / "Duplicate-001-r01.png")
        self.assertEqual(reopened.image_path.read_bytes(), original_file.read_bytes())
        self.assertEqual(reopened.response.toPlainText(), "Generated text")
        self.assertEqual((reopened.project.root / "descriptions" / "Duplicate-001.txt").read_text(), "Generated text\n")
        self.assertEqual((original.root / "descriptions" / "Original-001.txt").read_text(), "Generated text\n")
        self.assertEqual(reopened.project.settings.prompt, "Copy-only draft")
        self.assertEqual(reopened.project.settings.max_tokens, 4000)
        self.assertEqual(image_to_text_project.ImageToTextProject.load(original.root).settings.max_tokens, 3000)


class ImageToTextProjectTests(unittest.TestCase):
    """Exercise project persistence and safe source removal with local image fixtures."""

    def setUp(self):
        """Create a project and a separate source image."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.source = root / "original.jpg"
        Image.new("RGB", (64, 64), "steelblue").save(self.source)
        project_dir = root / "My Project"
        project_dir.mkdir()
        self.project = image_to_text_project.ImageToTextProject.create(project_dir)
        self.image = image_to_text.load_image(self.source)
        self.result = image_to_text.ImageDescription("A blue square.", False, 0.001)

    def _record(self):
        return self.project.record_description(self.source, self.image, self.result,
                                               prompt="Describe it", model="vision", max_tokens=1024)

    def test_failed_manifest_write_leaves_original_and_allows_retry(self):
        """Never remove the source before the new image and description are recorded."""
        with patch.object(image_to_text_project, "save_project", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self._record()
        self.assertEqual(self.source.read_bytes(), self.image.data)
        self.assertEqual(list((self.project.root / "images").iterdir()), [])
        self.assertEqual(list((self.project.root / "descriptions").iterdir()), [])
        self.assertEqual(self.project.descriptions, ())
        image, description, warning = self._record()
        self.assertFalse(warning)
        self.assertFalse(self.source.exists())
        self.assertEqual(image.path, "images/My Project-001-r01.jpg")
        self.assertEqual(description.image_number, image.number)
        self.assertEqual(description.export_path, "descriptions/My Project-001.txt")
        self.assertEqual((self.project.root / description.export_path).read_text(), self.result.text + "\n")

    def test_failed_text_write_preserves_source_and_allows_retry(self):
        """If story export fails, roll back the new image and leave the source safe."""
        write = image_to_text_project._write_new_file

        def fail_text(path, data):
            if path.suffix == ".txt":
                raise OSError("Cannot write descriptions")
            write(path, data)

        with patch.object(image_to_text_project, "_write_new_file", side_effect=fail_text):
            with self.assertRaisesRegex(OSError, "Cannot write descriptions"):
                self._record()
        self.assertTrue(self.source.exists())
        self.assertEqual(list((self.project.root / "images").iterdir()), [])
        self.assertEqual(list((self.project.root / "descriptions").iterdir()), [])
        self.assertEqual(self.project.descriptions, ())
        _, description, _ = self._record()
        self.assertEqual((self.project.root / description.export_path).read_text(), self.result.text + "\n")

    def test_named_project_creation_validates_name_and_rolls_back_empty_folder(self):
        """Reject path escapes and clean up an unsuccessful creation attempt."""
        parent = self.project.root.parent
        for name in ("", "../escape", "a/b", "a\\b"):
            with self.assertRaises(ValueError):
                image_to_text_project.ImageToTextProject.create(parent, name)
        with patch.object(image_to_text_project, "_write_new_file", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                image_to_text_project.ImageToTextProject.create(parent, "New Project")
        self.assertFalse((parent / "New Project").exists())

    def test_changed_source_and_preexisting_destinations_are_preserved(self):
        """Archive the exact described snapshot and skip colliding project names."""
        existing = self.project.root / "images" / "My Project-001-r01.jpg"
        existing.write_bytes(b"existing image")
        existing_text = self.project.root / "descriptions" / "My Project-001.txt"
        existing_text.write_text("Keep this")
        Image.new("RGB", (64, 64), "tomato").save(self.source)
        changed = self.source.read_bytes()
        image, description, warning = self._record()
        self.assertTrue(warning)
        self.assertEqual(self.source.read_bytes(), changed)
        self.assertEqual(existing.read_bytes(), b"existing image")
        self.assertEqual(image.path, "images/My Project-002-r01.jpg")
        self.assertEqual(self.project.image_path(image).read_bytes(), self.image.data)
        exported = self.project.export_description(description.number)
        self.assertEqual(existing_text.read_text(), "Keep this")
        self.assertEqual(exported.name, "My Project-002.txt")
        self.assertEqual(self.project.export_description(description.number), exported)

    def test_save_restores_missing_description_files_in_existing_project(self):
        """Restore older history in one manifest update and avoid overwriting local edits."""
        image, first, _ = self._record()
        _, second, _ = self.project.record_description(self.project.image_path(image), self.image, self.result,
                                                        prompt="Another prompt", model="vision", max_tokens=1024)
        (self.project.root / first.export_path).unlink()
        (self.project.root / second.export_path).unlink()
        payload = json.loads(self.project.file.read_text(encoding="utf-8"))
        payload["descriptions"][0]["export_path"] = ""
        self.project.file.write_text(json.dumps(payload), encoding="utf-8")
        restored = image_to_text_project.ImageToTextProject.load(self.project.root)
        before = restored.file.read_bytes()
        with patch.object(image_to_text_project, "save_project", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                restored.restore_missing_descriptions()
        self.assertEqual(list((restored.root / "descriptions").iterdir()), [])
        self.assertEqual(restored.file.read_bytes(), before)
        restored.save()
        for item in restored.descriptions:
            self.assertEqual((restored.root / item.export_path).read_text(), self.result.text + "\n")
        changed = restored.root / restored.descriptions[0].export_path
        changed.write_text("User-edited text")
        self.assertEqual(restored.restore_missing_descriptions(), 0)
        self.assertEqual(changed.read_text(), "User-edited text")

    def test_project_can_be_moved_and_reopened(self):
        """Keep image and description links relative to the project directory."""
        image, description, _ = self._record()
        exported = self.project.export_description(description.number)
        new_root = self.project.root.with_name("Relocated")
        self.project.root.rename(new_root)
        reopened = image_to_text_project.ImageToTextProject.load(new_root)
        self.assertEqual(reopened.name, "My Project")
        self.assertEqual(reopened.image_path(reopened.images[0]).read_bytes(), self.image.data)
        self.assertEqual(reopened.descriptions[0].result, self.result)
        self.assertEqual(reopened.export_description(description.number), new_root / "descriptions" / exported.name)

    def test_save_as_copies_all_recorded_content_and_preserves_source(self):
        """Copy project files under the new name and retain generated-but-unexported stories."""
        existing = self.project.root / "descriptions" / "My Project-001.txt"
        existing.write_text("Unrelated existing story")
        image, description, _ = self._record()
        exported = self.project.export_description(description.number)
        self.assertEqual(exported.name, "My Project-002.txt")
        _, legacy, _ = self.project.record_description(self.project.image_path(image), self.image, self.result,
                                                       prompt="Second prompt", model="vision", max_tokens=2048)
        (self.project.root / legacy.export_path).unlink()
        payload = json.loads(self.project.file.read_text(encoding="utf-8"))
        payload["descriptions"][1]["export_path"] = ""
        self.project.file.write_text(json.dumps(payload), encoding="utf-8")
        settings = image_to_text_project.ProjectSettings("new-model", 4096, "New instructions")
        original_manifest = self.project.file.read_bytes()
        duplicate = self.project.save_as(self.project.root.parent, "Copy", settings=settings)
        self.assertEqual(self.project.file.read_bytes(), original_manifest)
        self.assertEqual(duplicate.images[0].path, "images/Copy-001-r01.jpg")
        self.assertEqual(duplicate.image_path(duplicate.images[0]).read_bytes(), self.image.data)
        self.assertEqual(duplicate.descriptions[0].export_path, "descriptions/Copy-002.txt")
        self.assertEqual((duplicate.root / duplicate.descriptions[0].export_path).read_bytes(), exported.read_bytes())
        self.assertEqual(duplicate.descriptions[1].export_path, "descriptions/Copy-003.txt")
        self.assertEqual((duplicate.root / duplicate.descriptions[1].export_path).read_text(), self.result.text + "\n")
        self.assertEqual(duplicate.descriptions[1].result, self.result)
        self.assertEqual(duplicate.settings, settings)
        self.assertEqual(image_to_text_project.ImageToTextProject.load(duplicate.root).settings, settings)

    def test_failed_save_as_cleans_up_copy_and_protects_original(self):
        """Remove a partial new copy if a referenced source image cannot be read."""
        image, _, _ = self._record()
        self.source.write_bytes(self.image.data)
        second, _, _ = self._record()
        self.project.image_path(second).unlink()
        parent = self.project.root.parent
        original_manifest = self.project.file.read_bytes()
        with self.assertRaises(FileNotFoundError):
            self.project.save_as(parent, "Unfinished Copy")
        self.assertFalse((parent / "Unfinished Copy").exists())
        self.assertEqual(self.project.file.read_bytes(), original_manifest)
        self.assertEqual(self.project.image_path(image).read_bytes(), self.image.data)
        with self.assertRaises(FileExistsError):
            self.project.save_as(parent, self.project.name)
        self.assertEqual(self.project.file.read_bytes(), original_manifest)

    def test_existing_unrevisioned_image_names_are_still_readable(self):
        """Keep older project references valid while applying r01 to new source images."""
        image, _, _ = self._record()
        legacy = self.project.root / "images" / "My Project-001.jpg"
        self.project.image_path(image).rename(legacy)
        payload = json.loads(self.project.file.read_text(encoding="utf-8"))
        payload["images"][0]["path"] = "images/My Project-001.jpg"
        payload.pop("settings")
        self.project.file.write_text(json.dumps(payload), encoding="utf-8")

        reopened = image_to_text_project.ImageToTextProject.load(self.project.root)
        self.assertEqual(reopened.settings, image_to_text_project.ProjectSettings("vision", 1024, "Describe it"))
        archived, _, warning = reopened.record_description(
            legacy, image_to_text.load_image(legacy), self.result,
            prompt="Describe it again", model="vision", max_tokens=1024)
        self.assertEqual(reopened.image_path(archived), legacy)
        self.assertFalse(warning)
        self.assertEqual(len(reopened.images), 1)

        self.source.write_bytes(self.image.data)
        new_image, _, _ = reopened.record_description(
            self.source, self.image, self.result, prompt="Describe it", model="vision", max_tokens=1024)
        self.assertEqual(new_image.path, "images/My Project-002-r01.jpg")
        self.assertEqual(legacy.read_bytes(), self.image.data)
