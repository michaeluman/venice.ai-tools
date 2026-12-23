"""Suno music project documents and resumable generation/download operations."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from modules.music_video import OperationCancelled, ProjectPaths, stored_project_path
from modules.suno_mcp import connect_suno, describe_error
from modules.video_project import project_slug, save_project

PROJECT_SUFFIX = ".suno-music-project.json"
LYRICS_LIMIT = 5000
STYLE_LIMIT = 1000
DEFAULT_DRAFT = {
    "mode": "simple", "description": "", "title": "", "lyrics": "", "style": "",
    "instrumental": False, "model": "", "duration": 0, "format": "mp3",
    "venice_model": "", "songwriting": None,
}


def utc_now():
    """Return the current UTC timestamp for a saved generation."""
    return datetime.now(timezone.utc).isoformat()


def generation_arguments(draft):
    """Validate a song form and build the corresponding Suno audio-create arguments."""
    title = draft.get("title", "").strip()
    description = draft.get("description", "").strip()
    lyrics = draft.get("lyrics", "").strip()
    style = draft.get("style", "").strip()
    instrumental = bool(draft.get("instrumental"))
    duration = int(draft.get("duration") or 0)
    if duration and not 15 <= duration <= 360:
        raise ValueError("Choose a target duration between 15 and 360 seconds, or Auto.")
    args = {"instrumental": instrumental}
    if draft.get("mode") == "simple":
        if not description and not instrumental:
            raise ValueError("Enter a description for the song.")
        if description:
            args["description"] = description
    elif draft.get("mode") == "custom":
        if not lyrics and not instrumental:
            raise ValueError("Enter custom lyrics or select Instrumental.")
        if lyrics and not instrumental:
            args["lyrics"] = lyrics
        if style:
            args["style"] = style
    else:
        raise ValueError("Choose Simple or Custom mode.")
    if title:
        args["title"] = title
    if duration:
        args["duration"] = duration
    if draft.get("model"):
        args["model"] = draft["model"]
    for key, maximum in (("title", 256), ("description", 3000), ("lyrics", LYRICS_LIMIT), ("style", STYLE_LIMIT)):
        if len(args.get(key, "")) > maximum:
            raise ValueError(f"{key.title()} must contain at most {maximum:,} characters.")
    return args


def subtitle_lyrics(lyrics):
    """Prepare sung lyric lines for video subtitle alignment, omitting Suno directions."""
    lines = []
    for line in lyrics.splitlines():
        sung = re.sub(r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]", "", line).strip()
        if sung or not line.strip():
            lines.append(sung)
    text = "\n".join(lines).strip()
    return text + "\n" if text else ""


def _write_lyrics_export(directory, filename, text, saved_path=None, previous_digest=None):
    """Atomically publish lyrics while preserving other or externally edited files."""
    directory.mkdir(parents=True, exist_ok=True)
    default = directory / filename
    destination = saved_path if saved_path and saved_path.parent == directory else default
    contents = text.encode("utf-8")
    number = 2
    while destination.exists() or destination.is_symlink():
        if destination.is_file() and not destination.is_symlink():
            existing = destination.read_bytes()
            if existing == contents:
                return destination
            if destination == saved_path and hashlib.sha256(existing).hexdigest() == previous_digest:
                break
        destination = directory / f"{default.stem}-{number}.txt"
        number += 1
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(contents)
            output.close()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    return destination


@dataclass
class MusicProject:
    """A portable JSON document with generation history and project-relative files."""

    file: Path
    data: dict

    @property
    def paths(self):
        """Return the established media directories beneath the project file."""
        return ProjectPaths(self.file.parent)

    @property
    def slug(self):
        """Return the filesystem-safe project prefix."""
        return project_slug(self.data["project_name"])

    @classmethod
    def create(cls, parent, name):
        """Create a new music project and its audio, metadata and character directories."""
        parent = Path(parent).expanduser().resolve(strict=True)
        if not parent.is_dir():
            raise NotADirectoryError(parent)
        slug = project_slug(name)
        root = parent / slug
        if root.is_symlink() or (root.exists() and not root.is_dir()):
            raise ValueError(f"The project folder cannot be used: {root}")
        if any(root.glob(f"*{PROJECT_SUFFIX}")):
            raise FileExistsError(f"A music project already exists in {root}. Open it instead.")
        file = root / f"{slug}{PROJECT_SUFFIX}"
        project = cls(file, {"version": 2, "project_type": "suno-music", "project_name": name.strip(),
                             "output_directory": ".", "draft": deepcopy(DEFAULT_DRAFT), "generations": []})
        project.paths.audio.mkdir(parents=True, exist_ok=True)
        project.paths.metadata.mkdir(parents=True, exist_ok=True)
        project.paths.character_images.mkdir(parents=True, exist_ok=True)
        with file.open("x", encoding="utf-8") as output:
            json.dump(project.data, output, indent=2)
            output.write("\n")
        return project

    @classmethod
    def read(cls, file):
        """Read a saved music project without creating directories or exporting lyrics."""
        file = Path(file).expanduser().resolve(strict=True)
        data = json.loads(file.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("project_type") != "suno-music"
                or data.get("version") != 2 or not isinstance(data.get("generations"), list)
                or not isinstance(data.get("draft"), dict) or not str(data.get("project_name", "")).strip()):
            raise ValueError("This is not a supported Suno music project.")
        data["draft"] = {**DEFAULT_DRAFT, **data["draft"]}
        return cls(file, data)

    @classmethod
    def load(cls, file):
        """Read a saved music project and restore its resource directories."""
        project = cls.read(file)
        project.paths.audio.mkdir(parents=True, exist_ok=True)
        project.paths.metadata.mkdir(parents=True, exist_ok=True)
        project.paths.character_images.mkdir(parents=True, exist_ok=True)
        if project._export_lyrics():
            save_project(project.file, project.data)
        return project

    def save(self):
        """Export the lyrics and atomically update the project document."""
        self._export_lyrics()
        save_project(self.file, self.data)

    def _export_lyrics(self):
        changed = False
        metadata = self.paths.metadata
        draft = self.data["draft"]
        lyrics = ""
        if draft.get("mode") == "custom" and not draft.get("instrumental"):
            lyrics = subtitle_lyrics(draft.get("lyrics", ""))
        # Keep each request's sung lyrics alongside its correspondingly numbered audio takes.
        for record in self.data["generations"]:
            request = record["request"]
            text = subtitle_lyrics(request.get("lyrics", "")) if not request.get("instrumental") else ""
            if not text:
                continue
            saved = record.get("lyrics_path")
            destination = _write_lyrics_export(metadata, f"{self.slug}-{record['number']:03d}-lyrics.txt", text,
                                               self.paths.root / saved if saved else None)
            relative = stored_project_path(destination, self.paths.root)
            if saved != relative:
                record["lyrics_path"] = relative
                changed = True

        # The unnumbered file follows the latest saved vocal draft. If there are no
        # draft lyrics, retain the most recent vocal request for older projects.
        previous = self.data.get("lyrics_export") or {}
        if not lyrics and not previous:
            for record in reversed(self.data["generations"]):
                request = record["request"]
                if not request.get("instrumental"):
                    lyrics = subtitle_lyrics(request.get("lyrics", ""))
                    if lyrics:
                        break
        if lyrics:
            saved = previous.get("path")
            destination = _write_lyrics_export(metadata, "lyrics.txt", lyrics,
                                               self.paths.root / saved if saved else None, previous.get("digest"))
            export = {"path": stored_project_path(destination, self.paths.root),
                      "digest": hashlib.sha256(lyrics.encode("utf-8")).hexdigest()}
            if export != previous:
                self.data["lyrics_export"] = export
                changed = True
        return changed

    def new_generation(self, draft):
        """Record a new request and billing-safe idempotency key before submission."""
        request = generation_arguments(draft)
        request["idempotency_key"] = str(uuid.uuid4())
        output_format = draft.get("format", "mp3")
        if output_format not in ("mp3", "wav", "both"):
            raise ValueError("Choose MP3, WAV, or both.")
        generations = self.data["generations"]
        record = {
            "number": max((item["number"] for item in generations), default=0) + 1,
            "created_at": utc_now(), "status": "queued", "request": request,
            "formats": ["mp3", "wav"] if output_format == "both" else [output_format],
            "clips": [], "last_error": "",
        }
        if draft.get("mode") == "custom" and draft.get("songwriting"):
            record["songwriting"] = deepcopy(draft["songwriting"])
        self.data["draft"] = deepcopy(draft)
        generations.append(record)
        try:
            self.save()
        except Exception:
            generations.pop()
            raise
        return record

    def destination(self, record, index, clip, format):
        """Build a stable path for a specific generated version and audio format."""
        safe_id = project_slug(str(clip["id"]))[:12]
        filename = f"{self.slug}-{record['number']:03d}-take-{index:02d}-{safe_id}.{format}"
        return self.paths.audio / filename

    def resolve_output(self, relative_path):
        """Resolve a saved output only if it belongs to the project's audio directory."""
        path = (self.paths.root / relative_path).resolve()
        if not path.is_relative_to(self.paths.audio.resolve()):
            raise ValueError("The audio output is outside the project directory.")
        return path


