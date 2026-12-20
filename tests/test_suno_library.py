#!/usr/bin/env python3
"""Offline regression tests for the companion CLI."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
        """Return the available synthetic read-only tool schemas."""
        tool = lambda name: SimpleNamespace(name=name, input_schema={"properties": {
            k: {} for k in ("limit", "cursor", "query", "id")}, "additionalProperties": False})
        return SimpleNamespace(tools=[tool("library-list"), tool("library-search"), tool("audio-retrieve")], next_cursor=None)
    async def call_tool(self, name, args, read_timeout_seconds=None):
        """Record the request and return the next scripted response."""
        self.calls.append((name, args))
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
            songs = [{"id":"a","title":"=SUM(1,2)","metadata":{"lyrics":"hello\nworld 🎵"}}]
            suno.export_tracks(songs,"json",dest)
            self.assertEqual(json.loads(dest.read_text()), songs)
            dest = dest.with_suffix(".csv")
            suno.export_tracks(songs,"csv",dest)
            import csv
            with dest.open(newline="") as file:
                row = next(csv.DictReader(file))
            self.assertEqual(row["title"],"'=SUM(1,2)")
            self.assertEqual(row["lyrics"],"hello\nworld 🎵")

if __name__ == "__main__":
    unittest.main(verbosity=2)
