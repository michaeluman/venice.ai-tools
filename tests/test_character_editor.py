"""Exercise character turnaround generation, scoped storage and the desktop workflow offline."""

import base64
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from modules.character_editor import generate_character_view, generate_character_views, character_project_paths
from modules.character_editor_gui import CharacterEditorWindow
from modules.image_edit import EditImage, EditModel
from modules.music_video import ProjectPaths
from modules.slideshow_project import Slide, SlideshowProject, TextImageModel, slide_inputs
from modules.video_project import (Character, Scene, build_scene_prompt, load_characters, load_project_characters,
                                   misplaced_project_assets, save_characters, update_character)


def image_fixture(color):
    """Create a decodable portrait that meets the editor upload limit."""
    buffer = io.BytesIO()
    Image.new("RGB", (192, 320), color).save(buffer, format="PNG")
    return EditImage.from_bytes(buffer.getvalue())


class CharacterEditorTests(unittest.TestCase):
    """Check reference consistency, compatibility, isolation and persistence."""

    def setUp(self):
        """Use an isolated library and a three-image fixture."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.global_file = self.root / "global" / "characters.json"
        self.images = [image_fixture(color) for color in ("red", "green", "blue")]
        self.text_model = TextImageModel("test-front", "Test Front", {"aspectRatios": ["9:16"]})
        self.edit_model = EditModel("test-edit", "Test Edit", constraints={"aspectRatios": ["9:16"]})

    def test_three_views_use_one_front_reference(self):
        """Generate the front by text and transform that same source into both other angles."""
        front = self.images[0]
        responses = [Mock(ok=True, headers={"content-type": "image/png"}, content=image.data) for image in self.images]
        with patch("modules.slideshow_project.requests.post", side_effect=responses) as post:
            views = generate_character_views(Character("Mara", "Red coat", generation_prompt="Illustration"),
                                             self.text_model, self.edit_model, "test-key")
        self.assertEqual(views, dict(zip(("Front", "Side", "Back"), self.images)))
        calls = post.call_args_list
        self.assertTrue(calls[0].args[0].endswith("/image/generate"))
        self.assertIn("front view", calls[0].kwargs["json"]["prompt"])
        for call, angle in zip(calls[1:], ("side profile", "rear view")):
            self.assertTrue(call.args[0].endswith("/image/edit"))
            self.assertEqual(base64.b64decode(call.kwargs["json"]["image"]), front.data)
            self.assertIn(angle, call.kwargs["json"]["prompt"])
            self.assertIn("Red coat", call.kwargs["json"]["prompt"])
            self.assertIn("Illustration", call.kwargs["json"]["prompt"])

    def test_individual_views_use_image_to_image(self):
        """Generate every viewing direction from the selected reference, even without identity text."""
        character = Character("", generation_prompt="")
        response = Mock(ok=True, headers={"content-type": "image/png"}, content=self.images[2].data)
        with patch("modules.image_edit.requests.post", return_value=response) as post:
            for view, angle, source in zip(("Front", "Side", "Back"),
                                           ("front view", "side profile", "rear view"), self.images):
                result = generate_character_view(character, view, source, self.edit_model, "test-key")
                self.assertEqual(result, self.images[2])
                call = post.call_args
                self.assertTrue(call.args[0].endswith("/image/edit"))
                payload = call.kwargs["json"]
                self.assertEqual(base64.b64decode(payload["image"]), source.data)
                self.assertEqual(payload["model"], self.edit_model.model_id)
                self.assertEqual(payload["aspect_ratio"], "9:16")
                self.assertIn(angle, payload["prompt"])
                self.assertIn("Match the supplied reference image", payload["prompt"])

    def test_partial_completion_can_resume(self):
        """Keep the paid front and retry the missing views after an edit failure."""
        character = Character("Mara", "Red coat")
        completed = {}
        with (patch("modules.character_editor.generate_text_image", return_value=self.images[0]),
              patch("modules.character_editor.edit_image", side_effect=RuntimeError("offline"))):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                generate_character_views(character, self.text_model, self.edit_model, "test-key", on_view=completed.__setitem__)
        self.assertEqual(completed, {"Front": self.images[0]})
        with (patch("modules.character_editor.generate_text_image") as generate,
              patch("modules.character_editor.edit_image", side_effect=self.images[1:])):
            result = generate_character_views(character, self.text_model, self.edit_model, "test-key", existing=completed)
            generate.assert_not_called()
        self.assertEqual(list(result.values()), self.images)

    def test_complete_turnaround_from_image_without_text(self):
        """An existing front view can complete the turnaround using only the edit model."""
        with (patch("modules.character_editor.generate_text_image") as generate,
              patch("modules.character_editor.edit_image", side_effect=self.images[1:]) as edit):
            result = generate_character_views(Character(""), None, self.edit_model, "test-key",
                                              existing={"Front": self.images[0]})
        generate.assert_not_called()
        self.assertEqual([call.args[0] for call in edit.call_args_list], [self.images[0], self.images[0]])
        self.assertEqual(list(result.values()), self.images)

    def test_scoped_library_portability_and_prompt_resolution(self):
        """A private character with the same name stays distinct and moves with its project."""
        project = SlideshowProject.create(self.root, "Private Cast")
        self.assertTrue(project.paths.character_images.is_dir())
        paths = [self.images[i].save(self.root / f"view-{i}.png") for i in range(3)]
        shared = save_characters([Character("Mara", "Global", str(paths[0]))], self.global_file)
        save_characters([Character("Mara", "Private", str(paths[1]), "Ink drawing", str(paths[0]), str(paths[2]))],
                        project.paths.character_library)
        combined = load_project_characters(project.paths, shared)
        self.assertEqual([char.selection_key for char in combined], ["Mara", "project:Mara"])
        self.assertEqual(len(load_project_characters(ProjectPaths(self.root / "Different"), shared)), 1)
        prompt = build_scene_prompt("", Scene(1, 5, "Walk", ["project:Mara"]), combined, "seedance")
        self.assertIn("Mara: Private", prompt)
        slide_prompt, refs = slide_inputs(project, Slide(prompt="Walk", character_names=["project:Mara"]), combined)
        self.assertIn("Private", slide_prompt)
        sheet = combined[1].reference_image()
        self.assertEqual(refs, [sheet])
        self.assertIn("front, side, back, left to right", slide_prompt)
        self.assertIn("front, side, back, left to right", prompt)
        self.assertEqual(sheet.parent, project.paths.character_images / ".reference-sheets")
        self.assertEqual(shared[0].reference_image(), Path(shared[0].image_path))
        with Image.open(sheet) as image:
            width, height = image.size
            self.assertEqual(width, 2040)
            for index, expected in enumerate(((0, 128, 0), (255, 0, 0), (0, 0, 255))):
                pixel = image.getpixel((width * (2 * index + 1) // 6, height // 2))
                self.assertTrue(all(abs(a - b) < 5 for a, b in zip(pixel, expected)))
        self.assertEqual(misplaced_project_assets(project.paths, project.file), {})
        records = json.loads(project.paths.character_library.read_text())
        self.assertTrue(all(records[0][field].startswith("images/") for field in ("image_path", "side_image_path", "back_image_path")))
        moved = self.root / "Moved"
        shutil.move(project.paths.root, moved)
        local = load_characters(ProjectPaths(moved).character_library)[0]
        self.assertEqual(local.generation_prompt, "Ink drawing")
        self.assertEqual(EditImage.from_file(local.back_image_path), self.images[2])
        self.assertEqual(character_project_paths(moved / project.file.name).root, moved)

    def test_reference_sheet_refreshes_after_view_edit(self):
        """Reuse the derived image until a source changes, and support incomplete turnarounds."""
        front, side = [self.images[i].save(self.root / f"view-{i}.png") for i in range(2)]
        character = Character("Mara", image_path=str(front), side_image_path=str(side))
        first = character.reference_image()
        self.assertEqual(first, character.reference_image())
        self.images[2].save(side)
        second = character.reference_image()
        self.assertNotEqual(first, second)
        self.assertTrue(second.is_file())
        character.image_path = ""
        self.assertEqual(character.reference_image(), side)
        character.side_image_path = ""
        self.assertIsNone(character.reference_image())

    def test_image_generator_uses_turnaround_sheet(self):
        """Selecting a character in Image Generator uses a single reference sheet."""
        script = Path(__file__).resolve().parents[1] / "venice-ai-image.py"
        spec = importlib.util.spec_from_file_location("reference_sheet_image_app", script)
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        paths = [image.save(self.root / f"image-view-{index}.png") for index, image in enumerate(self.images)]
        character = Character("Mara", "Red coat", str(paths[0]),
                              side_image_path=str(paths[1]), back_image_path=str(paths[2]))
        window = Mock()
        window.reference_list.count.return_value = 1
        window.reference_list.item.return_value.data.return_value = character
        prompt, references = app.ImageGenerationWindow.edit_inputs(window, "Walk")
        self.assertEqual(references, [character.reference_image()])
        self.assertIn("Mara (reference image 1): Red coat", prompt)
        self.assertIn("front, side, back, left to right", prompt)

    def test_single_character_updates_preserve_other_records_and_detect_conflicts(self):
        """Do not lose another editor's additions or overwrite a changed selected character."""
        original = update_character(None, Character("Mara", "Old"), self.global_file)
        update_character(None, Character("Ada"), self.global_file)
        update_character(original, Character("Mara", "New"), self.global_file)
        self.assertEqual([char.name for char in load_characters(self.global_file)], ["Mara", "Ada"])
        with self.assertRaisesRegex(RuntimeError, "changed"):
            update_character(original, Character("Mara", "Stale"), self.global_file)

    def test_gui_generation_save_and_reopen(self):
        """Use the real editor controls with mocked Venice responses and verify saved views."""
        app = QApplication.instance() or QApplication([])
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        with (patch("modules.character_editor_gui.get_venice_api_key", return_value="test-key"),
              patch("modules.character_editor_gui.QSettings", return_value=settings)):
            window = CharacterEditorWindow(global_library=self.global_file)
        window.show()
        window.theme_actions["dark"].trigger()
        app.processEvents()
        self.assertEqual(window.palette().color(QPalette.Window).name(), "#202124")
        self.assertEqual(settings.value("appearance/theme"), "dark")
        window.new_button.click()
        window.name_edit.setText("Demo")
        window.description_edit.setPlainText("A character")
        window.prompt_edit.setPlainText("An illustration")
        with (patch("modules.character_editor.generate_text_image", return_value=self.images[0]),
              patch("modules.character_editor.edit_image", side_effect=self.images[1:])):
            window.generate_button.click()
            for _ in range(200):
                app.processEvents()
                if window.worker is None:
                    break
                QTest.qWait(10)
        self.assertIsNone(window.worker)
        self.assertTrue(all(not preview.source.isNull() for preview in window.previews.values()))
        window.save_button.click()
        character, = load_characters(self.global_file)
        self.assertEqual(character.generation_prompt, "An illustration")
        self.assertEqual(EditImage.from_file(character.side_image_path), self.images[1])
        with (patch("modules.image_edit_gui.get_venice_api_key", return_value=""),
              patch("modules.image_edit_gui.QSettings", return_value=settings)):
            window.view_actions["Side"][1].click()
            editor = window.view_editor
            app.processEvents()
            self.assertEqual(editor.palette().color(QPalette.Window).name(), "#202124")
            editor.theme_actions["light"].trigger()
            self.assertTrue(window.theme_actions["light"].isChecked())
            self.assertEqual(settings.value("appearance/theme"), "light")
            editor.theme_actions["dark"].trigger()
            self.assertTrue(window.theme_actions["dark"].isChecked())
            editor.prompt_edit.setPlainText("Change the color")
            with patch("modules.image_edit_gui.edit_image", return_value=self.images[2]):
                editor.apply_button.click()
                for _ in range(200):
                    app.processEvents()
                    if editor.worker is None:
                        break
                    QTest.qWait(10)
            self.assertEqual(editor.session.current.image, self.images[2])
            editor.save_button.click()
            for _ in range(20):
                app.processEvents()
                if window.view_editor is None:
                    break
                QTest.qWait(10)
        self.assertIsNone(window.view_editor)
        window.save_button.click()
        self.assertEqual(EditImage.from_file(load_characters(self.global_file)[0].side_image_path), self.images[2])
        window.theme_actions["light"].trigger()
        app.processEvents()
        self.assertEqual(window.palette().color(QPalette.Window).name(), "#f0f0f0")
        self.assertTrue(window.close())

    def test_gui_generate_individual_reference_views(self):
        """Generate from a file and existing views, preserving other views and failed targets."""
        app = QApplication.instance() or QApplication([])
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        reference_file = self.images[0].save(self.root / "reference.png")
        with (patch("modules.character_editor_gui.get_venice_api_key", return_value="test-key"),
              patch("modules.character_editor_gui.QSettings", return_value=settings)):
            window = CharacterEditorWindow(global_library=self.global_file)
        window.show()
        window.new_button.click()
        window.text_model.setCurrentText("")
        self.assertTrue(window.view_actions["Front"][3].isEnabled())
        self.assertFalse(window.generate_button.isEnabled())

        def wait_for_request():
            for _ in range(200):
                app.processEvents()
                if window.worker is None:
                    break
                QTest.qWait(10)
            self.assertIsNone(window.worker)

        with (patch("modules.character_editor_gui.QFileDialog.getOpenFileName", return_value=(str(reference_file), "")),
              patch("modules.character_editor.edit_image", return_value=self.images[1]) as edit):
            window.view_actions["Front"][3].click()
            self.assertFalse(window.view_actions["Side"][3].isEnabled())
            wait_for_request()
            self.assertEqual(edit.call_args.args[0], self.images[0])
            self.assertIn("front view", edit.call_args.args[1])
        self.assertEqual(EditImage.from_file(window.paths["Front"]), self.images[1])
        front_path = window.paths["Front"]
        self.assertTrue(window.complete_button.isEnabled())

        with (patch("modules.character_editor_gui.QInputDialog.getItem", return_value=("Front view", True)),
              patch("modules.character_editor.edit_image", return_value=self.images[2]) as edit):
            window.view_actions["Side"][3].click()
            wait_for_request()
            self.assertEqual(edit.call_args.args[0], self.images[1])
        self.assertEqual(window.paths["Front"], front_path)
        side_path = window.paths["Side"]

        with (patch("modules.character_editor_gui.QInputDialog.getItem", return_value=("Side view", True)),
              patch("modules.character_editor.edit_image", return_value=self.images[0]) as edit):
            window.view_actions["Back"][3].click()
            wait_for_request()
            self.assertEqual(edit.call_args.args[0], self.images[2])
        self.assertEqual(window.paths["Front"], front_path)
        self.assertEqual(window.paths["Side"], side_path)
        self.assertEqual(EditImage.from_file(window.paths["Back"]), self.images[0])
        previous = dict(window.paths)

        with (patch("modules.character_editor_gui.QInputDialog.getItem", return_value=("Back view", True)),
              patch("modules.character_editor.edit_image", side_effect=RuntimeError("offline")),
              patch("modules.character_editor_gui.QMessageBox.warning")):
            window.view_actions["Front"][3].click()
            wait_for_request()
        self.assertEqual(window.paths, previous)

        with (patch("modules.character_editor_gui.QInputDialog.getItem", return_value=("Back view", True)),
              patch("modules.character_editor.edit_image", return_value=self.images[2])):
            window.view_actions["Front"][3].click()
            wait_for_request()
        self.assertEqual(window.paths["Side"], previous["Side"])
        self.assertEqual(window.paths["Back"], previous["Back"])
        self.assertEqual(EditImage.from_file(window.paths["Front"]), self.images[2])
        window.name_edit.setText("Reference character")
        window.save_button.click()
        saved, = load_characters(self.global_file)
        self.assertEqual(EditImage.from_file(saved.image_path), self.images[2])
        self.assertEqual(EditImage.from_file(saved.side_image_path), self.images[2])
        self.assertEqual(EditImage.from_file(saved.back_image_path), self.images[0])
        self.assertTrue(window.close())


if __name__ == "__main__":
    unittest.main()
