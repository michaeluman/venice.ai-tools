"""Regression tests for cross-screen Qt window geometry."""

import unittest

from PySide6.QtWidgets import QApplication, QMainWindow

from modules.qt_window import available_screen_geometry, fit_window_to_available_screen


class WindowGeometryTests(unittest.TestCase):
    """Keep new and restored windows inside the active display."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_oversized_offscreen_window_is_bounded(self):
        """Clamp a window restored beyond the screen to the usable rectangle."""
        window = QMainWindow()
        screen = self.app.primaryScreen().availableGeometry()
        window.setGeometry(
            screen.left() - 500,
            screen.top() - 500,
            screen.width() + 1000,
            screen.height() + 1000,
        )

        fit_window_to_available_screen(window)
        window.show()
        self.app.processEvents()

        usable = available_screen_geometry(window)
        frame = window.frameGeometry()
        self.assertLessEqual(frame.width(), usable.width())
        self.assertLessEqual(frame.height(), usable.height())
        self.assertGreaterEqual(frame.left(), usable.left())
        self.assertGreaterEqual(frame.top(), usable.top())
        self.assertLessEqual(frame.right(), usable.right())
        self.assertLessEqual(frame.bottom(), usable.bottom())
        window.close()

    def test_new_window_can_be_centered(self):
        """Center a new window without changing a size that already fits."""
        window = QMainWindow()
        window.resize(320, 240)
        original_size = window.size()

        fit_window_to_available_screen(window, center=True)

        usable = available_screen_geometry(window)
        self.assertEqual(window.size(), original_size)
        self.assertLessEqual(abs(window.geometry().center().x() - usable.center().x()), 1)
        self.assertLessEqual(abs(window.geometry().center().y() - usable.center().y()), 1)

    def test_valid_restored_geometry_is_preserved(self):
        """Leave an already visible saved position and size unchanged."""
        window = QMainWindow()
        usable = available_screen_geometry(window, margin=0)
        width = min(400, usable.width())
        height = min(300, usable.height())
        window.setGeometry(usable.left(), usable.top(), width, height)
        before = window.geometry()

        fit_window_to_available_screen(window, margin=0)

        self.assertEqual(window.geometry(), before)


if __name__ == "__main__":
    unittest.main()
