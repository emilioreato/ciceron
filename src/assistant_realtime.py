"""One OpenAI voice turn, independent of the desktop overlay."""
from array import array
from base64 import b64decode, b64encode
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
from math import isfinite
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

from agenda_tool import (DEFINITION as AGENDA_DEFINITION, NAME as AGENDA_TOOL, confirms_agenda,
                         instructions as agenda_instructions)
from assistant_audio import NO_PHRASE, CaptureWorker, Microphone, SpeechEnd, audio_level
from assistant_connection import AssistantConnection, Provider, connection_error
from assistant_context import fold_text, voice_source_requested
from assistant_desktop import clipboard_sequence, current_clipboard_text, current_selection, external_window
from assistant_pcm import PcmSpeaker, PlaybackWorker
from assistant_prompts import VOICE_INSTRUCTIONS
from assistant_settings import DEFAULT_REALTIME_REASONING, REALTIME_MODELS, REALTIME_REASONING_LEVELS
from assistant_tools import AssistantTools, VOICE_CONTEXT_LIMIT, asks_for_web, contextual_web_question, rejects_web


MODEL = REALTIME_MODELS[0]
URL = f'wss://api.openai.com/v1/realtime?model={MODEL}'
FALLBACK_URL = f'wss://api.openai.com/v1/realtime?model={REALTIME_MODELS[1]}'
TRANSCRIPTION_URL = 'wss://api.openai.com/v1/realtime?intent=transcription'
RATE = 24_000
FRAME_MS = 20
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000
DEFAULT_VOICE = 'cedar'
INITIAL_SILENCE_SECONDS = 9
CONVERSATION_IDLE_SECONDS = 15
TURN_SECONDS = 45
MAX_AUDIO = RATE * 2 * 90
MAX_OUTPUT = 6000
MAX_OUTPUT_TOKENS = 1536
VOICE_HISTORY_CHARS = 900
VOICE_CONTEXT_TOKENS = 8000
WEB_RESULT_CHARS = 3200
TRANSCRIPT_SECONDS = 7
WEB_LOOKUP_SECONDS = 30
FIRST_AUDIO_SECONDS = 20
RESPONSE_SECONDS = 100
PLAYBACK_RELEASE_SECONDS = 6
MAX_PENDING_AUDIO_PACKETS = 256
PLAYOUT_BYTES_PER_MS = RATE * 2 // 1000
PLAYOUT_BLOCK_BYTES = PLAYOUT_BYTES_PER_MS * 80
OVERLAP_PROBE_SECONDS = .50
OVERLAP_ECHO_TAIL_SECONDS = .14
OVERLAP_WAIT_SECONDS = 6.0
OVERLAP_RETRY_SECONDS = .40
FRAGMENT_GRACE_SECONDS = 1.15
DEFAULT_VISIBLE_SPANISH_CHARS_PER_MS = .016
WEB_TOOL = 'buscar_web'
WEB_DEFINITION = {
    'type': 'function', 'name': WEB_TOOL,
    'description': 'Busca información pública para la pregunta confirmada de este turno. '
                   'Úsala si se pide buscar, si el dato es actual o si hace falta verificarlo.',
    'parameters': {'type': 'object', 'properties': {
        'nombres': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 2,
                    'description': 'Nombres públicos completos pronunciados por el usuario en turnos anteriores '
                                   'que ayuden a identificar el tema de la pregunta actual.'},
    }, 'additionalProperties': False},
}


def bounded_delivery_rate(value):
    # Port of AsisOP's realtimePlayout.ts. Rates are characters per played millisecond.
    return min(.020, max(.013, value)) if isfinite(value) else DEFAULT_VISIBLE_SPANISH_CHARS_PER_MS


def visible_transcript_for(canonical, previous, elapsed_ms, rate):
    hard_limit = int(max(0, elapsed_ms) * bounded_delivery_rate(rate))
    if hard_limit <= len(previous):
        return previous
    raw_end = min(hard_limit, len(canonical))
    if raw_end == len(canonical):
        return canonical
    boundary = canonical.rfind(' ', 0, raw_end + 1)
    end = boundary + 1 if boundary > len(previous) else raw_end
    return canonical[:end]


class ConversationNoiseGate:
    """Keep the start of speech, dropping isolated impulses before server VAD."""

    def __init__(self):
        self.pending = bytearray()
        self.candidate = bytearray()
        self.candidate_frames = 0
        self.candidate_gap = False
        self.speaking = False
        self.quiet_frames = 0

    def feed(self, data, *, playing):
        self.pending.extend(data)
        output = bytearray()
        peak = 0.0
        limit = 9 if playing else 6
        floor = 165 if playing else 115
        complete = len(self.pending) // FRAME_BYTES * FRAME_BYTES
        for offset in range(0, complete, FRAME_BYTES):
            frame = self.pending[offset:offset + FRAME_BYTES]
            samples = array('h', frame)[::4]
            strength = sum(abs(sample) for sample in samples) / len(samples)
            audible = strength >= floor
            if self.speaking:
                output.extend(frame)
                self.quiet_frames = 0 if audible else self.quiet_frames + 1
                self.speaking = self.quiet_frames < 11
            elif audible:
                self.candidate.extend(frame)
                self.candidate_frames += 1
                if self.candidate_frames >= limit:
                    output.extend(self.candidate)
                    self.candidate.clear()
                    self.candidate_frames = 0
                    self.candidate_gap = False
                    self.quiet_frames = 0
                    self.speaking = True
            elif self.candidate and not self.candidate_gap:
                # Preserve a brief gap between the first syllables without passing isolated bumps.
                self.candidate.extend(frame)
                self.candidate_gap = True
            else:
                output.extend(bytes(len(self.candidate) + FRAME_BYTES))
                self.candidate.clear()
                self.candidate_frames = 0
                self.candidate_gap = False
            if audible and self.speaking:
                # Meter the strongest admitted frame, even when the batch ends in silence.
                peak = max(peak, strength - floor)
        del self.pending[:complete]
        return bytes(output), min(1.0, (peak / 1100) ** .5) if complete else None


