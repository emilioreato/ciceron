"""Voice overlay and text composer for the desktop assistant."""
from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import ctypes
import os
from enum import Enum, auto
from math import ceil
from pathlib import Path
import re
from threading import Event, Lock
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QEasingCurve, QPoint, QPointF, QRectF,
                            QRunnable, QSignalBlocker, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QCursor, QFontMetricsF, QPainterPath, QRegion, QShortcut, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from animation_timing import DisplayAnimation
from assistant_audio import NO_PHRASE, CaptureWorker
from assistant_connection import OPENAI_LUNA, OPENAI_SOL, AssistantConnection
from assistant_context import CONTEXT_LIMIT, FILE_LIMIT, ContextFile, context_for, refers_to_copied_text
from assistant_data import RECENT_CHAT_LIMIT, DraftStore, RecentChat, RecentChats, literal
from assistant_desktop import current_clipboard_text
from assistant_orb import SpeakingOrb
from assistant_realtime import CONVERSATION_IDLE_SECONDS, RealtimeVoice
from assistant_session import QUESTION_LIMIT, AssistantSession
from assistant_settings import REALTIME_REASONING_LEVELS, REASONING_LABELS, AssistantSettings
from assistant_tools import asks_for_web, bounded_copied_text
from assistant_voice import AssistantVoice, VoiceStopListener, voice_words
from assistant_widgets import CaptionStrip, CaptionText, ComposerButton, ConversationView, copy_icon
from center_ui import GlassDialog, stylesheet
from windows_glass import focus_hotkey_window, foreground_window, set_foreground_window

SPOKEN_SENTENCE = re.compile(r'[.!?…][”»"\']?\s+')

@dataclass(frozen=True)
class Draft:
    text: str
    copied: str | None = None
    files: tuple = ()
    needs_clip_approval: bool = False


class Operation(Enum):
    IDLE = auto()
    OPENING = auto()
    LISTENING = auto()
    CAPTURE_PAUSED = auto()
    TRANSCRIBING = auto()
    GENERATING = auto()
    SPEAKING = auto()
    REVIEW = auto()
    CANCELLING = auto()
    ERROR = auto()


