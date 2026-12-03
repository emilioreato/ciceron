"""One short OpenAI voice turn, independent of the desktop overlay."""
from base64 import b64decode, b64encode
from collections import deque
from dataclasses import dataclass
import json
from queue import Empty, SimpleQueue
import re
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication

try:
    from websockets.exceptions import InvalidStatus, WebSocketException
    from websockets.sync.client import connect
except ImportError:
    connect = None

from assistant_audio import NO_PHRASE, CaptureWorker, Microphone, SpeechEnd, audio_level
from assistant_connection import connection_error
from assistant_desktop import clipboard_sequence, current_clipboard_text, current_selection, external_window
from assistant_pcm import PcmSpeaker, PlaybackWorker
from assistant_prompts import VOICE_INSTRUCTIONS
from assistant_tools import AssistantTools, VOICE_CONTEXT_LIMIT


MODEL = 'gpt-realtime-2.1-mini'
URL = f'wss://api.openai.com/v1/realtime?model={MODEL}'
TRANSCRIPTION_URL = 'wss://api.openai.com/v1/realtime?intent=transcription'
RATE = 24_000
FRAME_MS = 20
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000
DEFAULT_VOICE = 'cedar'
INITIAL_SILENCE_SECONDS = 9
TURN_SECONDS = 45
MAX_AUDIO = RATE * 2 * 30
MAX_OUTPUT = 2400
RESPONSE_SECONDS = 20


@dataclass(frozen=True)
class VoiceExchange:
    question: str
    answer: str
    context: str
    first_audio_ms: int
    limited: bool = False


def realtime_socket(token, url=URL):
    return connect(url, server_hostname='api.openai.com', additional_headers={'Authorization': f'Bearer {token}'},
                   open_timeout=6, close_timeout=.25, compression=None, max_size=512_000)


