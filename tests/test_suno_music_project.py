"""Regression tests for portable Suno projects, download consent and paid-request retries."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

if not importlib.util.find_spec("mcp") or not importlib.util.find_spec("httpx2"):
    raise unittest.SkipTest("Install requirements-suno.txt to test Suno projects.")

from modules.suno_music_project import DEFAULT_DRAFT, MusicProject, generation_arguments, run_generation
from modules.music_video import OperationCancelled
from modules.suno_mcp import SunoAuthorization, open_authorization_browser
from modules.venice_songwriting import SongwritingModel, fetch_songwriting_models, generate_songwriting, parse_songwriting


class AuthorizationTests(unittest.IsolatedAsyncioTestCase):
    """Verify browser routing and cancellation without contacting Suno."""

    def test_selected_chrome_profile_is_used(self):
        """Pass the saved profile directory to Chrome even when another browser is default."""
        with patch("modules.suno_mcp.authorization_chrome_profile", return_value="Profile 1"), \
             patch("modules.suno_mcp.chrome_profiles", return_value={"Profile 1": "Music"}), \
             patch("modules.suno_mcp.shutil.which", return_value="/usr/bin/google-chrome"), \
             patch("modules.suno_mcp.subprocess.Popen") as launch:
            self.assertTrue(open_authorization_browser("https://example.test/authorize"))
        self.assertEqual(launch.call_args.args[0], ["/usr/bin/google-chrome", "--profile-directory=Profile 1",
                                                   "--new-window", "https://example.test/authorize"])

    async def test_cancel_authorization_releases_callback(self):
        """Cancel a pending browser login and release its local server."""
        cancel = threading.Event()
        authorization = SunoAuthorization(open_browser=lambda _url: True, cancel=cancel)
        with patch("modules.suno_mcp.CALLBACK_PORT", 0):
            await authorization.redirect("https://example.test/authorize?state=test")
        try:
            cancel.set()
            with self.assertRaises(OperationCancelled):
                await authorization.callback()
        finally:
            authorization.close()
        self.assertEqual(authorization.server.socket.fileno(), -1)
        self.assertFalse(authorization.thread.is_alive())


class SongwritingTests(unittest.TestCase):
    """Exercise Venice songwriting and model selection without spending credits."""

    def test_text_model_discovery(self):
        """Keep online text models and retain their structured-output capability."""
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [
            {"type": "text", "id": "another-model"},
            {"type": "image", "id": "image-model"},
            {"type": "text", "id": "offline-model", "model_spec": {"offline": True}},
            {"type": "text", "id": "default-model", "model_spec": {
                "traits": ["default"], "capabilities": {"supportsResponseSchema": True}}},
        ]})
        with patch("modules.venice_songwriting.requests.get", return_value=response) as get:
            models = fetch_songwriting_models("test-key")
        self.assertEqual([model.id for model in models], ["default-model", "another-model"])
        self.assertTrue(models[0].supports_schema)
        self.assertFalse(models[1].supports_schema)
        self.assertEqual(get.call_args.kwargs["params"], {"type": "text"})

    def test_custom_model_songwriting(self):
        """Use the selected model and support both schema and plain JSON responses."""
        expected = {"lyrics": "[Verse]\nSing the light", "style": "Progressive rock, 90 BPM"}
        for schema in (True, False):
            with self.subTest(schema=schema):
                response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
                    "choices": [{"message": {"content": f"```json\n{json.dumps(expected)}\n```"}}]})
                with patch("modules.venice_songwriting.requests.post", return_value=response) as post:
                    result = generate_songwriting("test-key", SongwritingModel("chosen-model", "Chosen", schema),
                                                  {**DEFAULT_DRAFT, "description": "A song about the northern lights"})
                self.assertEqual(result, expected)
                payload = post.call_args.kwargs["json"]
                self.assertEqual(payload["model"], "chosen-model")
                self.assertEqual("response_format" in payload, schema)
                if schema:
                    response_format = payload["response_format"]
                    self.assertEqual(response_format["type"], "json_schema")
                    self.assertEqual(response_format["json_schema"]["name"], "song_draft")
                    self.assertEqual(response_format["json_schema"]["schema"]["required"], ["lyrics", "style"])
                self.assertIn("northern lights", payload["messages"][1]["content"])

    def test_venice_error_reports_response_details(self):
        """Report the API's validation message alongside its HTTP status."""
        response = requests.Response()
        response.status_code = 400
        response._content = b'{"error":"Invalid response schema"}'
        with patch("modules.venice_songwriting.requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "HTTP 400: Invalid response schema"):
                generate_songwriting("test-key", SongwritingModel("chosen-model", "Chosen", True),
                                     {**DEFAULT_DRAFT, "description": "A song about the northern lights"})

    def test_songwriting_validation(self):
        """Reject incomplete or oversized responses, while supporting instrumentals."""
        with self.assertRaises(ValueError):
            parse_songwriting('{"lyrics":"a verse"}')
        with self.assertRaises(ValueError):
            parse_songwriting(json.dumps({"lyrics": "a verse", "style": "x" * 1001}))
        with self.assertRaises(ValueError):
            parse_songwriting('{"lyrics":"", "style":"instrumental jazz"}')
        self.assertEqual(parse_songwriting('{"lyrics":"", "style":"instrumental jazz"}', True),
                         {"lyrics": "", "style": "instrumental jazz"})


class MockSuno:
    """Emulate the documented Suno MCP responses without spending credits."""

    def __init__(self, fail_first=False):
        self.calls = []
        self.fail_first = fail_first

    async def call_tool(self, name, arguments, **_kwargs):
        """Return structured JSON and require consent to unlock a take."""
        self.calls.append((name, dict(arguments)))
        if name == "audio-create":
            if self.fail_first:
                self.fail_first = False
                raise TimeoutError("The connection was interrupted after submission.")
            data = {"id": "clip-one", "clip_ids": ["clip-one", "clip-two"]}
        elif name == "audio-wait":
            data = {"clips": [{"id": item, "title": "Test Song", "status": "complete", "duration": 90}
                              for item in arguments["ids"]]}
        elif name == "audio-download":
            data = {"url": "https://example.test/audio"} if arguments.get("confirm") else {"status": "requires_credit"}
        else:
            raise AssertionError(f"Unexpected Suno request: {name}")
        return SimpleNamespace(structured_content=data, is_error=False, content=[])

    @asynccontextmanager
    async def connect(self, **_kwargs):
        """Provide an asynchronous context equivalent to an authenticated MCP session."""
        yield self


async def fake_fetch(_url, destination, format, _cancel):
    """Produce a small file with an audio signature for the filesystem tests."""
    header = b"RIFF0000WAVE" if format == "wav" else b"ID3\0\0\0\0\0\0\0\0\0"
    destination.write_bytes(header + b"audio test")


class MusicProjectTests(unittest.IsolatedAsyncioTestCase):
    """Exercise project and recovery behavior without connecting to Suno."""

    def setUp(self):
        """Prepare a temporary project and a realistic simple-mode form."""
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.project = MusicProject.create(self.directory.name, "Northern Lights")
        self.draft = {**DEFAULT_DRAFT, "description": "An atmospheric progressive rock song", "title": "Northern Lights"}

    def test_project_and_draft_round_trip(self):
        """Save and reopen a portable project including the exact song input."""
        record = self.project.new_generation(self.draft)
        reopened = MusicProject.load(self.project.file)
        self.assertEqual(reopened.data["output_directory"], ".")
        self.assertEqual(reopened.data["draft"], self.draft)
        self.assertEqual(reopened.data["generations"][0]["request"], record["request"])
        self.assertTrue(reopened.paths.audio.is_dir())
        self.assertTrue(reopened.paths.metadata.is_dir())
        with self.assertRaises(FileExistsError):
            MusicProject.create(self.directory.name, "Northern Lights")

    def test_custom_mode_has_lyrics_and_style(self):
        """Keep the mutually exclusive Suno input modes valid."""
        args = generation_arguments({**self.draft, "mode": "custom", "lyrics": "Sing the light",
                                     "style": "progressive rock", "duration": 120})
        self.assertNotIn("description", args)
        self.assertEqual(args["lyrics"], "Sing the light")
        self.assertEqual(args["style"], "progressive rock")
        self.assertEqual(args["duration"], 120)

    def test_songwriting_source_is_saved_locally(self):
        """Preserve the Venice prompt and model in history without sending them to Suno."""
        source = {"model": "text-model", "prompt": "A song about the northern lights"}
        draft = {**self.draft, "mode": "custom", "lyrics": "Sing the light", "style": "Progressive rock",
                 "venice_model": "text-model", "songwriting": source}
        record = self.project.new_generation(draft)
        self.assertEqual(record["songwriting"], source)
        self.assertNotIn("songwriting", record["request"])
        self.assertNotIn("description", record["request"])
        self.assertNotIn("venice_model", record["request"])
        reopened = MusicProject.load(self.project.file)
        self.assertEqual(reopened.data["draft"], draft)
        self.assertEqual(reopened.data["generations"][0]["songwriting"], source)

    def test_lyrics_exports_follow_draft_and_generation(self):
        """Export subtitle-ready UTF-8 lyrics while preserving every submitted version."""
        lyrics = "[Verse]\nÉcoute la lumière\n\n[Chorus]\nSing the light"
        self.draft.update(mode="custom", lyrics=lyrics)
        self.project.data["draft"] = self.draft.copy()
        self.project.save()
        canonical = self.project.paths.metadata / "lyrics.txt"
        self.assertEqual(canonical.read_text(encoding="utf-8"), "Écoute la lumière\n\nSing the light\n")
        first = self.project.new_generation(self.draft)
        first_export = self.project.paths.root / first["lyrics_path"]
        self.assertEqual(first_export.read_text(encoding="utf-8"), canonical.read_text(encoding="utf-8"))
        self.assertEqual(first["request"]["lyrics"], lyrics)

        self.draft["lyrics"] = "[Verse]\nA new song"
        second = self.project.new_generation(self.draft)
        second_export = self.project.paths.root / second["lyrics_path"]
        self.assertEqual(canonical.read_text(encoding="utf-8"), "A new song\n")
        self.assertEqual(second_export.read_text(encoding="utf-8"), "A new song\n")
        self.assertEqual(first_export.read_text(encoding="utf-8"), "Écoute la lumière\n\nSing the light\n")

        instrumental = self.project.new_generation({**self.draft, "instrumental": True})
        self.assertNotIn("lyrics_path", instrumental)
        self.assertEqual(canonical.read_text(encoding="utf-8"), "A new song\n")

    def test_open_older_project_backfills_lyrics(self):
        """Make lyrics from older JSON-only projects available to the video editor."""
        self.draft.update(mode="custom", lyrics="[Verse]\nExisting lyrics")
        self.project.data["draft"] = self.draft.copy()
        self.project.file.write_text(json.dumps(self.project.data), encoding="utf-8")
        reopened = MusicProject.load(self.project.file)
        exported = reopened.paths.root / reopened.data["lyrics_export"]["path"]
        self.assertEqual(exported.read_text(encoding="utf-8"), "Existing lyrics\n")

    def test_lyrics_export_preserves_external_edits(self):
        """Avoid overwriting lyrics files that were created or edited by a video project."""
        original = self.project.paths.metadata / "lyrics.txt"
        original.write_text("Existing video lyrics\n", encoding="utf-8")
        self.draft.update(mode="custom", lyrics="First version")
        self.project.data["draft"] = self.draft.copy()
        self.project.save()
        exported = self.project.paths.root / self.project.data["lyrics_export"]["path"]
        self.assertNotEqual(exported, original)
        self.assertEqual(original.read_text(encoding="utf-8"), "Existing video lyrics\n")
        exported.write_text("Edited video lyrics\n", encoding="utf-8")
        self.project.data["draft"]["lyrics"] = "Second version"
        self.project.save()
        latest = self.project.paths.root / self.project.data["lyrics_export"]["path"]
        self.assertEqual(exported.read_text(encoding="utf-8"), "Edited video lyrics\n")
        self.assertEqual(latest.read_text(encoding="utf-8"), "Second version\n")

    async def test_generation_recovers_after_interrupted_submit(self):
        """Resume the same idempotency key and preserve both downloaded takes."""
        record = self.project.new_generation(self.draft)
        mock = MockSuno(fail_first=True)
        approved = []

        def approve(title, format):
            approved.append((title, format))
            return True

        with patch("modules.suno_music_project.connect_suno", mock.connect), \
                patch("modules.suno_music_project.fetch_audio", fake_fetch):
            await run_generation(self.project, record, threading.Event(), approve, lambda _message: None)
            self.assertEqual(record["status"], "interrupted")
            self.assertFalse(record["clips"])
            reopened = MusicProject.load(self.project.file)
            saved = reopened.data["generations"][0]
            await run_generation(reopened, saved, threading.Event(), approve, lambda _message: None)
            self.assertEqual(saved["status"], "complete")
            submissions = [args for name, args in mock.calls if name == "audio-create"]
            self.assertEqual(len(submissions), 2)
            self.assertEqual(submissions[0], submissions[1])
            for clip in saved["clips"]:
                relative = clip["outputs"]["mp3"]["path"]
                self.assertTrue(relative.startswith("audio/"))
                self.assertTrue(reopened.resolve_output(relative).is_file())
            self.assertEqual(len(approved), 2)
            call_count = len(mock.calls)
            await run_generation(reopened, saved, threading.Event(), approve, lambda _message: None)
            self.assertEqual(len(mock.calls), call_count)

    async def test_declining_credit_preserves_ids_without_confirm(self):
        """Keep generated clips and allow a later download without a new paid generation."""
        record = self.project.new_generation({**self.draft, "format": "wav"})
        mock = MockSuno()
        with patch("modules.suno_music_project.connect_suno", mock.connect):
            await run_generation(self.project, record, threading.Event(), lambda _title, _format: False,
                                 lambda _message: None)
        self.assertEqual(record["status"], "partial")
        self.assertEqual(len(record["clips"]), 2)
        downloads = [args for name, args in mock.calls if name == "audio-download"]
        self.assertEqual(len(downloads), 2)
        self.assertTrue(all("confirm" not in item for item in downloads))
        self.assertTrue(all(clip["outputs"]["wav"]["status"] == "requires_credit" for clip in record["clips"]))


if __name__ == "__main__":
    unittest.main()
