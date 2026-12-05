"""A single frosted writing surface for Cicerón's bundled notes."""
from ctypes import wintypes
from functools import partial
from math import expm1
from time import monotonic
from weakref import ref

from PySide6.QtCore import QEasingCurve, QEvent, QIODevice, QPoint, QPointF, QRect, QRectF, QSaveFile, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QImage, QKeySequence,
                           QPainter, QPainterPath, QPen, QRegion, QShortcut, QTextDocument, QTextOption)
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QPlainTextDocumentLayout, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from app_identity import NOTES_ID
from animation_timing import DisplayAnimation, display_period, screen_for_widget
from focus_alert import gaussian_backdrop
from lens_capture import WindowBackdropCapture
from windows_glass import apply_capture_affinity, backdrop_is_light, capture_mode, client_bounds


def supports_notes(spec):
    return (spec['id'] == NOTES_ID and spec['entrypoint'] == 'notas.pyw'
            and spec.get('data') == {'version': 1, 'files': ['nota.txt']}
            and (1, 0, 0) <= tuple(map(int, spec['version'].split('.'))) <= (1, 3, 0))


def neutral_backdrop(image, divisor):
    return gaussian_backdrop(image, divisor).convertToFormat(QImage.Format.Format_Grayscale8)


class ResizeCorner(QWidget):
    def __init__(self, window, edges, diagonal):
        super().__init__(window)
        self.edges = edges
        self.setCursor(diagonal)
        self.setFixedSize(14, 14)

    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle is not None:
            if handle.startSystemResize(self.edges):
                event.accept()
                return
        super().mousePressEvent(event)