@dataclass(frozen=True)
class VoiceExchange:
    question: str
    answer: str
    context: str
    first_audio_ms: int
    limited: bool = False


class MissingVoiceResponse(ValueError):
    pass


def resembles_playback(question, answer):
    words = re.findall(r'\w+', fold_text(question))
    if len(words) < 3 or len(words) > 35:
        return False
    playback = re.findall(r'\w+', fold_text(answer))[-180:]
    size = len(words)
    if size < 5:
        return any(words == playback[i:i + size] for i in range(len(playback) - size + 1))
    return any(SequenceMatcher(None, words, playback[i:i + size], autojunk=False).ratio() >= .85
               for i in range(len(playback) - size + 2))


def is_backchannel(phrase):
    return fold_text(phrase).strip(' .,!¡¿?') in {'yeah', 'yep', 'aja', 'mhm', 'mm', 'mmm', 'uh-huh'}


def has_dangling_word(phrase):
    words = re.findall(r'[^\W\d_]+', fold_text(phrase))
    return len(words) >= 3 and words[-1] in {'de', 'del', 'para', 'sobre', 'con', 'que', 'of', 'about', 'with'}


def join_fragments(prefix, continuation):
    prefix = prefix.rstrip(' ,.…?!')
    first, _, rest = continuation.partition(' ')
    if fold_text(prefix.rsplit(' ', 1)[-1]) == fold_text(first.rstrip(' ,.…')) and rest:
        continuation = rest
    return f'{prefix} {continuation}'


def realtime_socket(token, url=URL):
    return connect(url, server_hostname='api.openai.com', additional_headers={'Authorization': f'Bearer {token}'},
                   open_timeout=6, close_timeout=.25, compression=None, max_size=512_000)


