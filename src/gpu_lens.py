"""GPU glass lens for the Windows desktop; the background is never saved."""
import time
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication
from OpenGL import GL
from OpenGL.GL import shaders
from animation_timing import FramePacer, display_period
from lens_capture import LensCapture
from windows_glass import apply_capture_affinity, capture_mode, client_bounds

VERTEX = '''#version 120
varying vec2 uv;
void main() { gl_Position = gl_Vertex; uv = gl_MultiTexCoord0.xy; }
'''
# Inverse optical map, in screen pixels. The lip skips the first strip of
# background, then packs the next strip into a narrow band of glass.
EDGE_OPTICS = '''
float lip_inset(float depth, float width) {
    float t = clamp(depth / width, 0.0, 1.0);
    // The steepest bend is at the silhouette. A nearby line can run along
    // the lip before it is visible across the flatter face of the glass.
    return width * 0.94 * (1.0 - t) * (1.0 - t);
}
'''

# V3 keeps the original refractive background. Change 77's frost is used by V4 and V3 controls.
CLEAR_MODE_LIQUID_GLASS = 1.0
CLEAR_MODE_GAUSSIAN_FROST = 6.0
CLEAR_MODE_GAUSSIAN_BACKGROUND = 7.0
CLEAR_MODE_ASSISTANT_DROP = 8.0
CLEAR_MODE_ASSISTANT_CAPTION = 9.0
CLEAR_MODE_ASSISTANT_STRIP = 10.0
BACKDROP_TONE_SETTLE_SECONDS = .075

