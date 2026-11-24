"""A single frosted writing surface for Cicerón's bundled notes."""
from PySide6.QtCore import QEvent, QIODevice, QRectF, QSaveFile, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from focus_alert import gaussian_backdrop
from windows_glass import BackdropCapture, apply_capture_affinity, capture_mode, client_bounds


NOTES_ID = 'local.notas-ejemplo'


def supports_notes(spec):
    return (spec['id'] == NOTES_ID and spec['entrypoint'] == 'notas.pyw'
            and spec.get('data') == {'version': 1, 'files': ['nota.txt']}
            and (1, 0, 0) <= tuple(map(int, spec['version'].split('.'))) <= (1, 3, 0))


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


class NotesDialog(QDialog):
    def __init__(self, note, settings):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        if settings.get('encima'):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.note = note
        self.dark = settings.get('tema') == 'Noche'
        self.backdrop = QImage()
        self.setWindowTitle(str(settings.get('titulo') or 'Notas'))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(275, 170)

        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName('Nota')
        self.editor.setPlaceholderText('Escribí tu nota…')
        self.editor.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.editor.document().setDocumentMargin(2)
        size = settings.get('letra', 13)
        fonts = QFontDatabase.families()
        family = 'Segoe UI Variable Text' if 'Segoe UI Variable Text' in fonts else 'Segoe UI'
        self.editor.setFont(QFont(family, max(10, min(size, 26)) if type(size) is int else 13,
                                  QFont.Weight.DemiBold))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 29, 10, 10)
        layout.addWidget(self.editor)

        self.feedback = QLabel(self)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setAccessibleName('Estado de la nota')
        self.feedback.hide()
        self.controls = []
        for text, label, action in (('−', 'Minimizar Notas', self.minimize), ('×', 'Cerrar Notas', self.close)):
            control = QPushButton(text, self)
            control.setFixedSize(22, 20)
            control.setAccessibleName(label)
            control.setToolTip(label)
            control.setAutoDefault(False)
            control.clicked.connect(action)
            self.controls.append(control)
        self.corners = (
            ResizeCorner(self, Qt.Edge.TopEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeFDiagCursor),
            ResizeCorner(self, Qt.Edge.TopEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeBDiagCursor),
            ResizeCorner(self, Qt.Edge.BottomEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeBDiagCursor),
            ResizeCorner(self, Qt.Edge.BottomEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeFDiagCursor),
        )

        ink, hint, controls, hover, selection = (
            ('#f0f0f0', '#bdbdbd', '#808080', '#3f3f3f', '#555555') if self.dark else
            ('#222222', '#606060', '#8a8a8a', '#dedede', '#595959'))
        self.setStyleSheet(f'''
            QDialog {{ background: transparent; }}
            QPlainTextEdit, QPlainTextEdit QWidget {{
                background: transparent; color: {ink}; border: none;
                placeholder-text-color: {hint};
                selection-background-color: {selection}; selection-color: white;
            }}
            QLabel {{ color: {ink}; font-size: 11px; }}
            QPushButton {{ background: transparent; border: none; color: {controls};
                           border-radius: 5px; font-size: 15px; }}
            QPushButton:hover, QPushButton:focus {{ color: {ink}; background: {hover}; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}
            QScrollBar::handle:vertical {{ background: {controls}; border-radius: 3px; min-height: 24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        ''')

        self.autosave = QTimer(self, interval=350, singleShot=True)
        self.autosave.timeout.connect(self.save)
        self.refresh = QTimer(self, interval=110, singleShot=True)
        self.refresh.timeout.connect(self.refresh_backdrop)
        self.saved = ''
        try:
            self.saved = note.read_text(encoding='utf-8')
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as error:
            self.report('No se pudo abrir la nota', error)
            self.editor.setReadOnly(True)
        self.editor.setPlainText(self.saved)
        self.editor.textChanged.connect(self.autosave.start)
        self.save_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self, activated=self.save)
        self.editor.setFocus()
        self.resize(440, 270)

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
            return False
        self.saved = text
        self.feedback.hide()
        return True

    def minimize(self):
        if self.save():
            self.hide()

    def reject(self):
        if self.save():
            super().reject()

    def closeEvent(self, event):
        if not self.save():
            event.ignore()
            return
        super().closeEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 29:
            if self.windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh.start(0)

    def hideEvent(self, event):
        self.refresh.stop()
        self.backdrop = QImage()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.isVisible():
            self.refresh.start(110)

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.isVisible():
            self.refresh.start(110)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width, height = self.width(), self.height()
        self.feedback.move(15, 9)
        for control, offset in zip(self.controls, (63, 38)):
            control.move(width - offset, 5)
        for corner, pos in zip(self.corners, ((0, 0), (width - 14, 0),
                                              (0, height - 14), (width - 14, height - 14))):
            corner.move(*pos)
            corner.raise_()
        if self.isVisible():
            self.refresh.start(110)

    def refresh_backdrop(self):
        if not self.isVisible() or capture_mode() or not apply_capture_affinity(self, live=True):
            return
        capture = BackdropCapture()
        try:
            bounds = client_bounds(int(self.winId()))
            if bounds is not None:
                image = capture.capture_reduced(bounds)
                blurred = gaussian_backdrop(image, max(1, round(3 * self.devicePixelRatioF())))
                self.backdrop = blurred.convertToFormat(QImage.Format.Format_Grayscale8)
        except (OSError, RuntimeError, ImportError, MemoryError):
            self.backdrop = QImage()
        finally:
            capture.close()
            apply_capture_affinity(self, live=False)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 15, 15)
            painter.save()
            painter.setClipPath(path)
            if not self.backdrop.isNull():
                painter.drawImage(self.rect(), self.backdrop)
            level = 28 if self.dark else 247
            painter.fillRect(self.rect(), QColor(level, level, level, 198 if not self.backdrop.isNull() else 248))
            painter.restore()
            rim = 104 if self.dark else 169
            painter.setPen(QPen(QColor(rim, rim, rim, 160), 1))
            painter.drawPath(path)


def run(note, settings):
    app = QApplication([])
    notes = NotesDialog(note, settings)
    notes.show()
    return app.exec()
