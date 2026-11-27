"""Unfurl a snapshot of Cicerón's panel towards its sidebar button."""
import math

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

from animation_timing import DisplayAnimation
from windows_glass import apply_capture_affinity

FOLD_OPEN_MS = FOLD_CLOSE_MS = 172


def fold_easing():
    return QEasingCurve(QEasingCurve.Type.InOutSine)


def paint_fold(painter, image, panel, origin, progress):
    if progress >= 1.0:
        painter.drawImage(panel, image, QRectF(image.rect()))
        return
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    # The source already has antialiased edges. Antialiasing the shared
    # strip boundaries again produces thin vertical lines.
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    opacity = min(1.0, progress / .18)
    painter.setOpacity(opacity * opacity * (3 - 2 * opacity))
    # Each strip reaches its final height at a different rate. The strip
    # nearest the icon stays pinched longest, making a curved neck.
    def edge(u):
        curve = .68 * (2 * math.sin(u * math.pi / 2) - 1)
        spread = progress + curve * progress * (1 - progress)
        return (origin.x() + (panel.right() - panel.width() * u - origin.x()) * progress,
                origin.y() + (panel.top() - origin.y()) * spread - 2 * (1 - progress),
                max(1.0, panel.height() * spread + 4 * (1 - progress)))

    strips = 48
    right = edge(0.0)
    for i in range(strips):
        left = edge((i + 1) / strips)
        if right[0] > left[0]:
            source = QRectF((strips - 1 - i) * image.width() / strips, 0,
                            image.width() / strips, image.height())
            quad = QPolygonF([QPointF(left[0], left[1]), QPointF(right[0], right[1]),
                              QPointF(right[0], right[1] + right[2]), QPointF(left[0], left[1] + left[2])])
            source_quad = QPolygonF([source.topLeft(), source.topRight(),
                                     source.bottomRight(), source.bottomLeft()])
            transform = QTransform()
            if QTransform.quadToQuad(source_quad, quad, transform):
                painter.save()
                painter.setTransform(transform, True)
                painter.drawImage(source, image, source)
                painter.restore()
        right = left


def panel_image(panel):
    scale = min(panel.devicePixelRatioF(), 1.5)
    image = QImage(math.ceil(panel.width() * scale), math.ceil(panel.height() * scale),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.GlobalColor.transparent)
    rect = panel.optic_rect()
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(rect, panel.CORNER_RADIUS, panel.CORNER_RADIUS)
        painter.setClipPath(outline)
        frame = panel.layer.frame
        if frame is not None and not frame.isNull():
            painter.drawImage(QRectF(panel.rect()), frame, QRectF(frame.rect()))
        tone = 34 if panel.dark else 234
        tint = QColor(tone, tone, tone, 163)
        painter.fillRect(rect, tint)
        panel.scroll.render(painter, panel.scroll.pos())
    return image


class PanelFold(QWidget):
    """Animate a local image without changing a live OpenGL window's mask."""
    def __init__(self, panel, origin, rail_edge, *, duration=FOLD_OPEN_MS):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setWindowTitle('Cicerón · Despliegue')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.image = panel_image(panel)
        bounds = panel.geometry().united(QRect(origin - QPoint(6, 6), origin + QPoint(6, 6)))
        self.setGeometry(bounds)
        self.panel_rect = QRectF(panel.geometry().translated(-bounds.topLeft()))
        self.origin = origin - bounds.topLeft()
        self.visible_width = max(1, rail_edge - bounds.left())
        self.progress = 0.0
        self.animation = DisplayAnimation(self, self.set_progress, duration, fold_easing())

    def start(self, opening=True):
        if not apply_capture_affinity(self, live=True):
            return False
        self.animation.start(0.0 if opening else 1.0, 1.0 if opening else 0.0)
        self.show()
        return True

    def set_progress(self, value):
        self.progress = value
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setClipRect(0, 0, self.visible_width, self.height())
            paint_fold(painter, self.image, self.panel_rect, self.origin, self.progress)
