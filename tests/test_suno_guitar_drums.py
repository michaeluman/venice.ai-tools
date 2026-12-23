"""Exercise the guitar-to-drums workflow with local transients and a mocked Suno MCP."""

import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from modules.suno_guitar_drums import (
    AlignmentNeeded, guitar_drum_paths, import_guitar, match_downbeats, parse_alignment, run_guitar_drums,
)
from modules.suno_music_project import MusicProject

RATE = 16000


def write_clicks(path, duration, timestamps):
    """Write a mono WAV with short clicks at the supplied times."""
    frames = bytearray(round(duration * RATE) * 2)
    click = struct.pack("<h", 26000) * 96
    for timestamp in timestamps:
        start = round(timestamp * RATE) * 2
        frames[start:start + len(click)] = click
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(frames)


def beat_map(times):
    """Make mock Suno analysis with ordered downbeats."""
    return {"status": "complete", "time_signature": "4/4",
            "beats": [{"time_s": time, "bar_position": 1} for time in times]}


class AlignmentTests(unittest.TestCase):
    """Check that missing or incompatible beat maps need manual alignment."""

    def test_matching_and_manual_beats(self):
        self.assertEqual(match_downbeats(beat_map([0.4, 1.4, 2.4, 3.2, 4.0]),
                                         beat_map([0.7, 1.7, 2.7, 3.7, 4.7])),
                         [(0.7, 0.4), (2.7, 2.4), (4.7, 4.0)])
        with self.assertRaises(AlignmentNeeded):
            match_downbeats(beat_map([0.4, 1.4, 2.4, 3.2]), beat_map([0.7, 1.7]))
        for guitar, drums in [("0.4", "0.7"), ("1, 0", "1, 2"), ("nan, 3", "0.7, 3"),
                              ("0.4, 2.4", "0.7"), ("0.4, 2.4", "0.7, 6")]:
            with self.subTest(guitar=guitar, drums=drums), self.assertRaises(AlignmentNeeded):
                parse_alignment(guitar, drums)
        self.assertEqual(parse_alignment("0.4, 2.4", "0.7, 2.7"), [(0.7, 0.4), (2.7, 2.4)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class GuitarDrumJobTests(unittest.IsolatedAsyncioTestCase):
    """Verify the MCP request flow, persistence, and real alignment/export audio."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = MusicProject.create(self.root, "Drum demo")
        self.source = self.root / "Guitar.wav"
        write_clicks(self.source, 4.5, (1.0, 2.8))
        self.record = import_guitar(self.project, self.source)
        self.cancel = threading.Event()
        self.calls = []
        self.missing_beats = False
        self.interrupt_cover = False
        self.session = SimpleNamespace(call_tool=AsyncMock(side_effect=self.answer))
        stem_wav = self.root / "test-stem.wav"
        self.stem_mp3 = self.root / "test-stem.mp3"
        write_clicks(stem_wav, 5.2, (1.3, 3.2))
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(stem_wav), str(self.stem_mp3)], check=True)
        for name, mock in {
            "connect_suno": self.connection,
            "list_tools": AsyncMock(side_effect=self.tools),
            "_upload_bytes": AsyncMock(),
            "fetch_audio": AsyncMock(side_effect=self.download),
        }.items():
            target = patch(f"modules.suno_guitar_drums.{name}", mock)
            target.start()
            self.addCleanup(target.stop)

    @asynccontextmanager
    async def connection(self, **_kwargs):
        """Yield the same mock Suno library for every resumed session."""
        yield self.session

    async def tools(self, _session):
        """Advertise the required MCP tools and the idempotency arguments."""
        names = [
            "audio-upload-create", "audio-upload-complete", "audio-retrieve", "audio-covers-create",
            "audio-wait", "audio-stems-create", "audio-stems-retrieve", "audio-download", "audio-analysis",
        ]
        return [SimpleNamespace(name=name, inputSchema={"properties": {"idempotency_key": {}}})
                for name in names]

    async def answer(self, name, args, **_kwargs):
        """Return structured responses and simulate a lost cover submission response."""
        self.calls.append((name, args.copy()))
        if name == "audio-covers-create" and self.interrupt_cover:
            raise RuntimeError("Connection lost after submission.")
        responses = {
            "audio-upload-create": {"id": "upload", "upload_url": "https://upload.example/guitar"},
            "audio-upload-complete": {"id": "guitar"},
            "audio-retrieve": {"id": args.get("id"), "status": "complete"},
            "audio-covers-create": {"clip_ids": ["cover-a", "cover-b"]},
            "audio-wait": {"clips": [{"id": "cover-a", "status": "complete"},
                                     {"id": "cover-b", "status": "processing"}]},
            "audio-stems-create": {"id": "stem-group"},
            "audio-stems-retrieve": {
                "status": "partial", "stems": [{"type": "vocals", "audio_id": "voice"},
                                               {"type": "drums", "audio_id": "drums", "status": "complete"}],
            },
            "audio-download": {"url": "https://download.example/drums"} if args.get("confirm")
                              else {"status": "requires_credit"},
            "audio-analysis": {"status": "unavailable"} if self.missing_beats else
                              beat_map([0.4, 1.4, 2.4, 3.2, 4.0] if args.get("id") == "guitar"
                                       else [0.7, 1.7, 2.7, 3.7, 4.7]),
        }
        return SimpleNamespace(structured_content=responses[name], is_error=False, content=[])

    async def download(self, _url, destination, _format, _cancel):
        """Provide a real MP3 as the raw download without contacting Suno."""
        shutil.copyfile(self.stem_mp3, destination)

    async def test_resumes_with_same_paid_key_and_writes_aligned_wav(self):
        approve = Mock(return_value=True)
        self.interrupt_cover = True
        await run_guitar_drums(self.project, self.record, self.cancel, approve, Mock())
        self.assertEqual(self.record["status"], "interrupted")
        self.project = MusicProject.load(self.project.file)
        self.record = self.project.data["guitar_drums"][0]
        self.interrupt_cover = False
        await run_guitar_drums(self.project, self.record, self.cancel, approve, Mock())
        self.assertEqual(self.record["status"], "complete", self.record.get("last_error"))
        self.assertEqual([a["id"] for n, a in self.calls if n == "audio-stems-create"], ["cover-a"])
        self.assertEqual([a["id"] for n, a in self.calls if n == "audio-download"], ["drums", "drums"])
        approve.assert_called_once_with("Drum stem", "mp3")
        names = [name for name, _ in self.calls]
        self.assertEqual(names.count("audio-upload-create"), 1)
        self.assertEqual(names.count("audio-upload-complete"), 1)
        cover_keys = [args["idempotency_key"] for name, args in self.calls if name == "audio-covers-create"]
        self.assertEqual(len(cover_keys), 2)
        self.assertEqual(cover_keys[0], cover_keys[1])
        _, guitar, _, output = guitar_drum_paths(self.project, self.record)
        self.assertEqual(guitar.read_bytes(), self.source.read_bytes())
        with wave.open(str(output), "rb") as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes(), audio.getnchannels()),
                             (RATE, int(RATE * 4.5), 2))
            amplitudes = np.abs(np.frombuffer(audio.readframes(audio.getnframes()), "<i2")
                                .astype("int32")[::2])
        for expected in (1.0, 2.8):
            low, high = round((expected - 0.07) * RATE), round((expected + 0.07) * RATE)
            self.assertGreater(amplitudes[low:high].max(), 3000)
        self.assertEqual(amplitudes[:int(RATE * 0.1)].max(), 0)

    async def test_unavailable_beat_map_can_be_replaced_offline(self):
        self.missing_beats = True
        deny = Mock(return_value=False)
        await run_guitar_drums(self.project, self.record, self.cancel, deny, Mock())
        self.assertEqual(self.record["status"], "paused")
        self.assertFalse(any(args.get("confirm") for _, args in self.calls))
        await run_guitar_drums(self.project, self.record, self.cancel, Mock(return_value=True), Mock())
        self.assertEqual(self.record["status"], "needs_alignment")
        _, _, stem, output = guitar_drum_paths(self.project, self.record)
        self.assertTrue(stem.is_file())
        self.assertFalse(output.exists())
        calls_before = len(self.calls)
        pairs = parse_alignment("0.4, 4.0", "0.7, 4.7")
        await run_guitar_drums(self.project, self.record, self.cancel, Mock(), Mock(), anchors=pairs)
        self.assertEqual(len(self.calls), calls_before)
        self.assertEqual(self.record["status"], "complete", self.record.get("last_error"))
        self.assertTrue(self.record["manual_alignment"])
        self.assertTrue(output.is_file())