FRAGMENT = '''#version 120
uniform sampler2D backdrop;
uniform float pixels;
uniform float body_height;
uniform vec2 interaction;
uniform vec4 surface;
uniform float panel_radius;
uniform float glass_tone;
uniform float clear_mode;
uniform float glass_blur;
uniform float glass_opacity;
uniform float glass_mix;
uniform vec4 provisional;
uniform float elapsed;
uniform vec2 sample_origin;
uniform vec2 sample_scale;
uniform vec2 motion;
uniform vec3 lens_shape;
uniform float appearance;
varying vec2 uv;
''' + EDGE_OPTICS + '''
vec4 assistant_drop(vec2 point, vec2 extent) {
    float inflation = mix(0.68, 1.0, appearance);
    float core = lens_shape.x;
    vec2 p = point / (core * inflation);
    float r = length(p);
    vec2 radial = p / max(r, 0.00001);
    float voice = clamp(motion.x, 0.0, 1.0);
    float phase = elapsed;
    float angle = atan(radial.y, radial.x + 0.00001);
    float radius = 0.63;
    float distance = r - radius;
    float feather = 2.0 / (extent.x * core);
    float face = 1.0 - smoothstep(-feather, feather, distance);
    float wet = 1.0 - smoothstep(radius + 0.10, 0.985, r);
    float wave = 0.0;
    float wave_bend = 0.0;
    if (interaction.x >= 0.0) {
        float progress = interaction.x;
        // A broad crest and trough bend the texture on either side of the
        // advancing front. The last part of the travel dissipates at the edge.
        float front = 0.60 + 1.24 * progress * (1.46 - 0.46 * progress);
        float offset = (length(point) / core - front) / (0.22 + 0.05 * progress);
        float tail = 1.0 - smoothstep(0.83, 0.995, length(point));
        float life = smoothstep(0.0, 0.16, progress) * (1.0 - smoothstep(0.54, 1.0, progress));
        wave = exp(-0.46 * offset * offset) * life * tail;
        wave_bend = 0.33 * offset * wave;
    }
    float coverage = glass_opacity * max(wet, wave) * glass_mix;
    if (coverage <= 0.0) return vec4(0.0);

    // The fold magnifies the desktop inside the drop and compresses it
    // around the contact line. Its displacement falls to zero outside.
    float meniscus = exp(-distance * distance / 0.025);
    float bend = 0.45 * r * face + meniscus * (0.13 + voice * (0.044 + 0.011 * cos(angle - phase)));
    vec2 lookup = vec2(0.5) + 0.5 * (point - radial * core * (bend * wet * inflation + wave_bend));
    vec2 coordinate = sample_origin + lookup * sample_scale;
    vec2 dispersion = radial * sample_scale / extent * (1.45 * meniscus + 0.20 * wave);
    vec3 refracted = vec3(texture2D(backdrop, coordinate + dispersion).r,
                          texture2D(backdrop, coordinate).g,
                          texture2D(backdrop, coordinate - dispersion).b);
    float direction = dot(radial, normalize(vec2(-0.49, -0.87)));
    float lip = exp(-distance * distance / (feather * feather * 3.0));
    float glint = lip * (0.16 + 0.44 * pow(max(direction, 0.0), 3.0));
    vec3 color = refracted * (1.0 - face * (0.14 - 0.08 * direction));
    color = mix(color, vec3(1.0), glint);
    color = clamp(color + 0.12 * wave_bend, 0.0, 1.0);
    return vec4(color * coverage, coverage);
}

void main() {
    bool interface_glass = body_height > 0.0;
    float tall = panel_radius > 0.0 ? body_height : max(body_height, pixels);
    vec2 extent = vec2(pixels, tall);
    vec2 local = (uv - surface.xy) / surface.zw;
    if (clear_mode > 7.5 && clear_mode < 8.5) {
        gl_FragColor = assistant_drop(2.0 * local - vec2(1.0), extent);
        return;
    }
    vec2 relative = (local - vec2(0.5)) * extent;
    float axis = max((tall - pixels) * 0.5, 0.0);
    vec2 spine = vec2(0.0, clamp(relative.y, -axis, axis));
    float diameter = pixels;
    if (panel_radius > 0.0) {
        vec2 limit = extent * 0.5 - panel_radius;
        spine = clamp(relative, -limit, limit);
        diameter = panel_radius * 2.0;
    }
    vec2 p = (relative - spine) * (2.0 / diameter);
    if (!interface_glass) {
        p /= lens_shape.xy;
    }
    float r = length(p);
    vec2 normal = p / max(r, 0.00001);
    if (!interface_glass && lens_shape.z > 0.0) {
        float compression = max(0.70 - lens_shape.x, 0.66 - lens_shape.y);
        vec2 squared = p * p;
        r = mix(r, pow(dot(squared, squared), 0.25), clamp(compression * 2.2, 0.0, 0.7));
    }
    if (interface_glass) {
        float edge = r;
        // Keep the optional perimeter wave off the static glass path.
        if (dot(motion, motion) > 0.0) {
            float reach = length((local - interaction) * extent / diameter);
            float pulse = sin(reach * 3.8 - elapsed * 17.0);
            edge -= (0.12 * pulse + 0.085 * dot(normal, motion)) * min(length(motion), 1.0) * exp(-reach * 0.85);
        }
        bool strip = clear_mode > 9.5;
        if (!strip && edge >= 0.975) {
            gl_FragColor = vec4(0.0);
            return;
        }
        float bevel = smoothstep(0.74, 0.94, edge);
        float coverage = glass_opacity * (1.0 - smoothstep(0.975 - 1.5 / diameter, 0.975, edge));
        float depth = (0.975 - edge) * diameter * 0.5;
        if (clear_mode > 8.5) {
            vec2 coord = sample_origin + local * sample_scale;
            float fade = 1.0;
            vec3 color;
            if (strip) {
                float side = min(local.x, 1.0 - local.x) - 0.125 * local.y;
                fade = smoothstep(0.0, 0.18, side) * (1.0 - smoothstep(0.50, 1.0, local.y));
                if (fade <= 0.0) { gl_FragColor = vec4(0.0); return; }
                // A binomial Gaussian kernel on the existing desktop mip chain.
                vec2 step_uv = sample_scale / extent * 8.75;
                color = vec3(0.0);
                for (int j = -2; j <= 2; ++j) {
                    for (int i = -2; i <= 2; ++i) {
                        vec2 n = abs(vec2(float(i), float(j)));
                        float weight = (n.x < 0.5 ? 6.0 : (n.x < 1.5 ? 4.0 : 1.0))
                                     * (n.y < 0.5 ? 6.0 : (n.y < 1.5 ? 4.0 : 1.0));
                        color += weight * texture2D(backdrop, coord + vec2(float(i), float(j)) * step_uv, 3.3).rgb;
                    }
                }
                color /= 256.0;
                float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
                if (glass_tone > 0.5) {
                    // Lift darker patches enough for dark lettering while retaining the sampled hue.
                    color = 0.60 * color + vec3(0.30 + 0.30 * max(0.0, 1.0 - 1.5 * luma));
                } else {
                    color *= 0.91 / (1.0 + 1.4 * luma);
                    color += vec3(0.025) - vec3(0.006 * luma);
                }
            } else {
                // Only bend the outer edge. Type sits over an undistorted,
                // prefiltered desktop sample throughout the body of the chat.
                coord -= normal * lip_inset(depth, panel_radius * 0.35) * sample_scale / extent;
                vec2 d = (36.0 + 16.0 * glass_blur) * sample_scale / extent;
                color = vec3(0.0);
                for (int j = -1; j <= 1; ++j) {
                    for (int i = -1; i <= 1; ++i) {
                        vec2 n = abs(vec2(float(i), float(j)));
                        float weight = (2.0 - n.x) * (2.0 - n.y);
                        color += weight * texture2D(backdrop, coord + vec2(float(i), float(j)) * d, 5.75 + glass_blur).rgb;
                    }
                }
                color /= 16.0;
                float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
                color = mix(vec3(luma), color, 0.90);
                color = vec3(0.077, 0.082, 0.093) + color * (0.66 / (1.0 + 1.65 * luma));
                float rim = (1.0 - smoothstep(0.5, 1.65, depth));
                float light = 0.11 + 0.14 * max(dot(normal, vec2(-0.45, -0.89)), 0.0);
                color = mix(color, vec3(0.92), rim * light);
            }
            float alpha = (strip ? glass_opacity * fade * 0.97 : coverage) * glass_mix;
            gl_FragColor = vec4(color * alpha, alpha);
            return;
        }
        vec4 fallback = vec4(provisional.rgb * provisional.a, provisional.a) * coverage;
        if (provisional.a > 0.0) {
            // Keep the cold-start fallback neutral and restrained until its
            // first captured frame is ready.
            float rim = 1.0 - smoothstep(0.7, 2.0, depth);
            float rim_tone = provisional.r < 0.5 ? 0.36 : 0.72;
            float alpha = mix(provisional.a, 0.44, rim);
            vec3 color = mix(provisional.rgb, vec3(rim_tone), 0.24 * rim);
            fallback = vec4(color * alpha, alpha) * coverage;
        }
        bool gaussian_background = clear_mode > 6.5;
        bool gaussian_frost = clear_mode > 5.5 && !gaussian_background;
        float outline = 1.0 - smoothstep(0.6, 1.8, depth);
        vec3 outline_ink = vec3(glass_tone > 0.5 ? 0.40 : 0.86);
        vec4 outline_layer = vec4(outline_ink, 1.0) * outline * coverage * 0.48;
        if (clear_mode > 0.5) {
            fallback = outline_layer + fallback * (1.0-outline_layer.a);
        }
        if (glass_mix <= 0.0) {
            gl_FragColor = fallback;
            return;
        }
        vec2 lookup = local;
        if (!gaussian_background && !gaussian_frost)
            lookup -= normal * lip_inset(depth, diameter * 0.35) / extent;
        vec2 coord = sample_origin + clamp(lookup, 0.0, 1.0) * sample_scale;
        if (clear_mode > 1.5) {
            // Prefilter the backdrop before the widely spaced Gaussian taps.
            bool frosted = (clear_mode > 2.5 && clear_mode < 3.5) || gaussian_frost;
            float lod = frosted ? 2.5 : 1.5;
            if (gaussian_background || gaussian_frost) lod = 3.0;
            vec2 d = (gaussian_frost ? 8.0 : (gaussian_background || frosted ? 5.0 : 3.2)) * sample_scale / extent;
            vec3 color = texture2D(backdrop, coord, lod).rgb * 0.25;
            color += (texture2D(backdrop, coord + vec2(d.x, 0.0), lod).rgb
                    + texture2D(backdrop, coord - vec2(d.x, 0.0), lod).rgb
                    + texture2D(backdrop, coord + vec2(0.0, d.y), lod).rgb
                    + texture2D(backdrop, coord - vec2(0.0, d.y), lod).rgb) * 0.125;
            color += (texture2D(backdrop, coord+d, lod).rgb + texture2D(backdrop, coord-d, lod).rgb
                    + texture2D(backdrop, coord+vec2(d.x,-d.y), lod).rgb
                    + texture2D(backdrop, coord+vec2(-d.x,d.y), lod).rgb) * 0.0625;
            float alpha = coverage;
            if (gaussian_background) {
                color = mix(color, vec3(glass_tone > 0.5 ? 0.96 : 0.20), 0.22);
                alpha *= 0.86;
            } else if (gaussian_frost) {
                // Retain the desktop hue while protecting the contrast of the control ink.
                float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
                if (glass_tone > 0.5) {
                    color = mix(color, vec3(0.96), max(0.24, (0.60-luma) / max(0.96-luma, 0.001)));
                } else {
                    color = mix(color * min(1.0, 0.46 / max(luma, 0.001)), vec3(0.20), 0.24);
                }
            } else {
                if (frosted) {
                    color = mix(color, vec3(0.99), 0.62);
                } else if (glass_tone > 0.5) {
                    color = mix(color, vec3(0.82), 0.18);
                    float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
                    // Keep dark control ink legible even on a locally dark patch.
                    color = mix(color, vec3(1.0), max(0.0, (0.57 - luma) / max(1.0 - luma, 0.001)));
                } else {
                    color = mix(color, vec3(0.13), 0.66);
                }
            }
            vec4 frost = vec4(color * alpha, alpha);
            if (gaussian_background) frost = outline_layer + frost * (1.0-outline_layer.a);
            gl_FragColor = mix(fallback, frost, glass_mix);
            return;
        }
        if (clear_mode > 0.5) {
            vec2 pixel = sample_scale / extent;
            vec2 d = pixel * 0.38;
            vec3 color = texture2D(backdrop, coord).rgb * 0.25;
            color += (texture2D(backdrop, coord + vec2(d.x, 0.0)).rgb
                    + texture2D(backdrop, coord - vec2(d.x, 0.0)).rgb
                    + texture2D(backdrop, coord + vec2(0.0, d.y)).rgb
                    + texture2D(backdrop, coord - vec2(0.0, d.y)).rgb) * 0.125;
            color += (texture2D(backdrop, coord+d).rgb + texture2D(backdrop, coord-d).rgb
                    + texture2D(backdrop, coord+vec2(d.x,-d.y)).rgb
                    + texture2D(backdrop, coord+vec2(-d.x,d.y)).rgb) * 0.0625;
            vec2 fringe = pixel * normal * 2.2 * bevel;
            vec2 split = vec2(texture2D(backdrop, coord-fringe).r,
                              texture2D(backdrop, coord+fringe).b);
            color.rb += clamp(split-color.rb, -0.18, 0.18) * bevel;
            float luminance = dot(color, vec3(0.2126, 0.7152, 0.0722));
            float rim = smoothstep(0.975 - 5.2/diameter, 0.975 - 1.5/diameter, edge);
            color = mix(color, vec3(luminance < 0.55 ? 1.0 : 0.0), rim * 0.22);
            float alpha = glass_opacity * (1.0-smoothstep(0.975-1.5/diameter, 0.975, edge));
            vec4 lens = vec4(color*alpha, alpha);
            gl_FragColor = mix(fallback, outline_layer + lens * (1.0-outline_layer.a), glass_mix);
            return;
        }
        float blur = glass_blur + (appearance - 1.0) * 3.0;
        vec3 color = texture2D(backdrop, coord, blur).rgb;
        float luma = dot(color, vec3(0.2126, 0.7152, 0.0722));
        color = glass_tone < 0.5
            ? mix(color * min(1.0, 0.41 / max(luma, 0.001)), vec3(0.15), 0.24)
            : mix(color, vec3(0.92),
                  max(0.0, (0.64 - luma) / max(1.0 - luma, 0.001)) * smoothstep(0.10, 0.45, luma));
        if (bevel > 0.0) {
            vec3 edge_color = texture2D(backdrop, coord).rgb;
            float chroma = max(edge_color.r, max(edge_color.g, edge_color.b))
                         - min(edge_color.r, min(edge_color.g, edge_color.b));
            if (chroma > 0.06) {
                float lobe = 0.55 + 0.45 * (-0.079 * (normal.x*normal.x - normal.y*normal.y)
                                           - 1.994 * normal.x * normal.y);
                vec2 fringe = normal * (bevel * (0.45 + 0.65 * lobe) / extent);
                float red = texture2D(backdrop, sample_origin + clamp(lookup + fringe, 0.0, 1.0) * sample_scale).r;
                float blue = texture2D(backdrop, sample_origin + clamp(lookup - fringe, 0.0, 1.0) * sample_scale).b;
                edge_color.rb = mix(edge_color.rb, vec2(red, blue), 0.44 * smoothstep(0.06, 0.30, chroma));
            }
            color = mix(color, edge_color, bevel * 0.90);
            float light = clamp(0.4 - normal.y * 0.47 - normal.x * 0.22, 0.0, 1.0);
            float reflection = smoothstep(0.79, 0.95, edge);
            color *= 1.0 - reflection * (0.07 + 0.18 * (1.0 - light));
            float glint = smoothstep(0.88, 0.965, edge) * (0.12 + 0.37 * light);
            float rim = smoothstep(0.946, 0.968, edge) * (1.0-smoothstep(0.970, 0.977, edge));
            color = mix(color, vec3(1.0), glint + rim * 0.10);
        }
        float alpha = (1.0 - smoothstep(0.975 - 1.5 / diameter, 0.975, edge)) * glass_opacity;
        gl_FragColor = mix(fallback, vec4(color * alpha, alpha), glass_mix);
        return;
    }
    float angle = r > 0.00001 ? atan(p.y, p.x) : 0.0;
    float energy = min(length(motion), 1.0);
    float lead = dot(normal, motion);
    // The crest travels around the shoulder and dies out when the mouse stops.
    float phase = r * 26.0 - elapsed * 15.0 - lead * 3.0 + sin(angle * 3.0);
    float shoulder = smoothstep(0.46, 0.82, r) * (1.0 - smoothstep(0.91, 1.0, r));
    float wave = sin(phase) * shoulder * energy;
    float edge = r - (0.018 * lead + 0.012 * sin(3.0 * angle - elapsed * 9.0) * energy);
    if (edge >= 0.975) {
        gl_FragColor = vec4(0.0);
        return;
    }
    float bevel = smoothstep(0.74, 0.94, edge);
    vec2 tangent = vec2(-normal.y, normal.x);
    vec2 unit = diameter / extent;
    float depth = (0.975 - edge) * diameter * 0.5;
    float width = diameter * 0.18;
    float body_inset = r * diameter * 0.085 * smoothstep(0.0, width, depth);
    vec2 lookup = local - normal * (body_inset + lip_inset(depth, width)) / extent;
    lookup += normal * (0.018 * wave) * unit;
    lookup += tangent * (cos(phase) * shoulder * energy * 0.014) * unit;
    if (energy > 0.025) {
        vec2 travel = normalize(motion);
        float front = smoothstep(0.28, 0.94, dot(normal, travel));
        float hold = 1.0 - smoothstep(5.0, 7.1, depth);
        float crest = smoothstep(4.6, 5.7, depth) * (1.0 - smoothstep(7.0, 9.0, depth));
        float displacement = (7.2 * hold - 3.4 * crest) * front * smoothstep(0.025, 0.31, energy);
        lookup -= travel * displacement / extent;
    }
    vec2 coord = sample_origin + clamp(lookup, 0.0, 1.0) * sample_scale;
    // Four bilinear taps give a separable, Gaussian-like 3x3 footprint.
    vec2 delta = (0.30 + 0.20 * bevel) * sample_scale / extent;
    vec4 source = 0.25 * (texture2D(backdrop, coord + delta)
                        + texture2D(backdrop, coord - delta)
                        + texture2D(backdrop, coord + vec2(delta.x, -delta.y))
                        + texture2D(backdrop, coord + vec2(-delta.x, delta.y)));
    // The green channel follows refraction; red and blue sample either side near the lip.
    float prism = smoothstep(0.79, 0.935, edge);
    if (prism > 0.0) {
        float lobe = 0.55 + 0.45 * cos(2.0 * angle + 1.65 - lead * 2.0);
        float spread = prism * (1.60 + 1.80 * lobe + 0.65 * energy * max(lead, 0.0));
        vec2 fringe = (normal + tangent * (0.20 * lead)) * (spread / extent);
        float red = texture2D(backdrop, sample_origin + clamp(lookup - fringe, 0.0, 1.0) * sample_scale).r;
        float blue = texture2D(backdrop, sample_origin + clamp(lookup + fringe, 0.0, 1.0) * sample_scale).b;
        vec2 split = vec2(red, blue) - source.rb;
        float strength = 0.44 + lobe * 0.33 + energy * 0.10;
        source.rb += prism * clamp(split * strength, -0.18, 0.18);
    }
    float aa = 1.5 / diameter;
    float mask = 1.0 - smoothstep(0.975-aa, 0.975, edge);
    float light = clamp(0.4 - normal.y * 0.47 - normal.x * 0.22 + 0.25 * wave, 0.0, 1.0);
    float rim = smoothstep(0.946, 0.968, edge) * (1.0-smoothstep(0.970, 0.977, edge));
    vec3 color = mix(source.rgb, vec3(1.0), rim * (0.06 + 0.18 * light));
    color = mix(color, vec3(0.42, 0.93, 0.82), lens_shape.z * (0.035 + 0.15 * bevel * light));
    float alpha = source.a * mask * appearance;
    gl_FragColor = vec4(color * alpha, alpha);
}
'''


