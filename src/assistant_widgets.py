"""Controls for the assistant's compact subtitles and expanded conversation."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QScrollArea, QPushButton, QSizePolicy, QVBoxLayout, QWidget


class CaptionStrip(QAbstractButton):
    HEIGHT = 44
    RADIUS = HEIGHT / 2
    INSET = 36
    DETAIL_INSET = 54
    TEXT_BOTTOM = 8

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
                         (self.height() - self.TEXT_BOTTOM - self.detail.height()) // 2)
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
        inset = rect.width() * .17
        path.moveTo(left, top)
        path.lineTo(right, top)
        path.lineTo(right - inset + 5, bottom - 4)
        path.quadTo(right - inset, bottom, right - inset - 8, bottom)
        path.lineTo(left + inset + 8, bottom)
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
                    margin = self.width() * .17 * depth
                    edge = QLinearGradient(margin, 0, self.width() - margin, 0)
                    alpha = round(145 * (1 - depth ** 2))
                    feather = 20 / (self.width() - 2 * margin)
                    for stop, value in ((0, 0), (feather, alpha), (1 - feather, alpha), (1, 0)):
                        edge.setColorAt(stop, QColor(22, 24, 28, value))
                    brush.fillRect(QRectF(0, y, rect.width(), 1), edge)
                brush.end()
                self._tint_key, self._tint = key, tint
            painter.drawPixmap(0, 0, self._tint)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setPen(QPen(QColor(255, 255, 255, 180), 1))
            painter.drawPath(self.outline(rect.adjusted(2, 1, -2, -2)))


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
            path.addEllipse(QPointF(x, 8), .65, .65)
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
        size = 24 if symbol == 'connection' else 36
        self.setFixedSize(size, size)
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        painter.setPen(Qt.PenStyle.NoPen)
        primary = self.symbol == 'send'
        fill = QColor('#fafafa') if primary else QColor(255, 255, 255, 24 if self.symbol == 'add' else 0)
        if not self.isEnabled():
            painter.setOpacity(.45)
        if self.isDown():
            fill = fill.darker(125)
        elif self.underMouse():
            fill = QColor('#dfdfdf') if primary else QColor(255, 255, 255, 44)
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setPen(QPen(QColor('#9ecaff'), 2))
        painter.setBrush(fill)
        radius = self.width() / 2 - 2
        painter.drawEllipse(QPointF(), radius, radius)
        if self.symbol == 'connection':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#ff6963'))
            painter.drawEllipse(QPointF(), 3.5, 3.5)
            return
        painter.scale(1.35, 1.35)
        painter.translate(-8, -8)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('#202124' if primary else '#fafafa'), 1.65,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.symbol == 'more':
            painter.fillPath(voice_symbol(self.symbol), QColor('white'))
        else:
            painter.drawPath(voice_symbol(self.symbol))


class ConversationView(QScrollArea):
    """Keep live voice and text in the same history and align each speaker."""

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
        self.messages.setContentsMargins(2, 1, 4, 6)
        self.messages.setSpacing(9)
        self.messages.addStretch()
        self.setWidget(self.body)
        self.bubbles = []
        self.live = None

    def scroll_to_end(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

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
        while self.messages.count() > 1:
            row = self.messages.takeAt(0).layout()
            while row.count():
                widget = row.takeAt(0).widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
            row.deleteLater()
        self.bubbles.clear()
        self.live = None
        for question, reply in entries:
            if question:
                self.add_message(question, True)
            if reply:
                self.add_message(reply, False)
        QTimer.singleShot(0, self, self.scroll_to_end)

    def set_live_message(self, text, from_user):
        if not text:
            return
        bar = self.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        if self.live is None or self.live[0] != from_user:
            self.live = from_user, self.add_message(text, from_user)
        else:
            self.live[1].setText(text)
            self.size_message(self.live[1], from_user)
        if follow:
            QTimer.singleShot(0, self, self.scroll_to_end)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for label in self.bubbles:
            self.size_message(label, label.objectName() == 'userBubble')
