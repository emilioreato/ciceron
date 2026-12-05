"""Prueba la lente en una GPU real con una cuadrícula y cursor simulado."""
import sys,traceback
from math import hypot
from time import perf_counter
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from PySide6.QtCore import QPoint,QPointF,Qt,QTimer
from PySide6.QtGui import QColor,QImage,QLinearGradient,QPainter,QPen
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QWidget
from shiboken6 import isValid
from desktop_water import CAPTURE_PAD, TILE_SIZE, DesktopWaterTrail
from gpu_lens import DesktopBubble

app=QApplication([])


def check_water(center):
    water = DesktopWaterTrail()
    path = [center + QPoint(x, y) for x, y in ((-145, 52), (-115, 50), (-82, 38), (-41, 19), (0, 0))]
    try:
        with (patch('desktop_water.QCursor') as cursor,
              patch('desktop_water.perf_counter', return_value=100.0) as clock,
              patch('desktop_water.WaterCapture') as capture,
              patch.object(water, 'primary_button_down', return_value=False) as button):
            worker = capture.return_value
            worker.latest = {}
            cursor.pos.return_value = path[0]
            water.start()
            water.timer.stop()
            screen = app.primaryScreen()
            assert not water.canvases and not water.strokes and water.worker is None
            clock.return_value += .035
            cursor.pos.return_value = path[1]
            water.tick()
            canvas = water.canvases[screen]
            assert canvas.windowFlags() & Qt.WindowType.WindowTransparentForInput
            initial_geometry = canvas.geometry()
            assert screen.geometry().contains(initial_geometry) and initial_geometry != screen.geometry()
            texture = QImage(canvas.width(), canvas.height(), QImage.Format.Format_RGBA8888)
            texture.fill(QColor('#929292'))
            canvas.synthetic = texture

            def move(point, elapsed=.035):
                clock.return_value += elapsed
                cursor.pos.return_value = point
                water.tick()

            def color_at(image, point):
                local = point - canvas.pos()
                density = image.devicePixelRatio()
                return image.pixelColor(round(local.x() * density), round(local.y() * density))

            for point in path[2:]:
                move(point)
            assert len(water.strokes) >= 4
            assert len(water.pulses) == 1
            moving = canvas.grabFramebuffer()
            for start, end in zip(path, path[1:]):
                for step in range(11):
                    point = start + (end - start) * (step / 10)
                    assert color_at(moving, point).alpha() > 170
            assert color_at(moving, center + QPoint(-36, -37)).alpha() == 0

            old_point = path[2]
            count = len(water.strokes)
            move(center, 1.17)
            assert len(water.strokes) == count
            resting = canvas.grabFramebuffer()
            assert 100 < color_at(resting, old_point).alpha() < color_at(moving, old_point).alpha()

            # One move across several capture tiles to the same point the pointer actually reached.
            far = QPoint(screen.geometry().right() - 36, center.y())
            move(far, .028)
            assert canvas.geometry() == initial_geometry, 'El salto no debe mover la superficie de composición.'
            far_stroke = canvas.grabFramebuffer()
            for x in range(center.x(), far.x() + 1, 3):
                assert color_at(far_stroke, QPoint(x, center.y())).alpha() > 155, x
            assert color_at(far_stroke, old_point).alpha() > 90
            assert len(canvas.tiles) >= 3
            assert all(max(w, h) <= round((TILE_SIZE + 2 * CAPTURE_PAD) * canvas.devicePixelRatioF())
                       for _, _, w, h in worker.submit.call_args.args[0].values())
            canvas.synthetic = None
            pending = canvas.grabFramebuffer()
            for x in range(center.x(), far.x() + 1, 3):
                assert color_at(pending, QPoint(x, center.y())).alpha() >= 10, x
            canvas.synthetic = texture

            # A new stroke crossing older water changes the refraction.
            assert water.pulses[-1].strength > .7
            grid = QImage(canvas.width(), canvas.height(), QImage.Format.Format_RGBA8888)
            grid.fill(QColor('#929292'))
            with QPainter(grid) as painter:
                for left in range(0, grid.width(), 10):
                    painter.fillRect(left, 0, 4, grid.height(), QColor('#5d5d5d'))
            canvas.synthetic = grid
            move(far, .19)
            ripples = canvas.grabFramebuffer()
            spill_x = (center.x() + far.x()) // 2
            assert any(color_at(far_stroke, QPoint(spill_x, center.y() + offset)).alpha() < 35
                       and color_at(ripples, QPoint(spill_x, center.y() + offset)).alpha() > 120
                       for offset in range(22, 43)), 'El agua depositada debe ensancharse con el cursor quieto.'
            canvas.waves = []
            still = canvas.grabFramebuffer()
            old_water = [a + (b - a) * (step / 12) for a, b in zip(path, path[1:]) for step in range(13)]
            assert any(abs(color_at(ripples, p).red() - color_at(still, p).red()) > 3
                       for p in old_water), 'La onda tiene que modificar el agua depositada.'

            move(center, .02)
            button.return_value = True
            move(center, .025)
            click = water.held_click
            assert click is not None and not any(pulse.from_click for pulse in water.pulses)
            move(center, .35)
            assert not any(pulse.from_click for pulse in water.pulses)
            move(center, .60)
            assert canvas.waves[-1][2] == 5.0 and water.click_charge(click, clock.return_value) == 1.0
            button.return_value = False
            move(center, .025)
            charged = water.pulses[-1]
            assert charged.charge == 1.0 and charged.strength > click.strength * 1.6
            assert canvas.wave_widths[-1] > 29

            move(center, water.CLICK_WAVE_INTERVAL + .01)
            button.return_value = True
            move(center, .025)
            assert water.held_click is not None and water.pulses[-1] == charged
            button.return_value = False
            move(center, .08)
            tap = water.pulses[-1]
            assert tap.started == clock.return_value and tap.charge == 0.0 and tap.strength < charged.strength

            # White lettering on dark glass keeps contrast, while the shoulder splits light.
            letters = QImage(canvas.width(), canvas.height(), QImage.Format.Format_RGBA8888)
            letters.fill(QColor('#181818'))
            y = center.y() - canvas.y()
            x = center.x() - canvas.x()
            with QPainter(letters) as painter:
                for row in range(-36, 36, 12):
                    painter.fillRect(x - 12, y + row, 145, 6, QColor('#eeeeee'))
            canvas.synthetic = letters
            optical = canvas.grabFramebuffer()
            assert color_at(optical, center + QPoint(45, 2)).green() - color_at(
                optical, center + QPoint(45, 9)).green() > 100
            fringes = [color_at(optical, center + QPoint(45, y)) for y in range(-30, 31)]
            assert any(pixel.alpha() > 110 and abs(pixel.red() - pixel.blue()) > 25 for pixel in fringes)

            move(center, water.LIFETIME + .1)
            assert not water.strokes and not canvas.tiles
            assert color_at(canvas.grabFramebuffer(), old_point).alpha() == 0
            assert water.worker is None
            worker.close.assert_called_once()

            # Parallel strokes with touching rims should make a connected surface.
            now = clock.return_value
            x, y = center.x(), center.y()
            older = ((x - 55, y, 20.0, now - .88), (x + 55, y, 20.0, now - .88))
            fresh = ((x - 55, y + 46, 20.0, now), (x + 55, y + 46, 20.0, now))
            contact = center + QPoint(0, 25)
            canvas.synthetic = texture
            water.strokes.append(older)
            canvas.tiles = water.visible_tiles(screen.geometry(), now)
            before = color_at(canvas.grabFramebuffer(), contact).alpha()
            water.strokes.append(fresh)
            canvas.tiles = water.visible_tiles(screen.geometry(), now)
            joined = color_at(canvas.grabFramebuffer(), contact).alpha()
            assert before < 125 and joined > 171, (before, joined)

            third = ((x - 42, y + 16, 17.0, now - .55), (x + 25, y + 35, 21.0, now - .55))
            water.strokes.append(third)
            canvas.tiles = water.visible_tiles(screen.geometry(), now)
            forward = canvas.grabFramebuffer()
            water.strokes.reverse()
            canvas.tiles = water.visible_tiles(screen.geometry(), now)
            reverse = canvas.grabFramebuffer()
            for dy in range(14, 32, 2):
                point = center + QPoint(0, dy)
                a, b = color_at(forward, point), color_at(reverse, point)
                assert a.alpha() > 170 and max(abs(a.getRgb()[i] - b.getRgb()[i]) for i in range(4)) <= 1

            # The transition to desktop pixels must interpolate premultiplied color.
            cell = ((contact.x() - canvas.x()) // TILE_SIZE, (contact.y() - canvas.y()) // TILE_SIZE)
            bounds = canvas.native_tiles([cell])[cell]
            background = bounds, bytes((25, 25, 25, 255)) * (bounds[2] * bounds[3])
            canvas.synthetic = None
            canvas.frames.clear()
            preview = color_at(canvas.grabFramebuffer(), contact)
            canvas.frames[cell] = background
            canvas.tile_arrival[cell] = now - .0275
            halfway = color_at(canvas.grabFramebuffer(), contact)
            canvas.tile_arrival[cell] = now - 1
            ready = color_at(canvas.grabFramebuffer(), contact)
            premultiplied_red = [value.redF() * value.alphaF() for value in (preview, halfway, ready)]
            assert abs(premultiplied_red[1] - (premultiplied_red[0] + premultiplied_red[2]) / 2) < .012

            # An incomplete worker update cannot remove a usable capture for the same region.
            move(center, .04)
            assert canvas.frames[cell] is background
            water.strokes.clear()
            app.setProperty('captureMode', True)
            water.update_capture_mode()
            assert water.worker is None and capture.call_count == worker.close.call_count == 2
    finally:
        app.setProperty('captureMode', False)
        water.close()
    assert not water.timer.isActive() and not water.canvases


def check_native_water(center):
    desktop = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
    desktop.setGeometry(center.x() - 260, center.y() - 160, 520, 320)
    desktop.setStyleSheet('background-color: rgb(74, 106, 141)')
    desktop.show()
    desktop.raise_()
    QTest.qWait(45)
    water = DesktopWaterTrail()
    try:
        with patch('desktop_water.QCursor') as cursor:
            cursor.pos.return_value = center - QPoint(65, 0)
            water.start()
            cursor.pos.return_value = center + QPoint(45, 0)
            screen = app.primaryScreen()
            deadline = perf_counter() + 2
            while screen not in water.canvases and perf_counter() < deadline:
                QTest.qWait(16)
            assert screen in water.canvases, 'El primer movimiento debe crear la superficie de la estela.'
            canvas = water.canvases[screen]
            while not canvas.frames and perf_counter() < deadline:
                QTest.qWait(16)
            assert canvas.frames, 'Windows no entregó un fondo para la estela.'
            point = (center - canvas.pos()) * canvas.devicePixelRatioF()
            deadline = perf_counter() + 1
            while True:
                pixel = canvas.grabFramebuffer().pixelColor(point)
                if pixel.alpha() > 140 and pixel.blue() > pixel.red() + 25:
                    break
                assert perf_counter() < deadline, pixel
                QTest.qWait(24)
            desktop.setStyleSheet('background-color: rgb(174, 106, 58)')
            deadline = perf_counter() + 1
            while perf_counter() < deadline:
                QTest.qWait(24)
                pixel = canvas.grabFramebuffer().pixelColor(point)
                if pixel.red() > pixel.blue() + 25:
                    break
            assert pixel.red() > pixel.blue() + 25, 'El fondo refractado debe actualizarse bajo el agua quieta.'
            worker = water.worker
            with patch.object(canvas, 'makeCurrent', side_effect=AssertionError('El apagado activó OpenGL.')):
                water.close()
            assert not canvas.isVisible() and not water.canvases and not water.timer.isActive()
            QTest.qWait(20)
            assert not isValid(canvas)
            worker.thread.join(timeout=1)
            assert worker.closed.is_set() and not worker.thread.is_alive()
    finally:
        water.close()
        desktop.close()


def run():
    bubble=None
    try:
        screen=app.primaryScreen(); center=screen.availableGeometry().center()
        with patch('gpu_lens.QCursor') as cursor:
            cursor.pos.return_value=center
            bubble=DesktopBubble();bubble.start();app.processEvents()
            assert bubble.isValid() and not bubble.gl_error
            assert bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
            with patch('gpu_lens.display_period', return_value=1 / 120):
                app.setProperty('ciceronLowPower', True)
                try:
                    bubble.tick()
                    assert bubble.timer.interval() == 33
                finally:
                    app.setProperty('ciceronLowPower', False)
                bubble.tick()
                assert bubble.timer.interval() == 8
            cursor.pos.return_value=center+QPoint(24,16);bubble.follow_cursor()
            assert abs(bubble.geometry().center().x()-center.x()-24)<=1
            assert abs(bubble.geometry().center().y()-center.y()-16)<=1
            image=QImage(400,400,QImage.Format.Format_RGBA8888);image.fill(QColor('white'))
            p=QPainter(image);p.fillRect(0,0,200,400,QColor('black'));p.setPen(QPen(QColor('#888888'),3))
            for n in range(20,400,40):p.drawLine(n,0,n,399);p.drawLine(0,n,399,n)
            p.end(); bubble.timer.stop()
            bubble.motion = QPointF()
            bubble.frame=image;bubble.frame_dirty=True;bubble.update();app.processEvents()
            result=bubble.grabFramebuffer();assert not result.isNull()
            w,h=result.width(),result.height()
            assert result.pixelColor(0,0).alpha()<10
            assert result.pixelColor(w//2,h//2).alpha()>245
            assert result.pixelColor(w//4,h//2).lightness()<100
            assert result.pixelColor(3*w//4,h//2).lightness()>150
            # Neutral source must stay neutral: no accidental RGB corruption.
            for x,y in [(w//4,h//2),(3*w//4,h//2),(w//2,h//4)]:
                c=result.pixelColor(x,y);assert max(c.red(),c.green(),c.blue())-min(c.red(),c.green(),c.blue())<=2
            # A vertical line away from the center should bend near the rim.
            lines=QImage(400,400,QImage.Format.Format_RGBA8888);lines.fill(QColor('white'))
            painter=QPainter(lines);painter.setPen(QPen(QColor('black'),5));painter.drawLine(280,0,280,399);painter.end()
            bubble.frame=lines;bubble.frame_dirty=True;bubble.update();app.processEvents()
            bent=bubble.grabFramebuffer();size=bent.width()
            def line_x(y):
                interior = (x for x in range(int(size*.68), int(size*.82))
                            if bent.pixelColor(x, y).alpha() > 240)
                return min(interior, key=lambda x: bent.pixelColor(x, y).green())
            assert line_x(size//8) > line_x(size//2), 'El borde no curva la línea hacia el contorno.'
            fringe = [abs(color.red() - color.blue()) for y in range(size) for x in range(size)
                      if (color := bent.pixelColor(x, y)).alpha() > 245]
            assert 40 <= max(fringe) <= 94, f'Separación de canales fuera del rango esperado: {max(fringe)}.'
            y = size // 2
            assert all(abs(bent.pixelColor(x, y).red() - bent.pixelColor(x, y).blue()) <= 2
                       for x in range(size // 7, size * 6 // 7)), 'El color invade el centro.'
            # Slide the background under stationary glass at native resolution.
            # Its first few pixels disappear, then a compressed dark strip emerges.
            lip = round(size * 0.9875)
            def visible_strip(penetration):
                strip = QImage(size, size, QImage.Format.Format_RGBA8888)
                strip.fill(QColor('white'))
                painter = QPainter(strip)
                painter.fillRect(lip - penetration, 0, size, size, QColor('black'))
                painter.end()
                bubble.frame, bubble.frame_dirty = strip, True
                frame = bubble.grabFramebuffer()
                return sum(frame.pixelColor(x, size // 2).green() < 100
                           for x in range(size // 2, lip)
                           if frame.pixelColor(x, size // 2).alpha() > 245)
            assert visible_strip(round(size * .025)) == 0
            penetration = round(size * .18)
            assert 0 < visible_strip(penetration) < penetration
            assert visible_strip(size // 3) > penetration
            # At the diagonal lip the black band touches glass over a white
            # background pixel. The white cap is still visible at the apex.
            band = QImage(size, size, QImage.Format.Format_RGBA8888)
            band.fill(QColor('white'))
            painter = QPainter(band)
            painter.fillRect(0, round(size * .215), size, size, QColor('black'))
            painter.end()
            bubble.frame, bubble.frame_dirty = band, True
            contact = bubble.grabFramebuffer()
            tip = round(size * .16)
            for x in (tip, size - 1 - tip):
                pixel = contact.pixelColor(x, tip)
                assert pixel.alpha() > 230 and pixel.green() < 70
            assert contact.pixelColor(size // 2, round(size * .03)).green() > 190
            bubble.frame, bubble.frame_dirty = lines, True
            bubble.motion = QPointF(0.8, -0.45)
            rippled = bubble.grabFramebuffer()
            assert rippled.pixelColor(size//2, size//2) == bent.pixelColor(size//2, size//2)
            changes = sum(
                rippled.pixelColor(x, y) != bent.pixelColor(x, y)
                for y in range(0, size, 3) for x in range(0, size, 3)
            )
            assert changes > 50, 'El movimiento no modifica suficientemente el borde.'
            flat = QImage(size, size, QImage.Format.Format_RGBA8888)
            flat.fill(QColor('#c8c8c8'))
            bubble.frame, bubble.frame_dirty = flat, True
            for motion in (QPointF(), QPointF(.8, -.45)):
                bubble.motion = motion
                neutral = bubble.grabFramebuffer()
                assert all(max(pixel.red(), pixel.green(), pixel.blue()) -
                           min(pixel.red(), pixel.green(), pixel.blue()) <= 1
                           for y in range(size) for x in range(size)
                           if (pixel := neutral.pixelColor(x, y)).alpha() > 245), 'Hay tinte sobre un fondo neutro.'
            gradient = QImage(160, 160, QImage.Format.Format_RGBA8888)
            paint = QPainter(gradient)
            light = QLinearGradient(0, 0, 159, 0)
            light.setColorAt(0, QColor('black'))
            light.setColorAt(1, QColor('white'))
            paint.fillRect(gradient.rect(), light)
            paint.end()
            bubble.frame, bubble.frame_dirty = gradient, True
            # Compare both frames at the same phase of the decorative ripple.
            with patch('gpu_lens.time.monotonic', return_value=bubble.started):
                bubble.motion = QPointF()
                resting = bubble.grabFramebuffer()
                bubble.motion = QPointF(1, 0)
                entering = bubble.grabFramebuffer()
            w, y = entering.width(), entering.height() // 2
            assert any(resting.pixelColor(x, y).green() - entering.pixelColor(x, y).green() > 6
                       for x in range(int(w*.93), int(w*.985))
                       if entering.pixelColor(x, y).alpha() > 235
                       and resting.pixelColor(x, y).alpha() > 235), 'El labio no retrasa el detalle entrante.'
            # A large cursor step can outrun DXGI; the glass must keep its last frame.
            origin = bubble.pos() - QPoint(24, 24)
            scale = bubble.devicePixelRatioF()
            pixels = round((bubble.width() + 48) * scale)
            tile = np.full((pixels, pixels, 4), (80, 110, 140, 255), dtype=np.uint8)
            bubble.frame = None
            bubble.native_frame = ((origin.x(), origin.y(), scale), pixels, tile, perf_counter())
            bubble.frame_dirty = True
            bubble.motion = QPointF()
            before_jump = bubble.grabFramebuffer()
            bubble.move(bubble.pos() + QPoint(bubble.width() * 2, 0))
            assert not bubble.tile_covers_window(bubble.native_frame)
            after_jump = bubble.grabFramebuffer()
            center_x, center_y = after_jump.width() // 2, after_jump.height() // 2
            assert after_jump.pixelColor(center_x, center_y) == before_jump.pixelColor(center_x, center_y)
            assert after_jump.pixelColor(center_x, center_y).alpha() == 255
        with patch('gpu_lens.QCursor') as cursor:
            cursor.pos.return_value = center
            bubble.timer.timeout.emit()
        worker = bubble.worker
        app.setProperty('captureMode', True)
        bubble.update_capture_mode()
        assert not bubble.timer.isActive() and bubble.worker is None and worker.closed.is_set()
        app.setProperty('captureMode', False)
        with patch('gpu_lens.QCursor') as cursor:
            cursor.pos.return_value = center
            bubble.update_capture_mode()
            assert bubble.worker is None
            bubble.timer.timeout.emit()
        assert bubble.timer.isActive()
        resumed_worker = bubble.worker
        bubble.close()
        assert not bubble.timer.isActive() and resumed_worker.closed.is_set()
        check_water(center)
        check_native_water(center)
        print('GPU: renderizado, bordes, gris neutro, seguimiento y cierre: correctos.')
        print('Estela de agua: continuidad entre regiones, refracción, ondas, captura nativa y limpieza verificadas.')
        app.quit()
    except Exception:
        traceback.print_exc()
        if bubble is not None: bubble.close()
        app.exit(1)
QTimer.singleShot(0,run)
sys.exit(app.exec())
