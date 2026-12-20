"""Music-video project paths, vocal isolation, transcription, and subtitle helpers."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


class OperationCancelled(RuntimeError):
    """Raised when a background media operation is cancelled."""


TITLE_CAPTION_POSITIONS = (
    (7, "Top left"), (8, "Top center"), (9, "Top right"),
    (5, "Center (vertical and horizontal)"),
    (1, "Bottom left"), (2, "Bottom center"), (3, "Bottom right"),
)
DEFAULT_TITLE_ALIGNMENT = 2


def title_caption_alignment(value):
    """Return a supported title-caption alignment, defaulting to bottom center."""
    return value if isinstance(value, int) and value in dict(TITLE_CAPTION_POSITIONS) else DEFAULT_TITLE_ALIGNMENT


@dataclass(frozen=True)
class ProjectPaths:
    """Canonical resource directories beneath a music-video project root."""

    root: Path

    @property
    def audio(self):
        return self.root / "audio"

    @property
    def images(self):
        return self.root / "images"

    @property
    def characters(self):
        """Return the project's private character library directory."""
        return self.root / "characters"

    @property
    def character_images(self):
        """Return the directory for project-local character reference images."""
        return self.characters / "images"

    @property
    def character_library(self):
        """Return the project-local character definitions file."""
        return self.characters / "characters.json"

    @property
    def scenes(self):
        return self.root / "video" / "scenes"

    @property
    def output(self):
        return self.root / "video" / "output"

    @property
    def temporary(self):
        return self.root / "tmp"

    @property
    def metadata(self):
        """Return the folder for project sidecar metadata."""
        return self.root / "metadata"

    @property
    def resource_directories(self):
        """Return the persistent destinations for project resources."""
        return (self.audio, self.images, self.scenes, self.output, self.metadata,
                self.characters, self.character_images)

    def create(self):
        for path in (*self.resource_directories, self.temporary):
            path.mkdir(parents=True, exist_ok=True)
        return self

    def clean_temporary(self):
        shutil.rmtree(self.temporary, ignore_errors=True)


