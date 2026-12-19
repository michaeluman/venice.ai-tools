"""Tests for video-project creation, planning, and prompt composition."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules.video_project import (
    Character,
    Scene,
    build_scene_prompt,
    create_project_document,
    load_characters,
    misplaced_project_assets,
    mux_project_audio,
    new_project_paths,
    organize_project_document,
    plan_scene_durations,
    probe_video_duration,
    project_slug,
    save_characters,
    scene_duration_matches,
)


class VideoProjectTests(unittest.TestCase):
    """Exercise the data and media helpers shared by the project editor."""

    def test_create_project_organizes_loose_assets_without_overwriting(self):
        """Keep existing files, move loose assets, and save remapped paths."""
        with tempfile.TemporaryDirectory() as parent:
            paths, project_file = new_project_paths(parent, "Northern Lights")
            paths.images.mkdir(parents=True)
            (paths.images / "title.png").write_bytes(b"existing")
            source = paths.root / "title.png"
            source.write_bytes(b"selected")
            (paths.root / "lyrics.txt").write_text("First line", encoding="utf-8")
            (paths.root / "notes.json").write_text("{}", encoding="utf-8")
            (paths.root / "Northern-Lights-scene-1.mp4").touch()
            payload = {"audio_path": "", "starting_image_path": str(source),
                       "music_video": {"title_image_path": str(source)}}

            self.assertEqual(create_project_document(paths, project_file, payload, organize_assets=True), [])

            self.assertFalse(source.exists())
            self.assertEqual((paths.images / "title.png").read_bytes(), b"existing")
            self.assertEqual((paths.images / "title-2.png").read_bytes(), b"selected")
            self.assertTrue((paths.metadata / "lyrics.txt").is_file())
            self.assertTrue((paths.metadata / "notes.json").is_file())
            self.assertTrue((paths.scenes / "Northern-Lights-scene-1.mp4").is_file())
            saved = json.loads(project_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["starting_image_path"], "images/title-2.png")
            self.assertEqual(saved["music_video"]["title_image_path"], "images/title-2.png")
            with self.assertRaises(FileExistsError):
                new_project_paths(parent, "Northern Lights")

    def test_failed_project_publication_preserves_original_assets(self):
        """Keep originals even if another writer has already created the manifest."""
        with tempfile.TemporaryDirectory() as parent:
            paths, project_file = new_project_paths(parent, "Overlap")
            paths.root.mkdir()
            source = paths.root / "lyrics.txt"
            source.write_text("First line", encoding="utf-8")
            project_file.write_text("{}", encoding="utf-8")
            payload = {"audio_path": "", "starting_image_path": "",
                       "music_video": {"title_image_path": ""}}

            with self.assertRaises(FileExistsError):
                create_project_document(paths, project_file, payload, organize_assets=True)

            self.assertEqual(set(paths.root.iterdir()), {source, project_file})
            self.assertEqual(project_file.read_text(encoding="utf-8"), "{}")
            self.assertEqual(source.read_text(encoding="utf-8"), "First line")

    def test_organize_existing_project_updates_legacy_paths_without_overwriting(self):
        """Move selected files, retain other projects, and preserve legacy references."""
        with tempfile.TemporaryDirectory() as parent:
            paths, project_file = new_project_paths(parent, "Existing")
            paths.create()
            source = paths.root / "song.wav"
            lyrics = paths.audio / "lyrics.txt"
            subtitles = paths.output / "Existing.srt"
            image = paths.root / "cover.png"
            notes = paths.root / "story.md"
            for path in (source, lyrics, subtitles, image, notes):
                path.write_text(path.name, encoding="utf-8")
            (paths.metadata / "Existing.srt").write_text("existing subtitles", encoding="utf-8")
            nested = paths.root / "Other"
            nested.mkdir()
            (nested / "other.venice-video-project.json").write_text("{}", encoding="utf-8")
            (nested / "song.wav").touch()
            (paths.temporary / "scratch.wav").touch()
            project_data = {"project_name": "Existing", "scenes": [{}], "audio_path": "song.wav",
                            "starting_image_path": str(image), "music_video": {"lyrics_path": "audio/lyrics.txt",
                            "srt_path": "video/output/Existing.srt"}, "custom": {"keep": True}}
            project_file.write_text(json.dumps(project_data), encoding="utf-8")
            candidates = misplaced_project_assets(paths, project_file)
            self.assertEqual(candidates, {source: paths.audio, lyrics: paths.metadata, subtitles: paths.metadata,
                                          image: paths.images, notes: paths.metadata})
            del candidates[notes]
            candidates[image] = paths.metadata
            updated, moved, remaining = organize_project_document(paths, project_file, project_data, candidates)
            self.assertEqual(remaining, [])
            self.assertEqual(len(moved), 4)
            self.assertTrue(notes.is_file())
            self.assertTrue((nested / "song.wav").is_file())
            self.assertTrue((paths.temporary / "scratch.wav").is_file())
            self.assertEqual(updated["audio_path"], "audio/song.wav")
            self.assertEqual(updated["starting_image_path"], "metadata/cover.png")
            self.assertEqual(updated["music_video"]["lyrics_path"], "metadata/lyrics.txt")
            self.assertEqual(updated["music_video"]["srt_path"], "metadata/Existing-2.srt")
            self.assertEqual((paths.metadata / "Existing.srt").read_text(), "existing subtitles")
            self.assertEqual(json.loads(project_file.read_text()), updated)
            self.assertEqual(updated["custom"], project_data["custom"])
            self.assertFalse(source.exists())

    def test_failed_existing_project_save_keeps_originals(self):
        """Rollback new copies and folders if publishing updated paths fails."""
        with tempfile.TemporaryDirectory() as parent:
            paths, project_file = new_project_paths(parent, "Existing")
            paths.root.mkdir()
            source = paths.root / "song.wav"
            source.touch()
            data = {"audio_path": "song.wav"}
            project_file.write_text(json.dumps(data), encoding="utf-8")
            with patch("modules.video_project.save_project", side_effect=OSError("Cannot save")):
                with self.assertRaises(OSError):
                    organize_project_document(paths, project_file, data, {source: paths.audio})
            self.assertEqual(set(paths.root.iterdir()), {source, project_file})
            self.assertEqual(json.loads(project_file.read_text()), data)

    def test_audio_duration_plan(self):
        cases = {
            5.1: [10],
            10: [10],
            10.1: [15],
            15: [15],
            15.1: [30],
            30: [30],
            31: [30, 10],
            44.9: [30, 15],
            45.1: [30, 30],
            61: [30, 30, 10],
        }
        for duration, expected in cases.items():
            with self.subTest(duration=duration):
                self.assertEqual(plan_scene_durations(duration), expected)

    def test_audio_duration_plan_with_model_lengths(self):
        """Image models can plan a soundtrack using clips shorter than 30 seconds."""
        self.assertEqual(plan_scene_durations(12, (2, 5)), [5, 5, 2])
        self.assertEqual(plan_scene_durations(2.1, (2, 5)), [5])

    def test_project_slug(self):
        self.assertEqual(project_slug(" Tides of Hate! "), "Tides-of-Hate")
        with self.assertRaises(ValueError):
            project_slug("!!!")

    def test_character_round_trip(self):
        """Preserve characters whose previous reference images are unavailable."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "characters.json"
            characters = [Character("Mara", "Red coat", str(root / "missing.png"))]
            save_characters(characters, path)
            self.assertEqual(load_characters(path), characters)

    def test_character_images_are_copied_into_portable_library(self):
        """Keep independent references even when source filenames match."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first" / "portrait.png"
            second = root / "second" / "portrait.png"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_bytes(b"first character")
            second.write_bytes(b"second character")
            path = root / "library" / "characters.json"
            characters = [Character("Mara", "Red coat", str(first)),
                          Character("Silas", "Blue coat", str(second)),
                          Character("Ada")]

            saved = save_characters(characters, path)
            images = path.parent / "images"
            records = json.loads(path.read_text())
            self.assertEqual([record["image_path"] for record in records],
                             ["images/portrait.png", "images/portrait-2.png", ""])
            self.assertEqual(Path(saved[0].image_path).read_bytes(), first.read_bytes())
            self.assertEqual(Path(saved[1].image_path).read_bytes(), second.read_bytes())
            self.assertEqual(load_characters(path), saved)
            save_characters(characters, path)
            self.assertEqual(len(list(images.iterdir())), 2)

            first.unlink()
            second.unlink()
            moved = path.parent.rename(root / "moved-library")
            loaded = load_characters(moved / path.name)
            self.assertEqual(Path(loaded[0].image_path).parent, moved / "images")
            self.assertEqual(Path(loaded[0].image_path).read_bytes(), b"first character")
            self.assertEqual(Path(loaded[1].image_path).read_bytes(), b"second character")
            self.assertEqual(loaded[2], Character("Ada"))

    def test_character_library_imports_legacy_reference_images(self):
        """Migrate existing absolute image references and preserve missing ones."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "mara.png"
            source.write_bytes(b"legacy portrait")
            missing = root / "missing.png"
            path = root / "library" / "characters.json"
            path.parent.mkdir()
            path.write_text(json.dumps([
                {"name": "Mara", "description": "Red coat", "image_path": str(source)},
                {"name": "Silas", "image_path": str(missing)},
            ]))

            loaded = load_characters(path)
            records = json.loads(path.read_text())
            self.assertEqual(records[0]["image_path"], "images/mara.png")
            self.assertEqual(records[1]["image_path"], str(missing))
            copied = path.parent / records[0]["image_path"]
            self.assertEqual(Path(loaded[0].image_path), copied)
            self.assertEqual(copied.read_bytes(), source.read_bytes())
            self.assertEqual(load_characters(path), loaded)

    def test_character_image_import_failure_preserves_saved_library(self):
        """A failed copy leaves the previously saved characters available for retry."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "mara.png"
            source.write_bytes(b"portrait")
            path = root / "library" / "characters.json"
            original = [Character("Ada")]
            save_characters(original, path)

            updated = [*original, Character("Mara", image_path=str(source))]
            with patch("modules.video_project._copy_new_file", side_effect=OSError("copy failed")):
                with self.assertRaisesRegex(OSError, "copy failed"):
                    save_characters(updated, path)
            self.assertEqual(load_characters(path), original)
            self.assertEqual(save_characters(updated, path), load_characters(path))

    def test_scene_prompt_contains_style_and_reference_tag(self):
        prompt = build_scene_prompt(
            "Neo-noir, anamorphic lens",
            Scene(2, 30, "Mara crosses the flooded street.", ["Mara"]),
            [Character("Mara", "Red coat", "/images/mara.png")],
            "seedance-2-5-reference-to-video-basic",
        )
        self.assertIn("OVERALL VIDEO STYLE", prompt)
        self.assertIn("<Image 1>", prompt)
        self.assertIn("SCENE 2 (30 seconds)", prompt)

    def test_scene_duration_match_uses_one_second_tolerance(self):
        self.assertTrue(scene_duration_matches(29.04, 30))
        self.assertTrue(scene_duration_matches(30.99, 30))
        self.assertFalse(scene_duration_matches(28.99, 30))
        self.assertFalse(scene_duration_matches(31.01, 30))

    @patch("modules.video_project.subprocess.run")
    @patch("modules.video_project.shutil.which", return_value="/usr/bin/ffprobe")
    def test_probe_video_duration_requires_video_stream(self, _which, run):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scene.mp4"
            path.touch()
            run.return_value = SimpleNamespace(
                returncode=0,
                stdout='{"format":{"duration":"30.023"},"streams":[{"codec_type":"video"}]}',
                stderr="",
            )
            self.assertEqual(probe_video_duration(path), 30.023)
            run.return_value = SimpleNamespace(
                returncode=0,
                stdout='{"format":{"duration":"30.023"},"streams":[{"codec_type":"audio"}]}',
                stderr="",
            )
            with self.assertRaisesRegex(ValueError, "no video stream"):
                probe_video_duration(path)

    @patch("modules.video_project.media_has_audio", return_value=False)
    @patch("modules.video_project.probe_audio_duration", return_value=120.0)
    @patch("modules.video_project.subprocess.run")
    @patch("modules.video_project.shutil.which", return_value="/usr/bin/ffmpeg")
    def test_mux_can_delay_original_audio_for_title_card(self, _which, run, _duration, _has_audio):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "input.mp4"
            audio_path = Path(directory) / "song.mp3"
            output_path = Path(directory) / "output.mp4"
            input_path.touch()
            audio_path.touch()
            def complete(_command, **_kwargs):
                output_path.write_bytes(b"created")
                return SimpleNamespace(returncode=0, stderr="")

            run.side_effect = complete
            mux_project_audio(input_path, output_path, audio_path, True, audio_delay_seconds=7)
            command = run.call_args.args[0]
            self.assertIn("[1:a:0]adelay=7000:all=1[audio]", command)
            self.assertIn("127.000000", command)


if __name__ == "__main__":
    unittest.main()
