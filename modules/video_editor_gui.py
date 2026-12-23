"""PySide6 workspace for assembling and previewing a non-linear video timeline."""

from __future__ import annotations

import argparse
import copy
import math
import sys
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, Qt, QSignalBlocker, QThread, Signal
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSplitter, QTextEdit, QToolBar, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from modules.music_video import OperationCancelled
from modules.qt_theme import add_theme_menu
from modules.qt_window import fit_window_to_available_screen
from modules.qt_menus import add_about_menu, add_full_screen_menu, add_quit_action
from modules.video_editor_preview import LivePreviewPlayer, prepare_track_preview
from modules.video_editor import (
    AUDIO_TRACK_KINDS, Clip, DEFAULT_REVERB_DECAY, EFFECTS, FPS, MAX_BALANCE, MAX_GAIN_DB,
    MAX_REVERB_DECAY, MAX_REVERB_MIX, MIN_GAIN_DB, MIN_REVERB_DECAY, TRACK_KINDS,
    VideoEditorProject, probe_asset,
    render_project, seconds_to_frames,
)


KIND_NAMES = {"video": "Video", "still": "Stills", "audio": "Audio", "subtitle": "Subtitles"}
LANE_COLORS = {"video": "#376c9b", "still": "#72539a", "audio": "#307e6c", "subtitle": "#a17636"}
RESOLUTIONS = [(1920, 1080), (1280, 720), (3840, 2160), (1080, 1920), (1080, 1080)]


def _timecode(frame):
    seconds, frames = divmod(max(0, int(frame)), FPS)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"


def _seconds_spin(value=0, minimum=0):
    spin = QDoubleSpinBox()
    spin.setRange(minimum, 86400)
    spin.setDecimals(3)
    spin.setSingleStep(1 / FPS)
    spin.setSuffix(" s")
    spin.setValue(value / FPS)
    spin.setKeyboardTracking(False)
    return spin