def result_data(result):
    """Decode the JSON data returned by Suno's MCP tools."""
    data = result.structured_content
    if not isinstance(data, dict) or not data:
        for block in result.content:
            if block.type == "text":
                try:
                    data = json.loads(block.text)
                except (ValueError, TypeError):
                    continue
                if isinstance(data, dict):
                    break
    if not isinstance(data, dict):
        text = next((block.text for block in result.content if block.type == "text"), "")
        raise RuntimeError(text or "Suno returned no JSON result.")
    if result.is_error and data.get("status") not in ("requires_credit", "processing") \
            and not data.get("requires_credit"):
        raise RuntimeError(str(data.get("message") or data.get("error") or data))
    return data


async def call_suno(session, name, arguments=None):
    """Invoke a Suno MCP tool and decode its result."""
    return result_data(await session.call_tool(name, arguments or {}, read_timeout_seconds=120))


async def account_models(cancel=None):
    """Return the model labels permitted on the authorized account."""
    async with connect_suno(cancel=cancel) as session:
        result = await call_suno(session, "account-usage")
        return result.get("allowed_models", [])


def _record_clips(result):
    ids = result.get("clip_ids")
    if not isinstance(ids, list) or not ids:
        ids = [clip.get("id") for clip in result.get("clips", []) if isinstance(clip, dict)]
    if not ids and result.get("id"):
        ids = [result["id"]]
    if not ids or any(not isinstance(item, str) or not item for item in ids):
        raise RuntimeError("Suno returned no generated clip IDs. Resume to recover the original request.")
    return [{"id": clip_id, "status": "queued", "title": "", "outputs": {}}
            for clip_id in dict.fromkeys(ids)]