class VoiceProtocol:
    """Process a single WebSocket response and at most one local tool request."""

    def __init__(self, socket, history, send_event, voice=DEFAULT_VOICE, *,
                 transcription=False, conversation=False, agenda=False, reasoning=DEFAULT_REALTIME_REASONING):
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
        self.response_started_at = None
        self.transcription_only = transcription
        self.response_number = 0
        self.response_tag = None
        self.agenda_draft_turn = None
        self.agenda_confirmation_ready = False
        pcm = {'type': 'audio/pcm', 'rate': RATE}
        audio_input = {'format': pcm, 'turn_detection': None, 'transcription': {
            'model': 'gpt-live-transcribe',
            'languages': ['es', 'en'],
            'prompt': 'Transcribe las palabras tal como se oyen. Conversación principalmente en español '
                      'con posibles frases en inglés. Conserva el idioma original de cada frase.',
            'keywords': ['Cicerón', 'portapapeles'],
        }}
        if conversation:
            audio_input['turn_detection'] = {
                'type': 'semantic_vad', 'eagerness': 'medium',
                'create_response': False, 'interrupt_response': False,
            }
            audio_input['noise_reduction'] = {'type': 'near_field'}
        if transcription:
            self.send('session.update', session={'type': 'transcription', 'audio': {'input': audio_input}})
            return
        definitions = (*AssistantTools.definitions, WEB_DEFINITION)
        if agenda:
            definitions += (AGENDA_DEFINITION,)
        self.send('session.update', session={
            'type': 'realtime', 'instructions': VOICE_INSTRUCTIONS + (' ' + agenda_instructions() if agenda else ''),
            'output_modalities': ['audio'],
            'reasoning': {'effort': reasoning}, 'parallel_tool_calls': False,
            'audio': {'input': audio_input,
                      'output': {'format': pcm, 'voice': voice, 'speed': 1.0}},
            'tools': definitions, 'max_output_tokens': MAX_OUTPUT_TOKENS,
            'truncation': {'type': 'retention_ratio', 'retention_ratio': .8,
                           'token_limits': {'post_instructions': VOICE_CONTEXT_TOKENS}},
        })
        for role, content in history[-6:]:
            content_type = 'input_text' if role == 'user' else 'output_text'
            self.send('conversation.item.create', item={'type': 'message', 'role': role,
                                                        'content': [{'type': content_type, 'text': content[:VOICE_HISTORY_CHARS]}]})

    def send(self, kind, **fields):
        self.socket.send(json.dumps({'type': kind, **fields}))

    def append(self, data):
        self.send('input_audio_buffer.append', audio=b64encode(data).decode('ascii'))

    def commit(self):
        self.committed_at = monotonic()
        self.send('input_audio_buffer.commit')

    def create_response(self, tool_choice=None):
        self.response_number += 1
        self.response_tag = str(self.response_number)
        self.response_pending = True
        self.response_started_at = monotonic()
        response = {'metadata': {'ciceron_turn': self.response_tag}}
        if tool_choice is not None:
            response['tool_choice'] = tool_choice
        self.send('response.create', response=response)

    def accept_transcript(self):
        # Realtime's native audio interpretation can disagree with ASR. Keep
        # one user message, containing the same words shown in the history.
        self.send('conversation.item.delete', item_id=self.input_item)
        if not self.question:
            raise MissingVoiceResponse('No pude transcribir la frase. Inténtalo de nuevo.')
        self.send('conversation.item.create', item={
            'type': 'message', 'role': 'user',
            'content': [{'type': 'input_text', 'text': self.question}],
        })
        web_requested = (asks_for_web(self.question) and not rejects_web(self.question)
                         and not voice_source_requested(self.question))
        choice = {'type': 'function', 'name': WEB_TOOL} if web_requested else None
        if self.agenda_confirmation_ready and confirms_agenda(self.question):
            choice = {'type': 'function', 'name': AGENDA_TOOL}
        self.agenda_confirmation_ready = False
        self.create_response(choice)

    def check_deadline(self, now):
        if self.committed_at is None:
            return
        if not self.transcribed:
            limit = FIRST_AUDIO_SECONDS if self.transcription_only else TRANSCRIPT_SECONDS
            if now - self.committed_at >= limit:
                raise MissingVoiceResponse('No llegó la transcripción. Inténtalo de nuevo.')
            return
        if self.tool is not None:
            limit = WEB_LOOKUP_SECONDS + 5
        else:
            limit = FIRST_AUDIO_SECONDS if self.first_audio_ms is None else RESPONSE_SECONDS
        if self.response_started_at is not None and now - self.response_started_at >= limit:
            raise TimeoutError

    def cancel(self):
        if self.response_pending:
            self.send('response.cancel')
            self.response_pending = False

    def tool_output(self, output, context):
        self.context = context
        call_id = self.tool['call_id']
        if self.tool['name'] == AGENDA_TOOL and json.loads(output).get('confirmar'):
            self.agenda_draft_turn = self.input_item
        self.tool = None
        self.response_done = False
        self.send('conversation.item.create', item={
            'type': 'function_call_output', 'call_id': call_id, 'output': output,
        })
        self.create_response('none')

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
        elif (kind in ('conversation.item.input_audio_transcription.completed',
                       'conversation.item.input_audio_transcription.failed')
              and not self.transcribed and event['item_id'] == self.input_item):
            self.question = event.get('transcript', '').strip()[:6000]
            if not self.question:
                # Interim fragments are not a confirmed transcript after ASR fails.
                self.preview = ''
                self.emit('question_preview', '')
            self.transcribed = True
            if self.question:
                self.emit('question', self.question)
            if self.transcription_only:
                if self.question:
                    return self.question
                raise ValueError('La transcripción en directo quedó incompleta.')
            self.accept_transcript()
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
                self.response_started_at = monotonic()
                try:
                    arguments = json.loads(self.tool.get('arguments') or '{}')
                except (TypeError, ValueError):
                    arguments = None
                self.emit('tool', (self.tool['name'], arguments, self.question))
            elif self.tool is None:
                if not self.answer.strip() or self.first_audio_ms is None:
                    raise MissingVoiceResponse('OpenAI no devolvió una respuesta de audio utilizable.')
                return VoiceExchange(self.question, self.answer.strip(), self.context, self.first_audio_ms, self.limited)
        return None

    def finish_caption(self, transcript):
        if len(transcript) > MAX_OUTPUT:
            raise ValueError('La respuesta de voz es demasiado larga.')
        if transcript != self.answer:
            self.answer = transcript
            self.emit('caption_final', transcript)


