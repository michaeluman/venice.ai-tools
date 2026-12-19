#!/usr/bin/env python3
"""Launch the Venice AI Image Editor or run image-editing commands without a GUI."""

import sys


def main():
    """Start the desktop editor with no arguments, or dispatch to the CLI."""
    if len(sys.argv) > 1:
        from modules.image_edit import main as cli_main

        return cli_main()
    from modules.image_edit_gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
