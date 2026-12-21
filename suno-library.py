#!/usr/bin/env python3
"""Read-only Suno library CLI using the official OAuth-authenticated MCP server.

Python 3.10+; use the repository's shared requirements.txt.
Run --help for commands. No generation, download, or modification calls.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sqlite3
import sys
import tempfile
import uuid
from contextlib import AsyncExitStack, asynccontextmanager, closing, contextmanager, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "suno-library"
FIELDS = ("id", "title", "created_at", "duration", "style", "status", "visibility",
          "song_url", "cover_image_url", "lyrics")

class UserError(Exception):
    """Report an expected user-facing error without sensitive details."""
    pass

@contextmanager
def atomic_output(path, newline=None):
    """Write a UTF-8 file atomically, replacing the target only on success."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as out:
            yield out
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

@asynccontextmanager
async def connect(args):
    """Use the music project's existing browser preference and stored OAuth grant."""
    from modules.suno_mcp import connect_suno

    # The shared auth helper prints browser instructions; keep stdout machine-readable.
    async with AsyncExitStack() as stack:
        with redirect_stdout(sys.stderr):
            session = await stack.enter_async_context(connect_suno(manual=args.no_browser))
            client = await SunoClient.discover(session)
        yield client


def response_json(result):
    """Parse structured or JSON text MCP responses and reject tool errors."""
    data = result.structured_content
    if data is None:
        for block in result.content:
            if getattr(block, "type", None) == "text":
                try:
                    possible = json.loads(block.text)
                except (ValueError, TypeError):
                    continue
                if isinstance(possible, dict):
                    data = possible
                    break
    if result.is_error:
        code = data.get("code") if isinstance(data, dict) else None
        raise UserError("Suno rejected the request" + (f" ({code})" if code else "") +
                        ". Check permissions and try login again if needed.")
    if not isinstance(data, dict):
        raise UserError("Unexpected Suno response: expected a JSON object.")
    if data.get("error"):
        raise UserError(f"Suno returned an error ({data.get('code', 'unknown')}).")
    return data

class SunoClient:
    """Discover and call only read-only Suno library tools."""
    ALLOWED = ("library-list", "library-search", "audio-retrieve")

    def __init__(self, session, tools):
        self.session, self.tools = session, tools

    @classmethod
    async def discover(cls, session):
        """Enumerate the live server tool schemas, rejecting repeated cursors."""
        tools, cursor, seen = {}, None, set()
        while True:
            from mcp.types import PaginatedRequestParams
            page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
            for tool in page.tools:
                tools[tool.name] = tool
            cursor = page.next_cursor
            if not cursor:
                break
            if cursor in seen:
                raise UserError("Suno repeated its tool-list cursor.")
            seen.add(cursor)
        return cls(session, tools)

    def resolve(self, name):
        """Find a supported tool without permitting any mutating operation."""
        if name not in self.ALLOWED:
            raise UserError("Only read-only library tools are supported.")
        for candidate in (name, "suno_" + name, "mcp__suno__" + name):
            if candidate in self.tools:
                return candidate
        raise UserError(f"Suno did not expose {name}; check account access and server version.")

    async def call(self, name, arguments):
        """Check the live schema and return a validated tool result."""
        actual = self.resolve(name)
        schema = self.tools[actual].input_schema
        props = schema.get("properties", {})
        missing = set(schema.get("required", [])) - arguments.keys()
        unknown = arguments.keys() - props.keys()
        if missing or (unknown and schema.get("additionalProperties") is False):
            raise UserError(f"Live tool schema differs for {actual}; missing={sorted(missing)}, unsupported={sorted(unknown)}.")
        with redirect_stdout(sys.stderr):
            return response_json(await self.session.call_tool(actual, arguments, read_timeout_seconds=120))

    async def songs(self, query=None, page_size=50, filters=None):
        """Fetch all library pages, deduplicating by track ID."""
        name = "library-search" if query is not None else "library-list"
        args = {"limit": page_size, **(filters or {})}
        if query is not None:
            args["query"] = query
        cursor, cursors, tracks = None, set(), {}
        while True:
            params = dict(args)
            if cursor is not None:
                params["cursor"] = cursor
            page = await self.call(name, params)
            items = page.get("items")
            if not isinstance(items, list):
                raise UserError("Unexpected library response: missing items array.")
            for item in items:
                track_id = item.get("id") if isinstance(item, dict) else None
                if not isinstance(track_id, str) or not track_id:
                    raise UserError("Library response contains a track without an ID.")
                tracks[track_id] = item
            cursor = page.get("next_cursor")
            if cursor is None or cursor == "":
                break
            if not isinstance(cursor, str) or cursor in cursors:
                raise UserError("Invalid or repeated library cursor; refusing partial export.")
            cursors.add(cursor)
        return list(tracks.values())

    async def detail(self, track_id):
        """Retrieve one track and verify its identity."""
        item = await self.call("audio-retrieve", {"id": track_id})
        if item.get("id") != track_id:
            raise UserError("Track detail response did not match requested ID.")
        return item