class VoiceProtocol:
    """Process a single WebSocket response and at most one local tool request."""

    def __init__(self, socket, history, send_event, voice=DEFAULT_VOICE, *, transcription=False):
        self.socket = socket
        self.emit = send_event
        self.question = self.answer = self.context = ''
        self.input_item = None
        self.preview_item = None
        self.preview = ''
        self.ready = False
        self.transcribed = False
        self.tool = None
        self.requested_tool = False
        self.response_done = False
        self.response_pending = False
        self.limited = False
        self.audio_size = 0
        self.first_audio_ms = None
        self.committed_at = None
        self.transcription_only = transcription
        pcm = {'type': 'audio/pcm', 'rate': RATE}
        audio_input = {'format': pcm, 'turn_detection': None,
                       'transcription': {'model': 'gpt-live-transcribe',
                                         'keywords': ['portapapeles', 'clipboard', 'seleccionado', 'adjuntos']}}
        if transcription:
            self.send('session.update', session={'type': 'transcription', 'audio': {'input': audio_input}})
            return
        self.send('session.update', session={
            'type': 'realtime', 'instructions': VOICE_INSTRUCTIONS, 'output_modalities': ['audio'],
            'reasoning': {'effort': 'none'},
            'audio': {'input': audio_input,
                      'output': {'format': pcm, 'voice': voice, 'speed': 0.9}},
            'tools': AssistantTools.definitions, 'max_output_tokens': 192,
        })
        for role, content in history[-4:]:
            content_type = 'input_text' if role == 'user' else 'output_text'
            self.send('conversation.item.create', item={'type': 'message', 'role': role,
                                                        'content': [{'type': content_type, 'text': content[:600]}]})

    def send(self, kind, **fields):
        self.socket.send(json.dumps({'type': kind, **fields}))

    def append(self, data):
        self.send('input_audio_buffer.append', audio=b64encode(data).decode('ascii'))

    def commit(self):
        self.committed_at = monotonic()
        self.send('input_audio_buffer.commit')
        if not self.transcription_only:
            self.response_pending = True
            self.send('response.create')

    def cancel(self):
        if self.response_pending:
            self.send('response.cancel')
            self.response_pending = False

    def tool_output(self, output, context):
        self.context = context
        call_id = self.tool['call_id']
        self.tool = None
        self.response_done = False
        self.send('conversation.item.create', item={
            'type': 'function_call_output', 'call_id': call_id, 'output': output,
        })
        self.response_pending = True
        self.send('response.create', response={'tool_choice': 'none'})

    def read(self, raw):
        event = json.loads(raw)
        kind = event['type']
        if kind == 'error':
            code = event.get('error', {}).get('code')
            status = 429 if code in ('insufficient_quota', 'credit_balance_exhausted', 'rate_limit_exceeded') else None
            raise ValueError(connection_error(status, raw) if status else 'OpenAI rechazó el turno de voz rápida.')
        if kind in ('session.updated', 'transcription_session.updated'):
            self.ready = True
        elif kind == 'input_audio_buffer.committed':
            self.input_item = event['item_id']
        elif kind == 'conversation.item.input_audio_transcription.delta' and not self.transcribed:
            item = event['item_id']
            if item == (self.input_item or self.preview_item or item):
                self.preview_item = item
                self.preview = (self.preview + event['delta'])[:6000]
                self.emit('question_preview', self.preview)
        elif kind in ('conversation.item.input_audio_transcription.completed',
                      'conversation.item.input_audio_transcription.failed') and event['item_id'] == self.input_item:
            self.question = event.get('transcript', '').strip()[:6000]
            self.transcribed = True
            if self.question:
                self.emit('question', self.question)
            if self.transcription_only:
                if self.question:
                    return self.question
                raise ValueError('La transcripción en directo quedó incompleta.')
        elif kind == 'response.output_audio.delta':
            audio = b64decode(event['delta'], validate=True)
            self.audio_size += len(audio)
            if not audio or len(audio) % 2 or self.audio_size > MAX_AUDIO:
                raise ValueError('El audio de la respuesta es incompatible o demasiado largo.')
            if self.first_audio_ms is None:
                self.first_audio_ms = int((monotonic() - self.committed_at) * 1000)
            self.emit('audio', audio)
        elif kind == 'response.output_audio_transcript.delta':
            delta = event['delta']
            self.answer += delta
            if len(self.answer) > MAX_OUTPUT:
                raise ValueError('La respuesta de voz es demasiado larga.')
            self.emit('caption', delta)
        elif kind == 'response.output_audio_transcript.done':
            self.finish_caption(event['transcript'])
        elif kind == 'response.done':
            self.response_pending = False
            response = event['response']
            details = response.get('status_details') or {}
            self.limited = response['status'] == 'incomplete' and details.get('reason') == 'max_output_tokens'
            if not self.limited and response['status'] != 'completed':
                error = details.get('error') or {}
                if error.get('code') in ('insufficient_quota', 'credit_balance_exhausted', 'rate_limit_exceeded'):
                    raise ValueError(connection_error(429, json.dumps({'error': error})))
                raise ValueError('OpenAI no completó la respuesta de voz.')
            calls = [item for item in response['output'] if item['type'] == 'function_call']
            if calls:
                if self.limited:
                    raise ValueError('La solicitud de herramienta quedó incompleta.')
                if len(calls) != 1 or self.requested_tool:
                    raise ValueError('La voz rápida admite una herramienta por turno.')
                self.tool = calls[0]
            else:
                complete = ' '.join(part.get('transcript', '') for item in response['output']
                                    if item['type'] == 'message' for part in item.get('content', ())
                                    if part['type'] == 'output_audio').strip()
                if complete:
                    self.finish_caption(complete)
            self.response_done = True

        if self.response_done and self.transcribed:
            if self.tool is not None and not self.requested_tool:
                self.requested_tool = True
                try:
                    arguments = json.loads(self.tool.get('arguments') or '{}')
                except (TypeError, ValueError):
                    arguments = None
                self.emit('tool', (self.tool['name'], arguments, self.question))
            elif self.tool is None:
                if not self.answer.strip() or self.first_audio_ms is None:
                    raise ValueError('OpenAI no devolvió una respuesta de audio utilizable.')
                return VoiceExchange(self.question or (self.preview.strip() if self.preview_item == self.input_item
                                                       else ''), self.answer.strip(), self.context, self.first_audio_ms,
                                     self.limited)
        return None

    def finish_caption(self, transcript):
        if len(transcript) > MAX_OUTPUT:
            raise ValueError('La respuesta de voz es demasiado larga.')
        if transcript != self.answer:
            self.answer = transcript
            self.emit('caption_final', transcript)


