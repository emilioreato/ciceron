"""Controls for the assistant's compact subtitles and expanded conversation."""
from html import escape
from math import ceil
import re

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSequentialAnimationGroup, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTextOption
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea,
                               QPushButton, QTextEdit, QSizePolicy, QVBoxLayout, QWidget)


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

    def set_detail(self, symbol, label):
        self.detail.symbol = symbol
        self.detail.setToolTip(label)
        self.detail.setAccessibleName(label)
        self.detail.move(self.width() - self.DETAIL_INSET + 3,
                         (self.height() - self.detail.height()) // 2)
        self.detail.setVisible(bool(label))
        self.detail.update()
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
                        color = QColor(27, 29, 33, round(alpha * opacity))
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
    INK = '#f5f2eb'
    EDGE_MARGIN = 14
    FADE_WIDTH = 30
    TEXT_LIFT = 11
    STREAM_WIDTH = 154
    STREAM_WORDS = 3
    LISTENING_DELAY = 90

    def __init__(self):
        super().__init__()
        self.keep_start = False
        self.streaming = False
        self.listening = False
        self.motion = True
        self.close_offset = 0
        self.previous_words = None
        self.glyph_images = {}
        self.reveal = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=125,
                                        easingCurve=QEasingCurve.Type.OutCubic)
        self.reveal.valueChanged.connect(lambda _: self.update())
        self.listening_intro = QSequentialAnimationGroup(self)
        self.listening_intro.addPause(self.LISTENING_DELAY)
        self.listening_fade = QVariantAnimation(startValue=0.0, endValue=1.0, duration=180,
                                                easingCurve=QEasingCurve.Type.OutCubic)
        self.listening_fade.valueChanged.connect(lambda _: self.update())
        self.listening_intro.addAnimation(self.listening_fade)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        font = self.font()
        font.setFamilies(['Segoe UI Variable', 'Segoe UI'])
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.Medium)
        font.setVariableAxis(QFont.Tag.fromString('wght'), 525)
        font.setVariableAxis(QFont.Tag.fromString('opsz'), 14)
        self.setFont(font)
        self.setStyleSheet(f'color: {self.INK};')

    def show_line(self, text, *, keep_start=False, streaming=False, listening=False):
        if (text, keep_start, streaming, listening) == (self.text(), self.keep_start, self.streaming, self.listening):
            return
        if listening != self.listening:
            self.listening = listening
            self.listening_intro.stop()
            self.listening_intro.setCurrentTime(0)
        metrics = QFontMetricsF(self.font())
        width = min(self.STREAM_WIDTH, self.width() - 2 * self.EDGE_MARGIN)
        previous = self.visible_words(metrics, width) if self.streaming else None
        self.keep_start = keep_start
        self.streaming = streaming
        self.setText(text)
        if streaming and previous is not None:
            current = self.visible_words(metrics, width)
            if previous != current:
                self.previous_words = previous
                self.reveal.stop()
                if self.motion and self.isVisible():
                    self.reveal.start()
        else:
            self.reveal.stop()
            self.previous_words = None
        self.update()

    def start_listening_intro(self):
        if (self.listening and self.motion and self.isVisible()
                and self.listening_intro.state() == QVariantAnimation.State.Stopped
                and self.listening_intro.currentTime() == 0):
            self.listening_intro.start()

    def visible_words(self, metrics, width):
        if width <= 0:
            return '', False
        words = self.text().rsplit(maxsplit=self.STREAM_WORDS) if self.streaming else self.text().split()
        shortened = self.streaming and len(words) > self.STREAM_WORDS
        if shortened:
            words = words[-self.STREAM_WORDS:]
        ordered = words if self.keep_start else reversed(words)
        line = ''
        for word in ordered:
            candidate = (f'{line} {word}' if self.keep_start else f'{word} {line}').strip()
            if (len(candidate) > 512 or metrics.horizontalAdvance(candidate) > width
                    or metrics.tightBoundingRect(candidate).width() > width):
                if self.streaming and not line:
                    return metrics.elidedText(word[-512:], Qt.TextElideMode.ElideLeft, width), True
                return line or '…', True
            line = candidate
        return line, shortened

    def paintEvent(self, event):
        area = QRectF(self.rect()).adjusted(self.EDGE_MARGIN, 3, -self.EDGE_MARGIN, -3)
        if not self.text() or area.isEmpty():
            return
        font = self.font()
        metrics = QFontMetricsF(font)
        width = min(area.width(), self.STREAM_WIDTH) if self.streaming else area.width()
        current = self.visible_words(metrics, width)
        painter = QPainter(self)
        painter.setClipRect(area)
        painter.translate(0, self.close_offset)
        if self.listening and self.motion:
            opacity = (0.0 if self.listening_intro.currentTime() < self.LISTENING_DELAY
                       else self.listening_fade.currentValue())
            painter.setOpacity(opacity)
        images = {}
        if self.reveal.state() != QVariantAnimation.State.Stopped and self.previous_words is not None:
            progress = self.reveal.currentValue()
            painter.setOpacity(1.0 - progress)
            painter.drawPixmap(QPointF(-6 * progress, 0), self.glyph_image(self.previous_words, font, metrics, images))
            painter.setOpacity(progress)
            painter.drawPixmap(QPointF(6 * (1.0 - progress), 0), self.glyph_image(current, font, metrics, images))
        else:
            painter.drawPixmap(0, 0, self.glyph_image(current, font, metrics, images))
        self.glyph_images = images

    def glyph_image(self, words, font, metrics, images):
        text, cropped = words
        dpr = self.devicePixelRatioF()
        key = (words, self.streaming, self.keep_start, font.toString(), self.width(), self.height(), dpr)
        if key in self.glyph_images:
            images[key] = self.glyph_images[key]
            return images[key]
        bounds = metrics.tightBoundingRect(text)
        x = self.width() / 2 - bounds.center().x()
        baseline = (self.height() + metrics.ascent() - metrics.descent()) / 2 - self.TEXT_LIFT
        layer = QPixmap(self.size() * dpr)
        layer.setDevicePixelRatio(dpr)
        layer.fill(Qt.GlobalColor.transparent)
        ink = QPainter(layer)
        ink.setFont(font)
        ink.setPen(QColor(self.INK))
        ink.drawText(QPointF(x, baseline), text)
        if bounds.width() > 0 and text != '…' and (cropped or (self.streaming and ' ' in text)):
            edge = QLinearGradient(x + bounds.left(), 0, x + bounds.right(), 0)
            if self.streaming:
                feather = min(12 / bounds.width(), .18)
                edge.setColorAt(0, QColor(0, 0, 0, 145 if cropped else 195))
                edge.setColorAt(feather, Qt.GlobalColor.black)
                edge.setColorAt(1 - feather, Qt.GlobalColor.black)
                edge.setColorAt(1, QColor(0, 0, 0, 180))
            else:
                feather = min(self.FADE_WIDTH / bounds.width(), .5)
                edge.setColorAt(1 if self.keep_start else 0, Qt.GlobalColor.transparent)
                edge.setColorAt(1 - feather if self.keep_start else feather, Qt.GlobalColor.black)
                edge.setColorAt(0 if self.keep_start else 1, Qt.GlobalColor.black)
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            ink.fillRect(QRectF(self.rect()), edge)
        ink.end()
        images[key] = layer
        return layer

    def hideEvent(self, event):
        self.reveal.stop()
        self.listening_intro.stop()
        self.listening_intro.setCurrentTime(0)
        self.previous_words = None
        self.glyph_images.clear()
        super().hideEvent(event)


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
    elif name == 'close':
        path.moveTo(4, 4)
        path.lineTo(12, 12)
        path.moveTo(12, 4)
        path.lineTo(4, 12)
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
    elif name == 'pause':
        for x in (6, 10):
            path.moveTo(x, 4)
            path.lineTo(x, 12)
    elif name == 'play':
        path.moveTo(5, 3)
        path.lineTo(12, 8)
        path.lineTo(5, 13)
        path.closeSubpath()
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
        self.processing = None

    def set_processing(self, active):
        if active and self.processing is None:
            self.processing = QVariantAnimation(self, startValue=0.0, endValue=1.0,
                                                duration=1000, loopCount=-1)
            self.processing.valueChanged.connect(lambda _: self.update())
        if self.processing is not None:
            if active and self.isVisible():
                self.processing.start()
            else:
                self.processing.stop()
            self.update()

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
        self.set_processing(False)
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
        if self.processing is not None and self.processing.state() == QVariantAnimation.State.Running:
            angle = round(-360 * 16 * self.processing.currentValue())
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor('#b7d7fa'), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(QRectF(-11, -11, 22, 22), angle, 110 * 16)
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


