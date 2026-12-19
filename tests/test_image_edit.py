"""Regression tests for image edit requests, sequential revisions, and CLI exports."""

import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from modules.image_edit import EditImage, EditSession, ImageEditError, fetch_edit_models, main


def make_image(color):
    """Return a valid 128 × 128 PNG with distinguishable pixel data."""
    buffer = io.BytesIO()
    Image.new("RGB", (128, 128), color).save(buffer, format="PNG")
    return EditImage.from_bytes(buffer.getvalue())


class ImageEditTests(unittest.TestCase):
    """Verify that every successful request advances the source and retains its history."""

    def test_revision_history_preserves_branches(self):
        """Undo, redo and alternate edits retain their actual parent revisions."""
        original, first, second, alternate = [make_image(color) for color in ("white", "red", "blue", "green")]
        session = EditSession(original)
        session.add(first, "Make it red", "test-edit")
        session.add(second, "Make it blue", "test-edit")
        session.undo()
        self.assertEqual(session.current.image, first)
        session.redo()
        self.assertEqual(session.current.image, second)
        session.undo()
        session.add(alternate, "Make it green", "test-edit")
        self.assertEqual(session.current.parent, 1)
        self.assertEqual(session.revisions[2].image, second)
        self.assertFalse(session.can_redo)
        session.select(0)
        self.assertEqual(session.current.image, original)

    @patch("modules.image_edit.requests.get")
    def test_live_model_metadata(self, get):
        """Read inpaint pricing and model-specific output constraints from the catalog."""
        get.return_value.json.return_value = {"data": [{
            "id": "test-edit", "type": "inpaint", "model_spec": {
                "name": "Test Editor", "privacy": "private",
                "pricing": {"inpaint": {"usd": 0.04}, "resolutions": {"2K": {"usd": 0.10}}},
                "constraints": {"resolutions": ["1K", "2K"], "aspectRatios": ["auto", "16:9"]},
            },
        }]}
        model, = fetch_edit_models(api_key="test")
        self.assertEqual(get.call_args.kwargs["params"], {"type": "inpaint"})
        self.assertEqual(model.base_price(), 0.04)
        self.assertEqual(model.base_price("2K"), 0.10)
        self.assertEqual(model.aspect_ratios, ("auto", "16:9"))

    def test_cli_chains_images_and_keeps_last_success_on_failure(self):
        """Use actual API payloads and preserve a completed image after an HTTP error."""
        original, first, second = [make_image(color) for color in ("white", "red", "blue")]
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "input.png"
            output_path = Path(directory) / "output.png"
            original.save(input_path)
            responses = [
                Mock(ok=True, content=first.data),
                Mock(ok=True, content=second.data),
                Mock(ok=False, status_code=503, text="Try again"),
            ]
            with (patch("modules.image_edit.requests.post", side_effect=responses) as post,
                  patch("modules.image_edit.get_venice_api_key", return_value="test"),
                  patch("sys.stdout", new_callable=io.StringIO),
                  patch("sys.stderr", new_callable=io.StringIO)):
                status = main([
                    "--input", str(input_path), "--output", str(output_path),
                    "--prompt", "Red", "--prompt", "Blue", "--prompt", "Green",
                ])
            self.assertEqual(status, 1)
            for call, source in zip(post.call_args_list, (original, first, second)):
                payload = call.kwargs["json"]
                self.assertEqual(base64.b64decode(payload["image"]), source.data)
                self.assertEqual(payload["model"], "firered-image-edit")
                self.assertEqual(payload["output_format"], "png")
                self.assertTrue(call.args[0].endswith("/image/edit"))
            self.assertEqual(EditImage.from_file(input_path), original)
            self.assertEqual(EditImage.from_file(output_path), second)

    @patch("modules.image_edit.requests.post")
    def test_invalid_response_is_rejected(self, post):
        """Never admit a success-coded error document into the image history."""
        from modules.image_edit import edit_image

        post.return_value = Mock(ok=True, content=b'{"error":"not an image"}')
        with self.assertRaises(ImageEditError):
            edit_image(make_image("white"), "Change the sky", api_key="test")


if __name__ == "__main__":
    unittest.main()
