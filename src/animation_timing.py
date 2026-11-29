"""Time short widget animations using the refresh rate of their own display."""
import math
import time

from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtWidgets import QApplication


def screen_for_widget(widget):
    # A transient QWidget's screen() can tie the shared PySide wrapper to its lifetime.
    return QApplication.screenAt(widget.window().frameGeometry().center()) or QApplication.primaryScreen()


def display_period(screen):
    rate = screen.refreshRate() if screen is not None else 60.0
    return 1 / rate if math.isfinite(rate) and rate >= 1 else 1 / 60


def frame_interval(period):
    return max(1, round(period * 1000))


class FramePacer:
    """Carry fractional milliseconds between timer wakeups without catch-up bursts."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.deadline = self.period = None

    def next_interval(self, period, now):
        if self.period != period or now >= self.deadline + period:
            self.deadline, self.period = now, period
        self.deadline += period
        return frame_interval(self.deadline - now)


class DisplayAnimation(QObject):
    """Use Qt interpolation with a timer local to the widget and its screen."""
    finished = Signal()

    def __init__(self, widget, apply_value, duration, easing):
        super().__init__(widget)
        self.widget = widget
        self.apply_value = apply_value
        self.duration = duration
        self.curve = QVariantAnimation(self)
        self.curve.setDuration(duration)
        self.curve.setEasingCurve(easing)
        self.curve.valueChanged.connect(apply_value)
        self.timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer, singleShot=True)
        self.timer.timeout.connect(self.advance)
        self.pacing = FramePacer()
        self.running = False

    @property
    def target(self):
        return self.curve.endValue()

    def start(self, start, target):
        self.stop()
        with QSignalBlocker(self.curve):
            self.curve.setStartValue(start)
            self.curve.setEndValue(target)
            self.curve.setCurrentTime(0)
        now = time.perf_counter()
        self.started = now
        self.pacing.reset()
        self.running = True
        self.schedule(now)
        self.apply_value(start)

    def stop(self):
        self.running = False
        self.timer.stop()

    def schedule(self, now):
        period = display_period(screen_for_widget(self.widget))
        self.timer.start(self.pacing.next_interval(period, now))

    def advance(self):
        now = time.perf_counter()
        elapsed = min(self.duration, round((now - self.started) * 1000))
        if elapsed < self.duration:
            self.schedule(now)
            self.curve.setCurrentTime(elapsed)
        else:
            self.stop()
            self.curve.setCurrentTime(self.duration)
            if not self.running:
                self.finished.emit()
