"""Generate a Suno drum stem and fit it to the original guitar recording."""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import subprocess
import tempfile
import uuid
import wave
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
import numpy as np

from modules.music_video import OperationCancelled, run_cancellable
from modules.suno_mcp import connect_suno, describe_error, list_tools
from modules.suno_music_project import (
    STYLE_LIMIT, call_suno, fetch_audio, request_audio_download, utc_now, valid_audio_file,
)

DEFAULT_DRUM_STYLE = "Natural acoustic drum kit, supportive groove, and short fills at section changes."
_PAID_TOOLS = {"audio-covers-create", "audio-stems-create"}
_REQUIRED_TOOLS = _PAID_TOOLS | {
    "audio-upload-create", "audio-upload-complete", "audio-retrieve", "audio-wait",
    "audio-stems-retrieve", "audio-download",
}


class AlignmentNeeded(ValueError):
    """Report that a drum stem needs matching beats before it can be aligned."""


def _wav_info(path):
    """Read the exact frame count and sample rate, including for float and RF64 WAV."""
    tool = shutil.which("ffprobe")
    if not tool:
        raise RuntimeError("Install FFmpeg and FFprobe to work with guitar WAV files.")
    result = subprocess.run(
        [tool, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=sample_rate,duration_ts,time_base", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=20,
    )
    try:
        stream = json.loads(result.stdout)["streams"][0]
        rate = int(stream["sample_rate"])
        frames = round(int(stream["duration_ts"]) * Fraction(stream["time_base"]) * rate)
        if rate > 0 and frames > 0:
            return rate, frames
    except (KeyError, IndexError, ValueError, ZeroDivisionError):
        pass
    raise ValueError(f"{Path(path).name} has no readable WAV audio.")


def guitar_drum_paths(project, record):
    """Resolve the project-owned directory and the source, raw stem, and output files."""
    job_id = record["id"]
    if uuid.UUID(hex=job_id).hex != job_id:
        raise ValueError("Invalid guitar recording ID in the project.")
    relative = Path("audio", "guitar-drums", job_id)
    directory = project.resolve_output(relative)
    names = ("guitar.wav", "suno-drums.mp3", "drums.wav")
    paths = [project.resolve_output(relative / name) for name in names]
    if any(path != directory / name for name, path in zip(names, paths)):
        raise ValueError("Guitar and drum audio must belong to their project recording folder.")
    return directory, *paths


def import_guitar(project, source):
    """Copy a validated guitar WAV into a project and persist its new drum job."""
    source = Path(source)
    if not source.is_file() or not valid_audio_file(source, "wav"):
        raise ValueError("Choose a valid guitar WAV file.")
    sample_rate, frames = _wav_info(source)
    record = {
        "id": uuid.uuid4().hex, "name": source.name, "style": DEFAULT_DRUM_STYLE,
        "duration": frames / sample_rate, "status": "imported",
    }
    directory, guitar, _, _ = guitar_drum_paths(project, record)
    directory.mkdir(parents=True, exist_ok=False)
    records = project.data.setdefault("guitar_drums", [])
    try:
        shutil.copyfile(source, guitar)
        records.append(record)
        project.save()
    except Exception:
        if record in records:
            records.remove(record)
        shutil.rmtree(directory)
        raise
    return record


def parse_alignment(guitar_times, drum_times):
    """Parse paired comma-separated beat times entered in seconds, or return no overrides."""
    if not guitar_times.strip() and not drum_times.strip():
        return []
    try:
        guitar = [float(value.strip()) for value in guitar_times.split(",")]
        drums = [float(value.strip()) for value in drum_times.split(",")]
    except ValueError as exc:
        raise AlignmentNeeded("Enter comma-separated seconds for matching beats on each track.") from exc
    if len(guitar) != len(drums):
        raise AlignmentNeeded("Enter the same number of matching beat times for both tracks.")
    pairs = list(zip(drums, guitar))
    _validate_alignment(pairs)
    return pairs


def _validate_alignment(pairs):
    if len(pairs) < 2 or any(not math.isfinite(t) or t < 0 for pair in pairs for t in pair):
        raise AlignmentNeeded("Enter at least two matching, nonnegative beat times for each track.")
    for (source, target), (next_source, next_target) in zip(pairs, pairs[1:]):
        source_length, target_length = next_source - source, next_target - target
        if source_length < 0.1 or target_length < 0.1:
            raise AlignmentNeeded("Beat times must increase and be at least 0.1 seconds apart.")
        if not 0.5 <= source_length / target_length <= 2:
            raise AlignmentNeeded("The beat times imply more than a twofold tempo change. Check that they match.")


def _downbeats(analysis):
    beats = analysis.get("beats") or []
    if isinstance(beats, dict):
        beats = beats.get("beats") or []
    downbeats = []
    for beat in beats:
        if not isinstance(beat, dict) or str(beat.get("bar_position")) != "1":
            continue
        for key in ("time_s", "start_s", "timestamp_s", "seconds", "time", "start", "timestamp"):
            if key in beat:
                try:
                    time = float(beat[key])
                except (TypeError, ValueError):
                    break
                if math.isfinite(time) and time >= 0:
                    downbeats.append(time)
                break
    return sorted(set(downbeats))


def match_downbeats(guitar, cover):
    """Pair the cover's downbeats with the upload's, assuming the cover follows its form."""
    original, generated = _downbeats(guitar), _downbeats(cover)
    guitar_meter, cover_meter = guitar.get("time_signature"), cover.get("time_signature")
    if guitar_meter and cover_meter and guitar_meter != cover_meter:
        raise AlignmentNeeded("Suno detected different meters. Enter matching beats for manual alignment.")
    common = list(zip(generated, original))
    if len(common) < 2 or abs(len(generated) - len(original)) > 1:
        raise AlignmentNeeded("Suno did not return comparable bar grids. Enter matching beats for manual alignment.")
    # Warp every two bars to follow tempo changes while limiting edits in sustained audio.
    pairs = common[::2]
    if pairs[-1] != common[-1]:
        pairs.append(common[-1])
    _validate_alignment(pairs)
    return pairs


def _segments(pairs, source_length, target_length):
    """Extend the first and last slopes, limited to audio available on both timelines."""
    if pairs[-1][0] > source_length + 0.03 or pairs[-1][1] > target_length + 0.03:
        raise AlignmentNeeded("A matching beat is past the end of its audio file.")
    pairs = [(min(s, source_length), min(t, target_length)) for s, t in pairs]
    _validate_alignment(pairs)
    first_source, first_target = pairs[0]
    last_source, last_target = pairs[-1]
    first_ratio = (pairs[1][0] - first_source) / (pairs[1][1] - first_target)
    last_ratio = (last_source - pairs[-2][0]) / (last_target - pairs[-2][1])
    before = min(first_target, first_source / first_ratio)
    after = min(target_length - last_target, (source_length - last_source) / last_ratio)
    if before > 0:
        pairs.insert(0, (first_source - before * first_ratio, first_target - before))
    if after > 0:
        pairs.append((last_source + after * last_ratio, last_target + after))
    return zip(pairs, pairs[1:])


def render_aligned_drums(guitar, stem, output, pairs, cancel):
    """Pitch-preserve drum timing between anchors and write an exact-length stereo WAV."""
    _validate_alignment(pairs)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Install FFmpeg to align the drums.")
    rate, frames = _wav_info(guitar)
    base = [ffmpeg, "-v", "error", "-y"]
    with tempfile.TemporaryDirectory(prefix=".drum-render-", dir=output.parent) as work:
        decoded, piece, rendered = (Path(work, name) for name in ("stem.wav", "piece.wav", "drums.wav"))
        run_cancellable([*base, "-i", stem, "-ac", "2", "-ar", str(rate),
                         "-c:a", "pcm_s16le", decoded], cancel)
        with wave.open(str(decoded), "rb") as source:
            source_length = source.getnframes() / rate
        cursor = 0
        with wave.open(str(rendered), "wb") as wav:
            wav.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            for (start, target), (end, target_end) in _segments(pairs, source_length, frames / rate):
                target_frame = round(target * rate)
                count = round(target_end * rate) - target_frame
                source_frames = round(end * rate) - round(start * rate)
                if min(count, source_frames) <= 0:
                    continue
                if target_frame > cursor:
                    _write_silence(wav, target_frame - cursor)
                    cursor = target_frame
                # The atempo filter can return a different number of frames near boundaries.
                # Pad or trim each segment at its intended endpoint to prevent cumulative drift.
                ratio = (end - start) / (target_end - target)
                stretch = [f"atempo={max(0.5, min(2.0, ratio)):.10f}"]
                if count >= rate // 100:
                    stretch.append(f"afade=t=out:ss={count - rate // 500}:ns={rate // 500}")
                stretch.extend(("apad", f"atrim=end_sample={count}"))
                lookahead = min(0.05, source_length - end)
                run_cancellable([*base, "-ss", f"{start:.9f}", "-t", f"{end - start + lookahead:.9f}",
                                 "-i", decoded, "-af", ",".join(stretch), "-c:a", "pcm_s16le", piece], cancel)
                with wave.open(str(piece), "rb") as segment:
                    while data := segment.readframes(65536):
                        wav.writeframesraw(data)
                cursor += count
            _write_silence(wav, frames - cursor)
        with wave.open(str(rendered), "rb") as wav:
            while data := wav.readframes(65536):
                _check_cancel(cancel)
                samples = np.frombuffer(data, dtype="<i2")
                if max(int(samples.max()), -int(samples.min())) >= 32:
                    break
            else:
                raise ValueError("The aligned drum stem is nearly silent. Check the raw stem and the matching beats.")
        _check_cancel(cancel)
        os.replace(rendered, output)


def _write_silence(wav, count):
    while count > 0:
        block = min(count, 65536)
        wav.writeframesraw(bytes(block * 4))
        count -= block


def _check_cancel(cancel):
    if cancel.is_set():
        raise OperationCancelled("Drum generation paused.")


async def _poll(call, is_ready, cancel, task, *, timeout=480):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        _check_cancel(cancel)
        result = await call()
        if is_ready(result):
            return result
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError(f"Suno is still {task}. Resume to keep waiting.")
        if await asyncio.to_thread(cancel.wait, 3):
            _check_cancel(cancel)


async def _upload_bytes(url, source, cancel):
    if urlsplit(url).scheme != "https":
        raise RuntimeError("Suno returned a non-HTTPS upload URL.")
    size = source.stat().st_size

    async def content():
        with source.open("rb") as wav:
            while chunk := await asyncio.to_thread(wav.read, 1024 * 1024):
                _check_cancel(cancel)
                yield chunk

    try:
        async with httpx2.AsyncClient(follow_redirects=False, timeout=httpx2.Timeout(60)) as client:
            response = await client.put(url, content=content(), headers={"Content-Length": str(size)})
    except httpx2.HTTPError as exc:
        # Signed URLs are credentials. Avoid including the failing request URL in project files.
        raise RuntimeError(f"Suno guitar upload failed ({type(exc).__name__}).") from None
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"Suno guitar upload returned HTTP {response.status_code}.")


