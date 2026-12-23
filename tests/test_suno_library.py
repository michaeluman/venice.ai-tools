#!/usr/bin/env python3
"""Offline regression tests for the companion CLI."""
import importlib.util
import io
import json
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

spec = importlib.util.spec_from_file_location("suno_library", Path(__file__).resolve().parents[1] / "suno-library.py")
suno = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suno)

def result(data, error=False, structured=True):
    """Build a synthetic MCP tool result for offline tests."""
    return SimpleNamespace(structured_content=data if structured else None,
                           content=[] if structured else [SimpleNamespace(type="text", text=json.dumps(data))],
                           is_error=error)

class FakeSession:
    """Provide scripted MCP tool responses without a network connection."""

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
    async def list_tools(self, params=None):
        """Return the available synthetic library and audio-download schemas."""
        tool = lambda name: SimpleNamespace(name=name, input_schema={"properties": {
            k: {} for k in ("limit", "cursor", "query", "id", "format", "confirm")}, "additionalProperties": False})
        return SimpleNamespace(tools=[tool(name) for name in
                                      ("library-list", "library-search", "audio-retrieve", "audio-download")],
                               next_cursor=None)
    async def call_tool(self, name, args, read_timeout_seconds=None):
        """Record the request and return the next scripted response."""
        self.calls.append((name, dict(args)))
        return next(self.responses)

class Tests(unittest.IsolatedAsyncioTestCase):
    """Exercise the Suno library CLI with offline fixtures."""

    async def test_pages_dedup_and_empty_intermediate(self):
        """Follow all pages and retain each distinct track ID once."""
        session = FakeSession([
            result({"items":[{"id":"a","title":"Same"}],"next_cursor":"2"}),
            result({"items":[],"next_cursor":"3"}, structured=False),
            result({"items":[{"id":"a"},{"id":"b","title":"Same"}],"next_cursor":None})
        ])
        c = await suno.SunoClient.discover(session)
        tracks = await c.songs(query="Same")
        self.assertEqual([x["id"] for x in tracks], ["a","b"])
        self.assertEqual(session.calls[-1], ("library-search", {"query":"Same","limit":50,"cursor":"3"}))

    async def test_repeated_cursor(self):
        """Reject pagination that repeats a previously processed cursor."""
        session = FakeSession([result({"items":[],"next_cursor":"x"})]*2)
        c = await suno.SunoClient.discover(session)
        with self.assertRaisesRegex(suno.UserError, "repeated"):
            await c.songs()

    async def test_error_not_success(self):
        """Report MCP tool errors as failures."""
        session = FakeSession([result({"error":"Denied","code":"forbidden"}, True)])
        c = await suno.SunoClient.discover(session)
        with self.assertRaisesRegex(suno.UserError, "forbidden"):
            await c.songs()

    async def test_detail_validation(self):
        """Reject track details whose ID differs from the requested ID."""
        session = FakeSession([result({"id":"wrong"})])
        c = await suno.SunoClient.discover(session)
        with self.assertRaisesRegex(suno.UserError, "match"):
            await c.detail("right")

    async def test_refuse_write_tool(self):
        """Prevent requests to music generation tools."""
        c = await suno.SunoClient.discover(FakeSession([]))
        with self.assertRaises(suno.UserError):
            await c.call("audio-create", {})

    async def test_shared_connection_and_manual_mode(self):
        """Ensure CLI uses the shared GUI connection without overriding its browser."""
        from contextlib import asynccontextmanager
        import sys

        session = FakeSession([])
        calls = []
        @asynccontextmanager
        async def fake_connect(**kwargs):
            calls.append(kwargs)
            yield session
        module = SimpleNamespace(connect_suno=fake_connect)
        with patch.dict(sys.modules, {"modules.suno_mcp": module}):
            async with suno.connect(SimpleNamespace(no_browser=False)) as client:
                self.assertIs(client.session, session)
            async with suno.connect(SimpleNamespace(no_browser=True)):
                pass
        self.assertEqual(calls, [{"manual":False},{"manual":True}])

    def test_logout_uses_shared_credentials_and_keeps_catalog(self):
        """Remove the GUI credential file only when logout is explicitly requested."""
        import sys
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)
            credentials = path / "oauth.json"
            credentials.write_text("synthetic")
            db = path / "library.sqlite3"
            suno.sync_tracks(db, [{"id":"a","title":"Song"}])
            fake = SimpleNamespace(credentials_path=lambda:credentials)
            with patch.dict(sys.modules, {"modules.suno_mcp":fake}):
                self.assertEqual(suno.main(["--db",str(db),"logout"]),0)
            self.assertFalse(credentials.exists())
            self.assertTrue(db.exists())

    def test_sync_preserves_lyrics_and_distinct_versions(self):
        """Keep cached lyrics, distinct track versions, and local project links."""
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/"db.sqlite3"
            suno.sync_tracks(db,[{"id":"a","title":"Same","metadata":{"lyrics":"original"}},
                                 {"id":"b","title":"Same"}])
            self.assertEqual(suno.main(["--db",str(db),"link","a","video.json"]),0)
            suno.sync_tracks(db,[{"id":"a","title":"Same","metadata":{}}])
            songs = suno.cached_tracks(db,"same")
            self.assertEqual(len(songs),2)
            a = next(s for s in songs if s["id"]=="a")
            self.assertEqual(suno.lyrics_of(a),"original")
            self.assertEqual(a["local_project_path"],"video.json")

    def test_json_and_csv_exports(self):
        """Preserve metadata and lyrics while escaping spreadsheet formulas."""
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)/"tracks.json"
            songs = [{"id":"a","title":"=SUM(1,2)","metadata":{"lyrics":"hello\nworld 🎵","duration":189.8}}]
            suno.export_tracks(songs,"json",dest)
            self.assertEqual(json.loads(dest.read_text()), songs)
            dest = dest.with_suffix(".csv")
            suno.export_tracks(songs,"csv",dest)
            import csv
            with dest.open(newline="") as file:
                row = next(csv.DictReader(file))
            self.assertEqual(row["title"],"'=SUM(1,2)")
            self.assertEqual(row["lyrics"],"hello\nworld 🎵")
            self.assertEqual(row["duration"], "189.8")

    def test_list_displays_track_durations_in_minutes_and_seconds(self):
        """Render top-level and nested durations from an offline catalog."""
        tracks = [
            {"id": "a", "title": "Nested", "metadata": {"duration": 189.8}},
            {"id": "b", "title": "Top-level", "duration": 65},
            {"id": "c", "title": "Alias", "duration_seconds": "3600"},
            {"id": "d", "title": "Unknown", "duration": "NaN", "metadata": {"duration": -1}},
            {"id": "e", "title": "Zero", "duration": 0},
        ]
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "library.sqlite3"
            suno.sync_tracks(db, [{**track, "created_at": "2026-12-20"} for track in tracks])
            stdout = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                self.assertEqual(suno.main(["--db", str(db), "list", "--offline"]), 0)
            self.assertEqual(stdout.getvalue().splitlines(), [
                "a  2026-12-20  03:09  Nested",
                "b  2026-12-20  01:05  Top-level",
                "c  2026-12-20  60:00  Alias",
                "d  2026-12-20  --:--  Unknown",
                "e  2026-12-20  00:00  Zero",
            ])

