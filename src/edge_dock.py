"""Right-edge application dock with the desktop lens behind each icon."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import os
import time
import weakref

from OpenGL import GL
from OpenGL.error import GLError
from shiboken6 import isValid as qobject_is_valid
from app_paths import development_mode, source_installation_root
from PySide6.QtCore import (QAbstractNativeEventFilter, QEasingCurve, QEvent, QPoint, QPointF,
                           QRect, QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (
    QColor, QCursor, QIcon, QImage, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRegion, QShortcut, QSurfaceFormat
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QDialog, QMenu, QScrollArea,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from animation_timing import DisplayAnimation, FramePacer, display_period, frame_interval
from gpu_lens import BACKDROP_TONE_SETTLE_SECONDS, compile_lens, make_lens_texture, paint_optic
from lens_capture import DockBackdropCapture, WindowBackdropCapture
from panel_motion import FOLD_CLOSE_MS, FOLD_OPEN_MS, PanelFold
from windows_glass import (GLASS_OPENING_SECONDS, PanelMousePress, align_to_work_area_right, apply_capture_affinity, backdrop_is_light,
                           capture_mode, client_bounds, energy_saver_active, foreground_window, forward_wheel,
                           restore_dock_edge, root_window, window_belongs_to)


def gesture_preview_available():
    return development_mode() or (bool(os.environ.get('CICERON_LIVE_SOURCE')) and source_installation_root() is not None)


def tool_icon(name, *, light_background=False):
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    path = QPainterPath()
    if name == 'lens':
        path.addEllipse(QRectF(4.8, 4.8, 22.4, 22.4))
        for rect, angle, extent in ((QRectF(8.1, 8.1, 15.8, 15.8), 23, 77),
                                    (QRectF(7.5, 10.5, 17, 12), 185, 93)):
            path.arcMoveTo(rect, angle)
            path.arcTo(rect, angle, extent)
    elif name == 'settings':
        outline = []
        for tick in range(32):
            angle = tick * math.pi / 16
            radius = 11 if tick % 4 in (1, 2) else 8.7
            outline.append(QPointF(16 + radius * math.cos(angle), 16 + radius * math.sin(angle)))
        path.moveTo(outline[0])
        for point in outline[1:]:
            path.lineTo(point)
        path.closeSubpath()
        path.addEllipse(QRectF(12.2, 12.2, 7.6, 7.6))
    elif name == 'search':
        path.addEllipse(QRectF(5, 5, 16, 16))
        path.moveTo(19, 19)
        path.lineTo(27, 27)
    elif name == 'clock':
        path.addEllipse(QRectF(5, 5, 22, 22))
        path.moveTo(16, 10)
        path.lineTo(16, 16)
        path.lineTo(21, 18)
    elif name == 'calendar':
        path.addRoundedRect(QRectF(5.5, 8, 21, 18.5), 3, 3)
        for x in (11, 21):
            path.moveTo(x, 5.5)
            path.lineTo(x, 11)
        path.moveTo(6, 14)
        path.lineTo(26, 14)
        path.addEllipse(QRectF(14.5, 18, 3, 3))
    elif name == 'notes':
        path.addRoundedRect(QRectF(7, 5, 18, 22), 3, 3)
        for y, right in ((12, 21), (16, 21), (20, 17)):
            path.moveTo(11, y)
            path.lineTo(right, y)
    elif name == 'assistant':
        path.moveTo(16, 5.5)
        path.quadTo(17.7, 14.3, 26.5, 16)
        path.quadTo(17.7, 17.7, 16, 26.5)
        path.quadTo(14.3, 17.7, 5.5, 16)
        path.quadTo(14.3, 14.3, 16, 5.5)
        path.closeSubpath()
    elif name in ('apps', 'less'):
        if name == 'less':
            path.moveTo(10, 17)
            path.lineTo(22, 17)
        else:
            for x in (9, 19):
                for y in (9, 19):
                    path.addRoundedRect(QRectF(x, y, 5, 5), 1, 1)
    elif name == 'gift':
        path.moveTo(6, 12)
        path.lineTo(26, 12)
        path.lineTo(26, 16)
        path.lineTo(6, 16)
        path.closeSubpath()
        path.moveTo(8, 16)
        path.lineTo(8, 26)
        path.lineTo(24, 26)
        path.lineTo(24, 16)
        path.moveTo(16, 16)
        path.lineTo(16, 26)
        path.moveTo(16, 12)
        path.cubicTo(13.3, 10.6, 8.6, 8.2, 9.4, 5.2)
        path.cubicTo(10, 2.8, 13.2, 4.2, 16, 12)
        path.moveTo(16, 12)
        path.cubicTo(18.7, 10.6, 23.4, 8.2, 22.6, 5.2)
        path.cubicTo(22, 2.8, 18.8, 4.2, 16, 12)
    else:
        path.addEllipse(QRectF(5, 5, 22, 22))
        path.addEllipse(QRectF(11, 5, 10, 22))
        path.moveTo(5, 16)
        path.lineTo(27, 16)
    color = QColor('#343434' if light_background else '#ffffff')
    painter.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class DockIcon(QToolButton):
    def __init__(self, parent, label, icon, action, wheel='passthrough', panel_key=None, context_actions=(),
                 *, before_click=None):
        super().__init__(parent)
        self.wheel = wheel
        self.gesture_mark = False
        self.circular = False
        self.row_opacity = 1.0
        self.panel_key = panel_key or ({'clock': 'clock', 'browser': 'browser', 'lens': 'effects',
                           'calendar': 'calendar', 'assistant': 'assistant'}.get(icon)
                          if isinstance(icon, str) else None)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.light_icon = tool_icon(icon, light_background=True) if isinstance(icon, str) else None
        self.setIcon(tool_icon(icon) if self.light_icon is not None else icon)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if before_click is not None:
            self.clicked.connect(before_click)
        self.clicked.connect(action)
        if context_actions:
            self.context_menu = QMenu(self)
            for text, callback in context_actions:
                self.context_menu.addAction(text, callback)
            self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.customContextMenuRequested.connect(lambda point: self.context_menu.popup(self.mapToGlobal(point)))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QRectF(self.rect()).center()
        dock = self.parentWidget()
        opacity = max(0.0, min(1.0, (dock.progress - .76) / .24))
        painter.setOpacity(self.row_opacity * opacity * opacity * (3 - 2 * opacity))
        if self.gesture_mark:
            self.paint_gesture_pocket(painter, center, dock.is_light(), dock.gesture_style_index)
            return
        if self.circular and (self.hasFocus() or self.underMouse() or self.isDown()):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 36) if dock.is_light() else QColor(255, 255, 255, 38))
            painter.drawEllipse(QRectF(self.rect()).adjusted(2, 2, -2, -2))
        elif self.hasFocus():
            painter.setPen(QPen(QColor('#e5e5e5'), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(center.x() - 19, center.y() - 19, 38, 38), 10, 10)
        icon_scale = .46 if self.circular else .68
        circle = dock.assistant_rect() if self.circular else None
        icon_diameter = circle.width() if circle is not None else min(self.width(), self.height())
        size = round(icon_diameter * icon_scale)
        if size > 0:
            light = dock.is_light()
            icon = self.light_icon if light and self.light_icon is not None else self.icon()
            if self.circular:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                center = circle.center() - QPointF(self.pos())
                glyph = icon.pixmap(QSize(size, size), painter.device().devicePixelRatioF())
                bounds = glyph.deviceIndependentSize()
                painter.drawPixmap(center - QPointF(bounds.width() / 2, bounds.height() / 2), glyph)
            else:
                area = QRect(round(center.x() - size / 2), round(center.y() - size / 2), size, size)
                icon.paint(painter, area)

    def hitButton(self, pos):
        if not self.circular:
            return super().hitButton(pos)
        circle = self.parentWidget().assistant_rect().translated(-QPointF(self.pos()))
        offset = QPointF(pos) - circle.center()
        return QPointF.dotProduct(offset, offset) <= (circle.width() / 2) ** 2

    def paint_gesture_pocket(self, painter, center, light, style=0):
        active = self.underMouse() or self.hasFocus() or self.isDown()
        center -= QPointF(0, 2.3)

        pocket = QPainterPath()
        if style == 0:
            width, depth, crown = .91, 1.10, .79

            def at(x, y):
                return center + QPointF(x * width, y * (depth if y >= 0 else crown))

            pocket.moveTo(at(-11.5, -3))
            pocket.cubicTo(at(-6, -2.4), at(6, -2.4), at(11.5, -3))
            pocket.cubicTo(at(14.5, -3.35), at(11, 3.8), at(0, 3.8))
            pocket.cubicTo(at(-11, 3.8), at(-14.5, -3.35), at(-11.5, -3))
            pocket.closeSubpath()
        elif style == 1:
            pocket.moveTo(center.x() - 14, center.y() - 2.8)
            pocket.cubicTo(center.x() - 10, center.y() + .4, center.x() - 5, center.y() + 2.6,
                           center.x(), center.y() + 2.6)
            pocket.cubicTo(center.x() + 5, center.y() + 2.6, center.x() + 10, center.y() + .4,
                           center.x() + 14, center.y() - 2.8)
            pocket.cubicTo(center.x() + 14, center.y() - 2, center.x() + 12, center.y() - .6,
                           center.x() + 9.5, center.y() + .2)
            pocket.cubicTo(center.x() + 5, center.y() + 1.6, center.x() - 5, center.y() + 1.6,
                           center.x() - 9.5, center.y() + .2)
            pocket.cubicTo(center.x() - 12, center.y() - .6, center.x() - 14, center.y() - 2,
                           center.x() - 14, center.y() - 2.8)
        elif style == 2:
            width, height, y = 24, 3.3, -1.6
            pocket.addRoundedRect(QRectF(center.x() - width / 2, center.y() + y - height / 2,
                                         width, height), height / 2, height / 2)

        bounds = pocket.boundingRect()
        top = QPointF(bounds.center().x(), bounds.top())
        bottom = QPointF(bounds.center().x(), bounds.bottom())
        glaze = QLinearGradient(top, bottom)
        glaze.setColorAt(0, QColor(0, 0, 0, 100 if active else 76))
        glaze.setColorAt(.5, QColor(0, 0, 0, 49 if active else 32))
        glaze.setColorAt(1, QColor(255, 255, 255, 42 if active else 19))
        rim = QLinearGradient(top, bottom)
        rim.setColorAt(0, QColor(0, 0, 0, 106 if active else 73) if light else
                       QColor(222, 230, 240, 104 if active else 81))
        rim.setColorAt(.42, QColor(255, 255, 255, 40 if active else 25))
        rim.setColorAt(1, QColor(255, 255, 255, 135 if active else 91))
        painter.setPen(QPen(rim, .78))
        painter.setBrush(glaze)
        painter.drawPath(pocket)


class DockHandle(QToolButton):
    ARROW_FRAME_INSET = 3
    HIT_WIDTH = 24
    HIT_HEIGHT = 94
    VERTICAL_MARGIN = 6

    @classmethod
    def height_for_work_area(cls, logical_height):
        # Windows scaling is already reflected in QScreen.availableGeometry().
        extra = min(18, max(0, round((logical_height - 820) / 28)))
        return cls.HIT_HEIGHT + cls.VERTICAL_MARGIN + extra

    @classmethod
    def edge_path(cls, size):
        width = min(size.width(), cls.HIT_WIDTH)
        height = max(1, size.height() - cls.VERTICAL_MARGIN)
        rectangle = QRectF(size.width() - width, (size.height() - height) / 2, width, height)
        path = QPainterPath()
        radius = min(width, height) / 2
        path.addRoundedRect(rectangle, radius, radius)
        return path

    def hit_region(self):
        return QRegion(self.edge_path(self.size()).toFillPolygon().toPolygon()).intersected(QRegion(self.rect()))

    def arrow_path(self):
        dock = self.parentWidget()
        center = QPointF(dock.optic_rect().right() - self.x() - self.ARROW_FRAME_INSET,
                         dock.handle_center_y - self.y())
        arrow = QPainterPath(center + QPointF(1.5, -4))
        arrow.lineTo(center + QPointF(-2, 0))
        arrow.lineTo(center + QPointF(1.5, 4))
        return arrow

    def mouseMoveEvent(self, event):
        self.parentWidget().probe_hover()
        super().mouseMoveEvent(event)

    def contextMenuEvent(self, event):
        dock = self.parentWidget()
        menu = QMenu(self)
        hide_action = menu.addAction('Ocultar barra lateral')
        hide_action.triggered.connect(dock.hide)
        if dock.gesture_preview_enabled:
            dock.add_gesture_preview_actions(menu.addMenu('Diseños de la muesca (desarrollo)'))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(event.globalPos())
        event.accept()

    def paintEvent(self, event):
        dock = self.parentWidget()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        opacity = dock.handle_opacity()
        if opacity <= 0:
            return
        painter.setOpacity(opacity * opacity * (3 - 2 * opacity))
        # The folded handle needs contrast before a desktop sample is available.
        # Keep a stable two-tone stroke, with a rim under one physical pixel.
        arrow = self.arrow_path()
        ink_width = 1.55
        rim_width = min(.7, .9 / self.devicePixelRatioF())
        pen = QPen(QColor('#242428'), ink_width + 2 * rim_width, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(arrow)
        pen.setColor(QColor('#dfdee2'))
        pen.setWidthF(ink_width)
        painter.setPen(pen)
        painter.drawPath(arrow)


class DockOptics(QOpenGLWidget):
    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            owner = self.parentWidget()
            if (self.frame is not None and owner is not None and obj is not self and
                    isinstance(obj, QWidget) and owner.isAncestorOf(obj)):
                self.update()
        return False

    def __init__(self, dock):
        super().__init__(dock)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setAlphaBufferSize(8)
        fmt.setSwapInterval(0)
        self.setFormat(fmt)
        self.program = None
        self.texture = None
        self.frame = None
        self.frame_bounds = None
        self.dirty = False
        self.texture_size = None
        self.error = None
        self.light = None
        self.pending_tone_since = None
        self.glass_mix = 1.0
        self.frame_animation = DisplayAnimation(self, self.set_glass_mix, 150, QEasingCurve.Type.InOutSine)

    def set_glass_mix(self, value):
        self.glass_mix = value
        self.update()
        owner = self.parentWidget()
        if isinstance(owner, EdgeDock) and owner.late_opening_frame:
            owner.refresh_handle()

    def clear_frame(self, *, keep_tone=False):
        self.frame_animation.stop()
        self.glass_mix = 1.0
        self.frame = self.frame_bounds = None
        if not keep_tone:
            self.light = None
        self.pending_tone_since = None
        self.update()

    def initializeGL(self):
        self.error = self.program = self.texture = None
        try:
            program, uniforms = compile_lens()
            texture = make_lens_texture()
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
            self.program, self.uniform, self.texture = program, uniforms, texture
            self.texture_size = None
            self.dirty = True
        except Exception as error:
            self.error = str(error)

    def paintGL(self):
        if self.error is not None:
            return
        try:
            self.render_glass()
        except GLError as error:
            self.error = str(error)
            QTimer.singleShot(0, self, self.disable_failed_layer)

    def disable_failed_layer(self):
        owner = self.parentWidget()
        if isinstance(owner, EdgeDock):
            owner.stop_capture(keep_tone=True)
        elif owner is not None:
            owner.prepare_layer(False)
        self.hide()

    def render_glass(self):
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        owner = self.parentWidget()
        is_dock = isinstance(owner, EdgeDock)
        if is_dock and owner.glass_opacity() == 0:
            return
        dock_fallback = is_dock and owner.glass_enabled
        if self.program is None or (self.frame is None and not dock_fallback):
            return
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        width, height = (self.frame.width(), self.frame.height()) if self.frame is not None else (1, 1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
        if self.frame is not None and self.dirty:
            if self.texture_size == (width, height):
                GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, width, height,
                                  GL.GL_BGRA, GL.GL_UNSIGNED_BYTE, self.frame.constBits())
            else:
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, width, height, 0,
                               GL.GL_BGRA, GL.GL_UNSIGNED_BYTE, self.frame.constBits())
                self.texture_size = (width, height)
            GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
            self.dirty = False
        self.draw_glass(width)
        GL.glDisable(GL.GL_BLEND)

    def draw_glass(self, width):
        owner = self.parentWidget()
        dock = owner if isinstance(owner, EdgeDock) else owner.dock
        if owner is dock:
            self.draw_material(width, dock, dock.material_rect(), owner.CORNER_RADIUS, dock.glass_opacity())
            circle = dock.assistant_rect()
            if not circle.isEmpty():
                self.draw_material(width, dock, circle, circle.width() / 2, dock.assistant_opacity())
        else:
            self.draw_material(width, dock, owner.optic_rect(), owner.CORNER_RADIUS, 1.0)

    def draw_material(self, width, dock, rect, corner, opacity):
        owner = self.parentWidget()
        phase = time.monotonic() - dock.started
        viewport_w, viewport_h = self.width(), self.height()
        surface = (rect.x() / viewport_w, rect.y() / viewport_h,
                   rect.width() / viewport_w, rect.height() / viewport_h)
        current = client_bounds(int(owner.winId()))
        if current is None or min(current[2:]) <= 0:
            scale = self.devicePixelRatioF()
            current = 0, 0, max(1, round(viewport_w * scale)), max(1, round(viewport_h * scale))
        x, y, view_width, view_height = current
        left, top, captured_width, captured_height = self.frame_bounds or current
        physical_width, physical_height = surface[2] * view_width, surface[3] * view_height
        sample = ((x - left + surface[0] * view_width) / captured_width,
                  (y - top + surface[1] * view_height) / captured_height,
                  physical_width / captured_width, physical_height / captured_height)
        glass_mix = self.glass_mix if self.frame is not None else 0.0
        if owner is dock and dock.late_opening_frame:
            glass_mix = 1.0
        if owner is dock:
            light = dock.is_light()
            provisional = (.83, .83, .83, .28) if light else (.16, .16, .16, .28)
        elif dock.pure:
            provisional = (.92, .92, .92, .90) if not owner.dark else (.14, .14, .14, .90)
        else:
            provisional = (.92, .92, .92, .90) if not owner.dark else (.14, .14, .14, .90)
        if getattr(dock, 'pure', False):
            from window_glass import draw_clear_material
            draw_clear_material(self, self.program, self.uniform, rect, sample,
                                (physical_width, physical_height), corner, opacity,
                                controls=owner is not dock, light=light if owner is dock else not owner.dark,
                                glass_mix=glass_mix, provisional=provisional)
            return
        radius = corner * view_width / viewport_w
        # Keep the shader's perimeter wave available; the dock rests still.
        paint_optic(self.program, self.uniform, physical_width, sample, QPointF(), phase,
                    ((-1, -1), (1, -1), (1, 1), (-1, 1)),
                    appearance=1.0 - .50 * dock.transparency,
                    body_height=physical_height, surface=surface,
                    panel_radius=min(physical_width / 2, physical_height / 2, radius),
                    glass_tone=float(bool(self.light)),
                    glass_blur=(2.35 if owner is dock else 3.2) - math.log2(captured_width / width),
                    glass_opacity=opacity,
                    glass_mix=glass_mix, provisional=provisional)

    def set_frame(self, frame, bounds, *, notify_parent=True, stabilize=False):
        # Brief exposures while the foreground changes must not reverse the
        # palette for one frame. Keep the previous texture and ink together.
        owner = self.parentWidget()
        sample_height = ((owner.compact_height + owner.assistant_space) / max(1, self.height())
                         if isinstance(owner, EdgeDock) else 1.0)
        light = backdrop_is_light(frame, self.light, sample_height=sample_height)
        if stabilize and self.light is not None and light != self.light:
            now = time.monotonic()
            if self.pending_tone_since is None:
                self.pending_tone_since = now
            if now - self.pending_tone_since < BACKDROP_TONE_SETTLE_SECONDS:
                return None
        self.pending_tone_since = None
        changed = self.frame_bounds != bounds or self.frame is not frame
        if changed:
            self.frame_bounds = bounds
            self.frame = frame
            self.dirty = True
        # Commit the detected tone with this exact frame, so the shader never
        # paints a dark capture using the previous bright-frame treatment.
        tone_changed = light != self.light
        if tone_changed:
            self.light = light
            if notify_parent and self.parentWidget().using_glass:
                self.parentWidget().apply_glass_tone(light)
        changed = changed or tone_changed
        if changed:
            self.update()
        return tone_changed


@dataclass
class OpeningGlass:
    owner: QWidget
    deadline: float
    started: float
    bounds: tuple | None = None
    token: object | None = None
    hover: bool | None = None  # None: prefetch, True: hover, False: explicit reveal
    ready: bool = False


class AttachedPanel(QWidget):
    CORNER_RADIUS = 19
    INSET = 3
    CONTENT_MARGIN = 9
    IDLE_CLOSE_SECONDS = 6.0
    IDLE_POINTER_MARGIN = 24

    def __init__(self, dock):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setObjectName('dockPanel')
        self.dock = dock
        self.key = None
        self.content = None
        self.closing = False
        self.idle_dismiss_armed = False
        self.idle_since = None
        self.idle_fading = False
        self.content_generation = 0
        self.subpanel_generation = 0
        self.subpanel_callbacks = {}
        self.content_finished_callback = None
        self.preferred_size_callback = None
        self.content_destroyed_callback = None
        self.using_glass = False
        self.seeded_light = None
        self.capture_enabled = False
        self.capture_tile = None
        self.pending_geometry = None
        self.preferred_width = 320
        self.preferred_height = 220
        self.collapsed_height = None
        self.layer = DockOptics(self)
        self.layer.hide()
        self.apply_glass_tone(not dock.theme_dark)
        self.body = QVBoxLayout(self)
        margin = self.CONTENT_MARGIN
        self.body.setContentsMargins(margin, margin, margin, margin)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.viewport().setObjectName('attachedViewport')
        self.stack = QStackedWidget()
        self.subpanel = None
        self.scroll.setWidget(self.stack)
        self.scroll.viewport().setAutoFillBackground(False)
        self.body.addWidget(self.scroll)
        self.scroll.horizontalScrollBar().valueChanged.connect(self.layer.update)
        self.scroll.verticalScrollBar().valueChanged.connect(self.layer.update)
        self.resize(320, 220)
        self.shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.dismiss_current_view)
        self.resize_animation = DisplayAnimation(self, self.setGeometry, 180, QEasingCurve.Type.OutCubic)
        self.resize_animation.finished.connect(self.finish_resize)
        self.resize_wait_timer = QTimer(self)
        self.resize_wait_timer.setSingleShot(True)
        self.resize_wait_timer.setInterval(120)
        self.resize_wait_timer.timeout.connect(self.start_pending_resize)
        self.open_animation = DisplayAnimation(self, self.setWindowOpacity, 155, QEasingCurve.Type.OutCubic)
        self.open_animation.finished.connect(self.finish_idle_close)

    def load_content(self, key, content, persistent):
        if (content is None or not qobject_is_valid(content) or
                self.content is not None or self.subpanel is not None):
            return False
        self.content_generation += 1
        self.key, self.content, self.persistent = key, content, persistent
        self.closing = False
        preferred = content.size()
        self.original = (content.parentWidget(), content.windowFlags(), content.objectName(), preferred)
        self.setWindowTitle(content.windowTitle())
        self.update_scrollbars()
        self.embed(content)
        margin = 2 * self.CONTENT_MARGIN
        self.preferred_width = preferred.width() + margin
        self.preferred_height = preferred.height() + margin
        self.collapsed_height = None
        self.resize(self.preferred_width, self.preferred_height)
        generation = self.content_generation
        panel_ref = weakref.ref(self)
        if isinstance(content, QDialog):
            def content_finished(*_):
                panel = panel_ref()
                if (panel is not None and qobject_is_valid(panel) and
                        qobject_is_valid(content) and
                        panel.content is content and panel.content_generation == generation and
                        not panel.closing):
                    panel.close()

            self.content_finished_callback = content_finished
            content.finished.connect(self.content_finished_callback)
        if hasattr(content, 'preferred_size_changed'):
            def preferred_size_changed(*_):
                panel = panel_ref()
                if (panel is not None and qobject_is_valid(panel) and
                        qobject_is_valid(content) and
                        panel.content is content and panel.content_generation == generation and
                        not panel.closing):
                    panel.fit_content()

            self.preferred_size_callback = preferred_size_changed
            content.preferred_size_changed.connect(self.preferred_size_callback)

        def content_destroyed(*_):
            panel = panel_ref()
            if panel is None or not qobject_is_valid(panel):
                return
            if panel.content is content and panel.content_generation == generation:
                panel.content = None
                panel.content_generation += 1
                panel.content_finished_callback = None
                panel.preferred_size_callback = None
                panel.content_destroyed_callback = None
                panel.close()

        self.content_destroyed_callback = content_destroyed
        content.destroyed.connect(self.content_destroyed_callback)
        return True

    def show_panel(self):
        generation = self.content_generation
        # Windows may recompose a native surface when its OpenGL child appears.
        # The glass fades in separately without changing the window's opacity.
        start = .20 if self.dock.motion_enabled and not self.dock.glass_enabled else 1.0
        self.setWindowOpacity(start)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.show()
        if not qobject_is_valid(self) or not self.isVisible() or generation != self.content_generation:
            return
        self.raise_()
        self.activateWindow()
        if not qobject_is_valid(self) or not self.isVisible() or generation != self.content_generation:
            return
        self.idle_dismiss_armed = True
        self.idle_since = None
        QApplication.instance().installEventFilter(self)
        if not self.dock.motion_enabled:
            self.setWindowOpacity(1.0)
            return
        if start < 1:
            self.open_animation.start(start, 1.0)

    def eventFilter(self, watched, event):
        if (self.idle_dismiss_armed and event.type() in (
                QEvent.Type.KeyPress, QEvent.Type.InputMethod, QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel)
                and isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched))):
            # Leave a panel the user has started using open, including unsaved form edits.
            self.idle_dismiss_armed = False
            QApplication.instance().removeEventFilter(self)
        return super().eventFilter(watched, event)

    def dismiss_if_idle(self, now, pointer, over_dock):
        if not self.idle_dismiss_armed or self.closing or not self.isVisible():
            return False
        margin = self.IDLE_POINTER_MARGIN
        if (over_dock or self.frameGeometry().adjusted(-margin, -margin, margin, margin).contains(pointer)
                or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton or capture_mode()):
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = now
        elif now - self.idle_since >= self.IDLE_CLOSE_SECONDS:
            self.idle_dismiss_armed = False
            QApplication.instance().removeEventFilter(self)
            if self.dock.animate_panel(self, opening=False) or not self.dock.motion_enabled:
                self.close()
            else:
                self.idle_fading = True
                self.open_animation.start(self.windowOpacity(), 0.0)
            return True
        return False

    def finish_idle_close(self):
        if self.idle_fading:
            self.close()

    def update_scrollbars(self, *, resizing=False):
        nested_scroll = self.content is not None and self.content.property('scrollWithinContent')
        if nested_scroll and self.scroll.widget() is self.stack:
            # Give self-scrolling content a fixed frame outside the scrolling viewport.
            self.scroll.takeWidget()
            self.scroll.hide()
            self.body.addWidget(self.stack)
            self.stack.show()
        elif not nested_scroll and self.scroll.widget() is None:
            self.body.removeWidget(self.stack)
            self.scroll.setWidget(self.stack)
            self.scroll.show()
        timer = self.content is not None and self.content.property('timerForm')
        policy = (Qt.ScrollBarPolicy.ScrollBarAlwaysOff if timer or resizing
                  else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(policy)
        self.scroll.setVerticalScrollBarPolicy(policy)

    def fit_content(self):
        self.content.ensurePolished()
        layout = self.content.layout()
        if layout is not None:
            layout.activate()
        expands_down = self.content.property('expandDown')
        margin = 2 * self.CONTENT_MARGIN
        if self.content.property('scrollWithinContent'):
            *_, initial_size = self.original
            minimum = self.content.minimumSizeHint().expandedTo(initial_size)
            self.preferred_width = minimum.width() + margin
            preferred = minimum.height()
        elif expands_down and layout is not None and layout.hasHeightForWidth():
            if self.content.property('timerForm'):
                *_, initial_size = self.original
                minimum = self.content.minimumSizeHint().width()
                self.preferred_width = max(initial_size.width(), minimum) + margin
            # The scroll area may still have the previous geometry before its first layout.
            width = max(layout.minimumSize().width(), self.preferred_geometry().width() - margin)
            preferred = layout.totalHeightForWidth(width)
        else:
            preferred = self.content.sizeHint().height()
        if preferred >= 0:
            self.preferred_height = preferred + margin
        if expands_down and not self.content.property('optionsExpanded'):
            self.collapsed_height = self.preferred_height
        target = self.preferred_geometry()
        if self.dock.motion_enabled and self.isVisible() and target == self.resize_target():
            return
        self.resize_animation.stop()
        self.resize_wait_timer.stop()
        self.capture_tile = self.pending_geometry = None
        if not self.isVisible() or not self.dock.motion_enabled:
            self.setGeometry(target)
            self.finish_resize()
        elif target != self.geometry():
            if expands_down:
                # Clip the extra fields while the viewport grows without reflowing it around scrollbars.
                self.update_scrollbars(resizing=True)
            current = client_bounds(int(self.winId())) if self.using_glass and not capture_mode() else None
            if current is not None:
                x, y, width, height = current
                scale = self.devicePixelRatioF()
                target_x = x + round((target.x() - self.x()) * scale)
                target_y = y + round((target.y() - self.y()) * scale)
                target_width = math.ceil(target.width() * scale)
                target_height = math.ceil(target.height() * scale)
                left, top = min(x, target_x), min(y, target_y)
                right = max(x + width, target_x + target_width)
                bottom = max(y + height, target_y + target_height)
                self.capture_tile = (left, top, right - left, bottom - top)
                self.pending_geometry = target
                self.resize_wait_timer.start()
                self.dock.capture()
            else:
                self.animate_to(target)
        else:
            self.finish_resize()

    def preferred_geometry(self):
        anchor_top = (self.dock.panel_geometry(self, self.collapsed_height).y()
                      if self.collapsed_height is not None else None)
        return self.dock.panel_geometry(self, self.preferred_height, anchor_top=anchor_top)

    def animate_to(self, target):
        self.resize_wait_timer.stop()
        self.pending_geometry = None
        if not self.dock.motion_enabled or self.geometry() == target:
            self.setGeometry(target)
            self.finish_resize()
            return
        self.resize_animation.start(self.geometry(), target)

    def start_pending_resize(self):
        if self.pending_geometry is not None:
            self.animate_to(self.pending_geometry)

    def finish_resize(self):
        self.resize_wait_timer.stop()
        self.pending_geometry = self.capture_tile = None
        self.update_scrollbars()
        self.dock.capture()

    def resize_target(self):
        if self.pending_geometry is not None:
            return self.pending_geometry
        if self.resize_animation.running:
            return self.resize_animation.target
        return None

    def settle_resize(self):
        target = self.resize_target()
        if target is not None:
            self.resize_animation.stop()
            self.setGeometry(target)
            self.finish_resize()

    def optic_rect(self):
        pad = self.INSET
        return QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)

    def apply_glass_tone(self, light):
        from center_ui import (CENTER_TAB_HORIZONTAL_PADDING, CENTER_TAB_RADIUS,
                               CENTER_TAB_VERTICAL_PADDING, clear_styles,
                               effect_switch_state_styles, stylesheet, timer_button_styles)
        tone_ready = self.layer.frame is not None or self.seeded_light is not None
        if light is None or not tone_ready:
            light = not self.dock.theme_dark
        self.dark = not self.dock.monochrome and not light
        live_light = not self.dark
        line = '255,255,255' if self.dark else '0,0,0'
        monochrome = bool(getattr(self.dock, 'monochrome', False))
        ink = '#f5f6f8' if self.dark else '#202020'
        muted = '#bdc1c9' if self.dark else '#656565'
        menu = '#292b30' if self.dark else '#ffffff'
        diffused = self.dock.glass_enabled and not self.dock.pure
        if self.dark:
            fill = 'rgba(65,65,65,175)'
            hover = '#515151'
        else:
            fill = '#ffffff' if monochrome else 'rgba(247,248,250,185)'
            hover = '#e7edf8' if diffused else '#e7e9ed'
        button_fill = '#111111' if monochrome else fill
        button_ink = '#ffffff' if monochrome else ink
        button_hover = '#303030' if monochrome else hover
        control_border = 'transparent' if monochrome else f'rgba({line},42)'
        tab_padding = '4px 8px' if monochrome else f'{CENTER_TAB_VERTICAL_PADDING}px {CENTER_TAB_HORIZONTAL_PADDING}px'
        tab_height = 'min-height: 22px;' if monochrome else ''
        effect_padding = 27 if monochrome else 56
        quiet_fill = button_fill if monochrome else 'transparent'
        quiet_ink = button_ink if monochrome else ('white' if self.dark else '#202020')
        tabs_fill = '#eeeeee' if monochrome else f'rgba({line},24)'
        selected_tab_fill = button_fill if monochrome else fill
        selected_tab_ink = button_ink if monochrome else ink
        style = (stylesheet(self.dark, False, monochrome=monochrome,
                                      neutral=not monochrome and not diffused) + f'''
            QWidget#dockContent, QDialog#dockContent, QWidget#attachedViewport {{ background: transparent; }}
            QWidget#dockPanel QFrame#card, QWidget#dockPanel QFrame#timeCard {{
                background: transparent; border: 0; border-radius: 12px;
            }}
            QWidget#dockPanel QPushButton {{
                background: {button_fill}; color: {button_ink}; border: 1px solid {control_border}; border-radius: 9px;
            }}
            QWidget#dockPanel QPlainTextEdit, QWidget#dockPanel QLineEdit, QWidget#dockPanel QComboBox,
            QWidget#dockPanel QDateEdit, QWidget#dockPanel QTimeEdit {{
                background: {fill}; color: {ink}; border: 1px solid {control_border}; border-radius: 9px;
                placeholder-text-color: {muted};
            }}
            QWidget#dockPanel QPushButton {{ padding: 5px 10px; }}
            QWidget#dockPanel QListWidget {{
                background: {fill}; color: {ink}; border: none; border-radius: 12px;
                padding: 4px 6px 9px;
            }}
            QWidget#dockPanel QListWidget::item {{ padding: 5px 8px; }}
            QWidget#dockPanel QListWidget::item:selected {{ background: {hover}; color: {ink}; }}
            QWidget#dockPanel QPushButton#quiet {{ background: {quiet_fill}; color: {quiet_ink}; }}
            QWidget#dockPanel QPushButton:hover {{
                background: {button_hover}; border-color: transparent;
            }}
            QWidget#dockPanel QPushButton:checked {{
                background: {button_hover}; border-color: transparent;
            }}
            QWidget#dockPanel QPushButton:pressed {{
                background: {button_hover}; border-color: transparent;
            }}
            QWidget#dockPanel QFrame#centerTabs {{
                background: {tabs_fill}; border: 1px solid rgba({line},46); border-radius: 13px;
            }}
            QWidget#dockPanel QFrame#centerTabs QPushButton#nav {{
                padding: {tab_padding}; {tab_height}
                border-radius: {CENTER_TAB_RADIUS}px; background: transparent;
                border-color: transparent; color: {'white' if self.dark else '#202020'};
            }}
            QWidget#dockPanel QFrame#centerTabs QPushButton#nav:hover {{ background: rgba({line},26); }}
            QWidget#dockPanel QFrame#centerTabs QPushButton#nav:checked {{
                background: {selected_tab_fill}; color: {selected_tab_ink};
            }}
            QWidget#dockPanel QFrame#centerTabs QPushButton#nav:focus {{ border-color: #737373; }}
            QWidget#dockPanel QPushButton#advancedToggle {{ padding: 4px 9px; }}
            QWidget#dockPanel QPushButton#effectSwitch {{
                text-align: left; padding-left: 12px; padding-right: {effect_padding}px;
            }}
            QWidget#dockPanel QPushButton:focus, QWidget#dockPanel QComboBox:focus,
            QWidget#dockPanel QLineEdit:focus, QWidget#dockPanel QPlainTextEdit:focus {{
                border-color: #737373;
            }}
            QWidget#dockPanel QPushButton#primary {{
                background: {button_fill}; color: {button_ink}; font-weight: 700;
            }}
            QWidget#dockPanel QComboBox QAbstractItemView {{
                background: {menu}; color: {ink}; selection-background-color: {hover}; selection-color: {ink};
            }}
            QWidget#dockPanel QScrollBar:vertical {{ width: 6px; }}
            QWidget#dockPanel QScrollBar::handle:vertical {{ background: rgba({line},88); }}
            QWidget#dockPanel QScrollArea#centerPage QScrollBar:vertical {{ width: 5px; }}
            QWidget#dockPanel QScrollArea#centerPage QScrollBar::handle:vertical:hover {{ background: rgba({line},160); }}
            QWidget#dockPanel QScrollArea#centerPage QScrollBar::handle:vertical:disabled {{ background: transparent; }}
        ''' + (f'''
            QWidget#dockPanel QLabel[controlMaterial="true"] {{
                background: {button_fill}; color: {button_ink}; border-radius: 9px; padding: 5px 10px;
            }}
        ''' if diffused else '') + (clear_styles('QWidget#dockPanel', live_light,
                            frost_controls=self.using_glass and self.content is not None and
                            self.content.property('frostControls'), live_controls=self.using_glass)
               if self.dock.pure else ''))
        if not self.dock.pure:
            style += effect_switch_state_styles(
                'QWidget#dockPanel QPushButton#effectSwitch', fill=button_fill, ink=button_ink,
                border=control_border, focus_border='#a3a3a3' if self.dark or monochrome else '#737373')
        style += timer_button_styles('QWidget#dockPanel', dark=self.dark, monochrome=monochrome,
                                     pure=self.dock.pure, live=self.using_glass)
        if self.styleSheet() != style:
            self.setStyleSheet(style)
        self.update()

    def prime_glass_tone(self, light=None):
        self.seeded_light = None if light is None else bool(light)
        self.apply_glass_tone(self.seeded_light)
        return self.seeded_light is not None

    def embed(self, widget):
        widget.setParent(self.stack, Qt.WindowType.Widget)
        widget.setObjectName('dockContent')
        widget.setProperty('dockEmbedded', True)
        widget.setAutoFillBackground(False)
        self.stack.addWidget(widget)

    def open_subpanel(self, dialog, *, persistent=False):
        if dialog is None or not qobject_is_valid(dialog):
            return
        if dialog is self.content or dialog is self.subpanel:
            return
        if self.closing or self.content is None:
            if not persistent:
                dialog.deleteLater()
            return
        previous = self.subpanel
        self.subpanel_generation += 1
        generation = self.subpanel_generation
        original = (dialog.parentWidget(), dialog.windowFlags(), dialog.objectName()) if persistent else None
        self.subpanel = dialog
        self.subpanel_callbacks[id(dialog)] = (dialog, None, None, original)
        self.embed(dialog)
        if self.closing or self.subpanel is not dialog or not qobject_is_valid(dialog):
            self.retire_subpanel(dialog)
            return
        self.update_scrollbars()
        self.stack.setCurrentWidget(dialog)
        if self.closing or self.subpanel is not dialog or not qobject_is_valid(dialog):
            self.retire_subpanel(dialog)
            return
        panel_ref = weakref.ref(self)

        def restore(*_):
            panel = panel_ref()
            if panel is None or not qobject_is_valid(panel):
                return
            if panel.subpanel is dialog and panel.subpanel_generation == generation:
                panel.subpanel = None
                if (not panel.closing and panel.content is not None and
                        qobject_is_valid(panel.content) and panel.stack.indexOf(panel.content) >= 0):
                    panel.stack.setCurrentWidget(panel.content)
            panel.retire_subpanel(dialog)

        def destroyed(*_):
            panel = panel_ref()
            if panel is None or not qobject_is_valid(panel):
                return
            panel.subpanel_callbacks.pop(id(dialog), None)
            if panel.subpanel is dialog and panel.subpanel_generation == generation:
                panel.subpanel = None
                if (not panel.closing and panel.content is not None and
                        qobject_is_valid(panel.content) and panel.stack.indexOf(panel.content) >= 0):
                    panel.stack.setCurrentWidget(panel.content)

        self.subpanel_callbacks[id(dialog)] = (dialog, restore, destroyed, original)
        dialog.finished.connect(restore)
        dialog.destroyed.connect(destroyed)
        dialog.show()
        if previous is not None:
            if qobject_is_valid(previous):
                previous.reject()
            self.retire_subpanel(previous)

    def dismiss_current_view(self):
        if self.subpanel is not None:
            self.subpanel.reject()
        else:
            self.dock.animate_panel(self, opening=False)
            self.close()

    def retire_subpanel(self, dialog):
        callbacks = self.subpanel_callbacks.pop(id(dialog), None)
        if dialog is None or not qobject_is_valid(dialog):
            return
        if callbacks is not None and callbacks[0] is dialog:
            _, restore, destroyed, original = callbacks
            if restore is not None:
                dialog.finished.disconnect(restore)
                dialog.destroyed.disconnect(destroyed)
        elif self.stack.indexOf(dialog) < 0 and dialog.parentWidget() is not self.stack:
            return
        else:
            original = None
        if self.stack.indexOf(dialog) >= 0:
            self.stack.removeWidget(dialog)
        dialog.hide()
        if original is not None:
            parent, flags, name = original
            dialog.setParent(parent, flags)
            dialog.setObjectName(name)
            dialog.setProperty('dockEmbedded', False)
            return
        dialog.setParent(None)
        dialog.deleteLater()

    def paintEvent(self, event):
        if (not self.using_glass or not self.layer.isVisible() or
                not self.layer.isValid() or self.layer.error is not None or
                self.layer.program is None or self.layer.frame is None):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            diffused = self.dock.glass_enabled and not self.dock.pure
            if diffused:
                tone = 35 if self.dark else 235
                base = QColor(tone, tone, tone, 213)
                rim = QColor(194, 194, 194, 130)
            else:
                base = QColor('#212121' if self.dark else '#ffffff')
                rim = QColor(160, 160, 160, 255) if self.dark else QColor(210, 210, 210, 255)
            painter.setBrush(base)
            painter.setPen(QPen(rim, 1))
            painter.drawRoundedRect(self.optic_rect(), self.CORNER_RADIUS, self.CORNER_RADIUS)

    def prepare_layer(self, enabled):
        if enabled:
            self.layer.show()
            self.layer.lower()
            enabled = (self.layer.isValid() and not self.layer.error and
                       apply_capture_affinity(self, live=True))
        if not enabled:
            self.capture_enabled = False
            apply_capture_affinity(self, live=False)
            self.using_glass = False
            if not self.dock.glass_enabled:
                self.layer.hide()
            self.layer.clear_frame()
            seed = self.seeded_light if self.dock.glass_enabled and not capture_mode() else None
            self.seeded_light = seed
            self.layer.light = seed
            self.settle_resize()
            self.apply_glass_tone(seed)
            self.update()
        return enabled

    def resizeEvent(self, event):
        self.layer.setGeometry(self.rect())
        super().resizeEvent(event)

    def closeEvent(self, event):
        if self.closing:
            event.accept()
            super().closeEvent(event)
            return
        self.closing = True
        self.idle_dismiss_armed = self.idle_fading = False
        self.idle_since = None
        QApplication.instance().removeEventFilter(self)
        owns_transition = self.dock.begin_panel_close()
        try:
            self.content_generation += 1
            self.subpanel_generation += 1
            self.open_animation.stop()
            self.resize_animation.stop()
            self.resize_wait_timer.stop()
            subpanel, self.subpanel = self.subpanel, None
            if subpanel is not None:
                if qobject_is_valid(subpanel):
                    subpanel.reject()
                self.retire_subpanel(subpanel)
            content, self.content = self.content, None
            if content is not None and qobject_is_valid(content):
                finished_callback, self.content_finished_callback = self.content_finished_callback, None
                preferred_callback, self.preferred_size_callback = self.preferred_size_callback, None
                destroyed_callback, self.content_destroyed_callback = self.content_destroyed_callback, None
                if isinstance(content, QDialog) and finished_callback is not None:
                    content.finished.disconnect(finished_callback)
                if hasattr(content, 'preferred_size_changed') and preferred_callback is not None:
                    content.preferred_size_changed.disconnect(preferred_callback)
                if destroyed_callback is not None:
                    content.destroyed.disconnect(destroyed_callback)
                if self.persistent:
                    parent, flags, name, size = self.original
                    content.hide()
                    self.stack.removeWidget(content)
                    content.setParent(parent, flags)
                    content.setObjectName(name)
                    content.setProperty('dockEmbedded', False)
                    content.resize(size)
                else:
                    if isinstance(content, QDialog) and content.isVisible():
                        content.reject()
                    content.hide()
                    self.stack.removeWidget(content)
                    content.deleteLater()
            self.content_finished_callback = None
            self.preferred_size_callback = None
            self.content_destroyed_callback = None
            self.subpanel_callbacks.clear()
            self.persistent = False
            self.key = None
            apply_capture_affinity(self, live=False)
            self.capture_enabled = self.using_glass = False
            self.capture_tile = self.pending_geometry = None
            self.seeded_light = None
            self.layer.clear_frame()
        finally:
            self.dock.panel_closed(self)
            event.accept()
            super().closeEvent(event)
            if owns_transition:
                self.dock.finish_navigation_transition()


class AppWheelFilter(QAbstractNativeEventFilter):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller

    def scrollable_widget_at_cursor(self, horizontal=False):
        widget = QApplication.widgetAt(QCursor.pos())
        while widget is not None and widget is not self.controller.window:
            if isinstance(widget, QAbstractScrollArea):
                bar = widget.horizontalScrollBar() if horizontal else widget.verticalScrollBar()
                if bar.isEnabled() and bar.maximum() > bar.minimum():
                    return True
            widget = widget.parentWidget()
        return False

    def nativeEventFilter(self, event_type, message):
        if event_type != b'windows_generic_MSG':
            return False, 0
        msg = wintypes.MSG.from_address(int(message))
        if msg.message not in (0x020A, 0x020E):
            return False, 0
        if self.scrollable_widget_at_cursor(horizontal=msg.message == 0x020E):
            return False, 0
        dock = self.controller.dock
        if dock is not None and dock.isVisible() and window_belongs_to(msg.hWnd, int(dock.winId())):
            icon = dock.childAt(dock.mapFromGlobal(QCursor.pos()))
            if isinstance(icon, DockIcon) and icon.wheel == 'consume':
                return True, 0
        return forward_wheel(msg), 0


class EdgeDock(QWidget):
    CAPSULE_WIDTH = 46
    EDGE_INSET = 4  # Visible gap from the aligned monitor edge, in Qt logical pixels.
    WIDTH = CAPSULE_WIDTH + EDGE_INSET + 9
    HANDLE_WIDTH = 26
    HANDLE_HEIGHT = DockHandle.HIT_HEIGHT + DockHandle.VERTICAL_MARGIN
    PANEL_GAP = 6
    CORNER_RADIUS = 16
    STEP = 38
    DIAMETER = 34
    LOWER_ROW_LIFT = 6
    ASSISTANT_WIDTH_REDUCTION = 3
    ASSISTANT_PAINT_MARGIN = 3
    ASSISTANT_GAP = 6
    HOVER_DELAY_MS = 16
    HOVER_PROBE_MS = 40
    HOVER_IDLE_PROBE_MS = 350
    HOVER_SAVER_PROBE_MS = 700
    EDGE_CHECK_MS = 2000
    CAPTURE_IDLE_MS = 350
    APPS_LEAVE_DELAY = .165
    APPS_GESTURE_HEIGHT = 11
    OPENING_POLL_MS = 8
    OPENING_CAPTURE_SECONDS = GLASS_OPENING_SECONDS
    HIDE_DELAY = .085
    LEFT_KEEP_OPEN_MARGIN = 8
    ICONS_VISIBLE_AT = .76
    HANDLE_FADE_END = 0.90
    HANDLE_OPACITY_END = 0.62
    GLASS_OPACITY_START = 0.20
    MAX_TRANSITION_STEP = 0.024
    GESTURE_STYLE_NAMES = ('Base 2.0', 'Arco', 'Línea')
    gesture_style_changed = Signal(int)
    assistant_layout_toggle_requested = Signal()

    def __init__(self, icon, open_settings, *, tray_geometry=None):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle('Cicerón · Dock')
        self.setWindowIcon(icon)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.layer = DockOptics(self)
        self.panel = None
        self.panel_window = None
        self.panel_window_token = None
        self.panel_fold = None
        self.fold_for_panel = None
        self.panel_mouse_press = PanelMousePress()
        self.background_low_power = False
        self.top_edge_motion = None
        self.panel_session = 0
        self.assistant_view = None
        self.assistant_session = 0
        self.tray_geometry = tray_geometry
        self.pending_panel = None
        self.pending_panel_generation = None
        self.navigation_generation = 0
        self.navigation_busy = False
        self.navigation_key = None
        self._shutting_down = False
        self.pending_open_timer = QTimer(self)
        self.pending_open_timer.setSingleShot(True)
        self.pending_open_timer.timeout.connect(self.open_pending_panel)
        self.backdrop = None
        self.opening_source = None
        self.opening_glass = None
        self.opening_sample_token = None
        self.opening_sample_deadline = 0.0
        self.late_opening_frame = False
        self.capture_retry_at = 0.0
        # Establish the GL composition before the native dock is first shown.
        self.layer.setVisible(QApplication.platformName() == 'windows')
        self.open_settings = open_settings
        self.entries = []
        self.assistant_button = None
        self.assistant_space = 0
        self.primary_count = 0
        self.group_apps = False
        self.apps_expand_mode = 'click'
        self.apps_expanded = False
        self.gesture_preview_enabled = gesture_preview_available()
        self.gesture_preview = False
        self.gesture_preview_until = 0.0
        self.gesture_style_index = 0
        self.apps_leave_at = None
        self.apps_hover_suppressed_position = None
        self.apps_retracting = []
        self.apps_retract_pointer = None
        self.compact_height = self.capsule_height = 1
        self.handle_center_y = 0
        self.apps_viewport = QRect()
        self.rows = []
        self.open_library = open_settings
        self.footer = DockIcon(self, 'Ajustes de Cicerón', 'settings', open_settings)
        self.footer.hide()
        self.apps_toggle = DockIcon(self, 'Mostrar aplicaciones', 'apps', self.toggle_apps)
        self.apps_library = DockIcon(self, 'Todas las aplicaciones', 'apps', lambda: self.open_library())
        self.apps_hover_timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer, singleShot=True)
        self.apps_hover_timer.timeout.connect(self.open_apps_on_hover)
        self.apps_hover_pointer = None
        self.apps_toggle.hide()
        self.apps_library.hide()
        self.handle = DockHandle(self)
        self.handle.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.handle.setStyleSheet('QToolButton { background: transparent; border: none; }')
        self.handle.setMouseTracking(True)
        self.handle.setAccessibleName('Desplegar Cicerón')
        self.handle.setToolTip('Cicerón')
        self.handle.pressed.connect(self.reveal)
        self.apps_toggle.installEventFilter(self)
        if self.gesture_preview_enabled:
            for control in (self.handle, self.footer):
                control.installEventFilter(self)

        self.using_glass = False
        self.glass_enabled = True
        self.theme_dark = False
        self.monochrome = False
        self.pure = False
        self.motion_enabled = True
        self.apps_animation = DisplayAnimation(self.layer, self.set_capsule_height, 150, QEasingCurve.Type.OutCubic)
        self.apps_animation.finished.connect(self.finish_apps_animation)
        self.transparency = 0.0
        self.progress = 0.0
        self._capture_folded = True
        self.capacity = 1
        self.leave_at = 0.0
        self.transition_tick = 0.0
        self.transition_elapsed = 0.0
        self.transition_from = 0.0
        self.transition_to = 0.0
        self.fold_pointer = None
        self.started = time.monotonic()
        self.animation_pacing = FramePacer()
        self.capture_pacing = FramePacer()
        self.animation = QTimer(self)
        self.animation.setTimerType(Qt.TimerType.PreciseTimer)
        self.animation.timeout.connect(self.update_dock)
        self.hover_timer = QTimer(self)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.hover_timer.timeout.connect(self.confirm_hover)
        self.hover_probe = QTimer(self)
        self.hover_probe.setInterval(self.HOVER_IDLE_PROBE_MS)
        self.hover_probe.timeout.connect(self.probe_hover)
        self.hover_blocked = False
        self.edge_check = QTimer(self, interval=self.EDGE_CHECK_MS)
        self.edge_check.timeout.connect(self.recover_edge)
        self.edge_work_area = QRect()
        self.capture_timer = QTimer(self)
        self.capture_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.capture_timer.timeout.connect(self.refresh_capture)
        self.glass_timer = QTimer(self)
        self.glass_timer.setSingleShot(True)
        self.glass_timer.timeout.connect(self.prepare_layer)
        self.glass_idle_timer = QTimer(self)
        self.glass_idle_timer.setSingleShot(True)
        self.glass_idle_timer.timeout.connect(self.release_idle_capture)
        QApplication.instance().applicationStateChanged.connect(self.application_state_changed)
        self.screen = None
        app = QApplication.instance()
        app.screenAdded.connect(self.watch_screen)
        app.screenRemoved.connect(self.update_screen)
        app.primaryScreenChanged.connect(self.update_screen)
        for screen in app.screens():
            screen.geometryChanged.connect(self.update_screen)
        self.update_screen()

    def watch_screen(self, screen):
        screen.geometryChanged.connect(self.update_screen)
        self.update_screen()

    def rightmost_screen(self):
        primary = QApplication.primaryScreen()
        def right_edge(screen):
            rect = screen.geometry()
            # On Windows Qt scales the size while retaining the native screen origin.
            return (rect.x() + round(rect.width() * screen.devicePixelRatio()), screen == primary)
        return max(QApplication.screens(), key=right_edge, default=None)

    def update_screen(self, *_):
        if self.set_screen(self.rightmost_screen()) or self.sender() is self.screen:
            self.position_on_edge()

    def set_screen(self, screen):
        if self.screen is screen:
            return False
        if self.screen is not None:
            try:
                self.screen.availableGeometryChanged.disconnect(self.position_on_edge)
            except (RuntimeError, TypeError):
                pass
        self.screen = screen
        if screen:
            screen.availableGeometryChanged.connect(self.position_on_edge)
        return True

    def current_screen(self):
        try:
            if self.screen is not None:
                self.screen.availableGeometry()
                return self.screen
        except RuntimeError:
            self.screen = None
        screen = self.rightmost_screen()
        if screen is not None:
            self.set_screen(screen)
        return screen

    def set_entries(self, entries, *, primary_count=None, group_apps=False, expand_mode='click',
                    open_library=None, assistant=None, footer=None):
        self.rows = []
        if footer is not None:
            self.footer.hide()
            self.footer.deleteLater()
            self.footer = DockIcon(self, *footer)
            self.footer.hide()
            if self.gesture_preview_enabled:
                self.footer.installEventFilter(self)
        if self.assistant_button is not None:
            self.assistant_button.hide()
            self.assistant_button.deleteLater()
        self.assistant_button = None
        if assistant is not None:
            self.assistant_button = DockIcon(self, *assistant)
            self.assistant_button.circular = True
            if self.assistant_button.panel_key == 'assistant':
                self.assistant_button.setToolTip('Abrir o cerrar el asistente')
                self.assistant_button.installEventFilter(self)
            self.assistant_button.hide()
        for button in self.entries:
            button.hide()
            button.deleteLater()
        self.entries = []
        for index, entry in enumerate(entries):
            primary = primary_count is None or index < primary_count
            button = DockIcon(self, *entry, before_click=self.collapse_apps if primary else None)
            if button.panel_key == 'assistant':
                button.installEventFilter(self)
            self.entries.append(button)
        self.primary_count = len(self.entries) if primary_count is None else primary_count
        self.group_apps = group_apps
        if self.apps_expand_mode != expand_mode:
            self.apps_expand_mode = expand_mode
            self.apps_hover_suppressed_position = None
            self.apps_hover_timer.stop()
            self.apps_leave_at = None
            self.apps_expanded = False
            self.update_apps_toggle()
        if not group_apps or self.primary_count >= len(self.entries):
            self.set_apps_expanded(False)
        if open_library is not None:
            self.open_library = open_library
        for button in self.entries:
            button.hide()
        self.position_on_edge()

    def toggle_apps(self):
        if not self.group_apps or self.primary_count >= len(self.entries):
            return
        self.set_apps_expanded(not self.apps_expanded)
        self.position_on_edge(animate=True)
        self.reveal()

    def collapse_apps(self):
        if self.set_apps_expanded(False):
            self.position_on_edge(animate=True)

    def eventFilter(self, watched, event):
        assistant_icon = (watched is self.assistant_button and watched.panel_key == 'assistant'
                          or any(watched is entry and entry.panel_key == 'assistant' for entry in self.entries))
        if (assistant_icon and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
                and event.button() == Qt.MouseButton.MiddleButton):
            if event.type() == QEvent.Type.MouseButtonRelease:
                self.assistant_layout_toggle_requested.emit()
            return True
        if (self.gesture_preview_enabled and watched in (self.apps_toggle, self.footer)
                and event.type() == QEvent.Type.ContextMenu):
            menu = QMenu(watched)
            self.add_gesture_preview_actions(menu)
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(event.globalPos())
            return True
        if (self.gesture_preview_enabled and watched in (self.handle, self.apps_toggle, self.footer)
                and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
                and event.button() == Qt.MouseButton.MiddleButton):
            if event.type() == QEvent.Type.MouseButtonRelease:
                self.cycle_gesture_style()
            return True
        if watched is self.apps_toggle:
            if event.type() in (QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
                self.apps_hover_timer.stop()
            elif (event.type() == QEvent.Type.Enter and self.apps_expand_mode == 'hover'
                  and not self.apps_expanded and time.monotonic() >= self.gesture_preview_until):
                # Defer changing the rows until Qt delivers the enter event.
                self.apps_hover_timer.start(0)
        return super().eventFilter(watched, event)

    def open_apps_on_hover(self):
        pointer = QCursor.pos()
        if self.apps_hover_suppressed_position is not None:
            if (pointer - self.apps_hover_suppressed_position).manhattanLength() < 4:
                return
            self.apps_hover_suppressed_position = None
        # A quick downward movement can leave the notch before the deferred open runs.
        landing = self.apps_toggle.rect().adjusted(0, 0, 0, self.STEP)
        if (self.apps_expand_mode == 'hover' and not self.apps_expanded and self.apps_toggle.isVisible()
                and not self.apps_retracting and QApplication.mouseButtons() == Qt.MouseButton.NoButton
                and not self.apps_toggle.isDown() and time.monotonic() >= self.gesture_preview_until
                and landing.contains(self.apps_toggle.mapFromGlobal(pointer))):
            self.toggle_apps()

    def probe_apps_crossing(self, pointer):
        if (self.apps_expand_mode != 'hover' or self.apps_expanded or self.apps_retracting
                or not self.apps_toggle.isVisible() or time.monotonic() < self.gesture_preview_until):
            self.apps_hover_pointer = None
            return
        previous = self.apps_hover_pointer
        self.apps_hover_pointer = pointer
        target = self.apps_toggle.geometry()
        y = target.center().y()
        if (previous is None or not self.entries[self.primary_count - 1].geometry().contains(previous)
                or not previous.y() < y < pointer.y() <= target.bottom() + self.STEP):
            return
        # An abrupt downward pass can skip every mouse position inside the rebaje.
        x = previous.x() + (pointer.x() - previous.x()) * (y - previous.y()) / (pointer.y() - previous.y())
        if target.left() <= x <= target.right() and target.left() <= pointer.x() <= target.right():
            self.apps_hover_timer.start(0)

    def set_apps_expanded(self, expanded):
        self.apps_hover_timer.stop()
        self.apps_hover_pointer = None
        self.apps_leave_at = None
        if self.apps_expanded == expanded:
            return False
        if self.apps_expand_mode == 'hover':
            self.apps_hover_suppressed_position = None if expanded else QCursor.pos()
        self.apps_expanded = expanded
        self.update_apps_toggle()
        return True

    def update_apps_toggle(self):
        self.apps_toggle.gesture_mark = self.apps_expand_mode == 'hover' or self.gesture_preview
        if self.apps_toggle.gesture_mark:
            self.apps_toggle.setAccessibleName('Mostrar aplicaciones')
            self.apps_toggle.setToolTip('Mostrar aplicaciones')
            self.apps_toggle.update()
            return
        if self.apps_expanded:
            label, symbol = 'Ocultar aplicaciones', 'less'
        else:
            label, symbol = 'Mostrar aplicaciones', 'apps'
        self.apps_toggle.setAccessibleName(label)
        self.apps_toggle.setToolTip(label)
        self.apps_toggle.light_icon = tool_icon(symbol, light_background=True)
        self.apps_toggle.setIcon(tool_icon(symbol))

    def cycle_gesture_style(self):
        self.preview_gesture_style((self.gesture_style_index + 1) % len(self.GESTURE_STYLE_NAMES))

    def add_gesture_preview_actions(self, menu):
        menu.addAction('Siguiente diseño', self.cycle_gesture_style)
        for index, name in enumerate(self.GESTURE_STYLE_NAMES):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(index == self.gesture_style_index)
            action.triggered.connect(lambda checked=False, style=index: self.preview_gesture_style(style))

    def preview_gesture_style(self, index):
        self.gesture_style_index = index
        layout_changed = not self.gesture_preview or self.apps_expanded
        self.gesture_preview = True
        self.gesture_preview_until = time.monotonic() + 3.0
        self.apps_hover_timer.stop()
        self.apps_hover_pointer = None
        self.set_apps_expanded(False)
        self.update_apps_toggle()
        if layout_changed:
            self.position_on_edge(animate=False)
        if self.progress < self.ICONS_VISIBLE_AT:
            self.reveal()
        self.leave_at = max(self.leave_at, self.gesture_preview_until)
        self.apps_toggle.repaint()
        self.gesture_style_changed.emit(index)

    def visible_rows(self, slots, *, expanded):
        if slots <= 1:
            return [self.footer]
        if self.gesture_preview and not expanded:
            entries = self.entries[:self.primary_count] if self.group_apps else self.entries
            return entries[:slots - 1] + [self.apps_toggle]
        if self.group_apps and self.primary_count < len(self.entries):
            primary = self.entries[:self.primary_count]
            gesture = self.apps_expand_mode == 'hover' or self.gesture_preview
            if not expanded:
                if len(primary) + 1 >= slots:
                    return primary[:slots - 1] + [self.apps_library]
                return primary + [self.apps_toggle]
            fixed_count = len(primary) + (0 if gesture else 1) + 1
            if fixed_count >= slots:
                return primary[:slots - 2] + [self.apps_library, self.footer]
            secondary = self.entries[self.primary_count:]
            remaining = slots - fixed_count
            if len(secondary) > remaining:
                secondary = secondary[:remaining - 1] + [self.apps_library]
            if gesture:
                return primary + secondary + [self.footer]
            return primary + [self.apps_toggle] + secondary + [self.footer]
        if len(self.entries) >= slots:
            return self.entries[:slots - 2] + [self.apps_library, self.footer]
        return self.entries + [self.footer]

    def position_on_edge(self, *_, animate=False):
        if self._shutting_down:
            return
        self.apps_retracting = []
        self.apps_retract_pointer = None
        screen = self.current_screen()
        if screen is None:
            self.apps_animation.stop()
            return
        area = screen.availableGeometry()
        if area.isEmpty():
            self.apps_animation.stop()
            return
        self.edge_work_area = QRect(area)
        handle_height = DockHandle.height_for_work_area(area.height())
        width = min(self.WIDTH, area.width())
        capsule_width = min(self.CAPSULE_WIDTH, width - self.EDGE_INSET)
        header = (max(1, capsule_width - self.ASSISTANT_WIDTH_REDUCTION)
                  + self.ASSISTANT_GAP + self.ASSISTANT_PAINT_MARGIN)
        self.assistant_space = header if self.assistant_button is not None and area.height() >= header + handle_height else 0
        available = area.height() - self.assistant_space
        slots = max(1, (available - 16) // self.STEP)
        collapsed = self.visible_rows(slots, expanded=False)
        self.handle_work_height = handle_height
        has_toggle = self.apps_toggle in collapsed
        gesture = has_toggle and self.apps_expand_mode == 'hover'
        rows_height = len(collapsed) * self.STEP + 16
        if gesture:
            rows_height -= self.STEP - self.APPS_GESTURE_HEIGHT
        collapsed_height = min(max(handle_height, rows_height), available)
        center_y = max(area.top(), min(area.bottom(), screen.geometry().center().y()))
        first_top = area.top() + self.assistant_space
        top = max(first_top, min(center_y - collapsed_height // 2, area.bottom() + 1 - collapsed_height))
        if has_toggle:
            # Leave room for at least one app or the library without shifting the trigger on open.
            first_app_height = (len(collapsed) + (0 if gesture else 1)) * self.STEP + 16
            top = max(first_top, min(top, area.bottom() + 1 - first_app_height))
        available_height = area.bottom() + 1 - top
        # Keep the toggle and the pinned tools under the pointer as the list grows.
        slots_below = max(1, (available_height - 16) // self.STEP)
        expanded = self.visible_rows(slots_below, expanded=True) if has_toggle else collapsed
        expanded_height = min(max(handle_height, len(expanded) * self.STEP + 16), available_height)
        self.compact_height = collapsed_height
        viewport_top = top - self.assistant_space
        self.handle_center_y = center_y - viewport_top
        self.rows = expanded if self.apps_expanded else collapsed
        height = expanded_height if self.apps_expanded else collapsed_height
        # A native resize reallocates the OpenGL framebuffer and backing store.
        # Reserve the expanded viewport once and animate its visible capsule.
        viewport = QRect(area.right() + 1 - width, viewport_top, width, expanded_height + self.assistant_space)
        if (animate and self.motion_enabled and self.isVisible() and self.progress == 1.0 and
                viewport == self.apps_viewport and height != self.capsule_height):
            if gesture and not self.apps_expanded:
                # Expanded hover order is primary, app rows, then footer.
                self.apps_retracting = expanded[self.primary_count:-1]
                self.apps_retract_pointer = QCursor.pos()
            self.apps_animation.start(self.capsule_height, height)
            return
        self.apps_animation.stop()
        self.apps_viewport = viewport
        if self.geometry() != viewport:
            self.setGeometry(viewport)
        self.align_native_edge()
        self.layer.setGeometry(self.rect())
        self.layer.lower()
        self.set_capsule_height(height)
        if self.panel is not None:
            self.position_panel(self.panel)
        self.capture()

    def set_capsule_height(self, height):
        self.capsule_height = height
        handle_width = min(self.width(), self.HANDLE_WIDTH)
        handle_height = min(self.compact_height, self.handle_work_height)
        handle_y = max(0, min(self.handle_center_y - handle_height // 2, self.height() - handle_height))
        self.handle.setGeometry(self.width() - handle_width, handle_y,
                                handle_width, handle_height)
        self.layout_icons()
        self.layer.update()

    def finish_apps_animation(self):
        self.apps_retracting = []
        self.apps_retract_pointer = None
        self.set_capsule_height(self.apps_animation.target)

    def align_native_edge(self):
        if self.isVisible() and QApplication.platformName() == 'windows':
            align_to_work_area_right(int(self.winId()), math.ceil(self.devicePixelRatioF()))

    def recover_edge(self):
        if self._shutting_down or not self.isVisible():
            return
        screen = self.rightmost_screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if area.isEmpty():
            return
        if self.set_screen(screen) or area != self.edge_work_area:
            self.position_on_edge()
        if self.panel is None and self.pending_panel is None and not self.animation.isActive():
            stalled = self.progress != 0 or self.transition_to != 0
            if stalled or self.handle.isHidden() or self.mask().isEmpty():
                self.reset_to_handle()
            elif not self.hover_probe.isActive():
                self.hover_probe.start()
        if QApplication.platformName() == 'windows':
            origin = screen.geometry().topLeft()
            restore_dock_edge(int(self.winId()), origin.x(), origin.y(),
                              self.apps_viewport.top() - area.top(), screen.devicePixelRatio())

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange and not getattr(self, '_shutting_down', True):
            QTimer.singleShot(0, self, self.position_on_edge)
        return result

    def apply_glass_tone(self, _light):
        self.handle.update()
        for button in (*self.entries, self.footer, self.apps_toggle, self.apps_library):
            button.update()
        if self.assistant_button is not None:
            self.assistant_button.update()

    def is_light(self):
        if self.glass_enabled and self.layer.light is not None:
            return self.layer.light
        return not self.theme_dark

    def set_glass(self, enabled):
        changed = self.glass_enabled != bool(enabled)
        self.glass_enabled = bool(enabled)
        if changed and QApplication.platformName() == 'windows':
            self.layer.setVisible(self.glass_enabled)
        if changed and self.isVisible():
            if self.glass_enabled:
                if self.panel is not None and self.panel_is_presented(self.panel):
                    self.panel.open_animation.stop()
                    self.panel.setWindowOpacity(1.0)
                if self.progress > 0 and not capture_mode():
                    self.glass_timer.start(180)
            elif not self.glass_enabled:
                self.glass_timer.stop()
                self.stop_capture()
                if self.panel is not None:
                    self.panel.capture_enabled = self.panel.prepare_layer(False)

    def set_motion_enabled(self, enabled):
        if self.motion_enabled == enabled:
            return
        self.motion_enabled = enabled
        if not enabled:
            if self.apps_animation.running:
                self.position_on_edge()
            self.layer.frame_animation.stop()
            self.layer.set_glass_mix(1.0)
            if self.panel is not None and self.panel_is_presented(self.panel):
                self.panel.layer.frame_animation.stop()
                self.panel.layer.set_glass_mix(1.0)
                self.panel.open_animation.stop()
                self.panel.setWindowOpacity(1.0)
                self.panel.settle_resize()
            if self.animation.isActive():
                self.update_dock()

    def ensure_backdrop(self):
        retry_in = self.capture_retry_at - time.monotonic()
        if retry_in > 0:
            if self.progress > 0 or self.transition_to > 0:
                self.glass_timer.start(max(20, math.ceil(retry_in * 1000)))
            return False
        if not apply_capture_affinity(self, live=True):
            if self.backdrop is not None:
                self.stop_capture()
            return False
        if self.backdrop is None:
            try:
                self.backdrop = DockBackdropCapture()
            except (OSError, RuntimeError):
                apply_capture_affinity(self, live=False)
                return False
        return True

    def prepare_layer(self):
        if (self._shutting_down or capture_mode() or not self.isVisible() or
                (self.progress < 1.0 and self.transition_to <= 0)):
            return
        full = self.glass_enabled and not self.background_low_power and not energy_saver_active()
        if full and (self.backdrop is None or self.layer.frame is None):
            self.layer.show()
            self.layer.lower()
            if self.layer.isValid() and not self.layer.error:
                self.ensure_backdrop()
            elif self.backdrop is not None:
                self.stop_capture()
        if not full and self.backdrop is not None:
            self.stop_capture(keep_tone=True, keep_lens=True)
        if self.panel is not None:
            self.panel.capture_enabled = self.panel.prepare_layer(full and self.backdrop is not None)
        if full and self.backdrop is not None and not self.capture_timer.isActive():
            self.capture_timer.start(self.capture_interval())
            self.capture()
        self.set_capture_folded(False)

    def panel_is_presented(self, panel):
        return (self.fold_for_panel is not panel and
                (self.opening_glass is None or self.opening_glass.owner is not panel))

    def cancel_panel_fold(self):
        fold, self.panel_fold = self.panel_fold, None
        self.fold_for_panel = None
        if fold is not None:
            fold.animation.stop()
            fold.close()
            fold.deleteLater()

    def animate_panel(self, panel, *, opening, elapsed_ms=0):
        if (QApplication.platformName() != 'windows' or not self.motion_enabled or
                capture_mode() or not panel.using_glass or not panel.isVisible()):
            return False
        if not opening and not self.panel_is_presented(panel):
            self.cancel_panel_fold()
            return False
        self.cancel_panel_fold()
        duration = max(80, min(FOLD_OPEN_MS, 220 - elapsed_ms)) if opening else FOLD_CLOSE_MS
        fold = self.make_panel_fold(panel, duration)
        self.panel_fold = fold
        self.fold_for_panel = panel if opening else None
        generation = panel.content_generation

        def present():
            if fold is not self.panel_fold:
                return
            self.cancel_panel_fold()
            if opening and self.panel is panel and panel.content_generation == generation:
                panel.show_panel()

        fold.animation.finished.connect(present)
        if fold.start(opening):
            return True
        self.cancel_panel_fold()
        return False

    def make_panel_fold(self, panel, duration):
        anchor = self.panel_anchor(panel.key)
        rail = self.optic_rect()
        y = anchor.mapTo(self, anchor.rect().center()).y()
        origin = self.mapToGlobal(QPoint(round(rail.right()) - 5, y))
        rail_edge = self.mapToGlobal(QPoint(round(rail.left()), y)).x()
        return PanelFold(panel, origin, rail_edge, duration=duration)

    def stop_capture(self, *, keep_tone=False, keep_lens=False):
        self.glass_idle_timer.stop()
        self.capture_timer.stop()
        self.capture_pacing.reset()
        self.opening_sample_token = None
        self.opening_sample_deadline = 0.0
        self.late_opening_frame = False
        source, self.opening_source = self.opening_source, None
        if source is not None:
            source.close()
        if self.backdrop is not None:
            if keep_lens and getattr(self.backdrop, 'lens', None) is not None:
                self.backdrop.submit((None, None))
            else:
                self.backdrop.close()
                self.backdrop = None
        self.using_glass = False
        self.layer.clear_frame(keep_tone=keep_tone)
        self._capture_folded = self.progress < 1.0
        apply_capture_affinity(self, live=False)
        if self.panel is not None and (self.panel.capture_enabled or self.panel.using_glass):
            self.panel.prepare_layer(False)
        self.apply_glass_tone(True)
        self.update()
        if self.opening_glass is not None:
            self.reset_opening_tone(self.opening_glass.owner)
            self.finish_opening_glass()

    def schedule_idle_capture(self):
        if self.progress or self.transition_to or self.opening_glass is not None:
            return
        if self.backdrop is not None and getattr(self.backdrop, 'lens', None) is not None:
            # A moving bubble must not keep reading the folded dock or its old panel.
            self.backdrop.submit((None, None))
        if self.backdrop is not None or self.opening_source is not None:
            self.glass_idle_timer.start(self.CAPTURE_IDLE_MS)

    def release_idle_capture(self):
        if self.progress == self.transition_to == 0 and self.opening_glass is None:
            if self.backdrop is not None or self.opening_source is not None:
                self.stop_capture(keep_tone=True, keep_lens=True)

    def panel_shell(self):
        if self.panel_window is None:
            self.panel_window = AttachedPanel(self)
            token = object()
            self.panel_window_token = token
            dock_ref = weakref.ref(self)

            def panel_destroyed(*_):
                dock = dock_ref()
                if dock is not None and qobject_is_valid(dock):
                    dock.attached_panel_destroyed(token)

            self.panel_window.destroyed.connect(panel_destroyed)
            self.destroyed.connect(self.panel_window.deleteLater)
        return self.panel_window

    def attached_panel_destroyed(self, token):
        if token is not self.panel_window_token:
            return
        panel = self.panel_window
        self.panel_window = None
        self.panel_window_token = None
        if panel is not None and self.panel is panel:
            self.panel_closed(panel)
        if (not self._shutting_down and not self.navigation_busy and self.pending_panel is not None and
                self.isVisible() and not self.pending_open_timer.isActive()):
            self.pending_open_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.align_native_edge()
        # The window plugin can still apply its initial DPI-rounded geometry after showEvent.
        QTimer.singleShot(0, self, self.align_native_edge)
        apply_capture_affinity(self)
        self.edge_check.start()
        if self.progress == 0:
            self.hover_probe.start()

    def hideEvent(self, event):
        self.cancel_panel_fold()
        self.glass_timer.stop()
        self.hover_probe.stop()
        self.edge_check.stop()
        if self.panel is not None:
            self.panel.close()
        self.sync_mouse_press()
        self.stop_capture()
        self.reset_to_handle()
        super().hideEvent(event)

    def reset_for_reopen(self):
        """Clear transient interaction and capture state before showing the dock again."""
        for timer in (self.animation, self.hover_timer, self.hover_probe, self.pending_open_timer,
                      self.capture_timer, self.glass_timer, self.glass_idle_timer):
            timer.stop()
        if self.panel is not None:
            self.panel.close()
        self.sync_mouse_press()
        self.cancel_pending_panel()
        self.stop_capture()
        self.leave_at = 0.0
        self.transition_tick = time.monotonic()
        self.transition_elapsed = self.transition_from = self.transition_to = self.progress = 0.0
        self.hover_blocked = False
        if self.set_apps_expanded(False) or self.apps_animation.running:
            self.position_on_edge()
        self.layer.setVisible(self.glass_enabled and QApplication.platformName() == 'windows')
        self.set_capture_folded(True)
        self.layout_icons()
        self.layer.update()
        self.update()

    def shutdown(self):
        if self._shutting_down:
            return
        self._shutting_down = True
        self.edge_check.stop()
        self.apps_hover_timer.stop()
        self.apps_animation.stop()
        self.navigation_generation += 1
        capture = self.backdrop
        opening_capture = self.opening_source
        self.close()
        for timer in (self.animation, self.hover_timer, self.hover_probe, self.pending_open_timer,
                      self.capture_timer, self.glass_timer, self.glass_idle_timer):
            timer.stop()
        if self.panel is not None:
            self.panel.close()
        self.panel_mouse_press.stop()
        self.cancel_pending_panel(invalidate=False)
        self.stop_capture()
        self.layer.hide()
        if capture is not None:
            capture.thread.join(timeout=2)
        if opening_capture is not None:
            opening_capture.thread.join(timeout=2)
        if self.panel_window is not None:
            self.panel_window.deleteLater()
            self.panel_window = None
            self.panel_window_token = None

    def reset_to_handle(self):
        self.opening_glass = None
        self.animation.stop()
        self.animation_pacing.reset()
        self.hover_timer.stop()
        self.capture_timer.stop()
        self.capture_pacing.reset()
        self.glass_timer.stop()
        self.cancel_pending_panel()
        self.leave_at = self.transition_to = self.progress = 0.0
        self.schedule_idle_capture()
        if self.set_apps_expanded(False) or self.apps_animation.running:
            self.position_on_edge()
        self.hover_blocked = self.pointer_over_dock()
        if self.isVisible():
            self.hover_probe.start()
        self.layout_icons()
        self.layer.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.probe_hover()

    def probe_hover(self):
        if not self.isVisible() or self.progress != 0 or self.transition_to != 0:
            return
        position = self.mapFromGlobal(QCursor.pos())
        near = self.handle.geometry().adjusted(-160, -110, 160, 110).contains(position)
        idle = self.HOVER_SAVER_PROBE_MS if self.background_low_power else self.HOVER_IDLE_PROBE_MS
        interval = self.HOVER_PROBE_MS if near else idle
        if self.hover_probe.interval() != interval:
            self.hover_probe.setInterval(interval)
        if not near or not self.pointer_over_dock():
            self.hover_blocked = False
            if self.hover_timer.isActive() or self.opening_glass is not None:
                self.cancel_hover_opening()
        elif (not self.hover_blocked and not self.hover_timer.isActive() and
              self.opening_glass is None):
            self.hover_timer.start(self.HOVER_DELAY_MS)
            self.prefetch_dock_glass()

    def pointer_over_dock(self):
        point = self.mapFromGlobal(QCursor.pos())
        if self.mask().contains(point):
            return True
        circle = self.assistant_rect()
        return (not circle.isEmpty() and circle.left() <= point.x() <= circle.right()
                and circle.bottom() <= point.y() <= self.material_rect().top())

    def pointer_in_left_margin(self, pointer):
        if self.progress <= 0 or self.transition_to <= 0:
            return False
        point = self.mapFromGlobal(pointer)
        return self.mask().contains(point + QPoint(self.LEFT_KEEP_OPEN_MARGIN, 0))

    def confirm_hover(self):
        if self.isVisible() and not self.hover_blocked and self.pointer_over_dock():
            self.reveal(hover=True)

    def cancel_hover_opening(self):
        self.hover_timer.stop()
        opening = self.opening_glass
        if (opening is not None and opening.owner is self and
                (opening.hover is None or (opening.hover and self.progress == self.transition_to == 0))):
            self.opening_glass = None
            self.capture_timer.stop()
            self.schedule_idle_capture()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.pointer_over_dock():
            return
        self.hover_blocked = False
        self.cancel_hover_opening()
        interval = frame_interval(display_period(self.current_screen()))
        if self.animation.isActive():
            if self.animation.interval() > interval:
                self.animation.setInterval(interval)
        elif (self.progress > 0 or self.transition_to > 0 or self.panel is not None or
              self.pending_panel is not None):
            self.animation.start(interval)

    def can_capture_opening(self):
        return (QApplication.platformName() == 'windows' and self.glass_enabled and
                not self.background_low_power and not capture_mode() and not energy_saver_active())

    def set_background_power(self, saving):
        if self.background_low_power == saving:
            return
        self.background_low_power = saving
        if saving:
            self.glass_timer.stop()
            self.stop_capture(keep_tone=True, keep_lens=True)
        else:
            self.prepare_layer()
        self.probe_hover()

    def prefetch_dock_glass(self):
        if not self.can_capture_opening() or not self.layer.isValid() or self.layer.error:
            return
        if self.ensure_backdrop():
            self.begin_opening_glass(self)

    def begin_opening_glass(self, owner):
        self.glass_idle_timer.stop()
        now = time.monotonic()
        self.opening_glass = OpeningGlass(owner, now + self.OPENING_CAPTURE_SECONDS, now)
        if self.opening_source is not None and self.opening_source.error is not None:
            self.opening_source.close()
            self.opening_source = None
        if self.opening_source is None:
            try:
                self.opening_source = WindowBackdropCapture(reduced=True)
            except (OSError, RuntimeError):
                self.reset_opening_tone(owner)
                self.opening_glass.ready = True
                return
        if owner is not self:
            rail = client_bounds(int(self.winId()))
            if rail is not None:
                scale = self.devicePixelRatioF()
                area = (rail[0] + round(owner.x() * scale) - round(self.x() * scale),
                        rail[1] + round(owner.y() * scale) - round(self.y() * scale),
                        math.ceil(owner.width() * scale), math.ceil(owner.height() * scale))
                self.request_opening_sample(self.opening_glass, area, staged=True)

    def reveal(self, *, hover=False):
        if self._shutting_down or not self.isVisible():
            return
        self.hover_timer.stop()
        opening = self.opening_glass
        if opening is not None and opening.owner is self and opening.hover is not None:
            if not hover:
                opening.hover = False
            return
        if self.progress == self.transition_to == 0:
            if self.opening_glass is None:
                self.prefetch_dock_glass()
            opening = self.opening_glass
            if opening is not None and opening.owner is self:
                opening.hover = hover
                if opening.ready:
                    self.reset_opening_tone(self)
                    self.finish_opening_glass()
                    self.reveal_now()
                else:
                    # Prefetch warms the worker. Only sample once opening is confirmed.
                    opening.deadline = time.monotonic() + self.OPENING_CAPTURE_SECONDS
                    self.reset_opening_tone(self)
                    self.late_opening_frame = True
                    self.capture_timer.start(self.OPENING_POLL_MS)
                    self.watch_opening_deadline(opening)
                    self.reveal_now()
                    self.capture()
                return
            self.reset_opening_tone(self)
        self.reveal_now()

    def reveal_now(self):
        self.hover_probe.stop()
        self.hover_blocked = False
        self.glass_idle_timer.stop()
        self.leave_at = time.monotonic() + self.HIDE_DELAY
        self.update_dock()
        if (self.opening_glass is None and self.transition_to > 0 and self.glass_enabled and not capture_mode() and
                not self.background_low_power and not energy_saver_active()):
            self.prepare_layer()
        if (self.progress == 1.0 and self.glass_enabled and not capture_mode() and
                not self.capture_timer.isActive() and not self.glass_timer.isActive()):
            self.glass_timer.start(24)

    def update_dock(self):
        if self._shutting_down or not self.isVisible():
            return
        now = time.monotonic()
        pointer = QCursor.pos()
        if (self.apps_hover_suppressed_position is not None and
                (pointer - self.apps_hover_suppressed_position).manhattanLength() >= 4):
            self.apps_hover_suppressed_position = None
            if (self.apps_expand_mode == 'hover' and not self.apps_expanded and self.apps_toggle.isVisible()
                    and not self.apps_retracting
                    and self.apps_toggle.rect().contains(self.apps_toggle.mapFromGlobal(pointer))):
                self.apps_hover_timer.start(0)
        self.probe_apps_crossing(self.mapFromGlobal(pointer))
        over_dock = self.pointer_over_dock() or self.pointer_in_left_margin(pointer)
        if self.transition_to == 0:
            if self.progress == 0 and self.hover_blocked:
                over_dock = False
            elif (self.progress > 0 and self.fold_pointer is not None and
                  (pointer - self.fold_pointer).manhattanLength() < 4):
                over_dock = False
        if over_dock:
            self.leave_at = now + self.HIDE_DELAY
        if self.panel is not None and self.panel.dismiss_if_idle(now, pointer, over_dock):
            return
        self.update_apps_hover(now)
        opening = self.opening_glass
        dock_opening = opening is not None and opening.owner is self
        keep_open = (now < self.gesture_preview_until or (capture_mode() and self.transition_to > 0) or
                     (dock_opening and opening.hover is False))
        group_open = self.apps_expand_mode == 'hover' and (self.apps_expanded or self.apps_animation.running)
        target = float(self.panel is not None or self.pending_panel is not None or now < self.leave_at
                       or keep_open or group_open)
        previous = self.progress
        period = None
        if self.transition_to != target:
            self.fold_pointer = None if target else pointer
            self.transition_tick = now
            self.transition_elapsed = 0.0
            self.transition_from = previous
            self.transition_to = target
        if self.motion_enabled and previous != target:
            period = display_period(self.current_screen())
            distance = abs(target - self.transition_from)
            duration = (.18 if target else .16) * max(.45, distance)
            # Event-loop stalls must not consume unseen frames of the transition.
            self.transition_elapsed += min(now - self.transition_tick, max(self.MAX_TRANSITION_STEP, period))
            self.transition_tick = now
            t = min(1.0, self.transition_elapsed / duration)
            self.progress = self.transition_from + (target - self.transition_from) * t * t * (3 - 2 * t)
        else:
            self.progress = target
        if self.progress != previous:
            self.layout_icons()
            if self.glass_enabled and self.layer.isVisible():
                self.layer.update()
            if self.progress == 1.0 and self.glass_enabled and not dock_opening and not capture_mode():
                # Let the final frame of the reveal paint before resuming capture.
                self.glass_timer.start(24)
        if self.progress == 0.0 and not target:
            if dock_opening:
                self.cancel_hover_opening()
            if previous > 0.0:
                self.hover_blocked = self.pointer_over_dock()
            if self.set_apps_expanded(False) or self.apps_animation.running:
                self.position_on_edge()
            self.animation.stop()
            self.animation_pacing.reset()
            if not self.hover_probe.isActive():
                self.hover_probe.start()
            self.capture_timer.stop()
            self.capture_pacing.reset()
            self.glass_timer.stop()
            self.schedule_idle_capture()
        else:
            waiting_to_hide = not over_dock and self.panel is None
            if self.progress != target:
                interval = self.animation_pacing.next_interval(period, now)
            else:
                self.animation_pacing.reset()
                interval = 10 if waiting_to_hide else 45
            if self.animation.interval() != interval:
                self.animation.setInterval(interval)
            if not self.animation.isActive():
                self.animation.start(interval)
        if (self.pending_panel is not None and not dock_opening and self.progress > self.ICONS_VISIBLE_AT and
                not self.pending_open_timer.isActive()):
            self.pending_open_timer.start(0)

    def update_apps_hover(self, now):
        if self.apps_expand_mode != 'hover' or not (self.apps_expanded or self.apps_retracting):
            return
        if self.apps_expanded and self.apps_animation.running:
            return
        panel_key = self.panel.key if self.panel is not None else None
        next_key = self.pending_panel[0] if self.pending_panel is not None else self.navigation_key
        if self.apps_expanded and any(entry.panel_key is not None and entry.panel_key in (panel_key, next_key)
                                      for entry in self.entries[self.primary_count:]):
            # Hover only controls discovery. Keep the launching row while its panel is open.
            self.apps_leave_at = None
            return
        position = QCursor.pos()
        pointer = self.mapFromGlobal(position)
        # Settings now sits below the expanded list, so track the visible list bounds
        # instead of assuming app rows are below the footer.
        app_buttons = (*self.entries[self.primary_count:], self.apps_library, self.footer,
                       *self.apps_retracting)
        visible_rects = [button.geometry() for button in app_buttons if button.isVisible()]
        apps_rect = None
        for rect in visible_rects:
            apps_rect = QRect(rect) if apps_rect is None else apps_rect.united(rect)
        over_apps = (apps_rect is not None and apps_rect.contains(pointer)
                     and self.optic_rect().contains(QPointF(pointer)) and self.mask().contains(pointer))
        if over_apps:
            self.apps_leave_at = None
            # Moving geometry can put an outgoing row under a stationary
            # pointer. Only a new pointer movement should reverse the fold.
            if self.apps_retracting and (position - self.apps_retract_pointer).manhattanLength() >= 3:
                self.set_apps_expanded(True)
                self.position_on_edge(animate=True)
        elif self.apps_expanded:
            if self.apps_leave_at is None:
                self.apps_leave_at = now + self.APPS_LEAVE_DELAY
            elif now >= self.apps_leave_at:
                self.collapse_apps()

    def open_pending_panel(self):
        if self.navigation_busy:
            return
        request = self.pending_panel
        generation = self.pending_panel_generation
        if request is None:
            return
        if (generation is None or not self.navigation_is_current(generation) or
                not self.isVisible()):
            self.clear_pending_panel()
            return
        if (self.progress <= self.ICONS_VISIBLE_AT or
                (self.opening_glass is not None and self.opening_glass.owner is self)):
            return
        if self.panel is not None and self.panel.key == request[0]:
            self.clear_pending_panel()
            return
        if not self.begin_navigation_transition(request[0]):
            return
        try:
            if self.panel is not None:
                previous = self.panel
                previous.close()
                if not self.navigation_is_current(generation) or self.panel is previous:
                    return
            if (self.pending_panel is not request or
                    self.pending_panel_generation != generation or
                    not self.navigation_is_current(generation)):
                return
            self.clear_pending_panel()
            self._mount_panel_request(*request, generation)
        finally:
            self.finish_navigation_transition()

    def navigation_is_current(self, generation):
        return (qobject_is_valid(self) and not self._shutting_down and
                generation == self.navigation_generation)

    def begin_navigation_transition(self, key):
        if self._shutting_down or self.navigation_busy:
            return False
        self.navigation_busy = True
        self.navigation_key = key
        return True

    def begin_panel_close(self):
        if self.navigation_busy or self._shutting_down:
            return False
        # Closing an open panel is itself a navigation intent. It invalidates
        # deferred work such as a pending UI rebuild that might reopen it.
        self.navigation_generation += 1
        self.clear_pending_panel()
        return self.begin_navigation_transition(None)

    def finish_navigation_transition(self):
        self.navigation_busy = False
        self.navigation_key = None
        if self._shutting_down or self.pending_panel is None:
            return
        if self.progress <= self.ICONS_VISIBLE_AT:
            self.reveal()
        elif not self.pending_open_timer.isActive():
            self.pending_open_timer.start(0)

    def clear_pending_panel(self):
        self.pending_open_timer.stop()
        self.pending_panel = None
        self.pending_panel_generation = None

    def cancel_pending_panel(self, *, invalidate=True):
        if invalidate:
            self.navigation_generation += 1
        self.clear_pending_panel()

    def set_capture_folded(self, folded):
        if self._capture_folded != folded:
            self._capture_folded = folded
            if self.isVisible() and not getattr(self, '_capture_live', False):
                apply_capture_affinity(self)

    def layout_icons(self):
        folded = self.progress < self.HANDLE_FADE_END
        self.set_capture_folded(self.progress < 1.0)
        rows = self.rows
        if self.apps_retracting:
            rows = rows[:-1] + self.apps_retracting + [self.apps_toggle]
        icons_visible = self.progress > self.ICONS_VISIBLE_AT
        self.refresh_handle()
        handle_hit = self.handle.hit_region()
        if self.handle.mask() != handle_hit:
            self.handle.setMask(handle_hit)
        if folded:
            self.handle.raise_()
        for button in (*self.entries, self.apps_toggle, self.apps_library, self.footer):
            if button not in rows:
                button.hide()
        outline = QPainterPath()
        rect = self.material_rect() if self.progress > self.GLASS_OPACITY_START else self.optic_rect()
        radius = min(self.CORNER_RADIUS, rect.width() / 2) + 1
        outline.addRoundedRect(rect.adjusted(-1, -1, 1, 1), radius, radius)
        region = QRegion(outline.toFillPolygon().toPolygon()).intersected(QRegion(self.rect()))
        size = min(self.DIAMETER, self.width(), self.capsule_height)
        capsule_width = min(self.CAPSULE_WIDTH, rect.right())
        x = max(0, round(rect.right() - (capsule_width + size) / 2))
        footer_moving = (self.apps_animation.running and self.apps_expand_mode == 'click'
                         and self.apps_toggle in rows)
        capsule_bottom = self.capsule_height + self.assistant_space
        footer_y = capsule_bottom - size - (self.STEP - size) // 2 - 8
        self.footer.setEnabled(not footer_moving)
        for index, button in enumerate(rows):
            retiring = button in self.apps_retracting
            if button is not self.footer:
                button.setEnabled(not retiring)
            y = round(self.assistant_space + 8 + index * self.STEP + (self.STEP - size) / 2)
            row_lift = (self.LOWER_ROW_LIFT
                        if not button.gesture_mark and y + size / 2 > self.handle_center_y else 0)
            y -= row_lift
            if footer_moving and button is self.footer:
                y = max(0, footer_y - row_lift)
            elif len(rows) == 1:
                y = min(y, capsule_bottom - size)
            height = size
            if button.gesture_mark:
                # Use the existing bottom padding as part of the gesture target.
                anchor = next((candidate for candidate in reversed(rows[:index])
                               if not candidate.gesture_mark), self.footer)
                y = anchor.geometry().bottom() + 2
                height = max(1, self.assistant_space + self.compact_height - y - 3)
            button.setGeometry(x, y, size, height)
            button.row_opacity = 1.0
            if button.gesture_mark and self.apps_animation.running:
                button.row_opacity = max(0.0, 1 - (self.capsule_height - self.compact_height) / 12)
            elif retiring or (self.apps_animation.running and self.apps_expand_mode == 'hover' and self.apps_expanded
                              and index > self.primary_count):
                room = capsule_bottom - button.geometry().bottom() - 1
                button.row_opacity = min(1.0, max(0.0, room / 8))
            visible = (icons_visible and button.geometry().bottom() < capsule_bottom and
                       button.row_opacity > 0 and region.contains(button.geometry().center()))
            if footer_moving and button is not self.footer and button.geometry().bottom() >= footer_y:
                visible = False
            button.setVisible(visible)
            if visible and folded:
                button.raise_()
            button.update()
        # The hover probe uses this region even where the window paints nothing.
        hit_region = region.united(handle_hit.translated(self.handle.pos()))
        if self.assistant_button is not None:
            circle = self.assistant_rect()
            self.assistant_button.setVisible(not circle.isEmpty())
            if not circle.isEmpty():
                geometry = circle.toRect()
                self.assistant_button.setGeometry(geometry)
                self.assistant_button.raise_()
                self.assistant_button.update()
                margin = self.ASSISTANT_PAINT_MARGIN
                mask_rect = circle.adjusted(-margin, -margin, margin, margin).toAlignedRect()
                hit_region = hit_region.united(QRegion(mask_rect, QRegion.RegionType.Ellipse))
        if self.mask() != hit_region:
            self.setMask(hit_region)
        if not self.using_glass:
            self.update()

    def handle_opacity(self):
        opacity = 1 - min(1.0, self.progress / self.HANDLE_OPACITY_END)
        if self.late_opening_frame:
            glass_mix = self.layer.glass_mix if self.layer.frame is not None else 0.0
            opacity = max(opacity, 1 - glass_mix)
        return opacity

    def refresh_handle(self):
        self.handle.setVisible(self.progress < self.HANDLE_FADE_END or self.handle_opacity() > 0)
        self.handle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                                 self.progress > self.ICONS_VISIBLE_AT and
                                 not (self.late_opening_frame and self.layer.frame is None))
        if self.late_opening_frame and self.handle_opacity() > 0:
            self.handle.raise_()
        self.handle.update()

    def optic_rect(self):
        shape = min(1.0, self.progress / .84)
        right = max(1, self.width() - self.EDGE_INSET)
        width = min(right, 18 + (self.CAPSULE_WIDTH - 18) * shape)
        folded_height = min(42, self.compact_height)
        height = folded_height + max(0, self.capsule_height - 4 - folded_height) * shape
        anchor = self.assistant_space + self.capsule_height / 2
        center = self.handle_center_y + (anchor - self.handle_center_y) * shape
        return QRectF(right - width, center - height / 2, width, height)

    def assistant_rect(self):
        if self.assistant_button is None or not self.assistant_space or self.progress <= self.ICONS_VISIBLE_AT:
            return QRectF()
        body = self.material_rect()
        size = max(1.0, body.width() - self.ASSISTANT_WIDTH_REDUCTION)
        return QRectF(body.center().x() - size / 2, self.assistant_space - self.ASSISTANT_GAP - size, size, size)

    def assistant_opacity(self):
        t = max(0.0, min(1.0, (self.progress - self.ICONS_VISIBLE_AT) / (1.0 - self.ICONS_VISIBLE_AT)))
        return t * t * (3 - 2 * t) * self.glass_opacity()

    def material_rect(self):
        rect = self.optic_rect()
        if self.glass_enabled:
            # Fade the full width together instead of sweeping across the backdrop.
            rect.setLeft(max(0.0, rect.right() - self.CAPSULE_WIDTH))
        return rect

    def glass_opacity(self):
        # Keep the hit area visually empty while the arrow starts to move.
        t = max(0.0, min(1.0, (self.progress - self.GLASS_OPACITY_START) /
                             (.84 - self.GLASS_OPACITY_START)))
        opacity = t * t * (3 - 2 * t)
        if self.late_opening_frame:
            return opacity * self.layer.glass_mix if self.layer.frame is not None else 0.0
        return opacity

    def paintEvent(self, event):
        opacity = self.glass_opacity()
        if opacity == 0 or (self.glass_enabled and self.layer.isVisible()
                            and self.layer.isValid() and self.layer.error is None and self.layer.program is not None):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(opacity)
        rect = self.material_rect()
        if self.glass_enabled:
            frost = QLinearGradient(rect.topLeft(), rect.topRight())
            dark = not self.is_light()
            near, far = ((52, 52, 52), (30, 30, 30)) if dark else ((220, 220, 220), (194, 194, 194))
            frost.setColorAt(0, QColor(*near, round(120 - 120 * self.transparency)))
            frost.setColorAt(1, QColor(*far, round(76 - 90 * self.transparency)))
            painter.setPen(QPen(QColor(199, 199, 199, 150), 1))
            painter.setBrush(frost)
        else:
            painter.setPen(QPen(QColor('#757575' if self.theme_dark else '#a4a4a4'), 1))
            painter.setBrush(QColor('#2b2b2b' if self.theme_dark else '#f7f7f7'))
        radius = min(self.CORNER_RADIUS, rect.width() / 2)
        painter.drawRoundedRect(rect, radius, radius)
        circle = self.assistant_rect()
        if not circle.isEmpty():
            painter.setOpacity(self.assistant_opacity())
            painter.drawEllipse(circle)

    def capture_interval(self):
        if self.opening_glass is not None:
            return self.OPENING_POLL_MS
        if self.progress == 1.0 and self.backdrop.backend == 'dxgi':
            return self.capture_pacing.next_interval(display_period(self.current_screen()), time.monotonic())
        self.capture_pacing.reset()
        return 33

    def refresh_capture(self):
        if self.backdrop is None:
            return
        interval = self.capture_interval()
        if self.capture_timer.interval() != interval:
            self.capture_timer.setInterval(interval)
        self.capture()

    def recover_capture(self):
        self.capture_retry_at = time.monotonic() + 1.0
        self.stop_capture(keep_tone=True)
        if self.isVisible() and (self.transition_to > 0 or self.progress == 1):
            self.glass_timer.start(1000)

    def watch_opening_deadline(self, opening):
        delay = max(1, math.ceil((opening.deadline - time.monotonic()) * 1000))
        QTimer.singleShot(delay, self, lambda: self.expire_opening(opening))

    def expire_opening(self, opening):
        if self.opening_glass is not opening:
            return
        if time.monotonic() < opening.deadline:
            self.watch_opening_deadline(opening)
            return
        self.capture()
        if self.opening_glass is opening:
            self.recover_capture()

    def capture(self):
        worker = self.backdrop
        if worker is None:
            return
        if isinstance(getattr(worker, 'error', None), str):
            self.recover_capture()
            return
        panel = self.panel if self.panel is not None and self.panel.capture_enabled else None
        bounds = (client_bounds(int(self.winId())),
                  (panel.capture_tile or client_bounds(int(panel.winId()))) if panel else None)
        opening = self.opening_glass
        if opening is not None and not opening.ready:
            if opening.owner is self and opening.hover is None:
                return
            if opening.owner is not self and panel is not opening.owner:
                return
            self.poll_opening_glass(opening, worker, bounds)
            return
        if self.opening_sample_token is not None:
            result = getattr(worker, 'opening_latest', None)
            if not isinstance(result, tuple) or result[0] is not self.opening_sample_token:
                if time.monotonic() >= self.opening_sample_deadline:
                    self.recover_capture()
                return
            self.opening_sample_token = None
        for owner, area, (captured, frame) in zip((self, panel), bounds, worker.latest or ()):
            if self.backdrop is not worker or (owner is panel and self.panel is not panel):
                break
            if owner is None or captured != area or frame is None or frame.isNull():
                continue
            if owner is self and self.progress == 0 and self.transition_to <= 0:
                continue
            late_opening = owner is self and self.late_opening_frame and not self.using_glass
            if owner is self and self.progress != self.transition_to and not late_opening:
                continue
            if owner is self and self.late_opening_frame and self.layer.frame_animation.running:
                continue
            layer = owner.layer
            if captured == layer.frame_bounds and frame is layer.frame:
                layer.pending_tone_since = None
                if owner is panel:
                    panel.start_pending_resize()
                continue
            first_frame = not owner.using_glass
            previous_light = self.is_light() if owner is self else not owner.dark
            if layer.set_frame(frame, captured, notify_parent=not first_frame, stabilize=True) is None:
                continue
            if first_frame:
                owner.using_glass = True
                owner.apply_glass_tone(layer.light)
                if self.motion_enabled and (late_opening or previous_light == layer.light):
                    layer.frame_animation.start(0.0, 1.0)
                if late_opening:
                    self.refresh_handle()
                owner.update()
            if owner is panel:
                panel.seeded_light = None
                panel.start_pending_resize()
        if self.backdrop is worker:
            worker.submit(bounds)

    def reset_opening_tone(self, owner):
        if owner is self:
            self.late_opening_frame = False
        owner.layer.clear_frame()
        owner.using_glass = False
        if owner is not self:
            owner.seeded_light = None
        owner.apply_glass_tone(None)

    def request_opening_sample(self, opening, area, *, staged=False):
        if area is not None and area != opening.bounds:
            opening.bounds = area
            opening.token = object()
            height = (self.assistant_space + self.compact_height) / max(1, self.layer.height()) if opening.owner is self else 1.0
            self.opening_source.submit(int(opening.owner.winId()), opening=opening.token,
                                       deadline=opening.deadline, sample_height=height,
                                       staged_bounds=area if staged else None)

    def poll_opening_glass(self, opening, worker, bounds):
        owner = opening.owner
        index = 0 if owner is self else 1
        source = self.opening_source
        self.request_opening_sample(opening, bounds[index])
        result = source.opening_latest
        captured = frame = None
        if (opening.token is not None and isinstance(result, tuple) and
                result[0] is opening.token and bounds[index] == opening.bounds):
            _, captured, frame = result[1]
        if captured == bounds[index] and frame is not None and not frame.isNull():
            self.reset_opening_tone(owner)
            owner.layer.set_frame(frame, captured, notify_parent=False)
            owner.using_glass = True
            owner.apply_glass_tone(owner.layer.light)
        elif source.error is not None or time.monotonic() >= opening.deadline:
            self.reset_opening_tone(owner)
            # Let the arrow move, but keep the material clear until a fresh handoff arrives.
            if owner is self:
                self.late_opening_frame = opening.token is not None
        else:
            return
        if opening.token is not None:
            # A DXGI read already in flight may still publish the previous
            # texture. Ignore it until the regular capture has crossed this opening.
            self.opening_sample_token = opening.token
            self.opening_sample_deadline = time.monotonic() + 1.0
            worker.submit(bounds, opening=opening.token)
        opening.ready = True
        self.finish_opening_glass()

    def finish_opening_glass(self):
        opening, self.opening_glass = self.opening_glass, None
        if self._shutting_down or not self.isVisible():
            return
        if opening.owner is self:
            self.refresh_handle()
            if opening.hover is False:
                self.leave_at = time.monotonic() + self.HIDE_DELAY
            if self.pending_panel is not None and self.progress > self.ICONS_VISIBLE_AT:
                self.pending_open_timer.start(0)
        elif self.panel is opening.owner and not self.panel.closing:
            elapsed_ms = round((time.monotonic() - opening.started) * 1000)
            if not self.animate_panel(self.panel, opening=True, elapsed_ms=elapsed_ms):
                self.panel.show_panel()

    def update_capture_mode(self):
        if not self.isVisible():
            return
        if capture_mode():
            self.glass_timer.stop()
            self.stop_capture()
            if self.panel is not None:
                self.panel.capture_enabled = self.panel.prepare_layer(False)
        elif self.progress > 0 or self.panel is not None:
            self.update_dock()
            self.prepare_layer()

    def excluded_glass_windows(self):
        if self.backdrop is None or not self.isVisible():
            return ()
        if self.panel is not None and self.panel.capture_enabled and self.panel.isVisible():
            return self, self.panel
        return (self,)

    def lens_snapshot(self, window, area):
        """Draw the visible controls without reading back an OpenGL framebuffer."""
        dpr = window.devicePixelRatioF()
        frame = QImage(math.ceil(area.width() * dpr), math.ceil(area.height() * dpr),
                       QImage.Format.Format_ARGB32_Premultiplied)
        frame.setDevicePixelRatio(dpr)
        frame.fill(Qt.GlobalColor.transparent)
        offset = window.pos() - area.topLeft()
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = (self.material_rect() if window is self else window.optic_rect()).translated(QPointF(offset))
        radius = min(window.CORNER_RADIUS, rect.width() / 2, rect.height() / 2)
        outline = QPainterPath()
        outline.addRoundedRect(rect, radius, radius)
        opacity = self.glass_opacity() if window is self else window.windowOpacity()
        painter.setOpacity(opacity)
        painter.fillPath(outline, QColor(245, 245, 245, 70) if window.layer.light else QColor(32, 33, 35, 95))
        painter.setPen(QPen(QColor(243, 246, 250, 158), 1))
        painter.drawPath(outline)
        if window is self:
            circle = self.assistant_rect()
            if not circle.isEmpty():
                painter.setOpacity(self.assistant_opacity())
                painter.setBrush(QColor(245, 245, 245, 70) if window.layer.light else QColor(32, 33, 35, 95))
                painter.drawEllipse(circle.translated(QPointF(offset)))
        painter.setOpacity(1)
        widgets = [*self.apps_retracting, *self.rows, self.handle] if window is self else [window.scroll]
        if window is self and self.assistant_button is not None:
            widgets.append(self.assistant_button)
        for widget in widgets:
            if widget.isVisible() and widget.geometry().translated(offset).intersects(QRect(QPoint(), area.size())):
                widget.render(painter, offset + widget.pos(), QRegion(), QWidget.RenderFlag.DrawChildren)
        painter.end()
        return frame

    def nativeEvent(self, event_type, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == PanelMousePress.MESSAGE:
            press = self.panel_mouse_press.button_press(msg, self.top_edge_motion)
            if press is not None:
                session, target = press
                assistant_session = self.assistant_session
                if self.assistant_view is not None and not self.hits_assistant_button(target):
                    QTimer.singleShot(0, self, lambda: self.dismiss_assistant_outside(assistant_session, target))
                QTimer.singleShot(0, self, lambda: self.dismiss_outside_click(session, target))
            # Keep Qt's default WM_INPUT path for Windows message cleanup.
            return False, 0
        if msg.message == 0x0218 and msg.wParam in (0x000A, 0x0012):
            QTimer.singleShot(0, self.prepare_layer)
        if msg.message == 0x007E or (msg.message == 0x0218 and msg.wParam in (0x0006, 0x0007, 0x0012)):
            QTimer.singleShot(0, self, self.recover_edge)
        return super().nativeEvent(event_type, message)

    def track_assistant(self, assistant):
        self.assistant_view = assistant
        self.assistant_session += 1
        self.sync_mouse_press()

    def sync_mouse_press(self):
        # Windows allows only one raw mouse receiver per process.
        if (not self._shutting_down and QApplication.platformName() == 'windows'
                and (self.panel is not None or self.assistant_view is not None or self.top_edge_motion is not None)):
            self.panel_mouse_press.start(int(self.winId()), self.panel_session)
        else:
            self.panel_mouse_press.stop()

    def hits_assistant_button(self, target):
        if not window_belongs_to(target, int(self.winId())):
            return False
        buttons = [entry for entry in self.entries if entry.panel_key == 'assistant']
        if (self.assistant_button is not None
                and self.assistant_button.panel_key == 'assistant'):
            buttons.append(self.assistant_button)
        pointer = QCursor.pos()
        return any(button.isVisible() and button.hitButton(button.mapFromGlobal(pointer))
                   for button in buttons)

    def dismiss_assistant_outside(self, session, target):
        assistant = self.assistant_view
        if (assistant is not None and session == self.assistant_session and assistant.isVisible()
                and QApplication.activeModalWidget() is None and not self.is_panel_window(assistant, target)):
            assistant.dismiss()

    def application_state_changed(self, state):
        if state != Qt.ApplicationState.ApplicationActive and self.panel is not None:
            session = self.panel_session
            QTimer.singleShot(0, self, lambda: self.dismiss_inactive_panel(session))

    def dismiss_inactive_panel(self, session):
        # The dock deliberately does not take focus when clicked. Let the
        # raw mouse input decide outside clicks while the pointer is on the dock.
        if (QApplication.applicationState() != Qt.ApplicationState.ApplicationActive
                and not self.pointer_over_dock()):
            self.dismiss_outside_click(session, foreground_window())

    def dismiss_outside_click(self, session, target):
        panel = self.panel
        if panel is None or session != self.panel_session or capture_mode():
            return
        if window_belongs_to(target, int(self.winId())) or self.is_panel_window(panel, target):
            return
        # The tray icon handles its own click to toggle the center.
        if self.tray_geometry is not None and self.tray_geometry().contains(QCursor.pos()):
            return
        # A confirmation owned by this panel may be running a nested event loop.
        modal = QApplication.activeModalWidget()
        while modal is not None:
            if modal is panel:
                return
            modal = modal.parentWidget()
        self.close_panel_and_fold()

    def close_panel_and_fold(self):
        if self.panel is None:
            self.reset_to_handle()
            return
        self.panel.close()
        # closeEvent may have received a newer navigation request while detaching the panel.
        if self.panel is None and self.pending_panel is None:
            self.reset_to_handle()

    @staticmethod
    def is_panel_window(panel, handle):
        if window_belongs_to(handle, int(panel.winId())):
            return True
        widget = (QWidget.find(handle) or QWidget.find(root_window(handle, 2) or 0)) if handle else None
        while widget is not None:
            if widget is panel:
                return True
            widget = widget.parentWidget()
        return False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_panel_and_fold()
            event.accept()
        else:
            super().keyPressEvent(event)

    def toggle_panel(self, key, factory, persistent=False, *, direct=False):
        if self._shutting_down or not self.isVisible():
            return
        self.navigation_generation += 1
        generation = self.navigation_generation
        if self.pending_panel is not None:
            if self.pending_panel[0] == key:
                self.clear_pending_panel()
                return
            self.pending_panel = (key, factory, persistent)
            self.pending_panel_generation = generation
            self.reveal()
            return
        if self.navigation_busy:
            if key == self.navigation_key:
                return
            self.pending_panel = (key, factory, persistent)
            self.pending_panel_generation = generation
            self.reveal()
            return
        if not self.begin_navigation_transition(key):
            return
        try:
            previous = self.panel
            if previous is not None:
                previous_key = previous.key
                if previous_key == key:
                    self.animate_panel(previous, opening=False)
                previous.close()
                if not self.navigation_is_current(generation) or self.panel is previous:
                    return
                if previous_key == key:
                    return
            if ((self.opening_glass is not None and self.opening_glass.owner is self) or
                    (self.progress <= self.ICONS_VISIBLE_AT and
                     (self.can_capture_opening() or (self.motion_enabled and not direct)))):
                self.pending_panel = (key, factory, persistent)
                self.pending_panel_generation = generation
                self.reveal()
                return
            self._mount_panel_request(key, factory, persistent, generation)
        finally:
            self.finish_navigation_transition()

    def _open_panel_request(self, key, factory, persistent, generation):
        if not self.navigation_is_current(generation):
            return
        if self.navigation_busy:
            if key != self.navigation_key:
                self.pending_panel = (key, factory, persistent)
                self.pending_panel_generation = generation
                self.reveal()
            return
        if not self.begin_navigation_transition(key):
            return
        try:
            self._mount_panel_request(key, factory, persistent, generation)
        finally:
            self.finish_navigation_transition()

    def _mount_panel_request(self, key, factory, persistent, generation):
        if not self.navigation_is_current(generation):
            return
        self.cancel_panel_fold()
        content = factory()
        if not isinstance(content, QWidget) or not qobject_is_valid(content):
            return
        if not self.navigation_is_current(generation):
            self.discard_stale_content(content, persistent)
            return
        content.hide()
        if not self.navigation_is_current(generation) or not qobject_is_valid(content):
            self.discard_stale_content(content, persistent)
            return
        panel = self.panel_shell()
        if not panel.load_content(key, content, persistent):
            self.discard_stale_content(content, persistent)
            return
        self.panel = panel
        if not self.navigation_is_current(generation):
            if self.panel is panel and panel.content is content:
                panel.close()
            else:
                self.discard_stale_content(content, persistent)
            return
        self.progress = 1.0
        self.layout_icons()
        panel.prime_glass_tone()
        self.position_panel(panel)
        if not self.navigation_is_current(generation) or self.panel is not panel:
            if self.panel is panel:
                panel.close()
            return
        panel.content.show()
        if not self.navigation_is_current(generation) or self.panel is not panel:
            if self.panel is panel:
                panel.close()
            return
        # A shortcut can open a panel while the folded bar has no capture worker.
        live = self.can_capture_opening() and (self.backdrop is not None or self.ensure_backdrop())
        if not persistent or content.property('scrollWithinContent'):
            panel.fit_content()
        if not self.navigation_is_current(generation) or self.panel is not panel:
            if self.panel is panel:
                panel.close()
            return
        panel.layer.setVisible(self.glass_enabled and (live or panel.layer.isValid()))
        panel.layer.lower()
        if live:
            # Initialize the native GL surface without presenting the fallback fill.
            panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            panel.setWindowOpacity(0.0)
            # Read the hidden panel's region while Qt initializes its OpenGL surface.
            self.begin_opening_glass(panel)
            panel.show()
        if not self.navigation_is_current(generation) or self.panel is not panel:
            if self.panel is panel:
                panel.close()
            return
        panel.capture_enabled = panel.prepare_layer(live)
        if not self.navigation_is_current(generation) or self.panel is not panel:
            if self.panel is panel:
                panel.close()
            return
        self.panel_session += 1
        self.sync_mouse_press()
        opening = self.opening_glass
        if panel.capture_enabled and opening is not None and opening.owner is panel:
            if opening.ready:
                self.finish_opening_glass()
            else:
                actual = client_bounds(int(panel.winId()))
                result = self.opening_source.opening_latest
                confirmed = (isinstance(result, tuple) and result[0] is opening.token
                             and result[1][1] == actual)
                if not confirmed and (opening.bounds != actual or opening.deadline - time.monotonic() < .18):
                    opening.bounds = None
                    opening.deadline = time.monotonic() + self.OPENING_CAPTURE_SECONDS
                self.capture_timer.start(self.OPENING_POLL_MS)
                self.watch_opening_deadline(opening)
                self.capture()
        else:
            if self.opening_glass is not None and self.opening_glass.owner is panel:
                self.opening_glass = None
            panel.show_panel()
        self.reveal()

    def discard_stale_content(self, content, persistent):
        if persistent or content is None or not qobject_is_valid(content):
            return
        panel = self.panel
        if panel is not None and qobject_is_valid(panel) and (
                panel.content is content or panel.subpanel is content):
            return
        content.hide()
        content.deleteLater()

    def position_panel(self, panel):
        target = panel.resize_target()
        panel.resize_animation.stop()
        panel.setGeometry(panel.preferred_geometry())
        if target is not None:
            panel.finish_resize()

    def panel_geometry(self, panel, height, anchor_top=None):
        screen = self.current_screen()
        if screen is None:
            return panel.geometry()
        area = screen.availableGeometry()
        if area.isEmpty():
            return panel.geometry()
        anchor = self.panel_anchor(panel.key)
        seam = self.x() + round(self.optic_rect().left()) + panel.INSET - self.PANEL_GAP
        seam = max(area.left() + 1, min(seam, area.right() + 1))
        preferred_width = getattr(panel, 'preferred_width', panel.width())
        width = min(preferred_width, seam - area.left())
        margin = min(6, max(0, (area.height() - 1) // 2))
        top, bottom = area.top() + margin, area.bottom() + 1 - margin
        height = max(1, min(height, bottom - top))
        x = seam - width
        if anchor_top is not None:
            return QRect(x, max(top, min(anchor_top, bottom - height)), width, height)
        y = self.y() + anchor.geometry().center().y() - height // 2
        return QRect(x, max(top, min(y, bottom - height)), width, height)

    def panel_anchor(self, key):
        fallback = self.apps_toggle if self.apps_toggle in self.rows and key == 'calendar' else self.footer
        return next((button for button in self.rows if button.panel_key and button.panel_key == key), fallback)

    def panel_closed(self, panel):
        if self.panel is panel:
            if self.fold_for_panel is panel:
                self.cancel_panel_fold()
            if not self.panel_is_presented(panel):
                self.opening_glass = None
            self.panel = None
            self.panel_session += 1
            self.sync_mouse_press()
            self.leave_at = time.monotonic() + self.HIDE_DELAY
