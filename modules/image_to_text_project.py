"""Portable Image to Text projects, archived originals, and description history."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path

from PySide6.QtCore import QLockFile

from modules.image_to_text import ImageDescription
from modules.video_project import save_project


PROJECT_FILE = "project.venice-image-to-text-project.json"
PROJECT_TYPE = "venice-image-to-text"
_IMAGE_SUFFIXES = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}


@dataclass(frozen=True)
class ProjectImage:
    """An archived image with its project-relative filename and original identity."""

    number: int
    path: str
    original_name: str
    sha256: str


@dataclass(frozen=True)
class ProjectDescription:
    """A generated description, its image and request settings, and optional text export."""

    number: int
    image_number: int
    prompt: str
    model: str
    max_tokens: int
    result: ImageDescription
    export_path: str = ""


@dataclass(frozen=True)
class ProjectSettings:
    """The project's editable generation settings for its next description."""

    model: str
    max_tokens: int
    prompt: str
    model_name: str = ""

    def __post_init__(self):
        if (not isinstance(self.model, str) or not self.model.strip()
                or type(self.max_tokens) is not int or self.max_tokens < 1
                or not isinstance(self.prompt, str) or not isinstance(self.model_name, str)):
            raise ValueError("Invalid project generation settings.")


def _write_new_file(path, data):
    """Write a new file exclusively, removing a partial file if writing fails."""
    with path.open("xb") as output:
        try:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            output.close()
            path.unlink(missing_ok=True)
            raise


