"""Mediciones sintéticas en Qt offscreen. Acepta una carpeta src para comparar revisiones."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from queue import SimpleQueue
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time, sleep
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QEventLoop, QTimer, Qt, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QWidget
from assistant_connection import Provider
from assistant_quick import QuickAssistant
from assistant_realtime import FRAME_BYTES
from assistant_settings import AssistantSettings


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('faults', wintypes.DWORD),
                ('peak', ctypes.c_size_t), ('working_set', ctypes.c_size_t),
                ('quotas', ctypes.c_size_t * 6)]


def working_set():
    counters = ProcessMemoryCounters()
    counters.size = ctypes.sizeof(counters)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(counters), counters.size):
        raise ctypes.WinError()
    return counters.working_set / 1048576


def measure():
    app = QApplication([])
    qInstallMessageHandler(lambda *_: None)
    owner = QWidget()
    owner.dark, owner.glass = True, False
    results = {}
    with TemporaryDirectory() as directory:
        panel = QuickAssistant(owner, Path(directory) / 'settings.json')
        panel.open_at_cursor()
        panel.hide()
        app.processEvents()
        before = working_set()
        opening = []
        for _ in range(100):
            start = perf_counter()
            panel.open_at_cursor()
            app.processEvents()
            opening.append(1000 * (perf_counter() - start))
            panel.hide()
            app.processEvents()
        results['abrir editor, mediana ms'] = median(opening)
        results['memoria tras 100 ciclos, delta MiB'] = working_set() - before
        # Apply the same visible workload in each revision.
        panel.open_at_cursor()
        panel.session.begin('Pregunta de prueba')
        start = perf_counter()
        for index in range(1500):
            panel.append_answer('abc ')
            if index % 20 == 0:
                app.processEvents()
        panel.answer_received(panel.live_reply)
        app.processEvents()
        results['1500 fragmentos y presentación final, ms'] = 1000 * (perf_counter() - start)
        panel.hide()
        provider = Provider.preset('openai')
        panel.apply_connections(AssistantSettings(text=provider, realtime=True), set())
        mic = Mock()
        mic.read_pcm.return_value = bytes.fromhex('0010') * (FRAME_BYTES * 6)
        mic.finish.return_value = b''
        speaker = Mock(played_bytes=FRAME_BYTES, buffers=(), advance=Mock(return_value=0.1))
        times = {key: [] for key in ('gesto a captura simulada', 'fin a subtítulo simulado',
                                      'fin a salida simulada', 'cancelar voz')}
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba'}), \
                patch('assistant_realtime.VoiceWorker', side_effect=lambda *_, **__: Mock(commands=SimpleQueue())), \
                patch('assistant_realtime.Microphone') as microphone, \
                patch('assistant_realtime.PcmSpeaker', return_value=speaker):
            def opened(*args, **kwargs):
                times['gesto a captura simulada'].append(1000 * (perf_counter() - start))
                return mic

            microphone.side_effect = opened
            for _ in range(15):
                start = perf_counter()
                panel.open_at_cursor(shortcut=True)
                rt = panel.realtime
                rt.tick()
                start = perf_counter()
                rt.finish_recording()
                rt.handle(rt.generation, 'question', 'Prueba')
                times['fin a subtítulo simulado'].append(1000 * (perf_counter() - start))
                rt.handle(rt.generation, 'audio', bytes(FRAME_BYTES))
                times['fin a salida simulada'].append(1000 * (perf_counter() - start))
                start = perf_counter()
                panel.stop()
                times['cancelar voz'].append(1000 * (perf_counter() - start))
                panel.question.clear()
                panel.hide()
                app.processEvents()
            # Observe scheduling while simulated PCM arrives in 20 ms frames.
            panel.open_at_cursor(shortcut=True)
            rt = panel.realtime
            rt.tick()
            rt.finish_recording()
            rt.handle(rt.generation, 'question', 'Prueba')
            loop = QEventLoop()
            timer = QTimer(interval=20, timerType=Qt.TimerType.PreciseTimer)
            arrivals = []

            def frame():
                arrivals.append(perf_counter())
                rt.handle(rt.generation, 'audio', bytes(FRAME_BYTES))
                speaker.played_bytes = len(arrivals) * FRAME_BYTES
                rt.handle(rt.generation, 'caption', 'voz ')
                rt.tick()
                if len(arrivals) == 100:
                    loop.quit()

            timer.timeout.connect(frame)
            timer.start()
            loop.exec()
            timer.stop()
            gaps = sorted(1000 * (b - a) for a, b in zip(arrivals, arrivals[1:]))
            results['intervalo de reproducción simulada a 50 Hz, p95 ms'] = gaps[94]
            panel.stop()
            panel.hide()
        for key, values in times.items():
            results[key + ', mediana ms'] = median(values)
        start, cpu = perf_counter(), process_time()
        for _ in range(200):
            app.processEvents()
            sleep(.01)
        results['CPU oculta, % de un núcleo'] = 100 * (process_time() - cpu) / (perf_counter() - start)
    for name, value in results.items():
        print(f'{name}: {value:.3f}')


if __name__ == '__main__':
    measure()