class NoteControl(QPushButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('noteMinimize')
        self.setFixedSize(30, 30)
        self.setAccessibleName('Minimizar Notas')
        self.setToolTip('Minimizar Notas')
        self.setAutoDefault(False)
        self.clicked.connect(parent.minimize)

    def hitButton(self, position):
        return self.mask().contains(position)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        diameter = min(self.width(), self.height())
        circle = QRect((self.width() - diameter) // 2, (self.height() - diameter) // 2, diameter, diameter)
        self.setMask(QRegion(circle, QRegion.RegionType.Ellipse))

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            circle = QRectF(self.mask().boundingRect())
            highlighted = self.isDown() or self.underMouse() or self.hasFocus()
            if highlighted:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self.parentWidget().control_ink(46 if self.isDown() else 25))
                painter.drawEllipse(circle.adjusted(1, 1, -1, -1))
            painter.translate(circle.center())
            pen = QPen(self.parentWidget().control_ink(245 if highlighted else 215))
            pen.setWidthF(1.3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            glyph = QPainterPath()
            glyph.moveTo(-3.1, -3.1)
            glyph.lineTo(3.1, 3.1)
            glyph.moveTo(3.1, -3.1)
            glyph.lineTo(-3.1, 3.1)
            painter.strokePath(glyph, pen)


class NoteTextLayout(QPlainTextDocumentLayout):
    def __init__(self, document, editor):
        super().__init__(document)
        self.editor = ref(editor)

    def blockBoundingRect(self, block):
        rect = super().blockBoundingRect(block)
        editor = self.editor()
        if editor is None:
            return rect
        exclusion = editor.corner_exclusion
        if exclusion.isEmpty() or not block.isValid() or not block.isVisible():
            return rect
        if block.blockNumber() * editor.fontMetrics().lineSpacing() >= exclusion.bottom() + 1:
            return rect
        margin = self.document().documentMargin()
        full = max(1, editor.viewport().width() - 2 * margin)
        narrow = max(1, exclusion.left() - 2 * margin)
        y = 0.0
        previous = self.document().firstBlock()
        while previous != block:
            y += self.blockBoundingRect(previous).height()
            previous = previous.next()
        layout = block.layout()
        if all(abs(line.width() - (narrow if y + line.y() < exclusion.bottom() + 1 else full)) < .5
               for line in (layout.lineAt(i) for i in range(layout.lineCount()))):
            return rect
        layout.beginLayout()
        height = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLeadingIncluded(True)
            line.setLineWidth(narrow if y + height < exclusion.bottom() + 1 else full)
            line.setPosition(QPointF(margin, height))
            height += line.height()
        layout.endLayout()
        block.setLineCount(layout.lineCount())
        return super().blockBoundingRect(block)


class NoteEditor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.pixel_remainder = 0
        self.corner_exclusion = QRect()
        self.corner_control = None
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.horizontalScrollBar().rangeChanged.connect(self.limit_horizontal_scroll)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document = QTextDocument(self)
        self.note_layout = NoteTextLayout(document, self)
        document.setDocumentLayout(self.note_layout)
        self.setDocument(document)

    def limit_horizontal_scroll(self, minimum, maximum):
        if minimum or maximum:
            self.horizontalScrollBar().setRange(0, 0)

    def update_corner_exclusion(self):
        if self.corner_control is None:
            return
        # Keep the fixed control clear when the document scrolls under it.
        viewport = self.viewport()
        offset = viewport.mapTo(self.window(), QPoint())
        self.corner_exclusion = self.corner_control.geometry().translated(-offset)
        viewport.setMask(QRegion(viewport.rect()).subtracted(
            QRegion(self.corner_exclusion, QRegion.RegionType.Ellipse)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_corner_exclusion()

    def wheelEvent(self, event):
        pixels = event.pixelDelta().y()
        if not pixels or event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.phase() != Qt.ScrollPhase.ScrollUpdate:
                self.pixel_remainder = 0
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        if bar.minimum() == bar.maximum():
            event.ignore()
            return
        # QPlainTextEdit's scrollbar advances in visual lines, even for a pixel gesture.
        step = max(1, self.fontMetrics().lineSpacing())
        self.pixel_remainder += pixels
        lines = int(self.pixel_remainder / step)
        self.pixel_remainder -= lines * step
        if lines:
            bar.setValue(bar.value() - lines)
        event.accept()


class ScrollIndicator(QWidget):
    """Show scroll progress through a compact group of passive dots."""

    COUNT = 5
    STEP = 6

    def __init__(self, parent, scrollbar):
        super().__init__(parent)
        self.scrollbar = scrollbar
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        scrollbar.valueChanged.connect(self.refresh)
        scrollbar.rangeChanged.connect(self.refresh)

    def refresh(self, *_):
        self.update()

    def position(self):
        bar = self.scrollbar
        span = bar.maximum() - bar.minimum()
        return (self.COUNT - 1) * (bar.value() - bar.minimum()) / span if span > 0 else None

    def paintEvent(self, event):
        position = self.position()
        if position is None:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            top = (self.height() - self.STEP * (self.COUNT - 1)) / 2
            for index in range(self.COUNT):
                weight = max(0.0, 1.0 - abs(index - position))
                radius = .85 + .45 * weight
                painter.setBrush(self.parentWidget().control_ink(round(34 + 91 * weight)))
                painter.drawEllipse(QPointF(self.width() / 2, top + index * self.STEP), radius, radius)


class NotesDialog(QDialog):
    HEADER_HEIGHT = 13
    CONTROL_INSET = 6
    MOTION_SETTLE_MS = 85
    BACKDROP_REFRESH_MS = 32
    BACKDROP_ACTIVE_MS = 75
    BACKDROP_IDLE_MS = 150
    BACKDROP_EASE_SECONDS = .070

    def __init__(self, note, settings, *, standalone=False):
        flags = (Qt.WindowType.Window if standalone else Qt.WindowType.Tool) | Qt.WindowType.FramelessWindowHint
        if settings.get('encima', True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.note = note
        self.standalone = standalone
        self.night_material = settings.get('tema') == 'Noche'
        self.light_material = False
        self.material_mix = 0.0
        self.dark_ink = None
        self.backdrop = QImage()
        self.backdrop_bounds = None
        self.displayed_backdrop = QImage()
        self.displayed_source = None
        self.blend_until = self.last_blend = 0.0
        self.backdrop_worker = None
        self.backdrop_token = None
        self.backdrop_divisor = None
        self.in_system_move = False
        self.following = False
        self.last_motion_frame = None
        self.setWindowTitle(str(settings.get('titulo') or 'Notas'))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(275, 170)

        self.editor = NoteEditor()
        self.editor.setAccessibleName('Nota')
        self.editor.setPlaceholderText('Escribí tu nota…')
        self.editor.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor.document().setDocumentMargin(2)
        size = settings.get('letra', 12)
        fonts = QFontDatabase.families()
        family = 'Segoe UI Variable Text' if 'Segoe UI Variable Text' in fonts else 'Segoe UI'
        font = QFont(family, max(10, min(size, 26)) if type(size) is int else 12, QFont.Weight.Normal)
        self.editor.setFont(font)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, self.HEADER_HEIGHT, 13, 12)
        layout.addWidget(self.editor)

        self.feedback = QLabel(self)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setAccessibleName('Estado de la nota')
        self.feedback.hide()
        self.minimize_button = NoteControl(self)
        self.editor.corner_control = self.minimize_button
        self.scroll_indicator = ScrollIndicator(self, self.editor.verticalScrollBar())
        self.corners = (
            ResizeCorner(self, Qt.Edge.TopEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeFDiagCursor),
            ResizeCorner(self, Qt.Edge.TopEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeBDiagCursor),
            ResizeCorner(self, Qt.Edge.BottomEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeBDiagCursor),
            ResizeCorner(self, Qt.Edge.BottomEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeFDiagCursor),
        )
        self.corners[1].setFixedSize(self.CONTROL_INSET, 14)

        self.set_dark_ink(False)

        self.autosave = QTimer(self, interval=220, singleShot=True)
        self.autosave.timeout.connect(self.save)
        self.refresh = QTimer(self, interval=self.BACKDROP_REFRESH_MS, singleShot=True)
        self.refresh.timeout.connect(self.refresh_backdrop)
        self.motion_settle = QTimer(self, interval=self.MOTION_SETTLE_MS, singleShot=True)
        self.motion_settle.timeout.connect(self.finish_motion)
        self.backdrop_poll = QTimer(self, interval=12, timerType=Qt.TimerType.PreciseTimer)
        self.backdrop_poll.timeout.connect(self.read_backdrop)
        self.blend_timer = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.blend_timer.timeout.connect(self.blend_tick)
        self.material_animation = DisplayAnimation(self, self.set_material_mix, 155, QEasingCurve.Type.InOutSine)
        self.saved = ''
        try:
            self.saved = note.read_text(encoding='utf-8')
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as error:
            self.report('No se pudo abrir la nota', error)
            self.editor.setReadOnly(True)
        self.editor.setPlainText(self.saved)
        self.editor.textChanged.connect(self.queue_save)
        self.save_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self, activated=self.save)
        self.editor.setFocus()
        self.resize(440, 270)

    def control_ink(self, opacity):
        return QColor(25, 24, 22, opacity) if self.dark_ink else QColor(255, 255, 255, opacity)

    def set_dark_ink(self, dark):
        if self.dark_ink == dark:
            return
        self.dark_ink = dark
        ink, hint, selection = ('#171614', '#5b574f', '#555044') if dark else ('#ffffff', '#dedede', '#555555')
        self.setStyleSheet(f'''
            QDialog {{ background: transparent; }}
            QPlainTextEdit {{ padding: 0; }}
            QPlainTextEdit, QPlainTextEdit QWidget {{
                background: transparent; color: {ink}; border: none;
                placeholder-text-color: {hint};
                selection-background-color: {selection}; selection-color: white;
            }}
            QLabel {{ color: {ink}; font-size: 11px; }}
            QPushButton#noteMinimize {{
                min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;
                padding: 0; border: none; margin: 0; background: transparent;
            }}
        ''')
        self.minimize_button.update()
        self.scroll_indicator.update()

    def material_tint(self):
        shade = 34 if self.night_material else 48
        mix = self.material_mix
        red, green, blue = (round(shade + (channel - shade) * mix) for channel in (236, 232, 225))
        return QColor(red, green, blue, round(175 + 21 * mix))

    def set_material_mix(self, amount):
        self.material_mix = amount
        frame = self.displayed_backdrop if not self.displayed_backdrop.isNull() else self.backdrop
        background = frame.pixelColor(frame.rect().center()).red() if not frame.isNull() else 0
        tint = self.material_tint()
        alpha = tint.alphaF()
        luminance = tint.green() * alpha + background * (1 - alpha)
        self.set_dark_ink(luminance > (117 if self.dark_ink else 123))
        self.update()

    def confirm_material(self, image):
        light = not self.night_material and backdrop_is_light(image, self.light_material)
        if light == self.light_material:
            return
        self.light_material = light
        amount = float(light)
        if self.displayed_backdrop.isNull():
            self.set_material_mix(amount)
        else:
            self.material_animation.start(self.material_mix, amount)

    def queue_save(self):
        if not self.autosave.isActive() or self.autosave.interval() > 220:
            self.autosave.start(220)

    def minimize(self):
        if self.save():
            if self.standalone:
                self.showMinimized()
            else:
                self.hide()

    def report(self, text, error):
        self.feedback.setText(text)
        self.feedback.setToolTip(str(error))
        self.feedback.adjustSize()
        self.feedback.show()

    def save(self):
        if self.editor.isReadOnly():
            return True
        self.autosave.stop()
        text = self.editor.toPlainText()
        if text == self.saved:
            self.feedback.hide()
            return True
        try:
            self.note.parent.mkdir(parents=True, exist_ok=True)
            file = QSaveFile(str(self.note))
            payload = text.encode('utf-8')
            if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(payload) != len(payload) or not file.commit():
                raise OSError(file.errorString())
        except (OSError, UnicodeError) as error:
            self.report('No se pudo guardar', error)
            self.autosave.start(15_000)
            return False
        self.saved = text
        self.feedback.hide()
        return True

    def reject(self):
        if self.save():
            super().reject()

    def closeEvent(self, event):
        if not self.save():
            event.ignore()
            return
        super().closeEvent(event)

    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.editor.geometry().contains(event.position().toPoint())):
            if self.start_window_move():
                event.accept()
                return
        super().mousePressEvent(event)

    def start_window_move(self):
        handle = self.windowHandle()
        return handle is not None and handle.startSystemMove()

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.MouseButtonPress and isinstance(watched, QWidget)
                and (watched is self or self.isAncestorOf(watched))
                and not self.isMinimized()
                and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and self.start_window_move()):
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        self.refresh.start(0)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        self.reset_backdrop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isVisible() and not self.isMinimized():
            self.queue_backdrop()
        elif event.type() == QEvent.Type.WindowStateChange and self.standalone:
            if self.isMinimized():
                self.reset_backdrop()
            elif self.isVisible():
                self.refresh.start(0)

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometry_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width, height = self.width(), self.height()
        self.feedback.move(14, 2)
        inset = self.CONTROL_INSET
        self.minimize_button.move(width - self.minimize_button.width() - inset, inset)
        self.editor.update_corner_exclusion()
        self.scroll_indicator.setGeometry(width - 10, (height - 30) // 2, 7, 30)
        for corner, pos in zip(self.corners, ((0, 0), (width - self.corners[1].width(), 0),
                                              (0, height - 14), (width - 14, height - 14))):
            corner.move(*pos)
            corner.raise_()
        self.geometry_changed()

    def nativeEvent(self, event_type, message):
        if event_type == b'windows_generic_MSG':
            kind = wintypes.MSG.from_address(int(message)).message
            if kind == 0x0231:  # WM_ENTERSIZEMOVE
                self.in_system_move = True
                self.motion_settle.stop()
                self.follow_motion()
            elif kind == 0x0232:  # WM_EXITSIZEMOVE
                self.in_system_move = False
                self.finish_motion()
        return super().nativeEvent(event_type, message)

    def geometry_changed(self):
        if self.isVisible() and not self.isMinimized():
            if not self.in_system_move:
                self.motion_settle.start()
            self.follow_motion()
            if self.following:
                self.request_backdrop_repaint()

    def follow_motion(self):
        if self.following or capture_mode() or not self.isVisible() or self.isMinimized():
            return
        if self.backdrop_worker is None or self.backdrop.isNull():
            self.queue_backdrop()
            return
        self.refresh.stop()
        self.backdrop_token = None
        self.following = True
        self.last_motion_frame = self.backdrop_worker.latest
        period = max(1 / 60, display_period(screen_for_widget(self)))
        padding = round(56 * self.devicePixelRatioF())
        self.backdrop_worker.submit(int(self.winId()), interval=period, padding=padding)
        self.backdrop_poll.start(8)

    def finish_motion(self):
        if self.following:
            self.following = False
            self.refresh_backdrop()
        else:
            self.queue_backdrop()

    def queue_backdrop(self):
        if (self.isVisible() and not self.isMinimized()
                and not self.following and not capture_mode()
                and (not self.refresh.isActive() or self.refresh.remainingTime() > self.BACKDROP_REFRESH_MS)):
            self.refresh.start(self.BACKDROP_REFRESH_MS)

    def update_capture_mode(self):
        if capture_mode():
            self.refresh.stop()
            self.finish_backdrop()
            self.blend_timer.stop()
            self.update()
        else:
            self.queue_backdrop()

    def refresh_backdrop(self):
        if self.following:
            return
        if (not self.isVisible() or self.isMinimized() or capture_mode()
                or QApplication.platformName() != 'windows'):
            self.finish_backdrop()
            return
        hwnd = int(self.winId())
        bounds = client_bounds(hwnd)
        if self.backdrop_token is not None:
            return
        if bounds is None:
            self.refresh.start(self.BACKDROP_IDLE_MS)
            return
        divisor = max(1, round(5 * self.devicePixelRatioF()))
        if self.backdrop_worker is None or self.backdrop_divisor != divisor:
            if not apply_capture_affinity(self, live=True):
                self.refresh.start(self.BACKDROP_IDLE_MS)
                return
            if self.backdrop_worker is not None:
                self.backdrop_worker.close()
            self.backdrop_worker = None
            try:
                transform = partial(neutral_backdrop, divisor=divisor)
                motion_divisor = max(1, round(divisor * 2 / WindowBackdropCapture.MOTION_DIVISOR))
                self.backdrop_worker = WindowBackdropCapture(
                    reduced=True, frame_filter=transform, motion_filter=partial(neutral_backdrop, divisor=motion_divisor))
            except (OSError, RuntimeError):
                apply_capture_affinity(self, live=False)
                self.refresh.start(self.BACKDROP_IDLE_MS)
                return
            self.backdrop_divisor = divisor
        self.backdrop_token = object()
        capture_deadline = monotonic() + .5
        self.backdrop_deadline = capture_deadline + 1.0
        self.backdrop_worker.submit(hwnd, opening=self.backdrop_token, deadline=capture_deadline)
        self.backdrop_poll.start(12)

    def read_backdrop(self):
        worker = self.backdrop_worker
        if worker is None:
            return
        if capture_mode():
            self.update_capture_mode()
            return
        if worker.error is not None or (not self.following and monotonic() >= self.backdrop_deadline):
            self.finish_backdrop()
            self.refresh.start(self.BACKDROP_IDLE_MS)
            return
        if self.following:
            result = worker.latest
            if result is not None and result is not self.last_motion_frame:
                self.last_motion_frame = result
                _, bounds, image = result
                if not image.isNull() and (bounds != self.backdrop_bounds or image != self.backdrop):
                    self.backdrop = image
                    self.backdrop_bounds = bounds
                    self.request_backdrop_repaint()
            return
        result = worker.opening_latest
        if result is not None and result[0] is self.backdrop_token:
            hwnd, bounds, image = result[1]
            if bounds != client_bounds(hwnd):
                interval = self.BACKDROP_REFRESH_MS
            else:
                interval = self.BACKDROP_IDLE_MS
                if not image.isNull():
                    # The worker confirms the tone twice before publishing at these bounds.
                    if not self.in_system_move and not self.motion_settle.isActive():
                        self.confirm_material(image)
                    if bounds != self.backdrop_bounds or image != self.backdrop:
                        self.backdrop = image
                        self.backdrop_bounds = bounds
                        self.request_backdrop_repaint()
                        interval = self.BACKDROP_ACTIVE_MS
            self.release_backdrop_request()
            if self.in_system_move or self.motion_settle.isActive():
                self.follow_motion()
                if self.following:
                    return
            if not self.refresh.isActive():
                self.refresh.start(interval)

    def release_backdrop_request(self):
        self.backdrop_poll.stop()
        self.backdrop_token = None

    def finish_backdrop(self):
        self.release_backdrop_request()
        self.following = False
        self.last_motion_frame = None
        worker, self.backdrop_worker = self.backdrop_worker, None
        if worker is not None:
            worker.close()
            apply_capture_affinity(self, live=False)

    def reset_backdrop(self):
        self.refresh.stop()
        self.motion_settle.stop()
        self.blend_timer.stop()
        self.material_animation.stop()
        self.in_system_move = False
        self.finish_backdrop()
        self.backdrop = QImage()
        self.backdrop_bounds = None
        self.displayed_backdrop = QImage()
        self.displayed_source = None
        self.light_material = False
        self.set_material_mix(0.0)

    def request_backdrop_repaint(self):
        now = monotonic()
        self.blend_until = now + .28
        if not self.displayed_backdrop.isNull() and not self.blend_timer.isActive():
            self.last_blend = now - .012
            self.blend_timer.start()
        self.update()

    def blend_tick(self):
        if monotonic() >= self.blend_until:
            self.blend_timer.stop()
        self.update()

    def backdrop_source_rect(self, bounds):
        if bounds is None or self.backdrop_bounds is None:
            return QRectF(self.backdrop.rect())
        x, y, width, height = bounds
        left, top, captured_width, captured_height = self.backdrop_bounds
        # Keep the image registered to the desktop as the note moves between two samples.
        width, height = min(width, captured_width), min(height, captured_height)
        x = max(0, min(x - left, captured_width - width))
        y = max(0, min(y - top, captured_height - height))
        sx = self.backdrop.width() / captured_width
        sy = self.backdrop.height() / captured_height
        return QRectF(x * sx, y * sy, width * sx, height * sy)

    def eased_backdrop(self, source):
        frame = self.displayed_backdrop
        sample = self.backdrop.cacheKey(), source
        blending = self.blend_timer.isActive() and not frame.isNull()
        if not blending and self.displayed_source == sample:
            return frame
        now = monotonic()
        elapsed = min(.040, now - self.last_blend)
        if blending and elapsed < .007:
            return frame
        size = source.size().toSize().expandedTo(QSize(1, 1))
        if frame.size() != size:
            frame = QImage(size, QImage.Format.Format_RGB32)
            if blending:
                with QPainter(frame) as painter:
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                    painter.drawImage(frame.rect(), self.displayed_backdrop)
        with QPainter(frame) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if blending:
                painter.setOpacity(-expm1(-elapsed / self.BACKDROP_EASE_SECONDS))
            painter.drawImage(QRectF(frame.rect()), self.backdrop, source)
        self.last_blend = now
        self.displayed_backdrop = frame
        self.displayed_source = None if blending else sample
        return frame

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 18, 18)
            painter.save()
            painter.setClipPath(path)
            if not self.backdrop.isNull():
                source = self.backdrop_source_rect(client_bounds(int(self.winId())))
                painter.drawImage(self.rect(), self.eased_backdrop(source))
            tint = self.material_tint()
            if self.backdrop.isNull():
                tint.setAlpha(248)
            painter.fillRect(self.rect(), tint)
            painter.restore()
            if self.material_mix > 0:
                outline = QPainterPath()
                outline.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 17.5, 17.5)
                edge = QColor(87, 82, 73, round(95 * self.material_mix))
                painter.strokePath(outline, QPen(edge, 1))


def run(note, settings):
    app = QApplication([])
    notes = NotesDialog(note, settings, standalone=True)
    notes.show()
    return app.exec()