class TimelineWidget(QWidget):
    """Draw the editable tracks and emit frame-accurate seek and clip move requests."""

    selection_changed = Signal(str, str)
    seek_requested = Signal(int)
    move_requested = Signal(str, str, int)
    edit_requested = Signal(str)
    track_toggle_requested = Signal(str)
    track_solo_requested = Signal(str)

    HEADER = 230
    RULER = 34
    ROW = 49

    def __init__(self):
        super().__init__()
        self.project = VideoEditorProject()
        self.scale = 80
        self.playhead = 0
        self.selected_clip = ""
        self.selected_track = ""
        self.solo_track = ""
        self.viewport_width = 700
        self.drag = None
        self.ghost = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    def refresh(self, project, clip_id, track_id, playhead, solo_track=""):
        """Replace the painted timeline and preserve the current selection and cursor."""
        self.project = project
        self.selected_clip, self.selected_track = clip_id, track_id
        self.playhead = playhead
        self.solo_track = solo_track
        self._resize_canvas()
        self.update()

    def set_zoom(self, scale):
        """Set the number of horizontal pixels per second."""
        self.scale = scale
        self._resize_canvas()
        self.update()

    def _resize_canvas(self):
        timeline_width = self.HEADER + math.ceil((max(self.playhead, self.project.duration) / FPS + 5) * self.scale)
        self.setFixedSize(max(self.viewport_width, min(timeline_width, 16_000_000)),
                          max(self.RULER + len(self.project.tracks) * self.ROW, 100))

    def _x(self, frame):
        return self.HEADER + frame * self.scale / FPS

    def _frame(self, x):
        return max(0, round((x - self.HEADER) * FPS / self.scale))

    def _track_at(self, y):
        index = int((y - self.RULER) // self.ROW)
        return self.project.tracks[index] if 0 <= index < len(self.project.tracks) else None

    def _track_buttons(self, index):
        y = self.RULER + index * self.ROW + 8
        return (QRectF(self.HEADER - 86, y, 38, 24),
                QRectF(self.HEADER - 44, y, 40, 24))

    def _clip_rect(self, track_index, start, end):
        return QRectF(self._x(start) + 1, self.RULER + track_index * self.ROW + 5,
                      max(1, self._x(end) - self._x(start) - 2), self.ROW - 10)

    def _clip_at(self, point, track):
        if point.x() < self.HEADER or not track:
            return None
        index = self.project.tracks.index(track)
        return next((clip for clip in self.project.clips if clip.track_id == track.id
                     and self._clip_rect(index, clip.start, clip.end).contains(point)), None)

    def paintEvent(self, event):
        """Paint the ruler, media blocks, drag feedback, and synchronized playhead."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dark = self.palette().window().color().lightness() < 128
        canvas_color = QColor("#181b20" if dark else "#f8fafc")
        ruler_color = QColor("#30343b" if dark else "#e6eaf0")
        ruler_text = QColor("#a7b2bf" if dark else "#354354")
        selected_header = QColor("#39434f" if dark else "#cce2fa")
        normal_header = QColor("#262a30" if dark else "#ecf1f6")
        track_text = QColor("#e1e6ee" if dark else "#253342")
        muted_text = QColor("#818791" if dark else "#697688")
        painter.fillRect(event.rect(), canvas_color)
        painter.fillRect(QRectF(0, 0, self.width(), self.RULER), ruler_color)
        painter.setPen(ruler_text)
        painter.drawText(QRectF(10, 0, self.HEADER - 12, self.RULER), Qt.AlignVCenter, "TRACKS")
        left, right = max(self.HEADER, event.rect().left()), event.rect().right()
        step = next((value for value in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200)
                     if value * self.scale >= 65), 7200)
        first = max(0, math.floor((left - self.HEADER) / self.scale / step) * step)
        last = math.ceil((right - self.HEADER) / self.scale)
        for second in range(first, max(first, last) + step, step):
            x = self._x(second * FPS)
            painter.setPen(QColor("#3d444e" if dark else "#c8cfd8"))
            painter.drawLine(QPointF(x, 25), QPointF(x, self.height()))
            painter.setPen(ruler_text)
            painter.drawText(QPointF(x + 4, 20), f"{second // 60:02d}:{second % 60:02d}")
        for index, track in enumerate(self.project.tracks):
            y = self.RULER + index * self.ROW
            painter.fillRect(QRectF(0, y, self.HEADER, self.ROW - 1),
                             selected_header if track.id == self.selected_track else normal_header)
            painter.fillRect(QRectF(6, y + 9, 4, self.ROW - 18), QColor(LANE_COLORS[track.kind]))
            audible = track.id == self.solo_track if self.solo_track else track.enabled
            painter.setPen(track_text if audible else muted_text)
            text = painter.fontMetrics().elidedText(track.name, Qt.ElideRight, self.HEADER - 106)
            painter.drawText(QRectF(17, y + 3, self.HEADER - 106, 23), Qt.AlignVCenter, text)
            painter.setPen(QColor("#929caa" if dark else "#536173"))
            painter.drawText(QRectF(17, y + 24, self.HEADER - 106, 16), Qt.AlignVCenter,
                             "Solo" if track.id == self.solo_track else
                             KIND_NAMES[track.kind] if track.enabled else "Disabled")
            toggle, solo = self._track_buttons(index)
            for rect, label, selected in ((toggle, "On" if track.enabled else "Off", track.enabled),
                                           (solo, "Solo", track.id == self.solo_track)):
                painter.setBrush(QColor("#527d58" if dark else "#416d4b") if selected else ruler_color)
                painter.setPen(QColor("#b4c4d1" if dark else "#8794a3"))
                painter.drawRoundedRect(rect, 3, 3)
                painter.setPen(QColor("#ffffff" if selected or dark else "#253342"))
                painter.drawText(rect, Qt.AlignCenter, label)
            painter.setPen(ruler_color)
            painter.drawLine(QPointF(self.HEADER, y + self.ROW - 1),
                             QPointF(self.width(), y + self.ROW - 1))
            for clip in self.project.clips:
                if clip.track_id != track.id:
                    continue
                rect = self._clip_rect(index, clip.start, clip.end)
                if not rect.intersects(QRectF(event.rect())):
                    continue
                color = QColor(LANE_COLORS[track.kind])
                if not audible:
                    color = color.darker(180)
                painter.setBrush(color)
                painter.setPen(QPen(QColor(("#f5d78e" if dark else "#946313") if clip.id == self.selected_clip else color.lighter(130)),
                                    2 if clip.id == self.selected_clip else 1))
                painter.drawRoundedRect(rect, 4, 4)
                painter.setBrush(QColor(15, 20, 24, 110))
                painter.setPen(Qt.NoPen)
                if clip.fade_in_frames and rect.width() > 4:
                    width = min(rect.width() - 2, clip.fade_in_frames * self.scale / FPS)
                    painter.drawPolygon(QPolygonF([
                        QPointF(rect.left() + 1, rect.top() + 1),
                        QPointF(rect.left() + 1, rect.bottom() - 1),
                        QPointF(rect.left() + width, rect.top() + 1),
                    ]))
                if clip.fade_out_frames and rect.width() > 4:
                    width = min(rect.width() - 2, clip.fade_out_frames * self.scale / FPS)
                    painter.drawPolygon(QPolygonF([
                        QPointF(rect.right() - width, rect.top() + 1),
                        QPointF(rect.right() - 1, rect.top() + 1),
                        QPointF(rect.right() - 1, rect.bottom() - 1),
                    ]))
                if rect.width() > 18:
                    painter.save()
                    painter.setClipRect(rect.adjusted(4, 1, -4, -1))
                    painter.setPen(QColor("#ffffff"))
                    label = painter.fontMetrics().elidedText(self.project.clip_name(clip), Qt.ElideRight,
                                                             max(0, int(rect.width() - 12)))
                    painter.drawText(QRectF(rect.x() + 6, rect.y() + 2, rect.width() - 12, 19),
                                     Qt.AlignVCenter, label)
                    painter.setPen(QColor("#e0e6ed"))
                    duration_text = f"{clip.duration / FPS:.2f}s"
                    if clip.reverb_mix:
                        duration_text += "  Reverb"
                    duration_text = painter.fontMetrics().elidedText(duration_text, Qt.ElideRight,
                                                                    max(0, int(rect.width() - 12)))
                    painter.drawText(QRectF(rect.x() + 6, rect.y() + 20, rect.width() - 12, 16),
                                     Qt.AlignVCenter, duration_text)
                    painter.restore()
        if self.ghost:
            clip, track, start = self.ghost
            rect = self._clip_rect(self.project.tracks.index(track), start, start + clip.duration)
            ghost_color = QColor("#80d5e7" if dark else "#147a97")
            ghost_color.setAlpha(100)
            painter.setBrush(ghost_color)
            painter.setPen(QPen(QColor("#80d5e7" if dark else "#147a97"), 2, Qt.DashLine))
            painter.drawRoundedRect(rect, 4, 4)
        x = self._x(self.playhead)
        playhead_color = QColor("#ff7770" if dark else "#c63730")
        painter.setPen(QPen(playhead_color, 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.fillRect(QRectF(x - 4, 0, 8, 11), playhead_color)

    def mousePressEvent(self, event):
        """Select a clip or lane, or seek when clicking unoccupied timeline space."""
        if event.button() != Qt.LeftButton:
            return
        point = event.position()
        if point.y() < self.RULER:
            if point.x() >= self.HEADER:
                self.seek_requested.emit(self._frame(point.x()))
            return
        track = self._track_at(point.y())
        if track and point.x() < self.HEADER:
            toggle, solo = self._track_buttons(self.project.tracks.index(track))
            if toggle.contains(point):
                self.track_toggle_requested.emit(track.id)
                return
            if solo.contains(point):
                self.track_solo_requested.emit(track.id)
                return
        clip = self._clip_at(point, track)
        self.selection_changed.emit(clip.id if clip else "", track.id if track else self.selected_track)
        if clip:
            self.drag = (clip, point, self._frame(point.x()) - clip.start)
        elif point.x() >= self.HEADER:
            self.seek_requested.emit(self._frame(point.x()))

    def mouseMoveEvent(self, event):
        """Show a snapping clip move while the pointer is dragged to a compatible lane."""
        if not self.drag or not event.buttons() & Qt.LeftButton:
            return
        clip, origin, offset = self.drag
        point = event.position()
        if (point - origin).manhattanLength() < QApplication.startDragDistance() and not self.ghost:
            return
        track = self._track_at(point.y())
        if not track or track.kind != self.project.track(clip.track_id).kind:
            self.ghost = None
            self.update()
            return
        start = max(0, self._frame(point.x()) - offset)
        targets = [0, self.playhead]
        for other in self.project.clips:
            if other.id != clip.id and other.track_id == track.id:
                targets.extend((other.start, other.end, other.start - clip.duration,
                                other.end - clip.duration))
        nearest = min((target for target in targets if target >= 0), key=lambda target: abs(start - target))
        if abs(start - nearest) * self.scale / FPS <= 7:
            start = nearest
        self.ghost = clip, track, start
        self.update()

    def mouseReleaseEvent(self, event):
        """Commit a drag through the model's overlap validation."""
        if event.button() == Qt.LeftButton and self.ghost:
            clip, track, start = self.ghost
            self.move_requested.emit(clip.id, track.id, start)
        self.drag = self.ghost = None
        self.update()

    def mouseDoubleClickEvent(self, event):
        """Open the placement and trim dialog for a double-clicked clip."""
        clip = self._clip_at(event.position(), self._track_at(event.position().y()))
        self.drag = self.ghost = None
        if clip:
            self.edit_requested.emit(clip.id)


class ClipDialog(QDialog):
    """Collect a new or edited clip's destination, timing, effects and media options."""

    def __init__(self, project, kinds, playhead, selected_track, *, asset=None, clip=None,
                 generated="", parent=None):
        super().__init__(parent)
        self.project, self.asset, self.clip = project, asset, clip
        self.result_clip = None
        self.setWindowTitle("Edit clip" if clip else "Place clip on timeline")
        self.setMinimumWidth(430)
        root = QVBoxLayout(self)
        title = QLabel(asset.name if asset else {"color": "Color screen", "title": "Title card",
                                                 "subtitle": "Subtitle"}[generated])
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)
        form = QFormLayout()
        root.addLayout(form)
        self.track = QComboBox()
        for track in project.tracks:
            if track.kind in kinds:
                self.track.addItem(track.name, track.id)
        index = self.track.findData(clip.track_id if clip else selected_track)
        if index >= 0:
            self.track.setCurrentIndex(index)
        form.addRow("Track", self.track)
        self.start = _seconds_spin(clip.start if clip else playhead)
        start_row = QHBoxLayout()
        start_row.addWidget(self.start)
        cursor_button = QPushButton("Playhead")
        cursor_button.clicked.connect(lambda: self.start.setValue(playhead / FPS))
        append_button = QPushButton("Append")
        append_button.clicked.connect(lambda: self.start.setValue(
            max((item.end for item in project.clips if item.track_id == self.track.currentData()
                 and (not clip or item.id != clip.id)), default=0) / FPS))
        start_row.addWidget(cursor_button)
        start_row.addWidget(append_button)
        form.addRow("Timeline start", start_row)
        timed = asset and asset.kind in ("video", "audio")
        self.source = _seconds_spin(clip.source_in if clip else 0)
        if timed:
            self.source.setMaximum(max(0, (asset.frames - 1) / FPS))
            form.addRow("Source in", self.source)
        duration = clip.duration if clip else asset.frames if timed else 3 * FPS
        self.duration = _seconds_spin(duration, 1 / FPS)
        if timed:
            self.duration.setMaximum(asset.frames / FPS)
            form.addRow("Source duration", QLabel(f"{asset.frames / FPS:.3f} s"))
        form.addRow("Clip duration", self.duration)
        self.effect = QComboBox()
        self.effect.addItems(list(EFFECTS))
        self.effect.setCurrentText(clip.effect if clip else "None")
        if any(kind in ("video", "still") for kind in kinds):
            form.addRow("Video effect", self.effect)
        self.text = QTextEdit(clip.text if clip else "")
        self.text.setMaximumHeight(100)
        self.text.setPlaceholderText("Enter text to appear on screen")
        if generated in ("subtitle", "title"):
            form.addRow("Text", self.text)
        self.color = QLineEdit(clip.color if clip else "#171f30")
        if generated in ("color", "title"):
            color_row = QHBoxLayout()
            color_row.addWidget(self.color)
            choose = QPushButton("Choose…")
            choose.clicked.connect(self._choose_color)
            color_row.addWidget(choose)
            form.addRow("Background", color_row)
        self.use_audio = QCheckBox("Include source audio")
        self.use_audio.setChecked(clip.use_audio if clip else True)
        self.gain = QDoubleSpinBox()
        self.gain.setRange(MIN_GAIN_DB, MAX_GAIN_DB)
        self.gain.setDecimals(1)
        self.gain.setSuffix(" dB")
        self.gain.setValue(clip.gain_db if clip else 0)
        self.fade_in = _seconds_spin(clip.fade_in_frames if clip else 0)
        self.fade_out = _seconds_spin(clip.fade_out_frames if clip else 0)
        self.reverb_mix = QDoubleSpinBox()
        self.reverb_mix.setRange(0, MAX_REVERB_MIX)
        self.reverb_mix.setDecimals(1)
        self.reverb_mix.setSuffix(" %")
        self.reverb_mix.setValue(clip.reverb_mix if clip else 0)
        self.reverb_decay = QDoubleSpinBox()
        self.reverb_decay.setRange(MIN_REVERB_DECAY, MAX_REVERB_DECAY)
        self.reverb_decay.setDecimals(1)
        self.reverb_decay.setSingleStep(0.1)
        self.reverb_decay.setSuffix(" s")
        self.reverb_decay.setValue(clip.reverb_decay if clip else DEFAULT_REVERB_DECAY)
        if asset and asset.audio_stream is not None:
            form.addRow(self.use_audio)
            form.addRow("Audio gain", self.gain)
            form.addRow("Fade in", self.fade_in)
            form.addRow("Fade out", self.fade_out)
            form.addRow("Reverb mix", self.reverb_mix)
            form.addRow("Reverb decay", self.reverb_decay)
            self.fade_in.setToolTip("Ramp up audio from the start of this clip.")
            self.fade_out.setToolTip("Ramp down audio at the end of this clip.")
            self.reverb_mix.setToolTip("Dry/wet room reverb mix; 0% bypasses reverb.")
            self.duration.valueChanged.connect(self._limit_fades)
            self.use_audio.toggled.connect(self._refresh_audio_effects)
            self.reverb_mix.valueChanged.connect(self._refresh_audio_effects)
            self._limit_fades(self.duration.value())
            self._refresh_audio_effects()
        self.error = QLabel()
        self.error.setWordWrap(True)
        dark = self.palette().window().color().lightness() < 128
        self.error.setStyleSheet(f"color: {'#ff9b93' if dark else '#a32925'};")
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Apply" if clip else "Add clip")
        buttons.accepted.connect(self._accept_clip)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _limit_fades(self, duration):
        self.fade_in.setMaximum(duration)
        self.fade_out.setMaximum(duration)

    def _refresh_audio_effects(self, *_args):
        enabled = self.use_audio.isChecked()
        for widget in (self.gain, self.fade_in, self.fade_out, self.reverb_mix):
            widget.setEnabled(enabled)
        self.reverb_decay.setEnabled(enabled and self.reverb_mix.value() > 0)

    def _choose_color(self):
        color = QColorDialog.getColor(QColor(self.color.text()), self, "Screen color")
        if color.isValid():
            self.color.setText(color.name())

    def _accept_clip(self):
        try:
            if not self.track.currentData():
                raise ValueError("Add a compatible track first.")
            if not self.asset and self.text.isVisible() and not self.text.toPlainText().strip():
                raise ValueError("Enter text for the title or subtitle.")
            clip = replace(
                self.clip or Clip(self.track.currentData(), 0, 1),
                track_id=self.track.currentData(), start=seconds_to_frames(self.start.value()),
                duration=seconds_to_frames(self.duration.value()),
                source_in=seconds_to_frames(self.source.value()),
                asset_id=self.asset.id if self.asset else "", effect=self.effect.currentText(),
                text=self.text.toPlainText().strip(), color=self.color.text().strip(),
                gain_db=self.gain.value(), use_audio=self.use_audio.isChecked(),
                fade_in_frames=seconds_to_frames(self.fade_in.value()),
                fade_out_frames=seconds_to_frames(self.fade_out.value()),
                reverb_mix=self.reverb_mix.value(), reverb_decay=self.reverb_decay.value(),
            )
            candidate = copy.deepcopy(self.project)
            candidate.put_clip(clip)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.result_clip = clip
        self.accept()