def _merge_clip(clip, result):
    for key in ("status", "title", "duration", "duration_seconds", "moderation_warning", "error"):
        if key in result:
            clip[key] = result[key]
    if isinstance(result.get("metadata"), dict):
        metadata = result["metadata"]
        if "duration" in metadata and "duration" not in clip:
            clip["duration"] = metadata["duration"]


def _check_cancel(cancel):
    if cancel.is_set():
        raise OperationCancelled("Paused. Use Resume to continue this generation.")


async def _wait(cancel, seconds):
    if await asyncio.to_thread(cancel.wait, seconds):
        _check_cancel(cancel)


def valid_audio_file(path, format):
    """Check a downloaded MP3 or WAV signature before publishing it in a project."""
    try:
        with Path(path).open("rb") as audio:
            header = audio.read(12)
    except OSError:
        return False
    if len(header) < 12:
        return False
    if format == "wav":
        return header[:4] in (b"RIFF", b"RF64") and header[8:12] == b"WAVE"
    return header.startswith(b"ID3") or (header[0] == 0xFF and header[1] & 0xE0 == 0xE0)


async def fetch_audio(url, destination, format, cancel):
    """Download a signed Suno file atomically, rejecting HTML or incomplete responses."""
    if urlsplit(url).scheme != "https":
        raise ValueError("Suno returned an invalid audio download URL.")
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as output:
        temporary = Path(output.name)
        try:
            async with httpx2.AsyncClient(follow_redirects=True, timeout=httpx2.Timeout(30, read=120)) as http:
                async with http.stream("GET", url) as response:
                    if not 200 <= response.status_code < 300:
                        raise RuntimeError(f"Suno audio download returned HTTP {response.status_code}.")
                    if response.url.scheme != "https":
                        raise RuntimeError("Suno redirected the audio download to an insecure URL.")
                    async for chunk in response.aiter_bytes():
                        _check_cancel(cancel)
                        output.write(chunk)
            output.flush()
            if not valid_audio_file(temporary, format):
                raise RuntimeError(f"The downloaded file is not a valid {format.upper()} audio file.")
            os.fsync(output.fileno())
            output.close()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)


