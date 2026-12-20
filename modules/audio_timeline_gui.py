"""PyQtGraph multitrack waveform view, selection tools and timeline controls."""

from __future__ import annotations

from functools import partial
from math import ceil, log10

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)
import pyqtgraph as pg

from modules.audio_timeline import SAMPLE_RATE

COLORS = ("#a8b4c2", "#67c5ff", "#e4a35f", "#78d7a1", "#d0a0ff", "#f2d37e", "#f390a6")


class SelectionViewBox(pg.ViewBox):
    """Use left drag for time selection and retain PyQtGraph wheel zoom."""

    rangeDragged = Signal(float, float)
    timeClicked = Signal(float, bool)

    def mouseDragEvent(self, event, axis=None):
        """Select a horizontal range when the left mouse button is dragged."""
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.rangeDragged.emit(self.mapToView(event.buttonDownPos()).x(),
                                   self.mapToView(event.pos()).x())
        else:
            super().mouseDragEvent(event, axis)

    def mouseClickEvent(self, event):
        """Seek on click, or select the split segment on double click."""
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.timeClicked.emit(self.mapToView(event.pos()).x(), event.double())
        else:
            super().mouseClickEvent(event)


class TimeAxis(pg.AxisItem):
    """Display waveform time in minutes and seconds with fractional detail."""

    def tickStrings(self, values, scale, spacing):
        """Format time ticks according to the zoom level."""
        digits = min(6, max(0, ceil(-log10(spacing)))) if spacing > 0 else 0
        labels = []
        for value in values:
            minutes, seconds = divmod(round(max(0, value), digits), 60)
            width = 2 + (digits + 1 if digits else 0)
            labels.append(f"{int(minutes)}:{seconds:0{width}.{digits}f}")
        return labels


