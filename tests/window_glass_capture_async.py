"""Check that desktop pixels for Liquid Glass are read off the Qt thread."""
import sys
import os
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from OpenGL.error import GLError
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QIcon, QImage
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from lens_capture import DockBackdropCapture, WindowBackdropCapture
from edge_dock import EdgeDock
from miniapp_ui import MiniappDialog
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

follow_frames = []
two_follow_frames = threading.Event()


def follow_bounds(_hwnd):
    return (captured_bounds[0] + len(follow_frames), *captured_bounds[1:])


def follow_frame(bounds, *, reserve, divisor):
    assert reserve and divisor == WindowBackdropCapture.MOTION_DIVISOR
    follow_frames.append(bounds)
    if len(follow_frames) == 2:
        two_follow_frames.set()
    return QImage(bounds[2], bounds[3], QImage.Format.Format_RGB32)


source = Mock()
source.capture_reduced.side_effect = follow_frame
with (patch('lens_capture.client_bounds', side_effect=follow_bounds),
      patch('lens_capture.virtual_desktop_bounds', return_value=(8, 18, 30, 20)),
      patch('lens_capture.BackdropCapture', return_value=source)):
    follower = WindowBackdropCapture(reduced=True, frame_filter=lambda image: image.convertToFormat(
        QImage.Format.Format_Grayscale8))
    follower.submit(123, interval=.016, padding=3)
    assert two_follow_frames.wait(1)
    follower.close()
    follower.thread.join(1)
    assert not follower.thread.is_alive()
    assert follow_frames[:2] == [(8, 18, 9, 8), (8, 18, 10, 8)]
    assert follower.latest[2].format() == QImage.Format.Format_Grayscale8

opening_frames = []
for color in ('white', 'black', 'black'):
    sample = QImage(4, 3, QImage.Format.Format_RGB32)
    sample.fill(QColor(color))
    opening_frames.append(sample)
opening_capture = Mock()
opening_capture.capture_region.side_effect = opening_frames
compose_threads = []

def compose():
    compose_threads.append(threading.get_ident())
    return 0

with patch('lens_capture.client_bounds', return_value=None), \
        patch('lens_capture.BackdropCapture', return_value=opening_capture), \
        patch('lens_capture.dwm_flush', side_effect=compose):
    worker = WindowBackdropCapture()
    token = object()
    worker.submit(123, opening=token, deadline=time.monotonic() + 1, staged_bounds=captured_bounds)
    deadline = time.monotonic() + 1
    while worker.opening_latest is None and time.monotonic() < deadline:
        time.sleep(.005)
    assert worker.opening_latest is not None and worker.opening_latest[0] is token
    assert worker.opening_latest[1][2] is opening_frames[-1] and worker.latest is None
    assert compose_threads == [worker.thread.ident] * 2
    worker.close()
    worker.thread.join(1)
    assert not worker.thread.is_alive()

# The first live read can match the confirmed opening without needing another upload.
confirmed = QImage(4, 3, QImage.Format.Format_RGBA8888)
confirmed.fill(QColor('black'))
changed = QImage(confirmed.size(), confirmed.format())
changed.fill(QColor('blue'))
source = Mock()
source.capture_region.side_effect = [confirmed.copy(), confirmed, confirmed.copy(), changed]
with (patch('lens_capture.client_bounds', return_value=captured_bounds),
      patch('lens_capture.BackdropCapture', return_value=source), patch('lens_capture.dwm_flush', return_value=0)):
    worker = WindowBackdropCapture(reuse_identical=True)
    try:
        token = object()
        worker.submit(123, opening=token, deadline=time.monotonic() + 1)
        deadline = time.monotonic() + 1
        while worker.opening_latest is None and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.opening_latest == (token, (123, captured_bounds, confirmed))
        worker.submit(123)
        deadline = time.monotonic() + 1
        while worker.latest is None and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.latest[2] is confirmed
        worker.submit(123)
        deadline = time.monotonic() + 1
        while worker.latest[2] is confirmed and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.latest[2] is changed
    finally:
        worker.close()
        worker.thread.join(1)

with patch('lens_capture.BackdropCapture', side_effect=OSError('Captura no disponible')):
    for worker in (WindowBackdropCapture(), DockBackdropCapture()):
        worker.thread.join(1)
        assert not worker.thread.is_alive() and worker.error == 'Captura no disponible'

# A slow read should still publish and leave the compositor a break before retrying.
times = []
second_read = threading.Event()


def slow_read(bounds):
    start = time.monotonic()
    time.sleep(.065)
    times.append((start, time.monotonic()))
    if len(times) == 2:
        second_read.set()
    return confirmed.copy()


