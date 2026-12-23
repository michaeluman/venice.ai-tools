#!/usr/bin/env python3
"""Launch the Venice AI Image to Text app or its command-line interface."""

import sys


def main():
    """Open the desktop app with no arguments, or dispatch to the CLI."""
    if len(sys.argv) > 1:
        from modules.image_to_text import main as cli_main

        return cli_main()
    from modules.image_to_text_gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
