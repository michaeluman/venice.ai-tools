#!/usr/bin/env python3
"""Install the Venice.ai Tools and Suno suite for the current Linux user."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parent
APPLICATIONS = {
    "venice-ai-story-writer": ("Venice AI Story Writer", "Office;"),
    "venice-ai-image": ("Venice AI Image Generator", "Graphics;"),
    "venice-ai-image-edit": ("Venice AI Image Editor", "Graphics;"),
    "venice-ai-image-to-text": ("Venice AI Image to Text", "Graphics;"),
    "venice-ai-character-editor": ("Venice AI Character Editor", "Graphics;"),
    "venice-ai-video": ("Venice AI Video Generator", "AudioVideo;Video;"),
    "venice-ai-video-project": ("Venice AI Video Project Builder", "AudioVideo;Video;"),
    "venice-ai-slideshow-project": ("Venice AI Music Slideshow", "AudioVideo;Video;"),
    "venice-ai-video-classic": ("Venice AI Classic Video Generator", "AudioVideo;Video;"),
    "venice-ai-tts": ("Venice AI Text to Speech", "AudioVideo;Audio;"),
    "venice-ai-audio-post-processing": ("Venice AI Audio Post-Processing", "AudioVideo;Audio;"),
    "suno-ai-music-project": ("Suno AI Music Project", "AudioVideo;Audio;"),
}
# Include the additional editors when their entry points are in the source tree.
for command, metadata in (
    ("venice-ai-nlve", ("Venice AI Non-linear Video Editor", "AudioVideo;Video;")),
    ("venice-ai-production", ("Venice AI Production Project", "AudioVideo;Video;")),
):
    if (SOURCE / f"{command}.py").is_file():
        APPLICATIONS[command] = metadata
COMMANDS = (*APPLICATIONS, "suno-library", "list-models")
MARKER = ".venice-ai-tools-install"


def _xdg_directory(variable, default):
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else Path.home() / default


def default_destination():
    """Return the default per-user installation directory as a Path."""
    return _xdg_directory("XDG_DATA_HOME", ".local/share") / "venice-ai-tools"


@contextmanager
def _install_lock(config):
    import fcntl

    config.mkdir(parents=True, exist_ok=True)
    with (config / "install.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("A Venice.ai Tools installation is already running.") from exc
        yield


def _write_file(path, content, mode=0o644):
    # Replace generated files atomically so shells and desktop menus see full entries.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(content.encode("utf-8"))
            staged.close()
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _prepare_destination(destination):
    marker = destination / MARKER
    current = destination / "current"
    destination.mkdir(parents=True, exist_ok=True)
    if not marker.is_file():
        if any(destination.iterdir()):
            raise ValueError(f"Choose an empty directory or a Venice.ai Tools installation: {destination}")
        marker.touch()
    if current.is_symlink():
        previous = destination / current.readlink()
        if (previous.parent == destination and previous.name.startswith("release-")
                and (previous / MARKER).is_file() and not previous.is_symlink()):
            return previous
    elif not current.exists():
        return None
    raise ValueError(f"Unexpected launcher link in {destination}. Choose a different destination.")


def _running_releases(destination):
    """Find releases used by this user's processes, including older launchers without locks."""
    prefix = os.fsencode(str(destination) + os.sep)
    active = set()
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            if os.getuid() != 0 and process.stat().st_uid != os.getuid():
                continue
            arguments = (process / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        for argument in arguments:
            if argument.startswith(prefix):
                name = os.fsdecode(argument[len(prefix):].split(b"/", 1)[0])
                if name.startswith("release-"):
                    active.add((destination / name).resolve())
    return active


def _remove_unused_releases(destination, current):
    """Reclaim obsolete managed releases only when no installed process needs them."""
    import fcntl

    for release in destination.glob("release-*"):
        marker = release / MARKER
        if release == current or release.is_symlink() or not marker.is_file():
            continue
        try:
            with marker.open("rb") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    print(f"Keeping an installation that is in use: {release}")
                    continue
                if release in _running_releases(destination):
                    print(f"Keeping an installation that is in use: {release}")
                    continue
                shutil.rmtree(release)
        except OSError as exc:
            print(f"Could not remove the previous installation at {release}: {exc}", file=sys.stderr)


def _create_environment(venv, requirements, *, pip_options=()):
    """Create a private virtual environment and install the supplied requirements."""
    python = venv / "bin" / "python"
    print("Creating the Python environment and installing dependencies…", flush=True)
    subprocess.run([sys.executable, "-Im", "venv", str(venv)], check=True)
    subprocess.run([str(python), "-Im", "pip", "install", *pip_options, "-r", str(requirements)], check=True)


def _publish_release(release, destination):
    """Switch the stable link to a fully prepared release atomically."""
    pending_link = release / "publish"
    pending_link.symlink_to(release.name, target_is_directory=True)
    pending_link.replace(destination / "current")


def _build_release(release, destination):
    app = release / "app"
    bin_dir = release / "bin"
    icons = release / "icons"
    for directory in (app / "modules", bin_dir, icons):
        directory.mkdir(parents=True)
    for module in (SOURCE / "modules").glob("*.py"):
        shutil.copyfile(module, app / "modules" / module.name)
    for command in COMMANDS:
        shutil.copyfile(SOURCE / f"{command}.py", app / f"{command}.py")
    shutil.copyfile(SOURCE / "requirements.txt", app / "requirements.txt")
    for filename in ("LICENSE", "COPYING.GPL", "NOTICE"):
        shutil.copyfile(SOURCE / filename, app / filename)
    shutil.copyfile(SOURCE / "images/logos/venice/venice-keys-deep-blue.png", icons / "venice.png")
    shutil.copyfile(SOURCE / "images/logos/suno/suno-icon.png", icons / "suno.png")

    # TTS writes beside its script. Keep that log at the selected destination across upgrades.
    (app / "venice-ai-tts.log").symlink_to(destination / "venice-ai-tts.log")
    venv = release / "venv"
    python = venv / "bin" / "python"
    _create_environment(venv, app / "requirements.txt")

    flock = shutil.which("flock")
    for command in COMMANDS:
        entry = shlex.join((str(python), "-Es", str(app / f"{command}.py")))
        launcher = f'#!/bin/sh\nexec {entry} "$@"\n'
        if flock:
            marker = shlex.quote(str(release / MARKER))
            current = shlex.quote(str(destination / "current"))
            stable = shlex.quote(str(destination / "current" / "bin" / command))
            launcher = (
                "#!/bin/sh\n"
                "# Hold a shared release lock while the application is running.\n"
                "launch() {\n"
                f"    if {shlex.quote(flock)} -s -n 9 && [ -x {shlex.quote(str(python))} ]; then\n"
                f'        exec {entry} "$@"\n'
                "    fi\n"
                "    return 1\n"
                "}\n"
                f'launch "$@" 9<{marker}\n'
                "# A concurrent upgrade may have retired this release before it could launch.\n"
                f'if [ "$(readlink {current})" != {shlex.quote(release.name)} ]; then\n'
                f'    exec {stable} "$@"\n'
                "fi\n"
                'printf "%s\\n" "The installed release is unavailable." >&2\n'
                "exit 1\n"
            )
        (bin_dir / command).write_text(launcher, encoding="utf-8")
        (bin_dir / command).chmod(0o755)
    (release / MARKER).touch()


def _desktop_directory():
    desktop = Path.home() / "Desktop"
    xdg_user_dir = shutil.which("xdg-user-dir")
    if xdg_user_dir:
        result = subprocess.run([xdg_user_dir, "DESKTOP"], capture_output=True, text=True)
        if result.returncode == 0:
            desktop = Path(result.stdout.rstrip("\n"))
    if desktop.is_absolute() and desktop.is_dir() and desktop.resolve() != Path.home().resolve():
        return desktop
    return None


def _desktop_string(value):
    return str(value).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def _desktop_exec(path):
    # Exec quoting is applied after desktop-entry string escaping.
    value = str(path).replace("%", "%%")
    quoted = '"' + "".join("\\" + char if char in '\\"$`' else char for char in value) + '"'
    return f"/bin/sh {_desktop_string(quoted)}"


def _run_desktop_utility(executable, *args):
    """Run an optional desktop utility without failing the installation."""
    try:
        result = subprocess.run([executable, *args], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _install_desktop_entries(current, data_dir, desktop):
    menu = data_dir / "applications"
    menu.mkdir(parents=True, exist_ok=True)
    gio = shutil.which("gio") if desktop else None
    trust_failed = False
    for command, (name, categories) in APPLICATIONS.items():
        icon = "suno.png" if command.startswith("suno-") else "venice.png"
        filename = f"io.github.muman613.{command}.desktop"
        content = (
            f"[Desktop Entry]\nType=Application\nName={name}\n"
            f"Exec={_desktop_exec(current / 'bin' / command)}\n"
            f"Icon={_desktop_string(current / 'icons' / icon)}\n"
            f"Terminal=false\nCategories={categories}\n"
        )
        _write_file(menu / filename, content)
        if desktop:
            shortcut = desktop / filename
            _write_file(shortcut, content, mode=0o755)
            # GNOME Desktop Icons also requires trusted metadata on executable launchers.
            if not gio or not _run_desktop_utility(gio, "set", "-t", "string", str(shortcut),
                                                   "metadata::trusted", "true"):
                trust_failed = True

    if trust_failed:
        print("Could not mark all desktop shortcuts trusted automatically. If prompted, "
              "right-click a shortcut and select Allow Launching.", file=sys.stderr)
    refresh_menu = shutil.which("update-desktop-database")
    if refresh_menu and not _run_desktop_utility(refresh_menu, str(menu)):
        print(f"Could not refresh the application menu database at {menu}.", file=sys.stderr)


def _configure_path(config, bin_dir):
    path_script = config / "path.sh"
    quoted = shlex.quote(str(path_script))
    hook = f"[ ! -r {quoted} ] || . {quoted}"
    home = Path.home()
    login_profiles = (home / ".bash_profile", home / ".bash_login", home / ".profile")
    login = next((profile for profile in login_profiles if profile.is_file()), login_profiles[-1])
    for profile in (home / ".bashrc", login):
        if profile.exists() and hook.encode() in profile.read_bytes().splitlines():
            continue
        with profile.open("a", encoding="utf-8") as stream:
            stream.write(f"\n# Venice.ai Tools\n{hook}\n")
    directory = shlex.quote(str(bin_dir))
    _write_file(path_script, (
        "# Add the installed commands once, including when a login shell sources .bashrc.\n"
        'case ":${PATH-}:" in\n'
        f'    *:{directory}:*) ;;\n'
        f'    *) export PATH={directory}${{PATH:+":$PATH"}} ;;\n'
        "esac\n"
    ))
    return path_script


def _install(destination, data_dir, config):
    if any(char in str(destination) for char in ":\n\r"):
        raise ValueError("The destination cannot contain a colon or line break.")
    for command in ("ffmpeg", "ffprobe"):
        if not shutil.which(command):
            raise ValueError(f"{command} is required. Install FFmpeg first (Ubuntu/Debian: sudo apt install ffmpeg).")

    with _install_lock(config):
        previous = _prepare_destination(destination)
        _remove_unused_releases(destination, previous)
        desktop = _desktop_directory()
        current = destination / "current"
        release = Path(tempfile.mkdtemp(dir=destination, prefix="release-"))
        try:
            _build_release(release, destination)
            # Keep the virtual environment at its original path and switch the stable symlink.
            _publish_release(release, destination)
        finally:
            if not current.is_symlink() or current.readlink() != Path(release.name):
                shutil.rmtree(release)
        _remove_unused_releases(destination, release)
        _install_desktop_entries(current, data_dir, desktop)
        path_script = _configure_path(config, current / "bin")

    print(f"Installed {len(COMMANDS)} commands in {current / 'bin'}.")
    print(f"Added {len(APPLICATIONS)} application menu entries in {data_dir / 'applications'}.")
    if desktop:
        print(f"Added desktop shortcuts in {desktop}.")
    print(f"Open a new Bash terminal or run `. {shlex.quote(str(path_script))}`.")


def main():
    """Start the CLI or graphical installer and return a shell status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", help="Installation directory (skip the text prompt or pre-fill the GUI).")
    parser.add_argument("--gui", action="store_true", help="Open the graphical installer (requires Tkinter).")
    args = parser.parse_args()
    if sys.platform != "linux" or sys.version_info < (3, 10):
        parser.error("This installer requires Linux and Python 3.10 or newer.")

    data_dir = _xdg_directory("XDG_DATA_HOME", ".local/share")
    config = _xdg_directory("XDG_CONFIG_HOME", ".config") / "venice-ai-tools"
    default = default_destination()
    if args.gui:
        try:
            from install_gui import run_gui
        except ImportError as exc:
            print(f"Could not load the graphical installer: {exc}. "
                  "On Ubuntu/Debian, install python3-tk.", file=sys.stderr)
            return 1
        return run_gui(args.destination or str(default))

    try:
        selected = args.destination
        if selected is None:
            selected = input(f"Installation directory [{default}]: ")
        destination = Path(selected).expanduser().resolve() if selected else default.resolve()
        _install(destination, data_dir, config)
    except (EOFError, KeyboardInterrupt):
        print("\nInstallation canceled.", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Installation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
