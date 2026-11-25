"""Refract the desktop through a short, fading ribbon behind the cursor."""
from math import ceil, exp, floor, hypot, tau
from time import perf_counter

from OpenGL import GL
from OpenGL.GL import shaders
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import QApplication

from gpu_lens import DesktopBubble, VERTEX, draw_lens_quad


TRAIL_POINTS = 14
WATER_FRAGMENT = f'#version 120\n#define TRAIL_POINTS {TRAIL_POINTS}\n' + '''
uniform sampler2D backdrop;
uniform vec4 sample_rect;
uniform vec2 viewport;
uniform float density;
uniform float phase;
uniform int count;
uniform vec4 trail[TRAIL_POINTS];
varying vec2 uv;

void main() {
    vec2 position = uv * viewport;
    float nearest = 2.0;
    float width = 1.0;
    float opacity = 0.0;
    vec2 offset = vec2(0.0);
    vec2 flow = vec2(1.0, 0.0);
    for (int i = 0; i < TRAIL_POINTS - 1; ++i) {
        if (i >= count - 1) break;
        vec4 a = trail[i];
        vec4 b = trail[i + 1];
        vec2 axis = b.xy - a.xy;
        float along = clamp(dot(position - a.xy, axis) / max(dot(axis, axis), 0.01), 0.0, 1.0);
        vec4 spine = mix(a, b, along);
        vec2 delta = position - spine.xy;
        float distance = length(delta) / spine.z;
        if (distance <= nearest) {
            nearest = distance;
            width = spine.z;
            opacity = spine.w;
            offset = delta;
            flow = normalize(axis);
        }
    }
    float along_flow = dot(position - viewport * 0.5, flow) / density;
    float ripple = sin(along_flow * 0.11 + phase);
    float swell = 1.0 + 0.075 * ripple + 0.032 * sin(along_flow * 0.19 - phase * 0.7);
    nearest /= swell;
    if (nearest >= 1.07) {
        gl_FragColor = vec4(0.0);
        return;
    }

    vec2 normal = offset / max(length(offset), 0.25);
    float shoulder = smoothstep(0.24, 0.85, nearest);
    float lip = smoothstep(0.65, 0.99, nearest);
    float thickness = min(1.0, width / (17.0 * density));
    vec2 bend = density * thickness * (normal * (7.6 * shoulder + 12.8 * lip)
               + flow * ripple * (1.7 + 2.8 * shoulder));
    vec2 pixel_uv = sample_rect.zw / viewport;
    vec2 lookup = sample_rect.xy + (position - bend) * pixel_uv;
    vec3 color = texture2D(backdrop, lookup).rgb;
    // Dispersion skims the steep parts of the surface and leaves the center clear.
    float prism = thickness * (0.19 * shoulder + 0.81 * lip);
    vec2 fringe = normal * density * (1.2 + 8.2 * prism) * pixel_uv;
    vec2 split = vec2(texture2D(backdrop, lookup - fringe).r,
                      texture2D(backdrop, lookup + fringe).b);
    color.rb += clamp(split - color.rb, -0.44, 0.44) * prism;

    float light = clamp(0.46 - normal.y * 0.48 - normal.x * 0.18, 0.0, 1.0);
    float edge = smoothstep(0.76, 0.98, nearest);
    float rim = edge * (1.0 - smoothstep(0.97, 1.04, nearest));
    float sheen = pow(max(ripple, 0.0), 6.0) * shoulder * (1.0 - edge);
    float inner_rim = smoothstep(0.54, 0.75, nearest) * (1.0 - smoothstep(0.77, 0.92, nearest));
    color *= 1.0 - edge * (1.0 - light) * 0.26;
    color = mix(color, vec3(0.75, 0.95, 1.0), 0.035 + 0.24 * sheen * light);
    color = mix(color, vec3(0.95, 0.99, 1.0), rim * (0.14 + 0.52 * light)
                + inner_rim * light * (0.08 + 0.10 * ripple));
    float coverage = 1.0 - smoothstep(width - 1.2, width + 0.35, nearest * width);
    float alpha = coverage * opacity * (0.79 + 0.19 * rim);
    gl_FragColor = vec4(color * alpha, alpha);
}
'''