with (patch('lens_capture.client_bounds', return_value=captured_bounds),
      patch('lens_capture.BackdropCapture', return_value=Mock(capture_region=slow_read))):
    worker = WindowBackdropCapture(reuse_identical=True)
    try:
        worker.submit(123, interval=.040)
        assert second_read.wait(2)
        assert worker.latest is not None and worker.latest[:2] == (123, captured_bounds)
        assert times[1][0] - times[0][1] >= .035, times
    finally:
        worker.close()
        worker.thread.join(1)

first_capture = Mock()
with patch('lens_capture.BackdropCapture', side_effect=[first_capture, OSError('Falla parcial')]):
    worker = DockBackdropCapture()
    worker.thread.join(1)
    assert worker.error == 'Falla parcial' and worker.closed.is_set()
    first_capture.close.assert_called_once()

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
# With the rail parked, shared DXGI capture reads just the bubble's region.
camera.grab.return_value = source[1:4, 2:5]
lens = ((2, 1, 1.0), 3, .016, (('test', (2, 1, 5, 4), (0, 0, 3, 3)),), (2, 1))
empty, lens_frame = dock_capture.capture_native(camera, desktop, 'test', (None, None), lens)
assert empty == ((None, None), (None, None)) and lens_frame[2].shape == (3, 3, 4)
assert camera.grab.call_args.kwargs['region'] == (2, 1, 5, 4)

# A bubble may be the only client of the native reader once the dock folds.
# Opening the bar again can reuse that camera on the same monitor.
def grab_region(*, region, **_):
    x, y, right, bottom = region
    return np.zeros((bottom - y, right - x, 4), dtype=np.uint8)


camera.grab.side_effect = grab_region
fake_com = Mock(COMError=OSError)
with (patch.dict(sys.modules, {'dxcam': SimpleNamespace(__factory=object())}),
      patch('lens_capture.cursor_near_glass', return_value=False) as pointer_near,
      patch('lens_capture.comtypes', fake_com),
      patch.object(DockBackdropCapture, 'create_camera',
                   return_value=(camera, desktop, 'test')) as create_camera):
    worker = DockBackdropCapture()
    try:
        reader = worker.lens_reader()
        reader.submit(lens)
        deadline = time.monotonic() + 1
        while reader.latest is None and time.monotonic() < deadline:
            time.sleep(.005)
        assert reader.latest is not None and reader.backend == 'dxgi'
        worker.submit(bounds)
        deadline = time.monotonic() + 1
        while (worker.latest is None or worker.latest[0][0] != bounds[0]) and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.latest is not None and worker.latest[0][0] == bounds[0]
        assert worker.backend == 'dxgi'
        pointer_near.return_value = True
        worker.submit(bounds)
        deadline = time.monotonic() + 1
        while worker.backend != 'gdi' and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.backend == 'gdi' and worker.latest[0][0] == bounds[0]
        pointer_near.return_value = False
        worker.submit(bounds)
        deadline = time.monotonic() + 1
        while worker.backend != 'dxgi' and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.backend == 'dxgi'
        assert camera.grab.call_args.kwargs['new_frame_only']
        create_camera.assert_called_once_with(name='test')
    finally:
        worker.close()
        worker.thread.join(2)

# Opening samples at identical coordinates must each read the current desktop.
with (patch('lens_capture.comtypes') as cold_com, patch('lens_capture.BackdropCapture') as source,
      patch('lens_capture.cursor_near_glass', return_value=True)):
    light = QImage(5, 4, QImage.Format.Format_RGB32)
    dark = QImage(light.size(), light.format())
    light.fill(QColor('white'))
    dark.fill(QColor('black'))
    source.return_value.capture_reduced.side_effect = [light, dark, light]
    worker = DockBackdropCapture()
    try:
        for image in (light, dark):
            marker = object()
            worker.submit(bounds, opening=marker)
            deadline = time.monotonic() + 2
            while ((worker.opening_latest is None or worker.opening_latest[0] is not marker) and
                   time.monotonic() < deadline):
                time.sleep(.005)
            assert worker.opening_latest == (marker, ((bounds[0], image), (None, None)))
        worker.submit(bounds)
        deadline = time.monotonic() + 1
        while worker.latest[0][1] is dark and time.monotonic() < deadline:
            time.sleep(.005)
        assert worker.latest[0][1] is light and worker.backend == 'gdi'
        cold_com.CoInitialize.assert_not_called()
    finally:
        worker.close()
        worker.thread.join(2)

