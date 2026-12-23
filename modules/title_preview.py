"""Reusable FFmpeg-backed still title caption preview for Qt video project editors."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QProcess, Qt, QTimer, Signal
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy

from modules.music_video import (
    DEFAULT_TITLE_ALIGNMENT, SubtitleCue, format_srt, normalize_caption_text,
    subtitle_filter, title_frame_filter,
)


class StillTitlePreview(QLabel):
    """Show a still title and its caption using a locally rendered FFmpeg frame."""

    status_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.source = QPixmap()
        self.captioned = QPixmap()
        self.path = None
        self.source_revision = 0
        self.caption_request = None
        self.active_request = None
        self.preview_directory = None
        self.caption_timer = QTimer(self)
        self.caption_timer.setSingleShot(True)
        self.caption_timer.setInterval(180)
        self.caption_timer.timeout.connect(self._render_caption)
        self.caption_process = QProcess(self)
        self.caption_process.finished.connect(self._caption_finished)
        self.caption_process.errorOccurred.connect(self._caption_process_error)
        self.placeholder = "Select or generate a still title image."
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumSize(200, 150)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: palette(base); color: palette(text); border: 1px solid palette(mid); border-radius: 4px;")
        self.update_preview()

    def set_path(self, path):
        """Read the current still image, or show a placeholder if it is unavailable."""
        self.source = QPixmap()
        self.path = None
        self.source_revision += 1
        self.set_caption("", "", 22, DEFAULT_TITLE_ALIGNMENT, (1280, 720))
        self.placeholder = "Select or generate a still title image."
        if path:
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            self.source = QPixmap.fromImage(reader.read())
            if self.source.isNull():
                self.placeholder = "The still title image could not be loaded."
            else:
                self.path = path
        self.update_preview()

    def set_caption(self, text, font, size, alignment, frame_size):
        """Debounce caption changes and render the latest preview in the background."""
        caption = normalize_caption_text(text)
        request = (self.path, caption, font, size, alignment, frame_size, self.source_revision) if self.path and caption else None
        if request == self.caption_request:
            return
        self.caption_request = request
        self.captioned = QPixmap()
        self.caption_timer.stop()
        self.setToolTip("")
        self.update_preview()
        self.status_changed.emit("Updating caption preview…" if request else "")
        if request:
            self.caption_timer.start()

    def _render_caption(self):
        if not self.caption_request or self.caption_process.state() != QProcess.NotRunning:
            return
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.status_changed.emit("FFmpeg is required for the caption preview.")
            return
        path, caption, font, size, alignment, frame_size, _revision = self.caption_request
        try:
            self.preview_directory = TemporaryDirectory(prefix="venice-title-preview-")
            srt = Path(self.preview_directory.name) / "title.srt"
            srt.write_text(format_srt([SubtitleCue(0, 1, caption)]), encoding="utf-8")
        except (OSError, ValueError) as exc:
            self._cleanup_preview_directory()
            self.status_changed.emit(f"Could not prepare caption preview: {exc}")
            return
        filters = f"{title_frame_filter(frame_size)},{subtitle_filter(srt, font, size, alignment)}"
        self.active_request = self.caption_request
        self.caption_process.start(ffmpeg, [
            "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
            "-vf", filters, "-frames:v", "1", "-c:v", "png", "-threads", "1", "-f", "image2pipe", "pipe:1",
        ])

    def _cleanup_preview_directory(self):
        if self.preview_directory is not None:
            self.preview_directory.cleanup()
            self.preview_directory = None

    def _caption_finished(self, exit_code, _exit_status):
        active = self.active_request
        self.active_request = None
        image = bytes(self.caption_process.readAllStandardOutput())
        error = bytes(self.caption_process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        self._cleanup_preview_directory()
        if active == self.caption_request and active is not None:
            pixmap = QPixmap()
            if exit_code == 0 and pixmap.loadFromData(image):
                self.captioned = pixmap
                self.update_preview()
                self.status_changed.emit("")
            else:
                self.status_changed.emit("Could not render caption preview.")
                self.setToolTip(error)
        elif self.caption_request:
            self.caption_timer.start()

    def _caption_process_error(self, error):
        if error == QProcess.FailedToStart:
            self._caption_finished(-1, QProcess.CrashExit)

    def stop(self):
        """Stop pending preview work before closing the editor."""
        self.caption_request = None
        self.caption_timer.stop()
        if self.caption_process.state() != QProcess.NotRunning:
            self.caption_process.kill()
            self.caption_process.waitForFinished(1000)
        self._cleanup_preview_directory()

    def update_preview(self):
        """Fit the image to the preview pane without stretching or cropping it."""
        if self.source.isNull():
            self.setText(self.placeholder)
        else:
            image = self.captioned if not self.captioned.isNull() else self.source
            self.setPixmap(image.scaled(self.contentsRect().size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        """Rescale the preview when the window or its layout changes size."""
        super().resizeEvent(event)
        self.update_preview()
