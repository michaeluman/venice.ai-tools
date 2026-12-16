"""Regression tests for the Project Builder's Image-to-video scene chain."""

import base64
import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PySide6.QtGui import QImage
except ImportError:
    QImage = None


@unittest.skipUnless(QImage and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "requires PySide6 and FFmpeg")
class ImageToVideoProjectTests(unittest.TestCase):
    """Exercise Venice request payloads and restart behavior with real frames."""

    def test_resume_uses_last_frame_of_validated_predecessor(self):
        """A failed scene resumes from its predecessor and rebuilds its suffix."""
        self._verify_resume(supply_starting_image=True)

    def test_blank_starting_image_is_generated_and_reused(self):
        """Generate one opening image, reuse it on resume, and refresh it after an edit."""
        self._verify_resume(supply_starting_image=False)

    def _verify_resume(self, supply_starting_image):
        script = Path(__file__).resolve().parents[1] / "venice-ai-video-project.py"
        spec = importlib.util.spec_from_file_location("test_video_project_app", script)
        project = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(project)
        model = project.video.VideoModelOption("test-i2v", "Test Image-to-video", durations=("2s",))
        character = project.Character("Mara", "Wears a red coat", "unused-reference.png")
        scenes = [project.Scene(n, 2, f"Action {n}", [character.name]) for n in range(1, 4)]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = project.ProjectPaths(root / "project").create()
            opening = root / "opening.png"
            image = QImage(64, 64, QImage.Format_RGB32)
            image.fill(0xFF000000)
            self.assertTrue(image.save(str(opening)))
            clip = root / "generated.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=red:s=64x64:r=25:d=1.8",
                    "-f", "lavfi", "-i", "color=blue:s=64x64:r=25:d=0.2",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                    "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(clip),
                ],
                check=True,
            )

            def run(expected_reuse, expected_submissions, quote_count, fail_scene=None, generate_opening=False):
                worker = project.ProjectGenerationWorker(
                    "unused", scenes, [character], "Low-key lighting", paths, "test", "", True,
                    model, "image", None, "16:9",
                    starting_image=str(opening) if supply_starting_image else "",
                )
                ready, submissions, quotes, failures, finished, image_requests = [], [], [], [], [], []
                worker.scene_ready.connect(lambda *args: ready.append(args))
                worker.failed.connect(failures.append)
                worker.finished.connect(finished.append)

                def post_json(url, payload):
                    if url == project.IMAGE_GENERATE_URL:
                        self.assertFalse(quotes or submissions)
                        image_requests.append(payload)
                        encoded_png = base64.b64encode(opening.read_bytes()).decode("ascii")
                        return {"images": [encoded_png]}
                    if url == project.video.VIDEO_QUOTE_URL:
                        quotes.append(payload)
                        return {"quote": 0.1}
                    self.assertEqual(url, project.video.VIDEO_QUEUE_URL)
                    submissions.append(payload)
                    return {"queue_id": "mock-job"}

                def complete(*, output_path, segment, **_):
                    if segment.number == fail_scene:
                        output_path.write_bytes(b"incomplete")
                        raise RuntimeError("simulated interruption")
                    shutil.copyfile(clip, output_path)

                with (
                    patch.object(worker, "post_json", side_effect=post_json),
                    patch.object(worker, "poll_video_job", side_effect=complete),
                    patch.object(worker, "stitch_segments"),
                    patch.object(project, "normalize_video_1080p"),
                    patch.object(project, "mux_project_audio", side_effect=lambda *_args, **_: shutil.copyfile(clip, worker.output_file)),
                ):
                    worker.run()
                if fail_scene is None:
                    self.assertEqual(failures, [])
                    self.assertEqual(finished, [str(worker.output_file)])
                else:
                    self.assertEqual(failures, ["RuntimeError: simulated interruption"])
                self.assertEqual([number for number, _, reused, _ in ready if reused], expected_reuse)
                self.assertEqual(len(submissions), len(expected_submissions))
                self.assertEqual(len(quotes), quote_count)
                self.assertEqual(len(image_requests), int(generate_opening))
                if generate_opening:
                    request = image_requests[0]
                    self.assertIn(scenes[0].prompt, request["prompt"])
                    self.assertIn("Low-key lighting", request["prompt"])
                    self.assertIn(character.description, request["prompt"])
                    self.assertEqual((request["width"], request["height"]), (1024, 576))
                for number, payload in zip(expected_submissions, submissions):
                    self.assertIn(character.description, payload["prompt"])
                    self.assertNotIn("@Image", payload["prompt"])
                    self.assertNotIn("reference_image_urls", payload)
                    frame = base64.b64decode(payload["image_url"].split(",", 1)[1])
                    if number == 1:
                        self.assertEqual(frame, opening.read_bytes())
                    else:
                        pixel = QImage.fromData(frame).pixelColor(0, 0)
                        # Only the final 0.2 seconds are blue.
                        self.assertGreater(pixel.blue(), 220)
                        self.assertLess(pixel.red(), 30)
                return {number: Path(path) for number, path, _, _ in ready}

            interrupted = run([], [1, 2], 3, fail_scene=2, generate_opening=not supply_starting_image)
            self.assertEqual(list(interrupted), [1])
            self.assertEqual(list(paths.scenes.rglob("*.mp4")), [interrupted[1]])
            completed = run([1], [2, 3], 2)
            run([1, 2, 3], [], 0)
            completed[2].unlink()
            rebuilt = run([1], [2, 3], 2)
            self.assertNotEqual(rebuilt[3], completed[3])
            if not supply_starting_image:
                scenes[0].prompt = "A different opening composition"
                run([], [1, 2, 3], 3, generate_opening=True)
                self.assertEqual(len(list(paths.images.glob("*-generated-starting-image-*.png"))), 2)