app = QApplication([])
with TemporaryDirectory() as temporary:
    config = Path(temporary) / 'config.json'
    config.write_text('{"clarity": [], "ui_version": {}, "glass": "no"}', encoding='utf-8')
    with patch.dict(os.environ, {'CICERON_UI_CONFIG': str(config)}):
        miniapp = MiniappDialog()
        assert miniapp.appearance[0] == 'v2' and miniapp.transparency == 0
        config.write_text('{', encoding='utf-8')
        previous = miniapp.appearance
        miniapp.apply_preferences()
        assert miniapp.appearance == previous
        miniapp.close()
        miniapp.deleteLater()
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
with (
    patch('window_glass.get_style', return_value=0x00080000),
    patch('window_glass.apply_capture_affinity', return_value=True),
    patch('window_glass.client_bounds', return_value=captured_bounds),
    patch('window_glass.WindowBackdropCapture') as start,
    patch.object(layer, 'isValid', return_value=True),
):
    source = start.return_value
    source.error = source.latest = source.opening_latest = None
    presented = []
    layer.on_ready = lambda ready: presented.append((ready, window.windowOpacity()))
    layer.start(opening=True)
    assert window.windowOpacity() == 0 and not layer.ready
    layer.refresh()
    assert window.windowOpacity() == 0
    source.latest = (int(window.winId()), captured_bounds, light)
    source.opening_latest = object(), source.latest
    layer.refresh()
    assert window.windowOpacity() == 0 and not layer.ready
    token = source.submit.call_args.kwargs['opening']
    source.opening_latest = token, (int(window.winId()), captured_bounds, dark)
    layer.refresh()
    assert presented == [(True, 0)]
    assert layer.ready and layer.light is False and window.windowOpacity() == 1
    layer.stop()
    source.latest = None
    layer.start(opening=True)
    token = source.submit.call_args.kwargs['opening']
    source.opening_latest = token, (int(window.winId()), captured_bounds, light)
    layer.opening_timer.timeout.emit()
    assert layer.ready and layer.light is True and window.windowOpacity() == 1
    layer.stop()
    layer.start(opening=True)
    assert window.windowOpacity() == 0
    layer.stop()
    assert window.windowOpacity() == 1 and not layer.opening_timer.isActive()

    window.setProperty('voiceOverlay', True)
    source.submit.reset_mock()
    layer.start()
    for _ in range(3):
        layer.refresh()
    source.submit.assert_called_once_with(int(window.winId()), interval=.040)
    app.setProperty('ciceronLowPower', True)
    layer.refresh()
    layer.refresh()
    source.submit.assert_called_with(int(window.winId()), interval=.083)
    assert source.submit.call_count == 2
    app.setProperty('ciceronLowPower', False)
    layer.refresh()
    source.submit.assert_called_with(int(window.winId()), interval=.040)
    assert source.submit.call_count == 3
    layer.stop()
    assert not layer.capture_following
window.close()

