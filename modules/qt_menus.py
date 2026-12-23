"""Provide consistent File and Help menu actions for the desktop suite."""

from html import escape

from PySide6.QtWidgets import QMessageBox


def add_quit_action(window, file_menu=None):
    """Create a File menu if needed and add Quit through the window's close handler."""
    if file_menu is None:
        file_menu = window.menuBar().addMenu("&File")
    actions = file_menu.actions()
    if actions and not actions[-1].isSeparator():
        file_menu.addSeparator()
    window.file_menu = file_menu
    window.quit_action = file_menu.addAction("&Quit", window.close, "Ctrl+Q")
    return window.quit_action


def add_about_menu(window, name, purpose):
    """Add Help → About with an application-specific description and author credit."""
    menu = window.menuBar().addMenu("&Help")
    action = menu.addAction(f"&About {name}…")
    text = f"<h3>{escape(name)}</h3><p>{escape(purpose)}</p><p>Author: Michael Uman</p>"
    action.triggered.connect(lambda: QMessageBox.about(window, f"About {name}", text))
    return action
