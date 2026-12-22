"""Regression tests for frame-accurate editing and offline MP4 assembly."""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from modules.music_video import OperationCancelled
from modules.video_editor import Asset, Clip, VideoEditorProject, probe_asset, render_project


class VideoEditorProjectTests(unittest.TestCase):
    """Exercise source trims, synchronized edits and JSON project persistence."""

    def test_overlap_and_source_bounds_are_atomic(self):
        """Reject overlapping clips and invalid source trims without changing the timeline."""
        project = VideoEditorProject()
        video = project.add_asset(Asset("/fixture.mp4", "video", 120, video_stream=0))
        track = project.tracks[1]
        clip = Clip(track.id, 10, 50, video.id, source_in=20)
        project.put_clip(clip)
        with self.assertRaisesRegex(ValueError, "overlap"):
            project.put_clip(Clip(track.id, 30, 30, video.id))
        with self.assertRaisesRegex(ValueError, "source trim"):
            project.put_clip(replace(clip, duration=101))
        self.assertEqual(project.clips, [clip])
        project.put_clip(replace(clip, start=60))
        self.assertEqual(project.clips[0].start, 60)

    def test_ripple_cut_keeps_source_media_and_subtitles_in_sync(self):
        """Retain source offsets on both sides of a cut, including clips on disabled lanes."""
        project = VideoEditorProject()
        subtitle, video, still, audio, _ = project.tracks
        asset = project.add_asset(Asset("/fixture.mp4", "video", 300, video_stream=0))
        recording = project.add_asset(Asset("/sound.wav", "audio", 300, audio_stream=0, channels=2))
        project.tracks[3] = replace(audio, enabled=False)
        video_clip = Clip(video.id, 20, 160, asset.id, source_in=30)
        project.put_clip(video_clip)
        project.put_clip(Clip(audio.id, 0, 200, recording.id))
        project.put_clip(Clip(still.id, 60, 20, text="Removed"))
        project.put_clip(Clip(subtitle.id, 150, 40, text="After edit"))
        project.ripple_cut(60, 100)
        self.assertEqual(project.duration, 160)
        pieces = sorted((c for c in project.clips if c.track_id == video.id), key=lambda c: c.start)
        self.assertEqual([(c.start, c.duration, c.source_in) for c in pieces], [(20, 40, 30), (60, 80, 110)])
        self.assertEqual(pieces[0].id, video_clip.id)
        self.assertNotEqual(pieces[0].id, pieces[1].id)
        self.assertFalse(any(c.track_id == still.id for c in project.clips))
        self.assertEqual(next(c.start for c in project.clips if c.track_id == subtitle.id), 110)
        audio_pieces = sorted((c for c in project.clips if c.track_id == audio.id), key=lambda c: c.start)
        self.assertEqual([(c.start, c.duration, c.source_in) for c in audio_pieces], [(0, 60, 0), (60, 100, 100)])
        right = project.split(pieces[1].id, 75)
        self.assertEqual((right.start, right.source_in, right.duration), (75, 125, 65))
        project.validate()

    def test_project_roundtrip_and_srt_import(self):
        """Reopen a moved document/media folder and import subtitle cues at an offset."""
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            original = parent / "original"
            original.mkdir()
            image = original / "cover.png"
            Image.new("RGB", (8, 8), "blue").save(image)
            subtitles = original / "captions.srt"
            subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nFirst cue\n\n"
                                 "2\n00:00:01,000 --> 00:00:02,000\nNext cue\n", encoding="utf-8")
            project = VideoEditorProject()
            asset = project.add_asset(probe_asset(image))
            self.assertEqual(project.add_asset(probe_asset(image)), asset)
            project.put_clip(Clip(project.tracks[2].id, 0, 90, asset.id))
            project.import_subtitles(subtitles, project.tracks[0].id, 30)
            with self.assertRaisesRegex(ValueError, "overlap"):
                project.import_subtitles(subtitles, project.tracks[0].id, 45)
            self.assertEqual(len(project.clips), 3)
            document = original / "movie.nlve.json"
            project.save(document)
            self.assertEqual(json.loads(document.read_text())["assets"][0]["path"], "cover.png")
            self.assertEqual(VideoEditorProject.load(document), project)
            moved = parent / "moved"
            original.rename(moved)
            loaded = VideoEditorProject.load(moved / document.name)
            self.assertEqual(loaded.assets[0].path, str(moved / image.name))
            self.assertEqual(loaded.clips, project.clips)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class VideoEditorPreviewTests(unittest.TestCase):
    """Exercise silent loading and track isolation with real prepared preview media."""

    def setUp(self):
        """Create overlapping pictures, multiple audio tracks and timed captions."""
        from modules.video_editor_preview import prepare_track_preview

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        video = root / "video.mp4"
        tone = root / "tone.wav"
        still = root / "still.png"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=160x90:r=30",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1", "-threads", "1", "-c:v", "libx264", "-c:a", "aac", str(video),
        ], check=True)
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
            "-t", "1", str(tone),
        ], check=True)
        Image.new("RGB", (160, 90), "#308040").save(still)
        self.project = VideoEditorProject(width=320, height=180)
        cue, self.video, self.still, self.audio, _ = self.project.tracks
        v, i, a = [self.project.add_asset(probe_asset(path)) for path in (video, still, tone)]
        self.project.put_clip(Clip(self.video.id, 0, 30, v.id))
        self.project.put_clip(Clip(self.still.id, 0, 30, i.id))
        self.project.put_clip(Clip(self.audio.id, 0, 30, a.id))
        self.project.put_clip(Clip(cue.id, 0, 30, text="First cue"))
        self.cue = cue
        second_cue = self.project.add_track("subtitle", "Second caption")
        self.project.put_clip(Clip(second_cue.id, 0, 30, text="Second cue"))
        self.second_cue = second_cue
        self.project.tracks = [replace(t, enabled=False) if t.id == self.still.id else t
                               for t in self.project.tracks]
        self.prepared = prepare_track_preview(self.project, root / "preview")

    def test_live_picture_caption_and_audio_selection(self):
        """Prepared disabled tracks can be revealed, and picture/audio/caption solos are independent."""
        from modules.video_editor_preview import PreviewPictureReader, PreviewAudioMixer, active_track_ids

        picture = PreviewPictureReader(self.prepared)
        self.addCleanup(picture.close)
        mixer = PreviewAudioMixer(self.prepared)
        active = active_track_ids(self.project)
        baseline = np.asarray(picture.frame(self.project, 5, active))
        self.assertGreater(int(baseline[0, 0, 0]), 200)
        self.assertGreater(np.max(mixer.read(0, 1600, active)), 0.07)

        # Isolate a formerly disabled still: picture is visible, audio silent.
        still_only = active_track_ids(self.project, self.still.id)
        green = np.asarray(picture.frame(self.project, 5, still_only))
        self.assertGreater(int(green[0, 0, 1]), int(green[0, 0, 0]))
        self.assertEqual(float(np.max(np.abs(mixer.read(0, 1600, still_only)))), 0)

        # An audio-only solo shows black, and video-only includes embedded audio.
        audio_only = active_track_ids(self.project, self.audio.id)
        self.assertEqual(np.max(np.asarray(picture.frame(self.project, 5, audio_only))), 0)
        self.assertGreater(np.linalg.norm(mixer.read(0, 1600, audio_only)), 0)
        video_only = active_track_ids(self.project, self.video.id)
        self.assertGreater(np.linalg.norm(mixer.read(0, 1600, video_only)), 0)
        self.assertFalse(np.array_equal(mixer.read(0, 1600, audio_only), mixer.read(0, 1600, video_only)))

        # Each subtitle can be selected separately on a black background.
        first = np.asarray(picture.frame(self.project, 5, active_track_ids(self.project, self.cue.id)))
        second = np.asarray(picture.frame(self.project, 5, active_track_ids(self.project, self.second_cue.id)))
        self.assertGreater(np.count_nonzero(first), 0)
        self.assertFalse(np.array_equal(first, second))

        # Track changes preserve the underlying prepared media.
        self.project.tracks = [replace(t, enabled=True) if t.id == self.still.id else
                               replace(t, enabled=False) if t.id == self.video.id else t
                               for t in self.project.tracks]
        self.assertTrue(self.prepared.reusable_for(self.project))
        green = np.asarray(picture.frame(self.project, 5, active_track_ids(self.project)))
        self.assertGreater(int(green[0, 0, 1]), int(green[0, 0, 0]))

    def test_loading_is_silent_and_track_switch_preserves_playback(self):
        """Build/seek is silent; live solo does not restart the sink or change saved enable state."""
        from PySide6.QtCore import Qt
        from PySide6.QtMultimedia import QtAudio
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from modules.video_editor_gui import VideoEditorWindow
        from modules.video_editor_preview import LivePreviewPlayer

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        window = VideoEditorWindow()
        confirm = patch.object(window, "_confirm_leave", return_value=True)
        confirm.start()
        self.addCleanup(confirm.stop)
        self.addCleanup(window.close)
        window._set_project(self.project)
        with patch("modules.video_editor_preview.QAudioSink") as sink_class:
            sink = sink_class.return_value
            sink.error.return_value = QtAudio.Error.NoError
            sink.state.return_value = QtAudio.State.ActiveState
            sink.bytesFree.return_value = LivePreviewPlayer.QUEUE * LivePreviewPlayer.FRAME_BYTES
            sink.processedUSecs.return_value = 0
            sink.start.return_value.write.side_effect = len
            window.player.load(self.prepared, window.project, 0)
            window.preview_ready = True
            window._refresh()
            sink_class.assert_not_called()
            self.assertTrue(window.play_button.isEnabled())
            window._toggle_play()
            self.assertTrue(window.player.playing)
            sink.start.assert_called_once()
            # Click the still lane's Solo control while playing.
            still_index = window.project.tracks.index(window.project.track(self.still.id))
            _, solo = window.timeline._track_buttons(still_index)
            QTest.mouseClick(window.timeline, Qt.LeftButton, pos=solo.center().toPoint())
            self.assertEqual(window.solo_track, self.still.id)
            self.assertFalse(window.project.track(self.still.id).enabled)
            self.assertTrue(window.player.playing)
            self.assertIs(window.player.prepared, self.prepared)
            sink.processedUSecs.return_value = 100000
            window.player._pump()
            self.assertGreater(window.playhead, 0)
            self.assertFalse(any(sink.start.return_value.write.call_args.args[0]))
            sink.start.assert_called_once()
            # Clear solo and switch a persistent track enable while playing.
            QTest.mouseClick(window.timeline, Qt.LeftButton, pos=solo.center().toPoint())
            toggle, _ = window.timeline._track_buttons(still_index)
            QTest.mouseClick(window.timeline, Qt.LeftButton, pos=toggle.center().toPoint())
            self.assertTrue(window.project.track(self.still.id).enabled)
            self.assertTrue(window.player.playing)
            window._undo()
            self.assertFalse(window.project.track(self.still.id).enabled)
            self.assertTrue(window.player.playing)
            sink.start.assert_called_once()
            window._stop_play()
            self.assertFalse(window.player.playing)
            self.assertEqual(window.playhead, 0)
            window._write_project(window.project_file or Path(self.directory.name) / "test.nlve.json")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class VideoEditorRenderTests(unittest.TestCase):
    """Verify local fixtures through the actual final and preview render entry point."""

    def test_render_layers_effects_titles_subtitles_and_stereo_audio(self):
        """Render mixed media with source trims, visual priority, captions and timed stereo sound."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=24",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "2",
                "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(video)
            ], check=True)
            sound = root / "sound.wav"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                "aevalsrc=0.15*sin(2*PI*550*t)|0.25*sin(2*PI*880*t):s=48000",
                "-t", "2", str(sound)
            ], check=True)
            still = root / "still.png"
            Image.new("RGB", (320, 180), "#30a060").save(still)
            project = VideoEditorProject(width=320, height=180)
            v, a, i = [project.add_asset(probe_asset(path)) for path in (video, sound, still)]
            self.assertEqual((v.channels, a.channels), (1, 2))
            sub, video_track, still_track, audio, _ = project.tracks
            project.put_clip(Clip(still_track.id, 0, 60, i.id))
            project.put_clip(Clip(video_track.id, 30, 30, v.id, source_in=15, effect="Grayscale"))
            project.put_clip(Clip(still_track.id, 60, 30, text="The End", color="#234a90"))
            project.put_clip(Clip(sub.id, 5, 20, text="A test subtitle"))
            project.put_clip(Clip(audio.id, 45, 30, a.id, source_in=15))
            output = root / "render.mp4"
            render_project(project, output)
            probe = subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)
            ])
            picture, music = json.loads(probe)["streams"]
            self.assertEqual(int(picture["nb_frames"]), 90)
            self.assertAlmostEqual(float(picture["duration"]), 3.0, places=3)
            self.assertEqual(music["channels"], 2)
            self.assertAlmostEqual(float(music["duration"]), 3.0, places=3)
            frames = subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", str(output), "-an", "-f", "rawvideo",
                "-pix_fmt", "rgb24", "-threads", "1", "pipe:1"
            ])
            frames = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 180, 320, 3)
            self.assertGreater(int(frames[0, 20, 20, 1]), 120)
            self.assertLess(int(np.ptp(frames[35, 20, 20])), 6)
            self.assertGreater(int(frames[70, 20, 20, 2]), 95)
            self.assertGreater(np.count_nonzero(np.all(frames[15] > 180, axis=2)), 20)
            self.assertGreater(np.count_nonzero(np.all(frames[70] > 180, axis=2)), 20)
            samples = subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", str(output), "-vn", "-f", "f32le", "pipe:1"
            ])
            samples = np.frombuffer(samples, dtype="<f4").reshape(-1, 2)
            self.assertLess(np.max(np.abs(samples[:24000])), 0.005)
            self.assertGreater(np.max(np.abs(samples[53000:65000])), 0.03)
            self.assertGreater(np.max(np.abs(samples[100000:112000])), 0.10)
            self.assertLess(np.max(np.abs(samples[132000:140000])), 0.005)
            preview = root / "preview.mp4"
            project.width, project.height = 1280, 720
            render_project(project, preview, preview=True)
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(preview)
            ]))["streams"][0]
            self.assertEqual((info["width"], info["height"], int(info["nb_frames"])), (640, 360, 90))

    def test_cancelled_render_does_not_replace_existing_export(self):
        """Preserve an existing destination when a render is cancelled."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = VideoEditorProject(width=320, height=180)
            project.put_clip(Clip(project.tracks[2].id, 0, 30))
            output = root / "existing.mp4"
            output.write_bytes(b"previous export")
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(OperationCancelled):
                render_project(project, output, cancel)
            self.assertEqual(output.read_bytes(), b"previous export")

    def test_trim_inside_last_native_frame_with_shorter_embedded_audio(self):
        """Hold a slow source's last native frame and render silence after its audio ends."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "slow.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x90:r=1",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
                "-t", "3", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(source)
            ], check=True)
            project = VideoEditorProject(width=160, height=90)
            asset = project.add_asset(probe_asset(source))
            project.put_clip(Clip(project.tracks[1].id, 0, 1, asset.id, source_in=89))
            output = render_project(project, root / "tail.mp4")
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)
            ]))["streams"]
            self.assertEqual(int(info[0]["nb_frames"]), 1)
            self.assertEqual(info[1]["channels"], 2)
            self.assertAlmostEqual(float(info[1]["duration"]), 1 / 30, places=3)


if __name__ == "__main__":
    unittest.main()
