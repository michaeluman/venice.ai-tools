"""Offline coverage for reviewed batch filenames, SQLite links, and rollback."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from modules import image_catalog, image_catalog_gui, image_to_text, image_to_text_gui


class CatalogTests(unittest.TestCase):
    """Exercise the directory catalog against real files and an offline service."""

    def setUp(self):
        """Prepare two distinguishable fixtures and an unrelated file."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.first = self.root / "a.PNG"
        self.second = self.root / "b.jpg"
        Image.new("RGB", (32, 32), "steelblue").save(self.first)
        Image.new("RGB", (32, 32), "orange").save(self.second)
        (self.root / "notes.txt").write_text("Retain this file")
        self.database = self.root / image_catalog.DATABASE_NAME

    def _suggestion(self, source, filename):
        return image_catalog.CatalogSuggestion(source, filename, "A reviewable image.",
                                               hashlib.sha256(source.read_bytes()).hexdigest(), "vision")

    def _records(self):
        with sqlite3.connect(self.database) as connection:
            return connection.execute("SELECT image_path, original_name, description FROM image_descriptions ORDER BY image_path").fetchall()

    def test_scan_and_structured_suggestion(self):
        """Queue supported local files and treat model output as plain data."""
        (self.root / "subdirectory").mkdir()
        (self.root / "alias.png").symlink_to(self.first)
        self.assertEqual(image_catalog.scan_directory(self.root), (self.first, self.second))
        answer = image_to_text.ImageDescription('```json\n{"filename": "../Blue Sky.png", "description": "A blue square."}\n```', False)
        with patch.object(image_catalog, "describe_image", return_value=answer) as describe:
            suggestion = image_catalog.suggest_image(self.first, model="vision", api_key="offline", max_tokens=512)
        self.assertEqual(suggestion.filename, "blue-sky.PNG")
        self.assertEqual(suggestion.description, "A blue square.")
        self.assertEqual(suggestion.sha256, hashlib.sha256(self.first.read_bytes()).hexdigest())
        self.assertEqual(describe.call_args.args[0].data, self.first.read_bytes())
        self.assertEqual(describe.call_args.args[1], image_catalog.CATALOG_PROMPT)
        self.assertEqual(describe.call_args.kwargs, {"model": "vision", "api_key": "offline", "max_tokens": 512})
        self.assertFalse(self.database.exists())
        self.assertTrue(self.first.exists())
        for answer in (image_to_text.ImageDescription("not JSON", False),
                       image_to_text.ImageDescription(json.dumps({"filename": "blue", "description": ""}), False),
                       image_to_text.ImageDescription("{}", True)):
            with patch.object(image_catalog, "describe_image", return_value=answer):
                with self.assertRaises(image_to_text.ImageToTextError):
                    image_catalog.suggest_image(self.first)

    def test_apply_preserves_bytes_and_updates_catalog_links(self):
        """Keep relative links valid after applying and then renaming an image again."""
        first_bytes, second_bytes = self.first.read_bytes(), self.second.read_bytes()
        suggestions = [self._suggestion(self.first, "blue.PNG"), self._suggestion(self.second, "orange.jpg")]
        self.assertEqual(image_catalog.apply_catalog(self.root, suggestions), self.database)
        blue, orange = self.root / "blue.PNG", self.root / "orange.jpg"
        self.assertFalse(self.first.exists())
        self.assertFalse(self.second.exists())
        self.assertEqual(blue.read_bytes(), first_bytes)
        self.assertEqual(orange.read_bytes(), second_bytes)
        self.assertEqual(self._records(), [("blue.PNG", "a.PNG", "A reviewable image."),
                                          ("orange.jpg", "b.jpg", "A reviewable image.")])
        renamed = replace(self._suggestion(blue, "blue-square.PNG"), description="Edited caption")
        image_catalog.apply_catalog(self.root, [renamed])
        self.assertEqual(self._records()[0], ("blue-square.PNG", "blue.PNG", "Edited caption"))
        self.assertFalse(blue.exists())
        self.assertEqual((self.root / "blue-square.PNG").read_bytes(), first_bytes)
        # A case-only rename should be allowed on a case-sensitive filesystem,
        # even when the old spelling is present in the catalog.
        source = self.root / "blue-square.PNG"
        if not (self.root / "Blue-square.PNG").exists():
            image_catalog.apply_catalog(self.root, [self._suggestion(source, "Blue-square.PNG")])
            self.assertEqual(self._records()[0][0], "Blue-square.PNG")
        with sqlite3.connect(self.database) as connection:
            for path, fingerprint in connection.execute("SELECT image_path, sha256 FROM image_descriptions"):
                self.assertEqual(fingerprint, hashlib.sha256((self.root / path).read_bytes()).hexdigest())

    def test_collision_changed_image_and_rename_failure_roll_back(self):
        """Protect unrelated filenames, stale image suggestions, and earlier renamed files."""
        suggestions = [self._suggestion(self.first, "blue.PNG"), self._suggestion(self.second, "orange.jpg")]
        target = self.root / "orange.jpg"
        target.write_bytes(b"Unrelated content")
        with self.assertRaises(FileExistsError):
            image_catalog.apply_catalog(self.root, suggestions)
        self.assertTrue(self.first.exists())
        self.assertEqual(target.read_bytes(), b"Unrelated content")
        target.unlink()
        Image.new("RGB", (32, 32), "red").save(self.second)
        with self.assertRaisesRegex(ValueError, "Source image changed"):
            image_catalog.apply_catalog(self.root, suggestions)
        self.assertTrue(self.first.exists())
        suggestions[1] = self._suggestion(self.second, "orange.jpg")
        rename = image_catalog._rename_exclusive

        def fail_second(source, destination):
            if source == self.second:
                raise OSError("Injected filesystem error")
            rename(source, destination)

        with patch.object(image_catalog, "_rename_exclusive", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "Injected filesystem error"):
                image_catalog.apply_catalog(self.root, suggestions)
        self.assertTrue(self.first.exists())
        self.assertTrue(self.second.exists())
        self.assertFalse((self.root / "blue.PNG").exists())
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [])

    def test_database_write_failure_restores_images_and_existing_record(self):
        """Restore even the last renamed file if a SQLite write fails during application."""
        image_catalog.apply_catalog(self.root, [self._suggestion(self.first, self.first.name)])
        original_records = self._records()
        with sqlite3.connect(self.database) as connection:
            connection.execute("""CREATE TRIGGER reject_image BEFORE INSERT ON image_descriptions
                WHEN NEW.image_path = 'orange.jpg' BEGIN SELECT RAISE(ABORT, 'Injected database error'); END""")
        suggestions = [self._suggestion(self.first, "blue.PNG"), self._suggestion(self.second, "orange.jpg")]
        with self.assertRaisesRegex(sqlite3.IntegrityError, "Injected database error"):
            image_catalog.apply_catalog(self.root, suggestions)
        self.assertEqual(self._records(), original_records)
        self.assertTrue(self.first.exists())
        self.assertTrue(self.second.exists())
        self.assertFalse((self.root / "blue.PNG").exists())
        self.assertFalse((self.root / "orange.jpg").exists())

    def test_unique_suggestion_and_invalid_edited_name(self):
        """Resolve automatic collisions and reject unsafe edited paths before renaming."""
        suggested = self._suggestion(self.first, "blue.PNG")
        self.assertEqual(image_catalog.unique_suggestion(suggested, ["blue.png", "blue-2.PNG"]).filename, "blue-3.PNG")
        for name in ("../blue.PNG", "blue.jpg", ".hidden.PNG", "folder\\blue.PNG"):
            with self.assertRaises(ValueError):
                image_catalog.apply_catalog(self.root, [replace(suggested, filename=name)])
        self.assertTrue(self.first.exists())

    def test_desktop_queue_preview_retry_and_approval(self):
        """Use real controls to review, edit, and apply queued suggestions after approval."""
        app = QApplication.instance() or QApplication([])
        with (patch.object(image_to_text_gui, "get_venice_api_key", return_value=""),
              patch.object(image_to_text_gui, "QSettings", return_value=QSettings(
                  str(self.root / "settings.ini"), QSettings.IniFormat))):
            window = image_to_text_gui.ImageToTextWindow()
        self.addCleanup(window.close)
        window.key_edit.setText("offline-key")
        panel = window.catalog
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.root)):
            window.scan_directory_action.trigger()
        self.assertIs(window.tabs.currentWidget(), panel)
        self.assertEqual(panel.table.rowCount(), 2)
        self.assertTrue(panel.generate_button.isEnabled())
        self.assertFalse(panel.apply_button.isEnabled())
        suggestions = [self._suggestion(self.first, "blue.PNG"), self._suggestion(self.second, "orange.jpg")]

        def wait_for_worker():
            for _ in range(100):
                app.processEvents()
                if not panel.busy:
                    return
                QTest.qWait(10)
            self.fail("Catalog worker did not finish")

        with patch.object(image_catalog_gui, "suggest_image", side_effect=[suggestions[0], ValueError("Offline failure")]):
            panel.generate_button.click()
            wait_for_worker()
        self.assertEqual(panel.table.item(0, 4).text(), "Ready")
        self.assertEqual(panel.table.item(1, 4).text(), "Failed")
        self.assertFalse(panel.apply_button.isEnabled())
        panel.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        self.assertTrue(panel.apply_button.isEnabled())
        panel.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
        with patch.object(image_catalog_gui, "suggest_image", return_value=suggestions[1]) as suggest:
            panel.generate_button.click()
            wait_for_worker()
        suggest.assert_called_once()
        self.assertEqual(suggest.call_args.args[0], self.second)
        panel.table.setCurrentCell(0, 1)
        self.assertEqual(panel.filename_edit.text(), "blue.PNG")
        self.assertTrue(panel.fingerprint_edit.isReadOnly())
        self.assertEqual(panel.fingerprint_edit.text(), suggestions[0].sha256)
        panel.filename_edit.setText("blue-square.PNG")
        panel.description_edit.setPlainText("Edited blue description.")
        self.assertEqual(panel.table.item(0, 2).text(), "blue-square.PNG")
        self.assertFalse(self.database.exists())
        self.assertTrue(self.first.exists())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            panel.apply_button.click()
        self.assertFalse(self.database.exists())
        self.assertTrue(self.first.exists())
        window.open_image(self.first)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            panel.apply_button.click()
            wait_for_worker()
        self.assertEqual(panel.table.item(0, 4).text(), "Saved")
        self.assertEqual(panel.table.item(1, 4).text(), "Saved")
        self.assertEqual(window.image_path, self.root / "blue-square.PNG")
        self.assertEqual(self._records()[0], ("blue-square.PNG", "a.PNG", "Edited blue description."))
        self.assertEqual(panel.fingerprint_edit.text(), suggestions[0].sha256)
        self.assertFalse(panel.apply_button.isEnabled())
