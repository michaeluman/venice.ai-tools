"""Offline regression tests for the audio mixer and portable project workflow."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np

from modules.audio_eq_presets import BUILTIN_EQ_PRESETS, EQPresetLibrary
from modules.audio_post_processing import (
    AudioProject, AudioTrack, GRAPHIC_EQ_FREQUENCIES, SAMPLE_RATE, STEM_MODELS, TrackSettings, active_tracks,
    build_waveforms, create_project, export_stems, import_recordings, prepare_playback, render_mix, render_track,
    separate_project,
)
from modules.audio_timeline import AudioTimeline, TimelineEdit
from modules.music_video import OperationCancelled


def write_tone(path, frequency, amplitude=0.2, *, right_amplitude=None):
    """Write a stereo test tone with no external audio dependencies."""
    time = np.arange(SAMPLE_RATE) / SAMPLE_RATE
    tone = np.sin(2 * np.pi * frequency * time)
    right_amplitude = amplitude if right_amplitude is None else right_amplitude
    stereo = (np.column_stack((tone * amplitude, tone * right_amplitude)) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(SAMPLE_RATE)
        stream.writeframes(stereo.tobytes())


def read_audio(path):
    """Decode a WAV to stereo floating-point samples for signal-level assertions."""
    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-",
    ])
    return np.frombuffer(data, dtype="<f4").reshape(-1, 2)


class EQPresetLibraryTests(unittest.TestCase):
    """Test user preset storage independently of an audio project or device."""

    def test_custom_presets_round_trip_and_protect_names(self):
        """Named curves persist and case-insensitive collisions require an explicit overwrite."""
        from PySide6.QtCore import QSettings

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "presets.ini")
            library = EQPresetLibrary(QSettings(path, QSettings.IniFormat))
            self.assertEqual(library.custom_presets(), {})
            for gains in BUILTIN_EQ_PRESETS.values():
                self.assertEqual(TrackSettings(graphic_eq=gains).graphic_eq, gains)
            name = library.save("  Studio / Vocals  ", BUILTIN_EQ_PRESETS["Vocals"])
            self.assertEqual(name, "Studio / Vocals")
            reopened = EQPresetLibrary(QSettings(path, QSettings.IniFormat))
            self.assertEqual(reopened.custom_presets(), {name: BUILTIN_EQ_PRESETS["Vocals"]})
            reopened.save("My drums", BUILTIN_EQ_PRESETS["Drums"])
            self.assertEqual(len(library.custom_presets()), 2)
            with self.assertRaisesRegex(ValueError, "already exists"):
                library.save("studio / vocals", BUILTIN_EQ_PRESETS["Bass"])
            library.save(name, BUILTIN_EQ_PRESETS["Bass"], overwrite=True)
            self.assertEqual(reopened.custom_presets()[name], BUILTIN_EQ_PRESETS["Bass"])
            for invalid in ("", "   ", "vOcAlS"):
                with self.subTest(name=invalid), self.assertRaises(ValueError):
                    library.save(invalid, BUILTIN_EQ_PRESETS["Flat"], overwrite=True)
            with self.assertRaises(ValueError):
                library.save("Invalid", (0,) * 9)
            with self.assertRaises(ValueError):
                library.delete("Flat")
            reopened.settings.setValue("graphic_eq_presets/invalid", "malformed")
            reopened.settings.sync()
            library.delete("MY DRUMS")
            self.assertEqual(reopened.custom_presets(), {name: BUILTIN_EQ_PRESETS["Bass"]})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class AudioProcessingTests(unittest.TestCase):
    """Check saved projects, mock separation, frequency filtering and safe output."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "demo.wav"
        write_tone(self.source, 440)
        self.project = create_project(self.source, self.root)

    def test_portable_project_round_trip(self):
        """Source audio and mixer edits survive moving a project's entire folder."""
        track = self.project.tracks[0]
        settings = TrackSettings(gain=5, compression=True, highpass=100)
        self.project.tracks[0] = replace(track, settings=settings)
        self.project.master_gain = -3
        self.project.save()
        moved = self.root / "moved"
        self.project.root.rename(moved)
        reopened = AudioProject.load(moved / "project.json")
        self.assertEqual(reopened.source, moved / "audio" / "original.wav")
        self.assertEqual(reopened.tracks[0].settings, settings)
        self.assertEqual(reopened.master_gain, -3)
        self.assertEqual(reopened.source.read_bytes(), self.source.read_bytes())
        with reopened.project_file.open() as stream:
            self.assertEqual(json.load(stream)["source"], "audio/original.wav")

    def test_separate_six_stems_and_preserve_matching_settings(self):
        """Demucs is invoked once per model and all expected files are retained."""
        def mocked_demucs(command, cancel):
            model = command[command.index("-n") + 1]
            output = Path(command[command.index("-o") + 1]) / model
            output.mkdir()
            for name in STEM_MODELS[model]:
                write_tone(output / f"{name}.wav", 300)

        with patch("modules.audio_post_processing.run_cancellable", side_effect=mocked_demucs) as run:
            four = separate_project(self.project, "htdemucs")
            four.tracks[0] = replace(four.tracks[0], settings=TrackSettings(gain=7))
            six = separate_project(four, "htdemucs_6s")
        self.assertEqual(run.call_count, 2)
        self.assertEqual([track.name for track in six.tracks],
                         ["Vocals", "Drums", "Bass", "Guitar", "Piano", "Other"])
        self.assertEqual(six.tracks[0].settings.gain, 7)
        self.assertEqual(AudioProject.load(six.project_file).tracks, six.tracks)
        self.assertTrue(all(track.path.is_file() for track in four.tracks))

    def test_failed_separation_retains_existing_project(self):
        """An incomplete separation leaves the existing saved project usable."""
        saved = self.project.project_file.read_bytes()
        with patch("modules.audio_post_processing.run_cancellable"):
            with self.assertRaisesRegex(RuntimeError, "did not produce"):
                separate_project(self.project, "htdemucs")
        self.assertEqual(self.project.project_file.read_bytes(), saved)
        self.assertEqual(list(self.project.source.parent.glob("stems-*")), [])

    def test_gain_balance_and_peak_protection(self):
        """Master gain and per-track gain affect the signal without clipping."""
        track = self.project.tracks[0]
        self.project.tracks[0] = replace(track, settings=TrackSettings(gain=12, pan=50))
        self.project.master_gain = 12
        output = render_mix(self.project, self.root / "mix.wav")
        data = read_audio(output)
        self.assertEqual(len(data), SAMPLE_RATE)
        self.assertAlmostEqual(float(np.max(np.abs(data[:, 1]))), 0.95, places=4)
        self.assertAlmostEqual(float(np.max(np.abs(data[:, 0]))), 0.475, places=4)
        self.assertEqual(self.project.source.read_bytes(), self.source.read_bytes())

    def test_solo_mute_and_frequency_filter(self):
        """Solo and mute govern the mix and cutoff filtering isolates frequencies."""
        second = self.root / "bass.wav"
        write_tone(second, 100)
        original = self.project.tracks[0]
        bass = AudioTrack("Bass", second, TrackSettings(solo=True))
        self.project.tracks = [original, bass]
        self.assertEqual(active_tracks(self.project.tracks), [bass])
        output = render_mix(self.project, self.root / "bass-only.wav")
        data = read_audio(output)
        self.assertAlmostEqual(float(np.max(np.abs(data))), 0.2, places=3)
        self.project.tracks[1] = replace(bass, settings=TrackSettings(solo=True, mute=True))
        with self.assertRaisesRegex(ValueError, "No audible tracks"):
            render_mix(self.project, output)
        self.assertTrue(output.is_file())
        filtered = replace(original, settings=TrackSettings(highpass=3000, lowpass=8000))
        result = render_track(filtered, self.root / "filtered.wav")
        self.assertLess(float(np.sqrt(np.mean(read_audio(result) ** 2))), 0.01)

    def test_enhancement_and_stem_export(self):
        """Real FFmpeg filters and the processed stem export work on a local WAV."""
        track = self.project.tracks[0]
        self.project.tracks[0] = replace(track, settings=TrackSettings(
            noise_reduction=8, low_eq=2, mid_eq=-2, high_eq=3, compression=True, mute=True,
        ))
        folder = export_stems(self.project, self.root)
        files = list(folder.glob("*.wav"))
        self.assertEqual(len(files), 1)
        self.assertGreater(np.max(np.abs(read_audio(files[0]))), 0)

    def test_graphic_eq_render_and_persistence(self):
        """Band gain, bypass and project migration work with actual rendered audio."""
        track = self.project.tracks[0]
        write_tone(track.path, 1000, amplitude=0.1)
        gains = (0, 0, 0, 0, 0, 6, 0, 0, 0, 0)
        settings = TrackSettings(graphic_eq=gains)
        track = replace(track, settings=settings)
        self.project.tracks[0] = track
        self.project.timeline = self.project.timeline.append(
            TimelineEdit("silence", 0, 1000), SAMPLE_RATE)
        self.project.save()
        project = AudioProject.load(self.project.project_file)
        self.assertEqual(project.tracks[0].settings, settings)
        reference = read_audio(render_track(track, self.root / "source-preview.wav",
                                            project=project, enhancements=False))
        boosted = read_audio(render_mix(project, self.root / "boosted.wav"))
        change = 20 * np.log10(np.linalg.norm(boosted[2000:]) / np.linalg.norm(reference[2000:]))
        self.assertAlmostEqual(float(change), 6, places=2)
        stems = export_stems(project, self.root)
        np.testing.assert_allclose(read_audio(stems / "01-Original.wav"), boosted, atol=2e-7)
        selection = read_audio(render_mix(project, self.root / "eq-selection.wav", frame_range=(2000, 4000)))
        np.testing.assert_allclose(selection, boosted[2000:4000], atol=2e-7)

        cut = replace(settings, graphic_eq=tuple(-gain for gain in gains))
        attenuated = read_audio(render_track(replace(track, settings=cut), self.root / "cut.wav", project=project))
        change = 20 * np.log10(np.linalg.norm(attenuated[2000:]) / np.linalg.norm(reference[2000:]))
        self.assertAlmostEqual(float(change), -6, places=2)
        bypass = replace(settings, graphic_eq_bypass=True)
        project.tracks[0] = replace(track, settings=bypass)
        project.save()
        reopened = AudioProject.load(project.project_file)
        self.assertEqual(reopened.tracks[0].settings, bypass)
        np.testing.assert_array_equal(read_audio(render_mix(reopened, self.root / "bypass.wav")), reference)

        payload = json.loads(project.project_file.read_text())
        payload["tracks"][0]["settings"].pop("graphic_eq")
        payload["tracks"][0]["settings"].pop("graphic_eq_bypass")
        project.project_file.write_text(json.dumps(payload))
        self.assertEqual(AudioProject.load(project.project_file).tracks[0].settings, TrackSettings())
        for invalid in (None, [0] * 9, [19] * 10, [False] * 10, [0.5] * 10):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                TrackSettings(graphic_eq=invalid)

    def test_live_eq_spectrum_tracks_current_band_gains(self):
        """During a mix preview, changing one band's gain immediately changes its spectrum."""
        from modules.audio_playback import PlaybackMixer
        from modules.audio_spectrum_gui import FFT_FRAMES, spectrum_db

        write_tone(self.project.source, 1000, amplitude=0.05)
        backing = self.root / "bass.wav"
        write_tone(backing, 125, amplitude=0.05)
        project = import_recordings(self.project, [backing], 0)
        preview = prepare_playback(project, self.root, frame_range=(1000, SAMPLE_RATE))
        mixer = PlaybackMixer(preview)
        self.assertEqual(preview.frames, SAMPLE_RATE - 1000)
        self.assertEqual(len(preview.tracks), 2)
        flat = mixer.read(preview.start, FFT_FRAMES)
        frequencies, baseline = spectrum_db(flat)
        high = np.argmin(np.abs(frequencies - 1000))
        low = np.argmin(np.abs(frequencies - 125))
        gains = (0, 0, 0, 0, 0, 6, 0, 0, 0, 0)
        settings = TrackSettings(graphic_eq=gains)
        mixer.update_eq("Original", settings)
        boosted = mixer.read(preview.start + FFT_FRAMES, FFT_FRAMES)
        _, levels = spectrum_db(boosted)
        self.assertAlmostEqual(float(levels[high] - baseline[high]), 6.0, places=1)
        self.assertAlmostEqual(float(levels[low] - baseline[low]), 0.0, places=1)
        mixer.update_eq("Original", replace(settings, graphic_eq_bypass=True))
        bypassed = mixer.read(preview.start + 2 * FFT_FRAMES, FFT_FRAMES)
        _, levels = spectrum_db(bypassed)
        self.assertAlmostEqual(float(levels[high] - baseline[high]), 0.0, places=1)
        _, opposite_channels = spectrum_db(np.column_stack((flat[:, 0], -flat[:, 0])))
        np.testing.assert_allclose(opposite_channels, baseline, atol=1e-5)
        del mixer

        short_preview = prepare_playback(project, self.root, track=project.tracks[0],
                                         frame_range=(1000, 1001), enhancements=False)
        short_mixer = PlaybackMixer(short_preview)
        repeated = short_mixer.read(short_preview.start, FFT_FRAMES, loop=True)
        self.assertEqual(repeated.shape, (FFT_FRAMES, 2))
        np.testing.assert_array_equal(repeated, np.broadcast_to(repeated[0], repeated.shape))
        del short_mixer

    def test_live_playback_changes_do_not_restart_transport(self):
        """Buffered playback accepts EQ changes without restarting or re-rendering the audio."""
        from PySide6.QtMultimedia import QtAudio
        from PySide6.QtWidgets import QApplication
        from modules.audio_playback import AudioPreviewPlayer, BYTES_PER_FRAME, QUEUE_FRAMES

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        write_tone(self.project.source, 1000, amplitude=0.05)
        preview = prepare_playback(self.project, self.root)
        player = AudioPreviewPlayer()
        self.addCleanup(player.clear)
        player.load(preview)
        played = []
        player.samplesReady.connect(played.append)
        with patch("modules.audio_playback.QAudioSink") as sink_class:
            sink = sink_class.return_value
            sink.error.return_value = QtAudio.Error.NoError
            sink.state.return_value = QtAudio.State.ActiveState
            sink.bytesFree.return_value = QUEUE_FRAMES * BYTES_PER_FRAME
            sink.processedUSecs.return_value = 0
            sink.start.return_value.write.side_effect = len
            player.play()
            self.assertTrue(player.playing)
            first_rms = float(np.sqrt(np.mean(played[-1] ** 2)))
            before = player._submitted // BYTES_PER_FRAME
            gain = TrackSettings(graphic_eq=(0, 0, 0, 0, 0, 6, 0, 0, 0, 0))
            player.update_eq("Original", gain)
            sink.processedUSecs.return_value = round(before * 1_000_000 / SAMPLE_RATE)
            player._pump()
            self.assertTrue(player.playing)
            self.assertGreaterEqual(player.position, before)
            self.assertGreater(float(np.sqrt(np.mean(played[-1] ** 2))), first_rms * 1.8)
            sink.start.assert_called_once()
            player.pause()
            self.assertFalse(player.playing)
            player.seek(1500)
            self.assertEqual(player.position, 1500)
            player.play()
            self.assertTrue(player.playing)
            player.stop()
            self.assertEqual(player.position, 0)
            player.clear()
        self.assertFalse(preview.directory.exists())

    def test_cancellation_and_protected_source(self):
        """Cancelled renders leave old outputs and user-owned source audio intact."""
        output = self.root / "existing.wav"
        write_tone(output, 220)
        before = output.read_bytes()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(OperationCancelled):
            render_mix(self.project, output, cancel)
        self.assertEqual(output.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "raw audio folder"):
            render_mix(self.project, self.project.source)
        self.assertEqual(self.project.source.read_bytes(), self.source.read_bytes())

    def test_timeline_edits_apply_to_preview_mix_stems_and_waveforms(self):
        """Silence one track, fade another, then ripple-cut and trim all lanes."""
        quarter = SAMPLE_RATE // 4
        source = self.project.source
        second = source.parent / "bass.wav"
        write_tone(second, 100, amplitude=0.1)
        self.project.tracks = [AudioTrack("Vocals", source), AudioTrack("Bass", second)]
        timeline = AudioTimeline()
        for edit in (
            TimelineEdit("silence", quarter, quarter * 2, "Vocals"),
            TimelineEdit("fade_out", quarter * 3, SAMPLE_RATE, "Bass"),
            TimelineEdit("split", quarter * 3, quarter * 3),
            TimelineEdit("cut", 0, quarter),
            TimelineEdit("trim", 0, quarter * 2),
        ):
            timeline = timeline.append(edit, SAMPLE_RATE)
        self.project.timeline = timeline
        self.assertEqual(timeline.length(SAMPLE_RATE), quarter * 2)
        self.assertEqual(timeline.split_points("Vocals", SAMPLE_RATE), [])
        vocals = read_audio(render_track(self.project.tracks[0], self.root / "vocals.wav",
                                         project=self.project))
        self.assertEqual(len(vocals), quarter * 2)
        self.assertEqual(np.max(np.abs(vocals[:quarter])), 0)
        self.assertGreater(np.max(np.abs(vocals[quarter:])), 0.1)
        mix = read_audio(render_mix(self.project, self.root / "edited.wav"))
        self.assertEqual(len(mix), quarter * 2)
        self.assertGreater(np.max(np.abs(mix[:quarter])), 0.09)
        selection = read_audio(render_mix(self.project, self.root / "range.wav",
                                          frame_range=(quarter, quarter + 1000)))
        np.testing.assert_allclose(selection, mix[quarter:quarter + 1000], atol=2e-7)
        exported = export_stems(self.project, self.root)
        np.testing.assert_allclose(read_audio(exported / "01-Vocals.wav"), vocals, atol=2e-7)
        directory = self.root / "waveforms"
        directory.mkdir()
        _, waveforms = build_waveforms(self.project, directory)
        self.assertEqual(waveforms["Vocals"].frames, quarter * 2)
        _, values = waveforms["Vocals"].view(0, quarter - 256)
        self.assertEqual(np.max(np.abs(values)), 0)
        self.assertEqual(source.read_bytes(), self.source.read_bytes())

    def test_timeline_history_round_trip_and_v1_migration(self):
        """Old projects get an empty timeline and save undo and redo instructions."""
        data = json.loads(self.project.project_file.read_text())
        data["version"] = 1
        data.pop("timeline")
        data.pop("recordings")
        for item in data["tracks"]:
            item.pop("recording_id")
        self.project.project_file.write_text(json.dumps(data))
        project = AudioProject.load(self.project.project_file)
        self.assertEqual(project.timeline, AudioTimeline())
        split = TimelineEdit("split", 1000, 1000, "Original")
        cut = TimelineEdit("cut", 0, 500)
        project.timeline = project.timeline.append(split, SAMPLE_RATE).append(cut, SAMPLE_RATE)
        self.assertEqual(project.timeline.split_points("Original", SAMPLE_RATE), [500])
        project.timeline = project.timeline.undo()
        project.save()
        reopened = AudioProject.load(project.project_file)
        self.assertEqual(reopened.timeline, project.timeline)
        self.assertEqual(reopened.timeline.redo().length(SAMPLE_RATE), SAMPLE_RATE - 500)
        replacement = TimelineEdit("silence", 0, 100)
        self.assertEqual(reopened.timeline.append(replacement, SAMPLE_RATE).edits, (split, replacement))
        with self.assertRaises(ValueError):
            reopened.timeline.append(TimelineEdit("cut", 0, SAMPLE_RATE), SAMPLE_RATE)
        with self.assertRaises(ValueError):
            TimelineEdit("cut", 0, 10, "Original")

    def test_version_two_edits_migrate_to_primary_recording(self):
        """A saved waveform project from before multi-import retains its edits and source."""
        payload = json.loads(self.project.project_file.read_text())
        payload["version"] = 2
        payload.pop("recordings")
        payload["tracks"][0].pop("recording_id")
        payload["timeline"] = {"edits": [{"kind": "cut", "start": 100, "end": 200, "track": None}],
                               "cursor": 1}
        self.project.project_file.write_text(json.dumps(payload))
        project = AudioProject.load(self.project.project_file)
        self.assertEqual(project.active_recordings[0].path, project.source)
        self.assertEqual(project.timeline.length(SAMPLE_RATE), SAMPLE_RATE - 100)
        project.save()
        self.assertEqual(json.loads(project.project_file.read_text())["version"], 3)
        self.assertEqual(AudioProject.load(project.project_file).timeline, project.timeline)

    def test_track_trim_and_fades_keep_shared_duration(self):
        """Single-lane trim and fades change samples without shifting the timeline."""
        track = self.project.tracks[0]
        edits = (
            TimelineEdit("trim", 1000, 2000, track.name),
            TimelineEdit("fade_in", 1000, 1500, track.name),
            TimelineEdit("fade_out", 1500, 2000, track.name),
        )
        for edit in edits:
            self.project.timeline = self.project.timeline.append(edit, SAMPLE_RATE)
        data = read_audio(render_track(track, self.root / "trim.wav", project=self.project))
        self.assertEqual(len(data), SAMPLE_RATE)
        self.assertEqual(np.max(np.abs(data[:1000])), 0)
        self.assertEqual(np.max(np.abs(data[2000:])), 0)
        self.assertEqual(np.max(np.abs(data[[1000, 1999]])), 0)
        self.assertGreater(np.max(np.abs(data[1400:1600])), 0.12)

    def test_selection_uses_full_render_peak_protection(self):
        """Previewing a quiet part of a loud mix retains its full-mix level."""
        track = self.project.tracks[0]
        self.project.tracks[0] = replace(track, settings=TrackSettings(gain=18))
        self.project.timeline = self.project.timeline.append(
            TimelineEdit("fade_in", 0, SAMPLE_RATE), SAMPLE_RATE)
        mix = read_audio(render_mix(self.project, self.root / "full.wav"))
        selection = read_audio(render_mix(self.project, self.root / "selected.wav",
                                          frame_range=(0, 1000)))
        self.assertAlmostEqual(float(np.max(np.abs(mix))), 0.95, places=4)
        np.testing.assert_allclose(selection, mix[:1000], atol=2e-7)

    def test_waveform_controls_share_selection_and_zoom(self):
        """A change from a stem lane updates the original, selection and edit controls."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from modules.audio_timeline_gui import AudioTimelineWidget

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        track_path = self.project.source.parent / "bass.wav"
        write_tone(track_path, 100)
        self.project.tracks = [AudioTrack("Bass", track_path)]
        directory = self.root / "waveforms"
        directory.mkdir()
        frames, data = build_waveforms(self.project, directory)
        widget = AudioTimelineWidget()
        self.addCleanup(widget.close)
        widget.resize(1200, 450)
        widget.show()
        widget.set_waveforms(self.project, frames, data)
        self.qt_app.processEvents()
        bass = widget._lanes["Bass"]
        original = widget._lanes["Original"]
        bass["view"].setXRange(0.25, 0.75, padding=0)
        self.qt_app.processEvents()
        np.testing.assert_allclose(original["view"].viewRange()[0],
                                   bass["view"].viewRange()[0], atol=0.002)
        widget.set_selection((1000, 2000))
        bass["region"].setRegion((0.2, 0.4))
        self.assertEqual(widget.selection, (8820, 17640))
        np.testing.assert_allclose(original["region"].getRegion(), (0.2, 0.4))
        widget.set_cursor(10000)
        self.assertAlmostEqual(original["playhead"].value(), 10000 / SAMPLE_RATE)
        self.assertAlmostEqual(bass["playhead"].value(), 10000 / SAMPLE_RATE)
        zoom = bass["view"].viewRange()[0][:]
        widget.set_theme("light")
        self.assertEqual(bass["plot"].backgroundBrush().color().name(), "#ffffff")
        self.assertEqual(widget.selection, (8820, 17640))
        np.testing.assert_allclose(bass["view"].viewRange()[0], zoom)
        self.assertAlmostEqual(bass["playhead"].value(), 10000 / SAMPLE_RATE)
        widget.set_theme("dark")
        self.assertEqual(bass["plot"].backgroundBrush().color().name(), "#20252b")
        edits = []
        widget.editRequested.connect(edits.append)
        widget.scope.setCurrentIndex(0)
        self.assertFalse(widget.edit_buttons["cut"].isEnabled())
        widget.edit_buttons["silence"].click()
        self.assertEqual(edits, ["silence"])
        self.project.timeline = self.project.timeline.append(
            TimelineEdit("silence", 8820, 17640, "Bass"), frames)
        _, refreshed = build_waveforms(self.project, directory, previous=data)
        self.assertIs(refreshed["Original"], data["Original"])
        self.assertNotEqual(refreshed["Bass"].path, data["Bass"].path)

    def test_project_and_help_menu_actions(self):
        """Menu commands share the project's existing save, open and quit behavior."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox
        from modules.audio_post_processing_gui import AudioPostProcessingWindow

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        window = AudioPostProcessingWindow()
        window.show()
        self.assertEqual(
            [action.text() for action in window.menuBar().actions()],
            ["&File", "&View", "&Help"],
        )
        self.assertFalse(window.save_action.isEnabled())
        self.assertTrue(window.open_action.isEnabled())
        with patch("modules.audio_post_processing_gui.QFileDialog.getOpenFileNames", return_value=([], "")) as new:
            window.new_action.trigger()
        new.assert_called_once()

        with patch("modules.audio_post_processing_gui.QFileDialog.getOpenFileName",
                   return_value=(str(self.project.project_file), "")):
            window.open_action.trigger()
        self.assertFalse(window.new_action.isEnabled())
        self.assertFalse(window.open_action.isEnabled())
        self.assertFalse(window.save_action.isEnabled())
        for _ in range(500):
            self.qt_app.processEvents()
            if window.worker is None:
                break
            QTest.qWait(10)
        self.assertIsNone(window.worker)
        self.assertTrue(window.save_action.isEnabled())
        self.assertEqual(window.project.project_file, self.project.project_file)
        window.master.setValue(-6)
        self.assertTrue(window.dirty)
        window.save_action.trigger()
        self.assertFalse(window.dirty)
        self.assertEqual(AudioProject.load(self.project.project_file).master_gain, -6)

        with patch("modules.audio_post_processing_gui.QMessageBox.about") as about:
            window.about_action.trigger()
        self.assertIn("Author: Michael Uman", about.call_args.args[2])

        window.master.setValue(-3)
        with patch("modules.audio_post_processing_gui.QMessageBox.question", return_value=QMessageBox.Cancel):
            window.quit_action.trigger()
        self.assertTrue(window.isVisible())
        with patch("modules.audio_post_processing_gui.QMessageBox.question", return_value=QMessageBox.Discard):
            window.quit_action.trigger()
        self.assertFalse(window.isVisible())

    def test_graphic_eq_controls_follow_mixer_tracks(self):
        """EQ controls edit independent tracks and stay synchronized with mixer selection."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from modules.audio_post_processing_gui import AudioPostProcessingWindow

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        second = self.root / "backing.wav"
        write_tone(second, 125)
        project = import_recordings(self.project, [second], 0)
        window = AudioPostProcessingWindow()
        self.addCleanup(window.close)
        self.assertFalse(window.eq_page.isEnabled())
        with patch.object(window, "_queue_waveforms"):
            window._apply_project(project)
        window.tabs.setCurrentWidget(window.eq_page)
        self.assertEqual(window.tabs.tabText(window.tabs.currentIndex()), "Graphic Equalizer")
        self.assertEqual(len(window.eq_sliders), len(GRAPHIC_EQ_FREQUENCIES))
        self.assertTrue(window.eq_page.isEnabled())
        window.eq_sliders[0].setValue(-5)
        window.eq_values[5].setValue(7)
        self.assertEqual(window.eq_values[0].value(), -5)
        self.assertEqual(window.eq_sliders[5].value(), 7)
        first_eq = project.tracks[0].settings.graphic_eq
        self.assertEqual(first_eq, (-5, 0, 0, 0, 0, 7, 0, 0, 0, 0))
        self.assertTrue(window.dirty)
        window.eq_bypass.setChecked(True)
        window.eq_track_combo.setCurrentIndex(1)
        self.assertEqual(window.table.currentRow(), 1)
        self.assertEqual(window.recording_combo.currentData(), project.tracks[1].recording_id)
        self.assertFalse(window.eq_bypass.isChecked())
        self.assertEqual(window.eq_values[0].value(), 0)
        window.eq_values[2].setValue(4)
        self.assertEqual(project.tracks[1].settings.graphic_eq[2], 4)
        self.assertEqual(project.tracks[0].settings.graphic_eq, first_eq)
        with patch.object(window, "_render_preview") as preview:
            window.preview_track_button.click()
        self.assertEqual(preview.call_args.args[2], project.tracks[1])
        window.table.setCurrentCell(0, 0)
        self.assertEqual(window.eq_track_combo.currentIndex(), 0)
        self.assertTrue(window.eq_bypass.isChecked())
        self.assertEqual(window.eq_values[5].value(), 7)
        window.eq_reset.click()
        self.assertEqual(project.tracks[0].settings.graphic_eq, TrackSettings().graphic_eq)
        self.assertTrue(project.tracks[0].settings.graphic_eq_bypass)
        window._reset_effects()
        self.assertFalse(window.eq_bypass.isChecked())
        self.assertTrue(window._save_project())
        self.assertEqual(AudioProject.load(project.project_file).tracks, project.tracks)

    def test_graphic_eq_presets_apply_save_and_delete(self):
        """Presets update only the selected EQ and can be reused or removed across projects."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox
        from modules.audio_post_processing_gui import AudioPostProcessingWindow

        self.__class__.qt_app = QApplication.instance() or QApplication([])
        library = EQPresetLibrary(QSettings(str(self.root / "eq.ini"), QSettings.IniFormat))
        second = self.root / "backing.wav"
        write_tone(second, 125)
        project = import_recordings(self.project, [second], 0)
        project.tracks[0] = replace(project.tracks[0], settings=TrackSettings(gain=3, pan=20))
        with patch("modules.audio_post_processing_gui.EQPresetLibrary", return_value=library):
            window = AudioPostProcessingWindow()
        self.addCleanup(window.close)
        self.addCleanup(setattr, window, "dirty", False)
        with patch.object(window, "_queue_waveforms"):
            window._apply_project(project)
        window.tabs.setCurrentWidget(window.eq_page)
        combo = window.eq_preset_combo
        self.assertEqual(combo.currentData(), "Flat")
        self.assertFalse(window.eq_delete_preset.isEnabled())
        index = combo.findData("Vocals")
        combo.setCurrentIndex(index)
        with patch.object(window.player, "update_eq") as live_update:
            combo.activated.emit(index)
        settings = project.tracks[0].settings
        live_update.assert_called_once_with(project.tracks[0].name, settings)
        self.assertEqual(settings.graphic_eq, BUILTIN_EQ_PRESETS["Vocals"])
        self.assertEqual(settings.gain, 3)
        self.assertEqual(settings.pan, 20)
        self.assertEqual(tuple(slider.value() for slider in window.eq_sliders), settings.graphic_eq)
        self.assertEqual(project.tracks[1].settings, TrackSettings())

        window.eq_values[4].setValue(5)
        self.assertEqual(combo.currentIndex(), -1)
        curve = project.tracks[0].settings.graphic_eq
        with patch("modules.audio_post_processing_gui.QInputDialog.getText", return_value=("My vocal", True)):
            window.eq_save_preset.click()
        self.assertEqual(library.custom_presets(), {"My vocal": curve})
        self.assertEqual(combo.currentData(), "My vocal")
        self.assertTrue(window.eq_delete_preset.isEnabled())

        window.eq_track_combo.setCurrentIndex(1)
        self.assertEqual(combo.currentData(), "Flat")
        index = combo.findData("My vocal")
        combo.setCurrentIndex(index)
        combo.activated.emit(index)
        self.assertEqual(project.tracks[1].settings.graphic_eq, curve)
        window.eq_bypass.setChecked(True)
        window.eq_values[4].setValue(6)
        updated = project.tracks[1].settings.graphic_eq
        with (patch("modules.audio_post_processing_gui.QInputDialog.getText", return_value=("My vocal", True)),
              patch("modules.audio_post_processing_gui.QMessageBox.question", return_value=QMessageBox.No)):
            window.eq_save_preset.click()
        self.assertEqual(library.custom_presets()["My vocal"], curve)
        with (patch("modules.audio_post_processing_gui.QInputDialog.getText", return_value=("My vocal", True)),
              patch("modules.audio_post_processing_gui.QMessageBox.question", return_value=QMessageBox.Yes)):
            window.eq_save_preset.click()
        self.assertEqual(library.custom_presets()["My vocal"], updated)
        self.assertTrue(project.tracks[1].settings.graphic_eq_bypass)
        self.assertEqual(project.tracks[0].settings.graphic_eq, curve)
        with patch("modules.audio_post_processing_gui.QMessageBox.question", return_value=QMessageBox.Yes):
            window.eq_delete_preset.click()
        self.assertEqual(library.custom_presets(), {})
        self.assertEqual(combo.currentIndex(), -1)
        self.assertEqual(project.tracks[1].settings.graphic_eq, updated)
        self.assertTrue(window._save_project())
        self.assertEqual(AudioProject.load(project.project_file).tracks, project.tracks)

    def test_import_after_cut_move_undo_and_stereo_channels(self):
        """New recordings enter the current timeline and move their edited audio independently."""
        quarter = SAMPLE_RATE // 4
        backing = self.root / "Backing.wav"
        write_tone(backing, 120, 0.15, right_amplitude=0.05)
        self.project.timeline = self.project.timeline.append(TimelineEdit("cut", 0, quarter), SAMPLE_RATE)
        imported = import_recordings(self.project, [backing], 2 * quarter)
        record = imported.active_recordings[1]
        track = imported.mixer_tracks[1]
        self.assertEqual(record.path.read_bytes(), backing.read_bytes())
        self.assertEqual(imported.timeline.recording_bounds(record.id, SAMPLE_RATE),
                         (2 * quarter, 2 * quarter + SAMPLE_RATE))
        self.assertEqual(imported.timeline.length(SAMPLE_RATE), 2 * quarter + SAMPLE_RATE)
        before = read_audio(render_track(track, self.root / "placed.wav", project=imported))
        self.assertEqual(np.max(np.abs(before[:2 * quarter])), 0)
        self.assertAlmostEqual(float(np.max(np.abs(before[:, 0]))), 0.15, places=3)
        self.assertAlmostEqual(float(np.max(np.abs(before[:, 1]))), 0.05, places=3)
        imported.timeline = imported.timeline.append(
            TimelineEdit("silence", 2 * quarter, 3 * quarter, recording=record.id), SAMPLE_RATE)
        imported.timeline = imported.timeline.move_recording(record.id, quarter, SAMPLE_RATE)
        moved = read_audio(render_track(track, self.root / "moved.wav", project=imported))
        self.assertEqual(np.max(np.abs(moved[:2 * quarter])), 0)
        self.assertGreater(np.max(np.abs(moved[2 * quarter:3 * quarter, 0])), 0.1)
        self.assertEqual(np.max(np.abs(moved[quarter + SAMPLE_RATE:])), 0)
        imported.save()
        reopened = AudioProject.load(imported.project_file)
        self.assertEqual(reopened.recording_list, imported.recording_list)
        self.assertEqual(reopened.timeline, imported.timeline)
        directory = self.root / "stereo-waveforms"
        directory.mkdir()
        _, data = build_waveforms(reopened, directory)
        for channel, amplitude in ((0, .15), (1, .05)):
            _, peaks = data[track.name].view(2 * quarter, 3 * quarter, channel=channel)
            self.assertAlmostEqual(float(np.max(np.abs(peaks))), amplitude, places=3)
        reopened.timeline = reopened.timeline.undo().undo().undo()
        self.assertEqual(len(reopened.mixer_tracks), 1)
        reopened.timeline = reopened.timeline.redo()
        self.assertEqual(len(reopened.mixer_tracks), 2)
        self.assertEqual(reopened.timeline.recording_bounds(record.id, SAMPLE_RATE),
                         (2 * quarter, 2 * quarter + SAMPLE_RATE))

    def test_multiple_inputs_and_independent_stem_extraction(self):
        """Separation operates on one group while other recordings and scoped edits survive."""
        second = self.root / "vocals.wav"
        write_tone(second, 330)
        compressed = self.root / "backing.flac"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(second), str(compressed)], check=True)
        project = create_project(self.source, self.root, additional_sources=[second, compressed])
        record = project.active_recordings[1]
        converted = project.active_recordings[2]
        self.assertEqual(len(project.mixer_tracks), 3)
        self.assertEqual(converted.original_path.read_bytes(), compressed.read_bytes())
        self.assertEqual(converted.path.suffix, ".wav")
        self.assertNotEqual(record.lane_name, "Vocals")
        project.timeline = project.timeline.append(
            TimelineEdit("silence", 0, 1000, recording=record.id), SAMPLE_RATE)
        project.timeline = project.timeline.move_recording(record.id, 2000, SAMPLE_RATE)

        def mocked_demucs(command, cancel):
            self.assertEqual(command[-1], record.path)
            model = command[command.index("-n") + 1]
            output = Path(command[command.index("-o") + 1]) / model
            output.mkdir()
            for stem in STEM_MODELS[model]:
                write_tone(output / f"{stem}.wav", 250)

        with patch("modules.audio_post_processing.run_cancellable", side_effect=mocked_demucs):
            separated = separate_project(project, "htdemucs", recording_id=record.id)
        self.assertEqual(len(separated.mixer_tracks), 6)
        self.assertIn("Original", [track.name for track in separated.mixer_tracks])
        self.assertIn(converted.lane_name, [track.name for track in separated.mixer_tracks])
        group = [track for track in separated.mixer_tracks if track.recording_id == record.id]
        self.assertEqual(len(group), 4)
        self.assertIn(record.lane_name, [track.name for track in separated.timeline_tracks])
        processed = read_audio(render_track(group[0], self.root / "group.wav", project=separated))
        self.assertEqual(np.max(np.abs(processed[:3000])), 0)
        self.assertGreater(np.max(np.abs(processed[3000:4000])), 0.1)
        separated.timeline = separated.timeline.move_recording(record.id, 4000, SAMPLE_RATE)
        processed = read_audio(render_track(group[1], self.root / "shifted-stem.wav", project=separated))
        self.assertEqual(np.max(np.abs(processed[:5000])), 0)
        self.assertGreater(np.max(np.abs(processed[5000:6000])), 0.1)
        mix = read_audio(render_mix(separated, self.root / "multiple.wav"))
        self.assertEqual(len(mix), SAMPLE_RATE + 4000)
        separated.save()
        reopened = AudioProject.load(separated.project_file)
        self.assertEqual(reopened.recording(record.id).model, "htdemucs")
        self.assertEqual(reopened.tracks, separated.tracks)


if __name__ == "__main__":
    unittest.main()
