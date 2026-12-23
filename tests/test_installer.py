"""Offline integration checks for the Linux installer and its launchers."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import install


@unittest.skipUnless(sys.platform == "linux", "The installer targets Linux.")
class InstallerTests(unittest.TestCase):
    """Exercise a disposable install, keeping system profiles and projects out of the test."""

    def setUp(self):
        """Create a small source tree that uses no network dependencies."""
        temporary = tempfile.TemporaryDirectory(prefix="venice-install-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.desktop = self.home / "Desktop"
        self.desktop.mkdir(parents=True)
        self.config = self.home / "settings"
        self.config.mkdir()
        (self.config / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Desktop"\n')
        self.data = self.home / "data"
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.config),
                        XDG_DATA_HOME=str(self.data), PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1")
        desktop_tools = self.root / "desktop-tools"
        desktop_tools.mkdir()
        self.desktop_log = self.root / "desktop-utilities.jsonl"
        self.env["PATH"] = str(desktop_tools) + os.pathsep + self.env.get("PATH", os.defpath)
        self.env["VENICE_TEST_DESKTOP_LOG"] = str(self.desktop_log)
        for tool in ("gio", "update-desktop-database"):
            executable = desktop_tools / tool
            executable.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "name = Path(sys.argv[0]).name\n"
                "if name == 'gio':\n"
                "    assert os.access(sys.argv[4], os.X_OK)\n"
                "with open(os.environ['VENICE_TEST_DESKTOP_LOG'], 'a') as log:\n"
                "    log.write(json.dumps([name, *sys.argv[1:]]) + '\\n')\n"
                "if name == 'gio' and os.environ.get('VENICE_TEST_GIO_FAIL') == '1':\n"
                "    sys.exit(1)\n"
            )
            executable.chmod(0o755)
        self.dest = self.home / "Venice & Suno's $Apps"
        self.source = self.root / "source"
        (self.source / "modules").mkdir(parents=True)
        shutil.copyfile(install.SOURCE / "install.py", self.source / "install.py")
        for filename in ("LICENSE", "COPYING.GPL", "NOTICE"):
            shutil.copyfile(install.SOURCE / filename, self.source / filename)
        shutil.copytree(install.SOURCE / "images/logos", self.source / "images/logos")
        (self.source / "modules/demo.py").write_text('MESSAGE = "shared fixture"\n')
        self.requirements = self.source / "requirements.txt"
        self.requirements.touch()
        for command in install.COMMANDS:
            (self.source / f"{command}.py").write_text(
                "import json, os, sys\n"
                "from modules.demo import MESSAGE\n"
                "print(json.dumps([MESSAGE, os.getcwd(), sys.prefix, *sys.argv[1:]]))\n"
            )

    def _run_installer(self, *args, answer=None, check=True):
        return subprocess.run(
            [sys.executable, str(self.source / "install.py"), *args],
            cwd=self.root, env=self.env, input=answer, text=True, capture_output=True,
            check=check, timeout=60,
        )

    def test_launcher_path_desktop_entries_and_retry(self):
        """A failed upgrade leaves launchers usable and a retry replaces the managed release."""
        original_profile = "# Existing profile content\n"
        bashrc = self.home / ".bashrc"
        login = self.home / ".bash_profile"
        bashrc.write_text(original_profile)
        login.write_text(original_profile)
        first = self._run_installer(answer=f"{self.dest}\n")
        self.assertIn("Installation directory", first.stdout)
        current = self.dest / "current"
        release = current.resolve()
        commands = {script.stem for script in install.SOURCE.glob("*.py")} - {"install"}
        self.assertEqual({path.name for path in (current / "bin").iterdir()}, commands)
        for filename in ("LICENSE", "COPYING.GPL", "NOTICE"):
            self.assertEqual((current / "app" / filename).read_bytes(),
                             (self.source / filename).read_bytes())

        entries = self.data / "applications"
        self.assertEqual(len(list(entries.glob("*.desktop"))), len(install.APPLICATIONS))
        for command in install.APPLICATIONS:
            filename = f"io.github.muman613.{command}.desktop"
            entry = entries / filename
            shortcut = self.desktop / filename
            self.assertEqual(entry.read_text(), shortcut.read_text())
            self.assertTrue(os.access(shortcut, os.X_OK))
            icon = next(line[5:] for line in entry.read_text().splitlines() if line.startswith("Icon="))
            self.assertTrue(Path(icon).is_file())
        desktop_calls = [
            ["gio", "set", "-t", "string", str(self.desktop / f"io.github.muman613.{command}.desktop"),
             "metadata::trusted", "true"]
            for command in install.APPLICATIONS
        ] + [["update-desktop-database", str(entries)]]
        self.assertEqual([json.loads(line) for line in self.desktop_log.read_text().splitlines()],
                         desktop_calls)

        self.requirements.write_text("venice-installer-missing-test-package==1\n")
        failed = self._run_installer("--destination", str(self.dest), check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(list(self.dest.glob("release-*")), [release])
        self.assertEqual(current.resolve(), release)
        launch = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c",
             '. "$HOME/.bash_profile"; . "$HOME/.bashrc"; printf "%s\n" "$PATH"; suno-library "a b"'],
            cwd=self.root, env=self.env, text=True, capture_output=True, check=True, timeout=10,
        )
        path, application_output = launch.stdout.splitlines()
        self.assertEqual(path.split(":").count(str(current / "bin")), 1)
        self.assertEqual(json.loads(application_output),
                         ["shared fixture", str(self.root), str(release / "venv"), "a b"])

        (self.dest / "venice-ai-tts.log").write_text("earlier session\n")
        self.requirements.write_text("")
        self._run_installer("--destination", str(self.dest))
        self.assertFalse(release.exists())
        self.assertEqual((current / "app/venice-ai-tts.log").read_text(), "earlier session\n")
        self.assertEqual([json.loads(line) for line in self.desktop_log.read_text().splitlines()],
                         desktop_calls * 2)
        for profile in (bashrc, login):
            self.assertTrue(profile.read_text().startswith(original_profile))
            self.assertEqual(profile.read_text().count("# Venice.ai Tools"), 1)

    def test_existing_unmanaged_destination_is_preserved(self):
        """The installer refuses to claim a populated directory owned by the user."""
        self.dest.mkdir()
        project = self.dest / "my-project.json"
        project.write_text("{}")
        result = self._run_installer("--destination", str(self.dest), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Choose an empty directory", result.stderr)
        self.assertEqual(list(self.dest.iterdir()), [project])

    def test_additional_editors_are_installed_when_available(self):
        """Register the NLVE and production manager when their scripts are present."""
        for command in ("venice-ai-nlve", "venice-ai-production"):
            shutil.copyfile(self.source / "venice-ai-video.py", self.source / f"{command}.py")
        self._run_installer("--destination", str(self.dest))
        current = self.dest / "current"
        for command in ("venice-ai-nlve", "venice-ai-production"):
            self.assertTrue((current / "app" / f"{command}.py").is_file())
            self.assertTrue(os.access(current / "bin" / command, os.X_OK))
            filename = f"io.github.muman613.{command}.desktop"
            self.assertTrue((self.data / "applications" / filename).is_file())
            self.assertTrue(os.access(self.desktop / filename, os.X_OK))

    def test_unavailable_desktop_trust_keeps_launchers_installed(self):
        """Keep executable shortcuts and menu entries when GIO metadata is unavailable."""
        self.env["VENICE_TEST_GIO_FAIL"] = "1"
        result = self._run_installer("--destination", str(self.dest))
        self.assertIn("Allow Launching", result.stderr)
        for command in install.APPLICATIONS:
            filename = f"io.github.muman613.{command}.desktop"
            self.assertTrue(os.access(self.desktop / filename, os.X_OK))
            self.assertTrue((self.data / "applications" / filename).is_file())
        calls = [json.loads(line) for line in self.desktop_log.read_text().splitlines()]
        self.assertEqual(calls[-1], ["update-desktop-database", str(self.data / "applications")])

    def test_upgrade_keeps_python_environment_for_running_applications(self):
        """Keep both current and legacy launchers usable during an upgrade until they exit."""
        import fcntl

        command = "venice-ai-audio-post-processing"
        (self.source / f"{command}.py").write_text(
            "import subprocess, sys\n"
            "print('ready', flush=True)\n"
            "for line in sys.stdin:\n"
            "    if line.strip() == 'check':\n"
            "        subprocess.run([sys.executable, '-c', \"print('child-ok')\"], check=True)\n"
        )
        self._run_installer("--destination", str(self.dest))
        current = self.dest / "current"
        release = current.resolve()
        # An immediately preceding installer may have launched Python without a release lock.
        legacy = self.dest / "release-legacy"
        legacy.symlink_to(release.name, target_is_directory=True)
        options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=self.env)
        with subprocess.Popen([str(current / "bin" / command)], **options) as locked, \
                subprocess.Popen([str(legacy / "venv/bin/python"), str(legacy / "app" / f"{command}.py")],
                                 **options) as running:
            self.assertEqual(locked.stdout.readline().strip(), "ready")
            self.assertEqual(running.stdout.readline().strip(), "ready")
            if shutil.which("flock"):
                with (release / install.MARKER).open("rb") as marker:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)

            self._run_installer("--destination", str(self.dest))
            self.assertNotEqual(current.resolve(), release)
            for process in (locked, running):
                process.stdin.write("check\n")
                process.stdin.flush()
                self.assertEqual(process.stdout.readline().strip(), "child-ok")

            locked.stdin.close()
            locked.wait(timeout=10)
            install._remove_unused_releases(self.dest, current.resolve())
            self.assertTrue(release.is_dir())
            running.stdin.write("check\n")
            running.stdin.flush()
            self.assertEqual(running.stdout.readline().strip(), "child-ok")

        self._run_installer("--destination", str(self.dest))
        self.assertFalse(release.exists())