async def _uploaded_clip(session, project, record, guitar, cancel, progress):
    if not record.get("upload_id"):
        progress("Uploading guitar WAV to Suno…")
        response = await call_suno(session, "audio-upload-create", {"title": Path(record["name"]).stem[:256]})
        upload_id = response.get("upload_session_id") or response.get("upload_id") or response.get("session_id") or response.get("id")
        if not upload_id or not response.get("upload_url"):
            raise RuntimeError("Suno did not return a direct guitar upload session.")
        await _upload_bytes(response["upload_url"], guitar, cancel)
        record["upload_id"] = upload_id
        project.save()
    _check_cancel(cancel)
    if not record.get("guitar_id"):
        response = await call_suno(session, "audio-upload-complete", {"id": record["upload_id"]})
        record["guitar_id"] = _remote_id(response)
        project.save()
    progress("Waiting for Suno to process the guitar…")
    clip = await _poll(lambda: call_suno(session, "audio-retrieve", {"id": record["guitar_id"]}),
                       lambda result: result.get("status") in {"complete", "error"}, cancel,
                       "processing the guitar")
    if clip["status"] == "error":
        raise RuntimeError("Suno could not process the guitar recording. Check the upload in your Suno library.")
    return record["guitar_id"]


def _remote_id(result):
    result_id = result.get("audio_id") or result.get("clip_id") or result.get("id")
    if not isinstance(result_id, str) or not result_id:
        raise RuntimeError("Suno did not return an audio ID.")
    return result_id