def backdrop_is_dark(theme_dark, detected_light):
    """Use the UI theme until the first captured frame supplies its tone."""
    return not detected_light if detected_light is not None else bool(theme_dark)


def pointer_motion(previous, delta, dt, half_life=0.05):
    travel = QPointF(delta) / (dt * 1050)
    speed = (travel.x() ** 2 + travel.y() ** 2) ** 0.5
    if speed > 1:
        travel /= speed
    return previous + (travel - previous) * (1 - 2 ** (-dt / half_life))


def compile_lens():
    program = shaders.compileProgram(shaders.compileShader(VERTEX, GL.GL_VERTEX_SHADER),
                                     shaders.compileShader(FRAGMENT, GL.GL_FRAGMENT_SHADER))
    names = ('backdrop', 'pixels', 'body_height', 'interaction', 'surface', 'panel_radius',
             'glass_tone', 'clear_mode', 'glass_blur', 'glass_opacity', 'sample_origin', 'sample_scale',
             'motion', 'elapsed', 'appearance', 'glass_mix', 'provisional', 'lens_shape')
    return program, {name: GL.glGetUniformLocation(program, name) for name in names}


def make_lens_texture():
    texture = GL.glGenTextures(1)
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    for parameter, value in (
        (GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR),
        (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE),
    ):
        GL.glTexParameteri(GL.GL_TEXTURE_2D, parameter, value)
    return texture


