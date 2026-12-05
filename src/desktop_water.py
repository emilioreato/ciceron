"""Render a continuous, refractive water stroke with sparse desktop capture."""
from array import array
from collections import defaultdict, deque
from ctypes import c_int, c_short
from math import ceil, floor, hypot, sin
from threading import Event, Thread
from time import perf_counter
from typing import NamedTuple

from OpenGL import GL
from OpenGL.GL import shaders
from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication

from animation_timing import display_period
from gpu_lens import VERTEX, draw_lens_quad, make_lens_texture
from windows_glass import BackdropCapture, apply_capture_affinity, bind, capture_mode, client_bounds, user


TILE_SIZE = 192
CAPTURE_PAD = 44
SURFACE_PAD = 9
WINDOW_INSET = 4
WAVE_COUNT = 6
get_key_state = bind(user, 'GetAsyncKeyState', c_short, c_int)
get_system_metrics = bind(user, 'GetSystemMetrics', c_int, c_int)
WATER_FRAGMENT = f'#version 120\n#define WAVE_COUNT {WAVE_COUNT}\n#define SURFACE_PAD {float(SURFACE_PAD)}\n' + '''
uniform sampler2D backdrop;
uniform sampler2D segments;
uniform vec4 draw_rect;
uniform vec4 capture_rect;
uniform int count;
uniform float segment_rows;
uniform float backdrop_ready;
uniform int wave_count;
uniform vec4 waves[WAVE_COUNT];
uniform float wave_widths[WAVE_COUNT];
varying vec2 uv;

void main() {
    vec2 position = draw_rect.xy + uv * draw_rect.zw;
    float nearest = 1.0e4;
    float opacity = 0.0;
    vec2 normal_sum = vec2(0.0);
    float direction_weight = 0.0;
    float weight_sum = 0.0;
    float radius_sum = 0.0;
    float life_sum = 0.0;
    // Small irregularities are fixed to the surface and match across capture tiles.
    float contour = 0.85 * sin(dot(position, vec2(0.076, 0.108)))
                  + 0.40 * sin(dot(position, vec2(0.152, -0.183)));
    for (int i = 0; i < count; ++i) {
        float row = (float(i) + 0.5) / segment_rows;
        vec4 a = texture2D(segments, vec2(0.25, row));
        vec4 b = texture2D(segments, vec2(0.75, row));
        vec2 axis = b.xy - a.xy;
        float along = clamp(dot(position - a.xy, axis) / max(dot(axis, axis), 0.001), 0.0, 1.0);
        vec4 spine = mix(a, b, along);
        if (spine.w <= 0.002) continue;
        vec2 delta = position - spine.xy;
        float squared = dot(delta, delta);
        if (squared >= (spine.z + SURFACE_PAD) * (spine.z + SURFACE_PAD)) continue;
        float length_to_spine = sqrt(squared);
        float distance = length_to_spine - spine.z;
        float edge = distance + contour + 4.0 * (1.0 - smoothstep(0.03, 0.5, spine.w));
        vec2 direction = delta / max(length_to_spine, 0.75);
        opacity = max(opacity, spine.w * (1.0 - smoothstep(-1.50, 1.15, edge)));
        nearest = min(nearest, edge);
        // Sum the influence of all nearby strokes, independent of their drawing order.
        float weight = exp2(-0.21 * edge) * (1.0 - smoothstep(2.0, SURFACE_PAD, distance))
                       * smoothstep(0.02, 0.62, spine.w);
        normal_sum += weight * direction;
        direction_weight += weight * length(direction);
        weight_sum += weight;
        radius_sum += weight * spine.z;
        life_sum += weight * spine.w;
    }
    float weight = max(weight_sum, 0.0001);
    vec2 normal = normal_sum / weight;
    float radius = max(1.0, radius_sum / weight);
    float life = life_sum / weight;
    // Opposing slopes cancel inside the joined body. Keep the meniscus on the outside.
    float opposition = clamp(1.0 - length(normal_sum) / max(direction_weight, 0.0001), 0.0, 1.0);
    float contact = smoothstep(0.10, 0.70, opposition) * smoothstep(0.10, 0.68, life)
                    * (1.0 - smoothstep(1.8, 4.5, nearest));
    if (direction_weight > 0.0001 && contact > 0.0) {
        nearest -= 4.5 * contact;
        opacity = max(opacity, life * (1.0 - smoothstep(-1.50, 1.15, nearest)));
    }
    if (opacity <= 0.001) {
        gl_FragColor = vec4(0.0);
        return;
    }
    vec2 wave_slope = vec2(0.0);
    for (int i = 0; i < WAVE_COUNT; ++i) {
        if (i >= wave_count) break;
        vec4 pulse = waves[i];
        vec2 delta = position - pulse.xy;
        float travel = length(delta);
        float front = (travel - pulse.z) / wave_widths[i];
        if (abs(front) > 2.8) continue;
        // The derivative of a broad crest followed by a shallower trough.
        // It changes the surface normal, so the background bends on both sides.
        float wake = front + 1.10;
        float slope = -2.2 * front * exp(-1.20 * front * front)
                    + 0.67 * wake * exp(-0.95 * wake * wake);
        wave_slope += delta / max(travel, 1.0) * slope * pulse.w;
    }
    float depth = max(0.0, -nearest);
    float film = clamp(depth / radius, 0.0, 1.0);
    float meniscus = 1.0 - smoothstep(0.05, 0.82, film);
    wave_slope /= 1.0 + length(wave_slope) * 0.35;
    vec2 slope = normal * meniscus * (0.76 + 0.22 * (1.0 - film))
               + wave_slope * (0.42 + 0.17 * (1.0 - meniscus));
    vec3 surface_normal = normalize(vec3(slope, 1.0));
    float glancing = 1.0 - surface_normal.z;
    float specular = pow(max(0.0, dot(surface_normal, normalize(vec3(-0.39, -0.46, 0.80)))), 11.0);
    float reflection = clamp(glancing * (0.46 + specular * 0.96) + specular * 0.075, 0.0, 0.62);
    vec3 sky = vec3(0.82, 0.91, 0.98);
    float preview_alpha = opacity * (0.05 + reflection * 0.60);
    vec4 preview = vec4(sky * preview_alpha, preview_alpha);
    if (backdrop_ready <= 0.0) {
        // A newly reached tile can take a frame to arrive. Keep the wet contour visible.
        gl_FragColor = preview;
        return;
    }

    vec2 bend = slope * (11.0 + 7.0 * meniscus);
    vec2 pixel = 1.0 / capture_rect.zw;
    vec2 source = (position - capture_rect.xy) * pixel;
    vec2 lookup = source - bend * pixel;
    vec3 original = texture2D(backdrop, source).rgb;
    vec3 clear = texture2D(backdrop, lookup).rgb;
    vec2 prism = slope * (2.4 + 3.7 * meniscus) * pixel;
    vec3 dispersed = vec3(texture2D(backdrop, lookup - prism).r, clear.g,
                          texture2D(backdrop, lookup + prism * 1.16).b);
    vec3 detail = abs(original - clear);
    float contrast = max(detail.r, max(detail.g, detail.b));
    float lettering = smoothstep(0.14, 0.78, contrast);
    vec3 filtered = mix(clear, dispersed, (0.12 + 0.47 * meniscus) * (1.0 - 0.31 * lettering));
    vec3 color = mix(filtered, original, lettering * (0.66 - 0.28 * meniscus));
    color *= 1.0 - glancing * (1.0 - specular) * 0.43;
    color = mix(color, sky, reflection);
    float alpha = opacity * 0.90;
    gl_FragColor = mix(preview, vec4(color * alpha, alpha), backdrop_ready);
}
'''