def _source_matches(source, data):
    """Check that the source still contains the exact image sent to Venice."""
    try:
        if source.is_symlink() or not source.is_file():
            return False
        before = source.stat()
        with source.open("rb") as file:
            matches = file.read(len(data) + 1) == data
        after = source.stat()
        return matches and (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size) == (
            after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    except OSError:
        return False


class ImageToTextProject:
    """Manage a directory of archived images, generated descriptions, and named exports."""

    def __init__(self, root, name, images=(), descriptions=(), settings=None):
        self.root = Path(root)
        self.name = name
        self.images = tuple(images)
        self.descriptions = tuple(descriptions)
        self.settings = settings

    @property
    def file(self):
        """Return the project's JSON manifest."""
        return self.root / PROJECT_FILE

    def _directory(self, name):
        directory = self.root / name
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"The project directory cannot be used: {directory}")
        return directory

    def _asset(self, relative, directory):
        path = Path(relative)
        if path.is_absolute() or len(path.parts) != 2 or path.parts[0] != directory or path.name == "..":
            raise ValueError(f"Invalid project {directory} path: {relative}")
        target = self._directory(directory) / path.name
        if target.is_symlink():
            raise ValueError(f"Project assets cannot be symbolic links: {target}")
        return target

    @staticmethod
    def _create_root(directory, name):
        parent = Path(directory).expanduser().resolve(strict=True)
        if not parent.is_dir():
            raise ValueError("Choose an existing project directory.")
        create_folder = name is not None
        name = name.strip() if create_folder else parent.name
        if not name or not name.isprintable() or name in (".", "..") or "/" in name or "\\" in name:
            raise ValueError("Enter a project name without directory separators.")
        root = parent / name if create_folder else parent
        if create_folder:
            try:
                root.mkdir()
            except FileExistsError as exc:
                raise FileExistsError(f"Project folder already exists: {root}. Choose another name or open the existing project.") from exc
        return root, name

    @staticmethod
    def _remove_empty_directories(root):
        for path in (root / "images", root / "descriptions", root):
            try:
                path.rmdir()
            except OSError:
                pass

    @classmethod
    def create(cls, directory, name=None, *, settings=None):
        """Create a named project beneath a parent directory, or initialize an existing directory."""
        root, project_name = cls._create_root(directory, name)
        project = cls(root, project_name, settings=settings)
        try:
            if project.file.exists() or project.file.is_symlink():
                raise FileExistsError("This directory already contains an Image to Text project. Open it instead.")
            for asset_directory in ("images", "descriptions"):
                project._directory(asset_directory).mkdir(exist_ok=True)
            _write_new_file(project.file, json.dumps(project._payload(), indent=2).encode("utf-8"))
        except BaseException:
            if name is not None:
                # Only remove empty directories created for this attempt.
                cls._remove_empty_directories(root)
            raise
        return project

    @classmethod
    def load(cls, directory):
        """Read a project directory and validate the manifest's internal references."""
        root = Path(directory).expanduser().resolve(strict=True)
        file = root / PROJECT_FILE
        if file.is_symlink():
            raise ValueError("The project manifest cannot be a symbolic link.")
        data = json.loads(file.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("project_type") != PROJECT_TYPE or data.get("version") != 1
                or not isinstance(data.get("name"), str) or not data["name"]
                or Path(data["name"]).name != data["name"] or data["name"] in (".", "..")):
            raise ValueError("Choose an Image to Text project directory.")
        try:
            images = [ProjectImage(**item) for item in data["images"]]
            descriptions = [ProjectDescription(**{**item, "result": ImageDescription(**item["result"])})
                            for item in data["descriptions"]]
            settings = ProjectSettings(**data["settings"]) if data.get("settings") is not None else None
            if settings is None and descriptions:
                latest = max(descriptions, key=lambda item: item.number)
                settings = ProjectSettings(latest.model, latest.max_tokens, latest.prompt)
            project = cls(root, data["name"], images, descriptions, settings)
            image_numbers = {image.number for image in images}
            exports = [item.export_path for item in descriptions if item.export_path]
            if (len(image_numbers) != len(images) or len({item.path for item in images}) != len(images)
                    or len({item.number for item in descriptions}) != len(descriptions)
                    or len(set(exports)) != len(exports)):
                raise ValueError("Duplicate project image or description numbers.")
            for image in images:
                if (type(image.number) is not int or image.number < 1 or not isinstance(image.original_name, str)
                        or not isinstance(image.sha256, str)):
                    raise ValueError("Invalid project image number.")
                project.image_path(image)
            for item in descriptions:
                if (type(item.number) is not int or item.number < 1 or item.image_number not in image_numbers
                        or not isinstance(item.prompt, str) or not isinstance(item.model, str)
                        or not isinstance(item.result.text, str) or not isinstance(item.export_path, str)):
                    raise ValueError("Invalid project description reference.")
                if item.export_path:
                    project._asset(item.export_path, "descriptions")
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid Image to Text project records.") from exc
        return project

    def _payload(self):
        return {"project_type": PROJECT_TYPE, "version": 1, "name": self.name,
                "settings": asdict(self.settings) if self.settings is not None else None,
                "images": [asdict(image) for image in self.images],
                "descriptions": [asdict(item) for item in self.descriptions]}

    @contextmanager
    def _locked(self):
        lock = QLockFile(str(self.root / ".image-to-text.lock"))
        if not lock.tryLock(3000):
            raise RuntimeError("Another window is updating this project. Try again.")
        try:
            current = self.load(self.root)
            yield current
            self.images, self.descriptions, self.settings = current.images, current.descriptions, current.settings
        finally:
            lock.unlock()

    def save(self, settings=None):
        """Atomically save settings and restore any missing description text files."""
        with self._locked() as current:
            if settings is not None:
                current.settings = settings
            current._save_missing_exports(force=True)

    def restore_missing_descriptions(self):
        """Write missing story files from saved history and return the number restored."""
        if not any(self._needs_export(item) for item in self.descriptions):
            return 0
        with self._locked() as current:
            return current._save_missing_exports()

    def save_as(self, directory, name, *, settings=None):
        """Create an independently named project copy, retaining all recorded images and stories."""
        if name is None:
            raise ValueError("Enter a name for the project copy.")
        with self._locked() as current:
            root, project_name = self._create_root(directory, name)
            duplicate = ImageToTextProject(root, project_name, settings=settings or current.settings)
            created_files = []
            try:
                for folder in ("images", "descriptions"):
                    duplicate._directory(folder).mkdir()
                for image in current.images:
                    source = current.image_path(image)
                    prefix = f"{current.name}-{image.number:03d}"
                    revision = source.stem[len(prefix):] if source.stem.startswith(prefix) else ""
                    if not (revision.startswith("-r") and revision[2:].isdigit()):
                        revision = "-r01"
                    target = root / "images" / f"{project_name}-{image.number:03d}{revision}{source.suffix}"
                    _write_new_file(target, source.read_bytes())
                    created_files.append(target)
                    duplicate.images += (replace(image, path=target.relative_to(root).as_posix()),)
                for description in current.descriptions:
                    number = description.number
                    data = (description.result.text + "\n").encode("utf-8")
                    if description.export_path:
                        source = current._asset(description.export_path, "descriptions")
                        number_text = source.stem.removeprefix(f"{current.name}-")
                        number = int(number_text) if number_text.isdecimal() and int(number_text) > 0 else description.number
                        if source.is_file():
                            data = source.read_bytes()
                    _, target = duplicate._next_file("descriptions", number, ".txt")
                    _write_new_file(target, data)
                    created_files.append(target)
                    duplicate.descriptions += (replace(description, export_path=target.relative_to(root).as_posix()),)
                # Publish the manifest only after the referenced files have been copied.
                _write_new_file(duplicate.file, json.dumps(duplicate._payload(), indent=2).encode("utf-8"))
            except BaseException:
                for path in reversed(created_files):
                    path.unlink(missing_ok=True)
                self._remove_empty_directories(root)
                raise
        return duplicate

    def image_path(self, image):
        """Resolve an archived image without allowing paths outside the project."""
        return self._asset(image.path, "images")

    def story_name(self, description):
        """Return the numbered project story name, including any allocated export name."""
        return Path(description.export_path).stem if description.export_path else f"{self.name}-{description.number:03d}"

    def _next_file(self, directory, number, suffix, reserved=()):
        folder = self._directory(directory)
        folder.mkdir(exist_ok=True)
        while True:
            path = folder / f"{self.name}-{number:03d}{suffix}"
            if not path.exists() and not path.is_symlink() and path.name not in reserved:
                return number, path
            number += 1

    def record_description(self, source, image, result, *, prompt, model, max_tokens, model_name=""):
        """Archive the described image and numbered text file before removing the original.

        Return the image record, description record, and a warning if an original
        could not safely be removed. An existing archived image can have many descriptions.
        """
        source = Path(source).absolute()
        digest = hashlib.sha256(image.data).hexdigest()
        settings = ProjectSettings(model, max_tokens, prompt, model_name)
        warning = ""
        with self._locked() as current:
            source_path = source.resolve()
            existing = next((item for item in current.images if current.image_path(item) == source_path), None)
            matches = _source_matches(source, image.data)
            archived = existing if existing and existing.sha256 == digest and matches else None
            description_number = max((item.number for item in current.descriptions), default=0) + 1
            reserved = {Path(item.export_path).name for item in current.descriptions if item.export_path}
            description_number, export_path = current._next_file("descriptions", description_number, ".txt", reserved)
            new_path = None
            created_files = []
            try:
                if archived is None:
                    number = max((item.number for item in current.images), default=0) + 1
                    number, new_path = current._next_file("images", number, f"-r01{_IMAGE_SUFFIXES[image.format]}")
                    _write_new_file(new_path, image.data)
                    created_files.append(new_path)
                    archived = ProjectImage(number, new_path.relative_to(current.root).as_posix(), source.name, digest)
                    current.images += (archived,)
                _write_new_file(export_path, (result.text + "\n").encode("utf-8"))
                created_files.append(export_path)
                description = ProjectDescription(description_number, archived.number, prompt, model, max_tokens,
                                                 result, export_path.relative_to(current.root).as_posix())
                current.descriptions += (description,)
                current.settings = settings
                save_project(current.file, current._payload())
            except BaseException:
                for path in reversed(created_files):
                    path.unlink(missing_ok=True)
                raise
            # Remove the original only after its image, text file, and manifest have been saved.
            if new_path is not None and existing is None:
                if matches and _source_matches(source, image.data):
                    try:
                        source.unlink()
                    except OSError as exc:
                        warning = f"Original image could not be removed: {exc}"
                elif source.exists() or source.is_symlink():
                    warning = "Original image changed or is a symbolic link; its described snapshot was archived and the source was kept."
            elif new_path is not None:
                warning = "The archived image changed; a new image snapshot was saved and the existing file was kept."
        return archived, description, warning

    def _needs_export(self, description):
        return not description.export_path or not self._asset(description.export_path, "descriptions").is_file()

    def _write_description_file(self, description):
        data = (description.result.text + "\n").encode("utf-8")
        if description.export_path:
            path = self._asset(description.export_path, "descriptions")
            if path.is_file() and path.read_bytes() == data:
                return path, description, False
        else:
            path = self._directory("descriptions") / f"{self.name}-{description.number:03d}.txt"
        self._directory("descriptions").mkdir(exist_ok=True)
        reserved = {Path(item.export_path).name for item in self.descriptions
                    if item.export_path and item.number != description.number}
        if path.exists() or path.is_symlink() or path.name in reserved:
            next_number = max(item.number for item in self.descriptions) + 1
            _, path = self._next_file("descriptions", next_number, ".txt", reserved)
        _write_new_file(path, data)
        return path, replace(description, export_path=path.relative_to(self.root).as_posix()), True

    def _save_missing_exports(self, *, force=False):
        created_files = []
        descriptions = []
        try:
            for description in self.descriptions:
                if self._needs_export(description):
                    path, description, created = self._write_description_file(description)
                    if created:
                        created_files.append(path)
                descriptions.append(description)
            self.descriptions = tuple(descriptions)
            if created_files or force:
                save_project(self.file, self._payload())
        except BaseException:
            for path in reversed(created_files):
                path.unlink(missing_ok=True)
            raise
        return len(created_files)

    def export_description(self, number):
        """Save a generated story as numbered UTF-8 text, preserving existing files."""
        with self._locked() as current:
            description = next((item for item in current.descriptions if item.number == number), None)
            if description is None:
                raise ValueError("This description no longer exists in the project.")
            path, updated, created = current._write_description_file(description)
            if not created:
                return path
            current.descriptions = tuple(updated if item.number == number else item for item in current.descriptions)
            try:
                save_project(current.file, current._payload())
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return path
