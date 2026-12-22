"""Regression tests for frame-accurate editing and offline MP4 assembly."""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import wave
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

    def test_audio_settings_roundtrip_and_clip_slices(self):
        """Store track and clip effects, backfill old projects, and retain outer fades on splits."""
        project = VideoEditorProject()
        source = project.add_asset(Asset("/example.wav", "audio", 120, audio_stream=0, channels=2))
        track = project.tracks[3]
        project.tracks[3] = replace(track, gain_db=-6, balance=50)
        clip = Clip(track.id, 0, 90, source.id, fade_in_frames=15, fade_out_frames=30,
                    reverb_mix=24, reverb_decay=1.8)
        project.put_clip(clip)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "movie.nlve.json"
            project.save(path)
            self.assertEqual(VideoEditorProject.load(path), project)
            legacy = json.loads(path.read_text())
            for record in legacy["tracks"]:
                record.pop("gain_db")
                record.pop("balance")
            for record in legacy["clips"]:
                for key in ("fade_in_frames", "fade_out_frames", "reverb_mix", "reverb_decay"):
                    record.pop(key)
            path.write_text(json.dumps(legacy))
            old = VideoEditorProject.load(path)
            self.assertEqual((old.tracks[3].gain_db, old.tracks[3].balance), (0, 0))
            self.assertEqual((old.clips[0].fade_in_frames, old.clips[0].fade_out_frames, old.clips[0].reverb_mix),
                             (0, 0, 0))
        for bad in (replace(clip, fade_in_frames=91), replace(clip, fade_out_frames=-1),
                    replace(clip, reverb_mix=101), replace(clip, reverb_decay=float("nan"))):
            with self.assertRaises(ValueError):
                project.put_clip(bad)
        right = project.split(clip.id, 45)
        self.assertEqual((project.clip(clip.id).fade_in_frames, project.clip(clip.id).fade_out_frames), (15, 0))
        self.assertEqual((right.fade_in_frames, right.fade_out_frames, right.reverb_mix), (0, 30, 24))
        project.ripple_cut(0, 10)
        project.validate()
        invalid = replace(project.tracks[3], balance=-101)
        project.tracks[3] = invalid
        with self.assertRaises(ValueError):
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
        def close_window():
            from PySide6.QtCore import QCoreApplication, QEvent
            with patch.object(window, "_confirm_leave", return_value=True):
                window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(window, QEvent.DeferredDelete)

        self.addCleanup(close_window)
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
            # Faders and balance change the prepared audio without restarting the sink.
            mixer = window.mixer_channels[self.audio.id]
            active_audio = frozenset((self.audio.id,))
            baseline = window.player.mixer.read(0, 1600, active_audio)
            mixer.gain_slider.setValue(-60)
            mixer.balance_spin.setValue(100)
            adjusted = window.player.mixer.read(0, 1600, active_audio)
            self.assertEqual(window.project.track(self.audio.id).gain_db, -6)
            self.assertEqual(window.project.track(self.audio.id).balance, 100)
            np.testing.assert_allclose(adjusted[:, 0], 0)
            np.testing.assert_allclose(adjusted[:, 1], baseline[:, 1] * 10 ** (-6 / 20), atol=1e-7)
            self.assertIs(window.player.prepared, self.prepared)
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
class VideoEditorMixerEffectsTests(unittest.TestCase):
    """Verify clip audio processing with local WAVs and the real preview/export pipeline."""

    def setUp(self):
        """Create a temporary one-second audio source and timeline."""
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.rate = 48000
        self.source = self.root / "tone.wav"
        times = np.arange(self.rate) / self.rate
        tone = np.column_stack((np.sin(2 * np.pi * 440 * times), np.sin(2 * np.pi * 880 * times)))
        self._write_wav(self.source, (tone * 3000).astype("<i2"))
        self.project = VideoEditorProject(width=160, height=90)
        self.track = self.project.tracks[3]
        self.asset = self.project.add_asset(probe_asset(self.source))

    def _write_wav(self, path, samples):
        with wave.open(str(path), "wb") as out:
            out.setparams((samples.shape[1], 2, self.rate, len(samples), "NONE", "not compressed"))
            out.writeframes(samples.tobytes())

    def _pcm(self, path):
        return np.frombuffer(subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", str(path), "-vn", "-f", "f32le", "pipe:1",
        ]), dtype="<f4").reshape(-1, 2)

    def test_fades_and_stereo_faders_match_preview_and_export(self):
        """Confirm fades are sample-aligned and mixer gain/balance apply equally in both paths."""
        from modules.video_editor_preview import prepare_track_preview, PreviewAudioMixer

        self.project.tracks[3] = replace(self.track, gain_db=-6, balance=100)
        self.project.put_clip(Clip(self.track.id, 0, 30, self.asset.id,
                                   fade_in_frames=9, fade_out_frames=9))
        prepared = prepare_track_preview(self.project, self.root / "preview")
        raw = np.fromfile(prepared.audio[self.track.id], dtype="<f4").reshape(-1, 2)
        self.assertEqual(raw.shape, (self.rate, 2))
        def rms(samples):
            return float(np.sqrt(np.mean(samples ** 2)))

        middle = rms(raw[20000:28000, 1])
        self.assertLess(rms(raw[0:2400, 1]), middle * 0.12)
        self.assertLess(rms(raw[-2400:, 1]), middle * 0.12)
        mixer = PreviewAudioMixer(prepared)
        preview = mixer.read(0, self.rate, frozenset((self.track.id,)))
        self.assertEqual(np.max(np.abs(preview[:, 0])), 0)
        np.testing.assert_allclose(preview[:, 1], raw[:, 1] * 10 ** (-6 / 20), atol=1e-7)

        output = render_project(self.project, self.root / "movie.mp4")
        result = self._pcm(output)
        self.assertAlmostEqual(rms(result[20000:28000, 1]), rms(preview[20000:28000, 1]), delta=0.003)
        self.assertLess(rms(result[:, 0]), 0.002)
        self.assertLess(rms(result[-4000:-1600, 1]), rms(result[20000:28000, 1]) * 0.3)

    def test_convolution_reverb_tail_and_fade_stay_within_clip(self):
        """A wet impulse has a diffuse tail, fades still apply and later clips preserve timing."""
        from modules.video_editor_preview import prepare_track_preview

        impulse = self.root / "impulse.wav"
        samples = np.zeros((self.rate, 2), dtype="<i2")
        samples[self.rate // 2] = 12000
        self._write_wav(impulse, samples)
        asset = self.project.add_asset(probe_asset(impulse))
        clip = Clip(self.track.id, 0, 30, asset.id, reverb_mix=100, reverb_decay=0.8)
        self.project.put_clip(clip)
        # This second input verifies FFmpeg input numbering after convolution.
        self.project.put_clip(Clip(self.track.id, 30, 30, self.asset.id))
        wet = prepare_track_preview(self.project, self.root / "wet")
        wet_samples = np.fromfile(wet.audio[self.track.id], dtype="<f4").reshape(-1, 2)
        self.assertEqual(len(wet_samples), self.rate * 2)
        self.assertLess(np.max(np.abs(wet_samples[:self.rate // 2])), 1e-5)
        self.assertGreater(np.linalg.norm(wet_samples[25000:35000]), 0.04)
        self.assertGreater(np.linalg.norm(wet_samples[49000:51000]), 1.0)

        self.project.put_clip(replace(clip, fade_out_frames=12))
        faded = prepare_track_preview(self.project, self.root / "faded")
        faded_samples = np.fromfile(faded.audio[self.track.id], dtype="<f4").reshape(-1, 2)
        self.assertLess(np.linalg.norm(faded_samples[43000:48000]),
                        np.linalg.norm(wet_samples[43000:48000]) * 0.25)
        np.testing.assert_allclose(faded_samples[48000:], wet_samples[48000:], atol=1e-6)
        output = render_project(self.project, self.root / "reverb.mp4")
        rendered = self._pcm(output)
        self.assertGreater(np.linalg.norm(rendered[25000:35000]), 0.02)
        self.assertAlmostEqual(len(rendered) / self.rate, 2.0, delta=0.03)

    def test_clip_effect_dialog_clamps_duration_and_persists_controls(self):
        """Exercise timeline clip controls without using production media or an account."""
        from PySide6.QtWidgets import QApplication
        from modules.video_editor_gui import ClipDialog
        self.__class__.qt_app = QApplication.instance() or QApplication([])
        dialog = ClipDialog(self.project, ("audio",), 0, self.track.id, asset=self.asset)
        def close_dialog():
            from PySide6.QtCore import QCoreApplication, QEvent
            dialog.close()
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(dialog, QEvent.DeferredDelete)

        self.addCleanup(close_dialog)
        dialog.fade_in.setValue(0.9)
        dialog.duration.setValue(0.5)
        dialog.fade_out.setValue(0.2)
        dialog.reverb_mix.setValue(35)
        dialog.reverb_decay.setValue(1.5)
        dialog._accept_clip()
        clip = dialog.result_clip
        self.assertIsNotNone(clip)
        self.assertEqual((clip.duration, clip.fade_in_frames, clip.fade_out_frames), (15, 15, 6))
        self.assertEqual((clip.reverb_mix, clip.reverb_decay), (35, 1.5))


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
