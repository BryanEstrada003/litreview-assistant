"""Drawing helpers for the UML diagrams. They warn when a text does not fit its box."""

import math
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)

SCALE = 2
APP = QGuiApplication.instance() or QGuiApplication(sys.argv)
# One pair (fill, border) per kind of element, the same in every diagram
COLORS = {
    "usuario": ("#E3F0FF", "#2F6DB5"),
    "programa": ("#E6F4EA", "#2E7D32"),
    "modelo": ("#FFF0DC", "#D9730D"),
    "internet": ("#F3E8F9", "#7B1FA2"),
    "archivo": ("#FFF9D6", "#9A7D0A"),
    "neutro": ("#F4F5F7", "#5F6B7A"),
}
LEGEND = (("usuario", "Usuario"), ("programa", "Programa"), ("modelo", "Modelo local (Ollama)"),
          ("internet", "Internet"), ("archivo", "Archivos"))
INK = "#1F2933"
PROBLEMS: list[str] = []


def font(size: float, bold: bool = False, italic: bool = False) -> QFont:
    """Return the common typeface in pixels."""
    result = QFont("DejaVu Sans")
    result.setPixelSize(round(size))
    result.setBold(bold)
    result.setItalic(italic)
    return result


def height_of(text: str, width: float, size: float, bold: bool = False) -> float:
    """Measure a wrapped text."""
    flags = int(Qt.TextFlag.TextWordWrap)
    return QFontMetricsF(font(size, bold)).boundingRect(QRectF(0, 0, width, 9999), flags, text).height()