def formatted_reply(text):
    """Render a small Markdown subset using only locally generated tags."""
    if not re.search(r'(?m)^#{1,6} |^[-*] |^\d+\. |^```|\*\*[^*\n]+\*\*', text):
        return None
    lines = []
    code = False
    for line in text.split('\n'):
        if line.startswith('```'):
            code = not code
            continue
        safe = escape(line)
        if code:
            lines.append('<code>' + safe.replace(' ', '&nbsp;') + '</code>')
            continue
        safe = re.sub(r'\*\*([^*\n]+)\*\*', r'<b>\1</b>', safe)
        if match := re.match(r'^#{1,6} (.*)', safe):
            safe = '<b>' + match[1] + '</b>'
        elif safe.startswith(('- ', '* ')):
            safe = '• ' + safe[2:]
        lines.append(safe)
    return '<div>' + '<br>'.join(lines) + '</div>'


LONG_TOKEN = re.compile(r'\S{42}')


class WrappedMessage(QTextEdit):
    """Wrap unbroken URLs or identifiers without changing the text copied by Qt."""
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)
        self.source = None

    def display(self, text, rich=None):
        value = (text, rich)
        if value != self.source:
            self.source = value
            if rich is None:
                self.setPlainText(text)
            else:
                self.setHtml(rich)

    def fit(self, width):
        self.setFixedWidth(width)
        margins = self.contentsMargins()
        self.document().setTextWidth(max(1, width - margins.left() - margins.right()))
        self.setFixedHeight(ceil(self.document().size().height()) + margins.top() + margins.bottom() + 2)

    def wheelEvent(self, event):
        event.ignore()


