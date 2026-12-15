"""Legend — the series names beside a live plot (live box under the canvas),
and the grip that sets the live plot's height."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QSplitter, QSplitterHandle, QWidget

from .. import theme
from ..plot_text import _TOKENS

PLOT_H = 150          # live plot height (default)
PLOT_H_MIN, PLOT_H_MAX = 110, 520
LEGEND_W = 170        # legend column width beside the plot (default)
LEGEND_W_MIN, LEGEND_W_MAX = 80, 420


class PlotLegend(QWidget):
    """The legend in a column of its own beside the plot (line profile v0.74,
    FRAP v0.77): the white plot background goes on to the left, the names
    wrap inside the column, so a long name never takes room from the plot.
    entries: [(name, rgb 0–1)] (a line) or [(name, rgb, kind)], kind 'line',
    'open' / 'filled' (marker) or 'none' (text only)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self.setMinimumHeight(60)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

    def set_entries(self, entries):
        self.entries = [tuple(e) if len(e) == 3 else (e[0], e[1], 'line') for e in entries]
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(255, 255, 255))  # the plot's white
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        f = QFont(self.font())
        f.setPixelSize(11)  # matplotlib's 8 pt legend at the plot's 100 dpi
        p.setFont(f)
        fm = p.fontMetrics()
        y = 12.0
        text_w = max(10, self.width() - 44)
        for name, rgb, kind in self.entries:
            col = QColor.fromRgbF(*rgb)
            cy = y + fm.ascent() / 2 + 1
            if kind == 'line':
                p.setPen(QPen(col, 1.6))
                p.drawLine(QPointF(12, cy), QPointF(32, cy))
            elif kind in ('open', 'filled'):
                p.setPen(QPen(col, 1.0))
                p.setBrush(col if kind == 'filled' else QColor(255, 255, 255))
                p.drawRect(QRectF(18.5, cy - 3.5, 7, 7))
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(0, 0, 0))
            lines = wrap_lines(str(name), fm, text_w)
            for k, line in enumerate(lines):
                p.drawText(QPointF(38, y + fm.ascent() + k * fm.lineSpacing()), line)
            y += max(1, len(lines)) * fm.lineSpacing() + 4
        p.end()


def wrap_lines(text: str, fm, width: int) -> list:
    """text in lines of at most width pixels, broken at spaces, commas, _ - /
    (a word longer than the line is cut)."""
    out = []
    for para in text.split('\n'):
        line = ''
        for tok in _TOKENS.findall(para):
            if not line or fm.horizontalAdvance((line + tok).rstrip()) <= width:
                line += tok
            else:
                out.append(line.rstrip())
                line = tok
            while fm.horizontalAdvance(line.rstrip()) > width and len(line) > 1:
                cut = len(line) - 1
                while cut > 1 and fm.horizontalAdvance(line[:cut]) > width:
                    cut -= 1
                out.append(line[:cut])
                line = line[cut:]
        out.append(line.rstrip())
    return out


class _PlotHandle(QSplitterHandle):
    """The divider between legend and plot: the plot's white with a small
    grey mark, so the two read as one white plot area."""

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(255, 255, 255))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(theme.color('label'))
        c.setAlphaF(0.18)
        p.setBrush(c)
        h = min(28, self.height() - 8)
        p.drawRoundedRect(QRectF(self.width() / 2 - 1.5, (self.height() - h) / 2, 3, h), 1.5, 1.5)
        p.end()


class PlotSplitter(QSplitter):
    """Legend | plot of a live plot: two spaces of their own; dragging the
    divider gives one more room (tool tip on the handle)."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(8)

    def createHandle(self):
        h = _PlotHandle(self.orientation(), self)
        h.setToolTip('끌어서 범례 칸 / 그래프 칸 너비 조절')
        return h


class PlotGrip(QWidget):
    """A thin bar with a capsule mark: drag it to make the plot under it
    taller or shorter (dragged(dy), dy > 0 = down); double-click = default."""

    dragged = Signal(int)
    released = Signal()
    reset = Signal()

    def __init__(self, tip='끌어서 그래프 높이 조절 · 두 번 클릭: 기본 높이', parent=None):
        super().__init__(parent)
        self.setFixedHeight(10)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(tip)
        self._y = None

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(theme.color('label'))
        c.setAlphaF(0.25)
        p.setBrush(c)
        w = 36
        p.drawRoundedRect(QRectF((self.width() - w) / 2, self.height() / 2 - 2, w, 4), 2, 2)
        p.end()

    def mousePressEvent(self, ev):
        self._y = ev.globalPosition().y()

    def mouseMoveEvent(self, ev):
        if self._y is None:
            return
        y = ev.globalPosition().y()
        dy = int(round(y - self._y))
        if dy:
            self._y = y
            self.dragged.emit(dy)

    def mouseReleaseEvent(self, _ev):
        self._y = None
        self.released.emit()

    def mouseDoubleClickEvent(self, _ev):
        self.reset.emit()
