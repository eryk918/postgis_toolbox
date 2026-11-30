# -*- coding: utf-8 -*-
from typing import List, Tuple

from qgis.PyQt.QtCore import QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontMetricsF, QPainter, \
    QPalette, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QSizePolicy, QWidget

PREFIXES = ('', 'k', 'M', 'G', 'T')
MARGIN = 8
SWATCH = 8
GRID_LINES = 3


def compact_number(value: float, unit: str = '') -> str:
    step = 1024.0 if unit.startswith('B') else 1000.0
    position = 0
    while abs(value) >= step and position < len(PREFIXES) - 1:
        value /= step
        position += 1
    if position == 0 and value == int(value):
        number = str(int(value))
    elif abs(value) < 10:
        number = f'{value:.1f}'
    else:
        number = f'{value:.0f}'
    space = ' ' if unit.startswith('B') else ''
    return f'{number}{space}{PREFIXES[position]}{unit}'


def nice_maximum(value: float) -> float:
    if value <= 0:
        return 1.0
    magnitude = 1.0
    while magnitude * 10 <= value:
        magnitude *= 10
    while magnitude > value:
        magnitude /= 10
    for factor in (1, 2, 5, 10):
        if factor * magnitude >= value:
            return factor * magnitude
    return value


class ActivityChart(QWidget):
    def __init__(self, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.title = ''
        self.unit = ''
        self.placeholder = ''
        self.series = []
        self.samples = []
        self.capacity = 2
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(300, 170)

    def minimumSizeHint(self) -> QSize:
        return QSize(180, 120)

    def setup(self, title: str, series: List[Tuple[str, str]],
              unit: str = '', placeholder: str = '') -> None:
        self.title = title
        self.series = series
        self.unit = unit
        self.placeholder = placeholder
        self.update()

    def set_samples(self, samples: List[List[float]], capacity: int) -> None:
        self.samples = samples
        self.capacity = max(2, capacity)
        self.update()

    def legend_items(self) -> List[Tuple[str, str]]:
        last = self.samples[-1] if self.samples else None
        items = []
        for position, (name, color) in enumerate(self.series):
            text = name if last is None else '{0} {1}'.format(
                name, compact_number(last[position], self.unit))
            items.append((text, color))
        return items

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        text_color = self.palette().color(QPalette.ColorRole.WindowText)
        muted = QColor(text_color)
        muted.setAlpha(150)
        top = self.draw_title(painter, text_color)
        top = self.draw_legend(painter, muted, top)
        plot = QRectF(MARGIN, top + 4, self.width() - 2 * MARGIN,
                      self.height() - top - 4 - MARGIN)
        if plot.height() < 10 or plot.width() < 10:
            return
        self.draw_grid(painter, plot, text_color)
        if len(self.samples) < 2:
            painter.setPen(muted)
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter,
                             self.placeholder)
            return
        self.draw_lines(painter, plot, muted)

    def draw_title(self, painter: QPainter, color: QColor) -> float:
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color)
        metrics = QFontMetricsF(font)
        painter.drawText(QPointF(MARGIN, MARGIN + metrics.ascent()),
                         self.title)
        painter.setFont(self.font())
        return MARGIN + metrics.height()

    def draw_legend(self, painter: QPainter, color: QColor,
                    top: float) -> float:
        metrics = QFontMetricsF(self.font())
        x = MARGIN
        y = top + 2
        for text, series_color in self.legend_items():
            width = SWATCH + 4 + metrics.horizontalAdvance(text) + 12
            if x > MARGIN and x + width > self.width() - MARGIN + 12:
                x = MARGIN
                y += metrics.height()
            painter.fillRect(QRectF(
                x, y + (metrics.height() - SWATCH) / 2, SWATCH, SWATCH),
                QColor(series_color))
            painter.setPen(color)
            painter.drawText(
                QPointF(x + SWATCH + 4, y + metrics.ascent()), text)
            x += width
        return y + metrics.height()

    def draw_grid(self, painter: QPainter, plot: QRectF,
                  color: QColor) -> None:
        grid = QColor(color)
        grid.setAlpha(40)
        painter.setPen(QPen(grid, 1))
        for line in range(GRID_LINES + 1):
            y = plot.top() + plot.height() * line / GRID_LINES
            painter.drawLine(QPointF(plot.left(), y),
                             QPointF(plot.right(), y))

    def draw_lines(self, painter: QPainter, plot: QRectF,
                   muted: QColor) -> None:
        maximum = nice_maximum(max(max(sample) for sample in self.samples))
        step = plot.width() / (self.capacity - 1)
        start = plot.right() - step * (len(self.samples) - 1)
        for position, (_, color) in enumerate(self.series):
            points = QPolygonF()
            for index, sample in enumerate(self.samples):
                share = max(0.0, sample[position]) / maximum
                points.append(QPointF(
                    start + index * step,
                    plot.bottom() - share * plot.height()))
            painter.setPen(QPen(QColor(color), 1.6))
            painter.drawPolyline(points)
        painter.setPen(muted)
        painter.drawText(
            QRectF(plot.left() + 2, plot.top() + 1, plot.width(), 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            compact_number(maximum, self.unit))
