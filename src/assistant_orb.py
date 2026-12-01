"""Native control for the assistant's refracting voice surface."""
from math import exp, tau

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton


class SpeakingOrb(QAbstractButton):
    SIZE = 132
    WAVE_SIZE = 264
    WAVE_MS = 880
    optics_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty('plainMaterial', True)
        self.level = self.target = self.phase = 0.0
        self.reveal = 1.0
        self.active = self.backdrop = False
        self.opening_hint = False
        self.glyph = 'mic'
        self.clock = QElapsedTimer()
        self.wave_clock = QElapsedTimer()
        self.wave = -1.0
        self.timer = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.step)

    def set_level(self, level):
        self.target = max(0.0, min(1.0, level)) if self.active else 0.0
        self.wake_animation()

    def set_reveal(self, progress):
        self.reveal = progress
        self.update()
        self.optics_changed.emit()

    def set_action(self, glyph, action):
        self.glyph = glyph
        self.setAccessibleName(action)
        self.setToolTip(action)
        self.update()

    def set_active(self, active):
        self.active = active
        if not active:
            self.target = self.level = 0.0
            self.optics_changed.emit()
        self.wake_animation()

    def wake_animation(self):
        should_move = self.wave >= 0.0 or max(self.target, self.level) >= .008
        if should_move and self.backdrop and self.isVisible() and not self.timer.isActive():
            self.clock.start()
            self.timer.start()

    def set_backdrop(self, available):
        self.backdrop = available
        if not available:
            self.timer.stop()
            self.wave_clock.invalidate()
            self.wave = -1.0
            self.level = 0.0
        self.wake_animation()
        self.update()

    def set_opening_hint(self, visible):
        self.opening_hint = visible
        self.update()

    def launch_wave(self):
        if not self.backdrop or not self.isVisible():
            return
        self.wave_clock.start()
        self.wave = 0.0
        self.wake_animation()
        self.optics_changed.emit()

    def step(self):
        seconds = min(.09, self.clock.nsecsElapsed() / 1e9)
        self.clock.restart()
        damping = .047 if self.target > self.level else .095
        self.level += (self.target - self.level) * (1.0 - exp(-seconds / damping))
        if self.level >= .008:
            self.phase = (self.phase + seconds * (1.6 + self.level * 4.0)) % (5 * tau)
        if self.wave_clock.isValid():
            elapsed = self.wave_clock.elapsed() / self.WAVE_MS
            self.wave = elapsed if elapsed < 1.0 else -1.0
            if self.wave < 0:
                self.wave_clock.invalidate()
        if self.wave < 0 and max(self.level, self.target) < .008:
            self.timer.stop()
            self.level = 0.0
        self.optics_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self.wake_animation()

    def hideEvent(self, event):
        self.timer.stop()
        self.wave_clock.invalidate()
        self.wave = -1.0
        self.target = self.level = 0.0
        super().hideEvent(event)

    def optical_motion(self):
        return QPointF(self.level, 0.0), self.phase

    def hitButton(self, point):
        relative = QPointF(point) - QRectF(self.rect()).center()
        return relative.x() ** 2 + relative.y() ** 2 <= (self.SIZE * .37) ** 2

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        scale = .68 + .32 * self.reveal
        painter.scale(scale, scale)
        rim = QRectF(-41, -41, 82, 82)
        if not self.backdrop and not self.opening_hint:
            painter.setBrush(QColor(48, 48, 50, 222))
            painter.setPen(QPen(QColor(255, 255, 255, 115), 1.0))
            painter.drawEllipse(rim)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 215), 1.3, Qt.PenStyle.DotLine))
            painter.drawEllipse(rim.adjusted(-3, -3, 3, 3))
        if self.isDown():
            painter.scale(.88, .88)
        for ink, width in ((QColor(12, 12, 13, 210), 4.1), (QColor(255, 255, 255, 247), 2.3)):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            if self.glyph == 'send':
                painter.drawLine(QPointF(0, 7), QPointF(0, -7))
                painter.drawLine(QPointF(-5.5, -1.5), QPointF(0, -7))
                painter.drawLine(QPointF(0, -7), QPointF(5.5, -1.5))
            elif self.glyph == 'stop':
                painter.drawRoundedRect(QRectF(-5, -5, 10, 10), 2, 2)
            elif self.glyph == 'edit':
                painter.drawLine(QPointF(-5, 5), QPointF(5, -5))
                painter.drawLine(QPointF(-5, 5), QPointF(-5, 1))
            elif self.glyph == 'setup':
                painter.drawLine(QPointF(-6, -4), QPointF(6, -4))
                painter.drawLine(QPointF(-6, 4), QPointF(6, 4))
                painter.drawLine(QPointF(-2, -6.5), QPointF(-2, -1.5))
                painter.drawLine(QPointF(2, 1.5), QPointF(2, 6.5))
            else:
                painter.drawRoundedRect(QRectF(-3.0, -8, 6.0, 12.0), 3, 3)
                painter.drawArc(QRectF(-6, -4, 12, 12), 180 * 16, 180 * 16)
                painter.drawLine(QPointF(0, 8), QPointF(0, 10))