async def request_audio_download(session, clip_id, format, title, cancel, approve):
    """Request Suno's signed download URL, or return None if a credit is declined."""
    arguments = {"id": clip_id, "format": format}
    confirmed = False
    while True:
        _check_cancel(cancel)
        response = await call_suno(session, "audio-download", arguments)
        if response.get("url"):
            return response["url"]
        status = response.get("status")
        if status == "requires_credit" or response.get("requires_credit") is True:
            if confirmed:
                raise RuntimeError("Suno still requires a download credit after confirmation. Resume to retry.")
            if not approve(title, format):
                return None
            arguments["confirm"] = True
            confirmed = True
        elif status == "processing" or response.get("processing") is True:
            arguments.pop("confirm", None)
            await _wait(cancel, 2)
        else:
            raise RuntimeError(str(response.get("message") or response.get("error") or f"Unexpected download status: {status}"))


async def _download(session, project, record, index, clip, format, cancel, approve, progress):
    destination = project.destination(record, index, clip, format)
    if not valid_audio_file(destination, format):
        url = await request_audio_download(session, clip["id"], format, clip.get("title") or f"Take {index}",
                                           cancel, approve)
        if not url:
            clip["outputs"][format] = {"status": "requires_credit"}
            project.save()
            return
        progress(f"Downloading take {index} ({format.upper()})…")
        await fetch_audio(url, destination, format, cancel)
    clip["outputs"][format] = {"status": "complete", "path": stored_project_path(destination, project.paths.root)}
    project.save()


async def run_generation(project, record, cancel, approve, progress):
    """Submit or resume one saved request, wait for its clips and download each requested format."""
    try:
        record["last_error"] = ""
        record["status"] = "working"
        project.save()
        async with connect_suno(cancel=cancel) as session:
            _check_cancel(cancel)
            if not record["clips"]:
                submitted = record.get("submission_started_at")
                if submitted and datetime.now(timezone.utc) - datetime.fromisoformat(submitted) >= timedelta(hours=24):
                    raise RuntimeError("The original Suno request is more than 24 hours old. Check your Suno library before creating again.")
                if not submitted:
                    record["submission_started_at"] = utc_now()
                    project.save()
                progress("Submitting song request to Suno (two takes)…")
                record["clips"] = _record_clips(await call_suno(session, "audio-create", record["request"]))
                project.save()
            clips = record["clips"]
            while waiting := [clip for clip in clips if clip.get("status") not in ("complete", "error")]:
                _check_cancel(cancel)
                progress("Waiting for Suno to finish generating your songs…")
                response = await call_suno(session, "audio-wait", {"ids": [clip["id"] for clip in waiting], "until": "complete"})
                results = response.get("clips") or [response]
                by_id = {item.get("id"): item for item in results if isinstance(item, dict)}
                for clip in waiting:
                    result = by_id.get(clip["id"])
                    if result is None:
                        result = await call_suno(session, "audio-retrieve", {"id": clip["id"]})
                    if result.get("error") and not result.get("status"):
                        raise RuntimeError(str(result["error"]))
                    _merge_clip(clip, result)
                project.save()
                if any(clip.get("status") not in ("complete", "error") for clip in clips):
                    await _wait(cancel, 2)
            for index, clip in enumerate(clips, 1):
                if clip.get("status") != "complete":
                    continue
                for format in record["formats"]:
                    try:
                        await _download(session, project, record, index, clip, format, cancel, approve, progress)
                    except OperationCancelled:
                        raise
                    except Exception as exc:
                        clip["outputs"][format] = {"status": "error", "error": describe_error(exc)}
                        project.save()
        complete = all(clip.get("status") == "complete" and all(
            clip["outputs"].get(format, {}).get("status") == "complete" for format in record["formats"]
        ) for clip in record["clips"])
        record["status"] = "complete" if complete else "partial"
    except OperationCancelled:
        record["status"] = "paused"
    except Exception as exc:
        record["status"] = "paused" if cancel.is_set() else "interrupted"
        if not cancel.is_set():
            record["last_error"] = describe_error(exc)
    finally:
        record["updated_at"] = utc_now()
        project.save()
