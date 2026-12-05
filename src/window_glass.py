"""Refract live desktop pixels through the controls of a native Qt window."""

from time import monotonic

from OpenGL import GL
from OpenGL.GL import shaders
from OpenGL.error import GLError
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (
    QApplication, QAbstractButton, QAbstractSpinBox, QCheckBox, QComboBox, QFrame, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QStyle, QStyleOptionButton, QWidget
)

from animation_timing import screen_for_widget
from center_ui import APP_CARD_IDENTITY_RADIUS, AppCardIdentity, V3_CONTROL_RADIUS
from gpu_lens import (BACKDROP_TONE_SETTLE_SECONDS, CLEAR_MODE_ASSISTANT_CAPTION, CLEAR_MODE_ASSISTANT_DROP,
                      CLEAR_MODE_ASSISTANT_STRIP,
                      CLEAR_MODE_GAUSSIAN_BACKGROUND,
                      CLEAR_MODE_GAUSSIAN_FROST, CLEAR_MODE_LIQUID_GLASS,
                      EDGE_OPTICS, VERTEX,
                      backdrop_is_dark,
                      compile_lens, paint_optic)
from lens_capture import WindowBackdropCapture
from windows_glass import (GLASS_OPENING_SECONDS, apply_capture_affinity, backdrop_is_light, capture_mode,
                           client_bounds, get_style)


FRAGMENT = '''#version 120
uniform sampler2D backdrop;
uniform vec2 pixels;
uniform vec4 surface;
uniform vec3 tint;
uniform float material;
uniform float transparency;
uniform float floating_panel;
varying vec2 uv;
''' + EDGE_OPTICS + '''

vec3 softened_desktop(vec2 position) {
    vec2 delta = 0.85 / pixels;
    return 0.25 * (texture2D(backdrop, position + delta).rgb
                 + texture2D(backdrop, position - delta).rgb
                 + texture2D(backdrop, position + vec2(delta.x, -delta.y)).rgb
                 + texture2D(backdrop, position + vec2(-delta.x, delta.y)).rgb);
}

vec3 legible_surface(vec3 desktop, float transmission) {
    // Even pure black and white wallpaper must leave enough contrast for labels.
    return mix(tint, desktop, clamp(transmission, 0.05, 0.22));
}

void main() {
    float transmission = 0.15 + transparency * 0.35;
    vec2 pos = uv * pixels;
    bool window_face = material < 0.0;
    vec4 rect = window_face ? vec4(0.0, 0.0, pixels) : surface;
    vec2 half_size = rect.zw * 0.5;
    vec2 local = pos - rect.xy - half_size;
    float radius = min(19.0, min(half_size.x, half_size.y));
    vec2 q = abs(local) - half_size + radius;
    float distance = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
    if (distance > 0.0) {
        if (!window_face || floating_panel > 0.5) discard;
        gl_FragColor = vec4(legible_surface(softened_desktop(uv), transmission), 1.0);
        return;
    }
    vec2 corner = max(q, 0.0);
    vec2 normal = length(corner) > 0.0 ? corner / length(corner) * sign(local)
                : (q.x > q.y ? vec2(sign(local.x), 0.0) : vec2(0.0, sign(local.y)));
    float width = radius * 0.70;
    float shoulder = 1.0 - smoothstep(0.0, width, -distance);
    float direction = 0.55 - normal.y * 0.36 - normal.x * 0.13;
    // Keep the surface stable while the captured desktop moves underneath it.
    vec2 refracted = uv - normal * lip_inset(-distance, width) / pixels;
    vec2 spread = normal * (shoulder * (0.36 + direction * 0.5) / pixels);
    vec3 desktop = texture2D(backdrop, refracted).rgb;
    float chroma = max(desktop.r, max(desktop.g, desktop.b)) - min(desktop.r, min(desktop.g, desktop.b));
    desktop.rb = mix(desktop.rb, vec2(texture2D(backdrop, refracted + spread).r,
                                     texture2D(backdrop, refracted - spread).b),
                     0.42 * smoothstep(0.06, 0.30, chroma));
    float reflection = (1.0 - smoothstep(0.0, 1.8, -distance)) * (0.22 + direction * 0.30);
    vec3 body = legible_surface(softened_desktop(refracted), transmission - (window_face ? 0.0 : 0.05));
    if (material > 0.80) {
        vec3 active_tint = tint.r < 0.5 ? tint * 0.88 : tint * vec3(0.74, 0.88, 1.0) + vec3(0.0, 0.015, 0.07);
        body = mix(body, active_tint, 0.33);
    }
    vec3 glass = mix(body, desktop, shoulder * 0.72);
    float alpha = mix(1.0, window_face ? 0.79 * (1.0 - smoothstep(-1.0, 0.0, distance)) : 0.88, floating_panel);
    gl_FragColor = vec4(mix(glass, vec3(1.0), reflection) * alpha, alpha);
}
'''