def metadata(track):
    """Return the nested metadata object if it is present."""
    value = track.get("metadata")
    return value if isinstance(value, dict) else {}

def lyrics_of(track):
    """Read the lyrics from a track response."""
    return metadata(track).get("lyrics", track.get("lyrics"))

def row_of(track):
    """Flatten supported metadata fields for CSV and text display."""
    meta = metadata(track)
    row = {key: track.get(key, meta.get(key)) for key in FIELDS}
    row["style"] = track.get("style") or meta.get("style") or meta.get("tags")
    row["lyrics"] = lyrics_of(track)
    return row

def csv_safe(value):
    """Escape spreadsheet formula-like cells and serialize nested values."""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value

@contextmanager
def output_to(path, newline=None):
    """Yield stdout or an atomic output file."""
    if path == "-" or path is None:
        yield sys.stdout
    else:
        with atomic_output(path, newline=newline) as out:
            yield out

def export_tracks(tracks, fmt, path):
    """Write track metadata in table, CSV or JSON form."""
    with output_to(path, newline="" if fmt == "csv" else None) as out:
        if fmt == "json":
            json.dump(tracks, out, indent=2, ensure_ascii=False)
            out.write("\n")
        elif fmt == "csv":
            writer = csv.DictWriter(out, fieldnames=FIELDS)
            writer.writeheader()
            for song in tracks:
                writer.writerow({k: csv_safe(v) for k, v in row_of(song).items()})
        else:
            for track in tracks:
                row = row_of(track)
                title = str(row["title"] or "(Untitled)").replace("\n", " ").replace("\r", " ")
                print(f"{row['id']}  {str(row['created_at'] or '')[:10]:10}  {title}", file=out)

def open_db(path):
    """Open or initialize the private SQLite music catalog."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("""CREATE TABLE IF NOT EXISTS tracks (
        id TEXT PRIMARY KEY, title TEXT, created_at TEXT, json TEXT NOT NULL,
        lyrics TEXT, last_seen TEXT NOT NULL, project_path TEXT)""")
    return db

def sync_tracks(path, tracks):
    """Upsert tracks without deleting older records or local project links."""
    now = datetime.now(timezone.utc).isoformat()
    with closing(open_db(path)) as db, db:
        for track in tracks:
            row = row_of(track)
            # Preserve old lyrics when list responses intentionally omit them.
            db.execute("""INSERT INTO tracks(id,title,created_at,json,lyrics,last_seen)
                VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, created_at=excluded.created_at, json=excluded.json,
                lyrics=COALESCE(excluded.lyrics,tracks.lyrics), last_seen=excluded.last_seen""",
                (row["id"], row["title"], row["created_at"], json.dumps(track, ensure_ascii=False),
                 row["lyrics"], now))
    return len(tracks)

def cached_tracks(path, query=None):
    """Read cached tracks and optionally filter by title or style."""
    if not Path(path).exists():
        raise UserError("No local catalog; run sync first.")
    with closing(open_db(path)) as db:
        result = []
        for raw, lyrics, project in db.execute("SELECT json,lyrics,project_path FROM tracks ORDER BY created_at DESC,id"):
            item = json.loads(raw)
            if lyrics is not None:
                item["metadata"] = {**metadata(item), "lyrics": lyrics}
            if project is not None:
                item["local_project_path"] = project
            if query is None or query.casefold() in (str(item.get("title") or "") + " " + str(row_of(item)["style"] or "")).casefold():
                result.append(item)
        return result

def filters_of(args):
    """Return explicitly requested server filters."""
    return {key: getattr(args, key) for key in ("workspace_id", "liked", "visibility", "downloaded", "origin")
            if getattr(args, key, None) is not None}

async def enrich(client, tracks):
    """Fetch track details separately to retrieve lyrics."""
    result = []
    for i, track in enumerate(tracks, 1):
        detail = await client.detail(track["id"])
        result.append({**track, **detail, "metadata": {**metadata(track), **metadata(detail)}})
        if i % 25 == 0:
            print(f"Retrieved details for {i}/{len(tracks)} tracks", file=sys.stderr)
    return result

async def online(args):
    """Dispatch a command against the shared authenticated session."""
    async with connect(args) as client:
        if args.command == "login":
            client.resolve("library-list")
            # A real read checks access instead of only proving that MCP connected.
            await client.call("library-list", {"limit": 1})
            print("Suno authorization and library access verified.")
            return
        if args.command == "tools":
            for name in sorted(client.tools):
                print(name)
            return
        if args.command == "lyrics":
            try:
                track_id = str(uuid.UUID(args.track))
            except ValueError:
                found = await client.songs(query=args.track, page_size=args.page_size)
                exact = [s for s in found if str(s.get("title") or "").casefold() == args.track.casefold()]
                found = exact or found
                if len(found) != 1:
                    export_tracks(found, "table", None)
                    raise UserError("No matching track." if not found else "Multiple versions found; run lyrics again with the desired track ID.")
                track_id = found[0]["id"]
            song = await client.detail(track_id)
            lyrics = lyrics_of(song)
            if lyrics is None:
                raise UserError("No lyrics returned (instrumental or unavailable).")
            if not isinstance(lyrics, str):
                raise UserError("Unexpected lyrics format.")
            with output_to(args.output) as out:
                out.write(lyrics.rstrip("\n") + "\n")
            return
        tracks = await client.songs(query=getattr(args, "query", None),
                                    page_size=args.page_size, filters=filters_of(args))
        if args.with_lyrics:
            tracks = await enrich(client, tracks)
        if args.command == "sync":
            count = sync_tracks(args.db, tracks)
            print(f"Synchronized {count} unique tracks into {args.db}. Existing records retained.")
        else:
            export_tracks(tracks, args.format, args.output)
            print(f"{len(tracks)} unique tracks", file=sys.stderr)

def parser():
    """Build the CLI argument parser."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--state-dir", type=Path, default=DEFAULT_STATE, help="local catalog directory (not OAuth credentials)")
    p.add_argument("--no-browser", action="store_true", help="authorize manually and paste the final redirect URL")
    p.add_argument("--db", type=Path, help="override catalog database path")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="authorize and check read access")
    sub.add_parser("logout", help="remove shared OAuth credentials (also signs out Music Project locally)")
    sub.add_parser("tools", help="show live MCP tool names (does not call them)")
    for name in ("list", "search", "export", "sync"):
        s = sub.add_parser(name)
        if name == "search":
            s.add_argument("query", help="search titles/styles")
        s.add_argument("--page-size", type=int, choices=range(1, 51), default=50, metavar="1-50")
        s.add_argument("--workspace-id")
        s.add_argument("--liked", action="store_true", default=None)
        s.add_argument("--downloaded", action="store_true", default=None)
        s.add_argument("--visibility", choices=("public", "private"))
        s.add_argument("--origin", choices=("upload", "cover", "extension", "remaster"))
        s.add_argument("--with-lyrics", action="store_true", help="retrieve details individually for every track (slower)")
        if name != "sync":
            s.add_argument("--format", choices=("table", "json", "csv"), default="json" if name == "export" else "table")
            s.add_argument("-o", "--output", default="-", help="file path or - for stdout")
            s.add_argument("--offline", action="store_true", help="read cached catalog without contacting Suno")
    s = sub.add_parser("lyrics", help="get lyrics by track UUID or title")
    s.add_argument("track")
    s.add_argument("--page-size", type=int, choices=range(1, 51), default=50, metavar="1-50")
    s.add_argument("-o", "--output", default="-")
    s = sub.add_parser("link", help="associate a locally synced track with a video project path")
    s.add_argument("id")
    s.add_argument("project")
    return p

