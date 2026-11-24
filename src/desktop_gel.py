"""A refractive blob that yields at the visible boundaries of desktop windows."""
import ctypes as C
from math import exp
from os import getpid
from time import perf_counter

from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from gpu_lens import DesktopBubble
from windows_glass import (MonitorWorkArea, W, get_cursor_pos, get_monitor_info, is_external_window, monitor_at,
                           root_window, window_at, window_below, window_thread)


def visible_window(point, own_pid):
    hit = window_at(point)
    root = root_window(hit, 2) if hit else None  # GA_ROOT
    if is_external_window(root):
        return root
    pid = W.DWORD()
    if root and window_thread(root, C.byref(pid)) and pid.value == own_pid:
        below = window_below(root, point)
        if below:
            return root_window(below, 2)
    return None


def window_pressure(point, reach, window_at_point):
    """Find the closest transition between two visible windows or the desktop."""
    monitor = monitor_at(point, 0)
    bounds = MonitorWorkArea(size=C.sizeof(MonitorWorkArea))
    if not monitor or not get_monitor_info(monitor, C.byref(bounds)):
        return QPointF()
    current = window_at_point(point)
    rect = bounds.monitor
    nearest = reach
    pressure = QPointF()
    directions = ((1, 0, rect.right - 1 - point.x), (-1, 0, point.x - rect.left),
                  (0, 1, rect.bottom - 1 - point.y), (0, -1, point.y - rect.top))
    for x, y, available in directions:
        far = min(nearest, available)
        end = W.POINT(point.x + x * far, point.y + y * far)
        if far <= 0 or window_at_point(end) == current:
            continue
        near = 0
        while far - near > 2:
            middle = (near + far) // 2
            probe = W.POINT(point.x + x * middle, point.y + y * middle)
            if window_at_point(probe) == current:
                near = middle
            else:
                far = middle
        nearest = far
        pressure = QPointF(x, y) * (1.0 - nearest / reach)
    return pressure


class DesktopGel(DesktopBubble):
    RADIUS = 44

    def __init__(self, dock_provider=None):
        super().__init__(dock_provider)
        self.setWindowTitle('Gelatina de Cicerón')
        self.setFixedSize(128, 128)
        self.lens_shape = (.70, .66, 1.0)
        self.own_pid = getpid()
        self.pointer_screen = self.center = None
        self.contact = QPointF()
        self.deformation = QPointF()
        self.velocity = QPointF()
        self.last_step = self.last_probe = 0.0

    def follow_cursor(self, pointer=None):
        if pointer is None:
            pointer = QCursor.pos()
        screen = QApplication.screenAt(pointer)
        now = perf_counter()
        if screen != self.pointer_screen or self.center is None:
            self.pointer_screen = screen
            self.center = QPointF(pointer)
            self.velocity = QPointF()
            self.contact = QPointF()
            self.deformation = QPointF()
            self.last_probe = 0.0
        if screen is not None and now - self.last_probe >= .035:
            self.last_probe = now
            point = W.POINT()
            reach = round(self.RADIUS * screen.devicePixelRatio())
            if get_cursor_pos(C.byref(point)):
                self.contact = window_pressure(point, reach, self.hit_window)

        dt = min(.034, now - self.last_step)
        self.last_step = now
        # Two small integration steps keep the damped spring stable on slow frames.
        step = dt * .5
        for _ in range(2):
            acceleration = (self.contact - self.deformation) * 760 - self.velocity * 31
            self.velocity += acceleration * step
            self.deformation += self.velocity * step

        offset = self.deformation * 25
        target = QPointF(pointer) - offset
        delta = target - self.center
        distance = delta.manhattanLength()
        # Retain a little inertia while catching up immediately on long cursor jumps.
        self.center = target - delta * min(exp(-dt * 52), 20 / max(1, distance))
        position = self.center.toPoint() - QPoint(self.width() // 2, self.height() // 2)
        if position != self.pos():
            self.move(position)
        x = min(1.0, abs(self.deformation.x()))
        y = min(1.0, abs(self.deformation.y()))
        shape = (round(.70 - .37 * x + .24 * y, 3), round(.66 - .35 * y + .24 * x, 3), 1.0)
        if shape != self.lens_shape:
            self.lens_shape = shape
            self.update()

    def hit_window(self, point):
        return visible_window(point, self.own_pid)