@dataclass(frozen=True)
class SubtitleCue:
    """One SRT subtitle cue, measured in seconds."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TimedWord:
    """One timestamped speech-to-text token."""

    start: float
    end: float
    text: str


def stored_project_path(value, project_root):
    """Store project-owned resources relative to the project root."""
    if not str(value).strip():
        return ""
    path = Path(value).expanduser().resolve()
    root = Path(project_root).expanduser().resolve()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def resolve_project_path(value, project_root, project_file, version=2):
    """Resolve v2 root-relative paths and legacy project-file-relative paths."""
    if not str(value).strip():
        return ""
    path = Path(value).expanduser()
    if not path.is_absolute():
        base = Path(project_root) if int(version) >= 2 else Path(project_file).parent
        path = base / path
    return str(path.resolve())


def copy_project_asset(source, destination_directory, preferred_name=""):
    """Copy an external resource into a project directory without overwriting itself."""
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    destination_directory = Path(destination_directory)
    destination_directory.mkdir(parents=True, exist_ok=True)
    name = preferred_name or source.name
    destination = destination_directory / name
    if source != destination.resolve():
        shutil.copy2(source, destination)
    return destination


def _cancelled(cancel_event):
    return cancel_event is not None and cancel_event.is_set()


def run_cancellable(command, cancel_event=None, cwd=None, on_process=None):
    """Run a subprocess and terminate it promptly when cancellation is requested."""
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as diagnostic:
        process = subprocess.Popen(
            [str(item) for item in command],
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=diagnostic,
            text=True,
        )
        if on_process:
            on_process(process)
        try:
            while process.poll() is None:
                if _cancelled(cancel_event):
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise OperationCancelled("Operation cancelled.")
                try:
                    process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if on_process:
                on_process(None)
        diagnostic.seek(0)
        stderr = diagnostic.read()
        if process.returncode:
            raise RuntimeError(
                f"Command failed ({process.returncode}): {' '.join(map(str, command))}\n\n"
                f"{stderr[-6000:]}"
            )
    return ""


def extract_vocals(audio_path, output_directory, cancel_event=None, on_process=None):
    """Run Demucs two-stem separation and return the retained vocal WAV path."""
    audio_path = Path(audio_path).resolve()
    output_directory = Path(output_directory).resolve()
    if not audio_path.is_file():
        raise FileNotFoundError(audio_path)
    output_directory.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "demucs",
        "--two-stems=vocals",
        "-n",
        "htdemucs",
        "-o",
        output_directory,
        audio_path,
    ]
    try:
        run_cancellable(command, cancel_event, on_process=on_process)
    except RuntimeError as exc:
        if "No module named demucs" in str(exc):
            raise RuntimeError(
                "Demucs is not installed in this Python environment. "
                "Run pip install -r requirements.txt from the repository root."
            ) from exc
        raise
    vocals = output_directory / "htdemucs" / audio_path.stem / "vocals.wav"
    if not vocals.is_file():
        matches = list(output_directory.glob(f"*/{audio_path.stem}/vocals.wav"))
        if not matches:
            raise RuntimeError("Demucs completed but did not produce vocals.wav.")
        vocals = matches[0]
    retained = output_directory / f"{audio_path.stem}-vocals.wav"
    shutil.copy2(vocals, retained)
    shutil.rmtree(output_directory / "htdemucs", ignore_errors=True)
    return retained


def transcribe_words(vocal_path, model_name="small", cancel_event=None):
    """Transcribe the vocal stem and recover singing skipped by the voice filter."""
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.audio import decode_audio
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed. "
            "Run pip install -r requirements.txt from the repository root."
        ) from exc
    model = WhisperModel(model_name, device="auto", compute_type="int8")
    sample_rate = model.feature_extractor.sampling_rate
    _check_transcription_cancelled(cancel_event)
    samples = decode_audio(str(vocal_path), sampling_rate=sample_rate)
    _check_transcription_cancelled(cancel_event)
    settings = {"word_timestamps": True, "condition_on_previous_text": False}
    segments, info = model.transcribe(
        samples,
        vad_filter=True,
        vad_parameters={"threshold": 0.25, "min_silence_duration_ms": 900},
        **settings,
    )
    words = list(_transcribed_words(segments, cancel_event))
    windows = _missed_vocal_windows(samples, sample_rate, words)
    _check_transcription_cancelled(cancel_event)
    if windows:
        recovered, _info = model.transcribe(
            samples, language=info.language, vad_filter=False,
            clip_timestamps=[timestamp for window in windows for timestamp in window],
            **settings,
        )
        words = _merge_recovered_words(words, _transcribed_words(recovered, cancel_event), windows)
    _check_transcription_cancelled(cancel_event)
    if not words:
        raise RuntimeError("Speech-to-text did not identify any timestamped words in the vocal track.")
    return words


def _check_transcription_cancelled(cancel_event):
    if _cancelled(cancel_event):
        raise OperationCancelled("Transcription cancelled.")


def _transcribed_words(segments, cancel_event):
    for segment in segments:
        _check_transcription_cancelled(cancel_event)
        for word in segment.words or ():
            text = str(word.word).strip()
            if text and word.start is not None and word.end is not None:
                yield TimedWord(float(word.start), float(word.end), text)
    _check_transcription_cancelled(cancel_event)


def _missed_vocal_windows(samples, sample_rate, words):
    """Find sustained energy in gaps between words in the isolated vocal stem."""
    import numpy as np

    frame_size = sample_rate // 5
    frame_seconds = frame_size / sample_rate
    frame_count = len(samples) // frame_size
    if not frame_count:
        return []
    frames = samples[:frame_count * frame_size].reshape(frame_count, frame_size)
    levels = np.sqrt(np.mean(frames * frames, axis=1))
    recognized = np.zeros(frame_count, dtype=bool)
    for word in words:
        first = max(0, int(word.start / frame_seconds))
        last = int(word.end / frame_seconds) + 1
        recognized[first:last] = True
    reference = np.percentile(levels[recognized], 75) if recognized.any() else np.max(levels)
    # Measure relative to the voice level so quieter stems keep their usable passages.
    active = np.flatnonzero(levels > max(reference * 0.08, np.max(levels) * 0.025))
    windows = []
    end_of_audio = len(samples) / sample_rate
    previous_end = 0.0
    for word in [*words, TimedWord(end_of_audio, end_of_audio, "")]:
        if word.start - previous_end >= 1.0:
            left = int(np.searchsorted(active, previous_end / frame_seconds, side="left"))
            right = int(np.searchsorted(active, word.start / frame_seconds, side="left"))
            gap = active[left:right]
            for run in np.split(gap, np.flatnonzero(np.diff(gap) > 5) + 1):
                if len(run) < 3:
                    continue
                start = max(previous_end, (run[0] - 2) * frame_seconds)
                end = min(word.start, (run[-1] + 3) * frame_seconds)
                windows.append((float(start), float(end)))
        previous_end = max(previous_end, word.end)
    return windows


def _merge_recovered_words(words, recovered, windows):
    """Keep first-pass words and insert recovered words only inside the replayed gaps."""
    complete = list(words)
    window = iter(windows)
    start, end = next(window)
    for word in recovered:
        midpoint = (word.start + word.end) / 2
        while midpoint >= end:
            next_window = next(window, None)
            if next_window is None:
                return sorted(complete, key=lambda word: word.start)
            start, end = next_window
        if start <= midpoint:
            clipped_start, clipped_end = max(start, word.start), min(end, word.end)
            if clipped_end > clipped_start:
                complete.append(TimedWord(clipped_start, clipped_end, word.text))
    return sorted(complete, key=lambda word: word.start)


def lyric_lines(text):
    """Return non-empty authoritative lyric lines."""
    return [line.strip() for line in str(text).splitlines() if line.strip()]


def align_lyrics_to_words(lyrics, words):
    """Map authoritative lyric lines onto ordered speech-to-text word timestamps.

    Recognized words anchor the timing. Interpolate through transcription errors
    while keeping the supplied lyric text.
    """
    lines = lyric_lines(lyrics)
    words = list(words)
    if not lines:
        raise ValueError("Enter or import lyrics before creating subtitles.")
    if not words:
        raise ValueError("No timestamped transcription words are available.")
    if len(words) < len(lines):
        raise ValueError(
            "Speech-to-text returned fewer timestamped words than lyric lines; "
            "combine short lyric lines or edit an SRT manually."
        )
    line_tokens = [
        [token for token in map(_alignment_token, line.split()) if token] or [""]
        for line in lines
    ]
    lyric_tokens = [token for tokens in line_tokens for token in tokens]
    transcript_tokens = [_alignment_token(word.text) for word in words]
    transcript_positions = _align_tokens(lyric_tokens, transcript_tokens)
    total_words = len(words)
    boundaries = [0]
    cumulative = 0
    for tokens in line_tokens[:-1]:
        cumulative += len(tokens)
        target = transcript_positions[cumulative]
        minimum = boundaries[-1] + 1
        remaining_lines = len(lines) - len(boundaries)
        maximum = total_words - remaining_lines
        boundaries.append(max(minimum, min(target, maximum)))
    boundaries.append(total_words)

    cues = []
    cumulative = 0
    for index, line in enumerate(lines):
        cumulative += len(line_tokens[index])
        start_index = min(boundaries[index], total_words - 1)
        end_index = max(
            start_index,
            min(boundaries[index + 1] - 1, transcript_positions[cumulative - 1]),
        )
        start = words[start_index].start
        end = max(words[end_index].end, start + 0.2)
        cues.append(SubtitleCue(start, end, line))
    return _resolve_generated_cue_overlaps(cues)


def _alignment_token(text):
    return re.sub(r"[^\w]", "", text.casefold())


def _align_tokens(lyrics, transcript):
    """Find a minimum-cost alignment across the entire track, including repeats."""
    diagonal, skip_word, skip_lyric = range(3)
    previous = list(range(len(transcript) + 1))
    directions = []
    for lyric_index, lyric in enumerate(lyrics, 1):
        current = [lyric_index]
        row = bytearray([skip_lyric])
        for word_index, word in enumerate(transcript, 1):
            match = previous[word_index - 1] + (0 if lyric and lyric == word else 1)
            insert = current[-1] + 1
            delete = previous[word_index] + 1
            if match <= min(insert, delete):
                current.append(match)
                row.append(diagonal)
            elif insert <= delete:
                current.append(insert)
                row.append(skip_word)
            else:
                current.append(delete)
                row.append(skip_lyric)
        directions.append(row)
        previous = current

    positions = [0] * len(lyrics)
    lyric_index, word_index = len(lyrics), len(transcript)
    while lyric_index:
        direction = directions[lyric_index - 1][word_index]
        if direction == skip_word:
            word_index -= 1
            continue
        lyric_index -= 1
        if direction == diagonal:
            word_index -= 1
        positions[lyric_index] = min(word_index, len(transcript) - 1)
    return positions


def cues_from_words(words, words_per_cue=6):
    """Group a speech-to-text result into readable draft subtitle cues."""
    words = list(words)
    if not words:
        raise ValueError("No timestamped transcription words are available.")
    group_size = max(1, int(words_per_cue))
    cues = []
    for index in range(0, len(words), group_size):
        group = words[index : index + group_size]
        cues.append(
            SubtitleCue(
                group[0].start,
                max(group[-1].end, group[0].start + 0.2),
                " ".join(word.text.strip() for word in group if word.text.strip()),
            )
        )
    return _resolve_generated_cue_overlaps(cues)


def _resolve_generated_cue_overlaps(cues):
    """Keep cue starts where possible and trim ends at the next cue."""
    # SRT has millisecond precision. Give duplicate or out-of-order
    # starts separate slots so every lyric line keeps a positive duration.
    starts = []
    for cue in cues:
        start = round(cue.start * 1000)
        starts.append(max(start, starts[-1] + 1) if starts else max(0, start))

    resolved = []
    for index, cue in enumerate(cues):
        start = starts[index]
        end = max(round(cue.end * 1000), start + 1)
        if index + 1 < len(starts):
            end = min(end, starts[index + 1])
        resolved.append(SubtitleCue(start / 1000, end / 1000, cue.text))
    return resolved


def validate_cues(cues, media_duration=None):
    """Validate cue ordering, content, overlap, and optional media bounds."""
    previous_end = -1.0
    for index, cue in enumerate(cues, 1):
        if not cue.text.strip():
            raise ValueError(f"Subtitle cue {index} has no text.")
        if cue.start < 0 or cue.end <= cue.start:
            raise ValueError(f"Subtitle cue {index} has invalid timestamps.")
        if cue.start < previous_end:
            raise ValueError(f"Subtitle cue {index} overlaps the preceding cue.")
        if media_duration is not None and cue.end > float(media_duration) + 0.05:
            raise ValueError(f"Subtitle cue {index} ends after the soundtrack.")
        previous_end = cue.end
    return True


def _srt_timestamp(seconds):
    milliseconds = max(0, round(float(seconds) * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    seconds, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def normalize_caption_text(text):
    """Convert typed escape sequences and carriage returns to subtitle line breaks."""
    text = str(text).replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Blank lines delimit SRT cues, so keep only the nonempty lines of a caption.
    return "\n".join(line.strip() for line in text.split("\n") if line.strip())


def format_srt(cues):
    """Serialize validated cues as UTF-8 SRT text."""
    cues = [SubtitleCue(cue.start, cue.end, normalize_caption_text(cue.text)) for cue in cues]
    validate_cues(cues)
    blocks = []
    for index, cue in enumerate(cues, 1):
        blocks.append(
            f"{index}\n{_srt_timestamp(cue.start)} --> {_srt_timestamp(cue.end)}\n{cue.text.strip()}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def offset_cues(cues, seconds):
    """Shift subtitle cues for a title card placed before the soundtrack."""
    offset = float(seconds)
    return [SubtitleCue(cue.start + offset, cue.end + offset, cue.text) for cue in cues]


def parse_srt(text):
    """Parse basic SRT content into SubtitleCue values."""
    timestamp = re.compile(
        r"(?P<sh>\d+):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})\s*-->\s*"
        r"(?P<eh>\d+):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})"
    )

    def seconds(match, prefix):
        return (
            int(match.group(prefix + "h")) * 3600
            + int(match.group(prefix + "m")) * 60
            + int(match.group(prefix + "s"))
            + int(match.group(prefix + "ms")) / 1000
        )

    cues = []
    normalized = str(text).replace("\r\n", "\n").replace("\r", "\n").strip()
    for block in re.split(r"\n\s*\n", normalized) if normalized else []:
        lines = block.splitlines()
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), -1)
        if timing_index < 0:
            raise ValueError("Malformed SRT block: missing timestamp line.")
        match = timestamp.fullmatch(lines[timing_index].strip())
        if not match:
            raise ValueError(f"Malformed SRT timestamp: {lines[timing_index]}")
        cue_text = normalize_caption_text("\n".join(lines[timing_index + 1 :]))
        cues.append(SubtitleCue(seconds(match, "s"), seconds(match, "e"), cue_text))
    validate_cues(cues)
    return cues


def ffmpeg_filter_path(path):
    """Escape a resolved path for an FFmpeg filter option."""
    value = str(Path(path).resolve())
    for old, new in (("\\", "\\\\"), (":", "\\:"), ("'", "\\'"), (",", "\\,"), ("[", "\\["), ("]", "\\]")):
        value = value.replace(old, new)
    return value


def subtitle_filter(srt_path, font_name, font_size, alignment=DEFAULT_TITLE_ALIGNMENT):
    """Return the libass filter expression for a user-selected font and size."""
    safe_font = str(font_name).replace("'", "").replace(",", " ").strip() or "DejaVu Sans"
    size = max(8, min(int(font_size), 144))
    # FFmpeg's libass force_style uses SSA alignment bits, while project
    # settings use the conventional ASS numeric-keypad positions.
    libass_alignment = {1: 1, 2: 2, 3: 3, 5: 10, 7: 5, 8: 6, 9: 7}[title_caption_alignment(alignment)]
    style = (
        f"FontName={safe_font},FontSize={size},PrimaryColour=&H00FFFFFF,"
        f"OutlineColour=&H00000000,Outline=2,Shadow=1,Alignment={libass_alignment},MarginV=65"
    )
    return f"subtitles=filename='{ffmpeg_filter_path(srt_path)}':force_style='{style}'"


def burn_subtitles(input_video, srt_path, output_video, font_name, font_size, cancel_event=None, *,
                   alignment=DEFAULT_TITLE_ALIGNMENT):
    """Burn an SRT into a video with FFmpeg/libass."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH.")
    output_video = Path(output_video)
    output_video.parent.mkdir(parents=True, exist_ok=True)
    output_video.unlink(missing_ok=True)
    command = [
        ffmpeg,
        "-nostdin",
        "-y",
        "-i",
        input_video,
        "-vf",
        subtitle_filter(srt_path, font_name, font_size, alignment),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        output_video,
    ]
    run_cancellable(command, cancel_event)
    return output_video


