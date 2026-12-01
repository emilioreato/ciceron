"""Voice overlay and text composer for the desktop assistant."""
from collections import deque
from math import ceil
from pathlib import Path
import re
from threading import Event

from PySide6.QtCore import QEvent, QObject, QEasingCurve, QPoint, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QCursor, QPainterPath, QRegion, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from animation_timing import DisplayAnimation
from assistant_connection import AssistantConnection
from assistant_context import FILE_LIMIT, ContextFile, refers_to_copied_text
from assistant_data import Entry, Notebook, literal, write_markdown
from assistant_orb import SpeakingOrb
from assistant_realtime import RealtimeVoice
from assistant_session import AssistantSession
from assistant_settings import AssistantSettings
from assistant_tools import bounded_copied_text
from assistant_voice import AssistantVoice, VoiceStopListener, voice_words
from assistant_widgets import CaptionStrip, CaptionText, ComposerButton, ConversationView
from center_ui import GlassDialog, stylesheet

SPOKEN_SENTENCE = re.compile(r'[.!?…][”»"\']?\s+')

class QuestionEdit(QTextEdit):
    submitted = Signal()
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.document().setDocumentMargin(3)

    def fit_document(self):
        text_height = ceil(self.document().size().height())
        height = max(32, min(text_height, self.fontMetrics().lineSpacing() * 5 + 6))
        changed = self.minimumHeight() != height
        if changed:
            self.setFixedHeight(height)
        margin = max(0, (height - text_height) // 2)
        if self.viewportMargins().top() != margin:
            self.setViewportMargins(0, margin, 0, margin)
        return changed

    def wheelEvent(self, event):
        if self.verticalScrollBar().maximum():
            super().wheelEvent(event)
        else:
            event.ignore()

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
    VOICE_IDLE_MS = 5000
    VOICE_TOP = 0
    CAPTION_TOP = 0
    CAPTION_WIDTH = 360
    COMPOSER_RADIUS = 22
    STRIP_HEIGHT = (SpeakingOrb.WAVE_SIZE - SpeakingOrb.SIZE) // 2
    OPTICS_HEIGHT = SpeakingOrb.SIZE
    VOICE_SIZE = QSize(536, SpeakingOrb.WAVE_SIZE)
    HISTORY_HEIGHT = 190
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
            self.config_error = 'Revisa la configuración en Conexiones.'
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
        self.live_question = ''
        self.live_reply = ''
        self.feedback_kind = ''
        self.voice_waving = False
        self.stream_speech = False
        self.speech_buffer = ''
        self.speech_queue = deque()
        self.expanded = False
        self.saved_turn = 0
        self.awaiting_reveal = False
        self.fade = DisplayAnimation(self, self.apply_reveal, 105, QEasingCurve.Type.OutCubic)
        self.closing_fade = DisplayAnimation(self, self.setWindowOpacity, 170, QEasingCurve.Type.InOutCubic)
        self.closing_fade.finished.connect(self.close)
        self.voice_idle_timer = QTimer(self, singleShot=True, interval=self.VOICE_IDLE_MS,
                                       timerType=Qt.TimerType.PreciseTimer)
        self.voice_idle_timer.timeout.connect(self.close_idle_voice)
        self.caption_timer = QTimer(self, singleShot=True, interval=48)
        self.caption_timer.timeout.connect(self.flush_voice_caption)
        self.caption_pending = False
        self.composer_progress = 1.0
        self.composer_reveal = DisplayAnimation(self, self.apply_composer_reveal, 180, QEasingCurve.Type.OutCubic)
        self.connection = AssistantConnection(self)
        self.voice = AssistantVoice(self)
        self.realtime = RealtimeVoice(self, lambda: QApplication.clipboard().text())
        self.voice_stop = VoiceStopListener(self)
        self.voice_stop.recognized.connect(self.stop_by_voice)
        self.connection.answered.connect(self.answer_received)
        self.connection.failed.connect(self.answer_failed)
        self.connection.chunk.connect(self.append_answer)
        self.voice.transcribing.connect(self.transcribing)
        self.voice.transcript.connect(self.received_transcript)
        self.voice.preparing_reading.connect(self.preparing_reading)
        self.voice.reading.connect(self.reading)
        self.voice.failed.connect(self.voice_failed)
        self.voice.spoken.connect(self.reading_finished)
        self.voice.ended.connect(self.update_controls)
        self.voice.ended.connect(self.read_next_sentence)
        self.realtime.listening.connect(self.update_controls)
        self.realtime.transcribing.connect(self.waiting_for_voice)
        self.realtime.speaking.connect(self.realtime_speaking)
        self.realtime.question_preview.connect(self.set_voice_transcript)
        self.realtime.question.connect(self.realtime_question_ready)
        self.realtime.caption.connect(self.append_voice_caption)
        self.realtime.completed.connect(self.realtime_received)
        self.realtime.failed.connect(self.realtime_failed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.composer_clip = QScrollArea()
        self.composer_clip.setObjectName('assistantComposerScroll')
        self.composer_clip.setFrameShape(QFrame.Shape.NoFrame)
        self.composer_clip.setWidgetResizable(True)
        self.composer_clip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.composer = QWidget()
        self.composer_clip.setWidget(self.composer)
        self.composer_opacity = QGraphicsOpacityEffect(self.composer_clip)
        self.composer_clip.setGraphicsEffect(self.composer_opacity)
        self.composer.setObjectName('assistantComposer')
        self.composer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self.composer)
        layout.setContentsMargins(14, 10, 14, 14)
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)
        layout.addLayout(toolbar)
        self.answer = ConversationView()
        self.answer.setFixedHeight(self.HISTORY_HEIGHT)
        self.answer.hide()
        layout.addWidget(self.answer)

        self.input_group = QFrame(objectName='assistantInput')
        prompt = QHBoxLayout(self.input_group)
        prompt.setContentsMargins(6, 4, 6, 4)
        prompt.setSpacing(6)
        self.question = QuestionEdit()
        self.question.setObjectName('assistantPrompt')
        self.question.setPlaceholderText('Escribe un mensaje…')
        self.question.setAccessibleName('Pregunta')
        self.question.setToolTip('Enter para enviar · Shift+Enter para una línea nueva')
        self.question.fit_document()
        self.question.submitted.connect(self.send)
        self.question.files_dropped.connect(self.add_files)
        self.question.textChanged.connect(self.forget_copied_text)
        self.question.textChanged.connect(self.update_send_button)
        self.prompt_layout_timer = QTimer(self, singleShot=True)
        self.prompt_layout_timer.timeout.connect(self.fit_prompt)
        self.composer.installEventFilter(self)
        self.answer.body.installEventFilter(self)
        self.question.installEventFilter(self)
        self.question.document().documentLayout().documentSizeChanged.connect(self.queue_prompt_layout)
        self.question.cursorPositionChanged.connect(self.queue_prompt_layout)
        self.submitted_draft = None
        self.other_drafts = []
        self.attach_button = ComposerButton('add')
        self.attach_button.setAccessibleName('Añadir archivos de texto')
        self.attach_button.setToolTip('Añadir archivos de texto')
        self.attach_button.clicked.connect(self.choose_files)
        prompt.addWidget(self.attach_button)
        prompt.addWidget(self.question, 1)
        self.send_button = ComposerButton('send')
        self.send_button.setAccessibleName('Enviar mensaje')
        self.send_button.setToolTip('Enviar mensaje')
        self.send_button.clicked.connect(self.send)
        prompt.addWidget(self.send_button)
        self.stop_button = self.icon_button(prompt, 'stop', 'Detener', self.stop)
        for button in (self.attach_button, self.send_button, self.stop_button):
            prompt.setAlignment(button, Qt.AlignmentFlag.AlignBottom)
        self.attached = QPushButton(objectName='assistantSources')
        self.attached.setAutoDefault(False)
        self.attached.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attached.clicked.connect(self.preview_context)
        self.attached.hide()
        layout.addWidget(self.attached, alignment=Qt.AlignmentFlag.AlignLeft)
        self.drafts_button = QPushButton(objectName='assistantSources')
        self.drafts_button.setAutoDefault(False)
        self.drafts_button.setToolTip('Elegir un borrador de esta sesión')
        self.drafts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drafts_menu = QMenu(self.drafts_button)
        self.drafts_menu.aboutToShow.connect(self.populate_drafts)
        self.drafts_button.setMenu(self.drafts_menu)
        self.drafts_button.hide()
        layout.addWidget(self.drafts_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.input_group)
        self.connect_button = QPushButton('Conectar', objectName='assistantConnect')
        self.connect_button.setAutoDefault(False)
        self.connect_button.setAccessibleName('Conectar un proveedor')
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connect_button.clicked.connect(self.configure_voice)
        self.chat_title = QLabel('Cicerón', objectName='assistantChatTitle')
        toolbar.addWidget(self.chat_title, 1)
        self.status = QLabel()
        self.status.setAccessibleName('Estado del asistente')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(self.status, 1)
        self.status.hide()
        self.latest_button = QPushButton('Ir al final', objectName='assistantLatest')
        self.latest_button.setAutoDefault(False)
        self.latest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.latest_button.clicked.connect(self.answer.scroll_to_end)
        self.latest_button.hide()
        self.answer.reading_history.connect(self.latest_button.setVisible)
        toolbar.addWidget(self.latest_button)
        toolbar.addWidget(self.connect_button)
        self.speak_button = self.icon_button(toolbar, 'speaker', 'Leer en voz alta', self.speak)
        self.history_button = self.icon_button(toolbar, 'more', 'Acciones de la conversación')
        toolbar.addSpacing(4)
        self.expand_button = self.icon_button(toolbar, 'expand', 'Ampliar conversación', self.toggle_expanded)
        self.fold_button = self.icon_button(toolbar, 'collapse', 'Volver a la vista de voz',
                                           lambda: self.set_voice_view(True))
        conversation = QMenu(self.history_button)
        self.history_button.setMenu(conversation)
        self.reset_action = conversation.addAction('Nueva consulta', self.reset)
        conversation.addSeparator()
        self.copy_reply_action = conversation.addAction('Copiar última respuesta', self.copy_reply)
        self.copy_action = conversation.addAction('Copiar conversación', self.copy_conversation)
        self.export_action = conversation.addAction('Exportar Markdown…', self.export_conversation)
        self.save_action = conversation.addAction('Guardar último intercambio', self.save_exchange)
        conversation.addSeparator()
        self.connection_action = conversation.addAction('Conexiones…', self.configure_voice)
        self.voice_card = QWidget()
        self.voice_card.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        card = QVBoxLayout(self.voice_card)
        card.setContentsMargins(0, 0, 0, 0)
        card.setSpacing(0)
        strip_slot = QWidget()
        strip_slot.setFixedHeight(self.STRIP_HEIGHT)
        self.voice_info = CaptionStrip(self.voice_card)
        self.voice_info.setFixedWidth(self.CAPTION_WIDTH)
        self.voice_info.clicked.connect(self.reveal_composer)
        self.voice_info.detail.clicked.connect(self.configure_voice)
        strip = QHBoxLayout(self.voice_info)
        strip.setContentsMargins(CaptionStrip.INSET, 0, CaptionStrip.INSET, 0)
        self.voice_caption = CaptionText()
        strip.addWidget(self.voice_caption, 1)
        card.addWidget(strip_slot)
        self.chat_shortcut = QShortcut('Ctrl+Return', self)
        self.chat_shortcut.setEnabled(False)
        self.chat_shortcut.activated.connect(self.reveal_composer)
        self.speaking_orb = SpeakingOrb()
        self.voice.level_changed.connect(self.speaking_orb.set_level)
        self.realtime.level.connect(self.speaking_orb.set_level)
        self.voice.level_changed.connect(self.note_voice_level)
        self.realtime.level.connect(self.note_voice_level)
        for control in (self, self.voice_info, self.speaking_orb):
            control.installEventFilter(self)
        self.speaking_orb.optics_changed.connect(self.redraw_voice_material)
        # Expanding the native window mask during the press can interrupt the click.
        self.speaking_orb.clicked.connect(self.press_voice)
        self.speaking_orb.clicked.connect(self.speaking_orb.launch_wave)
        self.speaking_orb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        voice_menu = QMenu(self.speaking_orb)
        voice_menu.addAction('Abrir conversación', self.reveal_composer)
        voice_menu.addAction('Dictar y revisar', self.dictate_for_review)
        voice_menu.addAction('Cerrar asistente', self.dismiss)
        self.speaking_orb.customContextMenuRequested.connect(
            lambda point: voice_menu.popup(self.speaking_orb.mapToGlobal(point)))
        optics = QWidget()
        optics.setFixedHeight(self.OPTICS_HEIGHT)
        optics_layout = QHBoxLayout(optics)
        optics_layout.setContentsMargins(0, 0, 0, 0)
        optics_layout.addWidget(self.speaking_orb, alignment=Qt.AlignmentFlag.AlignCenter)
        card.addWidget(optics)
        card.addWidget(self.composer_clip, alignment=Qt.AlignmentFlag.AlignHCenter)
        card.addStretch()
        root.addWidget(self.voice_card)
        controls = (self.connect_button, self.latest_button, self.speak_button, self.history_button,
                    self.expand_button, self.fold_button, self.answer, self.attached, self.drafts_button, self.attach_button,
                    self.question, self.send_button, self.stop_button)
        for first, second in zip(controls, controls[1:]):
            QWidget.setTabOrder(first, second)
        self.voice_info.hide()
        self.setFixedSize(self.VOICE_SIZE)
        self.refresh_context()
        self.update_controls()
        self.fit_composer()

    @staticmethod
    def icon_button(layout, icon, name, action=None):
        button = ComposerButton(icon)
        button.setAccessibleName(name)
        button.setToolTip(name)
        if action is not None:
            button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def prepare_voice_opening(self):
        if self.isVisible() or self.material is not None or QApplication.platformName() != 'windows':
            return
        self.dark = self.owner.dark
        self.glass = True
        self.set_voice_view(True)
        self.set_live(False)
        if self.owner.glass:
            self.enable_material(True, self.dark)
            self.winId()

    def open_at_cursor(self, *, dictate=False, shortcut=False):
        if shortcut and self.turn_in_progress and not self.closing_fade.running:
            self.press_voice()
            return
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
            return
        if self.closing_fade.running:
            self.closing_fade.stop()
            self.fade.start(self.windowOpacity(), self.material_opening_opacity)
        direct = shortcut and not self.turn_in_progress
        if direct:
            self.start_voice_turn()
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
            self.apply_reveal(self.material_opening_opacity if self.compact_voice else 0.0)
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
        if not direct and (dictate or (shortcut and self.voice.microphone is not None)):
            self.dictate()
        self.note_voice_activity()

    def set_voice_view(self, compact):
        if self.compact_voice == compact:
            return
        self.compact_voice = compact
        self.chat_shortcut.setEnabled(compact)
        self.composer_reveal.stop()
        if compact:
            self.composer_clip.hide()
            self.setFixedSize(self.VOICE_SIZE)
            self.speaking_orb.setFocus()
            self.update_voice_caption()
            self.note_voice_activity()
        else:
            self.voice_idle_timer.stop()
            self.caption_timer.stop()
            self.caption_pending = False
            self.voice_info.hide()
            self.composer_clip.show()
            self.fit_composer()
            if self.isVisible():
                self.speaking_orb.launch_wave()
                self.composer_reveal.start(0.0, 1.0)
            else:
                self.apply_composer_reveal(1.0)

    def fit_composer(self, screen=None):
        if self.compact_voice:
            return
        screen = screen or self.screen()
        available_width = screen.availableGeometry().width() if screen else self.VOICE_SIZE.width()
        width = min(830 if self.expanded else self.VOICE_SIZE.width(), available_width)
        layout = self.composer.layout()
        if not self.expanded and not self.answer.isHidden():
            lines = self.answer.messages
            natural_height = lines.totalHeightForWidth(self.answer.viewport().width())
            if natural_height < 0:
                natural_height = lines.sizeHint().height()
            self.answer.setFixedHeight(min(self.HISTORY_HEIGHT, max(44, natural_height)))
        if self.question.fit_document():
            self.question.parentWidget().layout().invalidate()
            layout.invalidate()
        height = max(layout.sizeHint().height(), layout.heightForWidth(width - 12))
        overhead = self.STRIP_HEIGHT + self.OPTICS_HEIGHT + 9
        available = screen.availableGeometry().bottom() - screen.geometry().top() + 1 if screen else height + overhead
        visible_height = min(height, max(self.VOICE_SIZE.height(), available) - overhead)
        self.composer.setFixedHeight(height)
        self.composer_clip.setFixedSize(width - 12, visible_height)
        self.setFixedSize(width, max(self.VOICE_SIZE.height(), overhead + visible_height))
        self.apply_composer_reveal(self.composer_progress)

    def queue_prompt_layout(self):
        if not self.prompt_layout_timer.isActive():
            self.prompt_layout_timer.start(0)

    def fit_prompt(self):
        self.fit_composer()
        if self.question.hasFocus() and self.composer_clip.verticalScrollBar().maximum() > 0:
            caret = self.question.viewport().mapTo(self.composer, self.question.cursorRect().center())
            self.composer_clip.ensureVisible(caret.x(), caret.y(), 0, self.question.fontMetrics().height())

    def apply_composer_reveal(self, progress):
        self.composer_progress = progress
        self.composer_opacity.setOpacity(.22 + .78 * progress)
        self.composer_opacity.setEnabled(progress < 1.0)
        self.voice_card.layout().activate()
        self.update_voice_mask()
        self.redraw_voice_material()

    def apply_reveal(self, opacity):
        self.setWindowOpacity(opacity)
        self.speaking_orb.set_reveal(opacity / self.material_opening_opacity)

    def present_material_opening(self, opacity):
        if not self.isVisible() or self.closing_fade.running:
            return
        if self.awaiting_reveal:
            self.awaiting_reveal = False
            if self.compact_voice and self.live and self.windowOpacity() >= opacity - .004:
                self.fade.start(.82, opacity)
            elif self.windowOpacity() < opacity - .004:
                self.fade.start(max(.16, self.windowOpacity()), opacity)
            self.speaking_orb.launch_wave()
            if not self.compact_voice:
                self.composer_reveal.start(0.0, 1.0)
        elif not self.fade.running:
            self.apply_reveal(opacity)

    def set_live(self, live):
        if not hasattr(self, 'speaking_orb'):
            super().set_live(live)
            return
        appearance = (live, self.dark, self.glass, bool(live and self.material is not None and self.material.light))
        self.speaking_orb.set_backdrop(live)
        if self.voice_waving and not live:
            self.update_voice_mask()
        if appearance == getattr(self, '_voice_appearance', None):
            return
        super().set_live(live)
        self._voice_appearance = appearance
        fill = 'transparent' if live else '#292b30'
        self.voice_info.set_live(live)
        controls = '''
            QPushButton[assistantIcon="action"], QPushButton[assistantIcon="connection"] {
                padding: 0; border: 0;
            }
            QPushButton[assistantIcon="action"] { min-width: 30px; min-height: 30px; }
            QPushButton[assistantIcon="connection"] { min-width: 24px; min-height: 24px; }
            QMenu { background: #292b30; color: #f0f1f5; padding: 5px;
                    border: 1px solid #56585d; border-radius: 10px; }
            QMenu::item { padding: 7px 14px; border-radius: 6px; }
            QMenu::item:selected { background: #3b414e; }
            QMenu::item:disabled { color: #858b96; }
            QMenu::separator { height: 1px; background: #45474d; margin: 4px 8px; }
        '''
        self.setStyleSheet(self.styleSheet() + controls + '''
            QDialog[voiceOverlay="true"] { background: transparent; border: none; }
        ''')
        self.composer.setStyleSheet(controls + f'''
            QWidget#assistantComposer {{ background: {fill}; border: 1px solid {'transparent' if live else '#505258'};
                border-radius: {self.COMPOSER_RADIUS}px; }}
            QWidget#assistantMessages, QScrollArea#assistantHistory, QScrollArea#assistantHistory > QWidget {{
                background: transparent; border: 0;
            }}
            QLabel {{ background: transparent; color: #e4e6eb; padding: 0; font-size: 12px;
                font-family: "Segoe UI Variable Text", "Segoe UI"; }}
            QLabel#assistantChatTitle {{ font-weight: 600; padding-left: 5px; font-size: 13px; }}
            QPushButton#assistantSources, QPushButton#assistantConnect, QPushButton#assistantLatest {{
                color: #f1f2f5; background: rgba(235,240,250,20); border: 1px solid rgba(235,240,250,55);
                border-radius: 11px; padding: 3px 10px; font-size: 12px;
            }}
            QPushButton#assistantSources:hover, QPushButton#assistantConnect:hover, QPushButton#assistantLatest:hover {{
                background: rgba(235,240,250,38); }}
            QPushButton#assistantSources:focus, QPushButton#assistantConnect:focus, QPushButton#assistantLatest:focus {{
                border-color: #b7d7fa; }}
            QLabel#userBubble, QLabel#assistantReply {{ color: #eef0f4; font-size: 14px; border: none; }}
            QLabel#userBubble {{ background: rgba(227,235,249,33); padding: 7px 12px; border-radius: 14px; }}
            QLabel#assistantReply {{ padding: 4px 6px; }}
            QFrame#assistantInput {{
                background: rgba(19,20,24,55); border: 1px solid rgba(235,238,245,42);
                border-radius: 20px;
            }}
            QFrame#assistantInput[editing="true"] {{ border-color: rgba(218,231,249,132); }}
            QTextEdit#assistantPrompt {{ color: #eff1f5; placeholder-text-color: #c2c7d0;
                background: transparent; border: 0;
                font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 14px;
            }}
            QScrollBar:vertical {{ width: 7px; background: transparent; margin: 0; }}
            QScrollBar::handle:vertical {{ background: rgba(239,244,251,79); border-radius: 3px; min-height: 20px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        ''')
        self.composer_clip.setStyleSheet('QScrollArea#assistantComposerScroll { background: transparent; border: 0; }')
        self.composer_clip.viewport().setAutoFillBackground(False)
        self.fit_composer()

    def position_assistant(self, screen):
        area = screen.availableGeometry()
        self.layout().activate()
        target = QPoint(area.center().x() - self.width() // 2, screen.geometry().top() + self.VOICE_TOP)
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
        if self.compact_voice and not self.voice_info.isHidden():
            self.voice_info.move((self.width() - self.voice_info.width()) // 2, self.CAPTION_TOP)
        sphere, caption = self.voice_material_regions()
        self.voice_waving = self.speaking_orb.wave >= 0.0
        region = QRegion(sphere.toRect(), QRegion.RegionType.Ellipse)
        if not caption.isEmpty():
            path = QPainterPath()
            if self.compact_voice:
                path = CaptionStrip.outline(caption)
            else:
                path.addRoundedRect(caption, self.COMPOSER_RADIUS, self.COMPOSER_RADIUS)
            region |= QRegion(path.toFillPolygon().toPolygon())
        if region != self.mask():
            self.setMask(region)

    def redraw_voice_material(self):
        if self.live and self.material is not None:
            if self.voice_waving != (self.speaking_orb.wave >= 0.0):
                self.update_voice_mask()
            self.material.update()

    def update_voice_caption(self):
        self.caption_pending = False
        if not self.compact_voice:
            return
        opening = self.realtime.microphone_opening is not None
        recording = self.realtime.microphone is not None or (
            self.voice.mode == 'dictate' and (self.voice.microphone is not None or self.voice.process_pending))
        line = ' '.join((self.live_reply or self.live_question).split())
        if self.feedback_kind == 'error':
            line = self.status.text()
        elif opening:
            line = 'Preparando el micrófono…'
        elif self.realtime.busy and not recording and not self.live_reply:
            line = self.status.text() or 'Pensando…'
        elif not line:
            line = 'Escuchando…' if recording else self.status.text() or 'Escribir mensaje'
        missing_provider = not self.provider.url
        self.voice_info.set_missing_provider(missing_provider)
        inset = CaptionStrip.DETAIL_INSET if missing_provider else CaptionStrip.INSET
        layout = self.voice_info.layout()
        if layout.contentsMargins().left() != inset:
            layout.setContentsMargins(inset, 0, inset, 0)
        self.voice_info.show()
        self.voice_info.raise_()
        self.voice_caption.show_line(line, keep_start=self.feedback_kind == 'error')
        detail = self.status.toolTip() if self.feedback_kind == 'error' else line
        self.voice_info.setAccessibleDescription(detail)
        write_hint = 'Abrir conversación y escribir (Ctrl+Enter)'
        self.voice_info.setToolTip(f'{detail}\n{write_hint}' if detail != 'Escribir mensaje' else write_hint)
        self.voice_card.layout().activate()
        self.update_voice_mask()
        self.redraw_voice_material()

    def update_stream_caption(self, *, first=False):
        if not self.compact_voice:
            return
        if first or not self.caption_timer.isActive():
            self.update_voice_caption()
            self.caption_timer.start()
        else:
            self.caption_pending = True

    def flush_voice_caption(self):
        if self.caption_pending:
            self.update_voice_caption()
            self.caption_timer.start()

    def start_voice_turn(self):
        self.voice_review = False
        self.live_question = self.live_reply = ''
        self.feedback_kind = ''
        if not self.provider.url:
            self.set_status('')
            self.update_controls()
            return
        with_sources = bool(self.session.paths or self.session.clipboard or self.question.toPlainText().strip())
        try:
            self.session.ensure_available()
        except ValueError as error:
            self.show_error(str(error))
            return
        if (not with_sources and self.connections.realtime and self.provider.profile == 'openai'
                and self.realtime.available):
            try:
                self.realtime.start(self.connections.token('openai'), self.session.history(), self.connections.realtime_voice)
            except (OSError, ValueError) as error:
                self.show_error(str(error))
            else:
                self.set_status('Escuchando…')
            self.update_controls()
            return
        self.direct_voice = True
        self.dictate(end_on_pause=not with_sources and self.connections.dictate.service != 'windows')
        if not self.voice.busy:
            self.direct_voice = False

    def press_voice(self):
        if self.closing_fade.running:
            return
        if self.realtime.microphone is not None:
            self.realtime.finish_recording()
            self.update_controls()
        elif self.voice.microphone is not None:
            self.dictate()
        elif self.turn_in_progress:
            self.stop()
        elif self.voice_review:
            self.reveal_composer()
        elif not self.provider.url:
            self.configure_voice()
        elif not self.compact_voice and (self.question.toPlainText().strip() or self.session.paths or self.session.clipboard):
            self.dictate()
        else:
            self.start_voice_turn()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible() and self.screen() is not None:
            self.position_assistant(self.screen())

    def reveal_composer(self):
        self.voice_review = False
        self.set_voice_view(False)
        if self.isVisible() and not self.isActiveWindow():
            self.activateWindow()
        self.question.setFocus()
        self.update_controls()

    def dictate_for_review(self):
        self.reveal_composer()
        self.dictate()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.resize_conversation(self.screen())
        (self.question if self.answer.isHidden() else self.answer).setFocus()

    def resize_conversation(self, screen):
        name = 'Reducir conversación' if self.expanded else 'Ampliar conversación'
        self.expand_button.setAccessibleName(name)
        self.expand_button.setToolTip(name)
        self.expand_button.symbol = 'restore' if self.expanded else 'expand'
        self.expand_button.update()
        if screen is not None and self.expanded:
            area = screen.availableGeometry()
            self.answer.setFixedHeight(max(self.HISTORY_HEIGHT, int(area.height() * .48)))
        else:
            self.answer.setMinimumWidth(0)
            self.answer.setMaximumWidth(16_777_215)
            self.answer.setFixedHeight(self.HISTORY_HEIGHT)
        self.fit_composer(screen)

    def configure(self, *, parent=None):
        from assistant_setup import ConnectionSetup

        parent = self if parent is None else parent
        if self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing:
            QMessageBox.information(parent, 'Conexiones', 'Detén la consulta en curso para cambiar la conexión.')
            return
        dialog = ConnectionSetup(parent, self.config_path, self.connections)
        if parent is self:
            dialog.setStyleSheet(stylesheet(dark=True, glass=False, neutral=True))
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
        self.set_status('Conexiones guardadas.')
        self.update_controls()

    def forget_copied_text(self):
        self.copied_text = None

    def clipboard_for(self, question):
        if not refers_to_copied_text(question):
            return None
        if self.copied_text is not None:
            return self.copied_text
        self.copied_text = bounded_copied_text(lambda: QApplication.clipboard().text())
        return self.copied_text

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
        self.show_error('El archivo tardó demasiado. Puedes seguir escribiendo o usar el portapapeles.')

    def refresh_context(self):
        count = len(self.session.paths)
        self.attached.setText('Revisar 1 archivo' if count == 1 else f'Revisar {count} archivos')
        self.attached.setToolTip('\n'.join(path.name for path in self.session.paths))
        self.attached.setVisible(bool(count))
        self.fit_composer()

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Añadir fuentes de texto', '',
                                                'Texto (*.txt *.md *.csv *.tsv *.json *.log *.rst)')
        self.add_files([Path(path) for path in paths])

    def add_files(self, paths):
        if not paths or self.session.pending is not None or self.voice.busy or self.realtime.busy:
            return
        if self.import_task is not None:
            self.show_error('La lectura de archivos anterior todavía está terminando.')
            return
        existing = self.session.paths
        new = list(dict.fromkeys(path for path in paths if path not in existing))
        if not new:
            return
        if len(new) + len(existing) > FILE_LIMIT:
            self.show_error(f'Puedes reunir hasta {FILE_LIMIT} archivos por consulta.')
            return
        self.importing = True
        self.import_generation += 1
        task = ContextImport(self.import_generation, new)
        self.import_task = task
        task.signals.finished.connect(self.finish_import)
        self.set_status('Leyendo archivos…')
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
            message += f' No se pudo leer {names}{suffix}. Usa texto de hasta 256 kB por archivo.'
        self.set_status(message.strip())
        self.update_controls()

    def preview_context(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('Contexto de la pregunta')
        dialog.setStyleSheet(stylesheet(dark=True, glass=False, neutral=True))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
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
        buttons.button(QDialogButtonBox.StandardButton.Close).setObjectName('primary')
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
        question = self.question.toPlainText().strip()
        if self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing:
            if question and not self.compact_voice:
                self.set_status('Espera o detén la acción para enviar.')
            return
        if not question:
            return
        if not self.provider.url:
            self.show_error(self.config_error or 'Elige un proveedor para enviar la pregunta.')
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
        self.submitted_draft = self.question.toPlainText(), self.copied_text
        self.question.clear()
        self.stream_speech = spoken
        if spoken:
            self.voice_stop.start()
        self.live_reply = ''
        self.answer.scroll_to_end()
        self.render_conversation()
        self.set_status('Pensando…' if copied_text is None else 'Texto copiado')
        self.update_controls()

    def append_answer(self, fragment):
        if self.session.pending is not None:
            self.append_voice_caption(fragment)
            if self.voice.mode != 'read' and self.status.text() != 'Respondiendo…':
                self.set_status('Respondiendo…')
            if self.stream_speech:
                self.speech_buffer += fragment
                while match := SPOKEN_SENTENCE.search(self.speech_buffer):
                    sentence, self.speech_buffer = self.speech_buffer[:match.end()], self.speech_buffer[match.end():]
                    self.speech_queue.append(sentence.strip())
                self.read_next_sentence()

    def append_voice_caption(self, fragment):
        first = not self.live_reply
        self.live_reply += fragment
        self.answer.set_live_message(self.live_reply, False)
        if self.answer.isHidden():
            self.answer.show()
            self.fit_composer()
        self.update_stream_caption(first=first)
        self.note_voice_activity()

    def realtime_received(self, result):
        request = self.session.begin(result.question or 'Consulta por voz', copied_text=result.context)
        self.session.complete(request.id, result.answer)
        self.live_reply = result.answer
        self.render_conversation()
        self.set_status('La respuesta alcanzó el límite de voz.' if result.limited else '')
        self.update_controls()

    def realtime_failed(self, message):
        transcript = self.live_question
        if transcript:
            self.recover_draft(transcript, None)
        self.show_error(message, retry=bool(transcript))
        self.render_conversation()
        self.update_controls()

    def answer_received(self, response):
        request = self.session.pending
        if request is None:
            return
        self.session.complete(request.id, response)
        self.submitted_draft = None
        self.refresh_context()
        self.live_reply = response
        self.render_conversation()
        if self.stream_speech:
            self.stream_speech = False
            if self.speech_buffer.strip():
                self.speech_queue.append(self.speech_buffer.strip())
            self.speech_buffer = ''
        if self.voice.mode != 'read':
            self.set_status('')
        self.update_controls()
        self.read_next_sentence()

    def answer_failed(self, message):
        request = self.session.pending
        if request is None:
            return
        self.session.cancel(request.id)
        self.restore_submitted_draft()
        if self.stream_speech:
            self.clear_speech()
            if self.voice.mode == 'read':
                self.voice.stop()
        self.render_conversation()
        self.show_error(message, retry=True)
        self.update_controls()

    def restore_submitted_draft(self):
        if self.submitted_draft is None:
            return
        sent, copied = self.submitted_draft
        self.submitted_draft = None
        self.recover_draft(sent, copied)

    def recover_draft(self, text, copied):
        if self.question.toPlainText().strip():
            self.other_drafts.append((text, copied))
            self.refresh_drafts()
        else:
            self.question.setPlainText(text)
            self.copied_text = copied

    def refresh_drafts(self):
        count = len(self.other_drafts)
        self.drafts_button.setText(f'Borradores ({count})')
        self.drafts_button.setVisible(bool(count))

    def populate_drafts(self):
        self.drafts_menu.clear()
        for index in reversed(range(len(self.other_drafts))):
            text = ' '.join(self.other_drafts[index][0].split())
            preview = text if len(text) <= 56 else text[:55] + '…'
            action = self.drafts_menu.addAction(preview.replace('&', '&&'))
            action.triggered.connect(lambda checked=False, i=index: self.open_draft(i))

    def open_draft(self, index):
        text, copied = self.other_drafts.pop(index)
        current = self.question.toPlainText()
        if current.strip():
            self.other_drafts.append((current, self.copied_text))
        self.question.setPlainText(text)
        self.copied_text = copied
        self.refresh_drafts()
        self.question.setFocus()

    def render_conversation(self):
        entries = [(turn.question, turn.answer) for turn in self.session.turns]
        if self.session.pending is not None:
            entries.append((self.session.pending.question, ''))
        self.answer.show_messages(entries)
        self.answer.setVisible(bool(entries))
        self.fit_composer()

    def conversation_markdown(self):
        parts = ['# Conversación en Cicerón']
        for turn in self.session.turns:
            parts.extend(('## Pregunta', literal(turn.question), '## Respuesta', literal(turn.answer)))
        return '\n\n'.join(parts) + '\n'

    def copy_conversation(self):
        QApplication.clipboard().setText(self.conversation_markdown())
        self.set_status('Conversación copiada.')

    def copy_reply(self):
        QApplication.clipboard().setText(self.session.turns[-1].answer)
        self.set_status('Respuesta copiada.')

    def export_conversation(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Exportar conversación', 'conversacion-ciceron.md', 'Markdown (*.md)')
        if not path:
            return
        try:
            write_markdown(path, self.conversation_markdown())
        except OSError:
            self.show_error('No se pudo exportar la conversación.')
            return
        self.set_status('Conversación exportada.')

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
        self.set_status('Intercambio guardado en el cuaderno.')
        self.update_controls()

    def show_error(self, message, *, retry=False):
        detail = f'{message} Puedes volver a enviar la pregunta.' if retry else message
        self.set_status(message, detail=detail, marker='error')
        if retry and self.compact_voice:
            self.voice_review = True

    def set_status(self, text, *, detail=None, marker=''):
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self.chat_title.setVisible(not text)
        self.status.setToolTip(detail or text)
        self.feedback_kind = marker
        self.update_voice_caption()

    def set_voice_transcript(self, text):
        first = not self.live_question
        self.live_question = text
        if text:
            self.note_voice_activity()
        if self.realtime.busy and text:
            if self.answer.isHidden():
                self.answer.show()
                self.fit_composer()
            if not self.live_reply:
                self.answer.set_live_message(text, True)
        self.update_stream_caption(first=first)

    def waiting_for_voice(self):
        self.voice_stop.start()
        self.set_status('Enviando…')
        self.update_controls()

    def realtime_question_ready(self, text):
        if self.status.text() == 'Enviando…':
            self.set_status('Pensando…')
        self.set_voice_transcript(text)

    def realtime_speaking(self):
        self.set_status('Respondiendo…')
        self.update_controls()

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
            text = ' '.join(self.speech_queue)
            self.speech_queue.clear()
            self.voice.start('read', text, settings=self.connections)
            self.update_controls()
        except (OSError, ValueError) as error:
            self.voice_failed(str(error))

    def dictate(self, *, end_on_pause=False):
        if self.voice.microphone is not None:
            self.voice.finish_dictation()
            return
        if self.session.pending is not None or self.realtime.busy or self.importing:
            return
        try:
            options = {'end_on_pause': True} if end_on_pause else {}
            if self.voice.start('dictate', settings=self.connections, **options):
                self.set_status('Escuchando…' if self.voice.microphone is not None else '')
                self.update_controls()
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def transcribing(self):
        self.set_status('Transcribiendo…')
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
            self.set_status('Revisa las fuentes antes de enviar.')
            self.update_controls()
            return
        self.set_status('Revisa el dictado y pulsa Enter para enviar.')

    def speak(self):
        if self.session.pending is not None or self.realtime.busy or self.importing or not self.session.turns:
            return
        try:
            if self.voice.start('read', self.session.turns[-1].answer, settings=self.connections):
                self.update_controls()
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def preparing_reading(self, part, total):
        label = 'Preparando voz sintética'
        self.set_status(f'{label} · {part} de {total}' if total > 1 else f'{label}…')

    def reading(self, part, total):
        self.set_status(f'Hablando · {part} de {total}' if total > 1 else 'Hablando…')

    @property
    def turn_in_progress(self):
        return self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing

    @property
    def voice_response_in_progress(self):
        return ((self.realtime.busy and self.realtime.microphone is None and self.realtime.microphone_opening is None)
                or self.stream_speech or
                bool(self.speech_queue) or self.voice.mode == 'read')

    def stop_by_voice(self, command):
        if not self.voice_response_in_progress:
            return
        # A speaker can feed its own words back into the local recognizer.
        queued_words = ''.join(text for _, text in self.realtime.captions)
        recent_output = voice_words((self.live_reply + queued_words)[-320:])
        if f' {voice_words(command)} ' not in f' {recent_output} ':
            self.stop()

    def update_send_button(self):
        self.send_button.setEnabled(not self.turn_in_progress and bool(self.question.toPlainText().strip()))

    def update_controls(self):
        idle = not self.turn_in_progress
        if not self.voice_response_in_progress:
            self.voice_stop.stop()
        turns = len(self.session.turns)
        for control in (self.attach_button, self.attached, self.reset_action, self.connection_action, self.connect_button):
            control.setEnabled(idle)
        self.update_send_button()
        recording = self.voice.microphone is not None or self.realtime.microphone is not None
        self.connect_button.setVisible(not self.provider.url)
        self.speak_button.setVisible(bool(turns))
        self.speak_button.setEnabled(idle and bool(turns))
        self.copy_action.setEnabled(bool(turns))
        self.copy_reply_action.setEnabled(bool(turns))
        self.export_action.setEnabled(idle and bool(turns))
        self.save_action.setEnabled(idle and turns > self.saved_turn)
        self.send_button.setVisible(idle)
        self.stop_button.setVisible(not idle)
        stop_label = ('Cancelar dictado' if recording or self.voice.mode == 'dictate' or self.realtime.microphone_opening else
                      'Cancelar carga' if self.importing else
                      'Detener lectura' if self.voice.mode == 'read' and self.session.pending is None else
                      'Detener respuesta')
        self.stop_button.setAccessibleName(stop_label)
        self.stop_button.setToolTip(stop_label)
        if recording:
            self.speaking_orb.set_action('mic', 'Enviar dictado')
        elif self.voice.mode == 'dictate' and self.voice.process_pending:
            self.speaking_orb.set_action('mic', 'Cancelar dictado')
        elif self.realtime.microphone_opening is not None:
            self.speaking_orb.set_action('mic', 'Cancelar apertura del micrófono')
        elif self.realtime.busy and self.realtime.speaker is None:
            self.speaking_orb.set_action('wait', 'Cancelar el envío o la respuesta')
        elif not idle:
            self.speaking_orb.set_action('stop', stop_label)
        elif self.voice_review:
            self.speaking_orb.set_action('edit', 'Revisar antes de enviar')
        elif not self.provider.url:
            self.speaking_orb.set_action('setup', 'Configurar conexión')
        else:
            self.speaking_orb.set_action('mic', 'Hablar')
        self.speaking_orb.set_active(self.realtime.busy or self.voice.mode in ('dictate', 'read'))
        self.update_voice_caption()
        self.fit_composer()
        self.note_voice_activity()

    def stop(self):
        request = self.session.pending
        real_turn = self.realtime.busy
        heard = self.live_reply.strip() if real_turn else ''
        spoken_question = self.live_question.strip()
        recovered_voice = real_turn and bool(spoken_question) and not heard
        context = self.realtime.result.context if self.realtime.result else ''
        self.voice_stop.stop()
        self.connection.cancel()
        self.realtime.stop()
        self.clear_speech()
        self.voice.stop()
        self.direct_voice = False
        if self.importing:
            self.cancel_import()
        if request is not None:
            self.session.cancel(request.id)
            self.restore_submitted_draft()
        elif spoken_question and heard:
            partial = self.session.begin(spoken_question, copied_text=context)
            self.session.complete(partial.id, heard)
        elif recovered_voice:
            self.recover_draft(spoken_question, None)
            self.voice_review = True
        if request is not None or real_turn:
            self.render_conversation()
        self.live_question = self.live_reply = ''
        self.set_status('Dictado listo para revisar.' if recovered_voice else '')
        self.update_controls()
        if self.isVisible() and not self.compact_voice:
            self.question.setFocus()

    def pause_for_system(self):
        modal = QApplication.activeModalWidget()
        if modal is not None and (modal.parentWidget() is self or modal is self.connection_dialog):
            modal.reject()
        self.stop()
        self.hide()

    def reset(self):
        has_content = (self.session.turns or self.session.clipboard or self.session.paths
                       or self.other_drafts or self.question.toPlainText().strip())
        if (has_content and
                QMessageBox.question(self, 'Nueva consulta',
                                     '¿Empezar otra consulta y quitar la conversación, los archivos y los borradores del panel?',
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes):
            return
        self.stop()
        self.session.reset()
        self.other_drafts.clear()
        self.refresh_drafts()
        self.saved_turn = 0
        self.question.clear()
        self.render_conversation()
        self.cancel_import()
        self.set_status('')
        self.update_controls()

    def eventFilter(self, watched, event):
        if watched is self.question and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.input_group.setProperty('editing', event.type() == QEvent.Type.FocusIn)
            self.input_group.style().unpolish(self.input_group)
            self.input_group.style().polish(self.input_group)
            self.input_group.update()
        if watched in (self.composer, self.answer.body) and event.type() == QEvent.Type.LayoutRequest:
            self.queue_prompt_layout()
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel):
            self.note_voice_activity()
        return super().eventFilter(watched, event)

    def note_voice_activity(self):
        if self.compact_voice and self.isVisible() and not self.closing_fade.running:
            self.voice_idle_timer.start()

    def note_voice_level(self, level):
        if level >= .13:
            self.note_voice_activity()

    def close_idle_voice(self):
        if not self.compact_voice or not self.isVisible() or self.closing_fade.running:
            return
        if (self.turn_in_progress or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or self.speaking_orb.isDown() or self.voice_info.isDown()):
            self.note_voice_activity()
            return
        self.dismiss()

    def dismiss(self):
        if not self.isVisible() or self.closing_fade.running:
            return
        self.awaiting_reveal = False
        self.fade.stop()
        self.composer_reveal.stop()
        if self.voice_response_in_progress:
            self.stop()
        self.finish_visible_voice()
        if self.windowOpacity() > .01:
            self.closing_fade.start(self.windowOpacity(), 0.0)
        else:
            self.close()
        self.voice_idle_timer.stop()
        if self.material is not None and self.material.deferred_start.isActive():
            self.material.stop()

    def finish_visible_voice(self):
        self.voice_stop.stop()
        self.direct_voice = False
        self.clear_speech()
        if self.realtime.busy:
            self.realtime.stop()
            self.render_conversation()
            self.update_controls()
        if self.voice.mode is not None:
            self.voice.stop()
            self.update_controls()

    def hideEvent(self, event):
        self.awaiting_reveal = False
        self.voice_idle_timer.stop()
        self.caption_timer.stop()
        self.caption_pending = False
        self.fade.stop()
        self.closing_fade.stop()
        self.composer_reveal.stop()
        self.speaking_orb.set_active(False)
        self.finish_visible_voice()
        super().hideEvent(event)
