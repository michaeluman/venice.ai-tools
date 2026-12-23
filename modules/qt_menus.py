"""Provide consistent File and Help menu actions for the desktop suite."""

from html import escape

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMessageBox


def add_quit_action(window, file_menu=None):
    """Add Quit with the platform shortcut through the window's close handler."""
    if file_menu is None:
        file_menu = window.menuBar().addMenu("&File")
    actions = file_menu.actions()
    if actions and not actions[-1].isSeparator():
        file_menu.addSeparator()
    window.file_menu = file_menu
    window.quit_action = QAction("&Quit", window)
    window.quit_action.setShortcuts(QKeySequence.StandardKey.Quit)
    window.quit_action.triggered.connect(window.close)
    file_menu.addAction(window.quit_action)
    return window.quit_action


def add_full_screen_menu(window):
    """Add View → Toggle Full Screen with the suite-wide F11 shortcut."""
    window.view_menu = window.menuBar().addMenu("&View")
    window.full_screen_action = window.view_menu.addAction("Toggle &Full Screen")
    window.full_screen_action.setShortcut(QKeySequence("F11"))
    window.full_screen_action.triggered.connect(
        lambda: window.showNormal() if window.isFullScreen() else window.showFullScreen()
    )
    return window.full_screen_action


def add_about_menu(window, name, purpose):
    """Add Help → About with an application-specific description and author credit."""
    menu = window.menuBar().addMenu("&Help")
    action = menu.addAction(f"&About {name}…")
    text = f"<h3>{escape(name)}</h3><p>{escape(purpose)}</p><p>Author: Michael Uman</p>"
    action.triggered.connect(lambda: QMessageBox.about(window, f"About {name}", text))
    return action