class ConversationView(QScrollArea):
    """Keep live voice and text in the same history and align each speaker."""
    reading_history = Signal(bool)
    read_reply = Signal(str)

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
        self.can_read = True
        self.live = None
        self.rich_replies = True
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
        if isinstance(label, WrappedMessage):
            label.fit(limit)
        elif from_user:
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
        if LONG_TOKEN.search(text):
            label = WrappedMessage()
            label.display(text)
        else:
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(text)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                          Qt.TextInteractionFlag.TextSelectableByKeyboard)
            label.setWordWrap(True)
        label.setObjectName('userBubble' if from_user else 'assistantReply')
        label.setAccessibleDescription('Tu mensaje' if from_user else 'Respuesta de Cicerón')
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        if from_user:
            row.addStretch()
        else:
            label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            label.customContextMenuRequested.connect(lambda point: self.show_reply_menu(label, point))
        row.addWidget(label)
        if not from_user:
            row.addStretch()
        self.messages.insertLayout(self.messages.count() - 1, row)
        label.show()
        self.size_message(label, from_user)
        self.bubbles.append(label)
        return label

    def show_reply_menu(self, label, point):
        if isinstance(label, WrappedMessage):
            menu = label.createStandardContextMenu()
            position = label.viewport().mapToGlobal(point)
        else:
            menu = QMenu(label)
            selected = label.selectedText()
            if selected:
                menu.addAction('Copiar', lambda: QApplication.clipboard().setText(selected))
            position = label.mapToGlobal(point)
        spoken = label.property('spokenReply')
        if spoken:
            if menu.actions():
                menu.addSeparator()
            action = menu.addAction('Leer en voz alta', lambda: self.read_reply.emit(spoken))
            action.setEnabled(self.can_read)
        if menu.actions():
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(position)
        else:
            menu.deleteLater()

    def show_messages(self, entries):
        # Preserve the widgets a reader may have selected while a turn completes.
        index = 0
        for question, reply, spoken in entries:
            for from_user, text in ((True, question), (False, reply)):
                if not text:
                    continue
                if index == len(self.bubbles):
                    self.add_message(text, from_user)
                else:
                    label = self.bubbles[index]
                    if ((label.objectName() == 'userBubble') != from_user or
                            isinstance(label, WrappedMessage) != bool(LONG_TOKEN.search(text))):
                        self.trim_messages(index)
                        self.add_message(text, from_user)
                    elif from_user and isinstance(label, WrappedMessage):
                        label.display(text)
                        self.size_message(label, True)
                    elif from_user and label.text() != text:
                        label.setText(text)
                        self.size_message(label, from_user)
                if not from_user:
                    label = self.bubbles[index]
                    label.setProperty('spokenReply', spoken)
                    rich = formatted_reply(text) if self.rich_replies else None
                    if isinstance(label, WrappedMessage):
                        label.display(text, rich)
                        self.size_message(label, False)
                        index += 1
                        continue
                    format_ = Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText
                    if label.textFormat() != format_:
                        # Changing format reparses the current label immediately.
                        label.clear()
                        label.setTextFormat(format_)
                    if label.text() != (rich or text):
                        label.setText(rich or text)
                index += 1
        self.trim_messages(index)
        self.fit_messages()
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

    def enable_reading(self, enabled):
        self.can_read = enabled

    def fit_messages(self):
        self.messages.invalidate()
        height = self.messages.heightForWidth(self.viewport().width())
        self.body.setMinimumHeight(max(0, height))

    def set_live_message(self, text, from_user):
        if not text:
            return
        if (self.live is not None and self.live[0] == from_user and
                isinstance(self.live[1], WrappedMessage) != bool(LONG_TOKEN.search(text))):
            self.trim_messages(len(self.bubbles) - 1)
            self.live = None
        if self.live is None or self.live[0] != from_user:
            self.live = from_user, self.add_message(text, from_user)
        else:
            if isinstance(self.live[1], WrappedMessage):
                self.live[1].display(text)
            else:
                self.live[1].setText(text)
            self.size_message(self.live[1], from_user)
        self.fit_messages()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for label in self.bubbles:
            self.size_message(label, label.objectName() == 'userBubble')
        self.fit_messages()
