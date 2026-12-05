"""Small click-through particle layer and lifecycle of the desktop effects."""
import time

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter
from PySide6.QtWidgets import QApplication, QWidget


class DesktopParticles(QWidget):
    SIZE = 184
    RADIUS = 77
    GRID = 23
    COLORS = tuple(QColor(value) for value in ('#59aadd', '#56bdab', '#9186d6', '#729fe0'))
    COLOR_CYCLE_SECONDS = 20.0
    COLOR_STEP = 1 / 720
    IDLE_COLOR_SECONDS = .125

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.pointer = QPoint(-10000, -10000)
        self.rest = 0
        self.color_started_at = time.monotonic()
        self.last_color_turn = None
        self.last_color_update = 0.0
        self.palette = self.COLORS
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update_pointer)

    def showEvent(self, event):
        super().showEvent(event)
        self.color_started_at = time.monotonic()
        self.last_color_turn = None
        self.palette = self.COLORS
        self.timer.start(9)
        self.update_pointer()

    def update_palette(self, now):
        turn = ((now - self.color_started_at) / self.COLOR_CYCLE_SECONDS) % 1.0
        if self.last_color_turn is not None:
            delta = abs(turn - self.last_color_turn)
            delta = min(delta, 1.0 - delta)
            if delta < self.COLOR_STEP:
                return False
        self.palette = tuple(
            QColor.fromHsvF((color.hsvHueF() + turn) % 1.0,
                            color.hsvSaturationF(), color.valueF(), color.alphaF())
            for color in self.COLORS
        )
        self.last_color_turn = turn
        self.last_color_update = now
        return True

    def update_pointer(self):
        now = time.monotonic()
        position = QCursor.pos()
        saving = QApplication.instance().property('ciceronLowPower')
        if position == self.pointer:
            self.rest += 1
            idle_interval = 55 if saving else 24
            if self.rest >= 8 and self.timer.interval() != idle_interval:
                self.timer.setInterval(idle_interval)
            if not saving and now - self.last_color_update >= self.IDLE_COLOR_SECONDS and self.update_palette(now):
                self.update()
            return
        display = QApplication.screenAt(position)
        refresh = display.refreshRate() if display else 60
        interval = max(7, round(1000 / max(30, min(144, refresh))))
        if saving:
            interval = max(33, interval)
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        self.rest = 0
        self.pointer = position
        self.move(position - QPoint(self.SIZE // 2, self.SIZE // 2))
        self.update_palette(now)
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
                color_index = ((x // grid) ^ (y // grid * 3)) % len(self.COLORS)
                painter.setBrush(self.palette[color_index])
                painter.setOpacity(.94 * min(1.0, depth / .40))
                size = 1.15 + .85 * depth
                painter.drawEllipse(QPointF(half + dx * push, half + dy * push), size, size)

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