class MixerChannel(QGroupBox):
    """Fader and stereo balance controls for one audio-capable timeline lane."""

    mix_changed = Signal(str, float, float)

    def __init__(self, track, parent=None):
        super().__init__(track.name, parent)
        self.track_id = track.id
        form = QFormLayout(self)
        self.gain_slider, self.gain_spin = self._control(form, "Volume", MIN_GAIN_DB, MAX_GAIN_DB, " dB")
        self.balance_slider, self.balance_spin = self._control(form, "Balance", -MAX_BALANCE, MAX_BALANCE, " %")
        self.balance_spin.setToolTip("−100 left, 0 center, +100 right")
        self.balance_slider.setToolTip("Left / right stereo balance")
        self.gain_slider.valueChanged.connect(self._gain_slider_changed)
        self.balance_slider.valueChanged.connect(self._balance_slider_changed)
        self.gain_spin.valueChanged.connect(self._spin_changed)
        self.balance_spin.valueChanged.connect(self._spin_changed)
        reset = QPushButton("Reset")
        reset.clicked.connect(self._reset)
        form.addRow(reset)
        self.set_track(track)

    def _control(self, form, label, low, high, suffix):
        slider = QSlider(Qt.Horizontal)
        slider.setRange(int(low * 10), int(high * 10))
        slider.setSingleStep(10)
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(1)
        spin.setSingleStep(1)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(spin)
        form.addRow(label, row)
        return slider, spin

    def _gain_slider_changed(self, value):
        self.gain_spin.setValue(value / 10)

    def _balance_slider_changed(self, value):
        self.balance_spin.setValue(value / 10)

    def _spin_changed(self, _value):
        self._set_values(self.gain_spin.value(), self.balance_spin.value())
        self._emit_mix()

    def _emit_mix(self):
        self.mix_changed.emit(self.track_id, self.gain_spin.value(), self.balance_spin.value())

    def _reset(self):
        self._set_values(0, 0)
        self._emit_mix()

    def _set_values(self, gain, balance):
        for slider, spin, value in ((self.gain_slider, self.gain_spin, gain),
                                    (self.balance_slider, self.balance_spin, balance)):
            with QSignalBlocker(slider), QSignalBlocker(spin):
                slider.setValue(round(value * 10))
                spin.setValue(value)

    def set_track(self, track):
        """Refresh saved settings without triggering a new mixer edit."""
        self.setTitle(track.name)
        self._set_values(track.gain_db, track.balance)


class RenderWorker(QThread):
    """Run preview or final rendering in a worker with progress and cancellation."""

    progress = Signal(str)

    def __init__(self, project, output, preview, parent=None):
        super().__init__(parent)
        self.project = project
        self.output = output
        self.preview = preview
        self.cancel_event = threading.Event()
        self.result = None
        self.error = ""

    def run(self):
        """Render the immutable project snapshot and retain the result or diagnostic."""
        try:
            if self.preview:
                self.result = prepare_track_preview(self.project, self.output, self.cancel_event,
                                                    self.progress.emit)
            else:
                self.result = render_project(self.project, self.output, self.cancel_event,
                                             self.progress.emit)
        except OperationCancelled:
            self.error = "Render cancelled."
        except Exception as exc:
            self.error = str(exc)


