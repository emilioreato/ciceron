"""Playback of streamed mono PCM using the default Windows output device."""
from collections import deque
import ctypes
from ctypes import wintypes

from assistant_audio import WAVE_HEADER_DONE, WaveFormat, WaveHeader


class PcmSpeaker:
    def __init__(self, rate):
        self.api = ctypes.WinDLL('winmm')
        self.api.waveOutOpen.argtypes = (ctypes.POINTER(ctypes.c_void_p), wintypes.UINT,
                                       ctypes.POINTER(WaveFormat), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD)
        for name in ('waveOutPrepareHeader', 'waveOutWrite', 'waveOutUnprepareHeader'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p, ctypes.POINTER(WaveHeader), wintypes.UINT)
        for name in ('waveOutReset', 'waveOutClose'):
            getattr(self.api, name).argtypes = (ctypes.c_void_p,)
        device = ctypes.c_void_p()
        audio_format = WaveFormat(1, 1, rate, rate * 2, 2, 16, 0)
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
            self.api.waveOutUnprepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header))
            self.played_bytes += header.length
            self.buffers.popleft()
        return self.buffers[0][2] if self.buffers else 0.0

    def close(self):
        self.api.waveOutReset(self.device)
        for header, _, _ in self.buffers:
            self.api.waveOutUnprepareHeader(self.device, ctypes.byref(header), ctypes.sizeof(header))
        self.api.waveOutClose(self.device)
        self.buffers.clear()
