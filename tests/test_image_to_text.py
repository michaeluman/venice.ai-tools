"""Offline checks for Venice vision payloads, model selection, and pricing."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from requests import Response

from modules import image_to_text


def response(data, status=200):
    """Create a Requests response with a fixture body."""
    import json

    result = Response()
    result.status_code = status
    result._content = json.dumps(data).encode("utf-8")
    return result


def model_entry(model_id, *, vision=True, offline=False):
    """Return vision model metadata with a fixture USD token rate."""
    return {
        "id": model_id, "type": "text",
        "model_spec": {
            "name": model_id.title(), "offline": offline, "capabilities": {"supportsVision": vision},
            "pricing": {"input": {"usd": 2, "diem": 3}, "output": {"usd": 5}},
        },
    }


class ImageToTextTests(unittest.TestCase):
    """Exercise the tool without a Venice account or network connection."""

    def setUp(self):
        """Create one small PNG to use for both cost prediction and requests."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.image_path = Path(directory.name) / "fixture.png"
        Image.new("RGB", (64, 96), "steelblue").save(self.image_path)

    def test_vision_model_discovery_filters_catalog_and_reads_usd_rates(self):
        """Offer online vision-capable text models and use their advertised USD prices."""
        with patch.object(image_to_text.requests, "get", return_value=response({"data": [
            model_entry("z-vision"), model_entry("offline", offline=True),
            model_entry("text-only", vision=False), model_entry("a-vision"),
        ]})) as get:
            models = image_to_text.fetch_vision_models(api_key="test-key")
        self.assertEqual(models, [
            image_to_text.VisionModel("a-vision", "A-Vision", 2, 5),
            image_to_text.VisionModel("z-vision", "Z-Vision", 2, 5),
        ])
        self.assertEqual(get.call_args.kwargs["params"], {"type": "text"})

    def test_estimate_only_never_uploads(self):
        """Use the selected model, prompt, image dimensions, and token cap for the estimate."""
        with (
            patch.object(image_to_text, "get_venice_api_key", return_value="test-key"),
            patch.object(image_to_text.requests, "get",
                         return_value=response({"data": [model_entry("other-vision")]})),
            patch.object(image_to_text.requests, "post") as post,
            redirect_stdout(io.StringIO()) as output,
        ):
            exit_code = image_to_text.main([
                str(self.image_path), "--model", "other-vision", "--prompt", "Test",
                "--max-tokens", "100", "--estimate-only",
            ])
        self.assertEqual(exit_code, 0)
        self.assertIn("$0.000526 USD", output.getvalue())
        self.assertIn("~13 input tokens", output.getvalue())
        post.assert_not_called()

    def test_cli_sends_selected_model_and_prints_only_description_to_stdout(self):
        """Build one chat message with the selected model and original local image bytes."""
        answer = {
            "choices": [{"message": {"content": "A blue rectangle."}, "finish_reason": "length"}],
            "cost": {"usd": 0.0003, "diem": 0},
        }
        with (
            patch.object(image_to_text, "get_venice_api_key", return_value="test-key"),
            patch.object(image_to_text.requests, "get",
                         return_value=response({"data": [model_entry("other-vision")]})),
            patch.object(image_to_text.requests, "post", return_value=response(answer)) as post,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as status,
        ):
            exit_code = image_to_text.main([
                str(self.image_path), "--model", "other-vision", "--prompt", "Name the color.",
                "--max-tokens", "700",
            ])
        self.assertEqual(exit_code, 0)
        self.assertEqual(output.getvalue(), "A blue rectangle.\n")
        self.assertIn("Estimated cost", status.getvalue())
        self.assertIn("Venice reported: $0.000300 USD", status.getvalue())
        self.assertIn("token limit", status.getvalue())
        self.assertTrue(post.call_args.args[0].endswith("/chat/completions"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "other-vision")
        self.assertEqual(payload["max_completion_tokens"], 700)
        self.assertEqual(payload["messages"], [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Name the color."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,"
                                                    + base64.b64encode(self.image_path.read_bytes()).decode("ascii")}},
            ],
        }])

    def test_default_model_and_service_error(self):
        """Report Venice's reason for a failed request without silently changing models."""
        image = image_to_text.load_image(self.image_path)
        with patch.object(image_to_text.requests, "post",
                          return_value=response({"error": "Unsupported image"}, 400)) as post:
            with self.assertRaisesRegex(image_to_text.ImageToTextError, r"HTTP 400.*Unsupported image"):
                image_to_text.describe_image(image, api_key="test-key")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "venice-uncensored-1-2")

    def test_missing_rates_and_invalid_image(self):
        """Handle missing model prices and reject unreadable local images."""
        model = image_to_text.VisionModel("vision-model", "Vision Model")
        image = image_to_text.load_image(self.image_path)
        self.assertIsNone(image_to_text.estimate_cost(model, image))
        self.image_path.write_bytes(b"not an image")
        with self.assertRaisesRegex(ValueError, "Cannot decode image"):
            image_to_text.load_image(self.image_path)
