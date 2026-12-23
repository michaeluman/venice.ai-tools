"""Portable production projects for downloaded Suno takes, WAV mixes and NLVE cuts."""

from __future__ import annotations

import json
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QLockFile

from modules.audio_post_processing import AudioProject, create_project, render_mix
from modules.suno_music_project import MusicProject, subtitle_lyrics, valid_audio_file
from modules.video_editor import Clip, VideoEditorProject, probe_asset
from modules.video_project import project_slug, save_project


PROJECT_FILE = "project.venice-suite.json"
PROJECT_TYPE = "venice-production"


@dataclass(frozen=True)
class SunoTake:
    """Downloaded audio and lyrics identified by their original Suno generation."""

    id: str
    generation: int
    number: int
    title: str
    audio: Path
    lyrics: str


@dataclass(frozen=True)
class ProductionTake:
    """An imported Suno take and its project-relative editable audio and lyrics."""

    id: str
    suno_id: str
    generation: int
    number: int
    title: str
    audio_project: str
    lyrics: str


@dataclass(frozen=True)
class ProductionMix:
    """A published WAV revision and the take from which it was mixed."""

    id: str
    take_id: str
    revision: int
    audio: str


def _generation_lyrics(project, generation):
    request = generation["request"]
    if request.get("instrumental"):
        return ""
    if saved := generation.get("lyrics_path"):
        lyrics_file = (project.paths.root / saved).resolve()
        if lyrics_file.is_relative_to(project.paths.metadata.resolve()) and lyrics_file.is_file():
            return lyrics_file.read_text(encoding="utf-8-sig").strip()
    return subtitle_lyrics(request.get("lyrics", "")).strip()


def read_suno_takes(file):
    """List locally downloaded takes, preferring WAV, without writing to the Suno project."""
    project = MusicProject.read(file)
    takes = []
    for generation in project.data["generations"]:
        lyrics = _generation_lyrics(project, generation)
        for number, clip in enumerate(generation["clips"], start=1):
            outputs = clip.get("outputs", {})
            for audio_format in ("wav", "mp3"):
                output = outputs.get(audio_format, {})
                if not output.get("path"):
                    continue
                try:
                    path = project.resolve_output(output["path"])
                except ValueError:
                    continue
                if valid_audio_file(path, audio_format):
                    takes.append(SunoTake(clip["id"], generation["number"], number,
                                          clip.get("title") or project.data["project_name"],
                                          path, lyrics))
                    break
    return takes


def owned_path(root, relative):
    """Resolve a project-relative path while rejecting absolute paths and escapes."""
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Expected a path inside the production project: {relative}")
    root = Path(root).resolve()
    destination = (root / path).resolve()
    if destination == root or not destination.is_relative_to(root):
        raise ValueError(f"Path leaves the production project: {relative}")
    return destination


def import_editor_media(root, source, *, kind=None):
    """Probe and copy external media into a production, preserving existing managed media."""
    root = Path(root).resolve()
    source = Path(source).expanduser().resolve(strict=True)
    asset = probe_asset(source)
    if kind is not None and asset.kind != kind:
        raise ValueError("The replacement must have the same media type.")
    if source.is_relative_to(root):
        return asset
    directory = owned_path(root, "media/imports")
    directory.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=directory))
    try:
        copied = folder / source.name
        shutil.copy2(source, copied)
    except BaseException:
        shutil.rmtree(folder)
        raise
    return replace(asset, path=str(copied))