async def _paid_request(session, project, record, tool, arguments):
    started_field = f"{tool}_started_at"
    if started := record.get(started_field):
        if datetime.now(timezone.utc) - datetime.fromisoformat(started) >= timedelta(hours=24):
            raise RuntimeError("This Suno request is more than 24 hours old. Check your Suno library before starting again.")
    else:
        record[started_field] = utc_now()
        project.save()
    return await call_suno(session, tool, {**arguments, "idempotency_key": f"{tool}-{record['id']}"})


async def _cover(session, project, record, guitar_id, cancel, progress):
    if not record.get("cover_ids"):
        progress("Generating a cover with drums on Suno…")
        style = ("Instrumental guitar and drum kit. Preserve the reference guitar's meter, tempo, "
                 "bar count and section order. Follow the guitar and keep its first downbeat. "
                 "Avoid extra intros, outros and vocals. " + record["style"])
        response = await _paid_request(session, project, record, "audio-covers-create",
                                       {"id": guitar_id, "style": style[:STYLE_LIMIT]})
        ids = response.get("clip_ids") or [_remote_id(response)]
        if not all(isinstance(value, str) and value for value in ids):
            raise RuntimeError("Suno returned invalid cover IDs.")
        record["cover_ids"] = ids
        project.save()
    progress("Waiting for a finished Suno cover…")

    async def wait_for_cover():
        result = await call_suno(session, "audio-wait", {"ids": record["cover_ids"], "until": "complete"})
        clips = {item["id"]: item for item in result.get("clips", []) if item.get("id")}
        for clip_id in record["cover_ids"]:
            if clip_id not in clips:
                clips[clip_id] = await call_suno(session, "audio-retrieve", {"id": clip_id})
        for clip_id, item in clips.items():
            if item.get("status") == "complete":
                return {"id": clip_id}
        if all(item.get("status") == "error" for item in clips.values()):
            raise RuntimeError("Suno could not generate a cover from this guitar recording.")
        return {}

    record["cover_id"] = (await _poll(wait_for_cover, bool, cancel, "generating the cover"))["id"]
    project.save()


