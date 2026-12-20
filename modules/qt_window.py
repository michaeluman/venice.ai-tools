"""Shared helpers for keeping Qt windows usable across displays."""

import weakref

from PySide6.QtCore import QTimer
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

    # Native frame margins are not reliable until the platform window exists.
    # Refit once the event loop has shown the decorated window (notably on
    # Windows, where the title bar is taller than the initial safety margin).
    window_reference = weakref.ref(window)
    QTimer.singleShot(
        0,
        lambda: _fit_native_frame(window_reference, margin, center),
    )


def _fit_native_frame(window_reference, margin, center):
    """Fit a shown window using its platform-provided frame dimensions."""
    window = window_reference()
    if window is None:
        return
    try:
        if not window.isVisible():
            return
        available = available_screen_geometry(window, margin)
        if available is None:
            return

        geometry = window.geometry()
        frame = window.frameGeometry()
        left_margin = geometry.left() - frame.left()
        top_margin = geometry.top() - frame.top()
        frame_width_extra = max(0, frame.width() - geometry.width())
        frame_height_extra = max(0, frame.height() - geometry.height())

        geometry.setWidth(min(
            geometry.width(),
            max(1, available.width() - frame_width_extra),
        ))
        geometry.setHeight(min(
            geometry.height(),
            max(1, available.height() - frame_height_extra),
        ))
        fitted_frame_width = geometry.width() + frame_width_extra
        fitted_frame_height = geometry.height() + frame_height_extra

        if center:
            frame_left = available.center().x() - fitted_frame_width // 2
            frame_top = available.center().y() - fitted_frame_height // 2
        else:
            frame_left = min(
                max(frame.left(), available.left()),
                available.right() - fitted_frame_width + 1,
            )
            frame_top = min(
                max(frame.top(), available.top()),
                available.bottom() - fitted_frame_height + 1,
            )
        geometry.moveTo(frame_left + left_margin, frame_top + top_margin)
        window.setGeometry(geometry)
    except RuntimeError:
        # The window can be destroyed before the queued callback is delivered.
        return
