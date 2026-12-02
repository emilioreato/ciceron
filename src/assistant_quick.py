"""Voice overlay and text composer for the desktop assistant."""
from collections import Counter, deque
from dataclasses import dataclass
from hashlib import sha256
import ctypes
import os
from enum import Enum, auto
from math import ceil
from pathlib import Path
import re
from threading import Event

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QEasingCurve, QPoint, QPointF, QRectF,
                            QRunnable, QSignalBlocker, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QCursor, QPainterPath, QRegion, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from animation_timing import DisplayAnimation
from assistant_audio import NO_PHRASE, CaptureWorker
from assistant_connection import AssistantConnection
from assistant_context import FILE_LIMIT, ContextFile, context_for, refers_to_copied_text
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

@dataclass(frozen=True)
class Draft:
    text: str
    copied: str | None = None
    files: tuple = ()
    needs_clip_approval: bool = False


@dataclass(frozen=True)
class ChatDesign:
    width: int
    expanded_width: int
    inset: int
    spacing: int
    control: int
    text: int
    history_height: int


REFERENCE_CHAT = ChatDesign(536, 830, 14, 8, 30, 14, 190)
CURRENT_CHAT = ChatDesign(608, 864, 20, 12, 34, 15, 292)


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
    CAPTION_WIDTH = 388
    COMPOSER_RADIUS = 22
    STRIP_HEIGHT = (SpeakingOrb.WAVE_SIZE - SpeakingOrb.SIZE) // 2
    VOICE_SIZE = QSize(536, SpeakingOrb.WAVE_SIZE)
    CHAT_ORB_SIZE = 72
    SEND_ORB_SIZE = 58
    CHAT_ORB_GAP = 12
    CHAT_SLIDE = 14
    CHAT_TOP = 20
    VIEW_TRANSITION_MS = 220
    CLOSE_LIFT = 10
    HISTORY_HEIGHT = 190
    material_opening_opacity = .995
    visibility_changed = Signal(bool)

    def __init__(self, owner, settings, *, current_design=True, save_design=None,
                 orb_sends=True, save_orb_sends=None):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle('Asistente de Cicerón')
        self.setProperty('voiceOverlay', True)
        self.setProperty('pureGlass', True)
        self.setAcceptDrops(True)
        self.owner = owner
        self.save_design = save_design
        self.orb_sends = orb_sends
        self.save_orb_sends = save_orb_sends
        self.design = CURRENT_CHAT if current_design else REFERENCE_CHAT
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
        self.dictation_draft = None
        self.voice_review = False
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
        self.saved_turn = 0
        self.awaiting_reveal = False
        self.close_lift = 0
        self.fade = DisplayAnimation(self, self.apply_visibility_frame, 105, QEasingCurve.Type.OutCubic)
        self.closing_fade = DisplayAnimation(self, self.apply_visibility_frame, 210, QEasingCurve.Type.InOutCubic)
        self.closing_fade.finished.connect(self.close)
        self.voice_idle_timer = QTimer(self, singleShot=True, interval=self.VOICE_IDLE_MS,
                                       timerType=Qt.TimerType.PreciseTimer)
        self.voice_idle_timer.timeout.connect(self.close_idle_voice)
        self.caption_timer = QTimer(self, singleShot=True, interval=145)
        self.caption_timer.timeout.connect(self.flush_voice_caption)
        self.caption_pending = False
        self.chat_timer = QTimer(self, interval=40, singleShot=True)
        self.chat_timer.timeout.connect(self.flush_live_reply)
        self.composer_progress = 1.0
        self.view_transition = DisplayAnimation(self, self.position_views, self.VIEW_TRANSITION_MS,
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
        self.voice.listening.connect(self.started_listening)
        self.realtime.transcribing.connect(self.waiting_for_voice)
        self.realtime.speaking.connect(self.realtime_speaking)
        self.realtime.question_preview.connect(self.set_voice_transcript)
        self.realtime.question.connect(self.realtime_question_ready)
        self.realtime.caption.connect(self.append_voice_caption)
        self.realtime.caption_final.connect(self.set_voice_reply)
        self.realtime.completed.connect(self.realtime_received)
        self.realtime.failed.connect(self.realtime_failed)

        self.composer_clip = QScrollArea(self)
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
        self.answer.read_reply.connect(self.speak)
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
        self.send_button.clicked.connect(self.activate_prompt)
        self.send_slot = QWidget()
        send_layout = QVBoxLayout(self.send_slot)
        send_layout.setContentsMargins(0, 0, 0, 0)
        send_layout.addWidget(self.send_button)
        prompt.addWidget(self.send_slot)
        for control in (self.attach_button, self.question, self.send_slot):
            prompt.setAlignment(control, Qt.AlignmentFlag.AlignVCenter)
        self.attached = QPushButton(objectName='assistantSources')
        self.attached.setAutoDefault(False)
        self.attached.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attached.clicked.connect(self.preview_context)
        self.attached.hide()
        self.context_actions = QGridLayout()
        self.context_actions.setContentsMargins(0, 0, 0, 0)
        self.context_actions.setColumnStretch(2, 1)
        layout.addLayout(self.context_actions)
        self.drafts_button = QPushButton(objectName='assistantSources')
        self.drafts_button.setAutoDefault(False)
        self.drafts_button.setToolTip('Elegir un borrador de esta sesión')
        self.drafts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drafts_menu = QMenu(self.drafts_button)
        self.drafts_menu.aboutToShow.connect(self.populate_drafts)
        self.drafts_button.setMenu(self.drafts_menu)
        self.drafts_button.hide()

        layout.addWidget(self.input_group)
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
        self.latest_button = QPushButton('Ir al final', objectName='assistantLatest')
        self.latest_button.setAutoDefault(False)
        self.latest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.latest_button.clicked.connect(self.answer.scroll_to_end)
        self.latest_button.hide()
        self.answer.reading_history.connect(self.latest_button.setVisible)
        toolbar.addWidget(self.latest_button)
        toolbar.addWidget(self.connect_button)
        self.expand_button = self.icon_button(toolbar, 'expand', 'Ampliar conversación', self.toggle_expanded)
        self.fold_button = self.icon_button(toolbar, 'collapse', 'Volver a la vista de voz',
                                           lambda: self.set_voice_view(True))
        self.close_button = self.icon_button(toolbar, 'close', 'Cerrar asistente', self.close_interaction)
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
        conversation.addSeparator()
        self.design_action = conversation.addAction('Diseño actual del asistente')
        self.design_action.setCheckable(True)
        self.design_action.triggered.connect(self.change_chat_design)
        self.orb_action = conversation.addAction('Usar la gota para enviar')
        self.orb_action.setCheckable(True)
        self.orb_action.setChecked(self.orb_sends)
        self.orb_action.triggered.connect(self.change_orb_sends)
        self.voice_info = CaptionStrip(self)
        self.voice_info.setFixedWidth(self.CAPTION_WIDTH)
        self.caption_opacity = QGraphicsOpacityEffect(self.voice_info)
        self.voice_info.setGraphicsEffect(self.caption_opacity)
        self.voice_info.clicked.connect(self.reveal_composer)
        self.voice_info.detail.clicked.connect(self.voice_caption_action)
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
        voice_menu.addAction('Dictar y revisar', self.dictate_for_review)
        self.send_dictation_action = voice_menu.addAction('Enviar dictado', self.send_voice_input)
        self.pause_dictation_action = voice_menu.addAction('Pausar escucha', self.press_voice)
        self.stop_turn_action = voice_menu.addAction('Detener respuesta', self.stop)
        voice_menu.addAction('Cerrar asistente', self.dismiss)
        self.speaking_orb.customContextMenuRequested.connect(
            lambda point: voice_menu.popup(self.speaking_orb.mapToGlobal(point)))
        controls = (self.history_button, self.latest_button, self.connect_button, self.expand_button, self.fold_button,
                    self.close_button, self.answer, self.attached, self.drafts_button, self.attach_button, self.question,
                    self.send_button, self.speaking_orb)
        for first, second in zip(controls, controls[1:]):
            QWidget.setTabOrder(first, second)
        self.voice_info.hide()
        self.setFixedSize(self.VOICE_SIZE)
        self.set_chat_design(current_design)
        self.refresh_context()
        self.update_controls()
        self.fit_composer()
        self.composer_clip.verticalScrollBar().valueChanged.connect(
            lambda _: self.position_views(self.composer_progress) if self.orb_sends and not self.compact_voice else None)

    def change_orb_sends(self, enabled):
        if self.save_orb_sends is not None and not self.save_orb_sends(enabled):
            self.orb_action.setChecked(self.orb_sends)
            return
        self.orb_sends = enabled
        self.size_prompt_controls()
        self.update_controls()

    def change_chat_design(self, current):
        if self.save_design is not None and not self.save_design(current):
            self.design_action.setChecked(self.design is CURRENT_CHAT)
            return
        self.set_chat_design(current)

    def set_chat_design(self, current):
        self.design = design = CURRENT_CHAT if current else REFERENCE_CHAT
        self.design_action.setChecked(current)
        self.HISTORY_HEIGHT = design.history_height
        layout = self.composer.layout()
        layout.setContentsMargins(design.inset, 12 if current else 10, design.inset, design.inset)
        layout.setSpacing(design.spacing)
        for button in (self.attached, self.drafts_button):
            self.context_actions.removeWidget(button)
        self.context_actions.addWidget(self.attached, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.context_actions.addWidget(self.drafts_button, 0 if current else 1, 1 if current else 0,
                                      Qt.AlignmentFlag.AlignLeft)
        self.context_actions.setSpacing(6 if current else 8)
        self.question.setPlaceholderText('Escribe una pregunta…' if current else 'Escribe un mensaje…')
        for button in (self.send_button, self.history_button, self.expand_button, self.fold_button, self.close_button):
            button.setFixedSize(design.control, design.control)
        self.size_prompt_controls()
        self.answer.messages.setSpacing(16 if current else 12)
        self.answer.rich_replies = current
        self._voice_appearance = None
        self.set_live(self.live)
        self.resize_conversation(self.screen())
        self.render_conversation()
        if self.realtime.busy and self.live_question and not self.live_reply:
            self.answer.set_live_message(self.live_question, True)
        elif self.live_reply and self.session.pending is not None:
            self.answer.set_live_message(self.live_reply, False)
        if self.isVisible():
            self.position_assistant(self.screen())

    def size_prompt_controls(self):
        size = self.SEND_ORB_SIZE if self.orb_sends else self.design.control
        attach_size = max(36, self.design.control) if self.orb_sends else self.design.control
        self.send_slot.setFixedSize(size, size)
        self.attach_button.setFixedSize(attach_size, attach_size)
        margins = self.input_group.layout().contentsMargins()
        self.input_group.setMinimumHeight(size + margins.top() + margins.bottom())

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
        self.enable_material(True, self.dark)
        self.winId()

    def open_at_cursor(self, *, dictate=False, shortcut=False):
        switching_to_voice = shortcut and self.isVisible() and not self.compact_voice
        if shortcut and self.turn_in_progress and not switching_to_voice and not self.closing_fade.running:
            if self.recording:
                self.send_voice_input()
            elif self.operation is Operation.CAPTURE_PAUSED:
                self.press_voice()
            else:
                self.stop()
            return
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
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
            self.start_voice_turn()
        if shortcut:
            self.set_voice_view(True)
        else:
            self.reveal_composer()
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
            self.resize_conversation(screen)
            if screen is not None:
                self.position_assistant(screen)
            self.awaiting_reveal = True
            self.setWindowOpacity(0.0)
            self.show()
            if self.compact_voice and screen is not None:
                self.position_assistant(screen)
            if self.awaiting_reveal and (self.material is None or self.material.opening_opacity is None):
                self.present_material_opening(self.material_opening_opacity)
        self.raise_()
        self.activateWindow()
        (self.speaking_orb if self.compact_voice else self.question).setFocus()
        self.refresh_processing_animation()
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
            self.speaking_orb.setFocus()
            self.update_voice_caption()
            self.note_voice_activity()
        else:
            self.voice_idle_timer.stop()
            self.caption_timer.stop()
            self.caption_pending = False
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
        self.refresh_processing_animation()

    def fit_composer(self, screen=None):
        if self.compact_voice and screen is None:
            return
        screen = screen or self.screen()
        chat_width = self.design.expanded_width if self.expanded else self.design.width
        side = 0 if self.orb_sends else self.CHAT_ORB_SIZE + self.CHAT_ORB_GAP
        available_width = screen.availableGeometry().width() if screen else chat_width + side
        width = min(chat_width, available_width - side)
        layout = self.composer.layout()
        if not self.compact_voice and not self.expanded and not self.answer.isHidden():
            lines = self.answer.messages
            natural_height = lines.totalHeightForWidth(self.answer.viewport().width())
            if natural_height < 0:
                natural_height = lines.sizeHint().height()
            self.answer.setFixedHeight(min(self.HISTORY_HEIGHT, max(44, natural_height)))
        if self.question.fit_document():
            self.question.parentWidget().layout().invalidate()
            layout.invalidate()
        height = max(layout.sizeHint().height(), layout.heightForWidth(width - 12))
        overhead = 9 + self.CHAT_SLIDE + self.CHAT_TOP
        available = screen.availableGeometry().bottom() - screen.geometry().top() + 1 if screen else height + overhead
        visible_height = min(height, max(self.VOICE_SIZE.height(), available) - overhead)
        self.composer.setFixedHeight(height)
        self.composer_clip.setFixedSize(width - 12, visible_height)
        self.setFixedSize(width + side, max(self.VOICE_SIZE.height(), overhead + visible_height))
        layout.activate()
        self.input_group.layout().activate()
        self.send_slot.layout().activate()
        self.position_views(self.composer_progress)

    def queue_prompt_layout(self):
        if not self.prompt_layout_timer.isActive():
            self.prompt_layout_timer.start(0)

    def fit_prompt(self):
        self.fit_composer()
        if self.question.hasFocus() and self.composer_clip.verticalScrollBar().maximum() > 0:
            caret = self.question.viewport().mapTo(self.composer, self.question.cursorRect().center())
            self.composer_clip.ensureVisible(caret.x(), caret.y(), 0, self.question.fontMetrics().height())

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
        self.composer_clip.move(6, self.CHAT_TOP + round(self.CHAT_SLIDE * (1.0 - progress)) - self.close_lift)
        self.voice_info.move((self.width() - self.voice_info.width()) // 2, -round(9 * progress) - self.close_lift)
        if self.voice_caption.close_offset != self.close_lift:
            self.voice_caption.close_offset = self.close_lift
            self.voice_caption.update()
        bounds = self.composer_clip.geometry()
        size = self.SEND_ORB_SIZE if self.orb_sends else self.CHAT_ORB_SIZE
        if self.orb_sends:
            target = QPointF(self.send_slot.mapTo(self, QPoint())) + QRectF(self.send_slot.rect()).center()
        else:
            target = QPointF(bounds.right() + 1 + self.CHAT_ORB_GAP + size / 2, bounds.center().y())
        origin = QPointF(self.width() / 2, self.STRIP_HEIGHT + SpeakingOrb.SIZE / 2 - self.close_lift)
        center = origin + (target - origin) * progress
        size = round(SpeakingOrb.SIZE + (size - SpeakingOrb.SIZE) * progress)
        orb = self.speaking_orb
        orb.setGeometry(round(center.x() - size / 2), round(center.y() - size / 2), size, size)
        orb.setVisible(not self.orb_sends or progress < 1.0 or bounds.contains(orb.geometry()))
        self.update_composer_mask(progress)
        self.update_orb_action()
        self.update_voice_mask()
        self.redraw_voice_material()

    def update_composer_mask(self, progress):
        clip = self.composer_clip
        if self.orb_sends and self.live and progress >= .85 and not self.speaking_orb.isHidden():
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
        if self.awaiting_reveal:
            self.awaiting_reveal = False
            if self.windowOpacity() < opacity - .004:
                # The drop is already rendered at full strength behind the window fade.
                self.fade.start(QPointF(.82 if self.compact_voice else .16, 0), QPointF(opacity, 0))
            if self.compact_voice or not self.orb_sends:
                self.speaking_orb.launch_wave()
            self.voice_caption.start_listening_intro()
        elif not self.fade.running:
            self.setWindowOpacity(opacity)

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
        controls = f'''
            QPushButton[assistantIcon="action"] {{ min-width: {self.design.control}px; min-height: {self.design.control}px; }}
        ''' + '''
            QPushButton[assistantIcon] {
                padding: 0; border: 0;
            }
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
            QPushButton#assistantSources, QPushButton#assistantConnect, QPushButton#assistantLatest {{
                color: #f1f2f5; background: rgba(235,240,250,20); border: 1px solid rgba(235,240,250,55);
                border-radius: 11px; padding: 3px 10px; font-size: 12px;
            }}
            QPushButton#assistantSources:hover, QPushButton#assistantConnect:hover, QPushButton#assistantLatest:hover {{
                background: rgba(235,240,250,38); }}
            QPushButton#assistantSources:focus, QPushButton#assistantConnect:focus, QPushButton#assistantLatest:focus {{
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
            QScrollBar:vertical {{ width: 7px; background: transparent; margin: 0; }}
            QScrollBar::handle:vertical {{ background: rgba(239,244,251,79); border-radius: 3px; min-height: 20px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        ''')
        if self.design is CURRENT_CHAT:
            # One quiet reading surface above the existing sampled glass.
            surface = 'rgba(24,28,34,136)' if live else '#24282e'
            self.composer.setStyleSheet(self.composer.styleSheet() + f"""
                QWidget#assistantComposer {{ background: {surface}; border: 1px solid rgba(218,228,237,38); }}
                QLabel#assistantStatus {{ color: #d3dae2; padding-left: 4px; }}
                QLabel#assistantStatus[feedback="error"] {{ color: #ffc9ad; }}
                QWidget#assistantReply, QWidget#userBubble, QTextEdit#assistantPrompt {{
                    font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: {self.design.text}px; }}
                QWidget#assistantReply {{ padding: 5px 4px; color: #f4f4f2; }}
                QWidget#userBubble {{ background: rgba(189,206,224,31); color: #e9edf3;
                    padding: 7px 12px; border-radius: 12px; }}
                QFrame#assistantInput {{ background: rgba(13,17,22,84); border-radius: 16px;
                    border: 1px solid rgba(213,226,240,42); }}
                QFrame#assistantInput[editing="true"] {{ border-color: rgba(186,210,235,135); }}
                QPushButton#assistantSources, QPushButton#assistantLatest {{
                    background: transparent; padding: 4px 8px; border-color: transparent; color: #d9e3ed; }}
                QPushButton#assistantSources:hover, QPushButton#assistantLatest:hover {{
                    background: rgba(208,220,236,24); }}
                QPushButton#assistantSources:focus, QPushButton#assistantLatest:focus {{ border-color: #b7d7fa; }}
            """)
        self.composer_clip.setStyleSheet('QScrollArea#assistantComposerScroll { background: transparent; border: 0; }')
        self.composer_clip.viewport().setAutoFillBackground(False)
        self.fit_composer()

    def position_assistant(self, screen):
        area = screen.availableGeometry()
        target = QPoint(area.center().x() - self.width() // 2, screen.geometry().top() + self.VOICE_TOP)
        if target != self.pos():
            self.move(target)
        self.update_voice_mask()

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
        error = self.feedback_kind == 'error' and not self.live_reply
        streaming = bool(line) and not error
        listening = (not line and not error and self.operation is Operation.LISTENING
                     and not self.playback_paused)
        if error:
            line = self.status.text()
        elif not line:
            if self.operation is Operation.CAPTURE_PAUSED or self.playback_paused:
                line = 'En pausa'
            elif listening:
                line = 'Escuchando…'
            elif self.turn_in_progress:
                line = '…'
            else:
                line = self.status.text() or 'Abrir conversación'
        missing_provider = not self.provider.url
        can_send = self.operation is Operation.CAPTURE_PAUSED
        label = 'Enviar dictado' if can_send else 'Configurar el proveedor de voz' if missing_provider else ''
        self.voice_info.set_detail('send' if can_send else 'connection', label)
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
        self.voice_info.setToolTip(f'{detail}\n{write_hint}' if detail != 'Abrir conversación' else write_hint)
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
        with_sources = bool(self.session.paths or self.session.clipboard or self.question.toPlainText().strip())
        try:
            self.session.ensure_available()
        except ValueError as error:
            self.show_error(str(error))
            return
        if (not with_sources and self.connections.realtime and self.provider.profile == 'openai'
                and self.realtime.available):
            try:
                token = self.text_token()
                request = self.session.begin('Consulta por voz', provider=self.provider.profile)
                self.voice_request_id = request.id
                self.realtime.start(token, request.history, self.connections.realtime_voice)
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
        else:
            self.start_voice_turn()

    def send_voice_input(self):
        if not (self.recording or self.operation is Operation.CAPTURE_PAUSED):
            return
        self.operation = Operation.TRANSCRIBING
        if self.realtime.microphone is not None:
            self.realtime.finish_recording()
        else:
            self.voice.finish_dictation()
        self.update_controls()

    def activate_prompt(self):
        if self.closing_fade.running:
            return
        _, _, action = self.prompt_action(self.orb_sends)
        if action is not None:
            action()

    def activate_orb(self):
        if self.orb_sends and not self.compact_voice:
            if self.composer_progress == 1.0 and not self.closing_fade.running:
                self.activate_prompt()
        else:
            self.press_voice()
            self.speaking_orb.launch_wave()

    def voice_caption_action(self):
        if self.operation is Operation.CAPTURE_PAUSED:
            self.send_voice_input()
        else:
            self.configure_voice()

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
        if self.isVisible():
            self.position_assistant(self.screen())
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

    def apply_connections(self, settings, changed_keys):
        changed_text = self.provider != settings.text or self.provider.profile in changed_keys
        self.connections = settings
        self.provider = settings.text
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
        identity = (self.provider, sha256(effective.encode()).digest())
        if (self.credential_id is not None and self.credential_id[0] == self.provider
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
            raise ValueError('Cambió la conexión. Autoriza el recorte en Revisar portapapeles.')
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
                partial.setText('Cambió la conexión. Puedes autorizar la lectura del portapapeles para este envío.')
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
            token = self.text_token()
            copied_text = self.clipboard_for(question)
            request = self.session.begin(question, copied_text=copied_text, provider=self.provider.profile or self.provider.url)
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
        if self.answer.isHidden():
            self.answer.show()
            self.fit_composer()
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

    def realtime_failed(self, message):
        transcript = self.live_question
        self.finish_interrupted_voice()
        if transcript and not self.live_reply:
            self.voice_review = True
        self.show_voice_error(message, retry=bool(transcript))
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
            self.refresh_drafts()
        else:
            self.load_draft(draft)

    def load_draft(self, draft):
        self.session.replace_files(draft.files)
        self.question.setPlainText(draft.text)
        self.copied_text = draft.copied
        self.needs_clip_approval = draft.needs_clip_approval
        self.refresh_context()

    def refresh_drafts(self):
        count = len(self.other_drafts)
        self.drafts_button.setText(f'Borradores ({count})')
        self.drafts_button.setVisible(bool(count))

    def populate_drafts(self):
        self.drafts_menu.clear()
        for index in reversed(range(len(self.other_drafts))):
            text = ' '.join(self.other_drafts[index].text.split())
            preview = text if len(text) <= 56 else text[:55] + '…'
            action = self.drafts_menu.addAction(preview.replace('&', '&&'))
            action.triggered.connect(lambda checked=False, i=index: self.open_draft(i))

    def open_draft(self, index):
        draft = self.other_drafts.pop(index)
        current = self.question.toPlainText()
        if current.strip():
            self.other_drafts.append(Draft(current, self.copied_text, self.session.files, self.needs_clip_approval))
        self.load_draft(draft)
        self.refresh_drafts()
        self.question.setFocus()

    def render_conversation(self):
        self.chat_timer.stop()
        entries = [(turn.question, turn.display_answer, turn.answer) for turn in self.session.turns]
        if self.session.pending is not None:
            entries.append((self.session.pending.question, '', ''))
        self.answer.show_messages(entries)
        self.answer.setVisible(bool(entries))
        self.fit_composer()

    def conversation_markdown(self):
        parts = ['# Conversación en Cicerón']
        for turn in self.session.turns:
            parts.extend(('## Pregunta', literal(turn.question), '## Respuesta', literal(turn.display_answer)))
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
            entry = Entry.create('nota', f'Pregunta\n{turn.question}\n\nRespuesta\n{turn.display_answer}', turn.context,
                                 topic=turn.question.splitlines()[0][:100], source='Asistente de Cicerón')
            Notebook(self.config_path.parent / 'cuaderno').save(entry)
        except (OSError, ValueError) as error:
            self.show_error(str(error))
            return
        self.saved_turn = len(self.session.turns)
        self.set_status('Intercambio guardado en el cuaderno.')
        self.update_controls()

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
        if self.realtime.busy and text:
            if self.answer.isHidden():
                self.answer.show()
                self.fit_composer()
            if not self.live_reply:
                self.answer.set_live_message(text, True)
        self.update_stream_caption(first=first)

    def started_listening(self):
        self.operation = Operation.LISTENING
        self.set_status('')
        self.update_controls()

    def waiting_for_voice(self):
        self.operation = Operation.TRANSCRIBING
        self.voice_stop.start()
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
        except (OSError, ValueError) as error:
            self.show_error(str(error))

    def transcribing(self):
        self.operation = Operation.TRANSCRIBING
        self.set_status('')
        self.update_controls()

    def received_transcript(self, text):
        spoken, self.direct_voice = self.direct_voice, False
        draft = self.question.toPlainText()
        original, self.dictation_draft = self.dictation_draft, None
        if spoken or self.compact_voice:
            self.set_voice_transcript(text)
        if original is not None and draft != original:
            self.recover_draft(Draft(text))
            self.voice_review = True
            self.set_status('Dictado disponible en Borradores.' if draft.strip() else 'Revisa el dictado.')
            self.update_controls()
            return
        self.question.setPlainText(' '.join(part for part in (draft, text) if part))
        if not self.compact_voice:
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
        return self.session.pending is not None or self.voice.busy or self.realtime.busy or self.importing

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
        if not self.voice_response_in_progress:
            return
        # A speaker can feed its own words back into the local recognizer.
        queued_words = ''.join(text for _, text in self.realtime.captions)
        recent_output = voice_words((self.live_reply + queued_words)[-320:])
        if f' {voice_words(command)} ' not in f' {recent_output} ':
            self.stop()

    def stop_label(self):
        if self.operation is Operation.OPENING:
            return 'Cancelar apertura del micrófono'
        if self.importing:
            return 'Cancelar carga'
        if self.voice.mode == 'dictate' or self.recording or self.operation is Operation.CAPTURE_PAUSED:
            return 'Cancelar dictado'
        if self.voice.mode == 'read' and self.session.pending is None:
            return 'Detener lectura'
        return 'Detener respuesta'

    def prompt_action(self, integrated):
        if self.recording or self.operation is Operation.CAPTURE_PAUSED:
            return 'send', 'Enviar dictado', self.send_voice_input
        if integrated and self.playing_voice:
            glyph, label = ('play', 'Reanudar respuesta') if self.playback_paused else ('pause', 'Pausar respuesta')
            return glyph, label, self.toggle_playback_pause
        if self.turn_in_progress:
            return 'stop', self.stop_label(), self.stop
        if self.question.toPlainText().strip():
            return 'send', 'Enviar mensaje', self.send
        if integrated:
            if not self.provider.url:
                return 'setup', 'Configurar conexión', self.configure_voice
            return 'mic', 'Dictar mensaje', self.dictate_for_review
        return 'send', 'Enviar mensaje', None

    def update_send_button(self):
        glyph, label, action = self.prompt_action(False)
        self.send_button.symbol = glyph
        self.send_button.setAccessibleName(label)
        self.send_button.setToolTip(label)
        self.send_button.setEnabled(action is not None)
        self.send_button.update()
        self.update_orb_action()

    def update_controls(self):
        idle = not self.turn_in_progress
        if idle and self.feedback_kind != 'error':
            self.operation = Operation.REVIEW if self.voice_review else Operation.IDLE
        if idle:
            self.playback_paused = False
        if not self.voice_response_in_progress:
            self.voice_stop.stop()
        turns = len(self.session.turns)
        for control in (self.attach_button, self.attached, self.reset_action, self.connection_action, self.connect_button):
            control.setEnabled(idle)
        self.update_send_button()
        recording = self.recording
        capture_paused = self.operation is Operation.CAPTURE_PAUSED
        self.send_dictation_action.setEnabled(recording or capture_paused)
        self.pause_dictation_action.setVisible(recording or capture_paused)
        self.pause_dictation_action.setText('Reanudar escucha' if capture_paused else 'Pausar escucha')
        self.stop_turn_action.setVisible(not idle)
        self.stop_turn_action.setText(self.stop_label())
        self.connect_button.setVisible(not self.provider.url)
        self.answer.enable_reading(idle)
        self.copy_action.setEnabled(bool(turns))
        self.copy_reply_action.setEnabled(bool(turns))
        self.export_action.setEnabled(idle and bool(turns))
        self.save_action.setEnabled(idle and turns > self.saved_turn)
        self.send_button.setVisible(not self.orb_sends)
        self.speaking_orb.set_active(self.realtime.busy or self.voice.mode in ('dictate', 'read'))
        self.refresh_processing_animation()
        self.update_voice_caption()
        self.fit_composer()
        self.note_voice_activity()

    def update_orb_action(self):
        sending = self.orb_sends and not self.compact_voice and self.composer_progress >= .7
        if sending:
            glyph, label, action = self.prompt_action(True)
            self.speaking_orb.set_action(glyph, label)
            self.speaking_orb.setEnabled(self.composer_progress == 1.0 and action is not None)
            return
        self.speaking_orb.setEnabled(not self.orb_sends or self.compact_voice)
        if self.operation is Operation.OPENING:
            self.speaking_orb.set_action('stop', 'Cancelar apertura del micrófono')
        elif self.operation is Operation.CAPTURE_PAUSED:
            self.speaking_orb.set_action('play', 'Reanudar escucha')
        elif self.recording:
            self.speaking_orb.set_action('pause', 'Pausar escucha')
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

    def refresh_processing_animation(self):
        self.send_button.set_processing(not self.orb_sends and not self.compact_voice
                                        and self.send_button.symbol == 'stop')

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
                self.recover_draft(Draft(question, context or None))

    def stop(self):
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
        if self.importing:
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
        self.set_status('Dictado listo para revisar.' if recovered_voice else '')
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

    def close_interaction(self):
        if self.turn_in_progress:
            self.stop()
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
        self.close_lift = 0
        self.position_views(0.0 if self.compact_voice else 1.0)
        self.speaking_orb.set_active(False)
        self.finish_visible_voice()
        self.visibility_changed.emit(False)
        super().hideEvent(event)