async def _drum_stem(session, project, record, cancel, progress):
    arguments = {"id": record["cover_id"]}
    if not record.get("stem_group_id"):
        progress("Requesting instrument stems from Suno…")
        response = await _paid_request(session, project, record, "audio-stems-create",
                                       {**arguments, "mode": "twelve"})
        group = response.get("group_id") or response.get("id")
        if not isinstance(group, str) or not group:
            raise RuntimeError("Suno did not return a stem group ID.")
        record["stem_group_id"] = group
        project.save()
    progress("Waiting for the drum stem…")
    result = await _poll(
        lambda: call_suno(session, "audio-stems-retrieve", {**arguments, "group_id": record["stem_group_id"]}),
        lambda response: response.get("status") in {"complete", "partial", "error"},
        cancel, "splitting instrument stems",
    )
    stems = [item for item in result.get("stems", [])
             if item.get("audio_id") and item.get("status") in (None, "complete")
             and any(str(item.get(key)).casefold() == "drums"
                     for key in ("stem_type", "type", "name", "label", "part"))]
    if not stems:
        raise RuntimeError("Suno did not return a completed drums stem for this cover.")
    record["stem_id"] = stems[0]["audio_id"]
    project.save()


async def _automatic_alignment(session, record, cancel, progress):
    progress("Matching Suno's beat maps for the guitar and cover…")

    async def analysis(audio_id):
        return await _poll(lambda: call_suno(session, "audio-analysis", {"id": audio_id}),
                           lambda result: bool(_downbeats(result)) or result.get("status") in
                           {"complete", "unavailable", "error"}, cancel, "analyzing beats", timeout=120)

    guitar, cover = await asyncio.gather(analysis(record["guitar_id"]), analysis(record["cover_id"]))
    return match_downbeats(guitar, cover)


