#!/bin/sh
# Run a packaged application with the configured private Python environment.
set -u
command=$1
shift
runtime=/var/lib/venice-ai-tools/current

run_locked() {
    # Hold a shared lock until Python exits so an upgrade can retain this environment.
    if flock -s -n 9 && [ -x "$release/venv/bin/python" ]; then
        exec "$release/venv/bin/python" -Es "/usr/share/venice-ai-tools/$command.py" "$@"
    fi
    return 1
}

launch() {
    release=$(readlink -f "$runtime") && [ -d "$release" ] &&
        run_locked "$@" 9<"$release/.venice-ai-tools-install"
}

# Retry if a package upgrade switches the environment while the launcher is starting.
launch "$@" || launch "$@" || {
    printf '%s\n' 'The Venice.ai Tools Python environment is unavailable. Complete the package configuration with sudo dpkg --configure -a.' >&2
    exit 1
}
