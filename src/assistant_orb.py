"""Native control for the assistant's refracting voice surface."""
from math import exp, tau

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton


class SpeakingOrb(QAbstractButton):
    SIZE = 132
    WAVE_SIZE = 252
    WAVE_MS = 880
    optics_changed = Signal()

    def __init__(self):
        super().__init__()
        self.resize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty('plainMaterial', True)
        self.level = self.target = self.phase = 0.0
        self.active = self.backdrop = False
        self.compact_controls = False
        self.glyph = 'mic'
        self.clock = QElapsedTimer()
        self.wave_clock = QElapsedTimer()
        self.wait_clock = QElapsedTimer()
        self.wave = -1.0
        self.timer = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.step)

    def set_level(self, level):
        self.target = max(0.0, min(1.0, level)) if self.active else 0.0
        self.wake_animation()

    def set_action(self, glyph, action, *, compact=False):
        if (glyph, action, compact) == (self.glyph, self.accessibleName(), self.compact_controls):
            return
        if glyph == 'wait' and self.glyph != 'wait':
            self.wait_clock.start()
        self.glyph = glyph
        self.compact_controls = compact
        self.setAccessibleName(action)
        self.setToolTip(action)
        self.wake_animation()
        self.update()

    def set_active(self, active):
        self.active = active
        if not active:
            self.target = self.level = 0.0
            self.optics_changed.emit()
        self.wake_animation()

    def wake_animation(self):
        should_move = self.wave >= 0.0 or max(self.target, self.level) >= .008
        if (self.glyph == 'wait' or (should_move and self.backdrop)) and self.isVisible() and not self.timer.isActive():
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

    def launch_wave(self):
        if not self.backdrop or not self.isVisible():
            return
        self.wave_clock.start()
        self.wave = 0.0
        self.wake_animation()
        self.optics_changed.emit()

    def step(self):
        had_optical_motion = self.wave >= 0.0 or max(self.target, self.level) >= .008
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
            self.level = 0.0
            if self.glyph != 'wait':
                self.timer.stop()
        if self.glyph == 'wait':
            self.update()
        if self.backdrop and had_optical_motion:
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
        radius = self.width() * (.44 if self.compact_controls else .37)
        return relative.x() ** 2 + relative.y() ** 2 <= radius ** 2

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        painter.scale(self.width() / self.SIZE, self.height() / self.SIZE)
        rim = QRectF(-41, -41, 82, 82)
        if not self.backdrop:
            if not self.window().glass:
                painter.setBrush(QColor(48, 48, 50, 222))
            painter.setPen(QPen(QColor(255, 255, 255, 115), 1.0))
            painter.drawEllipse(rim)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 215), 1.3, Qt.PenStyle.DotLine))
            painter.drawEllipse(rim.adjusted(-3, -3, 3, 3))
        if self.isDown():
            painter.scale(.88, .88)
        if self.compact_controls:
            painter.scale(2.15, 2.15)
        elif self.glyph == 'send':
            painter.scale(1.7, 1.7)
        chat_send = self.compact_controls and self.glyph == 'send'
        if not self.isEnabled():
            painter.setOpacity(.73 if chat_send else .52)
        foreground = QColor('#b9e2ff') if self.glyph == 'listening' else QColor(255, 255, 255, 247)
        if chat_send:
            foreground.setAlpha(255)
        for ink, width in ((QColor(12, 12, 13, 210), 4.1), (foreground, 2.3)):
            if chat_send:
                width += .55
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            if self.glyph == 'send':
                painter.drawLine(QPointF(0, 7), QPointF(0, -7))
                painter.drawLine(QPointF(-5.5, -1.5), QPointF(0, -7))
                painter.drawLine(QPointF(0, -7), QPointF(5.5, -1.5))
            elif self.glyph == 'stop':
                painter.drawRoundedRect(QRectF(-5, -5, 10, 10), 2, 2)
            elif self.glyph == 'listening':
                for x, height in ((-6.5, 2.5), (-3.25, 4.5), (0, 7), (3.25, 4.5), (6.5, 2.5)):
                    painter.drawLine(QPointF(x, -height), QPointF(x, height))
            elif self.glyph == 'pause':
                for x in (-3.5, 3.5):
                    painter.drawLine(QPointF(x, -6), QPointF(x, 6))
            elif self.glyph == 'play':
                painter.drawLine(QPointF(-4, -6), QPointF(-4, 6))
                painter.drawLine(QPointF(-4, 6), QPointF(6, 0))
                painter.drawLine(QPointF(6, 0), QPointF(-4, -6))
            elif self.glyph == 'wait':
                highlight = (self.wait_clock.elapsed() // 160) % 3
                for index, x in enumerate((-5.5, 0, 5.5)):
                    painter.setPen(QPen(ink, width * (1.3 if index == highlight else 1.0),
                                        Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawPoint(QPointF(x, 0))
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
