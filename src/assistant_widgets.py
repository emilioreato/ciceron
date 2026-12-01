"""Controls for the assistant's compact subtitles and expanded conversation."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget


class CaptionStrip(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.live = False

    def set_live(self, live):
        self.live = live
        self.update()

    def paintEvent(self, event):
        if self.live:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect.adjusted(0, -13, 0, 0), 13, 13)
        tint = QLinearGradient(0, 0, 0, rect.height())
        tint.setColorAt(0, QColor(53, 53, 53, 242))
        tint.setColorAt(.62, QColor(54, 54, 54, 227))
        tint.setColorAt(1, QColor(54, 54, 54, 0))
        painter.fillPath(shape, tint)


class CaptionControl(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(38, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Abrir transcripción y conversación')
        self.setToolTip('Abrir transcripción y conversación (Ctrl+Enter)')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            painter.setPen(QPen(QColor(246, 246, 246, 175), 1))
            painter.drawRoundedRect(QRectF(-15, -15, 30, 30), 8, 8)
        ink = QColor(255, 255, 255, 255 if self.underMouse() or self.hasFocus() else 210)
        painter.setPen(QPen(ink, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for start, stop, y in ((-8, -3, -3), (0, 8, -3), (-8, 1, 3), (4, 8, 3)):
            painter.drawLine(QPointF(start, y), QPointF(stop, y))


def voice_icon(name):
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(4, 4)
    ink = QColor('#f3f5fa')
    painter.setPen(QPen(ink, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    path = QPainterPath()
    if name == 'speaker':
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
    elif name in ('collapse', 'send'):
        y = 10 if name == 'collapse' else 5
        path.moveTo(4, y + 3)
        path.lineTo(8, y)
        path.lineTo(12, y + 3)
        if name == 'send':
            path.moveTo(8, 5)
            path.lineTo(8, 13)
    elif name == 'more':
        painter.setBrush(ink)
        for x in (4, 8, 12):
            painter.drawEllipse(QPointF(x, 8), .65, .65)
    elif name == 'stop':
        path.addRoundedRect(QRectF(4.5, 4.5, 7, 7), 1.25, 1.25)
    else:
        path.moveTo(4, 8)
        path.lineTo(12, 8)
        path.moveTo(8, 4)
        path.lineTo(8, 12)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def caption_tail(text):
    words = text.split()
    return ('… ' if len(words) > 3 else '') + ' '.join(words[-3:])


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

    def add_message(self, text, from_user):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(text)
        label.setObjectName('userBubble' if from_user else 'assistantReply')
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        label.setMaximumWidth(max(120, int(self.viewport().width() * (.81 if from_user else .94))))
        if from_user:
            row.addStretch()
            row.addWidget(label)
        else:
            row.addWidget(label, 1, Qt.AlignmentFlag.AlignLeft)
            label.setMinimumWidth(label.maximumWidth())
        self.messages.insertLayout(self.messages.count() - 1, row)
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
        if follow:
            QTimer.singleShot(0, self, self.scroll_to_end)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for label in self.bubbles:
            fraction = .81 if label.objectName() == 'userBubble' else .94
            limit = max(120, int(self.viewport().width() * fraction))
            label.setMaximumWidth(limit)
            if label.objectName() == 'assistantReply':
                label.setMinimumWidth(limit)
