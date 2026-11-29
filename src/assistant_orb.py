"""A fluid voice surface, animated only while a turn is active."""
from math import cos, pi, sin, sqrt

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget


class SpeakingOrb(QWidget):
    SIZE = 224

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.level = self.target = self.phase = 0.0
        self.active = self.backdrop = False
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self.step)

    def set_level(self, level):
        self.target = max(0.0, min(1.0, level))

    def set_active(self, active):
        self.active = active
        if active and self.isVisible() and not self.timer.isActive():
            self.clock.start()
            self.timer.start()
        elif not active:
            self.timer.stop()
            self.target = self.level = 0.0
            self.update()

    def set_backdrop(self, available):
        self.backdrop = available
        self.update()

    def step(self):
        seconds = min(.09, self.clock.restart() / 1000)
        self.phase = (self.phase + seconds * (.86 + self.level * .5)) % (2 * pi * 100)
        response = .48 if self.target > self.level else .22
        self.level += (self.target - self.level) * response
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.set_active(self.active)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def optical_rect(self):
        size = min(self.width(), self.height()) * .78
        center = QRectF(self.rect()).center()
        return QRectF(center.x() - size / 2, center.y() - size / 2, size, size)

    def boundary(self, center, radius):
        path = QPainterPath()
        phase = self.phase
        amplitude = 1.7 + self.level * 2.1
        for index in range(96):
            angle = index * pi / 48
            wave = sin(angle * 3 + phase) + .55 * sin(angle * 5 - phase * 2)
            extent = radius + amplitude * wave
            point = center + QPointF(extent * cos(angle), extent * sin(angle))
            if index == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QRectF(self.rect()).center()
        radius = min(self.width(), self.height()) * (.425 + .026 * self.level)
        phase = self.phase
        silhouette = self.boundary(center, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        body = QRadialGradient(center, radius, center + QPointF(-.21 * radius, -.29 * radius))
        body.setColorAt(0.0, QColor(165, 205, 213, 62 if self.backdrop else 196))
        body.setColorAt(.54, QColor(42, 79, 91, 69 if self.backdrop else 232))
        body.setColorAt(.86, QColor(12, 27, 37, 128 if self.backdrop else 249))
        body.setColorAt(1.0, QColor(145, 204, 207, 165 if self.backdrop else 238))
        painter.fillPath(silhouette, body)
        painter.save()
        painter.setClipPath(silhouette)
        self.paint_field(painter, center, radius)
        painter.restore()
        rim = QLinearGradient(center + QPointF(-radius, -radius), center + QPointF(radius, radius))
        rim.setColorAt(0.0, QColor(241, 254, 252, 229))
        rim.setColorAt(.42, QColor(139, 201, 211, 82))
        rim.setColorAt(.68, QColor(235, 234, 212, 165))
        rim.setColorAt(1.0, QColor(185, 231, 230, 218))
        painter.setPen(QPen(rim, 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(silhouette)
        refraction = QRectF(center.x() - radius * .88, center.y() - radius * .88, radius * 1.76, radius * 1.76)
        painter.setPen(QPen(QColor(229, 255, 250, 186), 1.25 + self.level))
        painter.drawArc(refraction, int((36 + 9 * sin(phase)) * 16), 70 * 16)
        painter.setPen(QPen(QColor(233, 227, 195, 119), 1.0))
        painter.drawArc(refraction, int((212 + 10 * cos(phase)) * 16), 58 * 16)

    def paint_field(self, painter, center, radius):
        phase = self.phase
        strength = .7 + self.level * .3
        for band in range(7):
            path = QPainterPath()
            for index in range(41):
                u = index / 20 - 1
                domain = sqrt(max(0.0, 1.0 - u * u))
                wave = sin(u * 5 + phase + band * .44) * (.17 + self.level * .10)
                wave += cos(u * 8 - phase * 2 + band * .44) * .07
                point = center + QPointF(u * radius * 1.06, radius * domain * (wave + (band - 3) * .1))
                if index:
                    path.lineTo(point)
                else:
                    path.moveTo(point)
            ink = QLinearGradient(center + QPointF(-radius, 0), center + QPointF(radius, 0))
            ink.setColorAt(0, QColor(114, 205, 219, 12))
            ink.setColorAt(.30, QColor(106, 212, 218, int(110 * strength)))
            ink.setColorAt(.63, QColor(240, 245, 229, int(180 * strength)))
            ink.setColorAt(1, QColor(142, 206, 226, 25))
            if band == 3:
                painter.setPen(QPen(QColor(109, 202, 215, 23), 8.5))
                painter.drawPath(path)
            painter.setPen(QPen(ink, .8 + (self.level if band == 3 else 0)))
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        for point in range(39):
            spin = point * 2.39996 + phase
            extent = sqrt((point + .5) / 40) * radius * .86
            x = cos(spin) * extent
            y = sin(spin) * extent * .61 + radius * .13 * sin(phase + point * .47)
            opacity = int(39 + 105 * (sin(spin * 3 + phase) ** 2) * strength)
            painter.setBrush(QColor(201, 249, 243, opacity))
            size = .65 + .48 * (point % 3) / 2 + .40 * self.level
            painter.drawEllipse(center + QPointF(x, y), size, size)
