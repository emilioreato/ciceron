"""Playback of streamed mono PCM using the default Windows output device."""
from collections import deque
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic
import ctypes
from ctypes import wintypes

from assistant_audio import CaptureWorker, WAVE_HEADER_DONE, WaveFormat, WaveHeader, audio_level


class PcmSpeaker:
    retiring = None

    def __init__(self, rate, channels=1, sample_width=2):
        if PcmSpeaker.retiring is not None:
            PcmSpeaker.retiring.close()
        self.api = ctypes.WinDLL('winmm')
        self.api.waveOutOpen.argtypes = (ctypes.POINTER(ctypes.c_void_p), wintypes.UINT,
                                       ctypes.POINTER(WaveFormat), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD)
        for name in ('waveOutPrepareHeader', 'waveOutWrite', 'waveOutUnprepareHeader'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p, ctypes.POINTER(WaveHeader), wintypes.UINT)
        for name in ('waveOutPause', 'waveOutRestart', 'waveOutReset', 'waveOutClose'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p,)
        device = ctypes.c_void_p()
        stride = channels * sample_width
        audio_format = WaveFormat(1, channels, rate, rate * stride, stride, sample_width * 8, 0)
        if self.api.waveOutOpen(ctypes.byref(device), 0xffffffff, ctypes.byref(audio_format), 0, 0, 0):
            raise ValueError('No se pudo abrir la salida de audio predeterminada.')
        self.device = device
        self.buffers = deque()
        self.played_bytes = 0

    def write(self, data, level):
        block = ctypes.create_string_buffer(data, len(data))
        header = WaveHeader(ctypes.cast(block, ctypes.c_void_p), len(block))
        if self.api.waveOutPrepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header)):
            raise ValueError('No se pudo preparar el audio de la respuesta.')
        self.buffers.append((header, block, level))
        if self.api.waveOutWrite(self.device, ctypes.byref(header), ctypes.sizeof(header)):
            raise ValueError('Se interrumpió la reproducción de audio.')

    def advance(self):
        while self.buffers and self.buffers[0][0].flags & WAVE_HEADER_DONE:
            header = self.buffers[0][0]
            if self.api.waveOutUnprepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header)):
                raise ValueError('Windows sigue usando el búfer de reproducción.')
            self.played_bytes += header.length
            self.buffers.popleft()
        return self.buffers[0][2] if self.buffers else 0.0

    def set_paused(self, paused):
        action = self.api.waveOutPause if paused else self.api.waveOutRestart
        if action(self.device):
            raise ValueError('Windows no pudo cambiar la pausa de la reproducción.')

    def close(self):
        PcmSpeaker.retiring = self
        if self.api.waveOutReset(self.device):
            raise ValueError('Windows no pudo detener la reproducción.')
        while self.buffers:
            header, _, _ = self.buffers[0]
            if self.api.waveOutUnprepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header)):
                raise ValueError('Windows sigue usando el búfer de reproducción.')
            self.buffers.popleft()
        if self.api.waveOutClose(self.device):
            raise ValueError('Windows no pudo cerrar la salida de audio.')
        PcmSpeaker.retiring = None


class PlaybackWorker:
    """Keep waveOut calls off the UI thread, including driver teardown."""
    output_owner = Lock()

    def __init__(self, rate, channels=1, sample_width=2, *, duplex=False):
        self.capture_owner = not duplex
        if self.capture_owner and not CaptureWorker.owner.acquire(blocking=False):
            raise ValueError('El dispositivo de audio sigue ocupado. Vuelve a probar.')
        if not self.output_owner.acquire(blocking=False):
            if self.capture_owner:
                CaptureWorker.owner.release()
            raise ValueError('La salida de audio sigue ocupada. Vuelve a probar.')
        self.queue = SimpleQueue()
        self.stopped = Event()
        self.closed = Event()
        self.paused = Event()
        self.played_bytes = self.queued_bytes = 0
        self.level = 0
        self.error = None
        self.progress = monotonic()
        try:
            Thread(target=self.run, args=(rate, channels, sample_width), name='Salida-Ciceron', daemon=True).start()
        except RuntimeError:
            self.release_output()
            raise

    def release_output(self):
        self.output_owner.release()
        if self.capture_owner:
            CaptureWorker.owner.release()

    def run(self, rate, channels, sample_width):
        try:
            speaker = PcmSpeaker(rate, channels, sample_width)
            try:
                paused = False
                while not self.stopped.is_set():
                    requested = self.paused.is_set()
                    if requested != paused:
                        speaker.set_paused(requested)
                        paused = requested
                    if paused:
                        self.stopped.wait(.012)
                        continue
                    try:
                        data, level = self.queue.get(timeout=.012)
                        speaker.write(data, audio_level(data) if level is None else level)
                    except Empty:
                        pass
                    self.level = speaker.advance()
                    if speaker.played_bytes != self.played_bytes:
                        self.progress = monotonic()
                        self.played_bytes = speaker.played_bytes
            finally:
                speaker.close()
        except (OSError, ValueError, RuntimeError) as error:
            self.error = error
        finally:
            self.release_output()
            self.closed.set()

    @property
    def buffers(self):
        return self.queued_bytes > self.played_bytes

    def write(self, data, level):
        if not self.buffers:
            self.progress = monotonic()
        self.queued_bytes += len(data)
        self.queue.put((data, level))

    def advance(self):
        if self.error is not None:
            raise self.error
        if self.paused.is_set():
            return 0.0
        if self.buffers and monotonic() - self.progress > 6:
            raise ValueError('La salida de audio no responde. Revisa el dispositivo de reproducción.')
        return self.level

    def set_paused(self, paused):
        self.progress = monotonic()
        (self.paused.set if paused else self.paused.clear)()

    def close(self):
        self.stopped.set()