class WaterWave(NamedTuple):
    x: float
    y: float
    started: float
    strength: float
    from_click: bool = False
    charge: float = 0.0

    @property
    def lifetime(self):
        return 1.42 + self.charge * .32 if self.from_click else .96


class WaterCapture:
    """Read only the boxes touched by water, using one native capture worker."""
    def __init__(self):
        self.wake = Event()
        self.closed = Event()
        self.request = {}
        self.latest = {}
        self.thread = Thread(target=self.run, name='Ciceron-Agua', daemon=True)
        self.thread.start()

    def submit(self, regions):
        if regions != self.request:
            self.request = regions
            self.wake.set()

    def close(self):
        self.closed.set()
        self.wake.set()

    def run(self):
        buffers = {}
        try:
            while not self.closed.is_set():
                self.wake.clear()
                started = perf_counter()
                regions, previous = self.request, self.latest
                sizes = {bounds[2:] for bounds in regions.values()}
                for size in buffers.keys() - sizes:
                    buffers.pop(size).close()
                frames = {key: frame for key, frame in previous.items() if frame[0] == regions.get(key)}
                self.latest = frames.copy()
                for key in sorted(regions, key=frames.__contains__):
                    if self.closed.is_set():
                        return
                    bounds = regions[key]
                    size = bounds[2:]
                    capture = buffers.get(size)
                    if capture is None:
                        capture = buffers[size] = BackdropCapture()
                    # Do not ask GDI to composite layered windows again on
                    # each tile. Cicerón's own panels are supplied as patches.
                    pixels = capture.read_bgra(*bounds)
                    old = frames.get(key)
                    if pixels is not None:
                        frames[key] = old if old == (bounds, pixels) else (bounds, pixels)
                        if old is None:
                            self.latest = frames.copy()
                self.latest = frames
                if self.closed.is_set():
                    return
                self.wake.wait(max(.002, 1 / 60 - (perf_counter() - started)) if regions else None)
        finally:
            for capture in buffers.values():
                capture.close()