def main(argv=None):
    """Execute a CLI command and return a process exit code."""
    args = parser().parse_args(argv)
    args.state_dir = args.state_dir.expanduser().resolve()
    args.db = args.db.expanduser() if args.db else args.state_dir / "library.sqlite3"
    try:
        if args.command == "logout":
            from modules.suno_mcp import credentials_path
            credentials_path().unlink(missing_ok=True)
            print("Shared local Suno credentials removed for CLI and Music Project; catalog retained. Revoke access in Suno separately if desired.")
        elif args.command == "link":
            if not args.db.exists():
                raise UserError("Run sync before linking a project.")
            with closing(open_db(args.db)) as db, db:
                changed = db.execute("UPDATE tracks SET project_path=? WHERE id=?", (args.project, args.id)).rowcount
                if not changed:
                    raise UserError("Track ID not in local catalog.")
            print("Local project association saved.")
        elif getattr(args, "offline", False):
            if args.with_lyrics or filters_of(args):
                raise UserError("Offline mode supports title/style search only; sync --with-lyrics first.")
            tracks = cached_tracks(args.db, getattr(args, "query", None))
            export_tracks(tracks, args.format, args.output)
            print(f"{len(tracks)} cached tracks", file=sys.stderr)
        else:
            asyncio.run(online(args))
        return 0
    except KeyboardInterrupt:
        print("Canceled.", file=sys.stderr)
        return 130
    except UserError as exc:
        print(f"Error: {exc}", file=sys.stderr)
    except Exception as exc:
        # Avoid printing raw OAuth HTTP bodies, which could contain credentials.
        def concise(e):
            if isinstance(e, UserError):
                return str(e)
            if hasattr(e, "exceptions"):
                return "; ".join(concise(x) for x in e.exceptions)
            return type(e).__name__
        print(f"Error: {concise(exc)}. Check connectivity, permissions or run logout/login if authorization failed.", file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
