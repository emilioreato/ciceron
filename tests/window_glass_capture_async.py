"""Check that desktop pixels for Liquid Glass are read off the Qt thread."""
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from lens_capture import DockBackdropCapture, WindowBackdropCapture
from window_glass import GlassBackdrop


caller_thread = threading.get_ident()
capture_started = threading.Event()
release_capture = threading.Event()
capture_threads = []
captured_bounds = (10, 20, 4, 3)


class SlowCapture:
    def capture_region(self, bounds):
        capture_threads.append(threading.get_ident())
        capture_started.set()
        assert release_capture.wait(2), 'La solicitud de captura no se liberó.'
        return QImage(bounds[2], bounds[3], QImage.Format.Format_ARGB32)

    def close(self):
        pass


with patch('lens_capture.client_bounds', return_value=captured_bounds), \
        patch('lens_capture.BackdropCapture', SlowCapture):
    worker = WindowBackdropCapture()
    worker.submit(123)
    assert capture_started.wait(1), 'El worker no empezó a capturar.'
    assert worker.latest is None
    assert capture_threads == [worker.thread.ident] and capture_threads[0] != caller_thread
    release_capture.set()
    deadline = time.monotonic() + 1
    while worker.latest is None and time.monotonic() < deadline:
        time.sleep(.005)
    assert worker.latest is not None
    hwnd, bounds, frame = worker.latest
    assert hwnd == 123 and bounds == captured_bounds and not frame.isNull()
    worker.close()
    worker.thread.join(1)
    assert not worker.thread.is_alive()

# Repeated DXGI frames must retain their texture identity, even at high refresh.
source = np.zeros((8, 10, 4), dtype=np.uint8)
camera = Mock()
camera.grab.return_value = source
dock_capture = DockBackdropCapture.__new__(DockBackdropCapture)
dock_capture.backend, dock_capture.latest, dock_capture.numpy = 'dxgi', None, np
bounds = ((0, 0, 10, 8), None)
desktop = (0, 0, 10, 8)
frames, _ = dock_capture.capture_native(camera, desktop, 'test', bounds, None)
dock_capture.latest = frames
same_frames, _ = dock_capture.capture_native(camera, desktop, 'test', bounds, None)
assert same_frames[0][1] is frames[0][1]
source[0, 0, 2] = 255
new_frames, _ = dock_capture.capture_native(camera, desktop, 'test', bounds, None)
assert new_frames[0][1] is not frames[0][1]
assert new_frames[0][1].pixelColor(0, 0).red() == 255

app = QApplication([])
window = QWidget()
layer = GlassBackdrop(window, lambda _: None)
window.show()
with patch('window_glass.get_style', return_value=0x00080000), \
        patch('window_glass.apply_capture_affinity', return_value=True) as affinity, \
        patch('window_glass.WindowBackdropCapture', side_effect=RuntimeError('No hay hilos disponibles')) as start, \
        patch.object(layer, 'isValid', return_value=True):
    layer.start()
    start.assert_called_once()
    affinity.assert_any_call(window, live=False)
    assert layer.capture_hwnd is None and layer.capture_source is None
    assert layer.isHidden() and not layer.timer.isActive()
window.close()

print('Liquid Glass: captura de ventana fuera del hilo de interfaz verificada.')