def title_frame_filter(frame_size):
    """Scale and pad a still or scene to the title card's output frame dimensions."""
    width, height = frame_size
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def make_title_clip(image_path, output_path, duration, cancel_event=None):
    """Create a silent 1920x1080 H.264 title-card clip."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH.")
    duration = float(duration)
    if not 5 <= duration <= 10:
        raise ValueError("Title-card duration must be between 5 and 10 seconds.")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-nostdin",
        "-y",
        "-loop",
        "1",
        "-i",
        image_path,
        "-t",
        f"{duration:.3f}",
        "-vf",
        "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
        "-r",
        "30",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        output_path,
    ]
    run_cancellable(command, cancel_event)
    return output_path


def prepend_title_card(input_video, image_path, output_path, duration, cancel_event=None, *,
                       preserve_audio=False, frame_size=(1920, 1080), generated_video=False):
    """Prepend a still or generated title card, delaying any retained scene audio."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH.")
    duration = float(duration)
    if generated_video and not duration > 0:
        raise ValueError("Generated title duration must be positive.")
    if not generated_video and not 5 <= duration <= 10:
        raise ValueError("Title-card duration must be between 5 and 10 seconds.")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)
    normalize = f"{title_frame_filter(frame_size)},fps=30,format=yuv420p"
    padding = f"tpad=stop_mode=clone:stop_duration={duration:.3f}," if generated_video else ""
    filter_graph = (
        f"[0:v]{normalize},{padding}trim=duration={duration:.3f},setpts=PTS-STARTPTS[title];"
        f"[1:v]{normalize},setpts=PTS-STARTPTS[video];"
        "[title][video]concat=n=2:v=1:a=0[outv]"
    )
    command = [ffmpeg, "-nostdin", "-y"]
    if not generated_video:
        command.extend(["-loop", "1", "-framerate", "30"])
    command.extend([
        "-i",
        image_path,
        "-i",
        input_video,
        "-filter_complex",
        filter_graph,
        "-map",
        "[outv]",
    ])
    if preserve_audio:
        delay_ms = round(duration * 1000)
        command.extend([
            "-map", "1:a?",
            "-af", f"aresample=async=1:first_pts=0,adelay={delay_ms}:all=1,apad",
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-shortest",
        ])
    command.extend([
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        output_path,
    ])
    run_cancellable(command, cancel_event)
    return output_path


def normalize_video_1080p(input_video, output_path, cancel_event=None, *, preserve_audio=False):
    """Normalize a video to 1920x1080 H.264 and optionally copy its audio."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH.")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)
    command = [
        ffmpeg,
        "-nostdin",
        "-y",
        "-i",
        input_video,
        "-vf",
        "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
        "-map",
        "0:v:0",
    ]
    if preserve_audio:
        command.extend(["-map", "0:a?", "-c:a", "copy"])
    command.extend([
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-movflags",
        "+faststart",
        output_path,
    ])
    run_cancellable(command, cancel_event)
    return output_path