class QuestionEdit(QTextEdit):
    INLINE_MARGIN = 3
    MAX_DOCUMENT_HEIGHT = 3072
    submitted = Signal()
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.stacked = False
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(self.INLINE_MARGIN)

    def fit_document(self):
        text_height = ceil(self.document().size().height())
        inset = 4 if self.stacked else 0
        height = max(32, min(text_height + inset, self.MAX_DOCUMENT_HEIGHT))
        policy = (Qt.ScrollBarPolicy.ScrollBarAsNeeded if text_height + inset > height
                  else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if self.verticalScrollBarPolicy() != policy:
            self.setVerticalScrollBarPolicy(policy)
        changed = self.minimumHeight() != height
        if changed:
            self.setFixedHeight(height)
        margin = max(0, (height - text_height - inset) // 2)
        if self.viewportMargins().left() != inset or self.viewportMargins().top() != margin + inset:
            self.setViewportMargins(inset, margin + inset, inset, margin)
        return changed

    def needs_another_line(self, width):
        document = self.document()
        if document.blockCount() > 1 or document.characterCount() > 1024:
            return True
        text = document.firstBlock().text()
        if not text:
            return False
        # Measure against the inline width even while the editor spans the
        # whole row, so a line that just wrapped does not jump back and forth.
        advance = QFontMetricsF(document.defaultFont()).horizontalAdvance(text, document.defaultTextOption())
        return '\u2028' in text or advance + 2 * self.INLINE_MARGIN > width

    def wheelEvent(self, event):
        if self.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
            event.ignore()
        else:
            super().wheelEvent(event)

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
    VOICE_IDLE_MS = CONVERSATION_IDLE_SECONDS * 1000
    VOICE_TOP = 0
    CAPTION_WIDTH = 350
    COMPOSER_RADIUS = 22
    STRIP_HEIGHT = (SpeakingOrb.WAVE_SIZE - SpeakingOrb.SIZE) // 2
    VOICE_SIZE = QSize(536, SpeakingOrb.WAVE_SIZE)
    SEND_ORB_SIZE = 44
    CHAT_SLIDE = 14
    CHAT_TOP = 44
    CHAT_BOTTOM = 22
    CHAT_OPEN_HEIGHT = 12
    CHAT_OPEN_MS = 185
    CHAT_RESIZE_MS = 210
    EXPANDED_BOTTOM_MARGIN = 20
    EXPANDED_INPUT_EXTRA = .10
    MIN_HISTORY_HEIGHT = 108
    VIEW_TRANSITION_MS = 220
    CLOSE_LIFT = 10
    HISTORY_HEIGHT = 190
    CHAT_WIDTH = 536
    EXPANDED_CHAT_WIDTH = 830
    CHAT_INSET = 14
    CHAT_CONTROL_SIZE = 30
    material_opening_opacity = 1.0
    visibility_changed = Signal(bool)
    history_write_result = Signal(str)
    draft_write_result = Signal(str)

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
        self.operation = Operation.IDLE
        self.session = AssistantSession()
        self.chat_id = uuid4().hex
        self.recent_store = RecentChats(settings.with_name('conversaciones.json'))
        self.history_error = ''
        try:
            self.recent_chats = self.recent_store.read()
            self.history_writable = True
        except (OSError, ValueError, RecursionError):
            self.recent_chats = ()
            self.history_writable = False
            self.history_error = 'No se pudo leer el historial guardado.'
        self.history_writer = QThreadPool(self)
        self.history_writer.setMaxThreadCount(1)
        self.history_lock = Lock()
        self.history_pending = None
        self.history_writing = False
        self.history_retry_timer = QTimer(self, singleShot=True, interval=15_000)
        self.history_retry_timer.timeout.connect(self.retry_history)
        self.history_write_result.connect(self.set_history_error)
        self.draft_store = DraftStore(settings.with_name('borradores.json'))
        self.draft_pending = None
        self.draft_error = ''
        self.draft_writable = True
        try:
            self.draft_snapshot = self.draft_store.read()
        except (OSError, ValueError, RecursionError):
            self.draft_snapshot = '', ()
            self.draft_writable = False
            self.draft_error = 'No se pudieron leer los borradores guardados. Se conservó su archivo.'
        self.draft_timer = QTimer(self, singleShot=True)
        self.draft_timer.timeout.connect(self.save_drafts)
        self.draft_write_result.connect(self.set_draft_error)
        self.credential_id = None
        self.voice_request_id = None
        self.import_generation = 0
        self.importing = False
        self.import_task = None
        self.import_deadline = QTimer(self, singleShot=True, interval=12_000)
        self.import_deadline.timeout.connect(self.import_timeout)
        self.copied_text = None
        self.needs_clip_approval = False
        self.direct_voice = False
        self.voice_review = False
        self.dictation_draft = None
        self.send_after_dictation = False
        self.compact_voice = False
        self.live_question = ''
        self.live_reply = ''
        self.feedback_kind = ''
        self.voice_waving = False
        self.stream_speech = False
        self.playback_paused = False
        self.speech_buffer = ''
        self.speech_queue = deque()
        self.expanded = False
        self.expansion_progress = 0.0
        self.awaiting_reveal = False
        self.chat_top = self.CHAT_TOP
        self.close_lift = 0
        self.fade = DisplayAnimation(self, self.apply_visibility_frame, 105, QEasingCurve.Type.OutCubic)
        self.closing_fade = DisplayAnimation(self, self.apply_visibility_frame, 210, QEasingCurve.Type.InOutCubic)
        self.closing_fade.finished.connect(self.close)
        self.voice_idle_timer = QTimer(self, singleShot=True, interval=self.VOICE_IDLE_MS,
                                       timerType=Qt.TimerType.PreciseTimer)
        self.voice_idle_timer.timeout.connect(self.close_idle_voice)
        self.continuous_voice = False
        self.voice_handoff_until = 0.0
        self.next_voice_turn = QTimer(self, singleShot=True, interval=200)
        self.next_voice_turn.timeout.connect(self.continue_voice_conversation)
        self.caption_timer = QTimer(self, singleShot=True, interval=145)
        self.caption_timer.timeout.connect(self.flush_voice_caption)
        self.caption_pending = False
        self.chat_timer = QTimer(self, interval=40, singleShot=True)
        self.chat_timer.timeout.connect(self.flush_live_reply)
        self.composer_progress = 1.0
        self.view_transition = DisplayAnimation(self, self.position_views, self.VIEW_TRANSITION_MS,
                                                QEasingCurve.Type.InOutCubic)
        self.view_transition.finished.connect(self.fit_compact_view)
        self.expansion = DisplayAnimation(self, self.apply_expansion_frame, self.CHAT_RESIZE_MS,
                                          QEasingCurve.Type.InOutCubic)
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
        self.voice.transcript_preview.connect(self.set_voice_transcript)
        self.voice.preparing_reading.connect(self.preparing_reading)
        self.voice.reading.connect(self.reading)
        self.voice.failed.connect(self.voice_failed)
        self.voice.spoken.connect(self.reading_finished)
        self.voice.ended.connect(self.update_controls)
        self.voice.ended.connect(self.read_next_sentence)
        self.realtime.listening.connect(self.started_listening)
        self.realtime.speech_started.connect(self.new_spoken_turn)
        self.realtime.turn_cancelled.connect(self.realtime_cancelled_turn)
        self.realtime.turn_notice.connect(self.set_status)
        self.realtime.conversation_idle.connect(self.dismiss_idle_voice)
        self.voice.listening.connect(self.started_listening)
        self.realtime.transcribing.connect(self.waiting_for_voice)
        self.realtime.speaking.connect(self.realtime_speaking)
        self.realtime.question_preview.connect(self.set_voice_transcript)
        self.realtime.question.connect(self.realtime_question_ready)
        self.realtime.caption.connect(self.set_voice_reply)
        self.realtime.completed.connect(self.realtime_received)
        self.realtime.failed.connect(self.realtime_failed)

        self.composer_clip = QScrollArea(self)
        self.composer_clip.setObjectName('assistantComposerScroll')
        self.composer_clip.setFrameShape(QFrame.Shape.NoFrame)
        self.composer_clip.setWidgetResizable(True)
        self.composer_clip.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.composer_clip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.composer_clip.setStyleSheet('QScrollArea#assistantComposerScroll { background: transparent; border: 0; }')
        self.composer = QWidget()
        self.composer_clip.setWidget(self.composer)
        self.composer_opacity = QGraphicsOpacityEffect(self.composer_clip)
        self.composer_clip.setGraphicsEffect(self.composer_opacity)
        self.composer.setObjectName('assistantComposer')
        self.composer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self.composer)
        layout.setContentsMargins(self.CHAT_INSET, 10, self.CHAT_INSET, self.CHAT_INSET)
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)
        layout.addLayout(toolbar)
        self.answer = ConversationView()
        self.answer.read_reply.connect(self.speak)
        self.answer.setFixedHeight(self.MIN_HISTORY_HEIGHT)
        layout.addWidget(self.answer)

        self.input_group = QFrame(objectName='assistantInput')
        prompt = QGridLayout(self.input_group)
        prompt.setContentsMargins(6, 4, 6, 4)
        prompt.setHorizontalSpacing(6)
        prompt.setVerticalSpacing(0)
        prompt.setColumnStretch(1, 1)
        self.prompt_stacked = None
        self.question = QuestionEdit()
        self.question.setObjectName('assistantPrompt')
        self.question.setPlaceholderText('Escribe un mensaje…')
        self.question.setAccessibleName('Pregunta')
        self.question.setToolTip('Enter para enviar · Shift+Enter para una línea nueva')
        self.question.fit_document()
        self.question.submitted.connect(self.send)
        self.question.files_dropped.connect(self.add_files)
        self.question.textChanged.connect(self.forget_copied_text)
        self.question.textChanged.connect(self.update_orb_action)
        self.prompt_layout_timer = QTimer(self, singleShot=True)
        self.prompt_layout_timer.timeout.connect(self.fit_prompt)
        self.question.textChanged.connect(self.queue_prompt_layout)
        self.question.textChanged.connect(self.queue_draft_save)
        self.composer.installEventFilter(self)
        self.answer.body.installEventFilter(self)
        self.question.installEventFilter(self)
        self.input_group.installEventFilter(self)
        self.question.document().documentLayout().documentSizeChanged.connect(self.queue_prompt_layout)
        self.question.cursorPositionChanged.connect(self.queue_prompt_layout)
        self.submitted_draft = None
        restored, recovery = self.draft_snapshot
        self.other_drafts = [Draft(text, needs_clip_approval=refers_to_copied_text(text)) for text in recovery]
        self.attach_button = ComposerButton('add')
        self.attach_button.setProperty('assistantIcon', 'attachment')
        self.attach_button.setAccessibleName('Añadir archivos de texto')
        self.attach_button.setToolTip('Añadir archivos de texto')
        self.attach_button.clicked.connect(self.choose_files)
        self.dictate_button = self.icon_button(prompt, 'mic', 'Dictar y revisar', self.dictate_for_review)
        self.send_slot = QWidget()
        self.send_slot.setFixedSize(self.SEND_ORB_SIZE, self.SEND_ORB_SIZE)
        self.attach_button.setFixedSize(36, 36)
        self.layout_prompt(False)
        self.attached = QPushButton(objectName='assistantSources')
        self.attached.setAutoDefault(False)
        self.attached.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attached.clicked.connect(self.preview_context)
        self.attached.hide()
        self.editor_column = QWidget()
        editor_layout = QVBoxLayout(self.editor_column)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(8)
        editor_layout.addWidget(self.attached, alignment=Qt.AlignmentFlag.AlignLeft)
        editor_layout.addWidget(self.input_group)
        input_row = QHBoxLayout()
        input_row.setSpacing(0)
        input_row.addStretch()
        input_row.addWidget(self.editor_column, 1)
        input_row.addStretch()
        layout.addLayout(input_row)
        self.connect_button = QPushButton('Conectar', objectName='assistantConnect')
        self.connect_button.setAutoDefault(False)
        self.connect_button.setAccessibleName('Conectar un proveedor')
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connect_button.clicked.connect(self.configure_voice)
        self.history_button = self.icon_button(toolbar, 'more', 'Acciones de la conversación')
        self.status = QLabel(objectName='assistantStatus')
        self.status.setAccessibleName('Estado del asistente')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(self.status, 1)
        self.status.hide()
        toolbar.addStretch()
        self.latest_button = self.answer.latest_button
        toolbar.addWidget(self.connect_button)
        self.fold_button = self.icon_button(toolbar, 'collapse', 'Volver a la vista de voz',
                                           lambda: self.set_voice_view(True))
        self.expand_button = self.icon_button(toolbar, 'expand', 'Ampliar conversación', self.toggle_expanded)
        self.close_button = self.icon_button(toolbar, 'close', 'Ocultar asistente', self.dismiss)
        conversation = QMenu(self.history_button)
        self.history_button.setMenu(conversation)
        self.reset_action = conversation.addAction('Nuevo chat', self.reset)
        self.recent_menu = conversation.addMenu('Historial de chats')
        self.recent_menu.aboutToShow.connect(self.populate_recent_menu)
        self.recovery_menu = conversation.addMenu('Recuperar consulta anterior')
        self.recovery_menu.aboutToShow.connect(self.populate_recovery_menu)
        self.refresh_recovery_menu()
        conversation.addSeparator()
        self.copy_action = conversation.addAction(copy_icon(), 'Copiar conversación', self.copy_conversation)
        conversation.addSeparator()
        self.connection_action = conversation.addAction('Conexiones…', self.configure_voice)
        self.sol_action = conversation.addAction('GPT-6.2 Sol')
        self.sol_action.setCheckable(True)
        self.sol_action.setChecked(self.provider.model == OPENAI_SOL)
        self.reasoning_menu = conversation.addMenu('Razonamiento')
        self.text_reasoning_menu = self.reasoning_menu.addMenu('Texto')
        self.voice_reasoning_menu = self.reasoning_menu.addMenu('Voz en directo')
        self.reasoning_menu.aboutToShow.connect(self.populate_reasoning_menu)
        self.voice_info = CaptionStrip(self)
        self.voice_info.setFixedWidth(self.CAPTION_WIDTH)
        self.caption_opacity = QGraphicsOpacityEffect(self.voice_info)
        self.voice_info.setGraphicsEffect(self.caption_opacity)
        self.voice_info.clicked.connect(self.reveal_composer)
        self.voice_info.detail.clicked.connect(self.configure_voice)
        strip = QHBoxLayout(self.voice_info)
        strip.setContentsMargins(CaptionStrip.INSET, 0, CaptionStrip.INSET, 0)
        self.voice_caption = CaptionText()
        strip.addWidget(self.voice_caption, 1)
        self.chat_shortcut = QShortcut('Ctrl+Return', self)
        self.chat_shortcut.setEnabled(False)
        self.chat_shortcut.activated.connect(self.reveal_composer)
        self.speaking_orb = SpeakingOrb()
        self.speaking_orb.setParent(self)
        self.voice.level_changed.connect(self.speaking_orb.set_level)
        self.realtime.level.connect(self.speaking_orb.set_level)
        self.voice.level_changed.connect(self.note_voice_level)
        self.realtime.level.connect(self.note_voice_level)
        for control in (self, self.voice_info, self.speaking_orb):
            control.installEventFilter(self)
        self.speaking_orb.optics_changed.connect(self.redraw_voice_material)
        # Expanding the native window mask during the press can interrupt the click.
        self.speaking_orb.clicked.connect(self.activate_orb)
        self.speaking_orb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        voice_menu = QMenu(self.speaking_orb)
        voice_menu.addAction('Abrir conversación', self.reveal_composer)
        self.realtime_action = voice_menu.addAction('Iniciar voz en directo', self.start_realtime_from_chat)
        conversation.insertAction(self.connection_action, self.realtime_action)
        microphone_menu = QMenu(self.dictate_button)
        microphone_menu.addAction('Dictar y revisar', self.dictate_for_review)
        microphone_menu.addAction(self.realtime_action)
        self.dictate_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dictate_button.customContextMenuRequested.connect(
            lambda point: microphone_menu.popup(self.dictate_button.mapToGlobal(point)))
        voice_menu.addAction('Dictar y revisar', self.dictate_for_review)
        self.send_dictation_action = voice_menu.addAction('Enviar dictado', self.send_voice_input)
        self.pause_dictation_action = voice_menu.addAction('Pausar escucha', self.press_voice)
        self.stop_turn_action = voice_menu.addAction('Detener respuesta', self.stop)
        voice_menu.addAction('Cerrar asistente', self.dismiss)
        self.speaking_orb.customContextMenuRequested.connect(
            lambda point: voice_menu.popup(self.speaking_orb.mapToGlobal(point)))
        controls = (self.history_button, self.latest_button, self.connect_button, self.expand_button, self.fold_button,
                    self.close_button, self.answer, self.attached, self.attach_button, self.question,
                    self.dictate_button, self.speaking_orb)
        for first, second in zip(controls, controls[1:]):
            QWidget.setTabOrder(first, second)
        self.voice_info.hide()
        self.setFixedSize(self.VOICE_SIZE)
        for button in (self.dictate_button, self.history_button, self.expand_button, self.fold_button,
                       self.close_button):
            button.setFixedSize(self.CHAT_CONTROL_SIZE, self.CHAT_CONTROL_SIZE)
        self.set_live(self.live)
        if restored:
            self.question.setPlainText(restored)
            self.needs_clip_approval = refers_to_copied_text(restored)
        self.refresh_context()
        self.update_controls()
        self.fit_composer()
        self.composer_clip.verticalScrollBar().valueChanged.connect(
            lambda _: self.position_views(self.composer_progress) if not self.compact_voice else None)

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
        self.fit_composer(self.screen())
        self.set_live(False)
        self.enable_material(True, self.dark)
        self.winId()
        if self.material is not None and not self.material.isValid():
            # Initialise Qt's GL context while the window is still hidden. The
            # framebuffer is empty and no desktop or microphone capture is active.
            self.material.setGeometry(self.rect())
            self.material.grabFramebuffer()

    def open_voice_conversation(self, *, explicit=False):
        self.open_at_cursor(shortcut=True, continuous=True, realtime_requested=explicit)

    def open_at_cursor(self, *, dictate=False, shortcut=False, continuous=False, toggle_chat=False,
                       realtime_requested=False):
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
            return
        if (self.isVisible() and not self.closing_fade.running
                and ((continuous and self.compact_voice and not realtime_requested)
                     or (toggle_chat and not self.compact_voice))):
            self.dismiss()
            return
        switching_to_voice = shortcut and self.isVisible() and not self.compact_voice
        if continuous and switching_to_voice and self.turn_in_progress:
            if self.session.pending is not None and not self.voice_response_in_progress and not self.realtime.busy:
                self.set_status('La consulta escrita sigue en curso.')
                return
            self.stop()
        if shortcut and self.turn_in_progress and not switching_to_voice and not self.closing_fade.running:
            if self.recording:
                self.send_voice_input()
            elif self.operation is Operation.CAPTURE_PAUSED:
                self.press_voice()
            else:
                self.stop()
            return
        if self.closing_fade.running:
            self.closing_fade.stop()
            for animation in (self.voice_caption.reveal, self.voice_caption.listening_intro):
                if animation.state() == QAbstractAnimation.State.Paused:
                    animation.resume()
            self.update_voice_caption()
            self.fade.start(QPointF(self.windowOpacity(), self.close_lift), QPointF(self.material_opening_opacity, 0))
        direct = shortcut and not self.turn_in_progress
        if direct:
            if continuous:
                self.start_voice_conversation(explicit=realtime_requested)
            else:
                self.start_voice_turn()
        if shortcut:
            self.set_voice_view(True)
        else:
            self.voice_review = False
            self.set_voice_view(False)
            self.update_controls()
        passive_voice = shortcut and self.realtime.source_window is not None
        was_visible = self.isVisible()
        if not was_visible:
            self.voice_caption.motion = self.animate_views()
            self.dark = self.owner.dark
            windows = QApplication.platformName() == 'windows'
            self.glass = self.owner.glass or windows
            # Adding the first QOpenGLWidget to a visible Windows dialog can
            # recreate its native window, closing and reopening it in Qt.
            if self.glass or windows:
                self.enable_material(True, self.dark)
            self.set_live(False)
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            self.fit_composer(screen)
            if screen is not None:
                self.position_assistant(screen)
            self.awaiting_reveal = True
            self.setWindowOpacity(0.0)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, passive_voice)
            self.show()
            if self.compact_voice and screen is not None:
                self.position_assistant(screen)
            if self.awaiting_reveal and (self.material is None or self.material.opening_opacity is None):
                self.present_material_opening(self.material_opening_opacity)
        if self.compact_voice:
            self.raise_()
            if not passive_voice:
                self.activateWindow()
                self.speaking_orb.setFocus()
        else:
            self.focus_question(from_hotkey=toggle_chat)
        if was_visible and shortcut and self.compact_voice and (direct or self.voice.microphone is not None):
            self.speaking_orb.launch_wave()
        if not direct and dictate:
            self.dictate()
        self.note_voice_activity()

    def set_voice_view(self, compact):
        target = 0.0 if compact else 1.0
        if self.compact_voice == compact and (self.view_transition.running or self.composer_progress == target):
            return
        self.compact_voice = compact
        self.chat_shortcut.setEnabled(compact)
        if compact:
            self.expansion.stop()
            self.expansion_progress = float(self.expanded)
            if self.fade.running and self.close_lift:
                # The lift belongs to a direct chat opening. It must not move
                # the voice strip if the user switches while the chat opens.
                self.fade.stop()
                self.apply_visibility_frame(QPointF(self.material_opening_opacity, 0))
            self.speaking_orb.setFocus()
            self.update_voice_caption()
            self.note_voice_activity()
        else:
            self.voice_idle_timer.stop()
            self.end_voice_conversation()
            self.caption_timer.stop()
            self.caption_pending = False
            if self.realtime.busy or self.direct_voice or self.voice_response_in_progress:
                self.stop()
            self.composer_clip.show()
            self.fit_composer()
        self.view_transition.stop()
        if self.isVisible() and not self.awaiting_reveal and self.animate_views() and self.composer_progress != target:
            self.view_transition.duration = max(80, round(self.VIEW_TRANSITION_MS * abs(target - self.composer_progress)))
            with QSignalBlocker(self.view_transition.curve):
                self.view_transition.curve.setDuration(self.view_transition.duration)
            self.view_transition.start(self.composer_progress, target)
        else:
            self.position_views(target)
            self.fit_compact_view()

    def fit_compact_view(self):
        if self.compact_voice and self.isVisible():
            self.fit_composer(self.screen())

    def fit_composer(self, screen=None):
        if self.compact_voice:
            if screen is not None:
                self.setFixedSize(self.VOICE_SIZE.boundedTo(screen.geometry().size()))
                self.position_views(self.composer_progress)
            return
        screen = screen or self.screen()
        progress = self.expansion_progress
        chat_width = self.CHAT_WIDTH + round((self.EXPANDED_CHAT_WIDTH - self.CHAT_WIDTH) * progress)
        area = screen.availableGeometry() if screen else None
        screen_top = screen.geometry().top() if screen else 0
        width = min(chat_width, area.width()) if area is not None else chat_width
        self.chat_top = self.CHAT_TOP + (area.top() - screen_top if area is not None else 0)
        panel_width = width - 12
        self.composer_clip.setFixedWidth(panel_width)
        base_input_width = self.CHAT_WIDTH - 12 - 2 * self.CHAT_INSET
        self.editor_column.setMaximumWidth(round(base_input_width * (1 + self.EXPANDED_INPUT_EXTRA * progress)))
        layout = self.composer.layout()
        prompt = self.input_group.layout()
        margins = prompt.contentsMargins()
        controls = (self.attach_button, self.dictate_button, self.send_slot)
        occupied = sum(control.width() + prompt.horizontalSpacing() for control in controls if not control.isHidden())
        inline_width = self.input_group.contentsRect().width() - margins.left() - margins.right() - occupied
        stacked = self.question.needs_another_line(inline_width)
        changed_rows = stacked != self.prompt_stacked
        if changed_rows:
            self.layout_prompt(stacked)
        if self.question.fit_document() or changed_rows:
            layout.invalidate()
        overhead = self.chat_top + self.CHAT_SLIDE + self.CHAT_BOTTOM + round(self.EXPANDED_BOTTOM_MARGIN * progress)
        natural = max(layout.sizeHint().height(), layout.heightForWidth(panel_width))
        available = area.bottom() - screen_top + 1 if area is not None else natural + overhead
        visible_limit = max(1, available - overhead)
        lines = self.answer.messages
        content_height = max(lines.totalHeightForWidth(self.answer.viewport().width()), lines.minimumSize().height())
        compact_history = min(self.HISTORY_HEIGHT, content_height) if self.answer.bubbles else self.MIN_HISTORY_HEIGHT
        expanded_history = max(self.MIN_HISTORY_HEIGHT, visible_limit - (natural - self.answer.height()))
        self.answer.setFixedHeight(compact_history + round((expanded_history - compact_history) * progress))
        height = max(layout.sizeHint().height(), layout.heightForWidth(panel_width))
        visible_height = min(height, visible_limit)
        self.composer.setFixedHeight(height)
        self.composer_clip.setFixedHeight(visible_height)
        if self.expansion.running and area is not None:
            # Keep one native surface while the panel and its controls move.
            self.setFixedSize(min(self.EXPANDED_CHAT_WIDTH, area.width()), available)
        else:
            self.setFixedSize(width, max(min(self.VOICE_SIZE.height(), available), overhead + visible_height))
        layout.activate()
        self.input_group.layout().activate()
        self.position_views(self.composer_progress)

    def layout_prompt(self, stacked):
        self.prompt_stacked = stacked
        self.question.stacked = stacked
        prompt = self.input_group.layout()
        controls = (self.attach_button, self.dictate_button, self.send_slot)
        for widget in (self.question, *controls):
            prompt.removeWidget(widget)
        if stacked:
            prompt.addWidget(self.question, 0, 0, 1, 4)
        else:
            prompt.addWidget(self.question, 0, 1, Qt.AlignmentFlag.AlignVCenter)
        for column, control in zip((0, 2, 3), controls):
            prompt.addWidget(control, int(stacked), column, Qt.AlignmentFlag.AlignVCenter)

    def queue_prompt_layout(self):
        if not self.prompt_layout_timer.isActive():
            self.prompt_layout_timer.start(0)

    def fit_prompt(self):
        self.fit_composer()
        if self.question.hasFocus() and self.composer_clip.verticalScrollBar().maximum() > 0:
            caret = self.question.viewport().mapTo(self.composer, self.question.cursorRect().center())
            line_height = self.question.fontMetrics().height()
            editor_bottom = self.question.mapTo(self.composer, self.question.rect().bottomLeft()).y()
            if self.prompt_stacked and caret.y() + line_height + self.question.document().documentMargin() >= editor_bottom:
                footer = self.input_group.mapTo(self.composer, self.input_group.rect().bottomLeft())
                self.composer_clip.ensureVisible(caret.x(), footer.y(), 0, 0)
            else:
                self.composer_clip.ensureVisible(caret.x(), caret.y(), 0, line_height)

    @staticmethod
    def animate_views():
        if QApplication.platformName() == 'windows':
            enabled = ctypes.c_int(1)
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                return bool(enabled.value)
        return True

    def position_views(self, progress):
        self.composer_progress = progress
        self.composer_clip.setVisible(progress > 0.0 or not self.compact_voice)
        self.voice_info.setVisible(progress < 1.0 or self.compact_voice)
        self.composer_clip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self.compact_voice)
        self.voice_info.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not self.compact_voice)
        self.composer_opacity.setOpacity(progress)
        self.composer_opacity.setEnabled(progress < 1.0)
        self.caption_opacity.setOpacity(1.0 - progress)
        self.caption_opacity.setEnabled(progress > 0.0)
        chat_x = (self.width() - self.composer_clip.width()) // 2
        self.composer_clip.move(chat_x, self.chat_top + round(self.CHAT_SLIDE * (1.0 - progress)) - self.close_lift)
        self.voice_info.move((self.width() - self.voice_info.width()) // 2, -round(9 * progress) - self.close_lift)
        if self.voice_caption.close_offset != self.close_lift:
            self.voice_caption.close_offset = self.close_lift
            self.voice_caption.update()
        bounds = self.composer_clip.geometry()
        target = QPointF(self.send_slot.mapTo(self, QPoint())) + QRectF(self.send_slot.rect()).center()
        origin = QPointF(self.width() / 2, self.STRIP_HEIGHT + SpeakingOrb.SIZE / 2 - self.close_lift)
        center = origin + (target - origin) * progress
        size = round(SpeakingOrb.SIZE + (self.SEND_ORB_SIZE - SpeakingOrb.SIZE) * progress)
        orb = self.speaking_orb
        orb.setGeometry(round(center.x() - size / 2), round(center.y() - size / 2), size, size)
        orb.setVisible(progress < 1.0 or bounds.contains(orb.geometry()))
        self.update_composer_mask(progress)
        self.update_orb_action()
        self.update_voice_mask()
        self.redraw_voice_material()

    def update_composer_mask(self, progress):
        clip = self.composer_clip
        if self.live and progress >= .85 and not self.speaking_orb.isHidden():
            # The native composer tint would otherwise cover the glass behind the arrow.
            slot = self.send_slot.rect().translated(self.send_slot.mapTo(self, QPoint()))
            ellipse = self.speaking_orb.geometry().adjusted(2, 2, -2, -2)
            cutout = QRegion(ellipse, QRegion.RegionType.Ellipse).intersected(QRegion(slot))
            mask = QRegion(clip.rect()).subtracted(cutout.translated(-clip.pos()))
            if mask != clip.mask():
                clip.setMask(mask)
        elif not clip.mask().isEmpty():
            clip.clearMask()

    def apply_visibility_frame(self, frame):
        lift = round(frame.y())
        if self.close_lift != lift:
            self.close_lift = lift
            self.position_views(self.composer_progress)
        self.setWindowOpacity(frame.x())

    def present_material_opening(self, opacity):
        if not self.isVisible() or self.closing_fade.running:
            return
        if not self.live:
            self.set_live(False)
        if self.awaiting_reveal:
            self.awaiting_reveal = False
            if self.windowOpacity() < opacity - .004:
                duration = 105 if self.compact_voice else self.CHAT_OPEN_MS
                self.fade.duration = duration
                with QSignalBlocker(self.fade.curve):
                    self.fade.curve.setDuration(duration)
                if self.compact_voice:
                    self.fade.start(QPointF(.82, 0), QPointF(opacity, 0))
                elif self.animate_views():
                    self.fade.start(QPointF(.16, self.CHAT_OPEN_HEIGHT), QPointF(opacity, 0))
                else:
                    self.apply_visibility_frame(QPointF(opacity, 0))
            if self.compact_voice:
                self.speaking_orb.launch_wave()
            else:
                self.focus_question()
            self.voice_caption.start_listening_intro()
        elif not self.fade.running:
            self.setWindowOpacity(opacity)

    def set_live(self, live):
        if not hasattr(self, 'speaking_orb'):
            super().set_live(live)
            return
        self.voice_caption.set_backdrop_light(bool(live and self.material is not None and self.material.caption_light))
        appearance = (live, self.dark, self.glass, bool(live and self.material is not None and self.material.light))
        previous = getattr(self, '_voice_appearance', None)
        self.speaking_orb.set_backdrop(live)
        if self.voice_waving and not live:
            self.update_voice_mask()
        if appearance == previous or (not live and previous is not None and not self.isVisible()):
            # The next confirmed opening can reuse the current sheet. A
            # fallback opening applies its own sheet just before presentation.
            self.live = live
            self.voice_info.set_live(live)
            return
        self._voice_appearance = appearance
        fill = 'transparent' if live else '#292b30'
        self.voice_info.set_live(live)
        controls = f'''
            QPushButton[assistantIcon="action"] {{ min-width: {self.CHAT_CONTROL_SIZE}px; min-height: {self.CHAT_CONTROL_SIZE}px; }}
        ''' + '''
            QPushButton[assistantIcon] {
                padding: 0; border: 0;
            }
            QPushButton[assistantIcon="attachment"] { min-width: 36px; min-height: 36px; }
            QPushButton[assistantIcon="connection"] { min-width: 24px; min-height: 24px; }
            QMenu { background: #292b30; color: #f0f1f5; padding: 5px;
                    border: 1px solid #56585d; border-radius: 10px; }
            QMenu::item { padding: 7px 14px; border-radius: 6px; }
            QMenu::item:selected { background: #3b414e; }
            QMenu::item:disabled { color: #858b96; }
            QMenu::separator { height: 1px; background: #45474d; margin: 4px 8px; }
        '''
        super().set_live(live, extra_style=controls + '''
            QDialog[voiceOverlay="true"] { background: transparent; border: none; }
        ''')
        composer_style = controls + f'''
            QWidget#assistantComposer {{ background: {fill}; border: 1px solid {'transparent' if live else '#505258'};
                border-radius: {self.COMPOSER_RADIUS}px; }}
            QWidget#assistantMessages, QScrollArea#assistantHistory, QScrollArea#assistantHistory > QWidget {{
                background: transparent; border: 0;
            }}
            QLabel {{ background: transparent; color: #e4e6eb; padding: 0; font-size: 12px;
                font-family: "Segoe UI Variable Text", "Segoe UI"; }}
            QPushButton#assistantSources, QPushButton#assistantConnect {{
                color: #f1f2f5; background: rgba(235,240,250,20); border: 1px solid rgba(235,240,250,55);
                border-radius: 11px; padding: 3px 10px; font-size: 12px;
            }}
            QPushButton#assistantSources:hover, QPushButton#assistantConnect:hover {{
                background: rgba(235,240,250,38); }}
            QPushButton#assistantSources:focus, QPushButton#assistantConnect:focus {{
                border-color: #b7d7fa; }}
            QWidget#userBubble, QWidget#assistantReply {{ color: #eef0f4; font-size: 14px; border: none; }}
            QWidget#userBubble {{ background: rgba(227,235,249,33); padding: 7px 12px; border-radius: 14px; }}
            QWidget#assistantReply {{ background: transparent; padding: 4px 6px; }}
            QFrame#assistantInput {{
                background: rgba(19,20,24,55); border: 1px solid rgba(235,238,245,42);
                border-radius: 20px;
            }}
            QFrame#assistantInput[editing="true"] {{ border-color: rgba(218,231,249,132); }}
            QTextEdit#assistantPrompt {{ color: #eff1f5; placeholder-text-color: #c2c7d0;
                background: transparent; border: 0;
                font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 14px;
            }}
            QScrollArea#assistantHistory QScrollBar:vertical {{ width: 4px; background: transparent; margin: 0; }}
            QScrollArea#assistantHistory QScrollBar::handle:vertical {{ background: rgba(239,244,251,79); border-radius: 2px; min-height: 20px; }}
            QScrollArea#assistantHistory QScrollBar::add-line:vertical,
            QScrollArea#assistantHistory QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollArea#assistantHistory QScrollBar::add-page:vertical,
            QScrollArea#assistantHistory QScrollBar::sub-page:vertical {{ background: transparent; }}
        '''
        self.composer.setStyleSheet(composer_style)
        self.composer_clip.viewport().setAutoFillBackground(False)
        self.fit_composer()

    def position_assistant(self, screen):
        area = screen.availableGeometry()
        target = QPoint(area.center().x() - self.width() // 2, screen.geometry().top() + self.VOICE_TOP)
        if target != self.pos():
            self.move(target)

    def voice_material_regions(self):
        sphere = QRectF() if self.speaking_orb.isHidden() else QRectF(self.speaking_orb.geometry())
        if not sphere.isEmpty() and self.speaking_orb.wave >= 0.0:
            extra = self.STRIP_HEIGHT * sphere.width() / SpeakingOrb.SIZE
            sphere.adjust(-extra, -extra, extra, extra)
        strip = (QRectF(self.voice_info.geometry())
                 if self.composer_progress < 1.0 and not self.voice_info.isHidden() else QRectF())
        chat = QRectF(self.composer_clip.geometry()) if self.composer_progress > 0.0 else QRectF()
        return sphere, strip, chat

    def update_voice_mask(self):
        sphere, strip, chat = self.voice_material_regions()
        self.voice_waving = self.speaking_orb.wave >= 0.0
        region = QRegion(sphere.toRect(), QRegion.RegionType.Ellipse)
        if not strip.isEmpty():
            path = CaptionStrip.outline(strip)
            region |= QRegion(path.toFillPolygon().toPolygon())
        if not chat.isEmpty():
            path = QPainterPath()
            path.addRoundedRect(chat, self.COMPOSER_RADIUS, self.COMPOSER_RADIUS)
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
        if not self.compact_voice or self.closing_fade.running:
            return
        line = ' '.join((self.live_reply or self.live_question).split())
        error = self.operation is Operation.ERROR and self.feedback_kind == 'error' and not self.live_reply
        streaming = bool(line) and not error
        listening = (not line and not error and self.operation is Operation.LISTENING
                     and not self.playback_paused)
        if self.realtime.conversation and self.playback_paused:
            line, streaming = 'En pausa', False
        elif error:
            line = self.status.text()
        elif not line:
            if self.operation is Operation.CAPTURE_PAUSED or self.playback_paused:
                line = 'En pausa'
            elif listening:
                line = self.status.text() or 'Escuchando…'
            elif self.operation is Operation.OPENING:
                # Leave the strip quiet until the microphone confirms the first audio.
                line = ''
            elif self.operation is Operation.TRANSCRIBING:
                line = 'Transcribiendo…'
            elif self.turn_in_progress:
                line = 'Preparando respuesta…'
            else:
                line = self.status.text()
        label = 'Configurar el proveedor de voz' if not self.provider.url else ''
        self.voice_info.set_detail('connection', label)
        inset = CaptionStrip.DETAIL_INSET if label else CaptionStrip.INSET
        layout = self.voice_info.layout()
        if layout.contentsMargins().left() != inset:
            layout.setContentsMargins(inset, 0, inset, 0)
        self.voice_info.show()
        self.voice_caption.show_line(line, keep_start=error, streaming=streaming, listening=listening)
        if not self.awaiting_reveal:
            self.voice_caption.start_listening_intro()
        detail = self.status.toolTip() if self.feedback_kind == 'error' else line
        self.voice_info.setAccessibleDescription(detail)
        write_hint = 'Abrir conversación y escribir (Ctrl+Enter)'
        self.voice_info.setToolTip(f'{detail}\n{write_hint}' if detail else write_hint)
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

    @property
    def realtime_supported(self):
        return bool(self.provider.url and self.provider.profile == 'openai' and self.realtime.available)

    @property
    def has_voice_sources(self):
        return bool(self.session.paths or self.session.clipboard)

    def start_realtime_from_chat(self):
        if not self.closing_fade.running and self.realtime_supported:
            self.open_voice_conversation(explicit=True)

    def start_voice_conversation(self, *, explicit=False):
        self.continuous_voice = self.realtime_supported and (explicit or self.connections.realtime)
        if self.continuous_voice:
            self.start_voice_turn(realtime_requested=True)
            self.continuous_voice = self.realtime.busy
        else:
            self.start_voice_turn()

    def start_voice_turn(self, *, realtime_requested=False):
        if self.turn_in_progress:
            return
        if self.voice_stop.retiring is not None:
            self.show_error('Windows está liberando el micrófono. Vuelve a pulsar para hablar.')
            return
        self.voice_review = False
        self.live_question = self.live_reply = ''
        self.feedback_kind = ''
        if not self.provider.url:
            self.show_error(self.config_error or 'Configura una conexión para hablar.')
            self.update_controls()
            return
        with_draft = bool(self.question.toPlainText().strip())
        has_sources = self.has_voice_sources
        with_sources = has_sources or with_draft
        try:
            self.session.ensure_available()
        except ValueError as error:
            self.show_error(str(error))
            return
        use_realtime = realtime_requested or (self.connections.realtime and not with_draft)
        if use_realtime and self.realtime_supported:
            try:
                token = self.text_token()
                request = self.session.begin('Consulta por voz', provider=self.provider.profile,
                                             copied_text='', include_files=False)
                self.voice_request_id = request.id
                self.realtime.start(token, request.history, self.connections.realtime_voice, files=self.session.files,
                                    conversation=self.continuous_voice, reasoning=self.connections.realtime_reasoning,
                                    model=self.connections.realtime_model)
            except (OSError, ValueError) as error:
                self.session.cancel(self.voice_request_id)
                self.voice_request_id = None
                self.show_error(str(error))
            else:
                if self.realtime.microphone_opening is None:
                    self.started_listening()
                else:
                    self.operation = Operation.OPENING
                    self.set_status('')
            self.update_controls()
            return
        self.direct_voice = True
        self.dictate(end_on_pause=not with_sources and self.connections.dictate.service != 'windows',
                     live_preview=self.connections.dictate.service == 'openai')
        if not self.voice.busy:
            self.direct_voice = False

    def press_voice(self):
        if self.closing_fade.running:
            return
        if self.realtime.conversation:
            if self.realtime.microphone is not None:
                paused = not self.playback_paused
                try:
                    self.realtime.set_capture_paused(paused)
                    self.realtime.set_playback_paused(paused)
                except (OSError, ValueError) as error:
                    self.stop()
                    self.show_error(str(error))
                else:
                    self.playback_paused = paused
                    self.update_controls()
            return
        if self.recording or self.operation is Operation.CAPTURE_PAUSED:
            paused = self.operation is not Operation.CAPTURE_PAUSED
            capture = self.realtime if self.realtime.microphone is not None else self.voice
            try:
                capture.set_capture_paused(paused)
            except (OSError, ValueError) as error:
                self.stop()
                self.show_error(str(error))
                return
            self.operation = Operation.CAPTURE_PAUSED if paused else Operation.LISTENING
            self.update_controls()
        elif self.realtime.busy and self.voice_response_in_progress:
            self.interrupt_and_listen()
        elif self.playing_voice:
            self.toggle_playback_pause()
        elif self.turn_in_progress:
            self.stop()
        elif self.voice_review:
            self.reveal_composer()
        elif not self.provider.url:
            self.configure_voice()
        elif not self.compact_voice and (self.question.toPlainText().strip() or self.session.paths or self.session.clipboard):
            self.dictate()
        elif self.compact_voice:
            self.start_voice_conversation()
        else:
            self.start_voice_turn()

    def send_voice_input(self):
        if self.realtime.conversation or not (self.recording or self.operation is Operation.CAPTURE_PAUSED):
            return
        self.operation = Operation.TRANSCRIBING
        if self.realtime.microphone is not None:
            self.realtime.finish_recording()
        else:
            self.voice.finish_dictation()
        self.update_controls()

    def activate_orb(self):
        if not self.compact_voice:
            if self.composer_progress == 1.0 and not self.closing_fade.running:
                _, _, action = self.prompt_action()
                if action is not None:
                    action()
        else:
            self.press_voice()
            self.speaking_orb.launch_wave()

    def toggle_playback_pause(self):
        self.playback_paused = not self.playback_paused
        try:
            if self.realtime.speaker is not None:
                self.realtime.set_playback_paused(self.playback_paused)
            elif self.voice.playback is not None:
                self.voice.set_playback_paused(self.playback_paused)
        except (OSError, ValueError) as error:
            self.stop()
            self.show_error(str(error))
            return
        if not self.playback_paused:
            self.read_next_sentence()
        self.update_controls()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible() and self.screen() is not None:
            self.position_assistant(self.screen())

    def reveal_composer(self):
        self.voice_review = False
        self.set_voice_view(False)
        self.focus_question()
        self.update_controls()

    def focus_question(self, *, from_hotkey=False):
        if not self.isVisible() or self.compact_voice or self.closing_fade.running:
            return
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        if QApplication.platformName() == 'windows':
            hwnd = int(self.winId())
            if from_hotkey:
                focus_hotkey_window(hwnd)
            elif foreground_window() != hwnd:
                set_foreground_window(hwnd)
        elif not self.isActiveWindow():
            self.activateWindow()
        self.question.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def dictate_for_review(self):
        self.reveal_composer()
        if self.realtime.busy:
            self.stop()
        if self.voice.mode == 'dictate':
            if self.recording or self.operation is Operation.CAPTURE_PAUSED:
                self.send_voice_input()
            return
        self.dictate()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def toggle_expanded(self):
        self.expanded = not self.expanded
        name = 'Reducir conversación' if self.expanded else 'Ampliar conversación'
        self.expand_button.setAccessibleName(name)
        self.expand_button.setToolTip(name)
        self.expand_button.symbol = 'restore' if self.expanded else 'expand'
        self.expand_button.update()
        target = float(self.expanded)
        if self.isVisible() and self.animate_views():
            self.expansion.start(self.expansion_progress, target)
        else:
            self.apply_expansion_frame(target)
        self.focus_question()

    def apply_expansion_frame(self, progress):
        self.expansion_progress = progress
        self.fit_composer()

    def configure(self, *, parent=None, panel=None):
        from assistant_setup import ConnectionSetup

        parent = self if parent is None else parent
        if self.connection_dialog is not None:
            return
        if self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing:
            QMessageBox.information(parent, 'Conexiones', 'Detén la consulta en curso para cambiar la conexión.')
            return
        dialog = ConnectionSetup(parent, self.config_path, self.connections)
        if parent is self:
            dialog.setStyleSheet(stylesheet(dark=True, glass=False, neutral=True))
        self.connection_dialog = dialog

        def finish(result):
            self.connection_dialog = None
            if result == QDialog.DialogCode.Accepted:
                self.apply_connections(dialog.settings, dialog.changed_keys)

        if panel is not None:
            dialog.finished.connect(finish)
            dialog.destroyed.connect(lambda: setattr(self, 'connection_dialog', None)
                                     if self.connection_dialog is dialog else None)
            panel.open_subpanel(dialog)
            return
        try:
            finish(dialog.exec())
        finally:
            self.connection_dialog = None
            dialog.deleteLater()

    def configure_voice(self):
        self.reveal_composer()
        self.configure()

    def chat_provider(self):
        provider = self.provider
        if provider.reasoning_levels:
            model = OPENAI_SOL if self.sol_action.isChecked() else OPENAI_LUNA
            if model != provider.model:
                provider = replace(provider, model=model, reasoning='')
        return self.connections.effective_text(provider)

    def populate_reasoning_menu(self):
        provider = self.chat_provider()
        for menu, levels, selected, model in (
            (self.text_reasoning_menu, provider.reasoning_levels,
             provider.reasoning or provider.default_reasoning, provider.model),
            (self.voice_reasoning_menu, REALTIME_REASONING_LEVELS if self.realtime_supported else (),
             self.connections.realtime_reasoning, ''),
        ):
            menu.clear()
            if not levels:
                menu.addAction('Lo gestiona el proveedor' if model else 'Disponible con OpenAI').setEnabled(False)
            for level in levels:
                action = menu.addAction(REASONING_LABELS[level])
                action.setCheckable(True)
                action.setChecked(level == selected)
                action.triggered.connect(lambda checked=False, effort=level, route=model:
                                         self.save_reasoning(effort, route))

    def save_reasoning(self, effort, model):
        if model:
            settings = replace(self.connections, text_reasoning={**self.connections.text_reasoning, model: effort})
        else:
            settings = replace(self.connections, realtime_reasoning=effort)
        try:
            self.connections = settings.save(self.config_path, {})
        except (ValueError, OSError) as error:
            self.show_error(str(error))

    def apply_connections(self, settings, changed_keys):
        changed_text = (replace(self.provider, reasoning='') != replace(settings.text, reasoning='')
                        or self.provider.profile in changed_keys)
        changed_model = (self.provider.profile, self.provider.model) != (settings.text.profile, settings.text.model)
        self.connections = settings
        self.provider = settings.text
        if changed_model:
            self.sol_action.setChecked(self.provider.model == OPENAI_SOL)
        self.config_error = ''
        if changed_text:
            self.stop()
            self.clear_connection_context()
        self.set_status('Conexiones guardadas.')
        self.update_controls()

    def clear_connection_context(self):
        self.session.switch_connection()
        self.copied_text = None
        self.needs_clip_approval = refers_to_copied_text(self.question.toPlainText())
        self.other_drafts = [Draft(draft.text, needs_clip_approval=refers_to_copied_text(draft.text))
                             for draft in self.other_drafts]
        self.credential_id = None
        self.realtime.authorized_context = ''
        self.cancel_import()

    def text_token(self):
        token = self.connections.token(self.provider.profile)
        effective = os.environ.get(self.provider.token_env, '') if self.provider.token_env else token
        route = replace(self.provider, reasoning='')
        identity = (route, sha256(effective.encode()).digest())
        if (self.credential_id is not None and self.credential_id[0] == route
                and self.credential_id != identity):
            self.clear_connection_context()
            self.credential_id = identity
            raise ValueError('Cambió la cuenta. Revisa las fuentes y vuelve a enviar la pregunta.')
        self.credential_id = identity
        return token

    def forget_copied_text(self):
        self.needs_clip_approval = False
        self.copied_text = None
        self.refresh_context()

    def clipboard_for(self, question):
        if not refers_to_copied_text(question):
            return None
        if self.needs_clip_approval:
            raise ValueError('Autoriza el recorte en Revisar portapapeles.')
        if self.copied_text is not None:
            return self.copied_text
        read = (lambda: current_clipboard_text(CONTEXT_LIMIT)) if QApplication.platformName() == 'windows' else (
            lambda: QApplication.clipboard().text())
        self.copied_text = bounded_copied_text(read)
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
        self.set_status('El archivo tardó demasiado. Puedes seguir escribiendo o usar el portapapeles.', marker='error')

    def refresh_context(self):
        count = len(self.session.paths)
        label = 'Revisar 1 archivo' if count == 1 else f'Revisar {count} archivos'
        self.attached.setToolTip('\n'.join(path.name for path in self.session.paths))
        wants_clip = refers_to_copied_text(self.question.toPlainText())
        wants_clip = wants_clip and self.copied_text != ''
        if wants_clip:
            label = label + ' y recorte' if count else 'Revisar portapapeles'
            self.attached.setToolTip('El recorte necesita autorización para esta conexión.' if self.needs_clip_approval else
                                     'Se incluirá el texto copiado al enviar esta pregunta.')
        self.attached.setText(label)
        self.attached.setVisible(bool(count) or wants_clip)
        self.fit_composer()

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, 'Añadir fuentes de texto', '', 'Texto (*.txt *.md *.csv *.tsv *.json *.log *.rst)',
            options=QFileDialog.Option.DontUseNativeDialog)
        self.add_files([Path(path) for path in paths])

    def add_files(self, paths):
        if not paths:
            return
        if self.import_task is not None:
            self.set_status('La lectura de archivos anterior todavía está terminando.', marker='error')
            return
        existing = self.session.paths
        new = list(dict.fromkeys(path for path in paths if path not in existing))
        if not new:
            return
        if len(new) + len(existing) > FILE_LIMIT:
            self.set_status(f'Puedes reunir hasta {FILE_LIMIT} archivos por consulta.', marker='error')
            return
        self.importing = True
        self.import_generation += 1
        task = ContextImport(self.import_generation, new)
        self.import_task = task
        task.signals.finished.connect(self.finish_import)
        self.set_status('')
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
        sources.setAccessibleName('Fuentes preparadas')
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
        authorize = buttons.addButton('Autorizar recorte al enviar', QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(buttons)

        def refresh():
            sources.clear()
            included = []
            question = self.question.toPlainText()
            wants_clip = refers_to_copied_text(question)
            copied = self.copied_text if wants_clip else None
            source = self.session.clipboard if copied is None else copied
            material = context_for(question, source, self.session.files, included=included)
            counts = Counter(included)
            authorize.setVisible(wants_clip and self.needs_clip_approval)
            if wants_clip and copied != '' and not self.needs_clip_approval:
                sources.addItem('Portapapeles · ' + ('pendiente de lectura' if copied is None else 'recorte autorizado'))
            if self.needs_clip_approval:
                partial.setText('Puedes autorizar la lectura del portapapeles para este envío.')
            elif wants_clip and copied is None:
                partial.setText('Al enviar se leerá el portapapeles. Su tamaño puede reducir los fragmentos de archivo.')
            else:
                partial.setText('Material que se enviará con esta pregunta.')
            for index, file in enumerate(self.session.files, 1):
                path = file.path
                used = counts[index]
                detail = ('omitido' if not used else 'completo' if used == len(file.passages)
                          else f'{used} de {len(file.passages)} fragmentos')
                sources.addItem(f'{path.name} · {detail}')
                sources.item(sources.count() - 1).setData(Qt.ItemDataRole.UserRole, str(path))
            preview.setPlainText(material)
            remove.setEnabled(False)

        def allow_clip():
            self.needs_clip_approval = False
            self.refresh_context()
            refresh()

        authorize.clicked.connect(allow_clip)

        def discard():
            for item in sources.selectedItems():
                path = item.data(Qt.ItemDataRole.UserRole)
                if path is None:
                    self.copied_text = ''
                else:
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
        self.accept_file_drop(event)

    def dragMoveEvent(self, event):
        self.accept_file_drop(event)

    def accept_file_drop(self, event):
        paths = local_files(event.mimeData()) if event.possibleActions() & Qt.DropAction.CopyAction else []
        if paths:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()
        return paths

    def dropEvent(self, event):
        if paths := self.accept_file_drop(event):
            self.add_files(paths)

    def send(self, *, spoken=False):
        question = self.question.toPlainText().strip()
        if len(question) > QUESTION_LIMIT:
            self.show_error('La pregunta admite hasta 16.000 caracteres. Puedes copiar el borrador o adjuntarlo como archivo de texto.')
            return
        if (not spoken and not self.compact_voice and not self.importing and self.voice.mode == 'dictate'
                and (self.recording or self.operation is Operation.CAPTURE_PAUSED)):
            self.send_after_dictation = True
            self.send_voice_input()
            return
        if not spoken and not self.compact_voice and not self.importing and question:
            if self.realtime.busy:
                self.stop()
        if self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing:
            if question and not self.compact_voice:
                self.set_status('Espera o detén la acción para enviar.')
            return
        if not question:
            return
        if not self.provider.url:
            self.show_error(self.config_error or 'Elige un proveedor para enviar la pregunta.')
            return
        provider = self.provider if spoken else self.chat_provider()
        web = not spoken and bool(provider.reasoning_levels) and asks_for_web(question)
        try:
            token = self.text_token()
            copied_text = '' if web else self.clipboard_for(question)
            request = self.session.begin(question, copied_text=copied_text, include_files=not web,
                                         provider=self.provider.profile or self.provider.url)
        except (ValueError, RuntimeError) as error:
            self.show_error(str(error))
            return
        try:
            options = {'detailed': request.detailed}
            if spoken:
                options['spoken'] = True
            if web:
                options['web'] = True
            self.connection.send(provider, request.question, request.context, request.messages(), token, **options)
        except ValueError as error:
            self.session.cancel(request.id)
            self.show_error(str(error))
            return
        self.submitted_draft = Draft(self.question.toPlainText(), self.copied_text, self.session.files)
        self.question.clear()
        self.operation = Operation.GENERATING
        self.stream_speech = spoken
        if spoken:
            self.voice_stop.start()
        self.live_reply = ''
        self.answer.scroll_to_end()
        self.render_conversation()
        self.set_status('')
        self.update_controls()

    def append_answer(self, fragment):
        if self.session.pending is not None:
            self.append_voice_caption(fragment)
            if self.stream_speech:
                self.speech_buffer += fragment
                while match := SPOKEN_SENTENCE.search(self.speech_buffer):
                    sentence, self.speech_buffer = self.speech_buffer[:match.end()], self.speech_buffer[match.end():]
                    self.speech_queue.append(sentence.strip())
                self.read_next_sentence()

    def append_voice_caption(self, fragment):
        self.set_voice_reply(self.live_reply + fragment)

    def set_voice_reply(self, text):
        first = not self.live_reply
        self.live_reply = text
        if first:
            self.flush_live_reply()
        elif not self.chat_timer.isActive():
            self.chat_timer.start()
        self.update_stream_caption(first=first)
        self.note_voice_activity()

    def flush_live_reply(self):
        if self.session.pending is not None and self.live_reply:
            self.answer.set_live_message(self.live_reply, False)

    def realtime_received(self, result):
        request_id, self.voice_request_id = self.voice_request_id, None
        if self.session.pending is None or self.session.pending.id != request_id:
            return
        self.session.update_voice(request_id, question=result.question, context=result.context)
        self.session.complete(request_id, result.answer, partial=result.limited)
        self.realtime.authorized_context = ''
        self.live_reply = result.answer
        self.render_conversation()
        self.set_status('La respuesta alcanzó el límite de voz.' if result.limited else '')
        self.update_controls()
        if self.realtime.conversation:
            self.started_listening()
        elif self.continuous_voice:
            self.next_voice_turn.start(200)

    def new_spoken_turn(self):
        if self.voice_request_id is not None and (self.live_question or self.live_reply):
            self.finish_interrupted_voice()
            self.render_conversation()
        if self.voice_request_id is None:
            try:
                request = self.session.begin('Consulta por voz', provider=self.provider.profile,
                                             copied_text='', include_files=False)
            except ValueError as error:
                self.stop()
                self.show_error(str(error))
                self.update_controls()
                return
            self.voice_request_id = request.id
        self.live_question = self.live_reply = ''
        self.started_listening()

    def realtime_cancelled_turn(self):
        self.finish_interrupted_voice()
        self.live_question = self.live_reply = ''
        self.render_conversation()
        self.started_listening()

    def interrupt_and_listen(self):
        continuous = self.continuous_voice
        self.stop()
        self.continuous_voice = continuous
        self.voice_handoff_until = monotonic() + 1.5
        self.operation = Operation.OPENING
        self.update_controls()
        self.continue_voice_conversation()

    def continue_voice_conversation(self):
        handoff = self.voice_handoff_until
        if not ((self.continuous_voice or handoff) and self.isVisible() and self.compact_voice
                and not self.closing_fade.running and self.realtime_supported):
            self.end_voice_conversation()
            return
        if handoff and CaptureWorker.owner.locked():
            if monotonic() < handoff:
                self.next_voice_turn.start(20)
                return
            self.end_voice_conversation()
            self.show_error('Windows no liberó el audio. Vuelve a pulsar la burbuja.')
            self.update_controls()
            return
        self.voice_handoff_until = 0.0
        self.start_voice_turn(realtime_requested=True)
        if not self.realtime.busy:
            self.end_voice_conversation()

    def end_voice_conversation(self):
        self.continuous_voice = False
        self.voice_handoff_until = 0.0
        self.next_voice_turn.stop()

    def realtime_failed(self, message):
        self.end_voice_conversation()
        self.finish_interrupted_voice()
        self.live_question = self.live_reply = ''
        self.voice_review = False
        self.show_voice_error(message)
        self.render_conversation()
        self.update_controls()

    def answer_received(self, response):
        request = self.session.pending
        if request is None:
            return
        self.session.complete(request.id, response)
        self.submitted_draft = None
        self.queue_draft_save()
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
        if self.live_reply:
            self.session.complete(request.id, self.live_reply, partial=True)
        else:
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
        draft, self.submitted_draft = self.submitted_draft, None
        self.recover_draft(draft)

    def recover_draft(self, draft):
        if self.question.toPlainText().strip():
            self.other_drafts.append(draft)
            self.refresh_recovery_menu()
        else:
            self.load_draft(draft)

    def load_draft(self, draft):
        self.session.replace_files(draft.files)
        self.question.setPlainText(draft.text)
        self.copied_text = draft.copied
        self.needs_clip_approval = draft.needs_clip_approval
        self.refresh_context()

    def refresh_recovery_menu(self):
        self.recovery_menu.menuAction().setVisible(bool(self.other_drafts) or bool(self.draft_error))
        self.queue_draft_save()

    def populate_recovery_menu(self):
        self.recovery_menu.clear()
        if self.draft_error:
            self.recovery_menu.addAction(self.draft_error).setEnabled(False)
        for index in reversed(range(len(self.other_drafts))):
            text = ' '.join(self.other_drafts[index].text[:256].split())
            preview = text if len(text) <= 56 else text[:55] + '…'
            action = self.recovery_menu.addAction(preview.replace('&', '&&'))
            action.triggered.connect(lambda checked=False, i=index: self.open_draft(i))

    def open_draft(self, index):
        draft = self.other_drafts.pop(index)
        current = self.question.toPlainText()
        if current.strip():
            self.other_drafts.append(Draft(current, self.copied_text, self.session.files, self.needs_clip_approval))
        self.load_draft(draft)
        self.refresh_recovery_menu()
        self.question.setFocus()

    def render_conversation(self):
        self.chat_timer.stop()
        messages = tuple((turn.question, turn.answer) for turn in self.session.turns)
        self.remember_conversation(messages)
        entries = [(question, reply, reply) for question, reply in messages]
        if self.session.pending is not None:
            entries.append((self.session.pending.question, '', ''))
        self.answer.show_messages(entries)
        self.fit_composer()

    def remember_conversation(self, messages):
        if not messages:
            return
        if self.recent_chats and self.recent_chats[0].id == self.chat_id and self.recent_chats[0].messages == messages:
            return
        current = RecentChat(self.chat_id, messages, datetime.now().astimezone().isoformat(timespec="seconds"))
        previous = tuple(chat for chat in self.recent_chats if chat.id != current.id)
        self.recent_chats = (current, *previous[:RECENT_CHAT_LIMIT - 1])
        if self.history_writable:
            with self.history_lock:
                # Each snapshot includes the latest version of the full history.
                self.history_pending = self.recent_chats
                self.start_state_writer()

    def queue_draft_save(self):
        if self.draft_writable and not self.draft_timer.isActive():
            self.draft_timer.start(900)

    def save_drafts(self):
        self.draft_timer.stop()
        if not self.draft_writable:
            return
        text = self.question.toPlainText()
        recovery = tuple(draft.text for draft in self.other_drafts)
        if self.submitted_draft is not None:
            if text.strip():
                recovery += (self.submitted_draft.text,)
            else:
                text = self.submitted_draft.text
        snapshot = text, recovery
        with self.history_lock:
            if self.draft_snapshot == snapshot:
                return
            self.draft_snapshot = self.draft_pending = snapshot
            self.start_state_writer()

    def drafts_ready_for_restart(self):
        if not self.draft_writable and (self.question.toPlainText() or self.other_drafts or self.submitted_draft):
            return False
        self.save_drafts()
        with self.history_lock:
            return (not self.history_writing and self.draft_snapshot is not None
                    and not self.history_retry_timer.isActive())

    def start_state_writer(self):
        if not self.history_writing:
            self.history_writing = True
            self.history_writer.start(self.flush_saved_state)

    def flush_saved_state(self):
        while True:
            with self.history_lock:
                chats, self.history_pending = self.history_pending, None
                drafts, self.draft_pending = self.draft_pending, None
                if chats is None and drafts is None:
                    self.history_writing = False
                    return
            if chats is not None:
                self.persist_recent_chats(chats)
            if drafts is not None:
                try:
                    self.draft_store.write(drafts)
                except (OSError, ValueError):
                    with self.history_lock:
                        if self.draft_pending is None:
                            self.draft_snapshot = None
                    self.draft_write_result.emit('No se pudieron guardar los borradores. El texto sigue en el asistente.')
                else:
                    self.draft_write_result.emit('')

    def set_draft_error(self, message):
        previous, self.draft_error = self.draft_error, message
        self.refresh_recovery_menu()
        if message:
            self.draft_timer.start(15_000)
            if not self.status.text():
                self.set_status(message, marker='error')
        elif previous and self.status.text() == previous:
            self.set_status('')

    def persist_recent_chats(self, chats):
        try:
            self.recent_store.write(chats)
        except (OSError, ValueError):
            self.history_write_result.emit('No se pudo guardar el historial en disco.')
        else:
            self.history_write_result.emit('')

    def set_history_error(self, message):
        self.history_error = message
        if message and self.history_writable:
            self.history_retry_timer.start()
        else:
            self.history_retry_timer.stop()

    def retry_history(self):
        if self.history_writable and self.recent_chats:
            with self.history_lock:
                self.history_pending = self.recent_chats
                self.start_state_writer()

    def populate_recent_menu(self):
        self.recent_menu.clear()
        for chat in self.recent_chats:
            self.recent_menu.addAction(chat.dated_label.replace('&', '&&'),
                                       lambda checked=False, recent=chat: self.show_recent_chat(recent))
        if self.history_error or not self.recent_chats:
            self.recent_menu.addAction(self.history_error or 'Todavía no hay conversaciones.').setEnabled(False)

    def show_recent_chat(self, chat):
        dialog = QDialog(self)
        dialog.setWindowTitle(chat.label)
        dialog.resize(640, 450)
        dialog.setStyleSheet(stylesheet(dark=True, glass=False, neutral=True))
        layout = QVBoxLayout(dialog)
        transcript = QPlainTextEdit(readOnly=True)
        transcript.setPlainText('\n\n'.join(f'Tú\n{question}\n\nAsistente\n{reply}' for question, reply in chat.messages))
        layout.addWidget(transcript)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton('Copiar conversación', QDialogButtonBox.ButtonRole.ActionRole)
        copy.setIcon(copy_icon())
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.format_conversation(chat.messages)))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    @staticmethod
    def format_conversation(messages):
        parts = ['# Conversación en Cicerón']
        for question, reply in messages:
            parts.extend(('## Pregunta', literal(question), '## Respuesta', literal(reply)))
        return '\n\n'.join(parts) + '\n'

    def conversation_markdown(self):
        return self.format_conversation((turn.question, turn.answer) for turn in self.session.turns)

    def copy_conversation(self):
        QApplication.clipboard().setText(self.conversation_markdown())
        self.set_status('Conversación copiada.')

    def show_error(self, message, *, retry=False):
        self.operation = Operation.ERROR
        detail = f'{message} Puedes volver a enviar la pregunta.' if retry else message
        self.set_status(message, detail=detail, marker='error')
        if retry and self.compact_voice:
            self.voice_review = True

    def set_status(self, text, *, detail=None, marker=''):
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self.status.setToolTip(detail or text)
        self.feedback_kind = marker
        if self.status.property('feedback') != marker:
            self.status.setProperty('feedback', marker)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        self.update_voice_caption()

    def set_voice_transcript(self, text):
        first = not self.live_question
        self.live_question = text
        if text:
            self.note_voice_activity()
        if self.realtime.busy and not self.live_reply:
            self.answer.set_live_message(text or 'Consulta por voz', True)
        self.update_stream_caption(first=first)

    def started_listening(self):
        self.operation = Operation.LISTENING
        self.set_status('')
        self.update_controls()

    def waiting_for_voice(self):
        self.operation = Operation.TRANSCRIBING
        self.set_status('')
        self.update_controls()

    def realtime_question_ready(self, text):
        if self.operation is Operation.TRANSCRIBING:
            self.operation = Operation.GENERATING
        self.session.update_voice(self.voice_request_id, question=text)
        self.set_voice_transcript(text)

    def realtime_speaking(self):
        self.operation = Operation.SPEAKING
        self.set_status('')
        self.update_controls()

    def clear_speech(self):
        self.stream_speech = False
        self.playback_paused = False
        self.speech_buffer = ''
        self.speech_queue.clear()

    def voice_failed(self, message):
        self.send_after_dictation = False
        self.direct_voice = False
        self.dictation_draft = None
        self.clear_speech()
        self.show_voice_error(message)

    def show_voice_error(self, message, *, retry=False):
        if message == NO_PHRASE:
            self.set_status('')
        else:
            self.show_error(message, retry=retry)

    def reading_finished(self):
        if not self.stream_speech and not self.speech_queue:
            self.set_status('Lectura terminada.')

    def read_next_sentence(self):
        if self.playback_paused or self.voice.busy or not self.speech_queue or not self.isVisible():
            return
        try:
            text = ' '.join(self.speech_queue)
            self.speech_queue.clear()
            self.voice.start('read', text, settings=self.connections)
            self.update_controls()
        except (OSError, ValueError) as error:
            self.voice_failed(str(error))

    def dictate(self, *, end_on_pause=False, live_preview=False):
        if self.voice_stop.retiring is not None:
            self.show_error('Windows está liberando el micrófono. Vuelve a pulsar para hablar.')
            return
        if self.voice.microphone is not None:
            self.press_voice()
            return
        if self.session.pending is not None or self.realtime.busy or self.importing:
            return
        try:
            options = {'end_on_pause': True} if end_on_pause else {}
            if live_preview:
                options['live_preview'] = True
            if self.voice.start('dictate', settings=self.connections, **options):
                self.dictation_draft = self.question.toPlainText()
                opening = self.voice.microphone is None or (
                    isinstance(self.voice.microphone, CaptureWorker) and not self.voice.capture_clock.isValid())
                self.operation = Operation.OPENING if opening else Operation.LISTENING
                self.set_status('')
                self.update_controls()
        except (OSError, ValueError, RuntimeError) as error:
            self.show_error(str(error))

    def transcribing(self):
        self.operation = Operation.TRANSCRIBING
        self.set_status('')
        self.update_controls()

    def received_transcript(self, text):
        send_now, self.send_after_dictation = self.send_after_dictation, False
        spoken, self.direct_voice = self.direct_voice, False
        draft = self.question.toPlainText()
        original, self.dictation_draft = self.dictation_draft, None
        if spoken or self.compact_voice:
            self.set_voice_transcript(text)
        caret = self.question.textCursor()
        caret.movePosition(QTextCursor.MoveOperation.End)
        caret.insertText((' ' if draft and not draft[-1].isspace() else '') + text)
        self.question.setTextCursor(caret)
        if not self.compact_voice:
            self.question.setFocus()
        if send_now:
            self.send()
            self.update_controls()
            return
        if spoken and (original is None or original == draft) and not draft.strip() and not self.has_voice_sources:
            self.send(spoken=True)
            if self.session.pending is None:
                self.voice_review = True
                self.update_controls()
            return
        self.voice_review = spoken
        self.set_status('')
        self.update_controls()

    def speak(self, text):
        if self.turn_in_progress or not text:
            return
        try:
            if self.voice.start('read', text, settings=self.connections):
                self.update_controls()
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def preparing_reading(self, part, total):
        self.set_status('')

    def reading(self, part, total):
        self.operation = Operation.SPEAKING
        if self.playback_paused and self.voice.playback is not None:
            self.voice.set_playback_paused(True)
        self.set_status('')
        self.update_controls()

    @property
    def turn_in_progress(self):
        return (self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing
                or bool(self.voice_handoff_until))

    @property
    def recording(self):
        return self.operation is Operation.LISTENING and (
            self.voice.microphone is not None or self.realtime.microphone is not None)

    @property
    def playing_voice(self):
        return self.realtime.speaker is not None or self.voice.mode == 'read' or self.playback_paused

    @property
    def voice_response_in_progress(self):
        return ((self.realtime.busy and self.realtime.microphone is None and self.realtime.microphone_opening is None)
                or self.stream_speech or
                bool(self.speech_queue) or self.voice.mode == 'read')

    def stop_by_voice(self, command):
        if self.realtime.busy or not self.voice_response_in_progress:
            return
        # A speaker can feed its own words back into the local recognizer.
        recent_output = voice_words(self.live_reply[-320:])
        if f' {voice_words(command)} ' not in f' {recent_output} ':
            self.stop()

    def stop_label(self):
        if self.operation is Operation.OPENING:
            return 'Cancelar apertura del micrófono'
        if self.importing and not self.realtime.busy:
            return 'Cancelar carga'
        if self.voice.mode == 'dictate' or self.recording or self.operation is Operation.CAPTURE_PAUSED:
            return 'Cancelar dictado'
        if self.voice.mode == 'read' and self.session.pending is None:
            return 'Detener lectura'
        return 'Detener respuesta'

    def prompt_action(self):
        if self.voice.mode == 'dictate' and (self.recording or self.operation is Operation.CAPTURE_PAUSED):
            return 'send', 'Enviar mensaje', self.send
        if self.send_after_dictation:
            return 'send', 'Transcribiendo para enviar', None
        if self.realtime.busy and not self.importing and self.question.toPlainText().strip():
            return 'send', 'Enviar mensaje y detener voz en directo', self.send
        if self.recording:
            return 'listening', 'Escuchando · Enviar audio', self.send_voice_input
        if self.operation is Operation.CAPTURE_PAUSED:
            return 'send', 'Enviar dictado', self.send_voice_input
        if self.playing_voice and not self.realtime.busy:
            glyph, label = ('play', 'Reanudar respuesta') if self.playback_paused else ('pause', 'Pausar respuesta')
            return glyph, label, self.toggle_playback_pause
        if self.turn_in_progress:
            return 'stop', self.stop_label(), self.stop
        if self.question.toPlainText().strip():
            return 'send', 'Enviar mensaje', self.send
        return 'send', 'Enviar mensaje', None

    def update_controls(self):
        idle = not self.turn_in_progress
        if idle and self.feedback_kind != 'error':
            self.operation = Operation.REVIEW if self.voice_review else Operation.IDLE
        if idle:
            self.playback_paused = False
        if not self.voice_response_in_progress:
            self.voice_stop.stop()
        turns = len(self.session.turns)
        for control in (self.attached, self.reset_action, self.connection_action, self.connect_button):
            control.setEnabled(idle)
        self.attach_button.setEnabled(not self.importing)
        self.attach_button.setToolTip('Preparar archivos para el siguiente mensaje' if self.realtime.busy
                                      else 'Añadir archivos de texto')
        self.update_orb_action()
        recording = self.recording
        capture_paused = self.operation is Operation.CAPTURE_PAUSED
        realtime = self.realtime_supported
        self.realtime_action.setVisible(self.realtime_supported)
        self.realtime_action.setEnabled(idle and realtime)
        selectable_model = bool(self.provider.reasoning_levels)
        self.sol_action.setVisible(selectable_model)
        self.sol_action.setEnabled(idle and selectable_model)
        finishing_dictation = self.voice.mode == 'dictate' and (recording or capture_paused)
        self.dictate_button.setEnabled(idle or self.realtime.busy or finishing_dictation)
        self.dictate_button.symbol = 'stop' if finishing_dictation else 'mic'
        dictation_label = 'Terminar dictado' if finishing_dictation else 'Dictar y revisar'
        self.dictate_button.setAccessibleName(dictation_label)
        self.dictate_button.setToolTip(dictation_label)
        self.dictate_button.update()
        manual_capture = (recording or capture_paused) and not self.realtime.conversation
        self.send_dictation_action.setEnabled(manual_capture)
        self.pause_dictation_action.setVisible(manual_capture)
        self.pause_dictation_action.setText('Reanudar escucha' if capture_paused else 'Pausar escucha')
        self.stop_turn_action.setVisible(not idle)
        self.stop_turn_action.setText(self.stop_label())
        self.connect_button.setVisible(not self.provider.url)
        self.answer.enable_reading(idle)
        self.copy_action.setEnabled(bool(turns))
        self.speaking_orb.set_active(self.realtime.busy or self.voice.mode in ('dictate', 'read'))
        self.update_voice_caption()
        self.fit_composer()
        if not self.voice_idle_timer.isActive():
            self.note_voice_activity()

    def update_orb_action(self):
        sending = not self.compact_voice and self.composer_progress >= .7
        if sending:
            glyph, label, action = self.prompt_action()
            self.speaking_orb.set_action(glyph, label, compact=True)
            self.speaking_orb.setEnabled(self.composer_progress == 1.0 and action is not None)
            return
        self.speaking_orb.setEnabled(self.compact_voice and (not self.realtime.conversation
                                                            or self.realtime.microphone is not None))
        if self.realtime.conversation and self.operation is not Operation.OPENING:
            glyph, label = ('play', 'Reanudar conversación') if self.playback_paused else (
                'listening', 'Pausar conversación')
            self.speaking_orb.set_action(glyph, label)
            return
        if self.operation is Operation.OPENING:
            self.speaking_orb.set_action('stop', 'Cancelar apertura del micrófono')
        elif self.operation is Operation.CAPTURE_PAUSED:
            self.speaking_orb.set_action('play', 'Reanudar escucha')
        elif self.recording:
            self.speaking_orb.set_action('pause', 'Pausar escucha')
        elif self.realtime.busy and self.voice_response_in_progress:
            self.speaking_orb.set_action('mic', 'Interrumpir respuesta y hablar')
        elif self.playing_voice:
            glyph, label = ('play', 'Reanudar respuesta') if self.playback_paused else ('pause', 'Pausar respuesta')
            self.speaking_orb.set_action(glyph, label)
        elif self.voice.mode == 'dictate' or (self.realtime.busy and self.realtime.speaker is None):
            self.speaking_orb.set_action('wait', 'Cancelar el envío o la respuesta')
        elif self.turn_in_progress:
            self.speaking_orb.set_action('stop', self.stop_label())
        elif self.voice_review:
            self.speaking_orb.set_action('edit', 'Revisar antes de enviar')
        elif not self.provider.url:
            self.speaking_orb.set_action('setup', 'Configurar conexión')
        else:
            self.speaking_orb.set_action('mic', 'Hablar')

    def finish_interrupted_voice(self, *, keep_reply=True):
        request_id, self.voice_request_id = self.voice_request_id, None
        if request_id is None:
            return
        question = self.live_question.strip()
        context, self.realtime.authorized_context = self.realtime.authorized_context, ''
        self.session.update_voice(request_id, question=question, context=context)
        if keep_reply and self.live_reply.strip():
            self.session.complete(request_id, self.live_reply.strip(), partial=True)
        else:
            self.session.cancel(request_id)
            if question:
                self.recover_draft(Draft(question, files=self.session.files,
                                        needs_clip_approval=refers_to_copied_text(question)))

    def stop(self):
        self.send_after_dictation = False
        self.end_voice_conversation()
        self.operation = Operation.CANCELLING
        request = self.session.pending
        real_turn = self.realtime.busy
        heard = self.live_reply.strip() if real_turn and self.realtime.speaker is not None else ''
        spoken_question = self.live_question.strip()
        recovered_voice = real_turn and bool(spoken_question) and not heard

        self.voice_stop.stop()
        self.connection.cancel()
        self.realtime.stop()
        self.clear_speech()
        self.voice.stop()
        self.direct_voice = False
        self.dictation_draft = None
        if self.importing and not real_turn:
            self.cancel_import()
        if self.voice_request_id is not None:
            self.finish_interrupted_voice(keep_reply=bool(heard))
            self.voice_review = recovered_voice
        elif request is not None:
            if self.live_reply:
                self.session.complete(request.id, self.live_reply, partial=True)
            else:
                self.session.cancel(request.id)
            self.restore_submitted_draft()
        if request is not None or real_turn:
            self.render_conversation()
        self.live_question = self.live_reply = ''
        self.set_status('')
        self.update_controls()
        if self.isVisible() and not self.compact_voice:
            self.question.setFocus()

    def pause_for_system(self):
        modal = QApplication.activeModalWidget()
        if self.connection_dialog is not None:
            self.connection_dialog.reject()
        elif modal is not None and modal.parentWidget() is self:
            modal.reject()
        self.stop()
        if self.importing:
            self.cancel_import()
        self.save_drafts()
        self.hide()

    def has_unsubmitted_text(self):
        return bool(self.has_voice_sources or self.other_drafts or self.question.toPlainText().strip())

    def reset(self):
        if (self.has_unsubmitted_text() and
                QMessageBox.question(self, 'Nuevo chat',
                                     '¿Empezar otra consulta y descartar el texto sin enviar y los archivos preparados?',
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes):
            return
        self.stop()
        self.new_conversation()

    def new_conversation(self):
        self.session.reset()
        self.chat_id = uuid4().hex
        self.other_drafts.clear()
        self.refresh_recovery_menu()
        self.voice_review = False
        self.live_question = self.live_reply = ''
        self.question.clear()
        self.copied_text = None
        self.needs_clip_approval = False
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
        if watched is self.input_group and event.type() == QEvent.Type.Resize:
            self.queue_prompt_layout()
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel):
            self.realtime.note_activity()
            self.note_voice_activity()
        return super().eventFilter(watched, event)

    def note_voice_activity(self):
        if self.compact_voice and self.isVisible() and not self.closing_fade.running:
            self.voice_idle_timer.start()

    def note_voice_level(self, level):
        if level >= .13:
            self.note_voice_activity()

    def close_idle_voice(self):
        if (not self.compact_voice or not self.isVisible() or self.closing_fade.running
                or self.realtime.conversation):
            return
        capturing = self.recording or self.operation is Operation.CAPTURE_PAUSED
        if ((self.turn_in_progress and not capturing) or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or self.speaking_orb.isDown() or self.voice_info.isDown()):
            self.note_voice_activity()
            return
        self.dismiss_idle_voice()

    def dismiss_idle_voice(self):
        if not self.compact_voice or not self.isVisible() or self.closing_fade.running:
            return
        self.dismiss()

    def dismiss(self):
        if not self.isVisible() or self.closing_fade.running:
            return
        self.awaiting_reveal = False
        self.fade.stop()
        self.view_transition.stop()
        animated = self.windowOpacity() > .01 and self.animate_views()
        if animated:
            # Keep the displayed words while shutting down the live turn.
            for animation in (self.voice_caption.reveal, self.voice_caption.listening_intro):
                if animation.state() == QAbstractAnimation.State.Running:
                    animation.pause()
            self.closing_fade.start(QPointF(self.windowOpacity(), self.close_lift), QPointF(0, self.CLOSE_LIFT))
        if self.voice_response_in_progress:
            self.stop()
        self.finish_visible_voice()
        self.voice_idle_timer.stop()
        if not animated:
            self.close()

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def finish_visible_voice(self):
        self.send_after_dictation = False
        self.end_voice_conversation()
        self.voice_stop.stop()
        self.direct_voice = False
        self.dictation_draft = None
        self.clear_speech()
        if self.realtime.busy:
            self.stop()
        if self.voice.mode is not None:
            self.voice.stop()
            self.update_controls()

    def hideEvent(self, event):
        self.awaiting_reveal = False
        self.voice_idle_timer.stop()
        self.caption_timer.stop()
        self.caption_pending = False
        self.voice_caption.reveal.stop()
        self.fade.stop()
        self.closing_fade.stop()
        self.view_transition.stop()
        self.expansion.stop()
        self.expansion_progress = float(self.expanded)
        self.close_lift = 0
        self.position_views(0.0 if self.compact_voice else 1.0)
        self.speaking_orb.set_active(False)
        self.finish_visible_voice()
        self.visibility_changed.emit(False)
        super().hideEvent(event)