# Cambio 88: a stable, display-paced capture avoids stale glass while another window scrolls.
def glass_capture_interval(refresh_rate):
    """Track the display at 30–60 fps, regardless of window activation."""
    hz = min(60.0, max(30.0, float(refresh_rate or 30.0)))
    return max(4, round(1000.0 / hz))


def glass_text_rect(widget):
    if not isinstance(widget, (QLabel, QCheckBox)) or not widget.text().strip():
        return QRect()
    if isinstance(widget, QLabel):
        margin = widget.margin()
        area = widget.contentsRect().adjusted(margin, margin, -margin, -margin)
        flags = widget.alignment().value
        if widget.wordWrap():
            flags |= Qt.TextFlag.TextWordWrap.value
    else:
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        area = widget.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, option, widget)
        flags = Qt.AlignmentFlag.AlignVCenter.value | Qt.TextFlag.TextShowMnemonic.value
    text = widget.fontMetrics().boundingRect(area, flags, widget.text()).intersected(area)
    return text.adjusted(-12, -8, 12, 8) if not text.isEmpty() else text


def draw_clear_material(layer, program, uniforms, rect, sample, physical, radius, opacity=1.0, *,
                        controls=True, light=False, glass_mix=1.0,
                        provisional=(0.0, 0.0, 0.0, 0.0)):
    """Draw the panel and its visible native controls from one desktop texture."""
    owner = layer.parentWidget()
    app = QApplication.instance()
    ui_version = app.property('ciceronUIVersion') if app is not None else ''
    v3_controls = ui_version == 'v3'
    v4_window = ui_version == 'v4'
    voice_overlay = owner is not None and bool(owner.property('voiceOverlay'))
    width, height = layer.width(), layer.height()
    sx, sy = physical[0] / rect.width(), physical[1] / rect.height()

    def scissor(clip):
        GL.glScissor(round(clip.x()*viewport[2]/width),
                     round((height-clip.y()-clip.height())*viewport[3]/height),
                     round(clip.width()*viewport[2]/width), round(clip.height()*viewport[3]/height))

    def draw(area, corner, mode, motion=QPointF(), elapsed=0.0, appearance=1.0, *,
             interaction=(0.0, 0.0), lens_shape=(1.0, 1.0, 0.0), surface_alpha=1.0, blur=0.0, tone=light):
        l, t = area.x(), area.y()
        w, h = area.width(), area.height()
        x, y = 2*l/width-1, 1-2*t/height
        right, bottom = x+2*w/width, y-2*h/height
        region = (sample[0]+(l-rect.x())/rect.width()*sample[2],
                  sample[1]+(t-rect.y())/rect.height()*sample[3],
                  w/rect.width()*sample[2], h/rect.height()*sample[3])
        paint_optic(program, uniforms, w*sx, region, motion, elapsed,
                    ((x,bottom),(right,bottom),(right,y),(x,y)), body_height=h*sy, appearance=appearance,
                    interaction=interaction, lens_shape=lens_shape,
                    panel_radius=min(corner*sx, w*sx/2, h*sy/2),
                    clear_mode=mode, glass_tone=float(tone), glass_opacity=opacity * surface_alpha, glass_mix=glass_mix,
                    provisional=provisional, glass_blur=blur)
    if voice_overlay:
        sphere, strip, chat = owner.voice_material_regions()
        orb = owner.speaking_orb
        overlaps = sphere.intersects(strip) or sphere.intersects(chat) or strip.intersects(chat)
        if overlaps:
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        try:
            if not chat.isEmpty():
                draw(chat, owner.COMPOSER_RADIUS, CLEAR_MODE_ASSISTANT_CAPTION,
                     surface_alpha=owner.composer_progress, blur=owner.expansion_progress * 0.25)
            if not strip.isEmpty():
                draw(strip, owner.COMPOSER_RADIUS, CLEAR_MODE_ASSISTANT_STRIP,
                     surface_alpha=1.0 - owner.composer_progress, tone=layer.caption_light)
            if not sphere.isEmpty():
                draw(sphere, sphere.width() / 2, CLEAR_MODE_ASSISTANT_DROP, *orb.optical_motion(),
                     interaction=(orb.wave, 0.0), lens_shape=(orb.width() / sphere.width(), 1.0, 0.0))
        finally:
            if overlaps:
                GL.glDisable(GL.GL_BLEND)
        return
    window_mode = CLEAR_MODE_GAUSSIAN_BACKGROUND if v4_window else CLEAR_MODE_LIQUID_GLASS
    draw(rect, radius, window_mode)
    if not controls:
        return
    viewport = GL.glGetIntegerv(GL.GL_VIEWPORT)
    GL.glEnable(GL.GL_SCISSOR_TEST)
    blend_was_enabled = GL.glIsEnabled(GL.GL_BLEND)
    GL.glEnable(GL.GL_BLEND)
    GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
    text_surfaces = []
    try:
        for widget in owner.findChildren(QWidget):
            if widget.property('materialPart') or widget.property('plainMaterial'):
                continue
            material = bool(widget.property('controlMaterial'))
            if not isinstance(widget, (AppCardIdentity, QLabel, QAbstractButton, QLineEdit,
                                       QComboBox, QAbstractSpinBox, QPlainTextEdit)) and not material:
                continue
            if widget.window() != owner.window() or not widget.isVisible() or not widget.width() or not widget.height():
                continue
            if isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), (QAbstractSpinBox, QComboBox)):
                continue
            grouped = isinstance(widget, AppCardIdentity)
            is_label = isinstance(widget, (QLabel, QCheckBox))
            if is_label and isinstance(widget.parentWidget(), AppCardIdentity):
                continue
            text_label = isinstance(widget, QLabel) and not material
            is_text = grouped or text_label
            area = glass_text_rect(widget) if text_label else widget.rect()
            if area.isEmpty():
                continue
            area.translate(widget.mapTo(owner, QPoint()))
            clip = area.intersected(rect.toRect())
            frost = owner.property('frostControls')
            parent = widget.parentWidget()
            while parent is not None and parent is not owner and not clip.isEmpty():
                if parent.property('configurationSurface'):
                    # The block supplies the backing for its text and controls.
                    clip = QRect()
                    break
                frost = frost or parent.property('frostControls')
                clip = clip.intersected(QRect(parent.mapTo(owner, QPoint()), parent.size()))
                parent = parent.parentWidget()
            if clip.isEmpty():
                continue
            if is_text:
                text_surfaces.append((area, clip, APP_CARD_IDENTITY_RADIUS if grouped else 12))
                continue
            scissor(clip)
            control_mode = CLEAR_MODE_GAUSSIAN_FROST if v3_controls or v4_window or voice_overlay else (3 if frost else 2)
            draw(QRectF(area), V3_CONTROL_RADIUS, control_mode)
        for area, clip, corner in text_surfaces:
            scissor(clip)
            draw(QRectF(area), corner, CLEAR_MODE_GAUSSIAN_FROST)
    finally:
        if not blend_was_enabled:
            GL.glDisable(GL.GL_BLEND)
        GL.glDisable(GL.GL_SCISSOR_TEST)


