"""Voice overlay and text composer for the desktop assistant."""
from collections import deque
from pathlib import Path
import re
from threading import Event

from PySide6.QtCore import QObject, QEasingCurve, QPoint, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QCursor, QFont, QPainterPath, QRegion, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from animation_timing import DisplayAnimation
from assistant_connection import AssistantConnection
from assistant_context import CONTEXT_LIMIT, FILE_LIMIT, ContextFile, refers_to_copied_text
from assistant_data import Entry, Notebook, literal, write_markdown
from assistant_orb import SpeakingOrb
from assistant_session import AssistantSession
from assistant_settings import AssistantSettings
from assistant_voice import AssistantVoice
from center_ui import GlassDialog

SPOKEN_SENTENCE = re.compile(r'[.!?…][”»"\']?\s+')


class QuestionEdit(QPlainTextEdit):
    submitted = Signal()
    files_dropped = Signal(list)

    def canInsertFromMimeData(self, source):
        return bool(local_files(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        paths = local_files(source)
        if paths:
            self.files_dropped.emit(paths)
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if not self.isReadOnly():
                    self.insertPlainText('\n')
            else:
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def local_files(mime):
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()] if mime.hasUrls() else []


class ImportSignals(QObject):
    finished = Signal(int, object, object)


class ContextImport(QRunnable):
    def __init__(self, generation, paths):
        super().__init__()
        self.generation = generation
        self.paths = paths
        self.signals = ImportSignals()
        self.cancelled = Event()

    def run(self):
        files, rejected = [], []
        for path in self.paths:
            if self.cancelled.is_set():
                break
            try:
                files.append(ContextFile.read(path))
            except (OSError, ValueError):
                rejected.append(path.name)
        self.signals.finished.emit(self.generation, files, rejected)


class QuickAssistant(GlassDialog):
    VOICE_TOP = 8
    OPTICS_HEIGHT = 134
    VOICE_SIZE = QSize(478, 323)
    material_opening_opacity = .995

    def __init__(self, owner, settings):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle('Asistente de Cicerón')
        self.setProperty('voiceOverlay', True)
        self.setProperty('pureGlass', True)
        self.setAcceptDrops(True)
        self.owner = owner
        self.config_path = settings
        self.config_error = ''
        self.connection_dialog = None
        try:
            self.connections = AssistantSettings.load(settings)
        except (KeyError, OSError, TypeError, ValueError):
            self.connections = AssistantSettings()
            self.config_error = 'Revisá la configuración en Conexiones.'
        self.provider = self.connections.text
        self.session = AssistantSession()
        self.import_generation = 0
        self.importing = False
        self.import_task = None
        self.import_deadline = QTimer(self, singleShot=True, interval=12_000)
        self.import_deadline.timeout.connect(self.import_timeout)
        self.copied_text = None
        self.direct_voice = False
        self.voice_review = False
        self.compact_voice = False
        self.voice_waving = False
        self.stream_speech = False
        self.speech_buffer = ''
        self.speech_queue = deque()
        self.expanded = False
        self.saved_turn = 0
        self.awaiting_reveal = False
        self.fade = DisplayAnimation(self, self.apply_reveal, 185, QEasingCurve.Type.OutCubic)
        self.composer_progress = 1.0
        self.composer_reveal = DisplayAnimation(self, self.apply_composer_reveal, 240, QEasingCurve.Type.OutCubic)
        self.connection = AssistantConnection(self)
        self.voice = AssistantVoice(self)
        self.connection.answered.connect(self.answer_received)
        self.connection.failed.connect(self.answer_failed)
        self.connection.chunk.connect(self.append_answer)
        self.voice.listening.connect(lambda: self.set_status('Escuchando…', 'Vos'))
        self.voice.transcribing.connect(self.transcribing)
        self.voice.transcript.connect(self.received_transcript)
        self.voice.preparing_reading.connect(self.preparing_reading)
        self.voice.reading.connect(self.reading)
        self.voice.failed.connect(self.voice_failed)
        self.voice.spoken.connect(self.reading_finished)
        self.voice.ended.connect(self.update_controls)
        self.voice.ended.connect(self.read_next_sentence)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.composer_clip = QWidget()
        self.composer = QWidget(self.composer_clip)
        self.composer.setObjectName('assistantComposer')
        self.composer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self.composer)
        layout.setContentsMargins(12, 10, 12, 10)
        self.answer = QPlainTextEdit(readOnly=True)
        self.answer.setAccessibleName('Conversación del asistente')
        self.answer.setFixedHeight(180)
        self.answer.hide()
        layout.addWidget(self.answer)

        prompt = QHBoxLayout()
        self.question = QuestionEdit()
        self.question.setPlaceholderText('Escribí tu pregunta…')
        self.question.setAccessibleName('Pregunta')
        self.question.setToolTip('Enter para enviar · Shift+Enter para una línea nueva')
        self.question.setFixedHeight(47)
        self.question.submitted.connect(self.send)
        self.question.files_dropped.connect(self.add_files)
        self.question.textChanged.connect(self.forget_copied_text)
        self.attach_button = QPushButton('+')
        self.attach_button.setAutoDefault(False)
        self.attach_button.setAccessibleName('Archivos')
        self.attach_button.setToolTip('Archivos')
        prompt.addWidget(self.attach_button)
        context_menu = QMenu(self.attach_button)
        context_menu.addAction('Añadir archivos de texto…', self.choose_files)
        self.inspect_context = context_menu.addAction('Revisar archivos…', self.preview_context)
        self.attach_button.setMenu(context_menu)
        prompt.addWidget(self.question, 1)
        self.send_button = self.add_button(prompt, '↑', self.send)
        self.send_button.setAccessibleName('Enviar pregunta')
        self.send_button.setToolTip('Enviar pregunta (Enter)')
        self.send_button.setObjectName('primary')
        self.stop_button = self.add_button(prompt, '■', self.stop)
        self.stop_button.setProperty('assistantStop', True)
        self.stop_button.setAccessibleName('Detener operación')
        self.stop_button.setToolTip('Detener operación')
        for button in (self.attach_button, self.send_button, self.stop_button):
            button.setProperty('assistantAction', True)
        layout.addLayout(prompt)
        self.attached = QLabel()
        self.attached.setTextFormat(Qt.TextFormat.PlainText)
        self.attached.setWordWrap(True)
        self.attached.hide()
        layout.addWidget(self.attached)
        footer = QHBoxLayout()
        initial_status = '' if self.provider.url else (self.config_error or 'Elegí un proveedor en Ajustes.')
        self.status = QLabel(initial_status)
        self.status.setAccessibleName('Estado del asistente')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.status, 1)
        self.expand_button = self.add_button(footer, 'Ampliar', self.toggle_expanded)
        self.expand_button.setAccessibleName('Cambiar tamaño de la conversación')
        self.expand_button.hide()
        self.speak_button = self.add_button(footer, 'Leer en voz alta', self.speak)
        self.history_button = QPushButton('⋯')
        self.history_button.setAutoDefault(False)
        self.history_button.setProperty('assistantAction', True)
        self.history_button.setAccessibleName('Acciones de la conversación')
        self.history_button.setToolTip('Acciones de la conversación')
        footer.addWidget(self.history_button)
        conversation = QMenu(self.history_button)
        self.history_button.setMenu(conversation)
        self.reset_action = conversation.addAction('Nueva consulta', self.reset)
        conversation.addSeparator()
        self.copy_action = conversation.addAction('Copiar conversación', self.copy_conversation)
        self.export_action = conversation.addAction('Exportar Markdown…', self.export_conversation)
        self.save_action = conversation.addAction('Guardar último intercambio', self.save_exchange)
        layout.addLayout(footer)
        self.voice_card = QWidget()
        self.voice_card.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        card = QVBoxLayout(self.voice_card)
        card.setContentsMargins(0, 0, 0, 0)
        card.setSpacing(0)
        self.speaking_orb = SpeakingOrb()
        self.voice.level_changed.connect(self.speaking_orb.set_level)
        self.speaking_orb.optics_changed.connect(self.redraw_voice_material)
        self.speaking_orb.clicked.connect(self.press_voice)
        self.speaking_orb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        voice_menu = QMenu(self.speaking_orb)
        voice_menu.addAction('Abrir conversación', self.reveal_composer)
        self.speaking_orb.customContextMenuRequested.connect(
            lambda point: voice_menu.popup(self.speaking_orb.mapToGlobal(point)))
        optics = QWidget()
        optics.setFixedHeight(self.OPTICS_HEIGHT)
        optics_layout = QHBoxLayout(optics)
        optics_layout.setContentsMargins(0, 0, 0, 0)
        optics_layout.addWidget(self.speaking_orb, alignment=Qt.AlignmentFlag.AlignCenter)
        card.addWidget(optics)
        self.voice_info = QFrame()
        self.voice_info.setObjectName('voiceInfo')
        info = QVBoxLayout(self.voice_info)
        info.setContentsMargins(14, 5, 14, 6)
        info.setSpacing(3)
        self.voice_caption = QPlainTextEdit(readOnly=True)
        self.voice_caption.setObjectName('voiceCaption')
        self.voice_caption.setStyleSheet('''
            QPlainTextEdit#voiceCaption {
                background: transparent;
                border: none;
                padding: 0;
                min-height: 64px;
                font-size: 16px;
            }
        ''')
        self.voice_caption.setAccessibleName('Respuesta de voz en texto')
        self.voice_caption.setProperty('plainMaterial', True)
        self.voice_caption.setFixedHeight(64)
        self.voice_caption.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.voice_caption.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.voice_caption.textChanged.connect(self.sync_voice_caption_visibility)
        self.voice_status = QLabel()
        self.voice_status.setObjectName('voicePhase')
        self.voice_status.setTextFormat(Qt.TextFormat.PlainText)
        self.voice_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.voice_status.setProperty('plainMaterial', True)
        phase_row = QHBoxLayout()
        phase_row.setSpacing(8)
        phase_row.addWidget(self.voice_status, 1)
        self.voice_action = self.add_button(phase_row, '', self.speaking_orb.click)
        self.voice_action.setObjectName('voiceAction')
        self.voice_action.setFixedWidth(66)
        self.voice_action.hide()
        info.addLayout(phase_row)
        self.voice_transcript = QLabel()
        self.voice_transcript.setObjectName('voiceTranscript')
        self.voice_transcript.setAccessibleName('Lo que dijiste')
        self.voice_transcript.setTextFormat(Qt.TextFormat.PlainText)
        self.voice_transcript.setFixedHeight(20)
        self.voice_transcript.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.voice_transcript.setProperty('plainMaterial', True)
        info.addWidget(self.voice_transcript)
        info.addWidget(self.voice_caption)
        card.addWidget(self.voice_info, alignment=Qt.AlignmentFlag.AlignHCenter)
        card.addWidget(self.composer_clip, alignment=Qt.AlignmentFlag.AlignHCenter)
        card.addStretch()
        self.close_button = QPushButton('×', self.voice_card)
        self.close_button.setAccessibleName('Cerrar asistente')
        self.close_button.setToolTip('Cerrar asistente (Esc)')
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setAutoDefault(False)
        self.close_button.setFixedSize(26, 26)
        self.close_button.setStyleSheet('''
            QPushButton { color: #242320; background: rgba(247, 244, 236, 220);
                          border: 0; border-radius: 13px; font-size: 19px; padding: 0;
                          min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; }
            QPushButton:hover, QPushButton:focus { background: #fffaf0; }
            QPushButton:pressed { background: #e0d9ce; }
        ''')
        self.close_button.clicked.connect(self.close)
        root.addWidget(self.voice_card)
        self.voice_info.hide()
        self.setFixedSize(self.VOICE_SIZE)
        self.refresh_context()
        self.update_controls()
        self.fit_composer()

    @staticmethod
    def add_button(layout, text, action):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def open_at_cursor(self, *, dictate=False, shortcut=False):
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
            return
        direct = shortcut and not self.voice.busy and self.session.pending is None and not self.importing
        if direct:
            self.set_voice_view(True)
        elif not shortcut:
            self.reveal_composer()
        was_visible = self.isVisible()
        if not was_visible:
            self.dark = self.owner.dark
            windows = QApplication.platformName() == 'windows'
            self.glass = self.owner.glass or windows
            # Adding the first QOpenGLWidget to a visible Windows dialog can
            # recreate its native window, closing and reopening it in Qt.
            if self.glass or windows:
                self.enable_material(True, self.dark)
            self.set_live(False)
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            self.resize_conversation(screen)
            if screen is not None:
                self.position_assistant(screen)
            self.awaiting_reveal = True
            self.apply_reveal(0.0)
            self.show()
            if self.compact_voice and screen is not None:
                self.position_assistant(screen)
            if self.awaiting_reveal and (self.material is None or self.material.opening_opacity is None):
                self.present_material_opening(self.material_opening_opacity)
        self.raise_()
        self.activateWindow()
        (self.speaking_orb if self.compact_voice else self.question).setFocus()
        if was_visible and shortcut and self.compact_voice and (direct or self.voice.microphone is not None):
            self.speaking_orb.launch_wave()
        if direct:
            self.start_voice_turn()
        elif dictate or (shortcut and self.voice.microphone is not None):
            self.dictate()

    def set_voice_view(self, compact):
        if self.compact_voice == compact:
            return
        self.compact_voice = compact
        self.composer_reveal.stop()
        if compact:
            self.composer_clip.hide()
            self.setFixedSize(self.VOICE_SIZE)
            self.update_voice_caption()
        else:
            self.voice_info.hide()
            self.composer_clip.show()
            self.fit_composer()
            if self.isVisible():
                self.speaking_orb.launch_wave()
                self.composer_reveal.start(0.0, 1.0)
            else:
                self.apply_composer_reveal(1.0)

    def fit_composer(self):
        if self.compact_voice:
            return
        width = max(self.VOICE_SIZE.width(), self.answer.width() + 36) if self.expanded else self.VOICE_SIZE.width()
        height = self.composer.layout().sizeHint().height()
        self.composer.resize(width - 12, height)
        self.setFixedSize(width, max(self.VOICE_SIZE.height(), self.OPTICS_HEIGHT + height + 10))
        self.apply_composer_reveal(self.composer_progress)

    def apply_composer_reveal(self, progress):
        self.composer_progress = progress
        width = max(1, round(self.composer.width() * (.22 + .78 * progress)))
        height = max(1, round(self.composer.height() * progress))
        self.composer_clip.setFixedSize(width, height)
        self.composer.move((width - self.composer.width()) // 2, 0)
        self.voice_card.layout().activate()
        self.update_voice_mask()
        self.redraw_voice_material()

    def apply_reveal(self, opacity):
        self.setWindowOpacity(opacity)
        self.speaking_orb.set_reveal(opacity / self.material_opening_opacity)

    def present_material_opening(self, opacity):
        if not self.isVisible():
            return
        if self.awaiting_reveal:
            self.awaiting_reveal = False
            self.fade.start(0.0, opacity)
            self.speaking_orb.launch_wave()
            if not self.compact_voice:
                self.composer_reveal.start(0.0, 1.0)
        elif not self.fade.running:
            self.apply_reveal(opacity)

    def set_live(self, live):
        super().set_live(live)
        if not hasattr(self, 'speaking_orb'):
            return
        self.speaking_orb.set_backdrop(live)
        if self.voice_waving and not live:
            self.update_voice_mask()
        fill = 'rgba(250, 247, 239, 68)' if live else 'rgba(247, 244, 236, 245)'
        self.setStyleSheet(self.styleSheet() + f'''
            QDialog[voiceOverlay="true"] {{ background: transparent; border: none; }}
            QFrame#voiceInfo {{ background: {fill}; border: none; border-radius: 16px; }}
            QFrame#voiceInfo QLabel {{ background: transparent; color: #242323; padding: 0; border: none; }}
            QPlainTextEdit#voiceCaption {{ color: #242323; }}
            QLabel#voiceTranscript {{ font-size: 13px; }}
            QLabel#voicePhase {{ font-size: 12px; }}
        ''')
        self.voice_action.setStyleSheet('''
            QPushButton { color: #fcfaf4; background: #44413d; border: none;
                          border-radius: 10px; padding: 3px 9px; font-size: 12px; min-height: 16px; }
            QPushButton:hover, QPushButton:focus { background: #252421; }
            QPushButton:pressed { background: #151413; }
        ''')
        self.composer.setStyleSheet(f'''
            QWidget#assistantComposer {{ background: {fill}; border-radius: 16px; }}
            QLabel {{ background: transparent; color: #242323; }}
            QPlainTextEdit {{ background: rgba(253, 251, 247, 130); color: #242323;
                              placeholder-text-color: #55524c; border: 1px solid rgba(32, 30, 26, 42); }}
            QPlainTextEdit:focus {{ border-color: #777267; }}
            QPushButton {{ color: #242323; background: rgba(253, 251, 247, 165);
                          border: 1px solid rgba(32, 30, 26, 45); }}
            QPushButton:hover, QPushButton:focus {{ background: #fbf8f1; border-color: #766f62; }}
            QPushButton#primary, QPushButton[assistantStop="true"] {{ background: #44413d; color: #fcfaf4; }}
            QPushButton#primary:hover, QPushButton[assistantStop="true"]:hover {{ background: #252421; }}
            QPushButton[assistantAction="true"] {{ padding: 6px 8px; min-width: 20px;
                                                  min-height: 20px; border-radius: 16px; }}
            QPushButton[assistantAction="true"]::menu-indicator {{ width: 0; }}
        ''')
        self.fit_composer()

    def position_assistant(self, screen):
        area = screen.availableGeometry()
        self.layout().activate()
        target = QPoint(area.center().x() - self.width() // 2, area.top() + self.VOICE_TOP)
        if target != self.pos():
            self.move(target)
        self.update_voice_mask()

    def voice_material_regions(self):
        sphere = QRectF(self.speaking_orb.rect().translated(self.speaking_orb.mapTo(self, QPoint())))
        if self.speaking_orb.wave >= 0.0:
            extra = (SpeakingOrb.WAVE_SIZE - SpeakingOrb.SIZE) / 2
            sphere.adjust(-extra, -extra, extra, extra)
        caption = QRectF()
        surface = self.voice_info if self.compact_voice else self.composer_clip
        if not surface.isHidden():
            caption = QRectF(surface.rect().translated(surface.mapTo(self, QPoint())))
        return sphere, caption

    def update_voice_mask(self):
        sphere, caption = self.voice_material_regions()
        self.voice_waving = self.speaking_orb.wave >= 0.0
        region = QRegion(sphere.toRect(), QRegion.RegionType.Ellipse)
        orb = self.speaking_orb.geometry()
        anchor = self.speaking_orb.parentWidget().mapTo(self.voice_card, orb.center())
        self.close_button.move(anchor + QPoint(52, -38))
        close_rect = self.close_button.rect().translated(self.close_button.mapTo(self, QPoint()))
        region = region.united(QRegion(close_rect, QRegion.RegionType.Ellipse))
        if not caption.isEmpty():
            path = QPainterPath()
            path.addRoundedRect(caption, 16, 16)
            region = region.united(QRegion(path.toFillPolygon().toPolygon()))
        if region != self.mask():
            self.setMask(region)

    def redraw_voice_material(self):
        if self.live and self.material is not None:
            if self.voice_waving != (self.speaking_orb.wave >= 0.0):
                self.update_voice_mask()
            self.material.update()

    def sync_voice_caption_visibility(self):
        if self.voice_caption.document().isEmpty() != self.voice_caption.isHidden():
            self.update_voice_caption()

    def update_voice_caption(self):
        if not self.compact_voice:
            return
        has_answer = not self.voice_caption.document().isEmpty()
        has_transcript = bool(self.voice_transcript.text())
        phase = self.voice_status.text()
        self.voice_status.setVisible(bool(phase))
        self.voice_caption.setVisible(has_answer)
        self.voice_transcript.setVisible(has_transcript)
        self.voice_info.setVisible(bool(phase or has_answer or has_transcript))
        action_width = 0 if self.voice_action.isHidden() else self.voice_action.width() + 8
        width = self.width() - 12 if has_answer or has_transcript else min(
            300, max(110, self.voice_status.fontMetrics().horizontalAdvance(phase) + 32 + action_width))
        self.voice_status.setAlignment(Qt.AlignmentFlag.AlignLeft if has_answer or has_transcript
                                       else Qt.AlignmentFlag.AlignHCenter)
        self.voice_info.setFixedWidth(width)
        self.voice_card.layout().activate()
        self.update_voice_mask()
        self.redraw_voice_material()

    def start_voice_turn(self):
        self.voice_review = False
        self.voice_caption.clear()
        self.set_voice_transcript('')
        if not self.provider.url:
            self.set_status('Tocá la gota para conectar el asistente.')
            self.update_controls()
            return
        self.direct_voice = True
        self.dictate()
        if not self.voice.busy:
            self.direct_voice = False

    def press_voice(self):
        if self.voice.microphone is not None:
            self.dictate()
        elif self.session.pending is not None or self.voice.busy or self.importing:
            self.stop()
        elif self.voice_review:
            self.reveal_composer()
        elif not self.provider.url:
            self.configure_voice()
        elif not self.compact_voice:
            self.dictate()
        else:
            self.start_voice_turn()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible() and self.screen() is not None:
            self.position_assistant(self.screen())

    def reveal_composer(self):
        self.direct_voice = False
        self.voice_review = False
        if self.voice.mode == 'dictate':
            self.voice.stop()
            self.set_status('Dictado detenido.')
        if self.stream_speech or self.speech_queue:
            self.clear_speech()
            if self.voice.mode == 'read':
                self.voice.stop()
        self.set_voice_view(False)
        self.question.setFocus()
        self.update_controls()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.resize_conversation(self.screen())
        self.answer.setFocus()

    def resize_conversation(self, screen):
        self.expand_button.setText('Reducir' if self.expanded else 'Ampliar')
        if screen is not None and self.expanded:
            area = screen.availableGeometry()
            self.answer.setFixedSize(min(790, area.width() - 60), max(180, int(area.height() * .54)))
        else:
            self.answer.setMinimumWidth(0)
            self.answer.setMaximumWidth(16_777_215)
            self.answer.setFixedHeight(180)
        self.fit_composer()

    def configure(self, *, parent=None):
        from assistant_setup import ConnectionSetup

        parent = self if parent is None else parent
        if self.session.pending is not None or self.voice.busy or self.importing:
            QMessageBox.information(parent, 'Conexiones', 'Detené la consulta en curso para cambiar la conexión.')
            return
        dialog = ConnectionSetup(parent, self.config_path, self.connections)
        self.connection_dialog = dialog
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.apply_connections(dialog.settings, dialog.changed_keys)
        finally:
            self.connection_dialog = None
            dialog.deleteLater()

    def configure_voice(self):
        self.reveal_composer()
        self.configure()

    def apply_connections(self, settings, changed_keys):
        changed_text = self.provider != settings.text or self.provider.profile in changed_keys
        self.connections = settings
        self.provider = settings.text
        self.config_error = ''
        if changed_text:
            self.connection.cancel()
            self.session.switch_connection()
            self.cancel_import()
        self.status.setText('Conexiones guardadas.')

    def forget_copied_text(self):
        self.copied_text = None

    def clipboard_for(self, question):
        if not refers_to_copied_text(question):
            return None
        if self.copied_text is not None:
            return self.copied_text
        text = QApplication.clipboard().text().strip()
        if not text:
            raise ValueError('No hay texto copiado.')
        if len(text) > CONTEXT_LIMIT:
            marker = '\n[Texto copiado recortado]'
            text = text[:CONTEXT_LIMIT - len(marker)] + marker
        self.copied_text = text
        return text

    def cancel_import(self):
        self.import_generation += 1
        self.import_deadline.stop()
        if self.import_task is not None:
            self.import_task.cancelled.set()
        self.importing = False
        self.refresh_context()
        self.update_controls()

    def import_timeout(self):
        self.cancel_import()
        self.show_error('El archivo tardó demasiado. Podés seguir escribiendo o usar el portapapeles.')

    def refresh_context(self):
        count = len(self.session.paths)
        self.attached.setText('1 archivo' if count == 1 else f'{count} archivos' if count else '')
        self.attached.setVisible(bool(count))
        self.inspect_context.setEnabled(bool(count))
        self.fit_composer()

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Añadir fuentes de texto', '',
                                                'Texto (*.txt *.md *.csv *.tsv *.json *.log *.rst)')
        self.add_files([Path(path) for path in paths])

    def add_files(self, paths):
        if not paths or self.session.pending is not None or self.voice.busy:
            return
        if self.import_task is not None:
            self.show_error('La lectura de archivos anterior todavía está terminando.')
            return
        existing = self.session.paths
        new = list(dict.fromkeys(path for path in paths if path not in existing))
        if not new:
            return
        if len(new) + len(existing) > FILE_LIMIT:
            self.show_error(f'Podés reunir hasta {FILE_LIMIT} archivos por consulta.')
            return
        self.importing = True
        self.import_generation += 1
        task = ContextImport(self.import_generation, new)
        self.import_task = task
        task.signals.finished.connect(self.finish_import)
        self.status.setText('Leyendo archivos…')
        self.update_controls()
        self.import_deadline.start()
        QThreadPool.globalInstance().start(task)

    def finish_import(self, generation, files, rejected):
        if self.import_task is None or self.import_task.generation != generation:
            return
        self.import_task = None
        if generation != self.import_generation:
            return
        self.import_deadline.stop()
        self.importing = False
        self.session.add_files(files)
        self.refresh_context()
        count = len(files)
        message = 'Un archivo listo para consultar.' if count == 1 else f'{count} archivos listos.' if count else ''
        if rejected:
            names = ', '.join(rejected[:3])
            suffix = f' y {len(rejected) - 3} más' if len(rejected) > 3 else ''
            message += f' No se pudo leer {names}{suffix}. Usá texto de hasta 256 kB por archivo.'
        self.status.setText(message.strip())
        self.update_controls()

    def preview_context(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('Contexto de la pregunta')
        layout = QVBoxLayout(dialog)
        sources = QListWidget()
        sources.setAccessibleName('Fuentes incluidas')
        sources.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        sources.setMaximumHeight(115)
        layout.addWidget(sources)
        partial = QLabel('Fragmentos para la pregunta actual. Al cambiarla, se buscan otros fragmentos en los archivos.')
        partial.setWordWrap(True)
        layout.addWidget(partial)
        preview = QPlainTextEdit(readOnly=True)
        preview.setAccessibleName('Texto que se enviará al preguntar')
        layout.addWidget(preview)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('Listo')
        buttons.rejected.connect(dialog.reject)
        remove = buttons.addButton('Quitar selección', QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(buttons)

        def refresh():
            sources.clear()
            for path in self.session.paths:
                sources.addItem(path.name)
                sources.item(sources.count() - 1).setData(Qt.ItemDataRole.UserRole, str(path))
            preview.setPlainText(self.session.context_for(self.question.toPlainText()))
            remove.setEnabled(False)

        def discard():
            for item in sources.selectedItems():
                path = item.data(Qt.ItemDataRole.UserRole)
                self.session.remove_file(Path(path))
            self.refresh_context()
            refresh()

        sources.itemSelectionChanged.connect(lambda: remove.setEnabled(bool(sources.selectedItems())))
        remove.clicked.connect(discard)
        refresh()
        dialog.resize(610, 390)
        dialog.exec()
        dialog.deleteLater()

    def dragEnterEvent(self, event):
        if local_files(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = local_files(event.mimeData())
        if paths:
            self.add_files(paths)
            event.acceptProposedAction()

    def send(self, *, spoken=False):
        if self.session.pending is not None or self.voice.busy or self.importing:
            return
        question = self.question.toPlainText().strip()
        if not question:
            return
        if not self.provider.url:
            self.show_error(self.config_error or 'Elegí un proveedor para enviar la pregunta.')
            return
        try:
            token = self.connections.token(self.provider.profile)
            copied_text = self.clipboard_for(question)
            request = self.session.begin(question, copied_text=copied_text)
        except (ValueError, RuntimeError) as error:
            self.show_error(str(error))
            return
        try:
            options = {'detailed': request.detailed}
            if spoken:
                options['spoken'] = True
            self.connection.send(self.provider, request.question, request.context, request.messages(), token, **options)
        except ValueError as error:
            self.session.cancel(request.id)
            self.show_error(str(error))
            return
        self.stream_speech = spoken
        self.render_conversation()
        self.set_status('Pensando…' if copied_text is None else 'Pensando · Texto copiado', 'Asistente')
        self.update_controls()

    def append_answer(self, fragment):
        if self.session.pending is not None:
            bar = self.answer.verticalScrollBar()
            at_end = bar.value() == bar.maximum()
            cursor = QTextCursor(self.answer.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(fragment)
            if self.compact_voice:
                self.voice_caption.moveCursor(QTextCursor.MoveOperation.End)
                self.voice_caption.insertPlainText(fragment)
                self.voice_caption.ensureCursorVisible()
            if at_end:
                bar.setValue(bar.maximum())
            if self.voice.mode != 'read':
                self.set_status('Respondiendo…', 'Asistente')
            if self.stream_speech:
                self.speech_buffer += fragment
                while match := SPOKEN_SENTENCE.search(self.speech_buffer):
                    sentence, self.speech_buffer = self.speech_buffer[:match.end()], self.speech_buffer[match.end():]
                    self.speech_queue.append(sentence.strip())
                self.read_next_sentence()

    def answer_received(self, response):
        request = self.session.pending
        if request is None:
            return
        self.session.complete(request.id, response)
        self.question.clear()
        self.refresh_context()
        if not self.compact_voice:
            self.question.setFocus()
        if self.compact_voice:
            self.voice_caption.setPlainText(response)
        if self.stream_speech:
            self.stream_speech = False
            if self.speech_buffer.strip():
                self.speech_queue.append(self.speech_buffer.strip())
            self.speech_buffer = ''
        if self.voice.mode != 'read':
            self.set_status('Respuesta lista.', 'Asistente')
        self.update_controls()
        self.read_next_sentence()

    def answer_failed(self, message):
        request = self.session.pending
        if request is None:
            return
        self.session.cancel(request.id)
        if self.stream_speech:
            self.clear_speech()
            if self.voice.mode == 'read':
                self.voice.stop()
        self.render_conversation()
        self.show_error(message, retry=True)
        self.update_controls()

    def render_conversation(self):
        entries = [(turn.question, turn.answer) for turn in self.session.turns]
        if self.session.pending is not None:
            entries.append((self.session.pending.question, ''))
        self.answer.clear()
        cursor = QTextCursor(self.answer.document())
        normal = QTextCharFormat()
        role = QTextCharFormat()
        role.setFontWeight(QFont.Weight.DemiBold)
        for index, (question, response) in enumerate(entries):
            if index:
                cursor.insertText('\n\n', normal)
            cursor.insertText('Vos', role)
            cursor.insertText(f'\n{question}\n\n', normal)
            cursor.insertText('Asistente', role)
            cursor.insertText(f'\n{response}', normal)
        self.answer.setVisible(bool(entries))
        self.expand_button.setVisible(bool(entries))
        self.answer.verticalScrollBar().setValue(self.answer.verticalScrollBar().maximum())
        self.fit_composer()

    def conversation_markdown(self):
        parts = ['# Conversación en Cicerón']
        for turn in self.session.turns:
            parts.extend(('## Pregunta', literal(turn.question), '## Respuesta', literal(turn.answer)))
        return '\n\n'.join(parts) + '\n'

    def copy_conversation(self):
        QApplication.clipboard().setText(self.conversation_markdown())
        self.status.setText('Conversación copiada.')

    def export_conversation(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Exportar conversación', 'conversacion-ciceron.md', 'Markdown (*.md)')
        if not path:
            return
        try:
            write_markdown(path, self.conversation_markdown())
        except OSError:
            self.show_error('No se pudo exportar la conversación.')
            return
        self.status.setText('Conversación exportada.')

    def save_exchange(self):
        turn = self.session.turns[-1]
        try:
            entry = Entry.create('nota', f'Pregunta\n{turn.question}\n\nRespuesta\n{turn.answer}', turn.context,
                                 topic=turn.question.splitlines()[0][:100], source='Asistente de Cicerón')
            Notebook(self.config_path.parent / 'cuaderno').save(entry)
        except (OSError, ValueError) as error:
            self.show_error(str(error))
            return
        self.saved_turn = len(self.session.turns)
        self.status.setText('Intercambio guardado en el cuaderno.')
        self.update_controls()

    def show_error(self, message, *, retry=False):
        detail = f'{message} La pregunta quedó lista para reintentar.' if retry else message
        brief = self.voice_status.fontMetrics().elidedText(' '.join(message.split()), Qt.TextElideMode.ElideRight, 305)
        self.set_status(brief, detail=detail)
        self.status.setText(message)
        if retry and self.compact_voice:
            self.voice_review = True
            if self.voice_caption.document().isEmpty():
                self.set_voice_transcript('')

    def set_status(self, text, speaker=None, *, detail=None):
        self.status.setText(text)
        self.status.setToolTip(detail or text)
        self.voice_status.setToolTip(detail or (f'{speaker} · {text}' if speaker else text))
        if self.voice_status.text() != text:
            self.voice_status.setText(text)
            self.update_voice_caption()

    def set_voice_transcript(self, text):
        display = ' '.join(text.split())
        self.voice_transcript.setText(f'Vos · {display}' if display else '')
        self.voice_transcript.setToolTip(text)
        self.update_voice_caption()

    def clear_speech(self):
        self.stream_speech = False
        self.speech_buffer = ''
        self.speech_queue.clear()

    def voice_failed(self, message):
        self.clear_speech()
        self.show_error(message)

    def reading_finished(self):
        if not self.stream_speech and not self.speech_queue:
            self.set_status('Lectura terminada.')

    def read_next_sentence(self):
        if self.voice.busy or not self.speech_queue or not self.isVisible():
            return
        try:
            self.voice.start('read', self.speech_queue.popleft(), settings=self.connections)
            self.update_controls()
        except (OSError, ValueError) as error:
            self.voice_failed(str(error))

    def dictate(self):
        if self.voice.microphone is not None:
            self.voice.finish_dictation()
            return
        if self.session.pending is not None or self.importing:
            return
        try:
            if self.voice.start('dictate', settings=self.connections):
                self.set_status('Escuchando…' if self.voice.microphone else 'Preparando micrófono…', 'Vos')
                self.update_controls()
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def transcribing(self):
        self.set_status('Transcribiendo…', 'Vos')
        self.update_controls()

    def received_transcript(self, text):
        spoken, self.direct_voice = self.direct_voice, False
        draft = self.question.toPlainText()
        self.question.setPlainText(' '.join(part for part in (draft, text) if part))
        if self.compact_voice:
            self.set_voice_transcript(text)
        else:
            self.question.setFocus()
        if spoken and not draft.strip() and not self.session.paths and not self.session.clipboard:
            self.send(spoken=True)
            if self.session.pending is None:
                self.voice_review = True
                self.update_controls()
            return
        if spoken:
            self.voice_review = True
            self.set_status('Tocá la gota para revisar las fuentes y enviar.', 'Vos')
            self.update_controls()
            return
        self.set_status('Revisá el dictado y pulsá Enter para preguntar.')

    def speak(self):
        if self.session.pending is not None or self.importing or not self.session.turns:
            return
        try:
            if self.voice.start('read', self.session.turns[-1].answer, settings=self.connections):
                self.update_controls()
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def preparing_reading(self, part, total):
        label = 'Preparando voz sintética'
        self.set_status(f'{label} · {part} de {total}' if total > 1 else f'{label}…', 'Asistente')

    def reading(self, part, total):
        self.set_status(f'Hablando · {part} de {total}' if total > 1 else 'Hablando…', 'Asistente')

    def update_controls(self):
        idle = self.session.pending is None and not self.voice.busy and not self.importing
        turns = len(self.session.turns)
        for control in (self.attach_button, self.reset_action, self.send_button):
            control.setEnabled(idle)
        recording = self.voice.microphone is not None
        self.question.setReadOnly(self.session.pending is not None)
        self.speak_button.setVisible(bool(turns))
        self.speak_button.setEnabled(idle and bool(turns))
        self.copy_action.setEnabled(bool(turns))
        self.export_action.setEnabled(idle and bool(turns))
        self.save_action.setEnabled(idle and turns > self.saved_turn)
        self.history_button.setVisible(bool(turns))
        self.send_button.setVisible(idle)
        self.stop_button.setVisible(not idle)
        action = ''
        if recording:
            self.speaking_orb.set_action('send', 'Enviar dictado')
            action = 'Enviar'
        elif not idle:
            self.speaking_orb.set_action('stop', 'Detener')
            action = 'Detener'
        elif self.voice_review:
            self.speaking_orb.set_action('edit', 'Revisar antes de enviar')
            action = 'Editar'
        elif not self.provider.url:
            self.speaking_orb.set_action('setup', 'Configurar conexión')
        else:
            self.speaking_orb.set_action('mic', 'Hablar')
        self.voice_action.setText(action)
        self.voice_action.setVisible(self.compact_voice and bool(action))
        self.speaking_orb.set_active(self.voice.mode in ('dictate', 'read'))
        self.update_voice_caption()
        self.fit_composer()

    def stop(self):
        request = self.session.pending
        self.connection.cancel()
        self.clear_speech()
        self.voice.stop()
        self.direct_voice = False
        if self.importing:
            self.cancel_import()
        if request is not None:
            self.session.cancel(request.id)
            self.render_conversation()
        self.set_status('Detenido.')
        self.update_controls()

    def pause_for_system(self):
        modal = QApplication.activeModalWidget()
        if modal is not None and (modal.parentWidget() is self or modal is self.connection_dialog):
            modal.reject()
        self.stop()
        self.hide()

    def reset(self):
        if ((self.session.turns or self.session.clipboard or self.session.paths or self.question.toPlainText().strip()) and
                QMessageBox.question(self, 'Nueva consulta',
                                     '¿Empezar otra consulta y limpiar esta conversación del panel?',
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes):
            return
        self.stop()
        self.session.reset()
        self.saved_turn = 0
        self.question.clear()
        self.render_conversation()
        self.cancel_import()
        self.status.clear()
        self.update_controls()

    def hideEvent(self, event):
        self.awaiting_reveal = False
        self.fade.stop()
        self.composer_reveal.stop()
        self.speaking_orb.set_active(False)
        self.direct_voice = False
        self.clear_speech()
        mode = self.voice.mode
        if mode is not None:
            self.voice.stop()
            if self.session.pending is None:
                self.set_status('Dictado detenido.' if mode == 'dictate' else 'Lectura detenida.')
            self.update_controls()
        super().hideEvent(event)