class VoiceWorker:
    def __init__(self, token, history, emit, voice=DEFAULT_VOICE, *, transcription=False):
        self.commands = SimpleQueue()
        self.cancelled = Event()
        Thread(target=self.run, args=(token, history, emit, voice, transcription), name='Voz-Ciceron', daemon=True).start()

    def run(self, token, history, emit, voice, transcription=False):
        def publish(event, data):
            if not self.cancelled.is_set():
                emit(event, data)

        try:
            with realtime_socket(token, TRANSCRIPTION_URL if transcription else URL) as socket:
                if self.cancelled.is_set():
                    return
                protocol = VoiceProtocol(socket, history, publish, voice, transcription=transcription)
                try:
                    self.exchange(socket, protocol, publish)
                finally:
                    if self.cancelled.is_set():
                        protocol.cancel()
        except InvalidStatus as error:
            publish('error', connection_error(error.response.status_code, error.response.body))
        except TimeoutError:
            publish('error', 'OpenAI tardó demasiado en responder por voz.')
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
            publish('error', 'OpenAI devolvió un turno de voz incompatible.')
        except ValueError as error:
            publish('error', str(error))
        except (OSError, WebSocketException):
            publish('error', 'Se interrumpió la conexión de voz rápida con OpenAI.')

    def exchange(self, socket, protocol, publish):
        ready_until = monotonic() + 4
        while not self.cancelled.is_set():
            if not protocol.ready and monotonic() >= ready_until:
                raise TimeoutError
            try:
                while protocol.ready and not self.cancelled.is_set():
                    command, data = self.commands.get_nowait()
                    if command == 'audio':
                        protocol.append(data)
                    elif command == 'commit':
                        protocol.commit()
                    elif command == 'tool':
                        protocol.tool_output(*data)
            except Empty:
                pass
            if protocol.committed_at is not None and monotonic() - protocol.committed_at > RESPONSE_SECONDS:
                raise TimeoutError
            try:
                raw = socket.recv(timeout=.015)
            except TimeoutError:
                continue
            result = protocol.read(raw)
            if result is not None:
                publish('result', result)
                return


