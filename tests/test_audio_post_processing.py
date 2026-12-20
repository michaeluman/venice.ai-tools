"""Offline regression tests for the audio mixer and portable project workflow."""

import json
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

from modules.audio_post_processing import (
    AudioProject, AudioTrack, SAMPLE_RATE, STEM_MODELS, TrackSettings, active_tracks,
    create_project, export_stems, render_mix, render_track, separate_project,
)
from modules.music_video import OperationCancelled


def write_tone(path, frequency, amplitude=0.2):
    """Write a stereo test tone with no external audio dependencies."""
    time = np.arange(SAMPLE_RATE) / SAMPLE_RATE
    mono = (np.sin(2 * np.pi * frequency * time) * amplitude * 32767).astype("<i2")
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(SAMPLE_RATE)
        stream.writeframes(np.repeat(mono, 2).tobytes())


def read_audio(path):
    """Decode a WAV to stereo floating-point samples for signal-level assertions."""
    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-",
    ])
    return np.frombuffer(data, dtype="<f4").reshape(-1, 2)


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


if __name__ == "__main__":
    unittest.main()