class WaterCanvas(QOpenGLWidget):
    """A stable OpenGL window per monitor, drawing just the tiles with live strokes."""
    @staticmethod
    def window_area(screen):
        rect = screen.geometry()
        # Leave a narrow margin on the far edges to keep this a windowed
        # surface, with a fixed origin so fast strokes never move the canvas.
        return rect.adjusted(0, 0, -min(WINDOW_INSET, rect.width() - 1),
                             -min(WINDOW_INSET, rect.height() - 1))

    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setAlphaBufferSize(8)
        fmt.setSwapInterval(0)
        self.setFormat(fmt)
        self.setWindowTitle('Estela de agua de Cicerón')
        self.program = self.path_texture = None
        self.path_rows = 0
        self.gl_error = None
        self.tiles = {}
        self.frames = {}
        self.images = {}
        self.tile_arrival = {}
        self.waves = []
        self.wave_widths = []
        self.patches = []
        self.synthetic = None
        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(self.window_area(screen))

    def initializeGL(self):
        try:
            self.program = shaders.compileProgram(shaders.compileShader(VERTEX, GL.GL_VERTEX_SHADER),
                                                   shaders.compileShader(WATER_FRAGMENT, GL.GL_FRAGMENT_SHADER))
            names = ('backdrop', 'segments', 'draw_rect', 'capture_rect', 'count', 'segment_rows',
                     'backdrop_ready', 'wave_count', 'waves[0]', 'wave_widths[0]')
            self.uniform = {name: GL.glGetUniformLocation(self.program, name) for name in names}
            self.path_texture = make_lens_texture()
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        except Exception as error:
            self.gl_error = str(error)

    def native_tiles(self, cells):
        native = client_bounds(int(self.winId()))
        if native is None:
            return {}
        x, y, width, height = native
        sx, sy = width / self.width(), height / self.height()
        regions = {}
        for cell in cells:
            rect = self.tile_rect(cell).adjusted(-CAPTURE_PAD, -CAPTURE_PAD, CAPTURE_PAD, CAPTURE_PAD)
            rect = rect.intersected(self.rect())
            left, top = round(rect.x() * sx), round(rect.y() * sy)
            right, bottom = round((rect.x() + rect.width()) * sx), round((rect.y() + rect.height()) * sy)
            regions[cell] = (x + left, y + top, right - left, bottom - top)
        return regions

    def tile_rect(self, cell):
        x, y = cell
        return QRect(x * TILE_SIZE, y * TILE_SIZE, TILE_SIZE, TILE_SIZE).intersected(self.rect())

    def texture_for(self, cell, draw):
        if self.synthetic is not None:
            rect = self.rect()
            image = self.synthetic
            frame = image
        else:
            frame = self.frames.get(cell)
            if frame is None:
                return None
            (_, _, width, height), raw = frame
            rect = draw.adjusted(-CAPTURE_PAD, -CAPTURE_PAD, CAPTURE_PAD, CAPTURE_PAD).intersected(self.rect())
        global_rect = rect.translated(self.pos())
        patches = tuple(patch for patch in self.patches if patch[0].intersects(global_rect))
        entry = self.images.get(cell)
        if entry is not None and entry[1] is frame and entry[2] == patches:
            return entry[0], rect
        texture = entry[0] if entry is not None else make_lens_texture()
        if self.synthetic is None:
            image = QImage(raw, width, height, width * 4, QImage.Format.Format_RGB32)
        if patches:
            image = image.convertToFormat(QImage.Format.Format_RGB32)
            with QPainter(image) as painter:
                painter.scale(image.width() / rect.width(), image.height() / rect.height())
                for area, patch in patches:
                    painter.drawImage(QRectF(area.translated(-global_rect.topLeft())), patch)
        source_format = GL.GL_RGBA if image.format() == QImage.Format.Format_RGBA8888 else GL.GL_BGRA
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, image.width(), image.height(), 0,
                        source_format, GL.GL_UNSIGNED_BYTE, image.constBits())
        self.images[cell] = texture, frame, patches
        return texture, rect

    def upload_segments(self, segments):
        if len(segments) > self.path_rows:
            self.path_rows = max(16, 1 << (len(segments) - 1).bit_length())
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA32F, 2, self.path_rows, 0,
                            GL.GL_RGBA, GL.GL_FLOAT, None)
        data = array('f', (value for segment in segments for point in segment for value in point))
        GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, 2, len(segments),
                           GL.GL_RGBA, GL.GL_FLOAT, data.tobytes())
        GL.glUniform1i(self.uniform['count'], len(segments))
        GL.glUniform1f(self.uniform['segment_rows'], self.path_rows)

    def stroke_bounds(self, tile, segments):
        points = [point for segment in segments for point in segment]
        left = floor(min(x - radius - SURFACE_PAD for x, _, radius, _ in points))
        top = floor(min(y - radius - SURFACE_PAD for _, y, radius, _ in points))
        right = ceil(max(x + radius + SURFACE_PAD for x, _, radius, _ in points))
        bottom = ceil(max(y + radius + SURFACE_PAD for _, y, radius, _ in points))
        return tile.intersected(QRect(left, top, right - left, bottom - top))

    def paintGL(self):
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        stale = self.images.keys() - self.tiles.keys()
        if stale:
            GL.glDeleteTextures([self.images.pop(cell)[0] for cell in stale])
            for cell in stale:
                self.tile_arrival.pop(cell, None)
        if self.program is None or not self.tiles:
            return
        if capture_mode() and self.synthetic is None:
            self.paint_capture_preview()
            return

        density = self.devicePixelRatioF()
        full_width, full_height = round(self.width() * density), round(self.height() * density)
        GL.glDisable(GL.GL_BLEND)
        GL.glUseProgram(self.program)
        now = perf_counter()
        try:
            GL.glUniform1i(self.uniform['backdrop'], 0)
            GL.glUniform1i(self.uniform['segments'], 1)
            GL.glUniform1i(self.uniform['wave_count'], len(self.waves))
            if self.waves:
                GL.glUniform4fv(self.uniform['waves[0]'], len(self.waves),
                                [value for wave in self.waves for value in wave])
                GL.glUniform1fv(self.uniform['wave_widths[0]'], len(self.waves), self.wave_widths)
            for cell, segments in self.tiles.items():
                tile = self.tile_rect(cell)
                draw = self.stroke_bounds(tile, segments)
                if draw.isEmpty():
                    continue
                backdrop = self.texture_for(cell, tile)
                if backdrop is None:
                    texture, capture, readiness = 0, tile, 0.0
                    self.tile_arrival.pop(cell, None)
                else:
                    texture, capture = backdrop
                    arrival = self.tile_arrival.setdefault(cell, now)
                    readiness = 1.0 if self.synthetic is not None else min(1.0, (now - arrival) / .055)
                GL.glUniform4f(self.uniform['draw_rect'], *draw.getRect())
                GL.glUniform4f(self.uniform['capture_rect'], *capture.getRect())
                GL.glUniform1f(self.uniform['backdrop_ready'], readiness)
                GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
                GL.glActiveTexture(GL.GL_TEXTURE1)
                GL.glBindTexture(GL.GL_TEXTURE_2D, self.path_texture)
                self.upload_segments(segments)
                GL.glActiveTexture(GL.GL_TEXTURE0)
                l, t = round(draw.x() * density), round(draw.y() * density)
                r = round((draw.x() + draw.width()) * density)
                b = round((draw.y() + draw.height()) * density)
                GL.glViewport(l, full_height - b, r - l, b - t)
                draw_lens_quad()
        finally:
            GL.glUseProgram(0)
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glViewport(0, 0, full_width, full_height)

    def paint_capture_preview(self):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for cell, segments in self.tiles.items():
                painter.setClipRect(self.tile_rect(cell))
                for a, b in segments:
                    pen = QPen(QColor(176, 223, 245, round(55 * (a[3] + b[3]) / 2)),
                               a[2] + b[2], Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen)
                    painter.drawLine(QPointF(*a[:2]), QPointF(*b[:2]))

    def retire(self):
        # This canvas owns its top-level window and OpenGL context. Let Qt
        # discard them together after the switch handler returns.
        self.hide()
        self.deleteLater()

    def closeEvent(self, event):
        if self.isValid():
            self.makeCurrent()
            textures = [entry[0] for entry in self.images.values()]
            if self.path_texture is not None:
                textures.append(self.path_texture)
            if textures:
                GL.glDeleteTextures(textures)
            if self.program is not None:
                GL.glDeleteProgram(self.program)
            self.doneCurrent()
        self.path_texture = self.program = None
        self.path_rows = 0
        self.images.clear()
        self.tile_arrival.clear()
        self.frames = {}
        super().closeEvent(event)


