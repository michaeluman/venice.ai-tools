"""Configure the private Python runtime used by the Debian application package."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from install import MARKER, SOURCE, _create_environment, _prepare_destination, _publish_release, _remove_unused_releases


def configure_runtime(destination):
    """Install the suite requirements, reusing a completed compatible Python environment.

    A failed configuration leaves the previous runtime available. Debian's package
    lock serializes calls made by the package configuration script.
    """
    destination = Path(destination)
    if destination.is_symlink():
        raise ValueError(f"Unexpected runtime directory link: {destination}")
    requirements = SOURCE / "requirements.txt"
    fingerprint = hashlib.sha256(sys.implementation.cache_tag.encode() + b"\0" + requirements.read_bytes()).hexdigest()
    previous = _prepare_destination(destination)
    _remove_unused_releases(destination, previous)
    if previous:
        stamp = previous / "requirements.sha256"
        if (stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == fingerprint
                and os.access(previous / "venv/bin/python", os.X_OK)):
            print(f"Using existing Python environment in {previous / 'venv'}.", flush=True)
            return

    release = Path(tempfile.mkdtemp(dir=destination, prefix="release-"))
    current = destination / "current"
    try:
        # Mark the managed directory before installing so a later run can reclaim it
        # if dpkg is interrupted before the environment is published.
        (release / MARKER).touch()
        venv = release / "venv"
        _create_environment(venv, requirements,
                            pip_options=("--no-input", "--no-cache-dir", "--disable-pip-version-check"))
        subprocess.run([str(venv / "bin/python"), "-Im", "pip", "check"], check=True)
        (release / "requirements.sha256").write_text(f"{fingerprint}\n", encoding="utf-8")
        # Keep the new environment private until pip has finished installing it.
        release.chmod(0o755)
        _publish_release(release, destination)
    finally:
        if not current.is_symlink() or current.readlink() != Path(release.name):
            shutil.rmtree(release)
    _remove_unused_releases(destination, release)


def main():
    """Configure the system-wide runtime and report a package configuration failure."""
    try:
        configure_runtime(Path("/var/lib/venice-ai-tools"))
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Could not configure the Venice.ai Tools Python environment: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