class ProductionProject:
    """A versioned manifest over local media and existing audio and editor documents."""

    def __init__(self, file, name, takes=(), mixes=()):
        self.file = file
        self.name = name
        self.takes = tuple(takes)
        self.mixes = tuple(mixes)

    @property
    def root(self):
        """Return the directory that can be moved as a unit."""
        return self.file.parent

    @classmethod
    def create(cls, parent, name):
        """Create a production in a new directory under an existing parent."""
        root = Path(parent).expanduser().resolve(strict=True) / project_slug(name)
        root.mkdir()
        project = cls(root / PROJECT_FILE, name.strip())
        try:
            for directory in ("work", "media/mixes", "exports"):
                owned_path(root, directory).mkdir(parents=True)
            project._save()
        except BaseException:
            shutil.rmtree(root)
            raise
        return project

    @classmethod
    def load(cls, file):
        """Open a production manifest and validate its internal references."""
        file = Path(file).expanduser().resolve(strict=True)
        data = json.loads(file.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("project_type") != PROJECT_TYPE
                or data.get("version") != 1 or not isinstance(data.get("name"), str)
                or not data["name"].strip()):
            raise ValueError("Choose a version 1 Venice production project.")
        try:
            takes = [ProductionTake(**record) for record in data["takes"]]
            mixes = [ProductionMix(**record) for record in data["mixes"]]
            take_ids = {take.id for take in takes}
            if len(take_ids) != len(takes) or len({mix.id for mix in mixes}) != len(mixes):
                raise ValueError("Duplicate production item IDs.")
            for take in takes:
                owned_path(file.parent, take.audio_project)
                if take.lyrics:
                    owned_path(file.parent, take.lyrics)
            for mix in mixes:
                if mix.take_id not in take_ids:
                    raise ValueError("A mix references an unknown take.")
                owned_path(file.parent, mix.audio)
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid production project records.") from exc
        return cls(file, data["name"], takes, mixes)

    def _save(self):
        payload = {"project_type": PROJECT_TYPE, "version": 1, "name": self.name,
                   "takes": [asdict(take) for take in self.takes],
                   "mixes": [asdict(mix) for mix in self.mixes]}
        save_project(self.file, payload)

    @contextmanager
    def _locked(self):
        lock = QLockFile(str(owned_path(self.root, ".production.lock")))
        if not lock.tryLock(3000):
            raise RuntimeError("Another window is updating this production. Try again.")
        try:
            current = self.load(self.file)
            yield current
            self.takes, self.mixes = current.takes, current.mixes
        finally:
            lock.unlock()

    def import_take(self, source, cancel=None):
        """Copy a Suno take into a native Audio Post-Processing project and save its lyrics."""
        take_id = uuid4().hex
        directory = owned_path(self.root, f"work/{take_id}")
        directory.mkdir()
        try:
            audio = create_project(source.audio, directory, cancel)
            lyrics = ""
            if source.lyrics.strip():
                lyrics_file = directory / "lyrics.txt"
                lyrics_file.write_text(source.lyrics.strip() + "\n", encoding="utf-8")
                lyrics = lyrics_file.relative_to(self.root).as_posix()
            take = ProductionTake(take_id, source.id, source.generation, source.number,
                                  source.title, audio.project_file.relative_to(self.root).as_posix(),
                                  lyrics)
            with self._locked() as current:
                current.takes += (take,)
                current._save()
        except BaseException:
            shutil.rmtree(directory)
            raise
        return take

    def audio_document(self, take):
        """Resolve an imported take's native audio project document."""
        return owned_path(self.root, take.audio_project)

    def lyrics_text(self, take):
        """Return the imported generation lyrics, or empty text when unavailable."""
        return owned_path(self.root, take.lyrics).read_text(encoding="utf-8") if take.lyrics else ""

    def publish_mix(self, take_id, cancel=None):
        """Render the saved audio project and append a mix revision without replacing earlier WAVs."""
        snapshot = self.load(self.file)
        take = next((take for take in snapshot.takes if take.id == take_id), None)
        if take is None:
            raise ValueError("Choose a take from this production.")
        audio = AudioProject.load(snapshot.audio_document(take))
        mix_id = uuid4().hex
        destination = owned_path(self.root, f"media/mixes/{mix_id}.wav")
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            staged = Path(temporary) / "mix.wav"
            render_mix(audio, staged, cancel)
            with self._locked() as current:
                revision = max((mix.revision for mix in current.mixes if mix.take_id == take_id),
                               default=0) + 1
                mix = ProductionMix(mix_id, take_id, revision, destination.relative_to(self.root).as_posix())
                staged.replace(destination)
                try:
                    current.mixes += (mix,)
                    current._save()
                except BaseException:
                    destination.unlink()
                    raise
        return mix

    def timeline_document(self, mix_id):
        """Open or create the NLVE document seeded with the specified published WAV revision."""
        with self._locked() as current:
            mix = next((mix for mix in current.mixes if mix.id == mix_id), None)
            if mix is None:
                raise ValueError("Choose a published mix from this production.")
            if len(mix.id) != 32 or any(char not in "0123456789abcdef" for char in mix.id):
                raise ValueError("Invalid production mix ID.")
            path = owned_path(self.root, f"cut-{mix.id}.nlve.json")
            if not path.exists():
                project = VideoEditorProject()
                audio = project.add_asset(probe_asset(owned_path(self.root, mix.audio)))
                track = next(track for track in project.tracks if track.kind == "audio")
                project.put_clip(Clip(track.id, 0, audio.frames, asset_id=audio.id))
                project.save(path)
        return path
