"""Pipeline flow view parts (component library): the lane canvas
(`FlowCanvas`) and the step palette (`StagePalette`) of the pipeline
window. The lane layout itself is `cytosol.pipeline_flow.layout`."""
from __future__ import annotations

import json

from PySide6.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractItemView, QFrame, QListWidget, QListWidgetItem, QToolTip, QWidget

from .. import pipeline as P
from .. import i18n, theme
from ..pipeline_flow import GROUP_COLORS, MIME, FlowLayout, FlowRow, Lane

class FlowCanvas(QWidget):
    """The lane flow of `PipelineWindow` (in a scroll area).  Click a row or
    node = select the stage, click a lane = show that ROI (its lane stays
    bright, the others dim), right-click = the stage menu; a palette entry
    dropped on it is added there (on a lane: with that ROI as input)."""

    stageClicked = Signal(int)
    laneClicked = Signal(str)
    menuAsked = Signal(int, object)          # stage index (-1 = empty place), global position
    dropped = Signal(str, dict, int, str)    # kind, settings, insert index, ROI name ('' = none)

    TOP = 64          # room for the image source above the first row
    RH = 60           # row height
    GUTTER = 280      # number · square · title / io
    LANE_W = 54
    LANE_PAD = 34     # first lane after the gutter
    VALUE_GAP = 96    # ROI lanes → value lane
    RIGHT = 150       # room for the name chips right of the last lane

    def __init__(self, parent=None):
        super().__init__(parent)
        self.flow: FlowLayout | None = None
        self.sel = -1
        self.focus_lane: int | None = None
        self.scale = 1.0
        self.errors = set()
        self._drop = None             # (insert index, lane key or None) while dragging
        self.fill_w = 0               # the box's width: row bands reach its edge
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # ---- model ----
    def set_flow(self, flow: FlowLayout, sel: int, errors=()):
        self.flow = flow
        self.sel = sel
        small = QFont(self.font())
        small.setPointSizeF(max(8.0, small.pointSizeF() - 2))
        fm = QFontMetrics(small)
        names = [i18n.tr(t) for r in flow.rows for t in r.tables[:1]] if flow.value is not None else []
        last = flow.lanes[flow.order[-1]] if flow.order else None
        if last is not None and last.kind == 'roi':
            names += [n for _r, n in last.names]
        self._right = max([fm.horizontalAdvance(n) + 60 for n in names] + [0])
        self.errors = set(errors)
        if self.focus_lane is not None and self.focus_lane not in flow.lanes:
            self.focus_lane = None
        self.updateGeometry()
        self.resize(self.sizeHint())
        self.update()

    def set_scale(self, s):
        self.scale = max(0.5, min(1.6, s))
        self.resize(self.sizeHint())
        self.update()

    def lane_x(self, key) -> float:
        f = self.flow
        xs, x = {}, self.GUTTER + self.LANE_PAD
        for k in f.order:
            if f.lanes[k].kind == 'value':
                x += self.VALUE_GAP - self.LANE_W
            xs[k] = x
            x += self.LANE_W
        return xs[key]

    def content_width(self) -> float:
        f = self.flow
        if not f or not f.order:
            return self.GUTTER + 200
        return self.lane_x(f.order[-1]) + max(self.RIGHT, getattr(self, '_right', 0))

    def _width(self) -> float:
        return max(self.content_width(), self.fill_w / self.scale)

    def set_fill(self, w):
        """The scroll box's width (rows fill it when the flow is narrower)."""
        self.fill_w = max(0, w)
        self.resize(self.sizeHint())
        self.update()

    def row_y(self, i) -> float:
        return self.TOP + i * self.RH + self.RH / 2

    def sizeHint(self):
        n = len(self.flow.rows) if self.flow else 0
        return QSize(int(self._width() * self.scale) + 1, int((self.TOP + n * self.RH + 24) * self.scale) + 1)

    def minimumSizeHint(self):
        return self.sizeHint()

    # ---- hit tests (unscaled coordinates) ----
    def _pt(self, pos) -> QPointF:
        return QPointF(pos.x() / self.scale, pos.y() / self.scale)

    def row_at(self, p) -> int:
        if not self.flow or p.y() < self.TOP:
            return -1
        i = int((p.y() - self.TOP) // self.RH)
        return i if 0 <= i < len(self.flow.rows) else -1

    def lane_at(self, p) -> int | None:
        if not self.flow:
            return None
        for k in self.flow.order:
            ln = self.flow.lanes[k]
            if ln.kind == 'image':
                continue
            if abs(p.x() - self.lane_x(k)) <= 9 and self._lane_top(ln) - 4 <= p.y() <= self._lane_bottom(ln) + 4:
                return k
        return None

    def node_rect(self, row: FlowRow) -> QRectF | None:
        f = self.flow
        if not row.enabled and not row.band:
            keys = []
        elif row.band:
            keys = [k for k in f.order if f.lanes[k].start < row.i or f.lanes[k].start == -1]
            keys = [k for k in keys if f.lanes[k].kind != 'value' or self._band_value(row)]
        elif row.on_value and f.value is not None:
            keys = [f.value]
        else:
            keys = [k for k in row.ins + row.outs if f.lanes[k].kind != 'value' and not f.lanes[k].stub]
        if not keys:
            keys = [f.image] if f.image is not None else (f.order[:1] if f.order else [])
        if not keys:
            return None
        xs = [self.lane_x(k) for k in keys]
        y = self.row_y(row.i)
        return QRectF(min(xs) - 15, y - 13, max(xs) - min(xs) + 30, 26)

    def _band_value(self, row) -> bool:
        st = self.flow._spec.stages[row.i]
        return st['kind'] == 'end.export' and self.flow.value is not None and \
            self.flow.lanes[self.flow.value].start < row.i

    def _lane_top(self, ln: Lane) -> float:
        if ln.start < 0:
            return self.TOP - 18
        return self.row_y(ln.start) + (14 if ln.kind == 'roi' else 0)

    def _lane_solid_end(self, ln: Lane) -> float:
        return self.row_y(max(ln.used_to, ln.start)) if ln.used_to >= 0 else self._lane_top(ln)

    def _lane_bottom(self, ln: Lane) -> float:
        if ln.stub:
            return self.row_y(ln.start) + 34
        if ln.kind == 'image':
            return self._lane_solid_end(ln)
        return self.row_y(len(self.flow.rows) - 1)

    # ---- painting ----
    def paintEvent(self, _ev):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.scale(self.scale, self.scale)
        f = self.flow
        if not f or not f.rows:
            qp.setPen(theme.color('label-secondary'))
            qp.drawText(QRectF(0, 0, self.width() / self.scale, 200), Qt.AlignmentFlag.AlignCenter,
                        '단계가 없습니다. 왼쪽 목록에서 단계를 끌어 놓으세요.')
            qp.end()
            return
        W = self._width()
        base = QFont(self.font())
        bold = QFont(base)
        bold.setWeight(QFont.Weight.DemiBold)
        small = QFont(base)
        small.setPointSizeF(max(8.0, base.pointSizeF() - 2))
        label, sec = theme.color('label'), theme.color('label-secondary')
        # rows
        for row in f.rows:
            r = QRectF(8, self.row_y(row.i) - self.RH / 2 + 1, W - 16, self.RH - 2)
            path = QPainterPath()
            path.addRoundedRect(r, 12, 12)
            if row.i == self.sel:
                c = QColor(theme.color('accent'))
                c.setAlphaF(0.11)
                qp.fillPath(path, c)
                c.setAlphaF(0.45)
                qp.setPen(QPen(c, 1.5))
                qp.setBrush(Qt.BrushStyle.NoBrush)
                qp.drawPath(path)
            elif row.i % 2:
                c = QColor(label)
                c.setAlphaF(0.025)
                qp.fillPath(path, c)
            if self._drop and self._drop[0] == row.i:
                qp.setPen(QPen(theme.color('accent'), 2, Qt.PenStyle.DashLine))
                qp.drawLine(QPointF(16, r.top()), QPointF(W - 16, r.top()))
            y = self.row_y(row.i)
            qp.setFont(small)
            qp.setPen(sec)
            qp.drawText(QRectF(14, y - 10, 20, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                        str(row.i + 1))
            sq = QRectF(42, y - 4, 8, 8)
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(theme.color(GROUP_COLORS.get(row.group, 'gray')))
            qp.drawRoundedRect(sq, 2, 2)
            tx = 58
            tw = self.GUTTER - tx - 6
            qp.setFont(bold)
            qp.setPen(label if row.enabled else sec)
            fm = QFontMetrics(bold)
            title = i18n.tr(row.title) + ('' if row.enabled else i18n.tr('  (꺼짐)'))
            qp.drawText(QRectF(tx, y - 18, tw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        fm.elidedText(title, Qt.TextElideMode.ElideRight, int(tw)))
            qp.setFont(small)
            qp.setPen(theme.color('orange') if (row.missing or row.i in self.errors) else sec)
            io = i18n.tr(row.io) + (i18n.tr(f'  ·  없는 ROI: {", ".join(row.missing)}') if row.missing else '')
            qp.drawText(QRectF(tx, y + 1, tw, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        QFontMetrics(small).elidedText(io, Qt.TextElideMode.ElideRight, int(tw)))
        # lanes
        for k in f.order:
            self._paint_lane(qp, f.lanes[k])
        # value arrows
        if f.value is not None:
            vx = self.lane_x(f.value)
            for row in f.rows:
                if not row.enabled or row.on_value:
                    continue
                nr = self.node_rect(row)
                if nr is None:
                    continue
                y = self.row_y(row.i)
                if row.value_out:
                    self._arrow(qp, nr.right() + 3, vx - 12, y)
                if row.value_in:
                    self._arrow(qp, vx - 3, nr.right() + 10, y)
        # source
        if f.image is not None:
            x = self.lane_x(f.image)
            hexa = QPolygonF([QPointF(x - 8, self.TOP - 44), QPointF(x + 8, self.TOP - 44), QPointF(x + 15, self.TOP - 31),
                              QPointF(x + 8, self.TOP - 18), QPointF(x - 8, self.TOP - 18), QPointF(x - 15, self.TOP - 31)])
            c = QColor(theme.color('gray'))
            qp.setPen(QPen(c, 1.5))
            c.setAlphaF(0.25)
            qp.setBrush(c)
            qp.drawPolygon(hexa)
            qp.setFont(small)
            qp.setPen(sec)
            qp.drawText(QPointF(x + 22, self.TOP - 27), '이미지')
        if f.value is not None:
            ln = f.lanes[f.value]
            qp.setFont(small)
            qp.setPen(sec)
            qp.drawText(QRectF(self.lane_x(ln.key) - 40, self._lane_top(ln) - 34, 80, 16),
                        Qt.AlignmentFlag.AlignCenter, '측정값')
        # nodes
        for row in f.rows:
            self._paint_node(qp, row, small, bold)
        # name chips: births and renames
        for k in f.order:
            ln = f.lanes[k]
            if ln.kind != 'roi':
                continue
            for j, (r, n) in enumerate(ln.names):
                x = self.lane_x(k)
                y = self.row_y(r) + (26 if (j == 0 and ln.parent is not None and ln.stub) else 0)
                dx = 88 if ln.stub else 20
                nr = self.node_rect(f.rows[r]) if 0 <= r < len(f.rows) else None
                if not ln.stub and nr is not None and x + dx < nr.right():
                    dx, y = 8, y + 24          # inside a wide node (several outputs): under it
                self._chip(qp, x + dx, y, n, theme.color(ln.color), small, faded=ln.stub or self._dim(k))
        for row in f.rows:
            if row.on_value or (row.value_out and row.enabled):
                for t in row.tables[:1]:
                    x = self.lane_x(f.value) + 20 if f.value is not None else 0
                    self._chip(qp, x, self.row_y(row.i), t, theme.color('gray'), small, table=True)
        qp.end()

    def _dim(self, key) -> bool:
        return self.focus_lane is not None and key != self.focus_lane

    def _paint_lane(self, qp, ln: Lane):
        x = self.lane_x(ln.key)
        c = QColor(theme.color(ln.color))
        if self._dim(ln.key):
            c.setAlphaF(0.22)
        top, solid, bottom = self._lane_top(ln), self._lane_solid_end(ln), self._lane_bottom(ln)
        w = 4.0 if ln.kind == 'roi' else 3.0
        if ln.kind == 'value':
            qp.setPen(QPen(c, w, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
            qp.drawLine(QPointF(x, top), QPointF(x, max(solid, top + 1)))
            return
        if ln.stub:
            pen = QPen(c, 2.5, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap)
            qp.setPen(pen)
            qp.setBrush(Qt.BrushStyle.NoBrush)
            px = self.lane_x(ln.parent) if ln.parent is not None else x
            y0 = self.row_y(ln.start)
            path = QPainterPath(QPointF(px, y0))
            path.cubicTo(QPointF(px + 20, y0 + 20), QPointF(px + 50, y0 + 26), QPointF(px + 70, y0 + 26))
            qp.drawPath(path)
            return
        pen = QPen(c, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        qp.setPen(pen)
        qp.setBrush(Qt.BrushStyle.NoBrush)
        if ln.parent is not None and ln.start >= 0:     # branch off the parent (or the image lane)
            px = self.lane_x(ln.parent)
            y0 = self.row_y(ln.start)
            path = QPainterPath(QPointF(px, y0))
            path.cubicTo(QPointF(px, y0 + 14), QPointF(x, y0 + 4), QPointF(x, top + 6))
            qp.drawPath(path)
        for j in ln.joins:                                # ROI 연산 inputs flowing in
            jx = self.lane_x(j)
            y0 = self.row_y(ln.start)
            jc = QColor(theme.color(self.flow.lanes[j].color))
            jc.setAlphaF(0.8 * (0.3 if self._dim(ln.key) else 1))
            qp.setPen(QPen(jc, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            path = QPainterPath(QPointF(jx, y0 - 24))
            path.cubicTo(QPointF(jx, y0 - 6), QPointF(x, y0 - 12), QPointF(x, y0))
            qp.drawPath(path)
            qp.setPen(pen)
        qp.drawLine(QPointF(x, top), QPointF(x, max(solid, top)))
        if bottom > solid + 2:
            fc = QColor(c)
            fc.setAlphaF(c.alphaF() * 0.5)
            qp.setPen(QPen(fc, 2, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap))
            qp.drawLine(QPointF(x, solid + 6), QPointF(x, bottom))

    def _arrow(self, qp, x1, x2, y):
        c = theme.color('gray')
        qp.setPen(QPen(c, 1.5, Qt.PenStyle.DashLine))
        qp.drawLine(QPointF(x1, y), QPointF(x2, y))
        d = 1 if x2 > x1 else -1
        qp.setPen(QPen(c, 1.5))
        qp.drawPolyline(QPolygonF([QPointF(x2 - 6 * d, y - 4), QPointF(x2, y), QPointF(x2 - 6 * d, y + 4)]))

    def _paint_node(self, qp, row: FlowRow, small, bold):
        r = self.node_rect(row)
        if r is None:
            return
        c = QColor(theme.color(GROUP_COLORS.get(row.group, 'gray')))
        on = row.i == self.sel
        path = QPainterPath()
        path.addRoundedRect(r, 13, 13)
        if row.band:
            fill = QColor(c)
            fill.setAlphaF(0.18)
            qp.fillPath(path, theme.color('region-box'))
            qp.fillPath(path, fill)
        else:
            qp.fillPath(path, theme.color('region-box'))
        edge = theme.color('accent') if on else c
        if not row.enabled:
            edge = theme.color('gray-3')
        qp.setPen(QPen(edge, 2.5 if on else 2))
        qp.setBrush(Qt.BrushStyle.NoBrush)
        qp.drawPath(path)
        if on:
            ring = QColor(theme.color('accent'))
            ring.setAlphaF(0.3)
            qp.setPen(QPen(ring, 3))
            qp.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 16, 16)
        if row.band and r.width() > 140:
            qp.setFont(small)
            qp.setPen(theme.color('label'))
            qp.drawText(r, Qt.AlignmentFlag.AlignCenter, row.title)
        else:
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(c if row.enabled else theme.color('gray-3'))
            qp.drawRoundedRect(QRectF(r.center().x() - 4, r.center().y() - 4, 8, 8), 2, 2)

    def _chip(self, qp, x, y, text, colour, font, faded=False, table=False):
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + (26 if not table else 24)
        r = QRectF(x, y - 10, w, 20)
        qp.save()
        if faded:
            qp.setOpacity(0.45)
        path = QPainterPath()
        path.addRoundedRect(r, 6 if table else 10, 6 if table else 10)
        bg = QColor(colour)
        bg.setAlphaF(0.14 if not table else 0.10)
        qp.fillPath(path, theme.color('region-box'))
        qp.fillPath(path, bg)
        edge = QColor(colour)
        edge.setAlphaF(0.4 if not table else 0.25)
        qp.setPen(QPen(edge, 1))
        qp.setBrush(Qt.BrushStyle.NoBrush)
        qp.drawPath(path)
        qp.setPen(Qt.PenStyle.NoPen)
        if table:
            qp.setPen(QPen(theme.color('label-secondary'), 1.3))
            qp.setBrush(Qt.BrushStyle.NoBrush)
            qp.drawRoundedRect(QRectF(x + 7, y - 4, 9, 8), 1.5, 1.5)
            qp.drawLine(QPointF(x + 7, y - 1.5), QPointF(x + 16, y - 1.5))
        else:
            qp.setBrush(colour)
            qp.drawEllipse(QRectF(x + 7, y - 4, 8, 8))
        qp.setFont(font)
        qp.setPen(theme.color('label'))
        qp.drawText(QRectF(x + (20 if not table else 20), y - 10, w - 22, 20),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        qp.restore()

    # ---- mouse ----
    def mousePressEvent(self, ev):
        p = self._pt(ev.position())
        if ev.button() == Qt.MouseButton.RightButton:
            self.menuAsked.emit(self.row_at(p), ev.globalPosition().toPoint())
            return
        lane = self.lane_at(p)
        if lane is not None and self.flow.lanes[lane].kind == 'roi':
            ln = self.flow.lanes[lane]
            self.focus_lane = None if self.focus_lane == lane else lane
            self.update()
            if self.focus_lane is not None:
                self.laneClicked.emit(ln.name_at(self.row_at(p) + 1) if self.row_at(p) >= 0 else ln.last_name)
            return
        if self.focus_lane is not None:
            self.focus_lane = None
            self.update()
        i = self.row_at(p)
        if i >= 0:
            self.stageClicked.emit(i)

    def mouseMoveEvent(self, ev):
        p = self._pt(ev.position())
        lane = self.lane_at(p)
        if lane is not None and self.flow.lanes[lane].kind == 'roi':
            ln = self.flow.lanes[lane]
            names = ' → '.join(n for _r, n in ln.names)
            QToolTip.showText(ev.globalPosition().toPoint(), f'{names}\n' + i18n.tr('누르면 이 ROI만 강조합니다.'), self)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def keyPressEvent(self, ev):
        if self.flow and ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) \
                and not ev.modifiers() & Qt.KeyboardModifier.AltModifier:
            d = -1 if ev.key() == Qt.Key.Key_Up else 1
            i = max(0, min(len(self.flow.rows) - 1, self.sel + d))
            self.stageClicked.emit(i)
            return
        super().keyPressEvent(ev)

    # ---- drag and drop from the palette ----
    def _drop_at(self, pos):
        p = self._pt(pos)
        n = len(self.flow.rows) if self.flow else 0
        at = int(round((p.y() - self.TOP) / self.RH)) if p.y() > self.TOP else 0
        at = max(0, min(n, at))
        lane = self.lane_at(p)
        if lane is not None and self.flow.lanes[lane].kind != 'roi':
            lane = None
        return at, lane

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasFormat(MIME):
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev):
        if not ev.mimeData().hasFormat(MIME):
            return
        self._drop = self._drop_at(ev.position())
        self.focus_lane = self._drop[1]
        self.update()
        ev.acceptProposedAction()

    def dragLeaveEvent(self, _ev):
        self._drop = None
        self.focus_lane = None
        self.update()

    def dropEvent(self, ev):
        if not ev.mimeData().hasFormat(MIME):
            return
        d = json.loads(bytes(ev.mimeData().data(MIME)).decode())
        at, lane = self._drop_at(ev.position())
        self._drop = None
        self.focus_lane = None
        name = self.flow.lanes[lane].name_at(at) if lane is not None else ''
        ev.acceptProposedAction()
        self.update()
        self.dropped.emit(d['kind'], d.get('extra') or {}, at, name)


class StagePalette(QListWidget):
    """Sidebar: every stage kind under its group, dragged onto the flow
    (double-click or Return = add after the selected stage)."""

    picked = Signal(str, dict)

    def __init__(self, add_menu, groups):
        super().__init__()
        self.setObjectName('hig_sidebar_list')
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.itemDoubleClicked.connect(self._activate)
        for g, entries in add_menu:
            h = QListWidgetItem(groups[g])
            h.setFlags(Qt.ItemFlag.ItemIsEnabled)
            f = h.font()
            f.setBold(True)
            h.setFont(f)
            h.setData(Qt.ItemDataRole.UserRole + 1, g)
            h.setIcon(_square_icon(GROUP_COLORS.get(g, 'gray')))
            self.addItem(h)
            for title, k, extra in entries:
                it = QListWidgetItem('   ' + title)
                it.setData(Qt.ItemDataRole.UserRole, json.dumps({'kind': k, 'extra': extra}))
                it.setToolTip(i18n.tr(P.STAGES[k]['desc']) + '\n' + i18n.tr('흐름으로 끌어 놓거나 두 번 누르면 추가됩니다.'))
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled)
                self.addItem(it)

    def filter(self, text):
        text = text.strip().lower()
        head = None
        shown = 0
        for r in range(self.count()):
            it = self.item(r)
            if it.data(Qt.ItemDataRole.UserRole) is None:
                if head is not None:
                    head.setHidden(shown == 0)
                head, shown = it, 0
                continue
            vis = not text or text in it.text().lower() or text in (head.text().lower() if head else '')
            it.setHidden(not vis)
            shown += vis
        if head is not None:
            head.setHidden(shown == 0)

    def mimeData(self, items):
        md = QMimeData()
        if items and items[0].data(Qt.ItemDataRole.UserRole):
            md.setData(MIME, items[0].data(Qt.ItemDataRole.UserRole).encode())
        return md

    def mimeTypes(self):
        return [MIME]

    def _activate(self, it):
        d = it.data(Qt.ItemDataRole.UserRole)
        if d:
            d = json.loads(d)
            self.picked.emit(d['kind'], d.get('extra') or {})

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem() is not None:
            self._activate(self.currentItem())
            return
        super().keyPressEvent(ev)


def _square_icon(token):
    from PySide6.QtGui import QIcon, QPixmap
    pm = QPixmap(16, 16)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing)
    qp.setPen(Qt.PenStyle.NoPen)
    qp.setBrush(theme.color(token))
    qp.drawRoundedRect(QRectF(0, 2, 6, 6), 1.5, 1.5)
    qp.end()
    return QIcon(pm)


class LaneChip(QWidget):
    """An ROI name with its lane colour (the flow's name chip, for the inspector)."""

    def __init__(self, name, token, parent=None):
        super().__init__(parent)
        self.name, self.token = name, token
        fm = QFontMetrics(self.font())
        self.setFixedSize(fm.horizontalAdvance(name) + 30, max(22, fm.height() + 6))
        self.setToolTip(name)

    def paintEvent(self, _ev):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.color(self.token)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = QColor(c)
        bg.setAlphaF(0.14)
        edge = QColor(c)
        edge.setAlphaF(0.4)
        qp.setPen(QPen(edge, 1))
        qp.setBrush(bg)
        qp.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        qp.setPen(Qt.PenStyle.NoPen)
        qp.setBrush(c)
        cy = r.center().y()
        qp.drawEllipse(QRectF(9, cy - 4, 8, 8))
        qp.setPen(theme.color('label'))
        qp.drawText(QRectF(22, 0, self.width() - 24, self.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.name)
        qp.end()