async def _fetch_stem(project, record, guitar, stem, pairs, cancel, approve, progress):
    async with connect_suno(cancel=cancel) as session:
        tools = {tool.name: tool for tool in await list_tools(session)}
        if not valid_audio_file(stem, "mp3"):
            missing = _REQUIRED_TOOLS - tools.keys()
            if missing:
                raise RuntimeError("Suno MCP is missing guitar-to-drums tools: " + ", ".join(sorted(missing)))
            for name in _PAID_TOOLS:
                if "idempotency_key" not in tools[name].inputSchema.get("properties", {}):
                    raise RuntimeError(f"Suno MCP cannot safely resume requests for {name}.")
            _check_cancel(cancel)
            if not record.get("cover_id"):
                guitar_id = await _uploaded_clip(session, project, record, guitar, cancel, progress)
                _check_cancel(cancel)
                await _cover(session, project, record, guitar_id, cancel, progress)
            _check_cancel(cancel)
            if not record.get("stem_id"):
                await _drum_stem(session, project, record, cancel, progress)
            url = await request_audio_download(session, record["stem_id"], "mp3", "Drum stem", cancel, approve)
            if not url:
                raise OperationCancelled("Drum stem download paused.")
            progress("Downloading the Suno drum stem…")
            try:
                await fetch_audio(url, stem, "mp3", cancel)
            except httpx2.HTTPError as exc:
                raise RuntimeError(f"Suno drum stem download failed ({type(exc).__name__}).") from None
        if pairs:
            return pairs
        if "audio-analysis" not in tools:
            raise AlignmentNeeded("Suno beat analysis is unavailable. Enter matching beats for manual alignment.")
        try:
            return await _automatic_alignment(session, record, cancel, progress)
        except (RuntimeError, TimeoutError) as exc:
            raise AlignmentNeeded("Suno beat analysis could not finish. Resume or enter matching beats.") from exc


async def run_guitar_drums(project, record, cancel, approve, progress, *, anchors=None):
    """Resume upload, cover, stem extraction or local rendering from a persisted job."""
    _, guitar, stem, output = guitar_drum_paths(project, record)
    try:
        record.update(status="working", last_error="")
        project.save()
        if not valid_audio_file(guitar, "wav"):
            raise ValueError("The project's original guitar WAV is missing or invalid.")
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise RuntimeError("Install FFmpeg and FFprobe before generating drums.")
        use_saved = anchors is None or not record.get("manual_alignment")
        pairs = anchors or (record.get("anchors") if use_saved else None)
        manual = bool(anchors or (anchors is None and record.get("manual_alignment")))
        if not pairs or not valid_audio_file(stem, "mp3"):
            pairs = await _fetch_stem(project, record, guitar, stem, pairs, cancel, approve, progress)
        _check_cancel(cancel)
        progress("Aligning the drum stem to the original WAV…")
        render_aligned_drums(guitar, stem, output, pairs, cancel)
        record.update(status="complete", anchors=pairs, manual_alignment=manual)
    except OperationCancelled:
        record["status"] = "paused"
    except Exception as exc:
        record["status"] = ("paused" if cancel.is_set() else
                            "needs_alignment" if isinstance(exc, AlignmentNeeded) else "interrupted")
        if not cancel.is_set():
            record["last_error"] = describe_error(exc)
    finally:
        project.save()