class AudioTimelineWidget(QWidget):
    """Shared timeline, editable time selection and track-level controls."""

    seekRequested = Signal(int)
    trackSelected = Signal(str)
    trackStateChanged = Signal(str, str, bool)
    editRequested = Signal(str)
    undoRequested = Signal()
    redoRequested = Signal()
    playSelectionRequested = Signal()
    exportSelectionRequested = Signal()
    refreshRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source_frames = 0
        self.frames = 0
        self.cursor = 0
        self.selection = None
        self.selected_name = ""
        self.ready = False
        self._syncing = False
        self._lanes = {}
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        tools = QHBoxLayout()
        self.undo_button = QPushButton("Undo")
        self.redo_button = QPushButton("Redo")
        self.undo_button.clicked.connect(self.undoRequested)
        self.redo_button.clicked.connect(self.redoRequested)
        tools.addWidget(self.undo_button)
        tools.addWidget(self.redo_button)
        self.edit_buttons = {}
        for kind, title in (("split", "Split"), ("silence", "Silence"), ("cut", "Ripple cut"),
                            ("trim", "Trim"), ("fade_in", "Fade in"), ("fade_out", "Fade out")):
            button = QPushButton(title)
            button.clicked.connect(partial(self.editRequested.emit, kind))
            self.edit_buttons[kind] = button
            tools.addWidget(button)
        self.scope = QComboBox()
        self.scope.addItem("Selected track", False)
        self.scope.addItem("All tracks", True)
        self.scope.setCurrentIndex(1)
        self.scope.setToolTip("Apply edits to the highlighted lane or to every synchronized lane.")
        self.scope.currentIndexChanged.connect(self.refresh_controls)
        tools.addWidget(QLabel("Edit scope"))
        tools.addWidget(self.scope)
        tools.addStretch()
        layout.addLayout(tools)

        selection_bar = QHBoxLayout()
        self.start = self._time_spin()
        self.end = self._time_spin()
        self.start.editingFinished.connect(self._selection_fields_changed)
        self.end.editingFinished.connect(self._selection_fields_changed)
        selection_bar.addWidget(QLabel("Start (s)"))
        selection_bar.addWidget(self.start)
        selection_bar.addWidget(QLabel("End (s)"))
        selection_bar.addWidget(self.end)
        self.selection_label = QLabel("No selection")
        selection_bar.addWidget(self.selection_label)
        self.play_target = QComboBox()
        self.play_target.addItem("Mix", "mix")
        self.play_target.addItem("Selected track", "track")
        self.play_target.addItem("Original", "original")
        self.play_target.setToolTip("Choose which audio to play or export for the selected range.")
        selection_bar.addWidget(self.play_target)
        self.play_selection = QPushButton("Play selection")
        self.play_selection.clicked.connect(self.playSelectionRequested)
        self.loop = QCheckBox("Loop")
        self.export_selection = QPushButton("Export selection…")
        self.export_selection.clicked.connect(self.exportSelectionRequested)
        for control in (self.play_selection, self.loop, self.export_selection):
            selection_bar.addWidget(control)
        selection_bar.addStretch()
        layout.addLayout(selection_bar)

        zoom_bar = QHBoxLayout()
        self.zoom_in = QPushButton("Zoom +")
        self.zoom_out = QPushButton("Zoom −")
        self.zoom_fit = QPushButton("Fit all")
        self.zoom_selection = QPushButton("Fit selection")
        refresh = QPushButton("Refresh waveforms")
        refresh.clicked.connect(self.refreshRequested)
        self.zoom_in.clicked.connect(lambda: self._zoom(0.5))
        self.zoom_out.clicked.connect(lambda: self._zoom(2))
        self.zoom_fit.clicked.connect(self.fit_all)
        self.zoom_selection.clicked.connect(self._fit_selection)
        for button in (self.zoom_in, self.zoom_out, self.zoom_fit, self.zoom_selection):
            zoom_bar.addWidget(button)
        zoom_bar.addWidget(refresh)
        zoom_bar.addWidget(QLabel("Drag to select · click to seek · middle-drag to pan"))
        zoom_bar.addStretch()
        layout.addLayout(zoom_bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(QLabel("Import audio to view the timeline."))
        layout.addWidget(self.scroll, 1)
        self.refresh_controls()

    @staticmethod
    def _time_spin():
        spin = QDoubleSpinBox()
        spin.setDecimals(3)
        spin.setRange(0, 0)
        spin.setSingleStep(0.1)
        spin.setKeyboardTracking(False)
        spin.setMinimumWidth(90)
        return spin

    def set_busy(self, text):
        """Release old plotted data while preparing a fresh waveform cache."""
        self.ready = False
        self._lanes.clear()
        self.scroll.setWidget(QLabel(text))
        self.refresh_controls()

    def set_waveforms(self, project, source_frames, data, *, visible_range=None):
        """Display the edited source and stem lanes, sharing time and selection."""
        old_name = self.selected_name
        self.ready = False
        self.source_frames = source_frames
        self.frames = project.timeline.length(source_frames)
        self.history = project.timeline
        self.cursor = min(self.cursor, self.frames)
        if self.selection:
            start, end = self.selection
            self.selection = (start, min(end, self.frames)) if start < self.frames else None
        self._lanes.clear()
        surface = QWidget()
        rows = QVBoxLayout(surface)
        rows.setContentsMargins(2, 2, 4, 2)
        rows.setSpacing(4)
        first_view = None
        mix_names = {track.name for track in project.tracks}
        for index, track in enumerate(project.timeline_tracks):
            name = track.name
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            controls = QWidget()
            controls.setFixedWidth(144)
            controls_layout = QVBoxLayout(controls)
            controls_layout.setContentsMargins(5, 3, 5, 3)
            select = QPushButton(name)
            select.setCheckable(True)
            select.setStyleSheet("QPushButton:checked { background: #386fa8; border: 1px solid #83b6e5; }")
            select.clicked.connect(partial(self.select_track, name))
            controls_layout.addWidget(select)
            mix_controls = QHBoxLayout()
            checks = {}
            if name in mix_names:
                for key, label in (("mute", "Mute"), ("solo", "Solo")):
                    check = QCheckBox(label)
                    check.setChecked(getattr(track.settings, key))
                    check.toggled.connect(partial(self.trackStateChanged.emit, name, key))
                    checks[key] = check
                    mix_controls.addWidget(check)
            else:
                mix_controls.addWidget(QLabel("Source reference"))
            controls_layout.addLayout(mix_controls)
            row_layout.addWidget(controls)

            view = SelectionViewBox(enableMenu=False)
            plot = pg.PlotWidget(viewBox=view, axisItems={"bottom": TimeAxis(orientation="bottom")},
                                 background="#20252b")
            plot.setFixedHeight(84 if index == 0 else 65)
            plot.hideAxis("left")
            if index != 0:
                plot.hideAxis("bottom")
            plot.setMouseEnabled(x=True, y=False)
            view.setMouseMode(pg.ViewBox.PanMode)
            plot.setYRange(-1, 1, padding=0)
            view.setLimits(xMin=0, xMax=self.frames / SAMPLE_RATE, minXRange=1 / SAMPLE_RATE)
            view.disableAutoRange()
            plot.showGrid(x=True, alpha=0.18)
            curve = plot.plot(pen=pg.mkPen(COLORS[index % len(COLORS)], width=1))
            plot.addItem(pg.InfiniteLine(pos=0, angle=0, pen=pg.mkPen("#535b64")))
            playhead = pg.InfiniteLine(pos=0, angle=90, pen=pg.mkPen("#f4e4a4", width=2))
            plot.addItem(playhead)
            region = pg.LinearRegionItem(values=(0, 0), bounds=(0, self.frames / SAMPLE_RATE),
                                         brush=pg.mkBrush(100, 180, 235, 65),
                                         pen=pg.mkPen("#91cefa"))
            region.setZValue(5)
            region.hide()
            plot.addItem(region)
            for point in project.timeline.split_points(name, source_frames):
                marker = pg.InfiniteLine(pos=point / SAMPLE_RATE, angle=90,
                                         pen=pg.mkPen("#ec9c5c", style=Qt.DashLine))
                plot.addItem(marker)
            self._lanes[name] = dict(view=view, plot=plot, curve=curve, playhead=playhead,
                                     region=region, select=select, checks=checks, data=data[name])
            view.rangeDragged.connect(partial(self._drag_selection, name))
            view.timeClicked.connect(partial(self._click_time, name))
            region.sigRegionChanged.connect(partial(self._region_changed, name))
            view.sigXRangeChanged.connect(partial(self._redraw, name))
            if first_view is None:
                first_view = view
            else:
                view.setXLink(first_view)
            row_layout.addWidget(plot, 1)
            rows.addWidget(row)
        rows.addStretch()
        self.scroll.setWidget(surface)
        self.ready = True
        self.select_track(old_name if old_name in self._lanes else project.tracks[0].name)
        for spin in (self.start, self.end):
            spin.setMaximum(self.frames / SAMPLE_RATE)
        if visible_range:
            self._set_range(*visible_range)
        else:
            self.fit_all()
        self.set_cursor(self.cursor)
        self.set_selection(self.selection)
        for name in self._lanes:
            self._redraw(name)
        self.refresh_controls()

    def select_track(self, name, *_):
        """Select a timeline lane and notify the linked mixer."""
        if name not in self._lanes:
            return
        changed = name != self.selected_name
        self.selected_name = name
        for lane_name, lane in self._lanes.items():
            lane["select"].setChecked(lane_name == name)
        if changed:
            self.trackSelected.emit(name)
        self.refresh_controls()

    def update_track_settings(self, track):
        """Synchronize the lane's mute and solo checkboxes with mixer settings."""
        lane = self._lanes.get(track.name)
        if lane:
            for key, check in lane["checks"].items():
                with QSignalBlocker(check):
                    check.setChecked(getattr(track.settings, key))

    def _bounded_frame(self, seconds):
        return min(self.frames, max(0, round(seconds * SAMPLE_RATE)))

    def _drag_selection(self, name, start, end):
        self.select_track(name)
        self.set_selection(tuple(sorted((self._bounded_frame(start), self._bounded_frame(end)))))

    def _click_time(self, name, seconds, double):
        self.select_track(name)
        frame = self._bounded_frame(seconds)
        if double:
            points = [0, *self.history.split_points(name, self.source_frames), self.frames]
            for start, end in zip(points, points[1:]):
                if start <= frame <= end:
                    self.set_selection((start, end))
                    break
        else:
            self.set_selection(None)
        self.seekRequested.emit(frame)

    def _region_changed(self, name, region):
        if not self._syncing:
            self.select_track(name)
            self.set_selection(tuple(self._bounded_frame(value) for value in region.getRegion()))

    def _selection_fields_changed(self):
        start, end = self.start.value(), self.end.value()
        selection = (self._bounded_frame(start), self._bounded_frame(end))
        self.set_selection(selection)
        if self.selection is None and start != end:
            self.start.setValue(start)
            self.end.setValue(end)
            self.selection_label.setText("End must follow start")

    def set_selection(self, selection):
        """Set or clear a range and synchronize all region overlays and time fields."""
        if selection is not None:
            start, end = (max(0, min(self.frames, int(frame))) for frame in selection)
            selection = (start, end) if start < end else None
        self.selection = selection
        self._syncing = True
        try:
            for lane in self._lanes.values():
                region = lane["region"]
                if selection:
                    region.setRegion(tuple(frame / SAMPLE_RATE for frame in selection))
                    region.show()
                else:
                    region.hide()
            start, end = selection or (self.cursor, self.cursor)
            for spin, frame in ((self.start, start), (self.end, end)):
                with QSignalBlocker(spin):
                    spin.setValue(frame / SAMPLE_RATE)
            self.selection_label.setText(f"{(end - start) / SAMPLE_RATE:.3f} s" if selection else "No selection")
        finally:
            self._syncing = False
        self.refresh_controls()

    def set_cursor(self, frame):
        """Update the synchronized playheads without altering the selection."""
        self.cursor = min(self.frames, max(0, frame))
        for lane in self._lanes.values():
            lane["playhead"].setPos(self.cursor / SAMPLE_RATE)
        if not self.selection:
            if not self.start.hasFocus() and not self.end.hasFocus():
                for spin in (self.start, self.end):
                    with QSignalBlocker(spin):
                        spin.setValue(self.cursor / SAMPLE_RATE)
            self.refresh_controls()

    def visible_range(self):
        """Return the common horizontal view range in seconds, if available."""
        if self._lanes:
            return next(iter(self._lanes.values()))["view"].viewRange()[0]
        return None

    def _set_range(self, left, right):
        if self._lanes:
            duration = self.frames / SAMPLE_RATE
            width = min(duration, max(1 / SAMPLE_RATE, right - left))
            left = min(max(0, left), duration - width)
            next(iter(self._lanes.values()))["view"].setXRange(left, left + width, padding=0)

    def _zoom(self, factor):
        visible = self.visible_range()
        if visible:
            center = self.cursor / SAMPLE_RATE
            if not visible[0] <= center <= visible[1]:
                center = sum(visible) / 2
            half = (visible[1] - visible[0]) * factor / 2
            self._set_range(center - half, center + half)

    def fit_all(self):
        """Fit the entire edited timeline horizontally."""
        self._set_range(0, self.frames / SAMPLE_RATE)

    def _fit_selection(self):
        if self.selection:
            self._set_range(*(frame / SAMPLE_RATE for frame in self.selection))

    def _redraw(self, name, *_):
        lane = self._lanes.get(name)
        if lane is None:
            return
        left, right = lane["view"].viewRange()[0]
        x, y = lane["data"].view(left * SAMPLE_RATE, right * SAMPLE_RATE)
        lane["curve"].setData(x, y)

    def refresh_controls(self, *_):
        """Enable only actions valid for the current selection and edit scope."""
        ready = self.ready and self.isEnabled()
        selected = ready and self.selection is not None
        for widget in (self.scope, self.start, self.end, self.play_target, self.loop,
                       self.zoom_in, self.zoom_out, self.zoom_fit):
            widget.setEnabled(ready)
        for widget in (self.play_selection, self.export_selection, self.zoom_selection):
            widget.setEnabled(selected)
        self.undo_button.setEnabled(ready and self.history.cursor > 0)
        self.redo_button.setEnabled(ready and self.history.cursor < len(self.history.edits))
        for kind, button in self.edit_buttons.items():
            enabled = selected
            if kind == "split":
                enabled = ready and 0 < self.cursor < self.frames
            elif kind == "cut":
                enabled = selected and self.scope.currentData() and self.selection != (0, self.frames)
            button.setEnabled(bool(enabled))
        self.edit_buttons["cut"].setToolTip("Remove the time range from every lane (All tracks scope).")