async def fake_fetch(_url, destination, audio_format, _cancel):
    """Save a synthetic file with the appropriate audio signature."""
    header = b"RIFF0000WAVE" if audio_format == "wav" else b"ID3\0\0\0\0\0\0\0\0\0"
    destination.write_bytes(header + b"test audio")


class DownloadTests(unittest.TestCase):
    """Check credit gating and local playback through the CLI entry point."""

    def setUp(self):
        """Create an isolated state directory and one synthetic library track."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.song = {"id": "86d7dea1-ff1d-48e6-b29d-27d55f36e0af", "title": "Test Song"}
        self.track_id = self.song["id"]
        self.url = "https://example.test/private-audio?signature=fixture"

    def run_command(self, session, *arguments):
        """Run the normal CLI parser and dispatcher with a synthetic Suno connection."""
        @asynccontextmanager
        async def connect(_args):
            yield await suno.SunoClient.discover(session)

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(suno, "connect", connect), redirect_stdout(stdout), redirect_stderr(stderr):
            code = suno.main(["--state-dir", str(self.root), *arguments])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_check_download_never_confirms_or_fetches(self):
        """Report both formats without confirming a credit or writing audio files."""
        session = FakeSession([result(self.song), result({"url": self.url}),
                               result({"status": "requires_credit", "error": "credit needed"}, error=True)])
        with patch("modules.suno_music_project.fetch_audio", new_callable=AsyncMock) as fetch, \
                patch("builtins.input") as prompt:
            code, stdout, _ = self.run_command(session, "check-download", self.track_id, "--format", "both")
        self.assertEqual(code, 0)
        self.assertIn("MP3: available without a download credit", stdout)
        self.assertIn("WAV: requires one download credit", stdout)
        self.assertNotIn(self.url, stdout)
        self.assertEqual(session.calls[1:], [
            ("audio-download", {"id": self.track_id, "format": "mp3"}),
            ("audio-download", {"id": self.track_id, "format": "wav"}),
        ])
        fetch.assert_not_awaited()
        prompt.assert_not_called()
        self.assertFalse((self.root / "audio").exists())

    def test_download_both_and_play_cached_title(self):
        """Save both formats by title, reuse valid files, and play a cached track offline."""
        session = FakeSession([result({"items": [self.song]}), result(self.song),
                               result({"url": self.url}), result({"url": self.url})])
        audio = self.root / "custom audio"
        with patch("modules.suno_music_project.fetch_audio", side_effect=fake_fetch) as fetch, \
                patch("builtins.input") as prompt:
            code, stdout, _ = self.run_command(session, "download", "Test Song", "--format", "both",
                                               "--directory", str(audio), "--free-only")
            self.assertEqual(code, 0)
            self.assertEqual(fetch.await_count, 2)
            self.assertNotIn(self.url, stdout)
            prompt.assert_not_called()
            renamed_song = {**self.song, "title": "Renamed Song"}
            retry = FakeSession([result(renamed_song)])
            self.assertEqual(self.run_command(retry, "download", self.track_id, "--format", "both",
                                              "--directory", str(audio))[0], 0)
            self.assertEqual(retry.calls, [("audio-retrieve", {"id": self.track_id})])
            self.assertEqual(fetch.await_count, 2)
        self.assertTrue((audio / f"Test Song - {self.track_id}.mp3").is_file())
        self.assertTrue((audio / f"Test Song - {self.track_id}.wav").is_file())
        self.assertEqual(suno.cached_tracks(self.root / "library.sqlite3")[0]["title"], "Renamed Song")
        with patch.object(suno, "connect", side_effect=AssertionError("Playback must be offline")), \
                patch.object(suno.shutil, "which", return_value="/usr/bin/ffplay"), \
                patch.object(suno.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as play:
            code = suno.main(["--state-dir", str(self.root), "play", "Renamed Song", "--format", "wav",
                              "--directory", str(audio)])
        self.assertEqual(code, 0)
        self.assertEqual(play.call_args.args[0][-1], str(audio / f"Test Song - {self.track_id}.wav"))

    def test_numbered_title_versions_select_and_name_the_correct_track(self):
        """Number same-title songs by creation time and UUID, not server response order."""
        first = {**self.song, "created_at": "2026-12-20T14:00:00Z"}
        second = {**first, "id": "b6d7dea1-ff1d-48e6-b29d-27d55f36e0af"}
        matches = {"items": [second, first]}
        version_list = FakeSession([result(matches)])
        code, stdout, _ = self.run_command(version_list, "versions", "Test Song")
        self.assertEqual(code, 0)
        self.assertTrue(stdout.splitlines()[0].startswith(f"01  {first['id']}"))
        self.assertTrue(stdout.splitlines()[1].startswith(f"02  {second['id']}"))

        ambiguous = FakeSession([result(matches)])
        code, stdout, _ = self.run_command(ambiguous, "download", "Test Song")
        self.assertEqual(code, 1)
        self.assertIn(f"02  {second['id']}", stdout)
        self.assertEqual(len(ambiguous.calls), 1)

        session = FakeSession([result(matches), result(second), result({"url": self.url})])
        with patch("modules.suno_music_project.fetch_audio", side_effect=fake_fetch):
            code, _, _ = self.run_command(session, "download", "Test Song", "--version", "2", "--free-only")
        self.assertEqual(code, 0)
        self.assertEqual(session.calls[-1], ("audio-download", {"id": second["id"], "format": "mp3"}))
        self.assertTrue((self.root / "audio" / f"Test Song - version 02 - {second['id']}.mp3").is_file())

    def test_legacy_audio_and_safe_title_filenames(self):
        """Reuse prior UUID-only downloads and avoid directory or filename issues with titles."""
        audio = self.root / "audio"
        audio.mkdir()
        legacy = audio / f"{self.track_id}.wav"
        legacy.write_bytes(b"RIFF0000WAVEtest")
        session = FakeSession([result(self.song)])
        with patch("modules.suno_music_project.fetch_audio", new_callable=AsyncMock) as fetch:
            code, stdout, _ = self.run_command(session, "download", self.track_id, "--format", "wav")
        self.assertEqual(code, 0)
        self.assertIn(str(legacy), stdout)
        fetch.assert_not_awaited()
        self.assertEqual(suno.existing_audio_path(audio, self.track_id, "wav"), legacy)
        named = suno.audio_path(audio, self.track_id, "mp3", title="../Café: A/B?")
        self.assertEqual(named.parent, audio)
        self.assertEqual(named.name, f"_Café_ A_B_ - {self.track_id}.mp3")
        long_title = suno.audio_path(audio, self.track_id, "mp3", title="🎵" * 200)
        self.assertLessEqual(len(long_title.name.encode("utf-8")), 255)

    def test_free_only_skips_credit_required_formats(self):
        """A free-only request cannot confirm credits, even with an interactive terminal."""
        session = FakeSession([result(self.song), result({"status": "requires_credit"}),
                               result({"requires_credit": True}, error=True, structured=False)])
        with patch("modules.suno_music_project.fetch_audio", new_callable=AsyncMock) as fetch, \
                patch.object(suno.sys.stdin, "isatty", return_value=True), patch("builtins.input") as prompt:
            code, _, stderr = self.run_command(session, "download", self.track_id, "--format", "both", "--free-only")
        self.assertEqual(code, 1)
        self.assertIn("requires one download credit", stderr)
        self.assertIn("Download incomplete for MP3, WAV", stderr)
        self.assertTrue(all("confirm" not in args for _, args in session.calls))
        fetch.assert_not_awaited()
        prompt.assert_not_called()

    def test_confirm_once_then_poll_and_download(self):
        """One approved credit unlocks the track, with subsequent offers checked anew."""
        session = FakeSession([result(self.song), result({"status": "requires_credit"}),
                               result({"status": "processing"}), result({"url": self.url}),
                               result({"url": self.url})])
        with patch("modules.suno_music_project.fetch_audio", side_effect=fake_fetch), \
                patch.object(suno.sys.stdin, "isatty", return_value=True), \
                patch("builtins.input", return_value="yes") as prompt, \
                patch.object(suno.asyncio, "sleep", new_callable=AsyncMock):
            code, _, _ = self.run_command(session, "download", self.track_id, "--format", "both")
        self.assertEqual(code, 0)
        self.assertEqual(prompt.call_count, 1)
        self.assertEqual(session.calls[1:], [
            ("audio-download", {"id": self.track_id, "format": "mp3"}),
            ("audio-download", {"id": self.track_id, "format": "mp3", "confirm": True}),
            ("audio-download", {"id": self.track_id, "format": "mp3"}),
            ("audio-download", {"id": self.track_id, "format": "wav"}),
        ])
        self.assertTrue((self.root / "audio" / f"Test Song - {self.track_id}.mp3").is_file())
        self.assertTrue((self.root / "audio" / f"Test Song - {self.track_id}.wav").is_file())

    def test_download_preparation_times_out(self):
        """Stop polling an unfinished download without fetching audio or confirming credit."""
        session = FakeSession([result(self.song), result({"status": "processing"})])
        with patch.object(suno, "DOWNLOAD_PREPARATION_TIMEOUT", 0), \
                patch("modules.suno_music_project.fetch_audio", new_callable=AsyncMock) as fetch:
            code, _, stderr = self.run_command(session, "download", self.track_id)
        self.assertEqual(code, 1)
        self.assertIn("Suno is still preparing the download", stderr)
        self.assertEqual(session.calls[1:], [("audio-download", {"id": self.track_id, "format": "mp3"})])
        fetch.assert_not_awaited()

    def test_declined_or_noninteractive_download_never_confirms(self):
        """Declining the prompt or running without a terminal preserves credits."""
        for interactive in (True, False):
            with self.subTest(interactive=interactive):
                session = FakeSession([result(self.song), result({"status": "requires_credit"})])
                with patch("modules.suno_music_project.fetch_audio", new_callable=AsyncMock) as fetch, \
                        patch.object(suno.sys.stdin, "isatty", return_value=interactive), \
                        patch("builtins.input", return_value="no") as prompt:
                    code, _, _ = self.run_command(session, "download", self.track_id)
                self.assertEqual(code, 1)
                self.assertTrue(all("confirm" not in args for _, args in session.calls))
                self.assertEqual(prompt.call_count, int(interactive))
                fetch.assert_not_awaited()


if __name__ == "__main__":
    unittest.main(verbosity=2)