class RealtimeVoice(QObject):
    listening = Signal()
    transcribing = Signal()
    speaking = Signal()
    question = Signal(str)
    question_preview = Signal(str)
    caption = Signal(str)
    caption_final = Signal(str)
    level = Signal(float)
    completed = Signal(object)
    failed = Signal(str)
    received = Signal(int, str, object)

    def __init__(self, parent, read_clipboard):
        super().__init__(parent)
        self.tools = AssistantTools(read_clipboard)
        self.worker = self.microphone = self.speaker = self.result = None
        self.microphone_opening = None
        self.captions = deque()
        self.pending_silence = bytearray()
        self.capture_paused_at = None
        self.playback_paused = False
        self.generation = 0
        self.authorized_context = ''
        self.source_window = None
        self.attached_files = ()
        self.clipboard_stamp = None
        self.desktop_reader = None
        self.tool_used = False
        self.timer = QTimer(self, interval=15, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.received.connect(self.handle, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self):
        return self.worker is not None

    @property
    def available(self):
        return connect is not None

    def start(self, token, history, voice=DEFAULT_VOICE, *, files=()):
        if self.busy:
            return
        if not re.fullmatch(r'[!-~]{1,4096}', token):
            raise ValueError('Revisa la clave de OpenAI en Conexiones.')
        if connect is None:
            raise ValueError('Actualiza el entorno de Cicerón para usar la voz de OpenAI.')
        windows = QGuiApplication.platformName() == 'windows'
        self.source_window = external_window() if windows else None
        self.attached_files = tuple(files)
        self.clipboard_stamp = None
        self.tool_used = False
        if windows:
            self.microphone_opening = CaptureWorker(
                lambda: Microphone(RATE, frame_ms=FRAME_MS, max_seconds=TURN_SECONDS))
        else:
            self.microphone = Microphone(RATE, frame_ms=FRAME_MS, max_seconds=TURN_SECONDS)
        self.gate = SpeechEnd(FRAME_MS, start_ms=80)
        self.capture_started = monotonic()
        self.authorized_context = ''
        self.generation += 1
        generation = self.generation
        try:
            self.worker = VoiceWorker(token, history, lambda event, data: self.received.emit(generation, event, data), voice)
        except RuntimeError as error:
            self.stop()
            raise ValueError('No se pudo iniciar la conexión de voz.') from error
        self.timer.start()

    def tick(self):
        try:
            if self.microphone_opening is not None:
                self.microphone_opening.poll()
                if not self.microphone_opening.ready.is_set():
                    return
                opening, self.microphone_opening = self.microphone_opening, None
                self.microphone = opening
                self.capture_started = monotonic()
                self.listening.emit()
            if self.microphone is not None:
                mic = self.microphone
                if isinstance(mic, CaptureWorker):
                    mic.poll()
                    if mic.stopping.is_set():
                        if mic.result.done():
                            self.microphone = None
                            self.commit_tail(mic.drain() + mic.result.result())
                        return
                self.capture()
            elif self.speaker is not None:
                self.level.emit(self.speaker.advance())
                if self.result is not None and not self.speaker.buffers and not self.playback_paused:
                    result = self.result
                    self.stop()
                    self.completed.emit(result)
        except (OSError, ValueError, RuntimeError) as error:
            self.fail(str(error))

    def capture(self):
        data = self.microphone.drain() if isinstance(self.microphone, CaptureWorker) else self.microphone.read_pcm()
        audio = bytearray()
        last = False
        for offset in range(0, len(data), FRAME_BYTES):
            frame = data[offset:offset + FRAME_BYTES]
            level = audio_level(frame)
            self.level.emit(level)
            chunk, last = self.gate.feed(frame, level)
            if chunk and self.gate.quiet:
                self.pending_silence.extend(chunk)
            elif chunk:
                audio.extend(self.pending_silence)
                self.pending_silence.clear()
                audio.extend(chunk)
        if audio:
            self.worker.commands.put(('audio', bytes(audio)))
        if self.capture_paused_at is not None:
            return
        if last:
            self.finish_recording()
            return
        elapsed = monotonic() - self.capture_started
        if not self.gate.started and elapsed >= INITIAL_SILENCE_SECONDS:
            self.fail(NO_PHRASE)
        elif elapsed >= TURN_SECONDS:
            self.finish_recording()

    def finish_recording(self):
        if self.microphone is None:
            return
        if isinstance(self.microphone, CaptureWorker):
            if not self.microphone.stopping.is_set():
                self.microphone.finish()
            return
        try:
            self.capture_last()
        except (OSError, ValueError) as error:
            self.fail(str(error))

    def set_capture_paused(self, paused):
        self.microphone.set_paused(paused)
        if paused:
            self.capture_paused_at = monotonic()
            self.level.emit(0)
        elif self.capture_paused_at is not None:
            self.capture_started += monotonic() - self.capture_paused_at
            self.capture_paused_at = None
            self.gate.quiet = 0

    def set_playback_paused(self, paused):
        self.speaker.set_paused(paused)
        self.playback_paused = paused
        if paused:
            self.level.emit(0)
        else:
            while self.captions:
                signal, text = self.captions.popleft()
                signal.emit(text)

    def capture_last(self):
        microphone, self.microphone = self.microphone, None
        self.commit_tail(microphone.finish(pcm=True))

    def commit_tail(self, tail):
        # Keep a small natural tail, without uploading the full pause used locally.
        tail = bytes(self.pending_silence[:8 * FRAME_BYTES]) + tail
        self.pending_silence.clear()
        if not self.gate.started:
            tail = b''.join(self.gate.lead) + tail
            if len(tail) < RATE * 2 // 5 or audio_level(tail) < .09:
                self.fail(NO_PHRASE)
                return
        if tail:
            self.worker.commands.put(('audio', tail))
        if QGuiApplication.platformName() == 'windows':
            self.clipboard_stamp = clipboard_sequence()
        self.worker.commands.put(('commit', None))
        self.level.emit(0)
        self.transcribing.emit()

    def handle(self, generation, event, data):
        if not self.busy or generation != self.generation:
            return
        if event == 'error':
            self.fail(data)
        elif event == 'question':
            self.question.emit(data)
        elif event == 'question_preview':
            self.question_preview.emit(data)
        elif event in ('caption', 'caption_final'):
            signal = self.caption if event == 'caption' else self.caption_final
            if self.playback_paused:
                self.captions.append((signal, data))
            else:
                signal.emit(data)
        elif event == 'tool':
            if not self.tool_used:
                self.tool_used = True
                self.request_tool(generation, data)
        elif event == 'tool_result':
            output, context = data
            if context:
                self.authorized_context = context
            self.worker.commands.put(('tool', (output, context)))
        elif event == 'result':
            self.result = data
        elif event == 'audio':
            try:
                if self.speaker is None:
                    self.speaker = (PlaybackWorker(RATE) if QGuiApplication.platformName() == 'windows'
                                    else PcmSpeaker(RATE))
                    self.speaking.emit()
                self.speaker.write(data, audio_level(data))
            except (OSError, ValueError) as error:
                self.fail(str(error))

    def request_tool(self, generation, request):
        if (QGuiApplication.platformName() != 'windows'
                or request[0] not in (AssistantTools.clipboard, AssistantTools.selection)):
            self.handle(generation, 'tool_result', self.tools.run(*request, files=self.attached_files))
            return
        if self.desktop_reader is not None and self.desktop_reader.is_alive():
            self.handle(generation, 'tool_result', (self.tools.error('La consulta anterior a Windows sigue ocupada.'), ''))
            return
        worker = self.worker
        source = self.source_window
        stamp = self.clipboard_stamp or 0

        def read():
            if worker.cancelled.is_set():
                return
            result = self.tools.run(
                *request,
                read_clipboard=lambda: current_clipboard_text(VOICE_CONTEXT_LIMIT, expected=stamp),
                read_selection=lambda: current_selection(source, VOICE_CONTEXT_LIMIT),
            )
            if not worker.cancelled.is_set():
                self.received.emit(generation, 'tool_result', result)

        self.desktop_reader = Thread(target=read, name='Contexto-voz-Ciceron', daemon=True)
        try:
            self.desktop_reader.start()
        except RuntimeError:
            self.handle(generation, 'tool_result', (self.tools.error('No se pudo consultar la fuente en Windows.'), ''))

    def fail(self, message):
        self.stop()
        self.failed.emit(message)

    def stop(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.cancelled.set()
        self.source_window = None
        self.attached_files = ()
        self.clipboard_stamp = None
        self.timer.stop()
        opening, self.microphone_opening = self.microphone_opening, None
        if opening is not None:
            opening.finish(discard=True)
        microphone, self.microphone = self.microphone, None
        speaker, self.speaker = self.speaker, None
        self.result = None
        self.capture_paused_at = None
        self.playback_paused = False
        self.captions.clear()
        self.pending_silence.clear()
        if microphone is not None:
            microphone.finish(discard=True)
        if speaker is not None:
            speaker.close()
        self.level.emit(0)