class DesktopWaterTrail(QObject):
    LIFETIME = 3.7
    FADE_START = .55
    IDLE_BREAK = .16
    MOVE_WAVE_INTERVAL = .38
    MOVE_WAVE_DISTANCE = 105
    CLICK_WAVE_INTERVAL = .28
    HOLD_START = .21
    FULL_CHARGE = .92
    BASE_RADIUS = 21.0
    SPREAD_TIME = .80

    def __init__(self, dock_provider=None):
        super().__init__()
        self.dock_provider = dock_provider
        self.canvases = {}
        self.worker = None
        self.strokes = deque()
        self.pulses = deque(maxlen=WAVE_COUNT)
        self.last_point = None
        self.last_motion = None
        self.distance = 0.0
        self.last_wave_distance = 0.0
        self.last_move_wave = self.last_click_wave = -float('inf')
        self.button_down = False
        self.held_click = None
        self.next_frame = self.next_patch = 0.0
        self.patches = []
        self.active = False
        self.timer = QTimer(self, interval=8, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    def start(self):
        pointer = QCursor.pos()
        # tick() opens the original canvas when there is a stroke to draw.
        # Clicking the switch does not initialize OpenGL on the button event.
        self.active = True
        self.last_point = (pointer.x(), pointer.y(), self.BASE_RADIUS, perf_counter())
        self.button_down = self.primary_button_down()
        self.timer.start()

    def isVisible(self):
        return self.active

    def close(self):
        self.active = False
        self.timer.stop()
        self.stop_capture()
        for canvas in self.canvases.values():
            canvas.retire()
        self.canvases.clear()
        self.strokes.clear()
        self.pulses.clear()
        self.last_point = self.last_motion = None
        self.held_click = None
        self.patches.clear()

    def open_canvas(self, screen):
        canvas = WaterCanvas(screen)
        if not apply_capture_affinity(canvas, live=not capture_mode()) and not capture_mode():
            canvas.close()
            canvas.deleteLater()
            raise RuntimeError('Windows no permitió excluir la estela de su propia captura.')
        canvas.show()
        if not canvas.isValid() or canvas.gl_error:
            reason = canvas.gl_error or 'No se pudo iniciar la aceleración gráfica de la estela.'
            canvas.close()
            canvas.deleteLater()
            raise RuntimeError(reason)
        self.canvases[screen] = canvas
        return canvas

    def stop_capture(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def update_capture_mode(self):
        self.stop_capture()
        self.last_point = self.last_motion = None
        self.held_click = None
        self.button_down = self.primary_button_down()
        self.next_patch = 0.0
        for canvas in self.canvases.values():
            if not apply_capture_affinity(canvas, live=not capture_mode()) and not capture_mode():
                self.close()
                return
            canvas.frames = {}
            canvas.patches = []
            canvas.tile_arrival.clear()
            canvas.update()

    @staticmethod
    def primary_button_down():
        # Inspect the physical button without a hook or an input-grabbing window.
        button = 2 if get_system_metrics(23) else 1  # SM_SWAPBUTTON, VK_RBUTTON, VK_LBUTTON
        return bool(get_key_state(button) & 0x8000)

    def poll_click(self, pointer, now):
        down = self.primary_button_down()
        pressed = down and not self.button_down
        self.button_down = down
        held = self.held_click
        if held is not None:
            if hypot(pointer.x() - held.x, pointer.y() - held.y) > 34:
                self.held_click = None
            elif not down:
                self.held_click = None
                charge = self.click_charge(held, now)
                if self.touches_water(held.x, held.y, now):
                    self.pulses.append(WaterWave(held.x, held.y, now, 1.66 + 1.12 * charge,
                                                 from_click=True, charge=charge))
                    self.last_click_wave = now
        if (pressed and now - self.last_click_wave >= self.CLICK_WAVE_INTERVAL
                and self.touches_water(pointer.x(), pointer.y(), now)):
            if self.pulses and not self.pulses[-1].from_click and now - self.pulses[-1].started < .10:
                self.pulses.pop()
            self.held_click = WaterWave(pointer.x(), pointer.y(), now, 1.66, from_click=True)

    def touches_water(self, px, py, now):
        for a, b in reversed(self.strokes):
            if now - b[3] >= self.LIFETIME - .4:
                break
            dx, dy = b[0] - a[0], b[1] - a[1]
            x, y = px - a[0], py - a[1]
            t = max(0.0, min(1.0, (x * dx + y * dy) / (dx * dx + dy * dy)))
            radius_a, _ = self.surface_state(a[2], now - a[3])
            radius_b, _ = self.surface_state(b[2], now - b[3])
            radius = radius_a + (radius_b - radius_a) * t
            if hypot(x - dx * t, y - dy * t) <= radius + 14:
                return True
        return False

    def click_charge(self, held, now):
        fraction = min(1.0, max(0.0, (now - held.started - self.HOLD_START) / (self.FULL_CHARGE - self.HOLD_START)))
        return fraction * fraction * (3.0 - 2.0 * fraction)

    def follow_cursor(self, pointer, now):
        # Expiration is time-based. Even a single fast jump deposits its full path.
        while self.strokes and now - self.strokes[0][1][3] >= self.LIFETIME:
            self.strokes.popleft()
        self.pulses = deque((wave for wave in self.pulses if now - wave.started < wave.lifetime), maxlen=WAVE_COUNT)
        if self.last_point is None:
            self.last_point = (pointer.x(), pointer.y(), self.BASE_RADIUS, now)
            return
        x, y, width, stamp = self.last_point
        dx, dy = pointer.x() - x, pointer.y() - y
        travel = hypot(dx, dy)
        if travel < 1.8:
            return
        fresh = self.last_motion is None or now - self.last_motion > self.IDLE_BREAK
        dt = max(.008, min(.05, now - stamp))
        force = min(1.0, travel / (dt * 1250))
        target_width = self.BASE_RADIUS + 8.0 * force + 2.2 * sin((self.distance + travel) / 46.0)
        end_width = width + (target_width - width) * min(1.0, travel / 44)
        first = (x, y, width, now - dt if fresh else stamp)
        if (now - self.last_move_wave >= self.MOVE_WAVE_INTERVAL and
                self.held_click is None and
                now - self.last_click_wave >= self.CLICK_WAVE_INTERVAL and
                (fresh or self.distance + travel - self.last_wave_distance >= self.MOVE_WAVE_DISTANCE)):
            impact = self.find_impact(first, end_width, dx, dy, travel, now)
            if impact is None:
                impact = x + dx * .66, y + dy * .66
                strength = .22 + .34 * force
            else:
                strength = .67 + .22 * force
            self.pulses.append(WaterWave(*impact, now, strength))
            self.last_move_wave = now
            self.last_wave_distance = self.distance + travel
        # Short pieces keep the spatial bins small, with exact shared endpoints.
        sections = ceil(travel / 74)
        for index in range(1, sections + 1):
            t = index / sections
            end = (x + dx * t, y + dy * t, width + (end_width - width) * t, now - dt * (1 - t))
            self.strokes.append((first, end))
            first = end
        self.last_point = first
        self.last_motion = now
        self.distance += travel

    def find_impact(self, start, end_width, dx, dy, travel, now):
        for old_start, old_end in reversed(self.strokes):
            if not .24 <= now - old_end[3] <= self.LIFETIME - .4:
                continue
            ax, ay = old_start[:2]
            bx, by = old_end[:2]
            sx, sy = bx - ax, by - ay
            cross = dx * sy - dy * sx
            if abs(cross) > .001:
                rx, ry = ax - start[0], ay - start[1]
                along = (rx * sy - ry * sx) / cross
                other = (rx * dy - ry * dx) / cross
                if 0 <= along <= 1 and 0 <= other <= 1:
                    return start[0] + along * dx, start[1] + along * dy
            for old in (old_end, old_start):
                x, y = old[:2]
                t = max(0.0, min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / (travel * travel)))
                px, py = start[0] + t * dx, start[1] + t * dy
                old_radius, _ = self.surface_state(old[2], now - old[3])
                new_radius = start[2] + (end_width - start[2]) * t
                if hypot(x - px, y - py) <= old_radius + new_radius:
                    return px, py
            for px, py, radius in (start[:3], (start[0] + dx, start[1] + dy, end_width)):
                t = max(0.0, min(1.0, ((px - ax) * sx + (py - ay) * sy) / (sx * sx + sy * sy)))
                old_radius, _ = self.surface_state(old_start[2] + (old_end[2] - old_start[2]) * t,
                                                 now - (old_start[3] + (old_end[3] - old_start[3]) * t))
                if hypot(px - ax - t * sx, py - ay - t * sy) <= old_radius + radius:
                    return px, py
        return None

    def surface_state(self, radius, age):
        spread = min(1.0, max(0.0, age / self.SPREAD_TIME))
        spill = 1.0 - (1.0 - spread) ** 2
        fade = min(1.0, max(0.0, (age - self.FADE_START) / (self.LIFETIME - self.FADE_START)))
        life = 1.0 - fade * fade * (3.0 - 2.0 * fade)
        return radius * (1.0 + .22 * spill) * (.76 + .24 * life), life

    def visible_tiles(self, screen_rect, now):
        tiles = defaultdict(list)
        for a, b in self.strokes:
            vertices = []
            for x, y, width, stamp in (a, b):
                radius, life = self.surface_state(width, now - stamp)
                vertices.append((x - screen_rect.x(), y - screen_rect.y(), radius, life))
            first, last = vertices
            extent = max(first[2], last[2]) + SURFACE_PAD
            left = max(0.0, min(first[0], last[0]) - extent)
            right = min(screen_rect.width(), max(first[0], last[0]) + extent)
            top = max(0.0, min(first[1], last[1]) - extent)
            bottom = min(screen_rect.height(), max(first[1], last[1]) + extent)
            if left >= right or top >= bottom:
                continue
            for row in range(floor(top / TILE_SIZE), ceil(bottom / TILE_SIZE)):
                for col in range(floor(left / TILE_SIZE), ceil(right / TILE_SIZE)):
                    tiles[col, row].append((first, last))
        return tiles

    def update_patches(self, now, active):
        if now < self.next_patch:
            return
        self.next_patch = now + .05
        dock = self.dock_provider() if self.dock_provider is not None else None
        self.patches = []
        if dock is None:
            return
        for window in dock.excluded_glass_windows():
            visible = QRect()
            for canvas in active:
                for cell in canvas.tiles:
                    rect = canvas.tile_rect(cell).adjusted(-CAPTURE_PAD, -CAPTURE_PAD, CAPTURE_PAD, CAPTURE_PAD)
                    rect = rect.translated(canvas.pos()).intersected(window.geometry())
                    visible = visible.united(rect)
            if not visible.isEmpty():
                patch = dock.lens_snapshot(window, visible)
                if not patch.isNull():
                    self.patches.append((visible, patch))

    def tick(self):
        now = perf_counter()
        pointer = QCursor.pos()
        if not capture_mode():
            self.follow_cursor(pointer, now)
            self.poll_click(pointer, now)
        if now < self.next_frame:
            return
        screens = QApplication.screens()
        for screen in self.canvases.keys() - set(screens):
            canvas = self.canvases.pop(screen)
            canvas.retire()

        active = {}
        regions = {}
        preview = capture_mode()
        for screen in screens:
            rect = WaterCanvas.window_area(screen)
            tiles = self.visible_tiles(rect, now)
            canvas = self.canvases.get(screen)
            if not tiles and canvas is None:
                continue
            if canvas is None:
                try:
                    canvas = self.open_canvas(screen)
                except (OSError, RuntimeError):
                    self.close()
                    return
            elif canvas.geometry() != rect:
                canvas.setGeometry(rect)
            if tiles or canvas.tiles:
                canvas.tiles = tiles
                if not tiles:
                    canvas.frames.clear()
                    canvas.patches = []
                waves, widths = [], []
                held = self.held_click
                charge = self.click_charge(held, now) if held is not None else 0.0
                pulses = list(self.pulses)[-(WAVE_COUNT - 1):] if charge else self.pulses
                for wave in pulses:
                    age = now - wave.started
                    remaining = max(0.0, 1.0 - age / wave.lifetime)
                    speed = 187 + wave.charge * 35 if wave.from_click else 125
                    waves.append((wave.x - rect.x(), wave.y - rect.y(), 5.0 + age * speed,
                                  wave.strength * remaining ** 1.25))
                    widths.append((19 + wave.charge * 12 if wave.from_click else 12) + age * 9)
                if charge:
                    waves.append((held.x - rect.x(), held.y - rect.y(), 5.0, .62 * charge))
                    widths.append(12 + 7 * charge)
                canvas.waves, canvas.wave_widths = waves, widths
                canvas.update()
            if tiles:
                active[screen] = canvas
                if not preview:
                    local = pointer - rect.topLeft()
                    column, row = local.x() // TILE_SIZE, local.y() // TILE_SIZE
                    cells = set(tiles)
                    if rect.contains(pointer) and self.last_motion is not None and now - self.last_motion < .09:
                        # Warm the next tile before the contour reaches the boundary.
                        x, y = local.x() % TILE_SIZE, local.y() % TILE_SIZE
                        for dx, dy, distance in ((-1, 0, x), (1, 0, TILE_SIZE - x),
                                                  (0, -1, y), (0, 1, TILE_SIZE - y)):
                            neighbor = column + dx, row + dy
                            if distance < CAPTURE_PAD + 10 and not canvas.tile_rect(neighbor).isEmpty():
                                cells.add(neighbor)
                    tiles_to_read = canvas.native_tiles(cells)
                    for cell in sorted(tiles_to_read, key=lambda pos: abs(pos[0] - column) + abs(pos[1] - row)):
                        regions[screen, cell] = tiles_to_read[cell]

        if regions:
            if self.worker is None:
                self.worker = WaterCapture()
            self.worker.submit(regions)
            frames = self.worker.latest
            self.update_patches(now, active.values())
            for screen, canvas in active.items():
                native = {(cell): region for (owner, cell), region in regions.items() if owner == screen}
                updated = {}
                for cell, bounds in native.items():
                    frame = frames.get((screen, cell))
                    if frame is None or frame[0] != bounds:
                        frame = canvas.frames.get(cell)
                    if frame is not None and frame[0] == bounds:
                        updated[cell] = frame
                canvas.frames = updated
                canvas.patches = self.patches
        else:
            self.stop_capture()

        period = min((display_period(screen) for screen in active), default=1 / 60)
        if QApplication.instance().property('ciceronLowPower'):
            period = max(period, 1 / 30)
        self.next_frame = max(self.next_frame + period, now + period / 2)
