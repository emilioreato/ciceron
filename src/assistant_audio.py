"""Bounded Windows microphone capture and asynchronous audio requests."""
import ctypes
from collections import deque
from ctypes import wintypes
from io import BytesIO
import json
import os
from struct import error as StructError, iter_unpack
from uuid import uuid4
import wave

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from assistant_connection import connection_error, network_request
from assistant_settings import KEY_PROVIDERS


RECORD_SECONDS = 20
TURN_PAUSE_MS = 1200
SAMPLE_RATE = 16_000
MAX_AUDIO = 12_000_000
MAX_TRANSCRIPT = 6000
MIC_BLOCK_BYTES = SAMPLE_RATE * 2 * 80 // 1000
MIC_BUFFER_COUNT = 8
WAVE_HEADER_DONE = 1


def audio_level(data):
    if not data:
        return 0.0
    squares = sum(sample * sample for (sample,) in iter_unpack('<h', data))
    return min(1.0, (squares / (len(data) // 2)) ** .5 / 2800)


class SpeechEnd:
    """Keep the start of the phrase and finish after a pause following speech."""

    def __init__(self, frame_ms=80, *, start_ms=160, pause_ms=TURN_PAUSE_MS):
        self.started = False
        self.loud = 0
        self.quiet = 0
        self.start_frames = (start_ms + frame_ms - 1) // frame_ms
        self.pause_frames = (pause_ms + frame_ms - 1) // frame_ms
        self.lead = deque(maxlen=max(1, 320 // frame_ms))

    def feed(self, frame, level):
        if self.started:
            self.quiet = self.quiet + 1 if level < .09 else 0
            return frame, self.quiet >= self.pause_frames
        self.lead.append(frame)
        self.loud = self.loud + 1 if level >= .13 else 0
        if self.loud < self.start_frames:
            return b'', False
        self.started = True
        initial = b''.join(self.lead)
        self.lead.clear()
        return initial, False


class WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('format', wintypes.WORD), ('channels', wintypes.WORD), ('rate', wintypes.DWORD),
                ('bytes_per_second', wintypes.DWORD), ('alignment', wintypes.WORD),
                ('bits', wintypes.WORD), ('extra', wintypes.WORD)]


class WaveHeader(ctypes.Structure):
    _fields_ = [('data', ctypes.c_void_p), ('length', wintypes.DWORD), ('recorded', wintypes.DWORD),
                ('user', ctypes.c_size_t), ('flags', wintypes.DWORD), ('loops', wintypes.DWORD),
                ('next', ctypes.c_void_p), ('reserved', ctypes.c_size_t)]


def pcm_wave(samples, rate):
    stream = BytesIO()
    with wave.open(stream, 'wb') as output:
        output.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        output.writeframes(samples)
    return stream.getvalue()


def usable_wav(data):
    try:
        with wave.open(BytesIO(data), 'rb') as audio:
            size = audio.getnframes() * audio.getnchannels() * audio.getsampwidth()
            return 0 < size <= len(data) and len(audio.readframes(audio.getnframes())) == size
    except (EOFError, ValueError, StructError, wave.Error):
        return False


class Microphone:
    def __init__(self, rate=SAMPLE_RATE, *, frame_ms=80):
        if os.name != 'nt':
            raise ValueError('La captura del micrófono requiere Windows.')
        self.api = ctypes.WinDLL('winmm')
        self.api.waveInOpen.argtypes = (ctypes.POINTER(ctypes.c_void_p), wintypes.UINT,
                                      ctypes.POINTER(WaveFormat), ctypes.c_size_t,
                                      ctypes.c_size_t, wintypes.DWORD)
        for name in ('waveInPrepareHeader', 'waveInAddBuffer', 'waveInUnprepareHeader'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p, ctypes.POINTER(WaveHeader), wintypes.UINT)
        for name in ('waveInStart', 'waveInReset', 'waveInClose'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p,)
        self.device = ctypes.c_void_p()
        self.rate = rate
        self.block_bytes = rate * 2 * frame_ms // 1000
        self.read_offset = 0
        self.samples = bytearray()
        self.buffers = []
        self.queued = deque()
        audio_format = WaveFormat(1, 1, rate, rate * 2, 2, 16, 0)
        if self.api.waveInOpen(ctypes.byref(self.device), 0xffffffff, ctypes.byref(audio_format), 0, 0, 0):
            raise ValueError('No se pudo abrir el micrófono predeterminado. Revisa el dispositivo y sus permisos.')
        try:
            for _ in range(MIC_BUFFER_COUNT * 80 // frame_ms):
                block = ctypes.create_string_buffer(self.block_bytes)
                header = WaveHeader(ctypes.cast(block, ctypes.c_void_p), len(block))
                if self.api.waveInPrepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header)):
                    raise ValueError('No se pudo preparar la captura del micrófono.')
                self.buffers.append((header, block))
                self.enqueue(header, block)
            if self.api.waveInStart(self.device):
                raise ValueError('No se pudo iniciar la captura del micrófono.')
        except (OSError, ValueError):
            self.finish(discard=True)
            raise

    def enqueue(self, header, block):
        if self.api.waveInAddBuffer(self.device, ctypes.byref(header), ctypes.sizeof(header)):
            raise ValueError('Se interrumpió la captura del micrófono.')
        self.queued.append((header, block))

    def collect(self, *, recording):
        latest = b''
        remaining = self.rate * 2 * RECORD_SECONDS - len(self.samples)
        # The driver owns queued blocks until WHDR_DONE. Keep their order
        # when collecting both full blocks and the final partial one.
        while self.queued and self.queued[0][0].flags & WAVE_HEADER_DONE:
            header, block = self.queued.popleft()
            size = min(header.recorded, len(block), remaining) & ~1
            if size:
                latest = block[:size]
                self.samples.extend(latest)
                remaining -= size
            if recording and remaining > 0:
                self.enqueue(header, block)
        return latest

    def level(self):
        samples = self.collect(recording=True)
        if not samples:
            return None
        peak = max(abs(int.from_bytes(samples[offset:offset + 2], 'little', signed=True))
                   for offset in range(0, len(samples), 10))
        return min(1.0, (peak / 32768) ** .5 * 1.25)

    def read_pcm(self):
        self.collect(recording=True)
        data = bytes(self.samples[self.read_offset:])
        self.read_offset = len(self.samples)
        return data

    def finish(self, *, discard=False, pcm=False):
        if not self.device:
            return b''
        self.api.waveInReset(self.device)
        if not discard:
            self.collect(recording=False)
        for header, _ in self.buffers:
            self.api.waveInUnprepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header))
        self.api.waveInClose(self.device)
        self.device = None
        self.buffers.clear()
        self.queued.clear()
        try:
            if self.samples and not discard:
                return bytes(self.samples[self.read_offset:]) if pcm else pcm_wave(self.samples, self.rate)
            return b''
        finally:
            self.samples.clear()


def audio_token(settings, route, changes=None):
    if route.service == 'custom':
        token = os.environ.get(route.token_env, '')
        if route.token_env and not token:
            raise ValueError('La variable de entorno de la clave de audio no está disponible.')
        return token
    token = settings.token(route.service, changes)
    if not token:
        raise ValueError(f'Añade la clave API de {KEY_PROVIDERS[route.service][0]} en Conexiones.')
    return token


def transcription_body(model, audio):
    boundary = 'ciceron-' + uuid4().hex
    # Grok requires multipart fields preceding the audio file.
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="dictado.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n')
    return head.encode() + audio + f'\r\n--{boundary}--\r\n'.encode(), f'multipart/form-data; boundary={boundary}'


class AudioConnection(QObject):
    transcript = Signal(str)
    audio = Signal(bytes)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.reply = None
        self.deadline = QTimer(self, interval=55_000, singleShot=True)
        self.deadline.timeout.connect(lambda: self.fail('El proveedor de voz tardó demasiado. Puedes reintentar.'))
        self.buffer = bytearray()

    def start(self, capability, route, token, content, *, allow_empty_transcript=False):
        url, model, voice = route.target(capability)
        request = network_request(url, token)
        if capability == 'dictate':
            data, content_type = transcription_body(model, content)
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, content_type)
        elif route.service == 'xai':
            data = json.dumps({'text': content, 'voice_id': voice, 'language': 'auto',
                               'output_format': {'codec': 'wav', 'sample_rate': 24000}}).encode()
        else:
            data = json.dumps({'model': model, 'input': content, 'voice': voice, 'response_format': 'wav'}).encode()
        self.cancel()
        self.capability = capability
        self.allow_empty_transcript = allow_empty_transcript
        reply = self.network.post(request, data)
        self.reply = reply
        reply.readyRead.connect(lambda: self.receive(reply))
        reply.finished.connect(lambda: self.finish(reply))
        self.deadline.start()

    def cancel(self):
        self.deadline.stop()
        self.buffer.clear()
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()
            reply.deleteLater()

    def fail(self, message):
        self.cancel()
        self.failed.emit(message)

    def receive(self, reply):
        if reply is not self.reply:
            return
        self.buffer.extend(bytes(reply.readAll()))
        limit = 512_000 if self.capability == 'dictate' else MAX_AUDIO
        if len(self.buffer) > limit:
            self.fail('La respuesta de voz supera el tamaño admitido.')

    def finish(self, reply):
        self.receive(reply)
        if reply is not self.reply:
            return
        self.deadline.stop()
        self.reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        reply.deleteLater()
        data = bytes(self.buffer)
        self.buffer.clear()
        if error != QNetworkReply.NetworkError.NoError or status != 200:
            self.failed.emit(connection_error(status, data))
            return
        if self.capability == 'dictate':
            try:
                text = json.loads(data)['text'].strip()
            except (ValueError, KeyError, TypeError, AttributeError):
                self.failed.emit('El proveedor devolvió una transcripción incompatible.')
                return
            if (not text and not self.allow_empty_transcript) or len(text) > MAX_TRANSCRIPT:
                self.failed.emit('No se recibió un dictado utilizable. Puedes reintentar o escribir.')
                return
            self.transcript.emit(text)
        elif usable_wav(data):
            self.audio.emit(data)
        else:
            self.failed.emit('El proveedor devolvió un WAV vacío, incompatible o incompleto.')
