"""Native glass editor for the bundled notes miniapp."""
from PySide6.QtCore import QIODevice, QRectF, QSaveFile, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QSizeGrip, QVBoxLayout)

from miniapp_ui import MiniappDialog


class NoteTitle(QLabel):
    def mousePressEvent(self, event):
        window = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and window is not None and window.startSystemMove():
            event.accept()
            return
        super().mousePressEvent(event)


class NotesDialog(MiniappDialog):
    def __init__(self, note, settings):
        self.paper = settings.get('tema') != 'Noche'
        size = settings.get('letra', 14)
        self.point_size = min(26, max(10, size)) if type(size) is int else 14
        super().__init__()
        self.note = note
        title = str(settings.get('titulo') or 'Notas de ejemplo')
        self.setWindowTitle(title)
        self.setProperty('notesWindow', True)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(settings.get('encima')))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(350, 250)
        self.resize(510, 350)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 14, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(6)
        heading = NoteTitle(title)
        heading.setObjectName('title')
        heading.setProperty('plainMaterial', True)
        header.addWidget(heading, 1)
        for text, label, action in (('−', 'Minimizar Notas', self.showMinimized), ('×', 'Cerrar Notas', self.close)):
            control = QPushButton(text)
            control.setObjectName('noteWindowControl')
            control.setFixedSize(30, 30)
            control.setAccessibleName(label)
            control.setToolTip(label)
            control.clicked.connect(action)
            header.addWidget(control)
        layout.addLayout(header)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName('noteEditor')
        self.editor.setAccessibleName('Nota')
        self.editor.setPlaceholderText('Escribí tu nota…')
        layout.addWidget(self.editor, 1)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.feedback = QLabel()
        self.feedback.setObjectName('muted')
        self.feedback.setProperty('plainMaterial', True)
        footer.addWidget(self.feedback, 1)
        self.save_button = QPushButton('Guardar')
        self.save_button.setObjectName('primary')
        self.save_button.setFixedHeight(32)
        self.save_button.clicked.connect(self.save)
        footer.addWidget(self.save_button)
        footer.addWidget(QSizeGrip(self), alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(footer)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self, activated=self.save)
        try:
            self.editor.setPlainText(note.read_text(encoding='utf-8'))
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as error:
            self.feedback.setText('No se pudo abrir la nota.')
            self.feedback.setToolTip(str(error))
            self.editor.setReadOnly(True)
            self.save_button.setEnabled(False)
        self.editor.textChanged.connect(self.feedback.clear)
        self.editor.setFocus()
        self.update_style()

    def apply_preferences(self):
        super().apply_preferences()
        # A layered window lets Qt composite the native backdrop on Windows.
        self.setWindowOpacity(.995 if self.glass else 1.0)

    def update_style(self):
        super().update_style()
        dark = (not self.has_light_glass()) if self.live else not self.paper
        fill = ('rgba(24,32,44,34)' if dark else 'rgba(255,244,226,30)') if self.live else (
            '#273140' if dark else '#fffaf1')
        ink = '#f0f4fa' if dark else '#24272e'
        hint = '#bdc7d4' if dark else '#545b66'
        self.setStyleSheet(self.styleSheet() + f'''
            QDialog[notesWindow="true"] {{ background: transparent; }}
            QDialog[notesWindow="true"] QPlainTextEdit#noteEditor {{
                background: {fill}; color: {ink}; placeholder-text-color: {hint};
                font-size: {self.point_size}pt;
                padding: 10px 12px; border-radius: 12px;
                border: 1px solid {'#818b99' if dark else '#a1a5ad'};
                selection-background-color: #436987; selection-color: white;
            }}
            QDialog[notesWindow="true"] QPushButton#noteWindowControl {{
                padding: 0; font-size: 17px; border-radius: 8px;
            }}
        ''')
        self.update()

    def paintEvent(self, event):
        if not self.live:
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setBrush(QColor('#25282c' if self.dark else '#f3f4f6'))
                painter.setPen(QPen(QColor('#83858a' if self.dark else '#c1c3c8'), 1))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 18, 18)

    def save(self):
        if not self.save_button.isEnabled():
            return
        try:
            self.note.parent.mkdir(parents=True, exist_ok=True)
            file = QSaveFile(str(self.note))
            payload = self.editor.toPlainText().encode('utf-8')
            if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(payload) != len(payload) or not file.commit():
                raise OSError(file.errorString())
        except OSError as error:
            self.feedback.setText('No se pudo guardar.')
            self.feedback.setToolTip(str(error))
        else:
            self.feedback.setText('Nota guardada')
            self.feedback.setToolTip('')


def run(note, settings):
    app = QApplication([])
    dialog = NotesDialog(note, settings)
    dialog.show()
    return app.exec()
