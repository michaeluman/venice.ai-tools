"""Generate and apply reviewed filename and description suggestions for local images."""

import ctypes
from dataclasses import dataclass, replace
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from modules.image_edit import IMAGE_FORMATS, MAX_IMAGE_BYTES
from modules.image_to_text import (
    DEFAULT_MAX_TOKENS, DEFAULT_MODEL, ImageToTextError, describe_image, load_image,
)
from modules.image_to_text_project import PROJECT_FILE


DATABASE_NAME = "image-descriptions.sqlite3"
CATALOG_PROMPT = (
    'Describe the visible contents of this image and suggest a short, descriptive filename. '
    'Return only a JSON object with two string fields: "filename" (a lowercase, '
    'hyphen-separated filename stem without a directory or extension) and "description" '
    '(a factual description of the subjects, setting, composition, lighting and readable text). '
    'Use only what is visible. Do not include Markdown or additional keys.'
)


@dataclass(frozen=True)
class CatalogSuggestion:
    """A proposed filename and description tied to the bytes submitted to Venice."""

    source: Path
    filename: str
    description: str
    sha256: str
    model: str


def _directory(directory):
    root = Path(directory).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Choose an existing image directory.")
    if any((parent / PROJECT_FILE).is_file() for parent in (root, *root.parents)):
        raise ValueError("Choose a directory outside Image to Text projects to protect their archived image links.")
    return root


def scan_directory(directory):
    """Return sorted, supported regular image paths directly inside a directory."""
    root = _directory(directory)
    return tuple(sorted((path for path in root.iterdir() if not path.is_symlink()
                         and path.is_file() and path.suffix.lower() in IMAGE_FORMATS),
                        key=lambda path: (path.name.casefold(), path.name)))


