"""Shared helpers for keeping Qt windows usable across displays."""

from PySide6.QtWidgets import QApplication


def available_screen_geometry(window, margin=16):
    """Return the usable screen rectangle for *window*, inset by *margin*."""
    screen = QApplication.screenAt(window.geometry().center())
    if screen is None:
        screen = window.screen() or QApplication.primaryScreen()
    if screen is None:
        return None

    available = screen.availableGeometry()
    inset = max(0, min(
        int(margin),
        max(0, (available.width() - 1) // 2),
        max(0, (available.height() - 1) // 2),
    ))
    return available.adjusted(inset, inset, -inset, -inset)


def fit_window_to_available_screen(window, margin=16, *, center=False):
    """Bound and reposition a top-level window within its current screen.

    Call this after building the interface and restoring any saved geometry.
    The helper preserves a usable saved size and position whenever possible.
    """
    available = available_screen_geometry(window, margin)
    if available is None:
        return

    geometry = window.geometry()
    geometry.setSize(geometry.size().boundedTo(available.size()))

    if center:
        geometry.moveCenter(available.center())
    else:
        left = min(
            max(geometry.left(), available.left()),
            available.right() - geometry.width() + 1,
        )
        top = min(
            max(geometry.top(), available.top()),
            available.bottom() - geometry.height() + 1,
        )
        geometry.moveTo(left, top)
    window.setGeometry(geometry)
