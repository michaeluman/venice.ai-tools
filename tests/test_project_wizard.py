"""Offscreen checks for creating and reopening a configured video project."""

import base64
import json
import os
import runpy
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.music_video import TimedWord
from modules.slideshow_project import TextImageModel

try:
    from PySide6.QtCore import QEventLoop, QProcess, QSettings, Qt, QTimer
    from PySide6.QtGui import QDesktopServices, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "requires PySide6")
class ProjectWizardTests(unittest.TestCase):
    """Verify that the wizard creates the same settings the editor and quote use."""

    @classmethod
    def setUpClass(cls):
        """Start a Qt session without requiring a desktop display."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        cls.project = runpy.run_path(str(Path(__file__).resolve().parents[1] / "venice-ai-video-project.py"))

    def test_creates_and_reopens_project_with_model_specific_media(self):
        """Create a vertical image project with a soundtrack, title, and generated opening frame."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lyrics = root / "song.md"
            lyrics.write_text(
                "Song title\n==========\n\n"
                "**Style:** Slow acoustic ballad\n"
                "- **Tempo**: 72 BPM\n\n"
                "### Verse\n\n"
                "**First lyric** [softly] line\\\n"
                "[Hold [two beats]]\n"
                "_Second lyric line_ \\\\  \n\n"
                "[Chorus]\n"
                "[Third lyric line](https://example.org)\\\n"
                "**Remember this: we sing it together**\n"
                "**Style:**",
                encoding="utf-8-sig",
            )
            expected_lyrics = "First lyric line\nSecond lyric line\n\nThird lyric line\nRemember this: we sing it together"
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            overrides = {"QSettings": lambda *_: settings, "load_characters": list}
            with patch.dict(window_class.__init__.__globals__, overrides):
                window = window_class()
                reopened = window_class()
            window.api_key = reopened.api_key = ""
            model_class = self.project["video"].VideoModelOption
            text = model_class("text-test", "Text model", durations=("5s", "10s"))
            image = model_class("image-test", "Image model", durations=("2s", "5s", "10s"),
                                resolutions=("720p", "1080p"), aspect_ratios=("9:16", "16:9"))
            models = [(text, "text"), (image, "image")]
            window.models_loaded(models, "Catalog loaded")
            wizard = self.project["NewProjectWizard"](window, str(root), text, window.create_wizard_project)
            wizard.set_models(models)
            wizard.name.setText("Portrait Video")
            wizard.show()
            self.app.processEvents()
            wizard.next()
            self.assertIs(wizard.currentPage(), wizard.style_page)
            wizard.style.setPlainText("A portrait of an empty stage under blue lights.")
            wizard.next()
            wizard.next()
            self.assertFalse(wizard.media.isRowVisible(wizard.source))
            wizard.back()
            wizard.model.setCurrentIndex(1)
            for combo, value in ((wizard.renderer.resolution, "720p"), (wizard.renderer.aspect_ratio, "9:16"),
                                 (wizard.renderer.segment, 5)):
                combo.setCurrentIndex(combo.findData(value))
            wizard.next()
            self.assertTrue(wizard.media.isRowVisible(wizard.source))
            wizard.source.setCurrentIndex(1)
            self.assertTrue(wizard.media.isRowVisible(wizard.opening))
            wizard.source.setCurrentIndex(0)
            self.assertFalse(wizard.media.isRowVisible(wizard.opening))

            project_folder = root / "Portrait-Video"
            project_folder.mkdir()
            audio = project_folder / "song.wav"
            audio.touch()
            title = project_folder / "title.png"
            card = QImage(32, 32, QImage.Format_RGB32)
            card.fill(0xFF000000)
            self.assertTrue(card.save(str(title)))
            wizard.soundtrack.edit.setText(str(audio))
            wizard.lyrics.edit.setText(str(lyrics))
            wizard.title_enabled.setChecked(True)
            wizard.title.edit.setText(str(title))
            wizard.title_caption.setPlainText("Portrait Video\nSecond line")
            wizard.strip_audio.setChecked(False)
            with patch("modules.project_wizard.probe_audio_duration", return_value=6.0), patch.object(
                QMessageBox, "question", return_value=QMessageBox.Ok,
            ):
                wizard.button(wizard.WizardButton.FinishButton).click()
            self.assertEqual(wizard.result(), QDialog.Accepted)
            self.assertEqual(settings.value("project_parent"), str(root))

            project_file = project_folder / "Portrait-Video.venice-video-project.json"
            saved = json.loads(project_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["audio_path"], "audio/song.wav")
            self.assertEqual(saved["starting_image_path"], "")
            self.assertEqual(saved["overall_style"], wizard.style.toPlainText())
            self.assertEqual(saved["music_video"]["title_image_path"], "images/title.png")
            self.assertEqual(saved["music_video"]["lyrics_text"], expected_lyrics)
            self.assertEqual(window.lyrics_edit.toPlainText(), expected_lyrics)
            self.assertEqual(window.quote_configuration()[1:], ("720p", "9:16"))
            self.assertEqual([scene.duration_seconds for scene in window.scenes], [5, 2])

            def choose_open():
                modal = QApplication.activeModalWidget()
                next(button for button in modal.buttons() if button.text() == "Open Project…").click()

            QTimer.singleShot(0, choose_open)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")):
                reopened.startup_project()
            reopened.models_loaded(models, "Catalog loaded")
            self.assertEqual(reopened.quote_configuration()[1:], ("720p", "9:16"))
            self.assertEqual(reopened.title_caption_edit.toPlainText(), "Portrait Video\nSecond line")
            self.assertEqual(saved["music_video"]["title_caption"], "Portrait Video\nSecond line")
            self.assertEqual(reopened.lyrics_edit.toPlainText(), expected_lyrics)
            self.assertFalse(reopened.remove_audio_checkbox.isChecked())
            self.assertTrue(reopened.uses_image_model())

            plain_file = root / "plain.txt"
            plain_lyrics = "[Verse]\n*A literal asterisk*\\\nAnother line\n"
            plain_file.write_text(plain_lyrics, encoding="utf-8")
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(plain_file), "")):
                reopened.import_lyrics()
            self.assertEqual(reopened.lyrics_edit.toPlainText(), plain_lyrics)
            reopened.close()
            window.close()

    def test_startup_opens_supplied_project_file(self):
        """Open a supplied project path directly without the startup or file chooser dialogs."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = self.project["ProjectPaths"](root / "Direct Open").create()
            file = paths.root / "Direct-Open.venice-video-project.json"
            file.write_text(json.dumps({
                "version": 2, "project_name": "Direct Open", "output_directory": str(paths.root),
                "overall_style": "Saved style", "scenes": [{"number": 1, "duration_seconds": 10, "prompt": "A scene"}],
                "music_video": {"title_source": "none"},
            }), encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
            window.api_key = ""
            with patch.object(QFileDialog, "getOpenFileName") as chooser, patch.object(
                QMessageBox, "exec", side_effect=AssertionError("Unexpected startup dialog"),
            ):
                window.startup_project(file)
            chooser.assert_not_called()
            self.assertEqual(window.current_project_file, file)
            self.assertEqual(window.project_name_edit.text(), "Direct Open")
            self.assertEqual(window.scenes[0].prompt, "A scene")
            window.close()

    def test_soundtrack_play_button_uses_current_file_and_stops(self):
        """Play the selected WAV or MP3 and reset the button when playback stops."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {"QSettings": lambda *_: settings, "load_characters": list}):
                window = window_class()
            window.api_key = ""
            button = window.soundtrack_play_button
            player = window.soundtrack_player
            states = self.project["QMediaPlayer"].PlaybackState
            self.assertFalse(button.isEnabled())
            self.assertFalse(button.icon().isNull())
            with patch.object(player, "setSource") as set_source, patch.object(player, "play") as play, patch.object(
                player, "stop",
            ) as stop, patch.object(window.preview_player, "stop") as stop_preview:
                for extension in ("wav", "mp3"):
                    soundtrack = root / f"song.{extension}"
                    soundtrack.touch()
                    window.audio_edit.setText(str(soundtrack))
                    self.assertTrue(button.isEnabled())
                    with patch.object(player, "playbackState", return_value=states.StoppedState):
                        button.click()
                    self.assertEqual(set_source.call_args.args[0].toLocalFile(), str(soundtrack))
                    play.assert_called_once()
                    stop_preview.assert_called_once()
                    player.playbackStateChanged.emit(states.PlayingState)
                    self.assertEqual(button.toolTip(), "Stop soundtrack")
                    stop.reset_mock()
                    with patch.object(player, "playbackState", return_value=states.PlayingState):
                        button.click()
                    stop.assert_called_once()
                    player.playbackStateChanged.emit(states.StoppedState)
                    self.assertEqual(button.toolTip(), "Play soundtrack")
                    play.reset_mock()
                    stop_preview.reset_mock()
                window.audio_edit.clear()
                self.assertFalse(button.isEnabled())
                self.assertTrue(set_source.call_args.args[0].isEmpty())
            window.close()

    def test_generated_title_uses_overall_style_and_its_own_model(self):
        """Save and reopen a generated title with a prompt and independent renderer."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            overrides = {"QSettings": lambda *_: settings, "load_characters": list}
            with patch.dict(window_class.__init__.__globals__, overrides):
                window = window_class()
                reopened = window_class()
            window.api_key = reopened.api_key = ""
            model = self.project["video"].VideoModelOption
            scenes = model("scene-model", "Scene model", durations=("10s",))
            title = model("title-model", "Title model", durations=("4s", "12s"),
                          resolutions=("720p",), aspect_ratios=("16:9",))
            models = [(scenes, "reference"), (title, "text")]
            window.models_loaded(models, "Catalog loaded")
            wizard = self.project["NewProjectWizard"](window, str(root), scenes, window.create_wizard_project)
            wizard.set_models(models)
            wizard.name.setText("Video Title")
            wizard.show()
            self.app.processEvents()
            wizard.next()
            self.assertEqual(wizard.style.placeholderText(), "Enter a short description of video to generate.")
            prompt = "A slow push through a foggy grove at dawn."
            wizard.style.setPlainText(prompt)
            wizard.next()
            self.assertIs(wizard.currentPage(), wizard.renderer_page)
            wizard.next()
            wizard.title_enabled.setChecked(True)
            wizard.title_source.setCurrentIndex(1)
            self.assertFalse(wizard.media.isRowVisible(wizard.title))
            self.assertTrue(wizard.media.isRowVisible(wizard.title_video))
            self.assertEqual(wizard.title_prompt.toPlainText(), prompt)
            self.assertEqual(wizard.title_video.model.count(), 1)
            wizard.title_video.duration.setCurrentIndex(wizard.title_video.duration.findData(12))
            wizard.title_caption.setPlainText(r"Dawn\nA new day")
            wizard.button(wizard.WizardButton.FinishButton).click()
            self.assertEqual(wizard.result(), QDialog.Accepted)

            project_file = window.current_project_file
            saved = json.loads(project_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["overall_style"], prompt)
            self.assertEqual(saved["video_model"], "scene-model")
            self.assertEqual(saved["music_video"]["title_video_model"], "title-model")
            self.assertEqual(saved["music_video"]["title_duration_seconds"], 12)
            self.assertEqual(saved["music_video"]["title_caption"], "Dawn\nA new day")
            self.assertEqual(saved["music_video"]["title_image_path"], "")
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")), patch.object(
                reopened, "ensure_api_key", return_value=False,
            ):
                reopened.load_project_dialog()
            self.assertEqual(reopened.title_card_seconds(), 12)
            reopened.models_loaded(models, "Catalog loaded")
            self.assertEqual(reopened.title_video_request(), {
                "model": "title-model", "duration": "12s", "prompt": prompt,
                "resolution": "720p", "aspect_ratio": "16:9",
            })
            reopened.close()
            window.close()

    def test_blank_enabled_title_uses_generated_still_and_its_duration(self):
        """Persist a blank enabled title as a generated still and reuse its cached PNG."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
            window.api_key = ""
            model = self.project["video"].VideoModelOption("scene-model", "Scene model", durations=("10s",))
            wizard = self.project["NewProjectWizard"](window, str(root), model, window.create_wizard_project)
            wizard.set_models([(model, "text")])
            wizard.name.setText("Still Title")
            wizard.show()
            self.app.processEvents()
            wizard.next()
            prompt = "Soft afternoon light on a quiet garden."
            wizard.style.setPlainText(prompt)
            wizard.next()
            wizard.next()
            wizard.title_enabled.setChecked(True)
            wizard.title_duration.setValue(6)
            self.assertTrue(wizard.media.isRowVisible(wizard.title_prompt))
            self.assertEqual(wizard.title_prompt.toPlainText(), prompt)
            wizard.button(wizard.WizardButton.FinishButton).click()
            self.assertEqual(wizard.result(), QDialog.Accepted)

            saved = json.loads(window.current_project_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["music_video"]["title_source"], "generate_image")
            self.assertEqual(saved["music_video"]["title_image_path"], "")
            self.assertEqual(window.title_card_seconds(), 6)
            paths = window.project_paths()
            request = window.title_still_request(paths, "Still-Title")
            cache_path, payload = request
            self.assertEqual(payload["prompt"], prompt)
            self.assertEqual(payload["model"], "venice-sd35")

            card = QImage(32, 32, QImage.Format_RGB32)
            card.fill(0xFF000000)
            png = root / "response.png"
            self.assertTrue(card.save(str(png)))
            response = {"images": [base64.b64encode(png.read_bytes()).decode("ascii")]}
            worker = self.project["ProjectGenerationWorker"](
                "unused", window.scenes, [], prompt, paths, "Still-Title", "", True, model, "text", None, None,
                title_duration=6, title_still_request=request,
            )
            with patch.object(worker, "post_json", return_value=response) as post:
                self.assertEqual(worker.title_card_media(), cache_path)
                self.assertEqual(worker.title_card_media(), cache_path)
            post.assert_called_once_with(self.project["IMAGE_GENERATE_URL"], payload)
            self.assertTrue(cache_path.is_file())
            worker.session.close()

            # Older projects saved the still-image choice even when the title was off.
            saved["music_video"]["title_source"] = "image"
            window._apply_project(window.current_project_file, saved, window.scenes)
            self.assertEqual(window.title_card_seconds(), 0)
            self.assertIsNone(window.title_still_request(paths, "Still-Title"))
            window.close()

    def test_model_refresh_discovers_title_image_options(self):
        """The regular model refresh discovers image options along with scene video models."""
        image_response = Mock()
        image_response.json.return_value = {"data": [{
            "id": "title-model", "type": "image", "model_spec": {"name": "Title model",
                "constraints": {"aspectRatios": ["16:9"]}},
        }]}
        video_response = Mock(ok=True)
        video_response.json.return_value = {"data": [{
            "id": "scene-text-to-video", "model_spec": {"name": "Scene model", "constraints": {
                "model_type": "text-to-video", "durations": ["10s"],
            }},
        }]}
        worker = self.project["ProjectModelsWorker"]("unused")
        image_models, video_models = [], []
        worker.image_models_ready.connect(image_models.extend)
        worker.finished.connect(lambda models, _message: video_models.extend(models))
        with patch.object(self.project["requests"], "get", side_effect=[image_response, video_response]) as get:
            worker.run()
        self.assertEqual([call.kwargs["params"]["type"] for call in get.call_args_list], ["image", "video"])
        self.assertEqual([model.model_id for model in image_models], ["title-model"])
        self.assertEqual([(model.model_id, kind) for model, kind in video_models], [("scene-text-to-video", "text")])

    def test_generated_still_uses_selected_image_model_and_cache(self):
        """The wizard, reopened project, generation payload and estimate use the selected still model."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {"QSettings": lambda *_: settings, "load_characters": list}):
                window = window_class()
                reopened = window_class()
            window.api_key = reopened.api_key = ""
            scene_model = self.project["video"].VideoModelOption(
                "scene-model", "Scene model", durations=("10s",), resolutions=("720p",), aspect_ratios=("16:9",),
            )
            image_models = [
                TextImageModel("venice-sd35", "Venice SD3.5"),
                TextImageModel("title-model", "Title model", {"aspectRatios": ["16:9", "9:16"],
                               "resolutions": ["1K", "2K"], "defaultResolution": "2K"},
                               {"resolutions": {"2K": {"usd": 0.25}}}),
            ]
            video_models = [(scene_model, "text")]
            window.models_loaded(video_models, "Test video models")
            window.image_models_loaded(image_models)
            wizard = self.project["NewProjectWizard"](window, str(root), scene_model, window.create_wizard_project)
            wizard.set_models(video_models)
            wizard.set_image_models(image_models)
            wizard.name.setText("Model Title")
            wizard.show()
            self.app.processEvents()
            wizard.next()
            wizard.style.setPlainText("A painted mountain at dawn.")
            wizard.next()
            wizard.next()
            wizard.title_enabled.setChecked(True)
            self.assertTrue(wizard.media.isRowVisible(wizard.title_image_model))
            wizard.title_image_model.setCurrentIndex(1)
            wizard.button(wizard.WizardButton.FinishButton).click()
            self.assertEqual(wizard.result(), QDialog.Accepted)
            saved = json.loads(window.current_project_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["music_video"]["title_image_model"], "title-model")
            self.assertTrue(window.render_form.isRowVisible(window.title_image_model))
            cache_path, payload = window.title_still_request(window.project_paths(), "Model-Title")
            self.assertEqual(payload["model"], "title-model")
            self.assertEqual(payload["resolution"], "2K")
            self.assertEqual(payload["aspect_ratio"], "16:9")
            self.assertNotIn("width", payload)

            price_session = Mock()
            price_session.get.return_value.json.return_value = {"data": [{
                "id": "title-model", "model_spec": {"pricing": image_models[1].pricing},
            }]}
            cost = self.project["ProjectCostWorker"]("unused", None)
            self.assertEqual(cost.estimate_images(price_session, [("title image", payload)]), (0.25, []))

            card = QImage(32, 32, QImage.Format_RGB32)
            card.fill(0xFF000000)
            png = root / "response.png"
            self.assertTrue(card.save(str(png)))
            asset = self.project["TitleAsset"](cache_path, 5, payload)
            worker = self.project["ProjectTitleWorker"]("unused", asset)
            with patch.object(worker, "post_json", return_value={"images": [base64.b64encode(png.read_bytes()).decode("ascii")]}) as post:
                self.assertEqual(worker.render_title_asset(asset), cache_path)
                self.assertEqual(worker.render_title_asset(asset), cache_path)
            post.assert_called_once_with(self.project["IMAGE_GENERATE_URL"], payload)
            worker.session.close()

            # Restore the saved ID before catalog discovery and hydrate it on refresh.
            reopened.models_loaded(video_models, "Test video models")
            reopened._apply_project(window.current_project_file, saved, window.scenes)
            self.assertEqual(reopened.title_image_model.selection(), ("title-model", None))
            reopened.image_models_loaded(image_models)
            self.assertEqual(reopened.title_still_request(reopened.project_paths(), "Model-Title"), (cache_path, payload))
            reopened.rendered_title_edit.setText(str(cache_path))
            reopened.title_image_model.setCurrentIndex(0)
            self.assertEqual(reopened.rendered_title_edit.text(), "")
            other_path, other_payload = reopened.title_still_request(reopened.project_paths(), "Model-Title")
            self.assertNotEqual(other_path, cache_path)
            self.assertEqual(other_payload["model"], "venice-sd35")
            self.assertEqual(reopened.project_payload()["music_video"]["title_image_model"], "venice-sd35")
            reopened.close()
            window.close()

    def test_prepare_title_on_open_and_from_render(self):
        """Prepare an enabled title on open and preview a new image generated from Render."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            project_file = root / "title.json"
            data = {
                "version": 2, "project_name": "Preview Test", "output_directory": str(root),
                "overall_style": "A watercolor landscape", "scenes": [{"duration_seconds": 5}],
                "music_video": {"title_source": "generate_image", "title_duration_seconds": 5},
            }
            project_file.write_text(json.dumps(data), encoding="utf-8")
            response_path = root / "mock.png"
            card = QImage(16, 16, QImage.Format_RGB32)
            card.fill(0xFF808080)
            self.assertTrue(card.save(str(response_path)))
            response = {"images": [base64.b64encode(response_path.read_bytes()).decode("ascii")]}
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
            window.api_key = "unused"
            window.models_loaded([(self.project["video"].VideoModelOption(
                "test-model", "Test", durations=("5s",),
            ), "text")], "Test models")

            finished = QEventLoop()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")), patch.object(
                self.project["ProjectTitleWorker"], "post_json", return_value=response,
            ) as post, patch.object(window, "refresh_balance"), patch.object(
                self.project["OrganizeProjectDialog"], "exec", return_value=QDialog.Rejected,
            ):
                window.load_project_dialog()
                self.assertIsNotNone(window.title_thread)
                window.title_thread.finished.connect(finished.quit)
                QTimer.singleShot(3000, finished.quit)
                finished.exec()
                self.assertIsNone(window.title_thread)
                title = Path(window.rendered_title_edit.text())
                self.assertEqual(title.parent, root / "images")
                self.assertTrue(title.is_file())
                self.assertFalse(window.still_title_preview.source.isNull())
                saved = json.loads(project_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["music_video"]["title_image_path"], f"images/{title.name}")
                self.assertEqual(saved["music_video"]["title_source"], "generate_image")
                with patch.object(QDesktopServices, "openUrl", return_value=True) as open_url:
                    window.preview_title_button.click()
                self.assertEqual(open_url.call_args.args[0].toLocalFile(), str(title))

                window.load_project_dialog()
                self.assertIsNone(window.title_thread)
                self.assertEqual(window.rendered_title_edit.text(), str(title))
                post.assert_called_once()
                self.assertEqual(post.call_args.args[1]["prompt"], data["overall_style"])

                window.title_source_combo.setCurrentIndex(window.title_source_combo.findData("none"))
                window.title_source_combo.setCurrentIndex(window.title_source_combo.findData("generate_image"))
                window.style_edit.setPlainText("A watercolor harbor")
                window.tabs.setCurrentWidget(window.render_tab)
                self.assertTrue(window.render_form.isRowVisible(window.generate_title_image_button))
                self.assertFalse(window.preview_title_button.isEnabled())
                self.assertTrue(window.still_title_preview.source.isNull())
                self.assertIsNone(window.title_thread)
                window.generate_title_image_button.click()
                self.assertIsNotNone(window.title_thread)
                window.title_thread.finished.connect(finished.quit)
                QTimer.singleShot(3000, finished.quit)
                finished.exec()

                self.assertIsNone(window.title_thread)
                new_title = Path(window.rendered_title_edit.text())
                self.assertNotEqual(new_title, title)
                self.assertTrue(new_title.is_file())
                self.assertFalse(window.still_title_preview.source.isNull())
                self.assertEqual(post.call_count, 2)
                self.assertEqual(post.call_args.args[1]["prompt"], "A watercolor harbor")
                with patch.object(QDesktopServices, "openUrl", return_value=True) as open_url:
                    window.preview_title_button.click()
                self.assertEqual(open_url.call_args.args[0].toLocalFile(), str(new_title))
            window.close()

    def test_render_displays_selected_still_title_image(self):
        """Preview imported still titles and clear the preview for missing files and videos."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
            window.api_key = ""
            image = QImage(640, 360, QImage.Format_RGB32)
            image.fill(0xFF4080AF)
            title = root / "title.png"
            self.assertTrue(image.save(str(title)))
            window._apply_project(root / "Title.json", {
                "project_name": "Title", "output_directory": str(root), "music_video": {
                    "title_source": "image", "title_image_path": "title.png",
                },
            }, [self.project["Scene"](1, 5)])
            window.tabs.setCurrentWidget(window.render_tab)
            window.show()
            self.app.processEvents()
            self.assertTrue(window.still_title_panel.isVisible())
            self.assertEqual(window.still_title_preview.source.size(), image.size())
            preview = window.still_title_preview.pixmap()
            self.assertAlmostEqual(preview.width() / preview.height(), 640 / 360, delta=0.02)
            self.assertEqual(window.title_alignment_combo.currentData(), 2)
            if shutil.which("ffmpeg"):
                window.title_caption_edit.setPlainText("First line\nSecond line")
                window.title_alignment_combo.setCurrentIndex(window.title_alignment_combo.findData(8))
                for _ in range(120):
                    if not window.still_title_preview.captioned.isNull():
                        break
                    QTest.qWait(25)
                self.assertFalse(window.still_title_preview.captioned.isNull(), window.title_preview_status.text())
                self.assertEqual(window.project_payload()["music_video"]["title_caption_alignment"], 8)
                saved = window.project_payload()
                window._apply_project(root / "Title.json", saved, window.scenes)
                self.assertEqual(window.title_alignment_combo.currentData(), 8)
                self.assertEqual(window.title_caption_edit.toPlainText(), "First line\nSecond line")
                window.title_alignment_combo.setCurrentIndex(window.title_alignment_combo.findData(5))
                for _ in range(120):
                    if not window.still_title_preview.captioned.isNull():
                        break
                    QTest.qWait(25)
                self.assertFalse(window.still_title_preview.captioned.isNull(), window.title_preview_status.text())
                window.title_caption_edit.clear()
                self.assertTrue(window.still_title_preview.captioned.isNull())

            window.title_image_edit.setText(str(root / "missing.png"))
            self.assertTrue(window.still_title_preview.source.isNull())
            self.assertIn("could not be loaded", window.still_title_preview.text())
            window.title_source_combo.setCurrentIndex(window.title_source_combo.findData("generate"))
            self.assertTrue(window.still_title_panel.isHidden())
            window.title_source_combo.setCurrentIndex(window.title_source_combo.findData("none"))
            self.assertTrue(window.still_title_panel.isHidden())
            window.close()

    def test_tabs_can_be_opened_during_vocal_extraction(self):
        """Keep the tab bar usable until the vocal worker finishes."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            overrides = {"QSettings": lambda *_: settings, "load_characters": list}
            with patch.dict(window_class.__init__.__globals__, overrides):
                window = window_class()
            window.project_name_edit.setText("Vocal Test")
            window.output_dir_edit.setText(str(root / "project"))
            audio = root / "song.wav"
            audio.touch()
            window.audio_edit.setText(str(audio))
            window.show()
            self.app.processEvents()

            release_extraction = threading.Event()

            def extract_vocals(_audio, temporary, *_args):
                release_extraction.wait(timeout=2)
                output = temporary / "test-vocals.wav"
                output.touch()
                return output

            worker = self.project["MusicPreparationWorker"]
            finished = QEventLoop()
            with patch.dict(worker.run.__globals__, {"extract_vocals": extract_vocals}):
                window.start_music_preparation("vocals")
                window.music_thread.finished.connect(finished.quit)
                try:
                    self.assertIs(window.tabs.currentWidget(), window.status_tab)
                    self.assertTrue(window.cancel_button.isEnabled())
                    tab_bar = window.tabs.tabBar()
                    for index in range(window.tabs.count()):
                        QTest.mouseClick(tab_bar, Qt.LeftButton, pos=tab_bar.tabRect(index).center())
                        self.assertEqual(window.tabs.currentIndex(), index)
                    self.assertFalse(window.audio_edit.isEnabled())
                finally:
                    release_extraction.set()
                    QTimer.singleShot(3000, finished.quit)
                    finished.exec()

            self.assertIsNone(window.music_thread)
            self.assertTrue(window.audio_edit.isEnabled())
            self.assertTrue(window.vocal_edit.text().endswith("song-vocals.wav"))
            window.close()

    def test_open_vocal_stem_in_audacity(self):
        """Pass the existing stem to Audacity as a single file argument."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            overrides = {"QSettings": lambda *_: settings, "load_characters": list}
            with patch.dict(window_class.__init__.__globals__, overrides):
                window = window_class()
            self.assertFalse(window.open_vocal_button.isEnabled())
            path = root / "song vocals.wav"
            path.touch()
            window.vocal_edit.setText(str(path))
            self.assertTrue(window.open_vocal_button.isEnabled())
            with patch.dict(window.open_vocals_in_audacity.__globals__, {
                "audacity_command": lambda: ["/usr/bin/audacity"],
            }), patch.object(QProcess, "startDetached", return_value=(True, 42)) as launch:
                window.open_vocal_button.click()
            launch.assert_called_once_with("/usr/bin/audacity", [str(path)])

            with patch.dict(window.open_vocals_in_audacity.__globals__, {
                "audacity_command": list,
            }), patch.object(QMessageBox, "information") as notice, patch.object(QProcess, "startDetached") as launch:
                window.open_vocal_button.click()
            notice.assert_called_once()
            launch.assert_not_called()
            window.close()

    def test_generated_srt_is_saved_and_reopens_without_saving_project_edits(self):
        """Save the SRT immediately and persist only its path in the project JSON."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            audio = root / "audio"
            audio.mkdir()
            (audio / "song.wav").touch()
            (audio / "vocals.wav").touch()
            project_file = root / "Subtitles.venice-video-project.json"
            original = {
                "version": 2, "project_name": "Subtitles", "output_directory": str(root),
                "audio_path": "audio/song.wav", "overall_style": "Saved style",
                "scenes": [{"duration_seconds": 5}],
                "music_video": {"lyrics_text": "Hello world", "vocals_path": "audio/vocals.wav"},
            }
            project_file.write_text(json.dumps(original), encoding="utf-8")
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
                reopened = window_class()
            window.api_key = reopened.api_key = ""

            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")), patch.object(
                self.project["OrganizeProjectDialog"], "exec", return_value=QDialog.Rejected,
            ):
                window.load_project_dialog()
            window.style_edit.setPlainText("Unsaved style")
            worker = self.project["MusicPreparationWorker"]
            words = [TimedWord(1.25, 1.5, "Hello"), TimedWord(1.5, 2, "world")]
            finished = QEventLoop()
            with patch.dict(worker.run.__globals__, {"transcribe_words": lambda *_: words}):
                window.start_music_preparation("subtitles")
                window.music_thread.finished.connect(finished.quit)
                QTimer.singleShot(3000, finished.quit)
                finished.exec()

            self.assertIsNone(window.music_thread)
            out = root / "metadata/Subtitles.srt"
            subtitles = out.read_text(encoding="utf-8")
            self.assertIn("00:00:01,250 --> 00:00:02,000", subtitles)
            self.assertEqual(window.srt_edit.toPlainText(), subtitles)
            original["music_video"]["srt_path"] = "metadata/Subtitles.srt"
            self.assertEqual(json.loads(project_file.read_text(encoding="utf-8")), original)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")):
                reopened.load_project_dialog()
            self.assertEqual(reopened.srt_edit.toPlainText(), subtitles)
            reopened.close()
            window.close()

    def test_open_offers_organization_with_editable_destinations(self):
        """Review default choices, skip a file, and organize it later without losing edits."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project_file = root / "Demo.venice-video-project.json"
            soundtrack = root / "song.wav"
            lyrics = root / "lyrics.txt"
            subtitles = root / "Demo.srt"
            notes = root / "notes.md"
            soundtrack.touch()
            lyrics.write_text("Hello", encoding="utf-8")
            subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
            notes.write_text("Notes", encoding="utf-8")
            project_file.write_text(json.dumps({
                "version": 2, "project_name": "Demo", "output_directory": str(root), "scenes": [{}],
                "audio_path": "song.wav", "music_video": {"lyrics_text": "Hello", "lyrics_path": "lyrics.txt",
                                                          "srt_path": "Demo.srt"},
            }), encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {"QSettings": lambda *_: settings, "load_characters": list}):
                window = window_class()
            window.api_key = ""

            def review(dialog):
                self.assertEqual(dialog.destinations[soundtrack].currentText(), "audio/")
                self.assertEqual(dialog.destinations[lyrics].currentText(), "metadata/")
                self.assertEqual(dialog.destinations[subtitles].currentText(), "metadata/")
                dialog.destinations[soundtrack].setCurrentIndex(dialog.destinations[soundtrack].findText("metadata/"))
                dialog.destinations[subtitles].setCurrentIndex(0)
                dialog.destinations[notes].setCurrentIndex(0)
                return QDialog.Accepted

            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")), patch.object(
                self.project["OrganizeProjectDialog"], "exec", return_value=QDialog.Rejected,
            ):
                window.load_project_dialog()
            self.assertTrue(soundtrack.exists())
            self.assertEqual(window.audio_edit.text(), str(soundtrack))
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_file), "")), patch.object(
                self.project["OrganizeProjectDialog"], "exec", review,
            ):
                window.load_project_dialog()
            self.assertEqual(window.audio_edit.text(), str(root / "metadata/song.wav"))
            self.assertEqual(window.lyrics_path, str(root / "metadata/lyrics.txt"))

            def review_remaining(dialog):
                self.assertEqual(dialog.destinations[subtitles].currentText(), "metadata/")
                dialog.destinations[notes].setCurrentIndex(0)
                dialog.destinations[root / "metadata/song.wav"].setCurrentIndex(0)
                return QDialog.Accepted

            window.style_edit.setPlainText("Unsaved style")
            with patch.object(self.project["OrganizeProjectDialog"], "exec", review_remaining):
                window.organize_action.trigger()
            self.assertEqual(window.style_edit.toPlainText(), "Unsaved style")
            self.assertEqual(window.audio_edit.text(), str(root / "metadata/song.wav"))
            self.assertEqual(window.srt_path_edit.text(), str(root / "metadata/Demo.srt"))
            self.assertEqual(window.project_payload()["music_video"]["lyrics_path"], "metadata/lyrics.txt")
            self.assertTrue(notes.is_file())
            self.assertFalse(soundtrack.exists())
            self.assertEqual(json.loads(project_file.read_text())["audio_path"], "metadata/song.wav")
            window.save_project_dialog()
            self.assertEqual(json.loads(project_file.read_text())["audio_path"], "metadata/song.wav")
            self.assertTrue((root / "tmp").is_dir())
            window.close()

    def test_status_bar_refreshes_balance_and_quotes_after_scene_changes(self):
        """Quote equal-length clips once, price the title still, and refresh after a duration edit."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            window_class = self.project["ProjectWindow"]
            with patch.dict(window_class.__init__.__globals__, {
                "QSettings": lambda *_: settings, "load_characters": list,
            }):
                window = window_class()
            option = self.project["video"].VideoModelOption("scene-model", "Scene model", durations=("5s", "10s"))
            window.models_loaded([(option, "text")], "Models loaded")
            window._apply_project(root / "Status.json", {
                "project_name": "Status Test", "output_directory": str(root), "video_model": option.model_id,
                "overall_style": "A landscape", "music_video": {"title_source": "generate_image"},
            }, [self.project["Scene"](1, 5), self.project["Scene"](2, 5)])
            window.api_key = "mock-key"
            window.estimate_timer.setInterval(10)
            balance_response = Mock()
            balance_response.json.return_value = {"data": {"balances": {"USD": 12.5, "DIEM": 3, "BUNDLED_CREDITS": 2}}}
            session = Mock()
            session.get.return_value.json.return_value = {"data": [{
                "id": self.project["PROJECT_IMAGE_MODEL"], "model_spec": {"pricing": {"generation": {"USD": 0.05}}},
            }]}

            def quote(_url, *, json, timeout):
                response = Mock(ok=True)
                response.json.return_value = {"quote": int(json["duration"][:-1]) * 0.1}
                return response

            session.post.side_effect = quote

            def wait_for_status(condition):
                loop = QEventLoop()
                timer = QTimer()
                timer.timeout.connect(lambda: loop.quit() if condition() else None)
                timer.start(10)
                QTimer.singleShot(3000, loop.quit)
                loop.exec()
                timer.stop()
                self.assertTrue(condition(), window.estimate_label.toolTip())

            with patch.object(self.project["requests"], "get", return_value=balance_response) as get_balance, patch.object(
                self.project["requests"], "Session", return_value=session,
            ):
                window.refresh_balance()
                window.schedule_estimate_refresh()
                wait_for_status(lambda: window.balance_thread is None and "$1.0500" in window.estimate_label.text())
                self.assertIn("$12.50 USD", window.balance_label.text())
                self.assertIn("3.0000 DIEM", window.balance_label.text())
                self.assertIn("2.0000 bundled credits", window.balance_label.text())
                get_balance.assert_called_once()
                self.assertEqual(session.post.call_count, 1)
                self.assertTrue(window.generate_button.isEnabled())

                window.duration_combo.setCurrentIndex(window.duration_combo.findData(10))
                self.assertIn("updating", window.estimate_label.text())
                wait_for_status(lambda: window.cost_thread is None and "$1.5500" in window.estimate_label.text())
                self.assertEqual([call.kwargs["json"]["duration"] for call in session.post.call_args_list],
                                 ["5s", "10s", "5s"])

                started, release = threading.Event(), threading.Event()

                def delayed_quote(url, **kwargs):
                    started.set()
                    release.wait(timeout=2)
                    return quote(url, **kwargs)

                session.post.side_effect = delayed_quote
                window.duration_combo.setCurrentIndex(window.duration_combo.findData(5))
                try:
                    wait_for_status(started.is_set)
                    self.assertTrue(window.generate_button.isEnabled())
                    window.duration_combo.setCurrentIndex(window.duration_combo.findData(10))
                finally:
                    release.set()
                wait_for_status(lambda: window.cost_thread is None and "$1.5500" in window.estimate_label.text())
                self.assertEqual([call.kwargs["json"]["duration"] for call in session.post.call_args_list],
                                 ["5s", "10s", "5s", "5s", "10s", "5s"])
            window.close()
