# Venice.ai Tools Linux installer

Install the complete Venice.ai Tools and Suno Music Project suite system-wide
with the Debian package, or use the graphical and terminal source installers
to set up the suite for your Linux account.
You need Python 3.10 or newer, FFmpeg, a compatible Linux desktop, an internet
connection for Python packages, and several gigabytes of available disk space.

## Install from a Debian package

On Ubuntu or Debian, download the `venice-ai-tools` `.deb` package
or build it from the source checkout as described below. Install it with APT
from the directory containing the package (replace the version if necessary).

```bash
sudo apt install ./venice-ai-tools_0.1.0_all.deb
```

APT installs the applications, Python, FFmpeg and their declared native
library dependencies. During the same installation, the package configures a
private Python environment under `/var/lib/venice-ai-tools` and installs all
Python packages from `requirements.txt`. Keep the internet connection active
while APT installs the dependencies. PyTorch and Qt can require several
gigabytes of disk space, so this step can take time.

When APT finishes, all 14 graphical applications are available in the
applications menu. All 16 commands are installed in `/usr/bin` and can be
used by any Linux user. For example, start the Image Generator or display
the Suno Library CLI help.

```bash
venice-ai-image
suno-library --help
```

If dependency configuration fails, resolve the reported error and run
`sudo dpkg --configure -a` to retry package configuration. Existing per-user
installations and project files remain under their original accounts. If a
previous per-user installer added its commands ahead of `/usr/bin` on `PATH`,
use the absolute command path (for example `/usr/bin/venice-ai-image`) to
launch the Debian-packaged version. Per-user desktop entries also take
precedence over the corresponding system entries.

## Install from a source checkout

Install FFmpeg, the Python virtual environment module, and Tkinter on Debian
or Ubuntu, then open the installer from the checkout.

```bash
sudo apt install ffmpeg python3-venv python3-tk
python3 install.py --gui
```

The terminal installer is also available with `python3 install.py`. To
provide a directory directly, use `--destination DIRECTORY`. With `--gui`,
this option pre-fills the installation directory field.

## Use the graphical installer

![Tkinter installer showing the installation directory, log and installation controls](../images/installer/installation.png)

1. Leave **Installation directory** set to the default
   `~/.local/share/venice-ai-tools` (or `$XDG_DATA_HOME/venice-ai-tools`),
   enter a new directory, or use **Browse…** to choose one. The destination
   must be empty or contain an installation previously created by this installer.
2. Select **Install / Update**. The **Installation log** streams output from
   `install.py`, including the Python dependency download and installation
   messages. The progress bar animates while installation runs. The installation
   can take time, particularly when downloading PyTorch and Qt.
3. Wait for the completion message. The installer keeps its window open and
   disables its controls while an installation is running. If installation
   fails, read the log, correct the reported issue, and select **Install / Update**
   again.
4. Select **Close** when finished. Find the tools in your applications menu
   and Desktop folder (when configured), or open a new Bash terminal to run
   the installed commands. You can also source the shell configuration file
   printed in the log to use those commands in an existing terminal.

Configure your Venice API key and Suno authorization in the tools as usual.
The installer itself requires no service credentials.

## Upgrade and package removal

Install a newer `.deb` with APT to upgrade the applications and dependencies.
The package reuses the private environment if the Python ABI and requirements
are compatible. Close the applications before upgrading so they can load the
updated program files on their next launch. If the requirements have changed,
the package prepares the new Python environment before switching to it. A
subsequent configuration reclaims older environments after running applications
have exited.

For source installations, update the checkout and rerun the installer with
the same destination. New launches use the new release while open tools
retain their original Python environment until they finish. Subsequent source
installer runs reclaim unused older releases.

To uninstall the Debian package, close the applications and run the following
command.

```bash
sudo apt remove venice-ai-tools
```

APT removes the package's applications, launchers and private Python
environment. Personal project files, application settings, credentials and
any independent per-user suite installation remain under the user's account.

## Build the Debian package

From the repository root on a Debian-based build machine, run the following
commands. The package builder uses the `dpkg` and `dpkg-deb` tools, needs no
root privileges and requires only Python's standard library. It packages
the application source files, logos, requirements file, application launchers,
and package configuration scripts.

```bash
python3 build-deb.py
sudo apt install ./dist/venice-ai-tools_0.1.0_all.deb
```

The archive is architecture-independent (`all`) because its payload is Python
source and resources. The target system installs compatible Python dependency
packages during APT configuration. Use `--version` to specify
the package version for a subsequent release and `--output-dir` to change the
output directory.

```bash
python3 build-deb.py --version 0.1.1 --output-dir dist
dpkg-deb --info dist/venice-ai-tools_0.1.1_all.deb
```