class Canvas:
    """White page with a title, where every element is placed by its coordinates."""

    def __init__(self, width: int, height: int, title: str, subtitle: str = ""):
        """Open the page and write its title."""
        self.image = QImage(width * SCALE, height * SCALE, QImage.Format.Format_RGB32)
        self.image.fill(Qt.GlobalColor.white)
        self.width, self.height, self.title = width, height, title
        self.p = QPainter(self.image)
        self.p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.p.scale(SCALE, SCALE)
        self.text(30, 16, width - 60, 34, title, 24, bold=True, align="left")
        if subtitle:
            self.text(30, 50, width - 60, 22, subtitle, 14, align="left", color="#5F6B7A")

    def save(self, path: Path):
        """Write the PNG."""
        self.p.end()
        self.image.setDotsPerMeterX(round(96 * SCALE / 0.0254))
        self.image.setDotsPerMeterY(round(96 * SCALE / 0.0254))
        if not self.image.save(str(path)):
            PROBLEMS.append(f"{path.name}: no se pudo guardar")
        print(path.name, self.image.width(), "x", self.image.height())

    def text(self, x, y, w, h, text, size=14, bold=False, align="center", color=INK, italic=False,
             top=False):
        """Write inside a rectangle and note it if the text does not fit."""
        flags = Qt.TextFlag.TextWordWrap | (
            Qt.AlignmentFlag.AlignTop if top else Qt.AlignmentFlag.AlignVCenter
        ) | {"center": Qt.AlignmentFlag.AlignHCenter, "left": Qt.AlignmentFlag.AlignLeft}[align]
        box = QRectF(x, y, w, h)
        self.p.setFont(font(size, bold, italic))
        self.p.setPen(QColor(color))
        used = self.p.boundingRect(box, int(flags), text)
        if used.height() > h + 1 or used.width() > w + 1:
            PROBLEMS.append(f"{self.title}: no cabe «{text[:50]}»")
        self.p.drawText(box, int(flags), text)

    def pen(self, color, width=1.6, dashed=False):
        """Set the line style."""
        pen = QPen(QColor(color), width)
        if dashed:
            pen.setDashPattern([5, 4])
        self.p.setPen(pen)

    def box(self, x, y, w, h, text="", kind="programa", size=14, bold=False, round_=8, note=""):
        """Draw a rounded box, with an optional smaller second text."""
        fill, edge = COLORS[kind]
        self.pen(edge)
        self.p.setBrush(QColor(fill))
        self.p.drawRoundedRect(QRectF(x, y, w, h), round_, round_)
        if note:
            first = height_of(text, w - 16, size, True)
            second = height_of(note, w - 16, size - 2)
            start = y + max(3, (h - first - second - 3) / 2)
            self.text(x + 8, start, w - 16, first, text, size, True)
            self.text(x + 8, start + first + 3, w - 16, min(second, y + h - start - first - 3), note, size - 2)
        elif text:
            self.text(x + 8, y + 3, w - 16, h - 6, text, size, bold)

    def dot(self, x, y, final=False):
        """Draw the start mark, or the end mark with its ring."""
        self.pen(INK, 2)
        if final:
            self.p.setBrush(Qt.BrushStyle.NoBrush)
            self.p.drawEllipse(QPointF(x, y), 14, 14)
        self.p.setBrush(QColor(INK))
        radius = 7 if final else 10
        self.p.drawEllipse(QPointF(x, y), radius, radius)

    def frame(self, x, y, w, h, title, kind="neutro", dashed=False, fill="#FFFFFF", size=14):
        """Draw a container with its title in the upper left corner."""
        self.pen(COLORS[kind][1], 1.4, dashed)
        self.p.setBrush(QColor(fill))
        self.p.drawRoundedRect(QRectF(x, y, w, h), 10, 10)
        self.text(x + 14, y + 6, w - 28, 24, title, size, True, "left", COLORS[kind][1])

    def oval(self, x, y, w, h, text, kind="programa", size=14):
        """Draw a use case centred on x, y."""
        fill, edge = COLORS[kind]
        self.pen(edge)
        self.p.setBrush(QColor(fill))
        self.p.drawEllipse(QRectF(x - w / 2, y - h / 2, w, h))
        self.text(x - w * 0.39, y - h * 0.4, w * 0.78, h * 0.8, text, size)

    def diamond(self, x, y, w, h, text, size=13):
        """Draw a decision centred on x, y."""
        self.pen(COLORS["neutro"][1])
        self.p.setBrush(QColor("#FFFFFF"))
        self.p.drawPolygon(QPolygonF([QPointF(x, y - h / 2), QPointF(x + w / 2, y),
                                      QPointF(x, y + h / 2), QPointF(x - w / 2, y)]))
        self.text(x - w * 0.31, y - h * 0.29, w * 0.62, h * 0.58, text, size)

    def actor(self, x, y, name, kind="usuario", width=150):
        """Draw a stick figure whose chest is at x, y."""
        self.pen(COLORS[kind][1], 2.4)
        self.p.setBrush(QColor(COLORS[kind][0]))
        self.p.drawEllipse(QPointF(x, y - 30), 12, 12)
        for a, b, c, d in ((0, -18, 0, 16), (-20, -6, 20, -6), (0, 16, -16, 40), (0, 16, 16, 40)):
            self.p.drawLine(QPointF(x + a, y + b), QPointF(x + c, y + d))
        self.text(x - width / 2, y + 44, width, 40, name, 14, True, top=True)

    def line(self, points, color=INK, dashed=False, head="", label="", at=None, size=12, width=1.6,
             label_width=130):
        """Draw a line through the points; head is '', 'open' or 'full'."""
        points = [QPointF(*p) for p in points]
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        self.pen(color, width, dashed)
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.p.drawPath(path)
        if head:
            end, before = points[-1], points[-2]
            angle = math.atan2(end.y() - before.y(), end.x() - before.x())
            wings = [QPointF(end.x() - 11 * math.cos(angle + s), end.y() - 11 * math.sin(angle + s))
                     for s in (0.42, -0.42)]
            self.pen(color, width)
            if head == "full":
                self.p.setBrush(QColor(color))
                self.p.drawPolygon(QPolygonF([end, *wings]))
            else:
                self.p.drawPolyline(QPolygonF([wings[0], end, wings[1]]))
        if label:
            middle = at or ((points[0].x() + points[-1].x()) / 2, (points[0].y() + points[-1].y()) / 2)
            bounds = QFontMetricsF(font(size)).boundingRect(
                QRectF(0, 0, label_width, 99), int(Qt.TextFlag.TextWordWrap), label)
            w, h = bounds.width() + 8, bounds.height() + 2
            self.p.fillRect(QRectF(middle[0] - w / 2, middle[1] - h / 2, w, h), QColor("white"))
            self.text(middle[0] - w / 2, middle[1] - h / 2, w, h, label, size, color=color)

    def legend(self, x, y, kinds=None):
        """Explain the colours."""
        for kind, label in LEGEND:
            if kinds and kind not in kinds:
                continue
            fill, edge = COLORS[kind]
            self.pen(edge)
            self.p.setBrush(QColor(fill))
            self.p.drawRoundedRect(QRectF(x, y, 18, 14), 3, 3)
            width = QFontMetricsF(font(12)).horizontalAdvance(label) + 6
            self.text(x + 24, y - 3, width, 20, label, 12, align="left")
            x += width + 46


