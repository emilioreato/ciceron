"""Controls for the assistant's compact subtitles and expanded conversation."""
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QScrollArea, QPushButton, QSizePolicy, QVBoxLayout, QWidget


class CaptionStrip(QAbstractButton):
    HEIGHT = 54
    INSET = 57
    DETAIL_INSET = 70

    def __init__(self, parent):
        super().__init__(parent)
        self.detail = ComposerButton('connection', self)
        self.detail.setToolTip('Configurar el proveedor de voz')
        self.detail.setAccessibleName('Detalles de la conexión de voz')
        self.detail.hide()
        self.live = False
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Abrir conversación')

    def set_missing_provider(self, missing):
        self.detail.move(self.width() - self.DETAIL_INSET + 3,
                         (self.height() - self.detail.height()) // 2)
        self.detail.setVisible(missing)
        self.detail.raise_()

    def set_live(self, live):
        self.live = live
        self.update()

    @staticmethod
    def outline(rect):
        # A single closed contour also works as the native Windows input mask.
        path = QPainterPath()
        left, right, top, bottom = rect.left(), rect.right(), rect.top(), rect.bottom()
        inset = rect.width() * .125
        path.moveTo(left, top)
        path.lineTo(right, top)
        path.lineTo(right - inset + 5, bottom - 4)
        path.quadTo(right - inset, bottom, right - inset - 13, bottom)
        path.lineTo(left + inset + 13, bottom)
        path.quadTo(left + inset, bottom, left + inset - 5, bottom - 4)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        if not self.live:
            key = (self.size(), self.devicePixelRatioF())
            if getattr(self, '_tint_key', None) != key:
                tint = QPixmap(self.size() * self.devicePixelRatioF())
                tint.setDevicePixelRatio(self.devicePixelRatioF())
                tint.fill(Qt.GlobalColor.transparent)
                brush = QPainter(tint)
                for y in range(self.height()):
                    depth = (y + .5) / self.height()
                    margin = self.width() * .125 * depth
                    edge = QLinearGradient(margin, 0, self.width() - margin, 0)
                    bottom = max(0.0, (depth - .50) / .50)
                    alpha = round(184 * (1 - bottom * bottom * (3 - 2 * bottom)))
                    feather = .18 * self.width() / (self.width() - 2 * margin)
                    for fraction, opacity in ((0, 0), (.25, .156), (.5, .5), (.75, .844), (1, 1)):
                        color = QColor(22, 24, 28, round(alpha * opacity))
                        edge.setColorAt(feather * fraction, color)
                        edge.setColorAt(1 - feather * fraction, color)
                    brush.fillRect(QRectF(0, y, rect.width(), 1), edge)
                brush.end()
                self._tint_key, self._tint = key, tint
            painter.drawPixmap(0, 0, self._tint)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setPen(QPen(QColor(255, 255, 255, 180), 1))
            painter.drawPath(self.outline(rect.adjusted(2, 1, -2, -2)))


class CaptionText(QLabel):
    INK = '#eceef2'
    EDGE_MARGIN = 14
    FADE_WIDTH = 30
    TEXT_LIFT = 11

    def __init__(self):
        super().__init__()
        self.keep_start = False
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet(f'color: {self.INK}; font-family: "Segoe UI Variable Text", "Segoe UI";'
                           'font-size: 14px; font-weight: 450;')

    def show_line(self, text, *, keep_start=False):
        self.keep_start = keep_start
        self.setText(text)
        self.update()

    def visible_words(self, metrics, width):
        words = self.text().split()
        ordered = words if self.keep_start else reversed(words)
        line = ''
        for word in ordered:
            candidate = (f'{line} {word}' if self.keep_start else f'{word} {line}').strip()
            if (len(candidate) > 512 or metrics.horizontalAdvance(candidate) > width
                    or metrics.tightBoundingRect(candidate).width() > width):
                return line or '…', True
            line = candidate
        return line, False

    def paintEvent(self, event):
        area = QRectF(self.rect()).adjusted(self.EDGE_MARGIN, 3, -self.EDGE_MARGIN, -3)
        if not self.text() or area.isEmpty():
            return
        font = self.font()
        if self.keep_start:
            font.setPixelSize(12)
        metrics = QFontMetricsF(font)
        text, cropped = self.visible_words(metrics, area.width())
        bounds = metrics.tightBoundingRect(text)
        x = area.center().x() - bounds.center().x()
        baseline = (self.height() + metrics.ascent() - metrics.descent()) / 2 - self.TEXT_LIFT
        painter = QPainter(self)
        painter.setClipRect(area)
        painter.setFont(font)
        painter.setPen(QColor(self.INK))
        if not cropped or text == '…':
            painter.drawText(QPointF(x, baseline), text)
            return

        # Mask the rendered glyphs so the fade leaves the glass underneath intact.
        dpr = self.devicePixelRatioF()
        layer = QPixmap(self.size() * dpr)
        layer.setDevicePixelRatio(dpr)
        layer.fill(Qt.GlobalColor.transparent)
        ink = QPainter(layer)
        ink.setClipRect(area)
        ink.setFont(font)
        ink.setPen(QColor(self.INK))
        ink.drawText(QPointF(x, baseline), text)
        feather = min(self.FADE_WIDTH, bounds.width() / 2)
        edge = QLinearGradient(x + bounds.left(), 0, x + bounds.right(), 0)
        for progress, alpha in ((0, 0), (.25, 40), (.5, 128), (.75, 215), (1, 255)):
            position = progress * feather / bounds.width()
            edge.setColorAt(1 - position if self.keep_start else position, QColor(0, 0, 0, alpha))
        edge.setColorAt(0 if self.keep_start else 1, Qt.GlobalColor.black)
        ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        ink.fillRect(QRectF(self.rect()), edge)
        ink.end()
        painter.drawPixmap(0, 0, layer)


def voice_symbol(name):
    path = QPainterPath()
    if name == 'mic':
        path.addRoundedRect(QRectF(5.75, 2, 4.5, 7.5), 2.25, 2.25)
        path.moveTo(3.75, 7.5)
        path.cubicTo(3.75, 13, 12.25, 13, 12.25, 7.5)
        path.moveTo(8, 11.6)
        path.lineTo(8, 14)
    elif name == 'edit':
        path.moveTo(3, 10.2)
        path.lineTo(10.8, 2.4)
        path.quadTo(11.6, 1.6, 12.4, 2.4)
        path.lineTo(13.6, 3.6)
        path.quadTo(14.4, 4.4, 13.6, 5.2)
        path.lineTo(5.8, 13)
        path.lineTo(2.4, 13.6)
        path.closeSubpath()
    elif name == 'setup':
        for y, x in ((5, 6), (11, 10)):
            path.moveTo(2.5, y)
            path.lineTo(13.5, y)
            path.moveTo(x, y - 2)
            path.lineTo(x, y + 2)
    elif name == 'speaker':
        path.moveTo(2.5, 6)
        path.lineTo(5.5, 6)
        path.lineTo(8.5, 3.5)
        path.lineTo(8.5, 12.5)
        path.lineTo(5.5, 10)
        path.lineTo(2.5, 10)
        path.closeSubpath()
        path.arcMoveTo(QRectF(7, 4, 7, 8), 45)
        path.arcTo(QRectF(7, 4, 7, 8), 45, -90)
    elif name == 'expand':
        path.moveTo(8.5, 3)
        path.lineTo(13, 3)
        path.lineTo(13, 7.5)
        path.moveTo(13, 3)
        path.lineTo(9, 7)
        path.moveTo(7.5, 13)
        path.lineTo(3, 13)
        path.lineTo(3, 8.5)
        path.moveTo(3, 13)
        path.lineTo(7, 9)
    elif name == 'restore':
        path.moveTo(13, 3)
        path.lineTo(9, 7)
        path.lineTo(9, 3)
        path.moveTo(9, 7)
        path.lineTo(13, 7)
        path.moveTo(3, 13)
        path.lineTo(7, 9)
        path.lineTo(3, 9)
        path.moveTo(7, 9)
        path.lineTo(7, 13)
    elif name == 'collapse':
        path.moveTo(4, 10)
        path.lineTo(8, 6)
        path.lineTo(12, 10)
    elif name == 'send':
        path.moveTo(3.5, 7)
        path.lineTo(8, 2.5)
        path.lineTo(12.5, 7)
        path.moveTo(8, 2.5)
        path.lineTo(8, 13.5)
    elif name == 'more':
        for x in (4, 8, 12):
            path.addEllipse(QPointF(x, 8), .82, .82)
    elif name == 'stop':
        path.addRoundedRect(QRectF(4, 4, 8, 8), 1.65, 1.65)
    else:
        path.moveTo(4, 8)
        path.lineTo(12, 8)
        path.moveTo(8, 4)
        path.lineTo(8, 12)
    return path


class ComposerButton(QPushButton):
    """Draw in logical coordinates directly on the target display."""
    def __init__(self, symbol, parent=None):
        super().__init__(parent)
        self.symbol = symbol
        self.setProperty('assistantIcon', 'connection' if symbol == 'connection' else 'action')
        size = 24 if symbol == 'connection' else 30
        self.setFixedSize(size, size)
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hover = QVariantAnimation(self)
        self.hover.setDuration(125)
        self.hover.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hover.valueChanged.connect(lambda _: self.update())

    def animate_hover(self, target):
        self.hover.stop()
        self.hover.setStartValue(self.hover.currentValue() or 0.0)
        self.hover.setEndValue(target)
        self.hover.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.animate_hover(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.animate_hover(0.0)

    def hideEvent(self, event):
        self.hover.stop()
        self.hover.setStartValue(0.0)
        self.hover.setEndValue(0.0)
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        painter.setPen(Qt.PenStyle.NoPen)
        primary = self.symbol == 'send'
        stop = self.symbol == 'stop'
        hover = self.hover.currentValue() or 0.0
        fill = QColor.fromRgbF(.90 + .10 * hover, .91 + .09 * hover, .94 + .06 * hover) if primary else QColor(
            255, 255, 255, (21 if stop or self.symbol == 'add' else 0) + round(30 * hover))
        if not self.isEnabled():
            painter.setOpacity(.45)
        if self.isDown():
            fill = fill.darker(125) if primary else QColor(255, 255, 255, 65)
            painter.scale(.94, .94)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setPen(QPen(QColor('#9ecaff'), 2))
        painter.setBrush(fill)
        radius = 11 if primary or stop or self.symbol == 'add' else self.width() / 2 - 2
        painter.drawEllipse(QPointF(), radius, radius)
        if self.symbol == 'connection':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#ff6963'))
            painter.drawEllipse(QPointF(), 3.5, 3.5)
            return
        painter.translate(-8, -8)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('#25262b' if primary else '#e4e6ed'), 1.4,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.symbol == 'more' or stop:
            painter.fillPath(voice_symbol(self.symbol), QColor('#e4e6ed'))
        else:
            painter.drawPath(voice_symbol(self.symbol))


class ConversationView(QScrollArea):
    """Keep live voice and text in the same history and align each speaker."""
    reading_history = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setObjectName('assistantHistory')
        self.setAccessibleName('Conversación')
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName('assistantMessages')
        self.messages = QVBoxLayout(self.body)
        self.messages.setContentsMargins(2, 5, 6, 8)
        self.messages.setSpacing(12)
        self.messages.addStretch()
        self.setWidget(self.body)
        self.viewport().setAutoFillBackground(False)
        self.body.setAutoFillBackground(False)
        self.bubbles = []
        self.live = None
        self.follow_tail = True
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self.track_reading_position)
        bar.rangeChanged.connect(self.follow_new_content)

    def track_reading_position(self, value):
        following = value >= self.verticalScrollBar().maximum() - 3
        if self.follow_tail != following:
            self.follow_tail = following
            self.reading_history.emit(not following)

    def follow_new_content(self, minimum, maximum):
        if self.follow_tail:
            self.verticalScrollBar().setValue(maximum)
        elif self.verticalScrollBar().value() >= maximum:
            self.track_reading_position(maximum)

    def scroll_to_end(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.track_reading_position(bar.value())

    def size_message(self, label, from_user):
        fraction = .81 if from_user else .94
        limit = max(120, int(self.viewport().width() * fraction))
        if from_user:
            label.ensurePolished()
            measure = label.fontMetrics().horizontalAdvance
            width = max((measure(line) for line in label.text().splitlines()), default=0) + 32
            label.setWordWrap(width > limit)
            label.setFixedWidth(min(limit, width))
        else:
            label.setFixedWidth(limit)

    def add_message(self, text, from_user):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(text)
        label.setObjectName('userBubble' if from_user else 'assistantReply')
        label.setAccessibleDescription('Tu mensaje' if from_user else 'Respuesta de Cicerón')
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        if from_user:
            row.addStretch()
            row.addWidget(label)
        else:
            row.addWidget(label, 1, Qt.AlignmentFlag.AlignLeft)
        self.messages.insertLayout(self.messages.count() - 1, row)
        self.size_message(label, from_user)
        self.bubbles.append(label)
        return label

    def show_messages(self, entries):
        # Preserve the widgets a reader may have selected while a turn completes.
        index = 0
        for question, reply in entries:
            for from_user, text in ((True, question), (False, reply)):
                if not text:
                    continue
                if index == len(self.bubbles):
                    self.add_message(text, from_user)
                else:
                    label = self.bubbles[index]
                    if (label.objectName() == 'userBubble') != from_user:
                        self.trim_messages(index)
                        self.add_message(text, from_user)
                    elif label.text() != text:
                        label.setText(text)
                        self.size_message(label, from_user)
                index += 1
        self.trim_messages(index)
        self.live = None

    def trim_messages(self, count):
        while len(self.bubbles) > count:
            row = self.messages.takeAt(len(self.bubbles) - 1).layout()
            self.bubbles.pop()
            while row.count():
                widget = row.takeAt(0).widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
            row.deleteLater()

    def set_live_message(self, text, from_user):
        if not text:
            return
        if self.live is None or self.live[0] != from_user:
            self.live = from_user, self.add_message(text, from_user)
        else:
            self.live[1].setText(text)
            self.size_message(self.live[1], from_user)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for label in self.bubbles:
            self.size_message(label, label.objectName() == 'userBubble')