LENS_QUAD = ((-1, -1), (1, -1), (1, 1), (-1, 1))


def draw_lens_quad(vertices=LENS_QUAD):
    GL.glBegin(GL.GL_QUADS)
    for (x, y), (u, v) in zip(vertices, ((0, 1), (1, 1), (1, 0), (0, 0))):
        GL.glTexCoord2f(u, v)
        GL.glVertex2f(x, y)
    GL.glEnd()


def paint_optic(program, uniform, pixel_width, sample_rect, motion, elapsed, vertices, appearance=1.0,
                body_height=0.0, interaction=(0.0, 0.0), panel_radius=0.0,
                surface=(0.0, 0.0, 1.0, 1.0), glass_tone=0.0, glass_blur=0.0, glass_opacity=1.0, clear_mode=0.0,
                glass_mix=1.0, provisional=(0.0, 0.0, 0.0, 0.0), lens_shape=(1.0, 1.0, 0.0)):
    GL.glUseProgram(program)
    GL.glUniform1i(uniform['backdrop'], 0)
    GL.glUniform1f(uniform['pixels'], pixel_width)
    GL.glUniform1f(uniform['body_height'], body_height)
    GL.glUniform2f(uniform['interaction'], *interaction)
    GL.glUniform4f(uniform['surface'], *surface)
    GL.glUniform1f(uniform['panel_radius'], panel_radius)
    GL.glUniform1f(uniform['clear_mode'], clear_mode)
    GL.glUniform1f(uniform['glass_tone'], glass_tone)
    GL.glUniform1f(uniform['glass_blur'], glass_blur)
    GL.glUniform1f(uniform['glass_opacity'], glass_opacity)
    GL.glUniform1f(uniform['glass_mix'], glass_mix)
    GL.glUniform4f(uniform['provisional'], *provisional)
    GL.glUniform2f(uniform['sample_origin'], *sample_rect[:2])
    GL.glUniform2f(uniform['sample_scale'], *sample_rect[2:])
    GL.glUniform2f(uniform['motion'], motion.x(), motion.y())
    GL.glUniform3f(uniform['lens_shape'], *lens_shape)
    GL.glUniform1f(uniform['elapsed'], elapsed)
    GL.glUniform1f(uniform['appearance'], appearance)
    draw_lens_quad(vertices)
    GL.glUseProgram(0)


