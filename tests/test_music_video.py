"""Tests for music-video resource and subtitle helpers."""

import shutil
import subprocess
import tempfile
import threading
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from modules.music_video import (
    ProjectPaths,
    OperationCancelled,
    SubtitleCue,
    TimedWord,
    align_lyrics_to_words,
    cues_from_words,
    format_srt,
    normalize_video_1080p,
    offset_cues,
    parse_srt,
    prepend_title_card,
    resolve_project_path,
    run_cancellable,
    stored_project_path,
    subtitle_filter,
    transcribe_words,
    validate_cues,
)


class MusicVideoTests(unittest.TestCase):
    def test_transcription_filters_non_vocal_audio_and_keeps_word_timestamps(self):
        """Leave silent gaps alone after the initial filtered transcription."""
        samples = np.zeros(4000, dtype=np.float32)
        word = SimpleNamespace(word=" Hello", start=37.7, end=38.0)
        model = Mock()
        model.feature_extractor.sampling_rate = 100
        model.transcribe.return_value = ([SimpleNamespace(words=[word])], SimpleNamespace(language="en"))
        whisper = SimpleNamespace(WhisperModel=Mock(return_value=model))
        decoder = SimpleNamespace(decode_audio=Mock(return_value=samples))

        with patch.dict(sys.modules, {"faster_whisper": whisper, "faster_whisper.audio": decoder}):
            words = transcribe_words(Path("vocals.wav"))

        model.transcribe.assert_called_once_with(
            samples,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"threshold": 0.25, "min_silence_duration_ms": 900},
            condition_on_previous_text=False,
        )
        self.assertEqual(words, [TimedWord(37.7, 38.0, "Hello")])

    def test_transcription_replays_an_audible_gap_without_the_voice_filter(self):
        """Recover a missed lyric line without moving words recognized in the first pass."""
        samples = np.zeros(1200, dtype=np.float32)
        samples[200:300] = 0.3
        samples[450:650] = 0.2
        samples[800:900] = 0.3
        first_pass = [SimpleNamespace(word="First", start=2.0, end=3.0),
                      SimpleNamespace(word="Last", start=8.0, end=9.0)]
        second_pass = [SimpleNamespace(word="Recovered", start=4.6, end=5.1),
                       SimpleNamespace(word="line", start=5.5, end=6.2),
                       SimpleNamespace(word="outside", start=7.5, end=8.0)]
        model = Mock()
        model.feature_extractor.sampling_rate = 100
        model.transcribe.side_effect = [
            ([SimpleNamespace(words=first_pass)], SimpleNamespace(language="en")),
            ([SimpleNamespace(words=second_pass)], None),
        ]
        whisper = SimpleNamespace(WhisperModel=Mock(return_value=model))
        decoder = SimpleNamespace(decode_audio=Mock(return_value=samples))

        with patch.dict(sys.modules, {"faster_whisper": whisper, "faster_whisper.audio": decoder}):
            words = transcribe_words(Path("vocals.wav"))

        options = model.transcribe.call_args.kwargs
        self.assertFalse(options["vad_filter"])
        self.assertEqual(options["language"], "en")
        self.assertEqual(len(options["clip_timestamps"]), 2)
        self.assertLess(options["clip_timestamps"][0], 4.6)
        self.assertGreater(options["clip_timestamps"][1], 6.2)
        cues = align_lyrics_to_words("First\nRecovered line\nLast", words)
        self.assertEqual(cues, [SubtitleCue(2, 3, "First"), SubtitleCue(4.6, 6.2, "Recovered line"),
                                SubtitleCue(8, 9, "Last")])

    def test_project_paths_create_expected_layout_and_clean_tmp(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = ProjectPaths(Path(directory)).create()
            self.assertTrue(paths.audio.is_dir())
            self.assertTrue(paths.images.is_dir())
            self.assertTrue(paths.scenes.is_dir())
            self.assertTrue(paths.output.is_dir())
            (paths.temporary / "partial.dat").write_text("partial", encoding="utf-8")
            paths.clean_temporary()
            self.assertFalse(paths.temporary.exists())

    def test_project_paths_round_trip_and_version_one_relative_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            project_file = root / "song.venice-video-project.json"
            audio = root / "audio" / "song.mp3"
            self.assertEqual(stored_project_path(audio, root), "audio/song.mp3")
            self.assertEqual(
                resolve_project_path("audio/song.mp3", root, project_file, 2),
                str(audio.resolve()),
            )
            legacy_file = Path(directory) / "legacy" / "old.json"
            self.assertEqual(
                resolve_project_path("song.mp3", root, legacy_file, 1),
                str((legacy_file.parent / "song.mp3").resolve()),
            )

    def test_authoritative_lyrics_use_transcript_timing(self):
        words = [
            TimedWord(1.0, 1.4, "wrong"),
            TimedWord(1.5, 1.9, "recognized"),
            TimedWord(2.1, 2.5, "words"),
            TimedWord(2.6, 3.0, "here"),
        ]
        cues = align_lyrics_to_words("Actual sung line\nSecond line", words)
        self.assertEqual([cue.text for cue in cues], ["Actual sung line", "Second line"])
        self.assertEqual((cues[0].start, cues[-1].end), (1.0, 3.0))

    def test_srt_round_trip_and_offset(self):
        cues = [SubtitleCue(1.25, 2.5, "First line"), SubtitleCue(3, 4.125, "Second")]
        text = format_srt(cues)
        self.assertEqual(parse_srt(text), cues)
        shifted = offset_cues(cues, 7)
        self.assertEqual((shifted[0].start, shifted[-1].end), (8.25, 11.125))

    def test_multiline_subtitle_caption(self):
        """Preserve line breaks in a single caption from typed escapes and carriage returns."""
        expected = [SubtitleCue(0, 5, "First line\nSecond line\nThird line")]
        for caption in ("First line\nSecond line\nThird line", r"First line\nSecond line\r\nThird line",
                        "First line\r\nSecond line\rThird line"):
            with self.subTest(caption=caption):
                self.assertEqual(parse_srt(format_srt([SubtitleCue(0, 5, caption)])), expected)
                self.assertEqual(parse_srt(f"1\r\n00:00:00,000 --> 00:00:05,000\r\n{caption}"), expected)

    def test_lyric_alignment_anchors_line_starts_after_recognition_errors(self):
        words = [
            TimedWord(index, index + 0.5, text)
            for index, text in enumerate("The very long winding road take me home".split())
        ]
        cues = align_lyrics_to_words("The road\nTake me home!", words)
        self.assertEqual(cues[1].start, 5)

    def test_lyric_alignment_keeps_repeated_choruses_in_order(self):
        words = [
            TimedWord(index, index + 0.5, text)
            for index, text in enumerate(
                "intro i have heard things rain falls bridge i have seen things rain falls".split()
            )
        ]
        lyrics = "Intro\nI have seen things\nRain falls\nBridge\nI have seen things\nRain falls"
        cues = align_lyrics_to_words(lyrics, words)
        self.assertEqual([cue.start for cue in cues], [0, 1, 5, 7, 8, 12])

    def test_generated_cues_trim_overlaps_and_keep_duplicate_starts(self):
        words = [
            TimedWord(1.0, 1.4, "One"),
            TimedWord(1.1, 1.15, "Two"),
            TimedWord(1.1, 1.5, "Three"),
            TimedWord(1.6, 1.65, "Four"),
            TimedWord(1.7, 2.0, "Five"),
        ]
        expected = [
            SubtitleCue(1.0, 1.1, "One"),
            SubtitleCue(1.1, 1.101, "Two"),
            SubtitleCue(1.101, 1.5, "Three"),
            SubtitleCue(1.6, 1.7, "Four"),
            SubtitleCue(1.7, 2.0, "Five"),
        ]
        for cues in (
            align_lyrics_to_words("One\nTwo\nThree\nFour\nFive", words),
            cues_from_words(words, words_per_cue=1),
        ):
            self.assertEqual(parse_srt(format_srt(cues)), expected)

    def test_validation_rejects_overlap_and_media_overrun(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            validate_cues([SubtitleCue(0, 2, "One"), SubtitleCue(1.5, 3, "Two")])
        with self.assertRaisesRegex(ValueError, "after the soundtrack"):
            validate_cues([SubtitleCue(9, 10.2, "Late")], media_duration=10)

    def test_subtitle_filter_uses_font_and_clamps_size(self):
        value = subtitle_filter("lyrics.srt", "Noto Sans", 500)
        self.assertIn("FontName=Noto Sans", value)
        self.assertIn("FontSize=144", value)
        self.assertIn("Alignment=2", value)

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_title_caption_positions_render_at_selected_alignment(self):
        """Verify all seven positions with the actual FFmpeg/libass renderer."""
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory) / "title.srt"
            srt.write_text(format_srt([SubtitleCue(0, 1, "Example title\nSecond line")]), encoding="utf-8")
            positions = {7: ("left", "top"), 8: ("center", "top"), 9: ("right", "top"),
                         5: ("center", "middle"), 1: ("left", "bottom"),
                         2: ("center", "bottom"), 3: ("right", "bottom")}
            for alignment, (horizontal, vertical) in positions.items():
                with self.subTest(alignment=alignment):
                    result = subprocess.run([
                        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=640x360:d=1",
                        "-vf", subtitle_filter(srt, "DejaVu Sans", 22, alignment), "-frames:v", "1",
                        "-pix_fmt", "gray", "-f", "rawvideo", "-threads", "1", "pipe:1",
                    ], capture_output=True, check=True)
                    frame = np.frombuffer(result.stdout, dtype=np.uint8).reshape(360, 640)
                    y, x = np.where(frame > 100)
                    cx = (x.min() + x.max()) / 2
                    cy = (y.min() + y.max()) / 2
                    if horizontal == "center":
                        self.assertAlmostEqual(cx, 320, delta=4)
                    elif horizontal == "left":
                        self.assertLess(cx, 160)
                    else:
                        self.assertGreater(cx, 480)
                    if vertical == "middle":
                        self.assertAlmostEqual(cy, 180, delta=8)
                    elif vertical == "top":
                        self.assertLess(cy, 140)
                    else:
                        self.assertGreater(cy, 220)

    @patch("modules.music_video.shutil.which", return_value="/usr/bin/ffmpeg")
    @patch("modules.music_video.run_cancellable")
    def test_title_card_delays_retained_scene_audio(self, run, _which):
        """The audio from the video input starts when the title card ends."""
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "titled.mp4"
            prepend_title_card("scenes.mp4", "title.png", output, 7, preserve_audio=True)
        command = run.call_args.args[0]
        self.assertIn("1:a?", command)
        self.assertIn("adelay=7000:all=1", command[command.index("-af") + 1])

    @patch("modules.music_video.shutil.which", return_value="/usr/bin/ffmpeg")
    @patch("modules.music_video.run_cancellable")
    def test_normalization_can_retain_scene_audio(self, run, _which):
        """Normalization can copy the original audio alongside the new video."""
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "normalized.mp4"
            normalize_video_1080p("scenes.mp4", output, preserve_audio=True)
            command = run.call_args.args[0]
            self.assertIn("0:a?", command)
            self.assertEqual(command[command.index("-c:a") + 1], "copy")
            normalize_video_1080p("scenes.mp4", output)
            self.assertNotIn("0:a?", run.call_args.args[0])

    def test_cancellable_process_stops_when_event_is_set(self):
        cancel_event = threading.Event()
        cancel_event.set()
        with self.assertRaises(OperationCancelled):
            run_cancellable(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                cancel_event,
            )


if __name__ == "__main__":
    unittest.main()
