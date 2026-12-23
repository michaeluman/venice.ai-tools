"""Offline production regression tests for take selection, publication and relocation."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from modules.audio_post_processing import AudioProject
from modules.production_project import ProductionProject, import_editor_media, owned_path, read_suno_takes
from modules.production_project_gui import ProductionWindow
from modules.suno_music_project import MusicProject
from modules.video_editor import Clip, VideoEditorProject, render_project
from modules.video_editor_gui import VideoEditorWindow


def make_song(parent):
    """Create a local Suno project with one downloaded take and a distinct current draft."""
    project = MusicProject.create(parent, "Northern Lights")
    audio = project.paths.audio / "take.wav"
    samples = (5000 * np.sin(2 * np.pi * 440 * np.arange(44100) / 44100)).astype("<i2")
    with wave.open(str(audio), "wb") as output:
        output.setparams((1, 2, 44100, len(samples), "NONE", "not compressed"))
        output.writeframes(samples.tobytes())
    project.data["draft"].update(mode="custom", lyrics="An unrelated draft")
    project.data["generations"] = [
        {"number": 1, "request": {"lyrics": "[Verse]\nUnder northern lights"},
         "clips": [{"id": "fixture-clip", "title": "Northern Lights",
                    "outputs": {"wav": {"path": "audio/take.wav"}}},
                   {"id": "not-downloaded", "outputs": {"wav": {"status": "requires_credit"}}}]},
    ]
    project.save()
    return project


class ProductionProjectTests(unittest.TestCase):
    """Verify the production handoff with native formats and no remote requests."""

    def test_suno_import_is_read_only_and_uses_generation_lyrics(self):
        """Read matching lyrics from the generation export and fall back to its original request."""
        with tempfile.TemporaryDirectory() as directory:
            song = make_song(directory)
            record = song.data["generations"][0]
            lyric_file = song.file.parent / record["lyrics_path"]
            lyric_file.write_text("Corrected generation lyrics\n", encoding="utf-8")
            before = song.file.read_bytes()
            take, = read_suno_takes(song.file)
            self.assertEqual(take.lyrics, "Corrected generation lyrics")
            self.assertEqual(take.audio.name, "take.wav")
            self.assertEqual(song.file.read_bytes(), before)
            self.assertEqual(lyric_file.read_text(encoding="utf-8"), "Corrected generation lyrics\n")
            lyric_file.unlink()
            take, = read_suno_takes(song.file)
            self.assertEqual(take.lyrics, "Under northern lights")
            self.assertFalse(lyric_file.exists())
            self.assertEqual(song.file.read_bytes(), before)

    def test_publication_keeps_existing_production_records(self):
        """Preserve updates from a second view and clean up an unsuccessful mix."""
        with tempfile.TemporaryDirectory() as directory:
            song = make_song(directory)
            source, = read_suno_takes(song.file)
            project = ProductionProject.create(directory, "Production")
            second_view = ProductionProject.load(project.file)
            first = project.import_take(source)
            second = second_view.import_take(source)
            self.assertEqual(ProductionProject.load(project.file).takes, (first, second))
            with patch("modules.production_project.render_mix", side_effect=RuntimeError("render failed")):
                with self.assertRaisesRegex(RuntimeError, "render failed"):
                    project.publish_mix(first.id)
            self.assertEqual(ProductionProject.load(project.file).mixes, ())
            self.assertEqual(list((project.root / "media/mixes").iterdir()), [])
            with self.assertRaises(ValueError):
                owned_path(project.root, "../Northern-Lights/audio/take.wav")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_production_window_launches_the_mix_with_its_lyrics(self):
        """Pass the chosen WAV timeline and the matching read-only lyrics to NLVE."""
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            song = make_song(directory)
            production = ProductionProject.create(directory, "Production")
            take = production.import_take(read_suno_takes(song.file)[0])
            mix = production.publish_mix(take.id)
            manager = ProductionWindow(production)
            app.processEvents()
            with patch("modules.production_project_gui.QProcess.startDetached",
                       return_value=(True, 0)) as start:
                manager.audio_button.click()
                audio_args = start.call_args.args[1]
                manager.editor_button.click()
            self.assertEqual(Path(audio_args[0]).name, "venice-ai-audio-post-processing.py")
            self.assertEqual(audio_args[1:], [str(production.audio_document(take))])
            args = start.call_args.args[1]
            document = production.timeline_document(mix.id)
            lyrics = owned_path(production.root, take.lyrics)
            self.assertEqual(Path(args[0]).name, "venice-ai-nlve.py")
            self.assertEqual(args[1:], [str(document), "--production-root", str(production.root),
                                        "--lyrics", str(lyrics)])
            editor = VideoEditorWindow(document, production_root=production.root, lyrics_path=lyrics)
            self.assertEqual(editor.project_file, document)
            self.assertEqual(editor.lyrics_path, lyrics)
            self.assertEqual(editor.project.assets[0].path, str(owned_path(production.root, mix.audio)))
            self.assertIn("View Production Lyrics…", [action.text() for action in editor.findChildren(QAction)])
            editor.close()
            manager.close()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_publish_and_render_after_moving_the_whole_production(self):
        """Render a cut with its original mix, lyric cue and copied still after relocation."""
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            inputs = parent / "external sources"
            inputs.mkdir()
            song = make_song(inputs)
            source, = read_suno_takes(song.file)
            production = ProductionProject.create(parent, "Northern Lights Film")
            take = production.import_take(source)
            audio = AudioProject.load(production.audio_document(take))
            first = production.publish_mix(take.id)
            first_file = owned_path(production.root, first.audio)
            original_mix = hashlib.sha256(first_file.read_bytes()).hexdigest()

            document = production.timeline_document(first.id)
            timeline = VideoEditorProject.load(document)
            self.assertEqual(timeline.assets[0].path, str(first_file))
            timeline.width, timeline.height = 320, 180
            cover = inputs / "cover.png"
            Image.new("RGB", (320, 180), "#305079").save(cover)
            still = timeline.add_asset(import_editor_media(production.root, cover))
            still_track = next(track for track in timeline.tracks if track.kind == "still")
            timeline.put_clip(Clip(still_track.id, 0, timeline.duration, asset_id=still.id))
            subtitle = next(track for track in timeline.tracks if track.kind == "subtitle")
            timeline.put_clip(Clip(subtitle.id, 0, timeline.duration,
                                   text=production.lyrics_text(take).strip()))
            timeline.save(document)
            saved_timeline = document.read_bytes()

            audio.master_gain = -8
            audio.save()
            second = production.publish_mix(take.id)
            self.assertEqual((first.revision, second.revision), (1, 2))
            self.assertNotEqual(first_file.read_bytes(), owned_path(production.root, second.audio).read_bytes())
            self.assertEqual(document.read_bytes(), saved_timeline)
            self.assertNotEqual(production.timeline_document(second.id), document)

            shutil.rmtree(inputs)
            moved_root = production.root.rename(parent / "Moved share")
            relocated = ProductionProject.load(moved_root / production.file.name)
            self.assertEqual(relocated.lyrics_text(take), "Under northern lights\n")
            self.assertEqual(AudioProject.load(relocated.audio_document(take)).master_gain, -8)
            self.assertEqual(hashlib.sha256(owned_path(moved_root, first.audio).read_bytes()).hexdigest(),
                             original_mix)
            reopened = VideoEditorProject.load(relocated.timeline_document(first.id))
            self.assertEqual(reopened.assets[0].path, str(owned_path(moved_root, first.audio)))
            self.assertTrue(all(Path(asset.path).is_relative_to(moved_root) for asset in reopened.assets))
            self.assertTrue(any(clip.text == "Under northern lights" for clip in reopened.clips))
            mp4 = render_project(reopened, moved_root / "exports" / "finished.mp4")
            result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(mp4)],
                                    check=True, capture_output=True, text=True)
            streams = json.loads(result.stdout)["streams"]
            self.assertEqual({stream["codec_name"] for stream in streams}, {"h264", "aac"})
            self.assertGreater(float(streams[0]["duration"]), 0.9)