def suggest_image(source, *, model=DEFAULT_MODEL, api_key=None, max_tokens=DEFAULT_MAX_TOKENS):
    """Request one structured suggestion using the original local image bytes."""
    source = Path(source).absolute()
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Source image is missing or is a symbolic link: {source.name}")
    image = load_image(source)
    result = describe_image(image, CATALOG_PROMPT, model=model, api_key=api_key, max_tokens=max_tokens)
    if result.truncated:
        raise ImageToTextError("Venice reached the token limit. Increase Max tokens and retry.")
    content = result.text.strip()
    # Some models wrap JSON in a Markdown code block despite the instruction.
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\s*```", content, re.IGNORECASE | re.DOTALL)
    if fence:
        content = fence[1]
    try:
        data = json.loads(content)
        filename, description = data["filename"], data["description"]
        if (not isinstance(filename, str) or not filename.strip()
                or not isinstance(description, str) or not description.strip()):
            raise ValueError("Empty or non-text fields")
    except (ValueError, KeyError, TypeError) as exc:
        raise ImageToTextError("Venice returned an invalid filename or description. Retry the image.") from exc
    # Treat all model output as untrusted text and preserve the original extension.
    if Path(filename).suffix.lower() in IMAGE_FORMATS:
        filename = Path(filename).stem
    stem = re.sub(r"[^a-z0-9]+", "-", filename.lower()).strip("-")[:120].rstrip("-") or "image"
    return CatalogSuggestion(source, stem + source.suffix, description.strip(),
                             hashlib.sha256(image.data).hexdigest(), model)


def unique_suggestion(suggestion, occupied):
    """Return a suggestion with a numbered suffix if its filename is already reserved."""
    used = {name.casefold() for name in occupied if name != suggestion.source.name}
    proposed = Path(suggestion.filename)
    name = proposed.name
    number = 2
    while name.casefold() in used:
        name = f"{proposed.stem}-{number}{proposed.suffix}"
        number += 1
    return replace(suggestion, filename=name)


def _validate_filename(source, filename):
    if (not filename or filename != filename.strip() or not filename.isprintable()
            or filename.startswith(".") or "/" in filename or "\\" in filename
            or len(os.fsencode(filename)) > 255 or Path(filename).suffix != source.suffix
            or not Path(filename).stem):
        raise ValueError(f"Invalid suggested filename for {source.name}. Use a filename ending in {source.suffix}.")


def _verify_source(source, digest):
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Source image is missing or is a symbolic link: {source.name}")
    # Check the exact bytes again before any filename is changed.
    with source.open("rb") as image:
        contents = image.read(MAX_IMAGE_BYTES + 1)
    if hashlib.sha256(contents).hexdigest() != digest:
        raise ValueError(f"Source image changed since generation: {source.name}. Scan again to refresh the queue.")


def _rename_exclusive(source, target):
    """Move a regular file within its directory without replacing any existing path."""
    if sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is not None:
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            # AT_FDCWD resolves absolute paths; RENAME_NOREPLACE makes the move exclusive.
            if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) == 0:
                return
            error = ctypes.get_errno()
            if error not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
                raise OSError(error, os.strerror(error), target)
    elif os.name == "nt":
        # Windows os.rename already fails when the destination exists.
        os.rename(source, target)
        return
    # On systems without an exclusive rename, a hard link reserves the new name
    # while keeping the image bytes available until the old name is removed.
    os.link(source, target, follow_symlinks=False)
    try:
        source.unlink()
    except BaseException:
        target.unlink()
        raise


def apply_catalog(directory, suggestions):
    """Apply reviewed suggestions and return the database path.

    Store a single record per current filename with a directory-relative image
    link. Validate the entire batch first; rollback renamed files and database
    changes on failure. Existing files are never intentionally replaced.
    """
    root = _directory(directory)
    suggestions = tuple(suggestions)
    if not suggestions:
        raise ValueError("Select at least one reviewed suggestion.")
    database = root / DATABASE_NAME
    if database.is_symlink() or (database.exists() and not database.is_file()):
        raise ValueError(f"Cannot use database path: {database}")
    connection = sqlite3.connect(database)
    moved = []
    try:
        # Serialize catalog writers, including other instances of the application.
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""CREATE TABLE IF NOT EXISTS image_descriptions (
            image_path TEXT PRIMARY KEY NOT NULL,
            original_name TEXT NOT NULL,
            description TEXT NOT NULL,
            model TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        occupied = {path.name for path in root.iterdir()}
        sources = set()
        destinations = set()
        for suggestion in suggestions:
            source = suggestion.source
            name = suggestion.filename
            if source.parent != root or source.suffix.lower() not in IMAGE_FORMATS or source in sources:
                raise ValueError(f"Invalid or duplicate source: {source}")
            _validate_filename(source, name)
            if not suggestion.description.strip():
                raise ValueError(f"Enter a description for {source.name}.")
            if name.casefold() in destinations or any(
                    existing != source.name and existing.casefold() == name.casefold() for existing in occupied):
                raise FileExistsError(f"The suggested filename {name} is already in use. Choose another name.")
            if name != source.name and connection.execute(
                    "SELECT 1 FROM image_descriptions WHERE image_path = ? COLLATE NOCASE AND image_path != ?",
                    (name, source.name)).fetchone():
                raise FileExistsError(f"A catalog record already uses {name}. Choose another name.")
            _verify_source(source, suggestion.sha256)
            sources.add(source)
            destinations.add(name.casefold())
        for suggestion in suggestions:
            source = suggestion.source
            target = root / suggestion.filename
            _verify_source(source, suggestion.sha256)
            if target != source:
                _rename_exclusive(source, target)
                moved.append((source, target))
                _verify_source(target, suggestion.sha256)
            connection.execute("""INSERT INTO image_descriptions
                (image_path, original_name, description, model, sha256)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(image_path) DO UPDATE SET description=excluded.description,
                original_name=excluded.original_name, model=excluded.model, sha256=excluded.sha256,
                updated_at=CURRENT_TIMESTAMP""",
                (target.name, source.name, suggestion.description.strip(), suggestion.model, suggestion.sha256))
            if target != source:
                connection.execute("DELETE FROM image_descriptions WHERE image_path = ?", (source.name,))
        connection.commit()
    except BaseException as exc:
        rollback_errors = []
        for source, target in reversed(moved):
            try:
                _rename_exclusive(target, source)
            except OSError as error:
                rollback_errors.append(f"{target.name}: {error}")
        connection.rollback()
        if rollback_errors:
            raise RuntimeError(f"Catalog update failed: {exc}. Could not restore: {'; '.join(rollback_errors)}") from exc
        raise
    finally:
        connection.close()
    return database
