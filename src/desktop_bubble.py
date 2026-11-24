"""Small click-through particle layer and lifecycle of the desktop effects."""
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget


class DesktopParticles(QWidget):
    SIZE = 184
    RADIUS = 77
    GRID = 23

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.pointer = QPoint(-10000, -10000)
        self.rest = 0
        self.glow = QRadialGradient(QPointF(), 5.0)
        self.glow.setColorAt(0, QColor(164, 217, 242, 145))
        self.glow.setColorAt(.45, QColor(164, 217, 242, 70))
        self.glow.setColorAt(1, QColor(164, 217, 242, 0))
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update_pointer)

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start(9)
        self.update_pointer()

    def update_pointer(self):
        position = QCursor.pos()
        if position == self.pointer:
            self.rest += 1
            if self.rest >= 8 and self.timer.interval() < 24:
                self.timer.setInterval(24)
            return
        display = QApplication.screenAt(position)
        refresh = display.refreshRate() if display else 60
        interval = max(7, round(1000 / max(30, min(144, refresh))))
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        self.rest = 0
        self.pointer = position
        self.move(position - QPoint(self.SIZE // 2, self.SIZE // 2))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        half = self.SIZE // 2
        px, py = self.pointer.x(), self.pointer.y()
        grid, radius = self.GRID, self.RADIUS
        for y in range((py-radius)//grid*grid, py+radius+1, grid):
            dy = y - py
            for x in range((px-radius)//grid*grid, px+radius+1, grid):
                dx = x - px
                square = dx*dx + dy*dy
                if square >= radius*radius:
                    continue
                distance = square ** .5
                depth = 1 - distance / radius
                push = 1 + depth * depth * 23 / max(distance, 1)
                painter.setOpacity(.18 + depth * .78)
                painter.save()
                painter.translate(half + dx * push, half + dy * push)
                painter.setBrush(self.glow)
                painter.drawEllipse(QPointF(), 5, 5)
                painter.setBrush(QColor('#213e55'))
                painter.drawEllipse(QPointF(), 2.5, 2.5)
                painter.setBrush(QColor('#f0fbff'))
                painter.drawEllipse(QPointF(), 1.65, 1.65)
                painter.restore()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.timer.stop()
        super().closeEvent(event)


def stop_desktop_effects():
    app = QApplication.instance()
    lens = getattr(app, '_ciceron_overlay', None)
    if lens is not None:
        lens.close()
    app._ciceron_overlay = None
    for window in getattr(app, '_ciceron_particles', []):
        window.close()
    app._ciceron_particles = []
