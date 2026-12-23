#!/usr/bin/env python3
"""Build a directly installable Debian package for Venice.ai Tools and Suno."""

import argparse
from email.utils import formatdate
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from install import APPLICATIONS, COMMANDS, SOURCE


PACKAGE = "venice-ai-tools"
VERSION = "0.1.0"
PACKAGING = SOURCE / "packaging/debian"
DEPENDENCIES = (
    "python3 (>= 3.10), python3-venv, ffmpeg, ca-certificates, "
    "fonts-dejavu-core, libegl1, libgl1, libglib2.0-0t64 | libglib2.0-0, "
    "libpulse0, libasound2t64 | libasound2, libdbus-1-3, libfontconfig1, "
    "libxkbcommon0, libxkbcommon-x11-0, libx11-xcb1, libxcb-cursor0, "
    "libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-render-util0, "
    "libxcb-randr0, libxcb-shape0, libxcb-sync1, libxcb-xfixes0, libxcb-xkb1"
)


def _copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    destination.chmod(0o644)


def _write(path, contents, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    path.chmod(mode)


def _write_gzip(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(contents.encode("utf-8"), mtime=0))
    path.chmod(0o644)


def _stage_payload(root):
    app = root / "usr/share" / PACKAGE
    # Stage the applications and the internal shared installation and runtime helpers.
    files = ["install.py", "requirements.txt", "LICENSE", "COPYING.GPL", "NOTICE"]
    files.extend(f"{command}.py" for command in COMMANDS)
    files.extend(str(path.relative_to(SOURCE)) for path in (SOURCE / "modules").glob("*.py"))
    for filename in files:
        _copy(SOURCE / filename, app / filename)
    _copy(PACKAGING / "configure_runtime.py", app / "configure_runtime.py")
    _copy(PACKAGING / "launch.sh", app / "launch")
    (app / "launch").chmod(0o755)

    for command in COMMANDS:
        _write(root / "usr/bin" / command,
               "#!/bin/sh\n"
               "# Launch the application with the package-configured Python environment.\n"
               f'exec /usr/share/{PACKAGE}/launch {command} "$@"\n', 0o755)

    for brand in ("venice", "suno"):
        _copy(SOURCE / f"images/logos/{brand}/{brand}-tile-32.png",
              root / f"usr/share/icons/hicolor/32x32/apps/{PACKAGE}-{brand}.png")
    for command, (name, categories) in APPLICATIONS.items():
        brand = "suno" if command.startswith("suno-") else "venice"
        _write(root / f"usr/share/applications/io.github.muman613.{command}.desktop",
               f"[Desktop Entry]\nType=Application\nName={name}\n"
               f"Exec=/usr/bin/{command}\nIcon={PACKAGE}-{brand}\nTerminal=false\nCategories={categories}\n")

    docs = root / "usr/share/doc" / PACKAGE
    manual = (SOURCE / "docs/linux-installer-user-manual.md").read_text(encoding="utf-8")
    _write(docs / "README.md", manual.replace("../images/installer/installation.png", "installation.png"))
    _copy(SOURCE / "images/installer/installation.png", docs / "installation.png")
    _write(docs / "copyright", (SOURCE / "NOTICE").read_text(encoding="utf-8") +
           f"\nThe license texts are installed under /usr/share/{PACKAGE}/.\n"
           "On Debian systems the LGPLv3 is also available in /usr/share/common-licenses/LGPL-3.\n")


def _stage_package_docs(root, version):
    docs = root / "usr/share/doc" / PACKAGE
    date = formatdate(int(os.environ["SOURCE_DATE_EPOCH"]) if "SOURCE_DATE_EPOCH" in os.environ else None)
    changelog = "changelog.Debian.gz" if "-" in version else "changelog.gz"
    _write_gzip(docs / changelog,
                f"{PACKAGE} ({version}) unstable; urgency=medium\n\n"
                "  * Package the Venice.ai Tools applications and configure their runtime.\n\n"
                f" -- Michael Uman <muman613@gmail.com>  {date}\n")

    descriptions = {command: name for command, (name, _) in APPLICATIONS.items()}
    descriptions.update({"suno-library": "Suno music library command-line utility",
                         "list-models": "list matching Venice AI models"})
    for command, description in descriptions.items():
        _write_gzip(root / f"usr/share/man/man1/{command}.1.gz",
                    f'.TH {command.upper()} 1 "" "{version}" "Venice.ai Tools"\n'
                    f".SH NAME\n{command} \\- {description}\n"
                    f".SH SYNOPSIS\n.B {command}\n"
                    f".SH DESCRIPTION\n{description}. Part of the Venice.ai Tools and Suno multimedia suite.\n"
                    "See the project documentation for application-specific usage.\n"
                    f".SH FILES\n.I /usr/share/doc/{PACKAGE}/README.md\n"
                    "Contains installation and upgrade instructions.\n"
                    ".SH SEE ALSO\nhttps://github.com/muman613/venice.ai-tools\n")


def build_package(version, output_dir):
    """Build the application .deb and return its path."""
    subprocess.run(["dpkg", "--validate-version", version], check=True)
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{PACKAGE}_{version.split(':')[-1]}_all.deb"
    with tempfile.TemporaryDirectory(prefix=".venice-deb-", dir=output_dir) as temporary:
        root = Path(temporary) / "package"
        _stage_payload(root)
        _stage_package_docs(root, version)
        payload = sorted(path for path in root.rglob("*") if path.is_file())
        installed_size = (sum(path.stat().st_size for path in payload) + 1023) // 1024
        _write(root / "DEBIAN/control",
               f"Package: {PACKAGE}\nVersion: {version}\nArchitecture: all\n"
               "Maintainer: Michael Uman <muman613@gmail.com>\n"
               "Section: utils\nPriority: optional\n"
               f"Installed-Size: {installed_size}\nDepends: {DEPENDENCIES}\n"
               "Recommends: desktop-file-utils\n"
               "Homepage: https://github.com/muman613/venice.ai-tools\n"
               "Description: Venice.ai Tools and Suno multimedia suite\n"
               " Desktop applications for text, image, video and audio generation,\n"
               " music projects and post-processing, with command-line utilities.\n"
               " Configures the suite's Python dependencies during package installation.\n")
        for script in ("postinst", "postrm"):
            _copy(PACKAGING / script, root / "DEBIAN" / script)
            (root / "DEBIAN" / script).chmod(0o755)
        _write(root / "DEBIAN/md5sums", "".join(
            f"{hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()}  {path.relative_to(root)}\n"
            for path in payload
        ))
        # Package directories must remain traversable even under a restrictive umask.
        root.chmod(0o755)
        for directory in root.rglob("*"):
            if directory.is_dir():
                directory.chmod(0o755)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(root),
                        str(Path(temporary) / filename)], check=True)
        # Publish only a successfully built archive to the requested output directory.
        package = output_dir / filename
        (Path(temporary) / filename).replace(package)
    return package


def main():
    """Parse build options and create the application package without root privileges."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=VERSION, help=f"Debian package version (default: {VERSION}).")
    parser.add_argument("--output-dir", type=Path, default=SOURCE / "dist", help="Directory for the .deb file.")
    args = parser.parse_args()
    try:
        package = build_package(args.version, args.output_dir)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Package build failed: {exc}\n")
    print(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
