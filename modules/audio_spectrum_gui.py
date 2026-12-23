"""Log-frequency spectrum visualization of the PCM sent to audio playback."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from modules.qt_theme import theme_palette
from PySide6.QtCore import QTimer

from modules.audio_timeline import SAMPLE_RATE


FFT_FRAMES = 8192
MIN_DB = -90


def spectrum_db(samples, sample_rate=SAMPLE_RATE):
    """Return Hann-windowed FFT frequencies and combined stereo levels in dBFS."""
    samples = np.asarray(samples)
    if samples.ndim != 2 or samples.shape[1] != 2 or len(samples) < 3:
        raise ValueError("Spectrum requires at least three stereo sample frames.")
    window = np.hanning(len(samples))
    transformed = np.fft.rfft(samples * window[:, None], axis=0)
    amplitudes = 2 * np.sqrt(np.mean(np.abs(transformed) ** 2, axis=1)) / window.sum()
    levels = 20 * np.log10(np.maximum(amplitudes, 10 ** (MIN_DB / 20)))
    return np.fft.rfftfreq(len(samples), 1 / sample_rate), np.clip(levels, MIN_DB, 0)


class PlaybackSpectrum(pg.PlotWidget):
    """Display the most recent playback samples at up to 20 refreshes per second."""

    def __init__(self, parent=None):
        super().__init__(parent=parent, background="#20252b")
        self.setAccessibleName("Live playback frequency spectrum")
        self.setMinimumHeight(170)
        self.setMouseEnabled(x=False, y=False)
        self.setMenuEnabled(False)
        self.hideButtons()
        self.setLabel("left", "Level", units="dBFS")
        self.setLabel("bottom", "Frequency (Hz)")
        self.setLogMode(x=True, y=False)
        frequencies = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
        self.getAxis("bottom").setTicks([[(np.log10(frequency),
                                           f"{frequency // 1000}k" if frequency >= 1000 else str(frequency))
                                          for frequency in frequencies]])
        self.setXRange(np.log10(18), np.log10(22000), padding=0)
        self.setYRange(MIN_DB, 0, padding=0)
        self.showGrid(x=True, y=True, alpha=0.24)
        self.curve = self.plot(pen=pg.mkPen("#67c5ff", width=1.7), fillLevel=MIN_DB,
                               brush=pg.mkBrush(60, 151, 210, 65))
        self._samples = np.zeros((FFT_FRAMES, 2), dtype=np.float32)
        self._dirty = False
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._refresh)
        self.reset()

    def append_samples(self, samples):
        """Keep a bounded rolling history of live stereo playback PCM."""
        count = min(len(samples), FFT_FRAMES)
        if not count:
            return
        if count < FFT_FRAMES:
            self._samples[:-count] = self._samples[count:]
        self._samples[-count:] = samples[-count:]
        self._dirty = True
        if not self._timer.isActive():
            self._timer.start()

    def set_theme(self, theme):
        """Change analyzer colors without resetting samples or playback state."""
        dark = theme == "dark"
        palette = theme_palette(theme)
        self.setBackground("#20252b" if dark else palette.base().color())
        for name in ("left", "bottom"):
            axis = self.getAxis(name)
            axis.setPen(palette.mid().color())
            axis.setTextPen(palette.text().color())
        self.setLabel("left", "Level", units="dBFS", color=palette.text().color().name())
        self.setLabel("bottom", "Frequency (Hz)", color=palette.text().color().name())
        self.curve.setPen(pg.mkPen("#67c5ff" if dark else "#0072af", width=1.7))

    def reset(self):
        """Clear the analyzer after a stop, pause, seek or source change."""
        self._timer.stop()
        self._samples.fill(0)
        self._dirty = False
        self.curve.setData([20, 20000], [MIN_DB, MIN_DB])

    def _refresh(self):
        if self._dirty and self.isVisible():
            frequencies, levels = spectrum_db(self._samples)
            self.curve.setData(frequencies[1:], levels[1:])
            self._dirty = False