class Sequence:
    """Sequence diagram: the steps are listed first, so the page gets the height it needs."""

    TOP, GAP = 92, 12

    def __init__(self, title, subtitle, people, spacing=205):
        """Each participant is (key, name, detail, colour kind)."""
        self.title, self.subtitle, self.people, self.spacing = title, subtitle, people, spacing
        self.x = {key: 110 + i * spacing for i, (key, *_) in enumerate(people)}
        self.steps: list[tuple] = []

    def send(self, origin, target, text, back=False):
        """Add a message; back=True draws an answer."""
        self.steps.append(("msg", origin, target, text, back))

    def open(self, kind, condition, first, last):
        """Open a frame (opt, loop, alt, ref) between two participants."""
        self.steps.append(("open", kind, condition, first, last))

    def close(self):
        """Close the last frame."""
        self.steps.append(("close",))

    def _height(self, step) -> float:
        if step[0] == "open":
            return 40
        if step[0] == "close":
            return 28
        _, origin, target, text, _ = step
        width = self.spacing - 24 if origin == target else abs(self.x[target] - self.x[origin]) - 16
        return height_of(text, width, 13) + (18 if origin != target else 22) + self.GAP

    def draw(self, path: Path):
        """Draw everything."""
        start = self.TOP + 78
        total = start + sum(map(self._height, self.steps)) + 70
        width = 110 * 2 + self.spacing * (len(self.people) - 1) + 30
        c = Canvas(width, math.ceil(total), self.title, self.subtitle)
        bottom = total - 52
        for key, name, detail, kind in self.people:
            x = self.x[key]
            c.line([(x, self.TOP + 58), (x, bottom)], "#9AA5B1", dashed=True, width=1.2)
            c.box(x - 88, self.TOP, 176, 58, name, kind, 14, True, note=detail)
        # Frames go first, under the messages
        y, stack, frames = start, [], []
        for step in self.steps:
            if step[0] == "open":
                stack.append((y, step))
            y += self._height(step)
            if step[0] == "close":
                top, opened = stack.pop()
                frames.append((top, y - 16, opened, len(stack)))
        for top, end, (_, kind, condition, first, last), depth in frames:
            left = self.x[first] - 96 + depth * 8
            right = self.x[last] + 96 - depth * 8
            edge = "#2E7D32" if kind == "ref" else "#5F6B7A"
            c.pen(edge, 1.3)
            c.p.setBrush(QColor("#F3FAF5" if kind == "ref" else "#FAFBFC"))
            c.p.setOpacity(0.75)
            c.p.drawRect(QRectF(left, top + 2, right - left, end - top))
            c.p.setOpacity(1)
            c.p.setBrush(QColor(edge))
            c.p.drawRect(QRectF(left, top + 2, 46, 20))
            c.text(left, top + 2, 46, 20, kind, 12, True, color="#FFFFFF")
            c.text(left + 54, top + 2, right - left - 60, 20, condition, 13, True, "left", edge)
        y = start
        for step in self.steps:
            size = self._height(step)
            if step[0] == "msg":
                _, origin, target, text, back = step
                a, b = self.x[origin], self.x[target]
                if origin == target:
                    tall = height_of(text, self.spacing - 24, 13)
                    middle = y + tall / 2
                    c.line([(a, middle - 8), (a + 16, middle - 8), (a + 16, middle + 10), (a, middle + 10)],
                           head="full")
                    c.text(a + 22, y, self.spacing - 24, tall + 2, text, 13, align="left")
                else:
                    tall = height_of(text, abs(b - a) - 16, 13)
                    c.text(min(a, b) + 8, y, abs(b - a) - 16, tall + 1, text, 13)
                    c.line([(a, y + tall + 7), (b, y + tall + 7)], "#5F6B7A" if back else INK, back,
                           "open" if back else "full")
            y += size
        c.legend(30, total - 32)
        c.save(path)