class ConversationProtocol(VoiceProtocol):
    """Keep the conversation open and discard audio from interrupted responses."""

    def __init__(self, socket, history, emit, voice, *, agenda=False, reasoning=DEFAULT_REALTIME_REASONING):
        super().__init__(socket, history, emit, voice, conversation=True, agenda=agenda, reasoning=reasoning)
        self.response_id = None
        self.audio_item = None
        self.committed = False
        self.cancelled_at = None
        self.overlap_item = None
        self.overlap_committed_at = None
        self.overlap_answer = ''
        self.awaiting_playback = None
        self.fragment = ''
        self.fragment_due = None
        self.last_reply = next((text for role, text in reversed(history) if role == 'assistant'), '')

    def check_cancelled_response(self, now):
        if self.cancelled_at is not None and now - self.cancelled_at >= .5:
            self.discard_response()

    def discard_response(self):
        self.cancelled_at = self.committed_at = self.response_id = None
        self.committed = self.response_done = self.response_pending = False
        self.input_item = self.preview_item = None
        self.awaiting_playback = None
        self.fragment, self.fragment_due = '', None
        self.emit('turn_cancelled', self.audio_item)
        self.audio_item = None

    def check_deadline(self, now):
        if self.fragment_due is not None and now >= self.fragment_due:
            phrase, self.fragment, self.fragment_due = self.fragment, '', None
            self.read_turn_event(json.dumps({
                'type': 'conversation.item.input_audio_transcription.completed',
                'item_id': self.input_item, 'transcript': phrase,
            }))
        if self.overlap_committed_at is not None and now - self.overlap_committed_at >= TRANSCRIPT_SECONDS:
            self.send('conversation.item.delete', item_id=self.overlap_item)
            self.clear_overlap()
            self.emit('overlap_ignored', None)
        self.check_cancelled_response(now)
        if self.awaiting_playback is not None and now - self.committed_at >= 2:
            # The UI normally acknowledges within one tick. Keep the next
            # response usable if the Windows audio device fails to report back.
            self.acknowledge_interrupt(self.input_item, 0, '')
        try:
            super().check_deadline(now)
        except MissingVoiceResponse as error:
            self.send('conversation.item.delete', item_id=self.input_item)
            self.discard_response()
            self.emit('turn_notice', str(error))

    def clear_overlap(self):
        self.overlap_item = self.overlap_committed_at = None
        self.overlap_answer = ''

    def start_turn(self, item, *, wait_for_playback=False):
        self.cancel()
        if self.fragment_due is not None:
            self.fragment_due = None
            self.emit('question_preview', '')
        self.emit('speech_started', (item, self.audio_item))
        if self.tool and self.tool.get('id'):
            self.send('conversation.item.delete', item_id=self.tool['id'])
        if self.committed and (not self.transcribed or self.awaiting_playback is not None):
            self.send('conversation.item.delete', item_id=self.input_item)
        self.awaiting_playback = self.audio_item if wait_for_playback else None
        self.input_item = item
        self.preview_item = None
        self.question = self.answer = self.context = self.preview = ''
        self.transcribed = self.response_done = self.requested_tool = self.limited = False
        self.committed = False
        self.cancelled_at = None
        self.committed_at = self.first_audio_ms = self.tool = self.response_id = self.audio_item = None
        self.response_started_at = None
        self.audio_size = 0

    def commit_turn(self):
        self.committed = True
        self.committed_at = monotonic()
        self.emit('speech_ended', None)

    def playback_finished(self, input_item, *, agenda_ready=False):
        if input_item == self.input_item:
            if self.agenda_draft_turn is not None and self.agenda_draft_turn == input_item:
                self.agenda_confirmation_ready = agenda_ready
                self.agenda_draft_turn = None
            if self.overlap_item is not None:
                self.overlap_answer = self.answer
            self.audio_item = None

    def accept_transcript(self):
        if self.awaiting_playback is None:
            super().accept_transcript()

    def acknowledge_interrupt(self, input_item, played_bytes, heard):
        if input_item != self.input_item or self.awaiting_playback is None:
            return
        audio_item, self.awaiting_playback = self.awaiting_playback, None
        if played_bytes is not None:
            self.truncate(audio_item, played_bytes)
            if heard:
                # The server removes the transcript during truncation. Preserve
                # the part actually heard so “sí” can still refer to it.
                self.send('conversation.item.create', item={
                    'type': 'message', 'role': 'assistant',
                    'content': [{'type': 'output_text', 'text': heard}],
                })
        if self.transcribed:
            self.accept_transcript()

    def read(self, raw):
        event = json.loads(raw)
        kind = event['type']
        if kind == 'error' and event.get('error', {}).get('code') == 'response_cancel_not_active':
            return None
        if kind == 'input_audio_buffer.speech_started':
            if self.overlap_committed_at is not None:
                self.send('conversation.item.delete', item_id=self.overlap_item)
            self.clear_overlap()
            if self.audio_item is not None:
                # The mic may be picking up the speakers. Verify the phrase
                # before stopping local playback or cancelling its response.
                self.overlap_item = event['item_id']
                self.overlap_answer = self.answer
            else:
                self.start_turn(event['item_id'])
            return None
        if self.overlap_item is not None and event.get('item_id') == self.overlap_item:
            if kind == 'input_audio_buffer.committed':
                self.overlap_committed_at = monotonic()
            if kind in ('conversation.item.input_audio_transcription.completed',
                        'conversation.item.input_audio_transcription.failed'):
                phrase = event.get('transcript', '').strip()
                old_answer = self.answer or self.overlap_answer
                self.clear_overlap()
                if not phrase or is_backchannel(phrase) or resembles_playback(phrase, old_answer):
                    self.send('conversation.item.delete', item_id=event['item_id'])
                    self.emit('overlap_ignored', None)
                    return None
                self.start_turn(event['item_id'], wait_for_playback=True)
                self.commit_turn()
            else:
                return None
        if kind == 'input_audio_buffer.committed':
            if event['item_id'] != self.input_item:
                return None
            self.commit_turn()
        elif kind == 'response.created':
            if (self.committed and self.response_pending
                    and (event['response'].get('metadata') or {}).get('ciceron_turn') == self.response_tag):
                self.response_id = event['response']['id']
            return None
        elif kind == 'response.done':
            if event['response']['id'] != self.response_id:
                return None
            if event['response']['status'] == 'cancelled':
                # The server may cancel the old response just before announcing the new speech.
                self.cancelled_at = monotonic()
                self.response_pending = False
                self.committed_at = self.response_id = None
                return None
        elif kind.startswith('response.'):
            if not self.response_id or event.get('response_id') != self.response_id:
                return None
            if kind == 'response.output_audio.delta':
                self.audio_item = (event['item_id'], event.get('content_index', 0))
        elif kind.startswith('conversation.item.input_audio_transcription.') and event['item_id'] != self.input_item:
            return None
        if kind == 'conversation.item.input_audio_transcription.completed' and not self.transcribed:
            phrase = event.get('transcript', '').strip()
            if self.fragment and self.fragment_due is None and phrase:
                phrase = join_fragments(self.fragment, phrase)
                self.fragment = ''
                event['transcript'] = phrase
                raw = json.dumps(event)
            if self.fragment_due is not None:
                return None
            if is_backchannel(phrase) and not self.last_reply.rstrip().endswith('?'):
                self.send('conversation.item.delete', item_id=self.input_item)
                self.emit('question_preview', '')
                self.discard_response()
                return None
            if has_dangling_word(phrase):
                self.fragment = phrase
                self.fragment_due = monotonic() + FRAGMENT_GRACE_SECONDS
                self.emit('question_preview', phrase)
                return None
        return self.read_turn_event(raw)

    def read_turn_event(self, raw):
        try:
            result = super().read(raw)
        except MissingVoiceResponse as error:
            self.discard_response()
            self.emit('turn_notice', str(error))
            return None
        if result is not None:
            self.last_reply = result.answer
            if result.limited:
                self.agenda_draft_turn = None
            self.response_done = self.committed = False
            self.committed_at = self.response_id = None
        return result

    def truncate(self, item, played_bytes):
        item_id, index = item
        self.send('conversation.item.truncate', item_id=item_id, content_index=index,
                  audio_end_ms=played_bytes * 1000 // (2 * RATE))


class VoiceWorker:
    def __init__(self, token, history, emit, voice=DEFAULT_VOICE, *, transcription=False, conversation=False,
                 agenda=False, reasoning=DEFAULT_REALTIME_REASONING, model=MODEL):
        self.commands = SimpleQueue()
        self.cancelled = Event()
        Thread(target=self.run, args=(token, history, emit, voice, transcription, conversation, agenda, reasoning, model),
               name='Voz-Ciceron', daemon=True).start()

    def run(self, token, history, emit, voice, transcription=False, conversation=False, agenda=False,
            reasoning=DEFAULT_REALTIME_REASONING, model=MODEL):
        def publish(event, data):
            if not self.cancelled.is_set():
                emit(event, data)

        try:
            with ExitStack() as stack:
                url = TRANSCRIPTION_URL if transcription else (FALLBACK_URL if model == REALTIME_MODELS[1] else URL)
                try:
                    socket = stack.enter_context(realtime_socket(token, url))
                except InvalidStatus as error:
                    if url != URL or error.response.status_code not in (403, 404):
                        raise
                    socket = stack.enter_context(realtime_socket(token, FALLBACK_URL))
                if self.cancelled.is_set():
                    return
                protocol = (ConversationProtocol(socket, history, publish, voice, agenda=agenda, reasoning=reasoning)
                            if conversation else VoiceProtocol(socket, history, publish, voice,
                                                              transcription=transcription, agenda=agenda,
                                                              reasoning=reasoning))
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
                # Read provider events even while commands keep arriving.
                for _ in range(16):
                    if not protocol.ready or self.cancelled.is_set():
                        break
                    command, data = self.commands.get_nowait()
                    if command == 'audio':
                        protocol.append(data)
                    elif command == 'commit':
                        protocol.commit()
                    elif command == 'tool':
                        protocol.tool_output(*data)
                    elif command == 'scoped_tool':
                        item, output, context = data
                        if protocol.input_item == item and protocol.tool is not None:
                            protocol.tool_output(output, context)
                    elif command == 'truncate':
                        protocol.truncate(*data)
                    elif command == 'played':
                        item, agenda_ready = data
                        protocol.playback_finished(item, agenda_ready=agenda_ready)
                    elif command == 'interrupted':
                        protocol.acknowledge_interrupt(*data)
            except Empty:
                pass
            now = monotonic()
            protocol.check_deadline(now)
            try:
                raw = socket.recv(timeout=.015)
            except TimeoutError:
                continue
            result = protocol.read(raw)
            if result is not None:
                publish('result', result)
                if not isinstance(protocol, ConversationProtocol):
                    return


class RealtimeVoice(QObject):
    listening = Signal()
    speech_started = Signal()
    turn_cancelled = Signal()
    turn_notice = Signal(str)
    conversation_idle = Signal()
    transcribing = Signal()
    speaking = Signal()
    question = Signal(str)
    question_preview = Signal(str)
    caption = Signal(str)
    level = Signal(float)
    completed = Signal(object)
    failed = Signal(str)
    received = Signal(int, str, object)

    def __init__(self, parent, read_clipboard):
        super().__init__(parent)
        self.tools = AssistantTools(read_clipboard)
        self.web = AssistantConnection(self)
        self.web_request = None
        self.web_token = ''
        self.spoken_questions = deque(maxlen=6)
        self.web_deadline = QTimer(self, interval=WEB_LOOKUP_SECONDS * 1000, singleShot=True)
        self.web_deadline.timeout.connect(lambda: self.finish_web('La búsqueda tardó demasiado.', failed=True))
        self.web.answered.connect(self.finish_web)
        self.web.failed.connect(lambda message: self.finish_web(message, failed=True))
        self.agenda = None
        self.agenda_proposal = None
        self.agenda_ready = False
        self.worker = self.microphone = self.speaker = self.result = None
        self.microphone_opening = None
        self.generated_caption = self.displayed_caption = ''
        self.delivery_rate = DEFAULT_VISIBLE_SPANISH_CHARS_PER_MS
        self.pending_silence = bytearray()
        self.capture_paused_at = None
        self.playback_paused = False
        self.overlap_muted_until = None
        self.overlap_check_after = 0.0
        self.generation = 0
        self.authorized_context = ''
        self.source_window = None
        self.attached_files = ()
        self.clipboard_stamp = None
        self.desktop_reader = None
        self.tool_used = False
        self.conversation = False
        self.input_item = None
        self.output_started = False
        self.idle_since = None
        self.utterance_activity = None
        self.noise_gate = None
        self.retiring_speaker = None
        self.playback_release_at = 0.0
        self.queued_output = deque()
        self.timer = QTimer(self, interval=15, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.received.connect(self.handle, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self):
        return self.worker is not None

    @property
    def available(self):
        return connect is not None

    def start(self, token, history, voice=DEFAULT_VOICE, *, files=(), conversation=False,
              reasoning=DEFAULT_REALTIME_REASONING, model=MODEL):
        if self.busy:
            return
        if not re.fullmatch(r'[!-~]{1,4096}', token):
            raise ValueError('Revisa la clave de OpenAI en Conexiones.')
        if connect is None:
            raise ValueError('Actualiza el entorno de Cicerón para usar la voz de OpenAI.')
        if reasoning not in REALTIME_REASONING_LEVELS:
            raise ValueError('El nivel de razonamiento de voz no está disponible.')
        self.web_token = token
        self.spoken_questions.clear()
        windows = QGuiApplication.platformName() == 'windows'
        self.source_window = external_window() if windows else None
        self.attached_files = tuple(files)
        self.clipboard_stamp = None
        self.tool_used = False
        self.conversation = conversation
        self.delivery_rate = DEFAULT_VISIBLE_SPANISH_CHARS_PER_MS
        self.noise_gate = ConversationNoiseGate() if conversation else None
        self.idle_since = monotonic() if conversation else None
        self.input_item = None
        options = {'streaming': True} if conversation else {}
        if windows:
            self.microphone_opening = CaptureWorker(
                lambda: Microphone(RATE, frame_ms=FRAME_MS, max_seconds=TURN_SECONDS, **options))
        else:
            self.microphone = Microphone(RATE, frame_ms=FRAME_MS, max_seconds=TURN_SECONDS, **options)
        self.gate = SpeechEnd(FRAME_MS, start_ms=80)
        self.capture_started = monotonic()
        self.authorized_context = ''
        self.generation += 1
        generation = self.generation
        try:
            options = {'reasoning': reasoning, 'model': model}
            if conversation:
                options['conversation'] = True
            if self.agenda is not None:
                options['agenda'] = True
            self.worker = VoiceWorker(token, history, lambda event, data: self.received.emit(generation, event, data),
                                      voice, **options)
        except RuntimeError as error:
            self.stop()
            raise ValueError('No se pudo iniciar la conexión de voz.') from error
        self.timer.start()

    def tick(self):
        try:
            microphone_level = speaker_level = None
            if self.microphone_opening is not None:
                self.microphone_opening.poll()
                if not self.microphone_opening.ready.is_set():
                    return
                opening, self.microphone_opening = self.microphone_opening, None
                self.microphone = opening
                self.capture_started = monotonic()
                if self.conversation:
                    self.idle_since = self.capture_started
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
                microphone_level = self.capture()
            if self.conversation:
                self.update_overlap_playback(microphone_level)
            if self.retiring_speaker is not None:
                if self.retiring_speaker.closed.is_set():
                    self.retiring_speaker = None
                    while self.queued_output:
                        self.play_audio(self.queued_output.popleft())
                elif monotonic() >= self.playback_release_at:
                    raise ValueError('Windows no liberó la salida de audio. Puedes volver a iniciar la voz.')
            if self.speaker is not None:
                level = self.speaker.advance()
                if not self.conversation or self.output_started:
                    speaker_level = level
                self.publish_played_caption()
            if microphone_level is not None or speaker_level is not None:
                self.level.emit(max(microphone_level or 0.0, speaker_level or 0.0))
            self.finish_played_response()
            if self.conversation:
                self.check_conversation_timeout()
        except (OSError, ValueError, RuntimeError) as error:
            self.fail(str(error))

    def finish_played_response(self):
        if (self.result is None or self.playback_paused or self.queued_output
                or (self.speaker is not None and self.speaker.buffers)):
            return
        if self.overlap_muted_until is not None:
            if self.speaker is not None:
                self.speaker.set_paused(False)
            self.overlap_muted_until = None
            self.overlap_check_after = 0.0
        result, self.result = self.result, None
        played_ms = self.played_caption_ms()
        if played_ms >= 500 and result.answer and not result.limited:
            observed = bounded_delivery_rate(len(result.answer) / played_ms)
            self.delivery_rate = bounded_delivery_rate(self.delivery_rate * .65 + observed * .35)
        self.generated_caption = self.displayed_caption = ''
        if self.conversation:
            self.output_started = False
            self.idle_since = monotonic()
            if self.agenda_proposal is not None:
                self.agenda_ready = (not result.limited and result.answer.rstrip().endswith('?')
                                     and 'confirm' in fold_text(result.answer)
                                     and fold_text(self.agenda_proposal.title) in fold_text(result.answer))
            if self.worker is not None:
                self.worker.commands.put(('played', (self.input_item, self.agenda_ready)))
        else:
            self.stop()
        self.completed.emit(result)

    def played_caption_ms(self):
        if self.speaker is None or not self.output_started:
            return 0
        return max(0, self.speaker.played_bytes - self.response_audio_start) / PLAYOUT_BYTES_PER_MS

    def publish_played_caption(self):
        if self.playback_paused or not self.output_started:
            return
        visible = visible_transcript_for(self.generated_caption, self.displayed_caption,
                                         self.played_caption_ms(), self.delivery_rate)
        if visible != self.displayed_caption:
            self.displayed_caption = visible
            self.caption.emit(visible)

    def check_conversation_timeout(self):
        activity = self.capture_paused_at
        if activity is None:
            activity = self.utterance_activity if self.utterance_activity is not None else self.idle_since
        if activity is not None and monotonic() - activity >= CONVERSATION_IDLE_SECONDS:
            generation = self.generation
            self.conversation_idle.emit()
            if self.busy and self.generation == generation:
                self.stop()

    def note_activity(self):
        now = monotonic()
        if self.idle_since is not None:
            self.idle_since = now
        if self.utterance_activity is not None:
            self.utterance_activity = now

    def capture(self):
        data = self.microphone.drain() if isinstance(self.microphone, CaptureWorker) else self.microphone.read_pcm()
        if self.conversation:
            if data and self.capture_paused_at is None:
                playing = self.output_started and not self.playback_paused and self.overlap_muted_until is None
                audio, level = self.noise_gate.feed(data, playing=playing)
                if audio:
                    self.queue_audio(audio)
                if level:
                    self.note_activity()
                return level
            return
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
            self.queue_audio(bytes(audio))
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

    def update_overlap_playback(self, microphone_level):
        if self.speaker is None or not self.output_started or self.playback_paused:
            return
        now = monotonic()
        if self.overlap_muted_until is not None:
            # Speech that carries on once the speakers are quiet deserves time
            # to finish. An isolated sound or short echo only pauses briefly.
            if microphone_level and now >= self.overlap_check_after:
                self.overlap_muted_until = now + OVERLAP_WAIT_SECONDS
            elif now >= self.overlap_muted_until:
                self.speaker.set_paused(False)
                self.overlap_muted_until = None
                self.overlap_check_after = now + OVERLAP_RETRY_SECONDS
        elif microphone_level and self.speaker.buffers and now >= self.overlap_check_after:
            self.speaker.set_paused(True)
            self.overlap_muted_until = now + OVERLAP_PROBE_SECONDS
            self.overlap_check_after = now + OVERLAP_ECHO_TAIL_SECONDS

    def finish_recording(self):
        if self.microphone is None or self.conversation:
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
            paused_for = monotonic() - self.capture_paused_at
            self.capture_started += paused_for
            self.capture_paused_at = None
            self.gate.quiet = 0
            if self.conversation:
                self.note_activity()
        if self.conversation:
            self.noise_gate = ConversationNoiseGate()

    def set_playback_paused(self, paused):
        if self.speaker is not None:
            self.speaker.set_paused(paused)
        self.overlap_muted_until = None
        self.playback_paused = paused
        if paused:
            self.level.emit(0)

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
            self.queue_audio(tail)
        if QGuiApplication.platformName() == 'windows':
            self.clipboard_stamp = clipboard_sequence()
        self.worker.commands.put(('commit', None))
        self.level.emit(0)
        self.transcribing.emit()

    def queue_audio(self, data):
        commands = self.worker.commands
        if commands.qsize() >= MAX_PENDING_AUDIO_PACKETS:
            raise ValueError('La conexión de voz dejó de aceptar audio. Puedes volver a iniciar la voz.')
        commands.put(('audio', data))

    def handle(self, generation, event, data):
        if not self.busy or generation != self.generation:
            return
        if event == 'error':
            self.fail(data)
        elif event in ('speech_started', 'turn_cancelled'):
            self.publish_played_caption()
            self.finish_played_response()
            if event == 'speech_started':
                if not self.agenda_ready:
                    self.agenda_proposal = None
                self.idle_since = None
                self.utterance_activity = monotonic()
                self.input_item, audio_item = data
                self.interrupt_output(audio_item, next_item=self.input_item)
                self.speech_started.emit()
            else:
                self.agenda_proposal, self.agenda_ready = None, False
                self.idle_since = monotonic()
                self.utterance_activity = self.input_item = None
                self.interrupt_output(data)
                self.turn_cancelled.emit()
        elif event == 'speech_ended':
            self.utterance_activity = None
            if QGuiApplication.platformName() == 'windows':
                self.clipboard_stamp = clipboard_sequence()
            self.transcribing.emit()
        elif event == 'question':
            if not confirms_agenda(data):
                self.agenda_proposal, self.agenda_ready = None, False
            self.spoken_questions.append(data)
            self.question.emit(data)
        elif event == 'turn_notice':
            self.turn_notice.emit(data)
        elif event == 'overlap_ignored':
            if self.overlap_muted_until is not None and self.speaker is not None:
                self.speaker.set_paused(False)
                self.overlap_muted_until = None
                self.overlap_check_after = monotonic() + OVERLAP_RETRY_SECONDS
        elif event == 'question_preview':
            self.question_preview.emit(data)
        elif event == 'caption':
            self.generated_caption += data
        elif event == 'caption_final':
            self.generated_caption = data
        elif event == 'tool':
            if not self.tool_used:
                self.tool_used = True
                self.request_tool(generation, data)
        elif event == 'tool_result':
            item, output, context = data if self.conversation else (None, *data)
            if self.conversation and item != self.input_item:
                return
            if context:
                self.authorized_context = context
            if self.conversation:
                self.worker.commands.put(('scoped_tool', (item, output, context)))
            else:
                self.worker.commands.put(('tool', (output, context)))
        elif event == 'result':
            self.result = data
        elif event == 'audio':
            try:
                if self.retiring_speaker is not None:
                    self.queued_output.append(data)
                else:
                    self.play_audio(data)
            except (OSError, ValueError) as error:
                self.fail(str(error))

    def interrupt_output(self, audio_item, *, next_item=None):
        self.cancel_web()
        played = None
        if self.speaker is not None and self.output_started:
            played = max(0, self.speaker.played_bytes - self.response_audio_start)
            self.speaker.close()
            if QGuiApplication.platformName() == 'windows':
                self.retiring_speaker = self.speaker
                self.playback_release_at = monotonic() + PLAYBACK_RELEASE_SECONDS
            self.speaker = None
        if audio_item and next_item is not None:
            heard = re.sub(r'\w+$', '', self.displayed_caption).strip()
            self.worker.commands.put(('interrupted', (next_item, played, heard)))
        elif audio_item and played is not None:
            self.worker.commands.put(('truncate', (audio_item, played)))
        self.output_started = False
        self.overlap_muted_until = None
        self.overlap_check_after = 0.0
        self.queued_output.clear()
        self.result = None
        self.playback_paused = self.capture_paused_at is not None
        self.generated_caption = self.displayed_caption = ''
        self.tool_used = False
        self.clipboard_stamp = None

    def play_audio(self, data):
        if self.speaker is None:
            if QGuiApplication.platformName() == 'windows':
                self.speaker = PlaybackWorker(RATE, duplex=True) if self.conversation else PlaybackWorker(RATE)
            else:
                self.speaker = PcmSpeaker(RATE)
            if self.playback_paused:
                self.speaker.set_paused(True)
        if not self.output_started:
            self.output_started = True
            self.response_audio_start = self.speaker.played_bytes
            self.speaking.emit()
        # The PCM clock advances on completed buffers, so cap their duration.
        for offset in range(0, len(data), PLAYOUT_BLOCK_BYTES):
            block = data[offset:offset + PLAYOUT_BLOCK_BYTES]
            self.speaker.write(block, audio_level(block))

    def request_tool(self, generation, request):
        item = self.input_item
        def result_for(response):
            return (item, *response) if item is not None else response

        if request[0] == WEB_TOOL:
            arguments, question = request[1:]
            if (not isinstance(arguments, dict) or arguments.keys() - {'nombres'} or not question or rejects_web(question)
                    or voice_source_requested(question)):
                self.handle(generation, 'tool_result', result_for((
                    self.tools.error('Esta petición no permite buscar en Internet.'), '')))
                return
            self.web_request = generation, item
            try:
                query = contextual_web_question(question, arguments.get('nombres'), self.spoken_questions)
                self.web.send(Provider.preset('openai', reasoning='high'), query, '', (), self.web_token,
                              web=True, voice_lookup=True)
            except ValueError as error:
                self.finish_web(str(error), failed=True)
            else:
                self.web_deadline.start()
            return
        if request[0] == AGENDA_TOOL and self.agenda is not None:
            arguments, question = request[1:]
            if self.conversation and self.agenda_ready and confirms_agenda(question):
                proposal, self.agenda_proposal, self.agenda_ready = self.agenda_proposal, None, False
                output = self.agenda.confirm(proposal)
            elif self.conversation:
                output, self.agenda_proposal = self.agenda.propose(arguments, question)
                self.agenda_ready = False
            else:
                output = self.agenda.run(arguments, question)
            self.handle(generation, 'tool_result', result_for((output, '')))
            return
        if (QGuiApplication.platformName() != 'windows'
                or request[0] not in (AssistantTools.clipboard, AssistantTools.selection)):
            self.handle(generation, 'tool_result', result_for(self.tools.run(*request, files=self.attached_files)))
            return
        if self.desktop_reader is not None and self.desktop_reader.is_alive():
            self.handle(generation, 'tool_result', result_for((self.tools.error('La consulta anterior a Windows sigue ocupada.'), '')))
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
                self.received.emit(generation, 'tool_result', result_for(result))

        self.desktop_reader = Thread(target=read, name='Contexto-voz-Ciceron', daemon=True)
        try:
            self.desktop_reader.start()
        except RuntimeError:
            self.handle(generation, 'tool_result', result_for((self.tools.error('No se pudo consultar la fuente en Windows.'), '')))

    def cancel_web(self):
        if self.web_request is not None:
            self.web_request = None
            self.web_deadline.stop()
            self.web.cancel()

    def finish_web(self, text, *, failed=False):
        if self.web_request is None:
            return
        generation, item = self.web_request
        self.cancel_web()
        output = self.tools.error(text) if failed else json.dumps({'resultado_web': text[:WEB_RESULT_CHARS]}, ensure_ascii=False)
        data = (item, output, '') if item is not None else (output, '')
        self.handle(generation, 'tool_result', data)

    def fail(self, message):
        self.stop()
        self.failed.emit(message)

    def stop(self):
        self.cancel_web()
        self.agenda_proposal, self.agenda_ready = None, False
        self.web_token = ''
        self.spoken_questions.clear()
        self.conversation = self.output_started = False
        self.idle_since = self.noise_gate = None
        self.utterance_activity = None
        self.input_item = None
        self.retiring_speaker = None
        self.queued_output.clear()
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
        self.overlap_muted_until = None
        self.overlap_check_after = 0.0
        self.generated_caption = self.displayed_caption = ''
        self.pending_silence.clear()
        if microphone is not None:
            microphone.finish(discard=True)
        if speaker is not None:
            speaker.close()
        self.level.emit(0)