class DesktopWaterTrail(DesktopBubble):
    SIZE = 376
    MARGIN = 32
    SPACING = 12
    REACH = 154
    LIFETIME = 1.10
    FADE_START = .12
    FOLLOW_TIME = .088
    MAX_LAG = 48
    MAX_JUMP = 285

    def __init__(self, dock_provider=None):
        super().__init__(dock_provider)
        self.setWindowTitle('Estela de agua de Cicerón')
        self.setFixedSize(self.SIZE, self.SIZE)
        self.last_pointer = self.pointer_screen = self.head = self.flow_head = None
        self.samples = []
        self.points = []
        self.last_step = self.phase = 0.0

    def compile_effect(self):
        program = shaders.compileProgram(shaders.compileShader(VERTEX, GL.GL_VERTEX_SHADER),
                                         shaders.compileShader(WATER_FRAGMENT, GL.GL_FRAGMENT_SHADER))
        names = ('backdrop', 'sample_rect', 'viewport', 'density', 'phase', 'count', 'trail[0]')
        return program, {name: GL.glGetUniformLocation(program, name) for name in names}

    def has_refractive_surface(self):
        return bool(self.points)

    def follow_cursor(self, pointer=None):
        pointer = QCursor.pos() if pointer is None else pointer
        screen = QApplication.screenAt(pointer)
        now = perf_counter()
        previous = self.last_pointer
        if (previous is None or screen != self.pointer_screen or screen is None
                or hypot(pointer.x() - previous.x(), pointer.y() - previous.y()) > self.MAX_JUMP):
            self.samples.clear()
            self.head = None
            self.flow_head = QPointF(pointer)
        self.last_pointer, self.pointer_screen = pointer, screen
        previous = self.flow_head
        target = QPointF(pointer)
        gap = target - previous
        distance = hypot(gap.x(), gap.y())
        dt = min(.050, max(0.0, now - self.last_step))
        remaining = min(self.MAX_LAG, distance * exp(-dt / self.FOLLOW_TIME))
        self.flow_head = target - gap * (remaining / distance) if remaining >= .85 else target
        since = now - self.LIFETIME
        self.samples = [(point, stamp) for point, stamp in self.samples if stamp > since]
        reference = self.head[0] if self.head is not None else previous
        travel = self.flow_head - reference
        if hypot(travel.x(), travel.y()) >= .8:
            if not self.samples:
                self.samples.append((reference, max(self.last_step, now - .04)))
            start, stamp = self.samples[-1]
            delta = self.flow_head - start
            length = hypot(delta.x(), delta.y())
            for index in range(1, int(length / self.SPACING) + 1):
                ratio = index * self.SPACING / length
                self.samples.append((start + delta * ratio, stamp + (now - stamp) * ratio))
            self.samples = self.samples[-TRAIL_POINTS:]
            self.head = self.flow_head, now
        self.last_step = now
        self.phase = now % 20 * (8 * tau / 20)
        position = self.flow_head.toPoint() - QPoint(self.SIZE // 2, self.SIZE // 2)
        if position != self.pos():
            self.move(position)
        points = self.visible_points(now)
        if points or self.points:
            self.points = points
            self.update()

    def visible_points(self, now):
        if self.head is None or now - self.head[1] >= self.LIFETIME:
            return []
        head, newest = self.head
        path = [(head, newest, 0.0)]
        span = 0.0
        for point, stamp in reversed(self.samples):
            if len(path) == TRAIL_POINTS or hypot(point.x() - head.x(), point.y() - head.y()) > self.REACH:
                break
            delta = point - path[-1][0]
            distance = hypot(delta.x(), delta.y())
            if distance < .4:
                continue
            span += distance
            path.append((point, stamp, span))
        if span < 8:
            return []
        points = []
        origin = self.pos()
        for point, stamp, distance in reversed(path):
            fade = min(1.0, max(0.0, (now - stamp - self.FADE_START) / (self.LIFETIME - self.FADE_START)))
            life = 1 - fade * fade * (3 - 2 * fade)
            along = distance / span
            radius = (4.0 + 21.0 * (1 - .86 * along)) * (.55 + .45 * life)
            opacity = life * (1 - .60 * along ** 1.3)
            points.append((point.x() - origin.x(), point.y() - origin.y(), radius, opacity))
        return points

    def draw_effect(self, _pixel_width, sample_rect):
        density = self.devicePixelRatioF()
        width, height = round(self.width() * density), round(self.height() * density)
        points = [(x * density, y * density, radius * density, alpha) for x, y, radius, alpha in self.points]
        left = max(0, floor(min(x - 1.14 * radius for x, _, radius, _ in points)) - 2)
        right = min(width, ceil(max(x + 1.14 * radius for x, _, radius, _ in points)) + 2)
        top = max(0, floor(min(y - 1.14 * radius for _, y, radius, _ in points)) - 2)
        bottom = min(height, ceil(max(y + 1.14 * radius for _, y, radius, _ in points)) + 2)
        GL.glEnable(GL.GL_SCISSOR_TEST)
        GL.glScissor(left, height - bottom, right - left, bottom - top)
        GL.glUseProgram(self.program)
        try:
            GL.glUniform1i(self.uniform['backdrop'], 0)
            GL.glUniform4f(self.uniform['sample_rect'], *sample_rect)
            GL.glUniform2f(self.uniform['viewport'], width, height)
            GL.glUniform1f(self.uniform['density'], density)
            GL.glUniform1f(self.uniform['phase'], self.phase)
            GL.glUniform1i(self.uniform['count'], len(points))
            GL.glUniform4fv(self.uniform['trail[0]'], len(points), [value for point in points for value in point])
            draw_lens_quad()
        finally:
            GL.glUseProgram(0)
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def paint_capture_preview(self):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for first, second in zip(self.points, self.points[1:]):
                x, y, radius, alpha = second
                pen = QPen(QColor(183, 226, 243, round(145 * alpha)), radius * 2,
                           Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(*first[:2]), QPointF(x, y))