class DesktopBubble(QOpenGLWidget):
    MARGIN = 40
    TILE_STEP = 16
    def __init__(self, dock_provider=None):
        flags=(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
               Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
               Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None,flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        fmt=QSurfaceFormat(); fmt.setVersion(2,1); fmt.setAlphaBufferSize(8); fmt.setSwapInterval(0); self.setFormat(fmt)
        self.setWindowTitle('Burbuja de Cicerón'); self.setFixedSize(116,116)
        self.frame=None; self.program=None; self.texture=None; self.gl_error=None; self.frame_dirty=False; self.texture_size=None; self.started=time.monotonic()
        self.dock_provider = dock_provider
        self.surface_patches = []
        self.last_surface_grab = 0.0
        self.frame_origin = QPoint()
        self.worker = None
        self.capture_source = object()
        self.native_frame = None
        self.last_native_sample = (0.0, 0.0)
        self.last_request = None
        self.renderer = ''
        self.capture_error = None
        self.capture_retry_at = 0.0
        self.motion = QPointF()
        self.lens_shape = (1.0, 1.0, 0.0)
        self.previous_tick = 0.0
        self.pacing = FramePacer()
        self.timer=QTimer(self, interval=17, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    def initializeGL(self):
        try:
            self.renderer = GL.glGetString(GL.GL_RENDERER).decode(errors='replace')
            self.program, self.uniform = self.compile_effect()
            self.texture = make_lens_texture()
        except Exception as e: self.gl_error=str(e)

    def compile_effect(self):
        return compile_lens()

    def start(self):
        self.follow_cursor(); self.show()
        if not self.isValid() or self.gl_error:
            reason=self.gl_error or 'No se pudo iniciar la aceleración gráfica.'
            self.close(); raise RuntimeError(reason)
        self.update_capture_mode()
        if not self.isVisible():
            raise RuntimeError('Windows no permitió separar el fondo de la lente.')
        self.raise_()

    def follow_cursor(self, pointer=None):
        if pointer is None:
            pointer = QCursor.pos()
        pos=pointer-QPoint(self.width()//2,self.height()//2)
        if pos!=self.pos(): self.move(pos)

    def tick(self):
        previous_position = self.pos()
        pointer = QCursor.pos()
        self.follow_cursor(pointer)
        if not self.has_refractive_surface():
            if self.worker is not None and self.last_request is not None:
                self.worker.submit(None)
                self.last_request = None
            self.pacing.reset()
            if self.timer.interval() != 32:
                self.timer.setInterval(32)
            return
        screen = QApplication.screenAt(pointer)
        if screen is None:
            return
        interval = display_period(screen)
        if QApplication.instance().property('ciceronLowPower'):
            interval = max(interval, 1 / 30)
        now = time.perf_counter()
        timer_ms = self.pacing.next_interval(interval, now)
        if self.timer.interval() != timer_ms:
            self.timer.setInterval(timer_ms)

        dt = min(0.1, max(0.001, now - self.previous_tick))
        self.previous_tick = now
        was_moving = self.motion.manhattanLength() > 0.01
        self.motion = pointer_motion(self.motion, self.pos() - previous_position, dt)
        self.update_surface_patches(now)
        self.select_capture()
        if self.worker is not None:
            request = self.capture_request(screen, interval)
            if request != self.last_request:
                self.worker.submit(request)
                self.last_request = request
            if self.worker.error is not None:
                self.capture_error = self.worker.error
                self.stop_capture_worker()
                self.capture_retry_at = now + 1.0
            else:
                latest = self.worker.latest
                if latest is not None and latest is not self.native_frame and self.tile_covers_window(latest):
                    self.native_frame = latest
                    self.capture_error = None
                    (x, y, dpr), size, _, _ = latest
                    self.last_native_sample = ((self.x() - x) * dpr / size,
                                               (self.y() - y) * dpr / size)
                    self.frame_dirty = True
        if self.native_frame is not None and (
                self.frame_dirty or was_moving or previous_position != self.pos()):
            self.update()

    def has_refractive_surface(self):
        return True

    def select_capture(self):
        dock = self.dock_provider() if self.dock_provider is not None else None
        source = dock.backdrop if dock is not None else None
        if source is not None and source.closed.is_set():
            source = None
        if self.capture_source is source and (self.worker is not None or time.monotonic() < self.capture_retry_at):
            return
        self.stop_capture_worker()
        self.capture_source = source
        self.last_request = None
        try:
            self.worker = source.lens_reader() if source is not None else LensCapture()
        except (ImportError, OSError, RuntimeError) as error:
            self.capture_error = str(error)
            self.capture_retry_at = time.monotonic() + 1.0

    def stop_capture_worker(self):
        if self.worker is None:
            return
        self.worker.close()
        self.worker = None
        dock = self.dock_provider() if self.dock_provider is not None else None
        if dock is not None and self.capture_source is dock.backdrop:
            dock.schedule_idle_capture()

    def capture_request(self, screen, interval):
        tile = self.geometry().adjusted(-self.MARGIN, -self.MARGIN, self.MARGIN, self.MARGIN)
        step = self.TILE_STEP
        tile.moveTopLeft(QPoint(tile.x() // step * step, tile.y() // step * step))
        scale = screen.devicePixelRatio()
        origin = (tile.x(), tile.y(), scale)
        if self.last_request is not None and self.last_request[0] == origin and self.last_request[2] == interval:
            return self.last_request
        size = round(tile.width() * scale)
        regions = []
        for monitor in QApplication.screens():
            geometry = monitor.geometry()
            area = tile.intersected(geometry)
            if area.isEmpty():
                continue
            dpr = monitor.devicePixelRatio()
            x, y = area.x() - geometry.x(), area.y() - geometry.y()
            bounds = (round(x * dpr), round(y * dpr),
                      round((x + area.width()) * dpr), round((y + area.height()) * dpr))
            x, y = area.x() - tile.x(), area.y() - tile.y()
            left, top = round(x * scale), round(y * scale)
            target = (left, top, round((x + area.width()) * scale) - left,
                      round((y + area.height()) * scale) - top)
            regions.append((monitor.name().casefold(), bounds, target))
        client = client_bounds(int(self.winId()))
        physical = (client[0] + round((tile.x()-self.x()) * scale),
                    client[1] + round((tile.y()-self.y()) * scale)) if client is not None else None
        return origin, size, interval, tuple(regions), physical

    def tile_covers_window(self, frame):
        (x, y, scale), size, _, _ = frame
        return (0 <= self.x() - x <= size / scale - self.width() + .5 and
                0 <= self.y() - y <= size / scale - self.height() + .5)

    def update_surface_patches(self, now):
        if self.dock_provider is None:
            return
        dock = self.dock_provider()
        windows = dock.excluded_glass_windows() if dock is not None else ()
        lens = self.geometry()
        if not any(window.geometry().intersects(lens) for window in windows):
            if self.surface_patches:
                self.surface_patches = []
                self.frame_dirty = True
            self.last_surface_grab = 0.0
            return
        if now - self.last_surface_grab < 1 / 20:
            return
        self.last_surface_grab = now
        padding = self.MARGIN + self.TILE_STEP
        tile = lens.adjusted(-padding, -padding, padding, padding)
        patches = []
        for window in windows:
            area = tile.intersected(window.geometry())
            if not area.isEmpty():
                image = dock.lens_snapshot(window, area)
                if not image.isNull():
                    patches.append((area.topLeft(), image))
        self.surface_patches = patches
        self.frame_dirty = True

    def update_capture_mode(self):
        if not self.isVisible():
            return
        if capture_mode():
            self.timer.stop()
            self.pacing.reset()
            self.stop_capture_worker()
            self.capture_source = object()
            apply_capture_affinity(self, live=False)
            self.update()
            return
        if not apply_capture_affinity(self, live=True):
            self.close()
            return
        self.native_frame = None
        self.timer.start()

    def paintGL(self):
        GL.glClearColor(0,0,0,0); GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        if self.gl_error or self.program is None or not self.has_refractive_surface():
            return
        origin_x, origin_y, scale = 0.0, 0.0, 1.0
        if self.frame is not None:
            width, height = self.frame.width(), self.frame.height()
            pixel_format = GL.GL_RGBA
            pixels = self.frame.constBits()
            position, dpr = self.frame_origin, self.frame.devicePixelRatio()
        elif self.native_frame is not None:
            (x, y, dpr), width, pixels, _ = self.native_frame
            height = width
            if self.tile_covers_window(self.native_frame):
                self.last_native_sample = ((self.x() - x) * dpr / width,
                                           (self.y() - y) * dpr / height)
            origin_x, origin_y = self.last_native_sample
            scale = self.width() * dpr / width
            pixel_format = GL.GL_BGRA
            position = QPoint(x, y)
        else:
            if capture_mode():
                self.paint_capture_preview()
            return
        GL.glDisable(GL.GL_BLEND); GL.glBindTexture(GL.GL_TEXTURE_2D,self.texture)
        if self.frame_dirty:
            if self.surface_patches:
                if self.frame is not None:
                    composed = self.frame.copy()
                else:
                    composed = QImage(pixels.data, width, height, width * 4,
                                      QImage.Format.Format_RGB32).copy()
                    composed.setDevicePixelRatio(dpr)
                painter = QPainter(composed)
                for origin, patch in self.surface_patches:
                    painter.drawImage(origin - position, patch)
                painter.end()
                pixels = composed.constBits()
            GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT,1)
            size=(width,height)
            if self.texture_size != size:
                GL.glTexImage2D(GL.GL_TEXTURE_2D,0,GL.GL_RGBA,width,height,0,pixel_format,GL.GL_UNSIGNED_BYTE,pixels); self.texture_size=size
            else:
                GL.glTexSubImage2D(GL.GL_TEXTURE_2D,0,0,0,width,height,pixel_format,GL.GL_UNSIGNED_BYTE,pixels)
            self.frame_dirty=False
        self.draw_effect(width * scale, (origin_x, origin_y, scale, scale))

    def paint_capture_preview(self):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor(230, 240, 255, 200))
            painter.setBrush(QColor(112, 143, 182, 130))
            radius_x = (self.width() / 2 - 2) * self.lens_shape[0]
            radius_y = (self.height() / 2 - 2) * self.lens_shape[1]
            painter.drawEllipse(QRectF(self.width() / 2 - radius_x, self.height() / 2 - radius_y,
                                       2 * radius_x, 2 * radius_y))

    def draw_effect(self, pixel_width, sample_rect):
        paint_optic(self.program, self.uniform, pixel_width, sample_rect, self.motion,
                    time.monotonic() - self.started, LENS_QUAD,
                    lens_shape=self.lens_shape)

    def closeEvent(self,event):
        self.timer.stop()
        self.stop_capture_worker()
        self.frame = None
        self.native_frame = None
        if self.isValid():
            self.makeCurrent()
            if self.texture is not None: GL.glDeleteTextures([self.texture]); self.texture=None
            if self.program is not None: GL.glDeleteProgram(self.program); self.program=None
            self.doneCurrent()
        super().closeEvent(event)


def check_desktop_lens(app):
    """Return the active renderer and whether native capture delivers a frame."""
    lens = DesktopBubble()
    try:
        lens.start()
        result = {}

        def finish():
            worker = lens.worker
            result.update(
                renderer=lens.renderer,
                native_capture=worker is not None and worker.latest is not None,
                error=lens.capture_error or (worker.error if worker else None),
                backend=worker.backend if worker else None,
            )
            app.exit()

        QTimer.singleShot(4200, finish)
        app.exec()
        return result
    finally:
        lens.close()