class GlassBackdrop(QOpenGLWidget):
    """A background OpenGL layer. The Qt controls keep their native input."""

    ASSISTANT_CAPTURE_MS = 40

    def __init__(self, window, on_ready):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setAlphaBufferSize(8)
        fmt.setSwapInterval(0)
        self.setFormat(fmt)
        self.on_ready = on_ready
        self.frame = None
        self.texture_dirty = False
        self.program = None
        self.texture = None
        self.size_on_gpu = None
        self.uniform = {}
        self.error = None
        self.capture_source = None
        self.capture_following = False
        self.dark = False
        self.light = None
        self.caption_light = False
        self.pending_tone_since = None
        self.floating_panel = False
        self.transparency = 0.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.refresh)
        self.opening_timer = QTimer(self, singleShot=True, interval=round(GLASS_OPENING_SECONDS * 1000),
                                    timerType=Qt.TimerType.PreciseTimer)
        self.opening_timer.timeout.connect(self.finish_opening)
        self.deferred_start = QTimer(self, singleShot=True, interval=0)
        self.deferred_start.timeout.connect(lambda: self.start_capture(opening=True))
        self.opening_opacity = None
        self.opening_bounds = None
        self.opening_token = None
        self.opening_deadline = 0.0
        self.capture_hwnd = None
        self.ready = False
        self.hide()
        window.installEventFilter(self)

    def eventFilter(self, owner, event):
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(owner.rect())
        return super().eventFilter(owner, event)

    def initializeGL(self):
        try:
            self.clear_program, self.clear_uniforms = compile_lens()
            if not (getattr(self, 'pure', False) and self.window().property('voiceOverlay')):
                self.program = shaders.compileProgram(
                    shaders.compileShader(VERTEX, GL.GL_VERTEX_SHADER),
                    shaders.compileShader(FRAGMENT, GL.GL_FRAGMENT_SHADER))
                self.uniform = {name: GL.glGetUniformLocation(self.program, name) for name in
                                ('backdrop', 'pixels', 'surface', 'tint', 'material',
                                 'transparency', 'floating_panel')}
            self.texture = GL.glGenTextures(1)
            self.mipmapped = False
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
            for parameter, value in (
                (GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
                (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE),
            ):
                GL.glTexParameteri(GL.GL_TEXTURE_2D, parameter, value)
        except Exception as error:
            self.error = str(error)

    def start(self, *, opening=False):
        if (self.timer.isActive() or self.deferred_start.isActive() or capture_mode()
                or not self.window().isVisible() or self.window().isMinimized()):
            return
        hwnd = int(self.window().winId())
        if not get_style(hwnd, -20) & 0x00080000:
            return
        if not apply_capture_affinity(self.window(), live=True):
            return
        if opening:
            owner = self.window()
            self.opening_opacity = getattr(owner, 'material_opening_opacity', owner.windowOpacity())
        self.capture_hwnd = hwnd
        if opening:
            self.window().setWindowOpacity(0.0)
            if self.window().property('voiceOverlay'):
                # Let Qt settle the native window geometry before requesting the first crop.
                self.deferred_start.start()
                return
        self.start_capture(opening=opening)

    def start_capture(self, *, opening):
        if capture_mode() or not self.window().isVisible() or self.window().isMinimized():
            self.stop()
            return
        self.setGeometry(self.window().rect())
        self.lower()
        try:
            self.capture_source = WindowBackdropCapture(reuse_identical=bool(self.window().property('voiceOverlay')))
        except (OSError, RuntimeError):
            self.stop()
            return
        if opening:
            self.opening_deadline = monotonic() + self.opening_timer.interval() / 1000
            self.opening_timer.start()
            if self.window().property('voiceOverlay'):
                # The worker can confirm the desktop while Qt prepares the shader.
                self.opening_frame(self.capture_source, client_bounds(self.capture_hwnd))
        self.show()
        if self.error or not self.isValid():
            self.stop()
            return
        self.ready = False
        self.timer.start(self.capture_interval())
        self.refresh()
        self.update()

    def capture_interval(self):
        if self.opening_opacity is not None:
            return 8
        if QApplication.instance().property('ciceronLowPower'):
            return 83
        # The drop and its ripple can animate over the last uploaded texture.
        if self.window().property('voiceOverlay'):
            return self.ASSISTANT_CAPTURE_MS
        screen = screen_for_widget(self.window())
        return glass_capture_interval(screen.refreshRate() if screen is not None else 60.0)

    def finish_opening(self):
        self.refresh()
        if self.opening_opacity is not None:
            if self.window().property('voiceOverlay') and self.window().compact_voice:
                # Use the outlined control if this opening never confirmed a frame.
                self.stop()
            else:
                self.present_window()

    def present_window(self):
        self.opening_timer.stop()
        opacity, self.opening_opacity = self.opening_opacity, None
        self.opening_bounds = self.opening_token = None
        if opacity is not None:
            owner = self.window()
            if owner.isVisible():
                self.repaint()
                owner.repaint()
            present = getattr(owner, 'present_material_opening', owner.setWindowOpacity)
            present(opacity)

    def stop(self):
        active = self.timer.isActive() or self.frame is not None or self.ready
        self.deferred_start.stop()
        self.timer.stop()
        if self.capture_hwnd is not None:
            apply_capture_affinity(self.window(), live=False)
            self.capture_hwnd = None
        self.hide()
        self.frame = None
        self.light = None
        self.caption_light = False
        self.pending_tone_since = None
        source, self.capture_source = self.capture_source, None
        self.capture_following = False
        if source is not None:
            source.close()
        self.ready = False
        if active:
            self.on_ready(False)
        self.present_window()

    def refresh(self):
        owner = self.window()
        if owner.isMinimized() or not owner.isVisible():
            self.stop()
            return
        interval = self.capture_interval()
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        source = self.capture_source
        if source is None:
            return
        if source.error is not None:
            self.stop()
            return
        bounds = client_bounds(self.capture_hwnd)
        if self.opening_opacity is not None:
            latest = self.opening_frame(source, bounds)
        else:
            if owner.property('voiceOverlay'):
                # The worker owns the live cadence. Polling its result must
                # never supersede a slow read with another identical request.
                if self.capture_following != interval:
                    source.submit(self.capture_hwnd, interval=interval / 1000)
                    self.capture_following = interval
            else:
                source.submit(self.capture_hwnd)
            latest = source.latest
        if latest is None:
            return
        hwnd, captured, frame = latest
        if hwnd != self.capture_hwnd or captured != bounds:
            return
        if frame is not self.frame:
            changed = self.set_frame(frame, stabilize=True)
            if changed is None:
                return
            if not self.ready or changed:
                self.ready = True
                self.on_ready(True)
            self.update()
            self.present_window()

    def opening_frame(self, source, bounds):
        if bounds is None:
            return None
        if bounds != self.opening_bounds:
            self.opening_bounds = bounds
            self.opening_token = object()
            source.submit(self.capture_hwnd, opening=self.opening_token, deadline=self.opening_deadline)
        result = source.opening_latest
        if result is not None and result[0] is self.opening_token:
            return result[1]
        return None

    def set_frame(self, frame, *, stabilize=False):
        # Keep the visual treatment in step with this captured frame. A stale
        # tone briefly makes dark captures look washed out.
        light = backdrop_is_light(frame, self.light)
        changed = light != self.light
        if stabilize and self.light is not None and changed:
            now = monotonic()
            if self.pending_tone_since is None:
                self.pending_tone_since = now
            if now - self.pending_tone_since < BACKDROP_TONE_SETTLE_SECONDS:
                return None
        self.pending_tone_since = None
        self.frame = frame
        self.texture_dirty = True
        self.light = light
        owner = self.parentWidget()
        if owner is not None and owner.property('voiceOverlay'):
            caption = owner.voice_info
            self.caption_light = backdrop_is_light(
                frame, self.caption_light, sample_height=caption.height() / (2 * max(1, self.height())),
                sample_width=owner.voice_caption.STREAM_WIDTH / max(1, self.width()))
            owner.voice_caption.set_backdrop_light(owner.live and self.caption_light)
        return changed

    def surfaces(self):
        owner = self.window()
        items = []
        for widget in owner.findChildren(QFrame):
            if widget.window() is owner and widget.isVisible() and widget.objectName() in (
                'sidebar', 'card', 'timeCard', 'libraryBanner', 'configurationSection'
            ):
                items.append((widget, .68))
        for widget in owner.findChildren(QPushButton):
            if widget.window() is owner and widget.isVisible():
                active = widget.isDown() or (widget.objectName() != 'effectSwitch' and
                                             (widget.isChecked() or widget.underMouse()))
                items.append((widget, .86 if active else .72))
        for kind in (QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit):
            for widget in owner.findChildren(kind):
                if widget.window() is owner and widget.isVisible() and not widget.property('materialPart'):
                    items.append((widget, .68))
        for widget, material in items:
            area = QRect(widget.mapTo(owner, QPoint()), widget.size())
            clip = area.intersected(owner.rect())
            parent = widget.parentWidget()
            while not clip.isEmpty() and parent is not owner and parent is not None:
                clip = clip.intersected(QRect(parent.mapTo(owner, QPoint()), parent.size()))
                parent = parent.parentWidget()
            if not clip.isEmpty():
                yield area, clip, material

    def draw_quad(self, rectangle):
        x1, y1 = rectangle.x() / self.width(), rectangle.y() / self.height()
        x2 = (rectangle.x() + rectangle.width()) / self.width()
        y2 = (rectangle.y() + rectangle.height()) / self.height()
        GL.glBegin(GL.GL_QUADS)
        for x, y in ((x1, y2), (x2, y2), (x2, y1), (x1, y1)):
            GL.glTexCoord2f(x, y)
            GL.glVertex2f(x * 2 - 1, 1 - y * 2)
        GL.glEnd()

    def paintGL(self):
        if self.error is not None:
            return
        try:
            self.render_glass()
        except GLError as error:
            self.error = str(error)
            QTimer.singleShot(0, self, self.stop)

    def render_glass(self):
        pure = getattr(self, 'pure', False)
        dark = backdrop_is_dark(self.dark, self.light)
        opaque = self.frame is not None and not pure and not self.floating_panel
        base = (0.14 if dark else 0.94) if opaque else 0.0
        GL.glClearColor(base, base, base, float(opaque))
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        if self.frame is None or (self.clear_program if pure else self.program) is None:
            return
        GL.glDisable(GL.GL_BLEND)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.texture)
        width, height = self.frame.width(), self.frame.height()
        frame_changed = self.texture_dirty
        if frame_changed:
            GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
            if self.size_on_gpu == (width, height):
                GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, 0, width, height,
                                  GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, self.frame.constBits())
            else:
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, width, height, 0,
                               GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, self.frame.constBits())
                self.size_on_gpu = (width, height)
            self.texture_dirty = False
        if pure and (frame_changed or not self.mipmapped):
            GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
        if pure != self.mipmapped:
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER,
                               GL.GL_LINEAR_MIPMAP_LINEAR if pure else GL.GL_LINEAR)
            self.mipmapped = pure
        if pure:
            draw_clear_material(self, self.clear_program, self.clear_uniforms, QRectF(self.rect()),
                                (0, 0, 1, 1), (width, height), 19, light=bool(self.light))
            return
        scale_x, scale_y = width / self.width(), height / self.height()
        GL.glUseProgram(self.program)
        GL.glUniform1i(self.uniform['backdrop'], 0)
        GL.glUniform2f(self.uniform['pixels'], width, height)
        GL.glUniform1f(self.uniform['transparency'], self.transparency)
        GL.glUniform1f(self.uniform['floating_panel'], float(self.floating_panel))
        GL.glUniform3f(self.uniform['tint'], *((.105, .105, .105) if dark else (.97, .985, 1.0)))
        GL.glUniform1f(self.uniform['material'], -1.0)
        self.draw_quad(self.rect())
        for surface, clip, material in self.surfaces():
            GL.glUniform4f(self.uniform['surface'], surface.x() * scale_x, surface.y() * scale_y,
                           surface.width() * scale_x, surface.height() * scale_y)
            GL.glUniform1f(self.uniform['material'], material)
            self.draw_quad(clip)
        GL.glUseProgram(0)