class PreviewScreen(QLabel):
    """Present decoded video frames with their original aspect ratio."""

    def __init__(self):
        super().__init__()
        self.frame = QPixmap()
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumSize(220, 120)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: palette(base); color: palette(text); border: 1px solid palette(mid);")
        self.clear_frame("Build a preview to play your timeline.")

    def clear_frame(self, message):
        """Reset the presented frame and show the supplied status message."""
        self.frame = QPixmap()
        self.setText(message)

    def show_frame(self, frame):
        """Display a composed RGB preview frame while preserving its aspect ratio."""
        image = QImage(frame.tobytes(), frame.width, frame.height, frame.width * 3, QImage.Format_RGB888)
        self.frame = QPixmap.fromImage(image.copy())
        self._fit()

    def _fit(self):
        if not self.frame.isNull():
            self.setPixmap(self.frame.scaled(self.contentsRect().size(), Qt.KeepAspectRatio,
                                             Qt.SmoothTransformation))

    def resizeEvent(self, event):
        """Refit the current video frame after changing panel size."""
        super().resizeEvent(event)
        self._fit()


class VideoEditorWindow(QMainWindow):
    """Media bin, project controls, timeline editing and preview playback workspace."""

    def __init__(self, project_path=None, *, production_root=None, lyrics_path=None):
        super().__init__()
        self.settings = QSettings("VeniceAI", "NonlinearVideoEditor")
        self.production_root = Path(production_root).resolve() if production_root else None
        self.lyrics_path = Path(lyrics_path) if lyrics_path else None
        self.project = VideoEditorProject()
        self.project_file = None
        self.saved_project = copy.deepcopy(self.project)
        self.undo_stack = []
        self.redo_stack = []
        self.selected_clip = ""
        self.selected_track = self.project.tracks[1].id
        self.playhead = 0
        self.worker = None
        self.preview_directory = tempfile.TemporaryDirectory(prefix="venice-nlve-preview-")
        self.preview_ready = False
        self.preview_path = Path(self.preview_directory.name) / "tracks"
        self.solo_track = ""
        self.setWindowTitle("Non-linear Video Editor")
        self.resize(1350, 840)
        self.player = LivePreviewPlayer(self)
        self._build_ui()
        add_theme_menu(self, self.settings, on_change=self._apply_theme)
        self.player.frameReady.connect(self.screen.show_frame)
        self.player.positionChanged.connect(self._player_position)
        self.player.playingChanged.connect(self._playback_state)
        self.player.errorOccurred.connect(self._playback_error)
        self.player.warningOccurred.connect(self.status.setText)
        self._refresh()
        if project_path is not None:
            self._load_project(project_path)

    def _apply_theme(self, theme):
        """Refresh custom timeline and missing-media indicators in the selected appearance."""
        self.appearance_theme = theme
        self.timeline.update()
        for index in range(self.assets.topLevelItemCount()):
            item = self.assets.topLevelItem(index)
            asset = self.project.asset(item.data(0, Qt.UserRole))
            if asset and not Path(asset.path).is_file():
                item.setForeground(0, QColor("#ff9b93" if theme == "dark" else "#a32925"))

    def _action(self, menu, label, slot, shortcut=None, toolbar=None):
        action = QAction(label, self)
        action.triggered.connect(slot)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        menu.addAction(action)
        if toolbar:
            toolbar.addAction(action)
        return action

    def _build_ui(self):
        file_menu = self.menuBar().addMenu("&File")
        edit_menu = self.menuBar().addMenu("&Edit")
        media_menu = self.menuBar().addMenu("&Media")
        lane_menu = self.menuBar().addMenu("&Tracks")
        clip_menu = self.menuBar().addMenu("&Clips")
        render_menu = self.menuBar().addMenu("&Render")
        bar = QToolBar("Editing tools")
        bar.setMovable(False)
        self.addToolBar(bar)
        if self.production_root is None:
            self._action(file_menu, "New Project", self._new, "Ctrl+N")
            self._action(file_menu, "Open Project…", self._open, "Ctrl+O", bar)
        self._action(file_menu, "Save", self._save, "Ctrl+S", bar)
        if self.production_root is None:
            self._action(file_menu, "Save as…", self._save_as, "Ctrl+Shift+S")
        self._action(file_menu, "Output size…", self._output_size)
        add_quit_action(self, file_menu)
        add_full_screen_menu(self)
        add_about_menu(self, "Non-linear Video Editor",
                       "Edit multitrack video, stills, titles, subtitles and audio, and render local MP4 files.")
        self.undo_action = self._action(edit_menu, "Undo", self._undo, "Ctrl+Z")
        self.redo_action = self._action(edit_menu, "Redo", self._redo, "Ctrl+Shift+Z")
        bar.addSeparator()
        self._action(media_menu, "Import media…", self._import, "Ctrl+I", bar)
        self._action(media_menu, "Place selected asset…", self._place_asset, toolbar=bar)
        self._action(media_menu, "Remove unused asset", self._remove_asset)
        self._action(media_menu, "Relink selected asset…", self._relink_asset)
        bar.addSeparator()
        self._action(lane_menu, "Add track…", self._add_track, toolbar=bar)
        self._action(lane_menu, "Rename track…", self._rename_track)
        self._action(lane_menu, "Enable / disable track", lambda: self._toggle_track())
        self.solo_action = self._action(lane_menu, "Solo selected track", lambda: self._toggle_solo())
        self.clear_solo_action = self._action(lane_menu, "Clear solo", self._clear_solo)
        self._action(lane_menu, "Move track up", lambda: self._reorder_track(-1))
        self._action(lane_menu, "Move track down", lambda: self._reorder_track(1))
        self._action(lane_menu, "Remove track", self._remove_track)
        self._action(clip_menu, "Color screen…", lambda: self._generated("color"), toolbar=bar)
        self._action(clip_menu, "Title card…", lambda: self._generated("title"), toolbar=bar)
        if self.lyrics_path is not None:
            self._action(clip_menu, "View Production Lyrics…", self._view_production_lyrics)
        self._action(clip_menu, "Subtitle…", lambda: self._generated("subtitle"), toolbar=bar)
        self._action(clip_menu, "Import SRT…", self._import_srt)
        self._action(clip_menu, "Edit selected clip…", self._edit_selected, "Return")
        self._action(clip_menu, "Split at playhead", self._split, "Ctrl+K")
        self._action(clip_menu, "Delete selected clip", self._delete_clip, "Delete")
        self._action(clip_menu, "Ripple cut…", self._ripple_cut)
        self._action(render_menu, "Build preview", lambda: self._start_render(True), "Ctrl+P")
        self._action(render_menu, "Render MP4…", lambda: self._start_render(False), "Ctrl+R")

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 10, 12, 10)
        self.project_summary = QLabel()
        self.project_summary.setStyleSheet("font-size: 14px; font-weight: 600;")
        layout.addWidget(self.project_summary)
        self.vertical = QSplitter(Qt.Vertical)
        layout.addWidget(self.vertical, 1)
        upper = QSplitter(Qt.Horizontal)
        self.vertical.addWidget(upper)

        bin_panel = QWidget()
        bin_layout = QVBoxLayout(bin_panel)
        bin_layout.setContentsMargins(0, 0, 5, 0)
        bin_layout.addWidget(QLabel("MEDIA BIN"))
        self.assets = QTreeWidget()
        self.assets.setHeaderLabels(["Name", "Type", "Duration", "Audio"])
        self.assets.setRootIsDecorated(False)
        self.assets.setAlternatingRowColors(True)
        self.assets.setColumnWidth(0, 170)
        self.assets.setColumnWidth(1, 62)
        self.assets.setColumnWidth(2, 75)
        self.assets.setColumnWidth(3, 70)
        self.assets.itemDoubleClicked.connect(lambda *_: self._place_asset())
        bin_layout.addWidget(self.assets)
        self.bin_summary = QLabel()
        self.bin_summary.setStyleSheet("color: palette(text);")
        bin_layout.addWidget(self.bin_summary)
        upper.addWidget(bin_panel)

        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(5, 0, 5, 0)
        preview_layout.addWidget(QLabel("PROGRAM PREVIEW"))
        self.screen = PreviewScreen()
        preview_layout.addWidget(self.screen, 1)
        transport = QHBoxLayout()
        self.build_preview = QPushButton("Build preview")
        self.build_preview.clicked.connect(lambda: self._start_render(True))
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self._toggle_play)
        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self._stop_play)
        self.preview_time = QLabel()
        transport.addWidget(self.build_preview)
        transport.addWidget(self.play_button)
        transport.addWidget(self.stop_button)
        transport.addStretch()
        transport.addWidget(self.preview_time)
        preview_layout.addLayout(transport)
        self.preview_slider = QSlider(Qt.Horizontal)
        self.preview_slider.setRange(0, 0)
        self.preview_slider.sliderMoved.connect(self._seek)
        preview_layout.addWidget(self.preview_slider)
        upper.addWidget(preview_panel)

        details_panel = QWidget()
        details_panel.setMinimumWidth(210)
        details_layout = QVBoxLayout(details_panel)
        details_layout.setContentsMargins(5, 0, 0, 0)
        details_layout.addWidget(QLabel("CLIP PROPERTIES"))
        self.details_title = QLabel()
        self.details_title.setWordWrap(True)
        self.details_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        details_layout.addWidget(self.details_title)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        details_layout.addWidget(self.details)
        self.edit_button = QPushButton("Edit clip…")
        self.edit_button.clicked.connect(self._edit_selected)
        details_layout.addWidget(self.edit_button)
        details_layout.addStretch()
        self.render_button = QPushButton("Render MP4…")
        self.render_button.setStyleSheet("padding: 8px; font-weight: 600; background: #386fa8; color: white;")
        self.render_button.clicked.connect(lambda: self._start_render(False))
        details_layout.addWidget(self.render_button)
        upper.addWidget(details_panel)
        upper.setSizes([380, 640, 250])

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 5, 0, 0)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("TIMELINE"))
        self.split_button = QPushButton("Split at playhead")
        self.split_button.clicked.connect(self._split)
        self.delete_button = QPushButton("Delete clip")
        self.delete_button.clicked.connect(self._delete_clip)
        self.ripple_button = QPushButton("Ripple cut…")
        self.ripple_button.clicked.connect(self._ripple_cut)
        for button in (self.split_button, self.delete_button, self.ripple_button):
            controls.addWidget(button)
        controls.addStretch()
        controls.addWidget(QLabel("Zoom"))
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(1, 240)
        self.zoom.setValue(80)
        self.zoom.setFixedWidth(125)
        self.zoom.valueChanged.connect(self._zoom)
        controls.addWidget(self.zoom)
        fit = QPushButton("Fit")
        fit.clicked.connect(self._fit_timeline)
        controls.addWidget(fit)
        lower_layout.addLayout(controls)
        self.timeline = TimelineWidget()
        self.timeline.selection_changed.connect(self._select)
        self.timeline.seek_requested.connect(self._seek)
        self.timeline.move_requested.connect(self._move)
        self.timeline.edit_requested.connect(self._edit_clip)
        self.timeline.track_toggle_requested.connect(self._toggle_track)
        self.timeline.track_solo_requested.connect(self._toggle_solo)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.timeline)
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.scroll.viewport().installEventFilter(self)
        lower_layout.addWidget(self.scroll, 1)
        self.vertical.addWidget(lower)
        self.vertical.setSizes([410, 330])

        status_row = QHBoxLayout()
        self.status = QLabel("Import local media to get started.")
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        self.cancel_button = QPushButton("Cancel render")
        self.cancel_button.clicked.connect(self._cancel_render)
        self.cancel_button.hide()
        status_row.addWidget(self.cancel_button)
        layout.addLayout(status_row)

        self.mixer_dock = QDockWidget("Audio Mixer", self)
        self.mixer_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.mixer_scroll = QScrollArea()
        self.mixer_scroll.setWidgetResizable(True)
        self.mixer_scroll.setMinimumWidth(310)
        self.mixer_dock.setWidget(self.mixer_scroll)
        self.mixer_channels = None
        self.addDockWidget(Qt.RightDockWidgetArea, self.mixer_dock)
        self.mixer_dock.hide()
        self.mixer_action = QAction("Audio Mixer", self)
        self.mixer_action.setCheckable(True)
        self.mixer_action.toggled.connect(self.mixer_dock.setVisible)
        self.mixer_dock.visibilityChanged.connect(self._mixer_visibility_changed)
        lane_menu.addAction(self.mixer_action)
        bar.addAction(self.mixer_action)

    def _mixer_visibility_changed(self, visible):
        with QSignalBlocker(self.mixer_action):
            self.mixer_action.setChecked(visible)

    def _refresh_mixer(self):
        tracks = [track for track in self.project.tracks if track.kind in AUDIO_TRACK_KINDS]
        if self.mixer_channels is None or list(self.mixer_channels) != [track.id for track in tracks]:
            content = QWidget()
            layout = QVBoxLayout(content)
            self.mixer_channels = {}
            for track in tracks:
                channel = MixerChannel(track)
                channel.mix_changed.connect(self._set_track_mix)
                layout.addWidget(channel)
                self.mixer_channels[track.id] = channel
            if not tracks:
                layout.addWidget(QLabel("Add an audio or video track to mix."))
            layout.addStretch()
            self.mixer_scroll.setWidget(content)
        else:
            for track in tracks:
                self.mixer_channels[track.id].set_track(track)

    def _set_track_mix(self, track_id, gain_db, balance):
        if self.worker:
            return
        track = self.project.track(track_id)
        candidate = copy.deepcopy(self.project)
        candidate.tracks = [replace(t, gain_db=gain_db, balance=balance) if t.id == track_id else t
                            for t in candidate.tracks]
        self._commit(candidate, status=f"{track.name}: {gain_db:+.1f} dB, balance {balance:+.1f}%.",
                     refresh=self._refresh_mixer_edit)

    def _selected_asset(self):
        item = self.assets.currentItem()
        return self.project.asset(item.data(0, Qt.UserRole)) if item else None

    def _refresh(self):
        clip = self.project.clip(self.selected_clip)
        if not clip:
            self.selected_clip = ""
        if not any(track.id == self.selected_track for track in self.project.tracks):
            self.selected_track = self.project.tracks[0].id if self.project.tracks else ""
        selected_asset = self._selected_asset()
        asset_id = selected_asset.id if selected_asset else ""
        self.assets.clear()
        for asset in self.project.assets:
            audio = {0: "—", 1: "Mono", 2: "Stereo"}.get(asset.channels, f"{asset.channels} ch")
            item = QTreeWidgetItem([asset.name, KIND_NAMES[asset.kind],
                                    f"{asset.frames / FPS:.2f} s" if asset.frames else "Still", audio])
            item.setData(0, Qt.UserRole, asset.id)
            item.setToolTip(0, asset.path)
            if not Path(asset.path).is_file():
                item.setText(0, asset.name + " (missing)")
                item.setForeground(0, QColor("#ff9b93" if self.appearance_theme == "dark" else "#a32925"))
            self.assets.addTopLevelItem(item)
            if asset.id == asset_id:
                self.assets.setCurrentItem(item)
        self.bin_summary.setText(f"{len(self.project.assets)} assets  •  Double-click to place")
        self._refresh_mixer_edit()
        self.timeline.viewport_width = max(1, self.scroll.viewport().width())
        self.timeline.refresh(self.project, self.selected_clip, self.selected_track, self.playhead, self.solo_track)
        self._refresh_time()
        self.preview_slider.setMaximum(self.project.duration)
        transport_ready = self.preview_ready and not self.worker
        self.play_button.setEnabled(transport_ready)
        self.stop_button.setEnabled(transport_ready)
        self.preview_slider.setEnabled(transport_ready)
        self.build_preview.setEnabled(bool(self.project.duration) and not self.worker)
        self.render_button.setEnabled(bool(self.project.duration) and not self.worker)
        self.ripple_button.setEnabled(bool(self.project.duration) and not self.worker)
        self.clear_solo_action.setEnabled(bool(self.solo_track) and not self.worker)

    def _refresh_mixer_edit(self):
        self.timeline.project = self.project
        name = self.project_file.stem.removesuffix(".nlve") if self.project_file else "Untitled project"
        dirty = self.project != self.saved_project
        self.project_summary.setText(f"{name}{' *' if dirty else ''}    |    "
                                     f"{self.project.width} × {self.project.height}  •  {FPS} fps"
                                     f"    |    {_timecode(self.project.duration)}")
        self.setWindowTitle(f"{name}{' *' if dirty else ''} — Non-linear Video Editor")
        self._refresh_selection()
        self._refresh_mixer()
        self.undo_action.setEnabled(bool(self.undo_stack) and not self.worker)
        self.redo_action.setEnabled(bool(self.redo_stack) and not self.worker)

    def _refresh_selection(self):
        clip = self.project.clip(self.selected_clip)
        if clip:
            track = self.project.track(clip.track_id)
            self.details_title.setText(self.project.clip_name(clip))
            asset = self.project.asset(clip.asset_id)
            audio = "\nAudio: disabled"
            if clip.use_audio:
                audio = (f"\nClip gain: {clip.gain_db:+.1f} dB"
                         f"\nFades: {clip.fade_in_frames / FPS:.3f} / {clip.fade_out_frames / FPS:.3f} s"
                         f"\nReverb: {clip.reverb_mix:g}%"
                         f"\nTrack gain: {track.gain_db:+.1f} dB"
                         f"\nBalance: {track.balance:+.1f}%")
            self.details.setText(f"Track: {track.name}\nStart: {clip.start / FPS:.3f} s\n"
                                 f"Duration: {clip.duration / FPS:.3f} s\nEnd: {clip.end / FPS:.3f} s\n"
                                 f"Source in: {clip.source_in / FPS:.3f} s\nEffect: {clip.effect}"
                                 + (audio if asset and asset.audio_stream is not None else ""))
        else:
            self.details_title.setText("No clip selected")
            track = next((t for t in self.project.tracks if t.id == self.selected_track), None)
            self.details.setText(f"Selected track: {track.name}\n\n" if track else "")
            self.details.setText(self.details.text() + "Click a clip to inspect it. Drag to move, or double-click to trim and edit.")
        self.edit_button.setEnabled(bool(clip) and not self.worker)
        self.split_button.setEnabled(bool(clip) and not self.worker)
        self.delete_button.setEnabled(bool(clip) and not self.worker)

    def _error(self, message):
        QMessageBox.warning(self, "Non-linear Video Editor", str(message))

    def _commit(self, candidate, *, clip_id=None, track_id=None, status="Timeline updated.", refresh=None):
        try:
            candidate.validate()
        except ValueError as exc:
            self._error(exc)
            return False
        if candidate == self.project:
            return True
        self.undo_stack.append(self.project)
        self.redo_stack.clear()
        self.project = candidate
        if clip_id is not None:
            self.selected_clip = clip_id
        if track_id is not None:
            self.selected_track = track_id
        self._update_preview()
        self.status.setText(status)
        (refresh or self._refresh)()
        return True

    def _update_preview(self):
        if self.solo_track and not any(t.id == self.solo_track for t in self.project.tracks):
            self.solo_track = ""
        if self.preview_ready and self.player.prepared.reusable_for(self.project):
            try:
                self.player.update_tracks(self.project, self.solo_track)
                return
            except (ValueError, FileNotFoundError) as exc:
                self._invalidate_preview()
                self._error(exc)
                return
        self._invalidate_preview()

    def _invalidate_preview(self):
        self.preview_ready = False
        self.player.clear()
        self.screen.clear_frame("Build a preview to play the current timeline.")

    def _undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.project)
            self.project = self.undo_stack.pop()
            self._update_preview()
            self.status.setText("Edit undone.")
            self._refresh()

    def _redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.project)
            self.project = self.redo_stack.pop()
            self._update_preview()
            self.status.setText("Edit redone.")
            self._refresh()

    def _confirm_leave(self):
        if self.project == self.saved_project:
            return True
        reply = QMessageBox.question(self, "Unsaved project", "Save your changes before leaving?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                                     QMessageBox.Save)
        return reply == QMessageBox.Discard or (reply == QMessageBox.Save and self._save())

    def _set_project(self, project, path=None):
        self.project = project
        self.saved_project = copy.deepcopy(project)
        self.project_file = path
        self.solo_track = ""
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.selected_clip = ""
        self.selected_track = next((t.id for t in project.tracks if t.kind == "video"), "")
        self.playhead = 0
        self._invalidate_preview()
        self._refresh()
        self._fit_timeline()

    def _new(self):
        if self._confirm_leave():
            self._set_project(VideoEditorProject())
            self.status.setText("New project. Import media or add generated clips.")

    def _open(self):
        if not self._confirm_leave():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open editor project", "",
                                              "Editor project (*.nlve.json *.json)")
        if path:
            self._load_project(path)

    def _load_project(self, path):
        try:
            project = VideoEditorProject.load(path)
            self._set_project(project, Path(path).resolve())
            self.status.setText(f"Opened {path}")
        except Exception as exc:
            self._error(exc)

    def _save(self):
        if self.project_file is None:
            if self.production_root is not None:
                self._error("Reopen the timeline from the production project.")
                return False
            return self._save_as()
        return self._write_project(self.project_file)

    def _save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save editor project",
                                              str(self.project_file or "untitled.nlve.json"),
                                              "Editor project (*.nlve.json)")
        if not path:
            return False
        if not path.lower().endswith(".json"):
            path += ".nlve.json"
            if Path(path).exists() and QMessageBox.question(
                    self, "Replace project?", f"Replace {path}?", QMessageBox.Yes | QMessageBox.No
            ) != QMessageBox.Yes:
                return False
        return self._write_project(Path(path).resolve())

    def _write_project(self, path):
        try:
            if self.production_root is not None:
                for asset in self.project.assets:
                    if not Path(asset.path).resolve().is_relative_to(self.production_root):
                        raise ValueError(f"Relink this source to keep the timeline portable: {asset.path}")
            self.project.save(path)
        except Exception as exc:
            self._error(exc)
            return False
        self.project_file = path
        self.saved_project = copy.deepcopy(self.project)
        self.status.setText(f"Saved {path}")
        self._refresh()
        return True

    def _output_size(self):
        options = list(dict.fromkeys([(self.project.width, self.project.height), *RESOLUTIONS]))
        labels = [f"{w} × {h}" for w, h in options]
        text, ok = QInputDialog.getItem(self, "Output dimensions", "Frame size (30 fps)", labels, 0, False)
        if ok:
            candidate = copy.deepcopy(self.project)
            candidate.width, candidate.height = options[labels.index(text)]
            self._commit(candidate)

    def _probe_media(self, path, *, kind=None):
        if self.production_root is not None:
            from modules.production_project import import_editor_media

            return import_editor_media(self.production_root, path, kind=kind)
        asset = probe_asset(path)
        if kind is not None and asset.kind != kind:
            raise ValueError("The replacement must have the same media type.")
        return asset

    def _import(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import media files", "",
                                                "Media (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.mpg "
                                                "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif "
                                                "*.wav *.mp3 *.flac *.m4a *.aac *.ogg *.opus *.aiff *.aif);;All files (*)")
        if not paths:
            return
        candidate = copy.deepcopy(self.project)
        errors = []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for path in paths:
                try:
                    candidate.add_asset(self._probe_media(path))
                except Exception as exc:
                    errors.append(f"{Path(path).name}: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        added = len(candidate.assets) - len(self.project.assets)
        self._commit(candidate, status=f"Imported {added} new media files.")
        if errors:
            self._error("\n".join(errors))

    def _remove_asset(self):
        asset = self._selected_asset()
        if not asset:
            return
        if any(clip.asset_id == asset.id for clip in self.project.clips):
            self._error("Remove the asset's timeline clips before removing it from the bin.")
            return
        candidate = copy.deepcopy(self.project)
        candidate.assets = [item for item in candidate.assets if item.id != asset.id]
        self._commit(candidate, status="Removed asset from the bin.")

    def _relink_asset(self):
        asset = self._selected_asset()
        if not asset:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose replacement source", asset.path)
        if path:
            try:
                replacement = self._probe_media(path, kind=asset.kind)
                candidate = copy.deepcopy(self.project)
                candidate.assets = [replace(replacement, id=asset.id) if a.id == asset.id else a
                                    for a in candidate.assets]
                self._commit(candidate, status="Relinked source media.")
            except Exception as exc:
                self._error(exc)

    def _place_asset(self):
        asset = self._selected_asset()
        if asset:
            self._clip_dialog((asset.kind,), asset=asset)
        else:
            self._error("Select a media bin asset first.")

    def _generated(self, kind):
        self._clip_dialog(("subtitle",) if kind == "subtitle" else ("still", "video"), generated=kind)

    def _clip_dialog(self, kinds, *, asset=None, clip=None, generated=""):
        if not any(track.kind in kinds for track in self.project.tracks):
            self._error(f"Add a {KIND_NAMES[kinds[0]].lower()} track first.")
            return
        dialog = ClipDialog(self.project, kinds, self.playhead, self.selected_track, asset=asset,
                            clip=clip, generated=generated, parent=self)
        if dialog.exec() == QDialog.Accepted:
            result = dialog.result_clip
            candidate = copy.deepcopy(self.project)
            candidate.put_clip(result)
            self._commit(candidate, clip_id=result.id, track_id=result.track_id,
                         status=f"Placed {candidate.clip_name(result)} at {result.start / FPS:.3f} s.")

    def _edit_selected(self):
        self._edit_clip(self.selected_clip)

    def _edit_clip(self, clip_id):
        clip = self.project.clip(clip_id)
        if clip:
            track = self.project.track(clip.track_id)
            asset = self.project.asset(clip.asset_id)
            generated = ""
            kinds = (track.kind,)
            if not asset:
                generated = "subtitle" if track.kind == "subtitle" else "title" if clip.text else "color"
                if generated != "subtitle":
                    kinds = ("still", "video")
            self._clip_dialog(kinds, asset=asset, clip=clip, generated=generated)

    def _view_production_lyrics(self):
        try:
            lyrics = self.lyrics_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self._error(exc)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Production Lyrics")
        dialog.resize(520, 440)
        layout = QVBoxLayout(dialog)
        viewer = QPlainTextEdit(lyrics)
        viewer.setReadOnly(True)
        layout.addWidget(viewer)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _import_srt(self):
        tracks = [track for track in self.project.tracks if track.kind == "subtitle"]
        if not tracks:
            self._error("Add a subtitle track first.")
            return
        labels = [f"{track.name} ({self.project.tracks.index(track) + 1})" for track in tracks]
        label, ok = QInputDialog.getItem(self, "Subtitle track", "Place imported cues on", labels, 0, False)
        if not ok:
            return
        offset, ok = QInputDialog.getDouble(self, "Subtitle offset", "Offset in seconds",
                                             self.playhead / FPS, 0, 86400, 3)
        if not ok:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import subtitles", "", "SubRip (*.srt)")
        if path:
            candidate = copy.deepcopy(self.project)
            try:
                track = tracks[labels.index(label)]
                candidate.import_subtitles(path, track.id, seconds_to_frames(offset))
                self._commit(candidate, track_id=track.id, status="Imported SRT subtitle cues.")
            except Exception as exc:
                self._error(exc)

    def _current_track(self):
        return next((track for track in self.project.tracks if track.id == self.selected_track), None)

    def _add_track(self):
        labels = [KIND_NAMES[kind] for kind in TRACK_KINDS]
        label, ok = QInputDialog.getItem(self, "New track", "Track type", labels, 0, False)
        if not ok:
            return
        kind = TRACK_KINDS[labels.index(label)]
        name, ok = QInputDialog.getText(self, "New track", "Track name",
                                        text=f"{label} {sum(track.kind == kind for track in self.project.tracks) + 1}")
        if ok:
            candidate = copy.deepcopy(self.project)
            try:
                track = candidate.add_track(kind, name)
                self._commit(candidate, clip_id="", track_id=track.id, status=f"Added {name}.")
            except ValueError as exc:
                self._error(exc)

    def _rename_track(self):
        track = self._current_track()
        if track:
            name, ok = QInputDialog.getText(self, "Rename track", "Track name", text=track.name)
            if ok and name.strip():
                candidate = copy.deepcopy(self.project)
                candidate.tracks = [replace(t, name=name.strip()) if t.id == track.id else t for t in candidate.tracks]
                self._commit(candidate)

    def _toggle_track(self, track_id=None):
        track = self.project.track(track_id) if track_id else self._current_track()
        if track:
            candidate = copy.deepcopy(self.project)
            candidate.tracks = [replace(t, enabled=not t.enabled) if t.id == track.id else t for t in candidate.tracks]
            self._commit(candidate, status=f"{track.name} {'disabled' if track.enabled else 'enabled'}.")

    def _toggle_solo(self, track_id=None):
        track = self.project.track(track_id) if track_id else self._current_track()
        if track:
            self.solo_track = "" if self.solo_track == track.id else track.id
            self._update_preview()
            self.status.setText(f"Solo: {track.name}" if self.solo_track else "Solo cleared.")
            self._refresh()

    def _clear_solo(self):
        self.solo_track = ""
        self._update_preview()
        self.status.setText("Solo cleared.")
        self._refresh()

    def _reorder_track(self, direction):
        track = self._current_track()
        if track:
            candidate = copy.deepcopy(self.project)
            index = candidate.tracks.index(track)
            new = index + direction
            if 0 <= new < len(candidate.tracks):
                candidate.tracks[index], candidate.tracks[new] = candidate.tracks[new], candidate.tracks[index]
                self._commit(candidate, status="Track order updated.")

    def _remove_track(self):
        track = self._current_track()
        if not track:
            return
        if any(clip.track_id == track.id for clip in self.project.clips):
            if QMessageBox.question(self, "Remove track", f"Remove {track.name} and all its clips?",
                                    QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return
        candidate = copy.deepcopy(self.project)
        candidate.tracks = [t for t in candidate.tracks if t.id != track.id]
        candidate.clips = [clip for clip in candidate.clips if clip.track_id != track.id]
        self._commit(candidate, clip_id="", track_id="", status=f"Removed {track.name}.")

    def _select(self, clip_id, track_id):
        self.selected_clip, self.selected_track = clip_id, track_id
        self.timeline.selected_clip, self.timeline.selected_track = clip_id, track_id
        self.timeline.update()
        self._refresh_selection()

    def _move(self, clip_id, track_id, start):
        clip = self.project.clip(clip_id)
        if not clip:
            return
        candidate = copy.deepcopy(self.project)
        try:
            candidate.put_clip(replace(clip, track_id=track_id, start=start))
            self._commit(candidate, clip_id=clip_id, track_id=track_id)
        except ValueError as exc:
            self._error(exc)

    def _split(self):
        candidate = copy.deepcopy(self.project)
        try:
            right = candidate.split(self.selected_clip, self.playhead)
            self._commit(candidate, clip_id=right.id, status="Split clip at playhead.")
        except ValueError as exc:
            self._error(exc)

    def _delete_clip(self):
        if self.project.clip(self.selected_clip):
            candidate = copy.deepcopy(self.project)
            candidate.clips = [clip for clip in candidate.clips if clip.id != self.selected_clip]
            self._commit(candidate, clip_id="", status="Deleted clip.")

    def _ripple_cut(self):
        if not self.project.duration:
            return
        clip = self.project.clip(self.selected_clip)
        dialog = QDialog(self)
        dialog.setWindowTitle("Ripple cut across all tracks")
        root = QVBoxLayout(dialog)
        label = QLabel("Remove a time interval from every track and close the gap. Later clips shift together.")
        label.setWordWrap(True)
        root.addWidget(label)
        form = QFormLayout()
        start = _seconds_spin(clip.start if clip else min(self.playhead, self.project.duration - 1))
        end = _seconds_spin(clip.end if clip else min(self.playhead + FPS, self.project.duration))
        for spin in (start, end):
            spin.setMaximum(self.project.duration / FPS)
        form.addRow("Cut from", start)
        form.addRow("Cut to", end)
        root.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Ripple cut")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        root.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            candidate = copy.deepcopy(self.project)
            try:
                first, last = seconds_to_frames(start.value()), seconds_to_frames(end.value())
                candidate.ripple_cut(first, last)
                self.playhead = first
                self._commit(candidate, clip_id="", status=f"Removed {(last - first) / FPS:.3f} s across all tracks.")
            except ValueError as exc:
                self._error(exc)

    def _refresh_time(self):
        self.preview_time.setText(f"{_timecode(self.playhead)} / {_timecode(self.project.duration)}")
        if not self.preview_slider.isSliderDown():
            self.preview_slider.setValue(min(self.playhead, self.project.duration))

    def _seek(self, frame):
        self.playhead = max(0, frame)
        self.timeline.playhead = self.playhead
        self.timeline.update()
        self._refresh_time()
        if self.preview_ready:
            if self.playhead > self.project.duration:
                self.player.pause()
            self.player.seek(min(self.playhead, self.project.duration))

    def _zoom(self, scale):
        self.timeline.viewport_width = max(1, self.scroll.viewport().width())
        self.timeline.set_zoom(scale)

    def _fit_timeline(self):
        width = max(100, self.scroll.viewport().width() - self.timeline.HEADER - 20)
        scale = min(self.zoom.maximum(), width / max(5, self.project.duration / FPS))
        self.zoom.setValue(max(self.zoom.minimum(), round(scale)))
        self._zoom(scale)
        self.scroll.horizontalScrollBar().setValue(0)

    def _player_position(self, frame):
        if self.preview_ready and self.playhead <= self.project.duration:
            self.playhead = frame
            self.timeline.playhead = frame
            self.timeline.update()
            self._refresh_time()
            if self.player.playing:
                x = int(self.timeline._x(frame))
                scrollbar = self.scroll.horizontalScrollBar()
                if x < scrollbar.value() or x > scrollbar.value() + self.scroll.viewport().width() - 40:
                    scrollbar.setValue(max(0, x - self.timeline.HEADER))

    def _playback_state(self, playing):
        self.play_button.setText("Pause" if playing else "Play")

    def _playback_error(self, message):
        self._invalidate_preview()
        self.screen.clear_frame("Preview playback failed.")
        self.status.setText(f"Preview playback: {message}")
        self._refresh()

    def _toggle_play(self):
        if self.preview_ready:
            if self.player.playing:
                self.player.pause()
            else:
                if self.playhead >= self.project.duration:
                    self._seek(0)
                self.player.play()

    def _stop_play(self):
        self.player.pause()
        self._seek(0)

    def _start_render(self, preview):
        if self.worker or not self.project.duration:
            return
        if preview:
            self._invalidate_preview()
            output = self.preview_path
            self.screen.clear_frame("Rendering preview…")
        else:
            suggested = self.project_file.with_suffix(".mp4") if self.project_file else Path("output.mp4")
            if self.production_root is not None and self.project_file is not None:
                name = self.project_file.name.removesuffix(".nlve.json")
                suggested = self.production_root / "exports" / f"{name}.mp4"
            path, _ = QFileDialog.getSaveFileName(self, "Render video", str(suggested), "MP4 video (*.mp4)")
            if not path:
                return
            if not path.lower().endswith(".mp4") and Path(path + ".mp4").exists():
                if QMessageBox.question(self, "Replace video?", f"Replace {path}.mp4?",
                                        QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                    return
            output = Path(path if path.lower().endswith(".mp4") else path + ".mp4").resolve()
            if output == self.project_file:
                self._error("Choose an output separate from the project document.")
                return
        self.player.pause()
        self.worker = RenderWorker(copy.deepcopy(self.project), output, preview, self)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self._render_finished)
        self.menuBar().setEnabled(False)
        for toolbar in self.findChildren(QToolBar):
            toolbar.setEnabled(False)
        self.vertical.setEnabled(False)
        self.mixer_dock.setEnabled(False)
        self.cancel_button.show()
        self.status.setText("Preparing preview…" if preview else "Preparing final render…")
        self.worker.start()

    def _cancel_render(self):
        if self.worker:
            self.worker.cancel_event.set()
            self.status.setText("Cancelling render…")
            self.cancel_button.setEnabled(False)

    def _render_finished(self):
        worker = self.worker
        self.worker = None
        self.menuBar().setEnabled(True)
        for toolbar in self.findChildren(QToolBar):
            toolbar.setEnabled(True)
        self.vertical.setEnabled(True)
        self.mixer_dock.setEnabled(True)
        self.cancel_button.hide()
        self.cancel_button.setEnabled(True)
        if worker.result:
            if worker.preview:
                try:
                    self.player.load(worker.result, self.project, self.playhead, self.solo_track)
                    self.preview_ready = True
                    self.status.setText("Preview ready. Play or switch tracks live.")
                except Exception as exc:
                    self._playback_error(str(exc))
            else:
                self.status.setText(f"Rendered {worker.result}")
        elif worker.error:
            self.status.setText(worker.error.splitlines()[0])
            if worker.preview:
                self.screen.clear_frame("Build a preview to play the current timeline.")
            if not worker.cancel_event.is_set():
                self._error(worker.error)
        worker.deleteLater()
        self._refresh()

    def eventFilter(self, watched, event):
        """Extend the timeline canvas whenever its scroll viewport changes size."""
        if hasattr(self, "scroll") and watched == self.scroll.viewport() and event.type() == QEvent.Resize:
            self.timeline.viewport_width = max(1, self.scroll.viewport().width())
            self.timeline._resize_canvas()
        return super().eventFilter(watched, event)

    def closeEvent(self, event):
        """Cancel an active render safely and protect unsaved project edits."""
        if self.worker:
            self._cancel_render()
            event.ignore()
        elif not self._confirm_leave():
            event.ignore()
        else:
            self._invalidate_preview()
            self.preview_directory.cleanup()
            event.accept()


def main(argv=None):
    """Start NLVE with an optional native timeline and production directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, help="Existing NLVE timeline to open")
    parser.add_argument("--production-root", type=Path, help="Keep imported media inside this production")
    parser.add_argument("--lyrics", type=Path, help="Read-only lyrics from the selected production take")
    args = parser.parse_args(argv)
    if args.production_root is not None:
        if args.project is None or args.project.resolve().parent != args.production_root.resolve():
            parser.error("A production timeline must be saved directly in the production root.")
    if args.lyrics is not None:
        if args.production_root is None or not args.lyrics.resolve().is_relative_to(args.production_root.resolve()):
            parser.error("Production lyrics must belong to the production directory.")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Non-linear Video Editor")
    app.setStyle("Fusion")
    window = VideoEditorWindow(args.project, production_root=args.production_root, lyrics_path=args.lyrics)
    fit_window_to_available_screen(window, center=True)
    window.show()
    return app.exec()