# The first displayed frame must ignore both the old texture and its tone,
# even if the monitor and physical bounds have not changed.
dock = EdgeDock(QIcon(), lambda: None)
dock.motion_enabled = False
dock.show()
worker = Mock(error=None, latest=None, opening_latest=None, backend='dxgi', lens=None)
dock.backdrop = worker
opening_source = Mock(error=None, opening_latest=None)
dock.opening_source = opening_source
panel_area = (-330, 0, 320, 280)
with (
    patch.object(dock, 'can_capture_opening', return_value=True),
    patch.object(dock.layer, 'isValid', return_value=True),
    patch('edge_dock.apply_capture_affinity', return_value=True),
    patch('edge_dock.QCursor') as cursor,
    patch('edge_dock.client_bounds',
          side_effect=lambda hwnd: bounds[0] if hwnd == int(dock.winId()) else panel_area),
):
    cursor.pos.return_value = dock.mapToGlobal(QPoint(dock.width() - 2, dock.height() // 2))
    for previous, actual in ((light, dark), (dark, light)):
        dock.reset_to_handle()
        dock.hover_blocked = False
        dock.layer.set_frame(previous, bounds[0])
        worker.latest = ((bounds[0], previous), (None, None))
        worker.opening_latest = object(), worker.latest
        opening_source.opening_latest = object(), (int(dock.winId()), bounds[0], previous)
        opening_source.submit.reset_mock()
        dock.probe_hover()
        dock.capture()
        opening_source.submit.assert_not_called()
        dock.confirm_hover()
        dock.capture()
        assert dock.progress == dock.transition_to == 1
        assert dock.glass_opacity() == 0 and dock.layer.frame is None
        marker = opening_source.submit.call_args.kwargs['opening']
        opening_source.opening_latest = marker, (int(dock.winId()), bounds[0], actual)
        dock.capture()
        assert dock.progress == 1 and dock.using_glass and dock.layer.frame is actual
        assert dock.is_light() == (actual is light) and dock.layer.glass_mix == 1

    panel = dock.panel_shell()

    def prepare_panel(enabled):
        if enabled:
            token = opening_source.submit.call_args.kwargs['opening']
            assert dock.opening_glass.owner is panel and dock.opening_glass.token is token
            assert panel.windowOpacity() == 0
        return enabled

    with (
        patch.object(panel, 'prepare_layer', side_effect=prepare_panel),
        patch.object(panel, 'show_panel', wraps=panel.show_panel) as show,
    ):
        dock.toggle_panel('clock', QWidget)
        old = opening_source.submit.call_args.kwargs['opening']
        assert dock.panel is panel and panel.windowOpacity() == 0
        show.assert_not_called()
        dock.toggle_panel('browser', QWidget)
        marker = opening_source.submit.call_args.kwargs['opening']
        assert old is not marker and panel.key == 'browser'
        opening_source.opening_latest = old, (int(panel.winId()), panel_area, light)
        dock.capture()
        show.assert_not_called()
        assert panel.windowOpacity() == 0
        opening_source.opening_latest = marker, (int(panel.winId()), panel_area, dark)
        dock.capture()
        show.assert_called_once()
        assert panel.windowOpacity() == 1 and panel.dark and panel.layer.frame is dark
        assert panel.layer.glass_mix == 1
        panel.close()

    # Leaving before the sample arrives must not reopen the bar.
    dock.reset_to_handle()
    dock.hover_blocked = False
    dock.probe_hover()
    dock.motion_enabled = True
    dock.confirm_hover()
    old = opening_source.submit.call_args.kwargs['opening']
    with patch('edge_dock.time.monotonic', return_value=dock.transition_tick + .02):
        dock.update_dock()
    assert 0 < dock.progress < 1 and dock.glass_opacity() == 0 and dock.layer.frame is None
    cursor.pos.return_value = dock.mapToGlobal(QPoint(-20, -20))
    dock.motion_enabled = False
    with patch('edge_dock.time.monotonic', return_value=dock.leave_at + .01):
        dock.update_dock()
    opening_source.opening_latest = old, (int(dock.winId()), bounds[0], light)
    dock.capture()
    assert dock.progress == 0 and dock.opening_glass is None

    # A slow worker cannot block the UI or sneak its previous frame in after timeout.
    dock.theme_dark = True
    dock.layer.set_frame(light, bounds[0])
    with patch('edge_dock.time.monotonic', return_value=20.0) as clock:
        dock.reveal()
        assert dock.progress == dock.transition_to == 1 and dock.glass_opacity() == 0
        clock.return_value += dock.OPENING_CAPTURE_SECONDS + .01
        dock.capture()
        dock.capture()
        assert dock.progress == 1 and dock.layer.frame is None and not dock.is_light()
        assert dock.glass_opacity() == 0
        assert dock.handle.isVisible() and dock.handle_opacity() == 1
        marker = worker.submit.call_args.kwargs['opening']
        worker.latest = ((bounds[0], light), (None, None))
        worker.opening_latest = object(), worker.latest
        dock.capture()
        assert dock.layer.frame is None and dock.glass_opacity() == 0
        worker.opening_latest = marker, worker.latest
        dock.progress = .5
        dock.capture()
        assert dock.progress == .5 and dock.layer.frame is light and dock.is_light()
        assert dock.glass_opacity() > 0
        for progress in (.3, .6, 1):
            dock.progress = progress
            dock.layout_icons()
            assert dock.material_rect().left() == dock.material_rect().right() - dock.CAPSULE_WIDTH
            assert dock.mask().contains(QPoint(round(dock.material_rect().left()) + 2,
                                               round(dock.material_rect().center().y())))
        assert not dock.handle.isVisible()
dock.backdrop = None
dock.opening_source = None
dock.shutdown()

dock = EdgeDock(QIcon(), lambda: None)
dock.show()
shared = Mock(lens=object())
opening = Mock()
dock.backdrop, dock.opening_source = shared, opening
dock.schedule_idle_capture()
shared.submit.assert_called_with((None, None))
dock.release_idle_capture()
opening.close.assert_called_once()
shared.close.assert_not_called()
assert dock.backdrop is shared and dock.opening_source is None
assert not dock.capture_timer.isActive()
shared.lens = None
dock.schedule_idle_capture()
dock.release_idle_capture()
shared.close.assert_called_once()
assert dock.backdrop is None
dock.shutdown()

dock = EdgeDock(QIcon(), lambda: None)
dock.show()
dock.progress = 1.0
dock.using_glass = True
failed = Mock(error='Se desconectó el monitor')
dock.backdrop = failed
dock.capture()
failed.close.assert_called_once()
assert dock.backdrop is None and not dock.using_glass and dock.glass_timer.isActive()
with patch.object(dock.layer, 'render_glass', side_effect=GLError('Se perdió OpenGL')):
    dock.layer.paintGL()
    assert dock.layer.error
    app.processEvents()
    assert dock.layer.isHidden()
dock.shutdown()
assert not dock.glass_timer.isActive()

print('Liquid Glass: captura de ventana fuera del hilo de interfaz verificada.')
