"""Measure the OpenGL material over black and white desktop pixels."""
from ctypes import POINTER, byref, sizeof, wintypes
import importlib.machinery
import importlib.util
from itertools import product
from math import floor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette, QPixmap, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QStyleOptionButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from window_glass import FRAGMENT, GlassBackdrop, glass_capture_interval, glass_text_rect
from animation_timing import DisplayAnimation
from center_ui import (AppCardIdentity, clear_styles, LibraryBanner, PreferenceBox, static_panel_title, stylesheet)
from edge_dock import EdgeDock, tool_icon
from gpu_lens import backdrop_is_dark
from visual_playground import EffectSwitch
from windows_glass import (CapturePrivacy, MonitorWorkArea, backdrop_is_light, bind, client_bounds, get_monitor_info,
                           monitor_from_window, user)

checkbox_source = Path(__file__).resolve().parents[1] / 'src' / 'ciceron.pyw'
checkbox_loader = importlib.machinery.SourceFileLoader('contrast_ciceron', str(checkbox_source))
checkbox_spec = importlib.util.spec_from_loader(checkbox_loader.name, checkbox_loader)
checkbox_module = importlib.util.module_from_spec(checkbox_spec)
checkbox_loader.exec_module(checkbox_module)
ClearCheckBox = checkbox_module.ClearCheckBox


def luminance(color):
    values = [channel / 12.92 if channel <= 0.04045 else ((channel + .055) / 1.055) ** 2.4
              for channel in (color.redF(), color.greenF(), color.blueF())]
    return sum(weight * channel for weight, channel in zip((.2126, .7152, .0722), values))


def contrast(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def sample_rgba(image, point, scale):
    # Framebuffer samples are at pixel centers, including on fractional-scale screens.
    x, y = point.x() * scale - .5, point.y() * scale - .5
    left, top = floor(x), floor(y)
    dx, dy = x - left, y - top
    pixels = [image.pixelColor(left + col, top + row).getRgb()
              for row, col in product(range(2), repeat=2)]
    weights = ((1 - dx) * (1 - dy), dx * (1 - dy), (1 - dx) * dy, dx * dy)
    return tuple(sum(value * weight for value, weight in zip(channel, weights))
                 for channel in zip(*pixels))


tone_sample = QImage(10, 10, QImage.Format.Format_RGB32)
tone_sample.fill(QColor('white'))
assert backdrop_is_light(tone_sample, None)
tone_sample.fill(QColor('black'))
assert not backdrop_is_light(tone_sample, True)
tone_sample.fill(QColor('#808080'))
assert backdrop_is_light(tone_sample, True) and not backdrop_is_light(tone_sample, False)
assert backdrop_is_dark(True, None) and not backdrop_is_dark(False, None)
assert not backdrop_is_dark(True, True) and backdrop_is_dark(False, False)

# Cambio 88: match the screen cadence and keep static glass from pulsing in time.
assert [glass_capture_interval(rate) for rate in (30, 60, 144)] == [33, 17, 17]
assert 'uniform float elapsed;' not in FRAGMENT and 'near_pointer' not in FRAGMENT

app = QApplication([])
window = QWidget()
samples = []
monitor_rate = 144
animation = DisplayAnimation(window, samples.append, 40, QEasingCurve.Type.Linear)
with patch('animation_timing.screen_for_widget', side_effect=lambda _: SimpleNamespace(refreshRate=lambda: monitor_rate)), \
        patch('animation_timing.time.perf_counter', return_value=1.0) as clock:
    animation.start(0.0, 1.0)
    assert animation.timer.interval() == 7
    clock.return_value += 1 / 144
    animation.advance()
    assert 0 < samples[-1] < .25
    monitor_rate = 240
    clock.return_value += 1 / 144
    animation.advance()
    assert animation.timer.interval() == 4
    clock.return_value += .1
    animation.advance()
    assert samples[-1] == 1.0 and not animation.running and not animation.timer.isActive()

screen = app.primaryScreen()
transient = QWidget()
transient.show()
transient_animation = DisplayAnimation(transient, lambda _: None, 40, QEasingCurve.Type.Linear)
transient_animation.start(0.0, 1.0)
transient_animation.stop()
transient.deleteLater()
app.sendPostedEvents(transient, QEvent.Type.DeferredDelete)
assert isValid(screen) and app.primaryScreen() is screen

window.resize(360, 250)
layer = GlassBackdrop(window, lambda _: None)
assert layer.timer.timerType() == Qt.TimerType.PreciseTimer
layer.setGeometry(window.rect())
card = QFrame(window)
card.setObjectName('card')
card.setGeometry(20, 80, 320, 134)
button = QPushButton('Control activo', card)
button.setGeometry(65, 24, 190, 45)
button.setCheckable(True)
button.setChecked(True)
window.show()
layer.show()
layer.lower()
app.processEvents()
assert layer.isValid() and not layer.error, layer.error
window.resize(362, 252)
assert layer.geometry() == window.rect() and not layer.timer.isActive()
window.resize(360, 250)

source = QImage(360, 250, QImage.Format.Format_RGBA8888)
source.fill(QColor('#000000'))
painter = QPainter(source)
painter.fillRect(180, 0, 180, 250, QColor('#ffffff'))
painter.end()
layer.frame = source
layer.texture_dirty = True
minimum = 99.0
for dark in (False, True):
    layer.dark = dark
    description = QColor('#e0e7f5' if dark else '#35415a')
    active = QColor('#cfdeff' if dark else '#183f82')
    for clarity in (-.18, 0.0, .20):
        layer.transparency = clarity
        result = layer.grabFramebuffer()
        assert not result.isNull()

        def sample(x, y):
            return result.pixelColor(round(x * result.width() / 360),
                                     round(y * result.height() / 250))

        for x in (130, 230):
            for y, foreground in ((45, description), (180, description), (127, active)):
                ratio = contrast(foreground, sample(x, y))
                minimum = min(minimum, ratio)
                assert ratio >= 4.5, (dark, clarity, x, y, ratio)
        assert sample(130, 45) != sample(230, 45), 'Se perdió la transmisión del fondo.'

# Cross the straight upper edge of the window and of a card beneath it.
layer.dark = False
layer.transparency = 0
for top in (0, card.y()):
    readings = []
    for penetration in (0, 3, 15):
        source.fill(QColor('white'))
        painter = QPainter(source)
        painter.fillRect(0, top - 20, source.width(), 20 + penetration, QColor('black'))
        painter.end()
        layer.texture_dirty = True
        result = layer.grabFramebuffer()
        readings.append(sample(60, top + 2).green())
    assert abs(readings[1] - readings[0]) < 5, (top, readings)
    assert readings[0] - readings[2] > 60, (top, readings)
# V4 uses a translucent Gaussian background with stronger frost on controls.
layer.pure = True
for x in range(source.width()):
    shade = QColor('white' if x % 16 < 8 else 'black')
    for y in range(source.height()):
        source.setPixelColor(x, y, shade)
layer.texture_dirty = True

app.setProperty('ciceronUIVersion', 'v4')
result = layer.grabFramebuffer()
def variation(y):
    values = [sample(x, y).green() for x in range(130, 155)]
    return max(values) - min(values)
v4_background_variation = variation(45)
assert 190 <= sample(140, 45).alpha() <= 220, 'La superficie V4 debe dejar ver parte del fondo.'
assert variation(127) < v4_background_variation * .65, 'El Gaussian blur más fuerte debe estar en el control V4.'

app.setProperty('ciceronUIVersion', 'v3')
layer.texture_dirty = True
result = layer.grabFramebuffer()
v3_background_variation = variation(45)
assert v3_background_variation > v4_background_variation, 'V3 debe conservar Liquid Glass en el fondo.'
assert variation(127) < v3_background_variation * .65, 'Falta el Gaussian blur en el botón V3.'
window.setProperty('frostControls', True)
result = layer.grabFramebuffer()
assert variation(127) < v3_background_variation * .65, 'Los controles V3 deben mantener Gaussian blur.'
source.fill(QColor('black'))
layer.texture_dirty = True
result = layer.grabFramebuffer()
assert sample(140, 45).lightness() < 120, 'La base Liquid Glass V3 debe conservar el fondo oscuro.'
assert sample(140, 2).lightness() > 20, 'Falta el borde óptico de V3 sobre negro.'
over_black = sample(140, 127)
assert contrast(QColor('#f0f2f6'), over_black) >= 4.5, 'La tinta clara de V3 debe contrastar sobre el control oscuro.'
source.fill(QColor('white'))
layer.texture_dirty = True
result = layer.grabFramebuffer()
assert sample(140, 127).lightness() > over_black.lightness() + 50
corner = button.mapTo(window, QPoint(0, 0))
with_button = sample(corner.x(), corner.y())
button.hide()
result = layer.grabFramebuffer()
assert with_button == sample(corner.x(), corner.y()), 'La esquina transparente borra el vidrio de base.'
button.show()
label = QLabel('Texto sobre el vidrio', window)
label.setGeometry(125, 33, 180, 24)
label.show()
checkbox = QCheckBox('Opción', window)
checkbox.setGeometry(125, 61, 130, 22)
checkbox.show()
checkbox_text = glass_text_rect(checkbox)
assert not checkbox_text.isEmpty() and checkbox_text.left() > 0
text_rect = label.fontMetrics().boundingRect(label.contentsRect(), label.alignment().value, label.text())
surface = glass_text_rect(label)
assert surface == text_rect.adjusted(-12, -8, 12, 8)
position = label.mapTo(window, surface.center())
result = layer.grabFramebuffer()
assert contrast(QColor('white'), sample(position.x(), position.y())) >= 4.5
assert sample(position.x(), label.y() + surface.top() + 4).lightness() < 220
assert sample(position.x(), 22).lightness() > 220
painter = QPainter(source)
for x in range(source.width()):
    shade = QColor('white' if x % 16 < 8 else 'black')
    painter.fillRect(x, 0, 1, source.height(), shade)
painter.end()
layer.texture_dirty = True
result = layer.grabFramebuffer()
assert variation(position.y()) < variation(22) * .65, 'Falta el desenfoque tras el texto.'
label.hide()
checkbox.hide()
title = static_panel_title('Bloqueo web')
title.setParent(window)
title.setGeometry(80, 210, 190, 45)
original_tone = layer.light
for version in ('v3', 'v4'):
    app.setProperty('ciceronUIVersion', version)
    for tone in ('black', 'white'):
        source.fill(QColor(tone))
        layer.set_frame(source.copy())
        title.hide()
        result = layer.grabFramebuffer()
        title_center = title.geometry().center()
        bare = sample(title_center.x(), title_center.y())
        title.show()
        result = layer.grabFramebuffer()
        assert sample(title_center.x(), title_center.y()) == bare
        label.show()
        result = layer.grabFramebuffer()
        frosted = sample(position.x(), position.y())
        ink = QColor('#252a32' if layer.light else '#f0f2f6')
        assert contrast(ink, frosted) >= 4.5
        label.hide()
title.hide()
app.setProperty('ciceronUIVersion', 'v3')
layer.set_frame(source)
layer.light = original_tone
for version in ('v3', 'v4'):
    app.setProperty('ciceronUIVersion', version)
    colored = source.copy()
    colored.fill(QColor('#e8e8e8'))
    painter = QPainter(colored)
    painter.fillRect(124, 0, 12, colored.height(), QColor('#6698cb'))
    painter.end()
    layer.set_frame(colored)
    result = layer.grabFramebuffer()
    y = 45 if version == 'v4' else 128
    tint = sample(130, y)
    softened = sample(138, y)
    assert tint.blue() - tint.red() > 12, (version, tint.name())
    assert 0 < softened.blue() - softened.red() < tint.blue() - tint.red(), (version, softened.name())
    if version == 'v4':
        edge_pixels = [result.pixelColor(round(220 * result.width() / 360), y)
                       for y in range(round(5 * result.height() / 250))]
        assert any(pixel.alpha() >= 64 and pixel.lightness() < sample(220, 18).lightness() - 12
                   for pixel in edge_pixels), 'Falta el contorno V4 con captura activa.'
app.setProperty('ciceronUIVersion', 'v3')
layer.set_frame(source)
layer.light = original_tone
icon = QPixmap(30, 30)
icon.fill(QColor('#6754a5'))
identity = AppCardIdentity(QIcon(icon), QLabel('Happy Birthday'), QLabel('Agenda de cumpleaños'))
identity.setParent(window)
identity.setGeometry(60, 38, 242, 63)
identity.show()
app.processEvents()
source.fill(QColor('white'))
layer.texture_dirty = True
result = layer.grabFramebuffer()
for widget in identity.findChildren(QLabel):
    point = widget.mapTo(window, widget.rect().center())
    assert contrast(QColor('white'), sample(point.x(), point.y())) >= 4.5
assert sample(180, 25).lightness() > 220, 'Liquid Glass V3 debe reflejar correctamente el fondo claro.'

# Frosted controls must take their ink from the detected desktop tone.
dark_frost_style = clear_styles(frost_controls=True, live_controls=True)
light_frost_style = clear_styles(light=True, frost_controls=True, live_controls=True)
assert 'color: #ffffff; placeholder-text-color: #dadada;' in dark_frost_style
assert 'color: #202731; placeholder-text-color: #4a5564;' in light_frost_style
assert 'color: #f0f2f6;' in dark_frost_style and 'color: #252a32;' in light_frost_style


def verify_banner(version, dark, light):
    root = QWidget()
    root.setObjectName('liveWindow')
    root.resize(360, 116)
    banner = LibraryBanner(root)
    banner.setGeometry(root.rect())
    banner.glass = version != 'v1'
    layout = QVBoxLayout(banner)
    layout.setContentsMargins(14, 9, 14, 10)
    layout.setSpacing(2)
    title = QLabel('Mis aplicaciones')
    title.setObjectName('heroTitle')
    detail = QLabel('Importar aplicaciones')
    detail.setObjectName('heroDetail')
    layout.addWidget(title)
    layout.addWidget(detail)
    layout.addStretch()
    actions = QHBoxLayout()
    import_button = QPushButton('Importar aplicaciones')
    import_button.setObjectName('heroAction')
    actions.addWidget(import_button)
    actions.addStretch()
    search_button = QPushButton()
    search_button.setObjectName('heroAction')
    search_button.setAccessibleName('Buscar aplicaciones')
    search_button.setIcon(tool_icon('search', light_background=True))
    actions.addWidget(search_button)
    layout.addLayout(actions)

    monochrome = version == 'v1'
    glass = not monochrome
    appearance = stylesheet(dark, glass, monochrome)
    if version in ('v3', 'v4'):
        appearance += clear_styles('QWidget#liveWindow', light=light, live_controls=True)
    root.setStyleSheet(appearance)
    root.show()
    app.processEvents()

    if version in ('v3', 'v4'):
        assert title.palette().color(QPalette.ColorRole.WindowText).name() == '#ffffff'
        assert detail.palette().color(QPalette.ColorRole.WindowText).name() == '#e3eaff'
        assert import_button.palette().color(QPalette.ColorRole.ButtonText).name() == '#ffffff'

    children = (title, detail, import_button, search_button)
    geometries = [widget.geometry() for widget in children]
    for widget in children:
        widget.hide()
    app.processEvents()
    background = banner.grab().toImage()
    for widget, geometry in zip(children, geometries):
        widget.setGeometry(geometry)
        widget.show()
    app.processEvents()
    rendered = banner.grab().toImage()
    scale = background.devicePixelRatio()

    # Compare ink against the rendered banner pixels beneath the actual glyphs.
    for label, minimum in ((title, 3.0), (detail, 4.5)):
        rect = label.geometry()
        x1, x2 = round(rect.left() * scale), round(rect.right() * scale)
        y1, y2 = round(rect.top() * scale), round(rect.bottom() * scale)
        ink = label.palette().color(QPalette.ColorRole.WindowText)
        ratios = []
        for y in range(max(0, y1), min(background.height(), y2 + 1)):
            for x in range(max(0, x1), min(background.width(), x2 + 1)):
                under = background.pixelColor(x, y)
                over = rendered.pixelColor(x, y)
                delta = sum(abs(a - b) for a, b in zip(
                    (under.red(), under.green(), under.blue()),
                    (over.red(), over.green(), over.blue())))
                if delta > 18:
                    ratios.append(contrast(ink, under))
        assert ratios, (version, dark, light, label.text())
        ratios.sort()
        assert ratios[len(ratios) // 20] >= minimum, (
            version, dark, light, label.text(), ratios[len(ratios) // 20])

    # The search glyph is the sole dark icon in the bright, right-side banner
    # highlight. Measure its foreground against the unoccluded painted banner.
    icon = search_button.icon().pixmap(search_button.iconSize()).toImage()
    center = search_button.mapTo(banner, QPoint(search_button.width() // 2,
                                                search_button.height() // 2))
    ratios = []
    icon_scale = icon.devicePixelRatio()
    logical_width, logical_height = icon.width() / icon_scale, icon.height() / icon_scale
    for y in range(icon.height()):
        for x in range(icon.width()):
            ink = icon.pixelColor(x, y)
            if ink.alpha() <= 128:
                continue
            bx = round((center.x() - logical_width / 2 + x / icon_scale) * scale)
            by = round((center.y() - logical_height / 2 + y / icon_scale) * scale)
            ratios.append(contrast(ink, background.pixelColor(bx, by)))
    assert ratios and min(ratios) >= 4.5, (version, dark, light, min(ratios))
    root.close()


for ui_version in ('v1', 'v2', 'v3', 'v4'):
    for dark in (False, True):
        for light in (False, True):
            verify_banner(ui_version, dark, light)


def verify_checkbox(version, dark, light):
    root = QWidget()
    root.setObjectName('liveWindow')
    root.resize(280, 56)
    checkbox = ClearCheckBox('Elegir una hora', root)
    checkbox.setGeometry(12, 12, 256, 32)
    monochrome = version == 'v1'
    appearance = stylesheet(dark, not monochrome, monochrome)
    if version in ('v3', 'v4'):
        appearance += clear_styles('QWidget#liveWindow', light=light, live_controls=True)
    light_surface = (version == 'v1' or
                     (version in ('v3', 'v4') and light) or
                     (version == 'v2' and not dark))
    surface = '#f0f4fc' if light_surface else '#242424'
    appearance += f'\nQWidget#liveWindow {{ background-color: {surface}; }}'
    root.setStyleSheet(appearance)
    root.show()
    app.processEvents()
    indicator, text_rect = checkbox.content_geometry()
    assert root.rect().contains(checkbox.geometry())
    assert checkbox.contentsRect().contains(indicator)
    assert abs(indicator.center().y() - checkbox.contentsRect().center().y()) <= 1
    assert abs(text_rect.center().y() - indicator.center().y()) <= 1

    def verify_text(minimum):
        checkbox.hide()
        app.processEvents()
        background = root.grab().toImage()
        checkbox.show()
        app.processEvents()
        rendered = root.grab().toImage()
        scale = background.devicePixelRatio()
        rect = text_rect.translated(checkbox.pos())
        option = QStyleOptionButton()
        checkbox.initStyleOption(option)
        group = (QPalette.ColorGroup.Active if checkbox.isEnabled() and checkbox.isActiveWindow() else
                 QPalette.ColorGroup.Inactive if checkbox.isEnabled() else QPalette.ColorGroup.Disabled)
        ink = option.palette.color(group, QPalette.ColorRole.WindowText)
        assert ink == checkbox.palette().color(group, QPalette.ColorRole.WindowText)
        ratios = []
        for y in range(round(rect.top() * scale), round((rect.bottom() + 1) * scale)):
            for x in range(round(rect.left() * scale), round((rect.right() + 1) * scale)):
                under = background.pixelColor(x, y)
                over = rendered.pixelColor(x, y)
                delta = sum(abs(a - b) for a, b in zip(
                    (under.red(), under.green(), under.blue()),
                    (over.red(), over.green(), over.blue())))
                if delta > 18:
                    ratios.append(contrast(ink, under))
        assert ratios, (version, dark, light, 'checkbox text not rendered')
        ratios.sort()
        assert ratios[len(ratios) // 20] >= minimum, (
            version, dark, light, ink.name(), ratios[len(ratios) // 20])

    verify_text(4.5)
    checkbox.setEnabled(False)
    verify_text(3.0)
    checkbox.setEnabled(True)
    checkbox.setChecked(False)
    app.processEvents()
    unchecked = checkbox.grab().toImage()
    checkbox.setChecked(True)
    app.processEvents()
    checked = checkbox.grab().toImage()
    scale = checked.devicePixelRatio()
    indicator = checkbox.content_geometry()[0]
    changed = 0
    for y in range(round(indicator.top() * scale), round((indicator.bottom() + 1) * scale)):
        for x in range(round(indicator.left() * scale), round((indicator.right() + 1) * scale)):
            first, second = unchecked.pixelColor(x, y), checked.pixelColor(x, y)
            if sum(abs(a - b) for a, b in zip(
                    (first.red(), first.green(), first.blue()),
                    (second.red(), second.green(), second.blue()))) > 18:
                changed += 1
    assert changed >= 4, (version, dark, light, 'checked indicator not rendered')
    option = QStyleOptionButton()
    checkbox.initStyleOption(option)
    group = (QPalette.ColorGroup.Active if checkbox.isActiveWindow() else QPalette.ColorGroup.Inactive)
    assert contrast(option.palette.color(group, QPalette.ColorRole.HighlightedText),
                    option.palette.color(group, QPalette.ColorRole.Highlight)) >= 3.0
    root.close()


for version in ('v1', 'v2', 'v3', 'v4'):
    for dark in (False, True):
        for light in ((False, True) if version in ('v3', 'v4') else (False,)):
            verify_checkbox(version, dark, light)

# The custom combo arrow must use the post-QSS text tint, including the disabled
# palette group, rather than a stale system ButtonText color.
from center_ui import CENTER_TAB_HORIZONTAL_PADDING, CENTER_TAB_RADIUS, CENTER_TAB_VERTICAL_PADDING
from PySide6.QtWidgets import QStyleOptionComboBox
for version in ('v1', 'v2', 'v3', 'v4'):
    root = QWidget()
    root.setObjectName('liveWindow')
    combo = PreferenceBox()
    combo.addItem('Versión')
    root_layout = QVBoxLayout(root)
    root_layout.addWidget(combo)
    monochrome = version == 'v1'
    appearance = stylesheet(False, not monochrome, monochrome)
    if version in ('v3', 'v4'):
        appearance += clear_styles('QWidget#liveWindow', light=True, live_controls=True)
    root.setStyleSheet(appearance)
    root.show()
    app.processEvents()
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    group = QPalette.ColorGroup.Active
    expected = option.palette.color(group, QPalette.ColorRole.ButtonText)
    image = combo.grab().toImage()
    scale = image.devicePixelRatio()
    center_x, center_y = round((combo.width() - 14) * scale), round(combo.height() / 2 * scale)
    arrow_pixels = [image.pixelColor(x, y)
                    for y in range(max(0, center_y - round(5 * scale)),
                                   min(image.height(), center_y + round(5 * scale) + 1))
                    for x in range(max(0, center_x - round(6 * scale)),
                                   min(image.width(), center_x + round(6 * scale) + 1))]
    assert any(max(abs(actual.red() - expected.red()), abs(actual.green() - expected.green()),
                   abs(actual.blue() - expected.blue())) < 10 for actual in arrow_pixels), version
    combo.setEnabled(False)
    app.processEvents()
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    expected = option.palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText)
    image = combo.grab().toImage()
    arrow_pixels = [image.pixelColor(x, y)
                    for y in range(max(0, center_y - round(5 * scale)),
                                   min(image.height(), center_y + round(5 * scale) + 1))
                    for x in range(max(0, center_x - round(6 * scale)),
                                   min(image.width(), center_x + round(6 * scale) + 1))]
    assert any(max(abs(actual.red() - expected.red()), abs(actual.green() - expected.green()),
                   abs(actual.blue() - expected.blue())) < 10 for actual in arrow_pixels), (version, 'disabled')
    root.close()
assert 'padding: 6px 12px;' in stylesheet()
assert CENTER_TAB_HORIZONTAL_PADDING == 12 and CENTER_TAB_VERTICAL_PADDING == 6 and CENTER_TAB_RADIUS == 9

window.setProperty('frostControls', False)
assert layer.set_frame(source.copy()) and layer.light
result = layer.grabFramebuffer()
assert sample(140, 127).lightness() > 220, ('El control V3 oscurece un fondo blanco.', sample(140, 127).name())
identity_over_white = sample(120, 58)
assert contrast(QColor('#252a32'), identity_over_white) >= 4.5
assert sample(180, 25).name() == '#ffffff'

source_copy = source.copy()
painter = QPainter(source_copy)
painter.fillRect(121, 103, 47, 55, QColor('black'))
painter.end()
assert not layer.set_frame(source_copy) and layer.light
result = layer.grabFramebuffer()
assert contrast(QColor('#202731'), sample(140, 127)) >= 4.5, (sample(140, 127).name(), contrast(QColor('#202731'), sample(140, 127)))

source_copy.fill(QColor('black'))
assert layer.set_frame(source_copy) and not layer.light
result = layer.grabFramebuffer()
assert sample(140, 127).lightness() < 100
identity_over_black = sample(120, 58)
assert contrast(QColor('white'), identity_over_black) >= 4.5
assert identity_over_white.lightness() - identity_over_black.lightness() > 90

from window_glass import paint_optic

section = QFrame(window)
section.setProperty('configurationSurface', True)
section.setProperty('controlMaterial', True)
section.setGeometry(12, 82, 100, 82)
label = QLabel('Diagnóstico', section)
label.setGeometry(5, 6, 90, 22)
with patch('window_glass.paint_optic', wraps=paint_optic) as draw:
    layer.grabFramebuffer()
    previous = draw.call_count
    section.show()
    layer.grabFramebuffer()
    assert draw.call_count - previous == previous + 1
section.hide()

layer.pure = False
layer.dark = True
assert layer.set_frame(source.copy()) and layer.light
result = layer.grabFramebuffer()
assert sample(180, 45).lightness() > 220, 'La ventana V2 oscurece el blanco en tema oscuro.'
window.close()

# Render the actual V2 dock shader against known backgrounds without capturing the desktop.
dock = EdgeDock(QIcon(), lambda: None)
dock.set_glass(False)
dock.move(120, 100)
dock.show()
dock.progress = 1
dock.layout_icons()
dock.layer.show()
app.processEvents()
assert dock.layer.isValid() and not dock.layer.error, dock.layer.error
bounds = client_bounds(int(dock.winId()))
assert bounds is not None
for progress in (0.0, 1.0):
    dock.progress = progress
    dock.layout_icons()
    app.processEvents()
    frame = dock.grab(dock.rect()).toImage()
    for offset in (-28, 0, 28):
        y = dock.handle.geometry().center().y() + offset
        assert dock.mask().contains(QPoint(dock.width() - 1, y))
        assert frame.pixelColor(frame.width() - 1, round(y * frame.devicePixelRatio())).alpha() == 0
source = QImage(bounds[2], bounds[3], QImage.Format.Format_RGB32)

def dock_pixel(color, light=None):
    source.fill(QColor(color))
    dock.layer.set_frame(source.copy(), bounds)
    if light is not None:
        dock.layer.light = light
    frame = dock.layer.grabFramebuffer()
    center = dock.optic_rect().center() * frame.devicePixelRatio()
    return frame.pixelColor(round(center.x()), round(center.y()))

dark = dock_pixel('#000000', False)
assert dark.red() == dark.green() == dark.blue() < 45, dark.name()
assert dock_pixel('#000000', True).lightness() < 50
blue = dock_pixel('#1e519e', False)
assert blue.blue() > blue.green() > blue.red() and blue.blue() > 100, blue.name()
dock.theme_dark = True
dock.layer.light = None
with patch('edge_dock.time.monotonic', return_value=10.0) as now:
    assert dock_pixel('#000000') == dark and not dock.layer.light
    now.return_value = 10.05
    assert dock_pixel('#ffffff').lightness() > 240 and dock.layer.light
    now.return_value = 10.06
    assert dock_pixel('#000000') == dark and not dock.layer.light
    now.return_value = 10.08
    assert dock_pixel('#cccccc').lightness() in range(195, 216)
dock.theme_dark = False

dock.glass_enabled = True
hwnd = int(dock.winId())
for progress in (0.0, 0.18):
    dock.progress = progress
    dock.layout_icons()
    for pure in (False, True):
        dock.pure = pure
        cached_frame = dock.layer.grabFramebuffer()
        assert all(cached_frame.pixelColor(x, y).alpha() == 0
                   for y in range(cached_frame.height()) for x in range(cached_frame.width()))
    handle_center = dock.handle.geometry().center()
    assert dock.mask().contains(handle_center) and dock.childAt(handle_center) is dock.handle
dock.pure = True
for color in ('#000000', '#ffffff'):
    source.fill(QColor(color))
    dock.layer.set_frame(source.copy(), bounds)
    for progress in (.34, .57, 1.0):
        dock.progress = progress
        dock.layout_icons()
        frame = dock.layer.grabFramebuffer()
        scale = frame.devicePixelRatio()
        rail = dock.material_rect()
        left = frame.pixelColor(round((rail.left() + 7) * scale), round(rail.center().y() * scale))
        center = frame.pixelColor(round(rail.center().x() * scale), round(rail.center().y() * scale))
        assert left.alpha() > 0 and abs(left.alpha() - center.alpha()) < 6
dock.pure = False
dock.layer.frame = None
def center_pixel():
    frame = dock.layer.grabFramebuffer()
    center = dock.optic_rect().center() * frame.devicePixelRatio()
    return frame.pixelColor(round(center.x()), round(center.y()))

# The rim is already present alongside the fading icons with no desktop frame.
dock.progress = 1.0
dock.layout_icons()
with patch('edge_dock.energy_saver_active', return_value=True), \
        patch('edge_dock.DockBackdropCapture') as capture:
    dock.prepare_layer()
    capture.assert_not_called()
dock.progress = .82
dock.layout_icons()
assert dock.footer.isVisible()
for pure in (False, True):
    dock.pure = pure
    frame = dock.layer.grabFramebuffer()
    center = dock.optic_rect().center() * frame.devicePixelRatio()
    row = [frame.pixelColor(x, round(center.y())).alpha() for x in range(round(center.x()) + 1)]
    assert max(row) > row[-1] + 8, (pure, max(row), row[-1])
dock.pure = False
dock.progress = 1.0
dock.layout_icons()

# The provisional glass must remain visible while a desktop frame is pending.
dock.progress = .60
dock.layout_icons()
dock.layer.frame = None
dock.layer.light = None
dock.theme_dark = False
dock.backdrop = object()
for pure in (False, True):
    dock.pure = pure
    pending = dock.layer.grabFramebuffer()
    center = dock.optic_rect().center() * pending.devicePixelRatio()
    assert pending.pixelColor(round(center.x()), round(center.y())).alpha() >= 40, pure
dock.backdrop = None
dock.pure = False
dock.progress = 1.0
dock.layout_icons()

provisional = center_pixel()
white_frame = QImage(bounds[2], bounds[3], QImage.Format.Format_RGB32)
white_frame.fill(QColor('white'))
worker = Mock(latest=((bounds, white_frame), (None, None)))
dock.backdrop = worker
dock.progress = .8
dock.transition_to = 1.0
dock.capture()
assert not dock.using_glass and dock.layer.frame is None
dock.progress = 1.0
dock.capture()
assert dock.using_glass and dock.layer.frame is white_frame
assert dock.layer.frame_animation.running
dock.layer.frame_animation.stop()
assert center_pixel() == provisional
dock.layer.set_glass_mix(.5)
middle = center_pixel()
dock.layer.set_glass_mix(1)
live = center_pixel()
assert provisional.alpha() < middle.alpha() < live.alpha()
assert int(dock.winId()) == hwnd
with patch.object(dock, 'current_screen', return_value=SimpleNamespace(refreshRate=lambda: 144)):
    dock.capture_timer.start(33)
    worker.backend = 'dxgi'
    dock.refresh_capture()
    assert dock.capture_timer.interval() == 7
    worker.backend = 'gdi'
    dock.refresh_capture()
    assert dock.capture_timer.interval() == 33
    dock.capture_timer.stop()
black_frame = white_frame.copy()
black_frame.fill(QColor('black'))
with patch('edge_dock.time.monotonic', return_value=10.0) as now:
    assert dock.layer.set_frame(black_frame, bounds, stabilize=True) is None
    assert dock.layer.frame is white_frame and dock.layer.light
    now.return_value = 10.10
    assert dock.layer.set_frame(black_frame, bounds, stabilize=True) is True
    assert dock.layer.frame is black_frame and not dock.layer.light

# Release the idle worker and texture without forgetting the last ink tone.
dock.progress = dock.transition_to = 0.0
worker.lens = None
dock.release_idle_capture()
worker.close.assert_called_once()
assert dock.layer.frame is None and not dock.is_light()
dock.backdrop = worker
dock.progress = dock.transition_to = 1.0
with patch('edge_dock.time.monotonic', return_value=12.0) as now:
    dock.capture()
    assert dock.layer.frame is None and not dock.is_light()
    now.return_value = 12.10
    dock.capture()
assert dock.layer.frame is white_frame and dock.is_light()
assert not dock.layer.frame_animation.running
dock.backdrop = None

dock.progress = .60
dock.layer.frame = None
dock.layer.light = None
panel_probe = dock.panel_shell()
assert panel_probe.prime_glass_tone() is False
assert panel_probe.seeded_light is None
dock.layer.set_frame(white_frame, bounds, notify_parent=False)
dock.using_glass = True
dock.apply_glass_tone(dock.layer.light)
assert dock.layer.light and dock.using_glass and dock.layer.frame is white_frame
dock.progress = 1.0
dock.layout_icons()

dock.using_glass = True
dock.theme_dark = True
coverage = []
for light, ink in ((False, '#ffffff'), (True, '#343434')):
    dock.layer.light = light
    icon = QImage(dock.footer.size(), QImage.Format.Format_ARGB32_Premultiplied)
    icon.fill(0)
    painter = QPainter(icon)
    dock.footer.render(painter, QPoint(), QRegion(), QWidget.RenderFlag(0))
    painter.end()
    pixels = [icon.pixelColor(x, y) for y in range(icon.height()) for x in range(icon.width())]
    coverage.append([pixel.alpha() for pixel in pixels])
    actual_ink = {pixel.name() for pixel in pixels if pixel.alpha() == 255}
    assert actual_ink == {ink}, (light, actual_ink, dock.glass_enabled, dock.layer.light)
assert coverage[0] == coverage[1], 'El trazo debe conservar la misma cobertura al cambiar de color.'

dock.pure = True
background_with_icon = dock_pixel('#dedede', True)
dock.footer.hide()
assert dock_pixel('#dedede', True) == background_with_icon
dock.close()

get_affinity = bind(user, 'GetWindowDisplayAffinity', wintypes.BOOL,
                    wintypes.HWND, POINTER(wintypes.DWORD))


def affinity(widget):
    value = wintypes.DWORD()
    assert get_affinity(int(widget.winId()), byref(value)), widget.windowTitle()
    return value.value


dock = EdgeDock(QIcon(), lambda: None)
dock.motion_enabled = False
dock.show()
app.processEvents()
assert dock.layer.isVisible() and dock.layer.isValid()
hwnd = int(dock.winId())
info = MonitorWorkArea(size=sizeof(MonitorWorkArea))
assert get_monitor_info(monitor_from_window(hwnd, 0), byref(info))
x, y, width, height = client_bounds(hwnd)
assert x + width == info.work.right
assert dock.mask().contains(QPoint(dock.width() - 1, dock.height() // 2))
assert affinity(dock) == 0x11, 'La flecha plegada debe quedar fuera de la captura.'
app.setProperty('captureMode', True)
dock.update_capture_mode()
assert affinity(dock) == 0x11
dock.toggle_panel('clock', QWidget)
app.processEvents()
panel = dock.panel
assert panel is not None and panel.isVisible()
assert affinity(dock) == affinity(panel) == 0
assert dock.backdrop is None and not dock.capture_timer.isActive()
assert not panel.capture_enabled
dock.dismiss_outside_click(dock.panel_session, 0)
assert dock.panel is panel
app.setProperty('captureMode', False)
dock.update_capture_mode()
if dock.backdrop is not None:
    assert affinity(dock) == affinity(panel) == 0x11
    assert dock.capture_timer.isActive()

privacy = CapturePrivacy(app)
privacy.set_private(True)
count = QWidget()
count.setWindowTitle('Timer')
# The capture check models a notification that does not take focus from the panel.
count.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
count.show()
app.processEvents()
assert affinity(count) == 0x11
count.hide()
privacy.set_private(False)
count.show()
app.processEvents()
assert affinity(count) == 0
dock.monochrome = True
dock.set_glass(False)
assert affinity(dock) == affinity(panel) == affinity(count) == 0
assert dock.backdrop is None and not panel.capture_enabled
count.close()
dock.shutdown()
assert dock.panel_mouse_press.receiver is None


class OpeningDesktop(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.panel_color)
        painter.fillRect(self.width() - dock.width() - 2, 0, dock.width() + 2, self.height(), self.dock_color)


def wait_for_opening(condition):
    deadline = time.monotonic() + .75
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(4)
    assert condition(), 'La apertura no llegó a presentar su primera imagen.'


# Put real Windows pixels behind the widgets and check the first visible frame,
# including when the panel and the dock sit over opposite tones.
dock = EdgeDock(QIcon(), lambda: None)
dock.pure = True
desktop = OpeningDesktop(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
desktop.dock_color = desktop.panel_color = QColor('white')
desktop.setGeometry(dock.current_screen().availableGeometry())
desktop.show()
with (
    patch('edge_dock.energy_saver_active', return_value=False),
    patch('edge_dock.QCursor') as cursor,
):
    dock.show()
    dock.raise_()
    cursor.pos.return_value = dock.mapToGlobal(QPoint(dock.width() - 2, dock.height() // 2))
    QTest.qWait(50)
    try:
        for pure, light in ((True, False), (True, True), (False, False), (False, True)):
            dock.reset_to_handle()
            dock.release_idle_capture()
            dock.pure = pure
            dock.hover_blocked = False
            dock.layer.light = not light
            desktop.dock_color = QColor('black' if light else 'white')
            desktop.panel_color = QColor('black' if light else 'white')
            desktop.repaint()
            dock.probe_hover()
            assert dock.progress == 0 and dock.opening_glass is not None
            desktop.dock_color = QColor('white' if light else 'black')
            desktop.repaint()
            dock.confirm_hover()
            wait_for_opening(lambda: dock.glass_opacity() > 0)
            assert dock.layer.frame is not None and dock.is_light() == light, (
                light, dock.is_light(), dock.layer.frame, dock.backdrop.error if dock.backdrop else None)
            assert dock.layer.glass_mix == 1
            wait_for_opening(lambda: dock.progress == 1)

            dock.toggle_panel('clock', QWidget)
            panel = dock.panel
            assert panel is not None and panel.windowOpacity() == 0
            wait_for_opening(lambda: panel.windowOpacity() > 0)
            assert panel.layer.frame is not None and panel.dark == light, (
                light, panel.dark, panel.layer.frame, dock.backdrop.error if dock.backdrop else None)
            assert panel.layer.glass_mix == 1
            assert not panel.layer.grabFramebuffer().isNull()
            assert dock.panel_mouse_press.receiver == (int(dock.winId()), dock.panel_session)
            assert dock.panel_fold is None and panel.mask().isEmpty()
            # Each destination reopens from a fresh sample at its own bounds.
            with (patch.object(panel, 'close', wraps=panel.close) as close,
                  patch.object(panel, 'show_panel', wraps=panel.show_panel) as show):
                for destination, size in (('browser', (290, 210)), ('settings', (410, 330))):
                    old_frame = panel.layer.frame
                    old_geometry = panel.geometry()
                    old_dark = panel.dark
                    desktop.panel_color = QColor('white' if old_dark else 'black')
                    desktop.repaint()
                    content = QWidget()
                    content.resize(*size)
                    dock.toggle_panel(destination, lambda: content)
                    assert dock.panel is panel and panel.key == destination
                    assert panel.windowOpacity() == 0
                    assert dock.opening_glass is not None and dock.opening_glass.owner is panel
                    wait_for_opening(lambda: panel.windowOpacity() == 1)
                    assert panel.using_glass and panel.layer.frame is not None and panel.layer.frame is not old_frame
                    assert panel.dark != old_dark
                    assert panel.geometry() == panel.preferred_geometry() != old_geometry
                assert close.call_count == show.call_count == 2
            panel.close()
            assert dock.panel_mouse_press.receiver is None

        cursor.pos.return_value = dock.mapToGlobal(QPoint(-30, -30))
        dock.reset_to_handle()
        wait_for_opening(lambda: dock.backdrop is None)
        dock.pure = True
        dock.theme_dark = True
        desktop.dock_color = QColor('white')
        desktop.repaint()
        cursor.pos.return_value = dock.mapToGlobal(QPoint(dock.width() - 2, dock.height() // 2))
        with patch.object(dock, 'OPENING_CAPTURE_SECONDS', .001):
            dock.reveal()
            wait_for_opening(lambda: dock.late_opening_frame)
            while dock.layer.frame is None:
                assert dock.glass_opacity() == 0
                wait_for_opening(lambda: dock.layer.frame is not None)
            wait_for_opening(lambda: dock.glass_opacity() > 0)
            assert dock.layer.light is True and dock.layer.frame is not None
    finally:
        dock.shutdown()
        desktop.close()
print('Apertura en Win32: primer fotograma de barra y panel sobre fondos blancos y negros.')


for version, mode in product(('v1', 'v2', 'v3', 'v4'), ('click', 'hover')):
    app.setProperty('ciceronUIVersion', version)
    dock = EdgeDock(QIcon(), lambda: None)
    dock.monochrome = version == 'v1'
    dock.pure = version in ('v3', 'v4')
    dock.set_glass(not dock.monochrome)
    dock.set_entries([(str(i), 'clock', lambda: None) for i in range(9)], primary_count=3,
                     group_apps=True, expand_mode=mode, assistant=('Asistente', 'assistant', lambda: None))
    dock.show()
    try:
        with patch.object(dock, 'pointer_over_dock', return_value=True), patch.object(dock, 'prepare_layer'):
            dock.progress = dock.transition_to = 1.0
            dock.layout_icons()
            app.processEvents()
            viewport = client_bounds(int(dock.winId()))
            compact = dock.capsule_height
            inset = dock.assistant_space
            circle = dock.assistant_rect()
            center = circle.center().toPoint()
            gap = QPoint(center.x(), round((circle.bottom() + dock.material_rect().top()) / 2))
            assert circle.width() == circle.height() == dock.material_rect().width() - dock.ASSISTANT_WIDTH_REDUCTION
            assert circle.center().x() == dock.material_rect().center().x()
            assert circle.bottom() < dock.material_rect().top()
            assert dock.mask().contains(center) and not dock.mask().contains(gap)
            assert dock.childAt(center) is dock.assistant_button
            assert circle.top() >= dock.ASSISTANT_PAINT_MARGIN
            assert dock.mask().contains((circle.topLeft() + QPointF(circle.width() / 2, -1)).toPoint())
            assert not dock.assistant_button.hitButton(QPoint())
            assert dock.layer.isHidden() == dock.monochrome
            below = QPoint(round(dock.optic_rect().center().x()), inset + compact + 4)
            assert dock.rect().contains(below) and not dock.mask().contains(below)
            if mode == 'hover':
                # The dark pocket has a visible lip and a shaded interior in one contour.
                trigger = dock.apps_toggle
                mark = QImage(160, 80, QImage.Format.Format_RGB32)
                mark.fill(QColor('#272d35'))
                with QPainter(mark) as painter:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.scale(4, 4)
                    trigger.paint_gesture_pocket(painter, QPointF(20, 10), False)
                for x in (56, 80, 104):
                    assert max(mark.pixelColor(x, y).lightness() for y in range(21, 28)) > 75
                    assert mark.pixelColor(x, 32).lightness() < 46
                assert mark.pixelColor(18, 24) == QColor('#272d35')
            if not dock.monochrome:
                frame = QImage(viewport[2], viewport[3], QImage.Format.Format_RGB32)
                frame.fill(QColor('#294071'))
                with QPainter(frame) as painter:
                    cutoff = round((inset + compact) * viewport[3] / dock.height())
                    painter.fillRect(0, cutoff, frame.width(), frame.height() - cutoff, QColor('#218de5'))
                dock.layer.set_frame(frame, viewport, notify_parent=False)
                dock.using_glass = True
                pixels = dock.layer.grabFramebuffer()
                density = pixels.width() / dock.width()
                circle_color = pixels.pixelColor(center * density)
                rail_color = pixels.pixelColor(dock.material_rect().center().toPoint() * density)
                assert circle_color.alpha() > 150
                assert max(abs(first - second) for first, second in zip(circle_color.getRgb(), rail_color.getRgb())) <= 3
                assert pixels.pixelColor(gap * density).alpha() == 0
                fbo = dock.layer.defaultFramebufferObject()
            dock.toggle_apps()
            assert dock.apps_animation.running and dock.capsule_height == compact
            dock.apps_animation.timer.stop()
            for tick in (18, 52, 95, 149):
                dock.apps_animation.curve.setCurrentTime(tick)
                assert client_bounds(int(dock.winId())) == viewport, (version, mode, tick)
                arrow_y = dock.handle.mapToGlobal(QPoint()).y() + dock.handle.arrow_path().elementAt(1).y
                assert arrow_y == dock.screen.geometry().center().y(), (version, mode, tick)
                assert dock.capsule_height > compact
                assert dock.assistant_rect() == circle
                assert dock.mask().contains(QPoint(round(dock.optic_rect().center().x()), inset + dock.capsule_height - 12))
                if dock.monochrome:
                    pixels = dock.grab().toImage()
                else:
                    pixels = dock.layer.grabFramebuffer()
                    assert dock.layer.defaultFramebufferObject() == fbo
                    assert dock.layer.glass_mix == 1.0 and dock.layer.frame_bounds == viewport
                scale = pixels.devicePixelRatio()
                x = round((dock.optic_rect().right() - 8) * scale)
                y = round((inset + dock.capsule_height - 27) * scale)
                pixel = pixels.pixelColor(x, y)
                if dock.monochrome:
                    assert pixel.name() == '#f7f7f7' and pixel.alpha() == 255, pixel
                else:
                    assert pixel.blue() - pixel.red() > 28 and pixel.alpha() > 100, (version, mode, tick, pixel)
            dock.toggle_apps()
            assert dock.apps_animation.target == compact and client_bounds(int(dock.winId())) == viewport
    finally:
        dock.shutdown()

app.setProperty('ciceronUIVersion', 'v1')
classic = QWidget()
classic.setProperty('timerForm', True)
classic.setStyleSheet(stylesheet(False, False, True))
buttons = QHBoxLayout(classic)
start = QPushButton('Empezar')
start.setObjectName('primary')
buttons.addWidget(start)
effect = EffectSwitch('Burbuja', lambda _: None)
buttons.addWidget(effect)
classic.show()
app.processEvents()
assert start.palette().color(QPalette.ColorRole.ButtonText).name() == '#ffffff'
start_image = start.grab().toImage()
assert start_image.pixelColor(round(8 * start_image.devicePixelRatio()), start_image.height() // 2).name() == '#111111'
pixels = effect.grab().toImage()
scale = pixels.devicePixelRatio()
assert pixels.pixelColor(round((effect.width() - 16) * scale), round(effect.height() / 2 * scale)).name() == '#e5656c'
classic.close()
app.setProperty('ciceronUIVersion', None)

from assistant_quick import QuickAssistant


class VoiceOpening(QuickAssistant):
    shows = hides = 0

    def showEvent(self, event):
        self.shows += 1
        super().showEvent(event)

    def hideEvent(self, event):
        self.hides += 1
        super().hideEvent(event)


previous_capture = app.property('captureMode')
app.setProperty('captureMode', True)
try:
    with TemporaryDirectory() as temporary:
        staged = VoiceOpening(SimpleNamespace(dark=True, glass=True), Path(temporary) / 'config.json')
        staged.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        staged.prepare_voice_opening()
        material = staged.material
        assert not staged.isVisible() and material.capture_source is None and not material.timer.isActive()
        assert material.isValid() and material.clear_program is not None
        with patch('window_glass.capture_mode', return_value=False), \
                patch('window_glass.apply_capture_affinity', return_value=True), \
                patch('window_glass.get_style', return_value=0x00080000):
            staged.open_at_cursor(shortcut=True)
            assert staged.isVisible() and staged.windowOpacity() == 0 and staged.awaiting_reveal
            assert staged.material is material and material.deferred_start.isActive()
            assert material.capture_source is None
            staged.dismiss()
            assert not material.deferred_start.isActive() and material.capture_source is None
            wait_for_opening(lambda: not staged.isVisible())
        assert material.capture_hwnd is None and material.frame is None
        # A previous opening can have the same coordinates and still carry the wrong tone.
        with patch('window_glass.capture_mode', return_value=False), \
                patch('window_glass.apply_capture_affinity', return_value=True), \
                patch('window_glass.get_style', return_value=0x00080000), \
                patch('window_glass.WindowBackdropCapture') as capture:
            worker = capture.return_value
            worker.error = worker.latest = worker.opening_latest = None
            for index, (dark, color) in enumerate(((False, '#ffffff'), (False, '#ffffff'), (True, '#121316'))):
                staged.open_at_cursor(shortcut=True)
                assert staged.awaiting_reveal and staged.windowOpacity() == 0
                wait_for_opening(lambda: material.opening_token is not None)
                hwnd = material.capture_hwnd
                bounds = material.opening_bounds
                assert staged.windowOpacity() == 0 and not staged.live
                sample = QImage(bounds[2], bounds[3], QImage.Format.Format_RGBA8888)
                sample.fill(QColor(color))
                worker.opening_latest = object(), (hwnd, bounds, sample)
                material.refresh()
                assert staged.windowOpacity() == 0 and material.frame is None
                worker.opening_latest = material.opening_token, (hwnd, bounds, sample)
                with patch.object(staged, 'setStyleSheet', wraps=staged.setStyleSheet) as style:
                    material.refresh()
                    assert style.call_count == (0 if index == 1 else 1)
                assert staged.windowOpacity() > 0 and staged.live and staged.speaking_orb.backdrop
                assert material.frame is sample and material.light is not dark
                image = material.grabFramebuffer()
                sphere, _, _ = staged.voice_material_regions()
                scale = image.width() / staged.width()
                assert sample_rgba(image, sphere.center(), scale)[3] > 170
                staged.dismiss()
                wait_for_opening(lambda: not staged.isVisible())
                assert material.capture_hwnd is None and material.frame is None

            staged.open_at_cursor(shortcut=True)
            wait_for_opening(lambda: material.opening_token is not None)
            material.finish_opening()
            assert staged.windowOpacity() > 0 and not staged.live and not material.timer.isActive()
            orb_image = staged.speaking_orb.grab().toImage()
            assert orb_image.pixelColor(orb_image.width() // 3, orb_image.height() // 2).alpha() == 0
            staged.dismiss()
            wait_for_opening(lambda: not staged.isVisible())
        assert staged.voice_idle_timer.interval() == 15000 and not staged.voice_idle_timer.isActive()
        staged.voice_idle_timer.setInterval(240)
        staged.open_at_cursor(shortcut=True)
        QTest.qWait(145)
        staged.note_voice_level(.2)
        QTest.qWait(145)
        assert staged.isVisible() and not staged.closing_fade.running
        wait_for_opening(lambda: staged.closing_fade.running)
        assert staged.isVisible()
        wait_for_opening(lambda: not staged.isVisible())
        assert not staged.voice_idle_timer.isActive()

        voice = VoiceOpening(SimpleNamespace(dark=True, glass=False), Path(temporary) / 'config.json')
        voice.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        voice.open_at_cursor(shortcut=True)
        wait_for_opening(lambda: voice.windowOpacity() > .98 and not voice.fade.running)
        assert voice.shows == 1 and voice.hides == 0
        assert not voice.awaiting_reveal and not voice.live
        geometry = voice.geometry()
        voice.voice_caption.motion = True
        voice.set_status('Escuchando…')
        voice.set_voice_transcript('Una consulta de prueba')
        voice.set_status('Respondiendo…')
        voice.append_voice_caption('Respuesta breve.')
        assert voice.caption_timer.isActive()
        voice.append_voice_caption(' Por aquí.')
        assert voice.caption_pending and voice.voice_caption.text() == 'Respuesta breve.'
        wait_for_opening(lambda: not voice.caption_pending)
        assert voice.voice_caption.text() == 'Respuesta breve. Por aquí.'
        assert voice.voice_caption.reveal.state() == voice.voice_caption.reveal.State.Running
        assert 0 < voice.voice_caption.stream_offset() <= voice.voice_caption.STREAM_OFFSET_LIMIT
        wait_for_opening(lambda: voice.voice_caption.reveal.state() == voice.voice_caption.reveal.State.Stopped)
        assert voice.voice_caption.stream_offset() == 0
        app.processEvents()
        assert voice.geometry() == geometry and voice.shows == 1 and voice.hides == 0

        # A known color boundary must actually move through the lens.
        layer = voice.material
        layer.setGeometry(voice.rect())
        layer.lower()
        layer.show()
        app.processEvents()
        assert layer.clear_program is not None and layer.program is None
        sphere, caption, chat = voice.voice_material_regions()
        assert chat.isEmpty()
        assert sphere.width() == sphere.height() == voice.speaking_orb.SIZE
        assert caption.bottom() < sphere.center().y() and voice.rect().contains(caption.toRect())
        assert caption.top() == 0 and caption.height() == 46 and caption.width() == 350
        assert sphere.center().y() == 126 and abs(sphere.center().x() - caption.center().x()) <= 1
        caption_label = voice.voice_caption.geometry()
        assert abs(caption_label.center().x() - voice.voice_info.rect().center().x()) <= 1
        assert abs(caption_label.center().y() - voice.voice_info.rect().center().y()) <= 1
        assert caption_label.right() < voice.voice_info.detail.x()
        assert voice.mask().contains(caption.topLeft().toPoint())
        for y in range(1, 29):
            left = int(caption.left()) + caption_label.left()
            right = int(caption.left()) + caption_label.right()
            assert all(voice.mask().contains(QPoint(x, y)) for x in range(left, right + 1))
        assert not voice.mask().contains(QPoint(int(caption.left()) + 8, 34))
        assert voice.mask().contains(caption.center().toPoint())
        assert voice.voice_caption.text() == 'Respuesta breve. Por aquí.'
        center = sphere.center().toPoint()
        source = QImage(voice.width(), voice.height(), QImage.Format.Format_RGBA8888)
        source.fill(QColor('#e85136'))
        painter = QPainter(source)
        painter.fillRect(center.x() + 22, 0, source.width(), source.height(), QColor('#167dbe'))
        painter.fillRect(center.x() + 96, 0, source.width(), source.height(), QColor('#1bd477'))
        for y in range(int(caption.top()), int(caption.bottom()), 6):
            painter.fillRect(0, y, source.width(), 3, QColor('white'))
            painter.fillRect(0, y + 3, source.width(), 3, QColor('black'))
        painter.end()
        layer.set_frame(source)
        voice.set_live(True)
        app.processEvents()
        frame = layer.grabFramebuffer()
        scale = frame.width() / voice.width()
        probe = QPoint(round((center.x() + 28) * scale), round(center.y() * scale))
        assert source.pixelColor(center + QPoint(28, 0)).red() < 30
        assert frame.pixelColor(probe).red() > 140, frame.pixelColor(probe).name()
        assert frame.pixelColor(4, 4).alpha() == 0
        blurred = [frame.pixelColor(round(caption.center().x() * scale),
                                    round((caption.center().y() + offset) * scale)) for offset in range(-4, 5)]
        assert all(pixel.alpha() > 190 for pixel in blurred), [p.getRgb() for p in blurred]
        assert max(pixel.red() for pixel in blurred) - min(pixel.red() for pixel in blurred) < 20
        shades = []
        for background in ('black', '#143dff', '#f4e3d3', 'white'):
            tint_sample = QImage(source.size(), source.format())
            tint_sample.fill(QColor(background))
            layer.set_frame(tint_sample)
            voice.voice_caption.ensurePolished()
            light_caption = background in ('#f4e3d3', 'white')
            assert voice.voice_caption.light_backdrop == light_caption
            caption_ink = QColor(voice.voice_caption.LIGHT_INK if light_caption else voice.voice_caption.INK)
            assert voice.voice_caption.font().variableAxisValue(QFont.Tag.fromString('wght')) == 525
            glass = layer.grabFramebuffer()
            pixel = glass.pixelColor(round(caption.center().x() * scale), round(caption.center().y() * scale))
            rgb = pixel.getRgb()[:3]
            if background == '#143dff':
                assert rgb[2] > rgb[0] + 60, rgb
            shades.append(sum(rgb))
            composited = QColor(*(round(channel * pixel.alphaF() + wall * (1 - pixel.alphaF()))
                                  for channel, wall in zip(rgb, QColor(background).getRgb()[:3])))
            assert contrast(caption_ink, composited) >= 4.5, (background, composited.name())
        assert shades[-1] > shades[0] + 60
        top_light = QImage(source.size(), source.format())
        top_light.fill(QColor('black'))
        painter = QPainter(top_light)
        painter.fillRect(0, 0, top_light.width(), round(caption.height() * scale), QColor('white'))
        painter.end()
        layer.set_frame(top_light)
        assert not layer.light and voice.voice_caption.light_backdrop
        layer.set_frame(source)
        orb = voice.speaking_orb
        assert layer.capture_interval() == 40
        orb.set_action('listening', 'Pausar conversación')
        glyph = orb.grab().toImage()
        ink = glyph.pixelColor(glyph.width() // 2, glyph.height() // 2)
        assert ink.alpha() > 0 and max(ink.red(), ink.green(), ink.blue()) - min(ink.red(), ink.green(), ink.blue()) <= 2
        orb.set_active(True)
        resting_motion = orb.optical_motion()
        QTest.qWait(68)
        assert not orb.timer.isActive() and orb.optical_motion() == resting_motion
        assert layer.grabFramebuffer().pixelColor(probe) == frame.pixelColor(probe)
        voice.realtime.level.emit(.55)
        QTest.qWait(68)
        assert orb.level > .3
        reacting = layer.grabFramebuffer()
        assert reacting != frame
        for dx, dy in ((44, 0), (-44, 0), (0, 44), (0, -44)):
            edge_pixel = QPoint(round((center.x() + dx) * scale), round((center.y() + dy) * scale))
            assert reacting.pixelColor(edge_pixel).alpha() == frame.pixelColor(edge_pixel).alpha()
        with patch.object(voice, 'configure_voice') as clicked:
            QTest.mousePress(voice.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
            assert orb.isDown() and orb.wave < 0
            QTest.mouseRelease(voice.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
            clicked.assert_called_once()
        assert orb.wave >= 0 and voice.voice_waving
        assert voice.voice_material_regions()[0].width() == orb.WAVE_SIZE
        assert voice.geometry() == geometry and voice.shows == 1 and voice.hides == 0
        outer = QPoint(round((center.x() + 102) * scale), round(center.y() * scale))
        assert frame.pixelColor(outer).alpha() == 0
        orb.wave = .20
        assert layer.grabFramebuffer().pixelColor(outer).alpha() < 30
        orb.wave = .56
        ripple = layer.grabFramebuffer().pixelColor(outer)
        assert ripple.alpha() > 70 and ripple.blue() > 145, ripple.name()
        wave_bounds = voice.voice_material_regions()[0]
        assert voice.rect().contains(wave_bounds.toRect())
        below = QPoint(round(center.x() * scale), round((center.y() + 102) * scale))
        assert abs(layer.grabFramebuffer().pixelColor(below).alpha() - ripple.alpha()) < 4
        strip_bottom = frame.pixelColor(round(caption.center().x() * scale), round((caption.bottom() - 3) * scale))
        assert strip_bottom.alpha() < 30
        uniform = QImage(source.size(), source.format())
        uniform.fill(QColor('#829fbb'))
        layer.set_frame(uniform)
        # Isolate the wave from the caption's own tint where the two overlap.
        voice.voice_info.hide()
        voice.update_voice_mask()
        for phase, radius in ((.34, 75), (.56, 102), (.72, 113)):
            orb.wave = phase
            symmetric = layer.grabFramebuffer()
            points = [center + QPoint(dx, dy)
                      for dx, dy in ((0, -radius), (radius, 0), (0, radius), (-radius, 0))]
            for point in points:
                assert voice.mask().contains(point) and voice.rect().contains(point)
            channels = [sample_rgba(symmetric, point, scale) for point in points]
            assert all(alpha > 45 for _, _, _, alpha in channels)
            assert max(max(channel) - min(channel) for channel in zip(*channels)) <= 4, (phase, channels)
        voice.update_voice_caption()
        layer.set_frame(source)
        voice.voice.level_changed.emit(0)
        QTest.qWait(orb.WAVE_MS + 80)
        assert orb.wave < 0 and not orb.timer.isActive()
        assert voice.voice_material_regions()[0] == sphere and not voice.voice_waving
        assert layer.grabFramebuffer().pixelColor(outer).alpha() == 0
        caption_side = QPoint(round(caption.left() + 38), round(caption.center().y()))
        QTest.mousePress(voice.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, caption_side)
        assert voice.voice_info.isDown() and voice.compact_voice
        with patch.object(voice, 'animate_views', return_value=True):
            QTest.mouseRelease(voice.windowHandle(), Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier, caption_side)
            assert voice.view_transition.running
            voice.position_views(.5)
            middle_orb, middle_strip, middle_chat = voice.voice_material_regions()
            assert sphere.center().x() < middle_orb.center().x()
            assert voice.caption_opacity.opacity() == voice.composer_opacity.opacity() == .5
            assert not middle_strip.isEmpty() and not middle_chat.isEmpty()
            with patch('window_glass.paint_optic') as optic:
                from window_glass import draw_clear_material
                from gpu_lens import CLEAR_MODE_ASSISTANT_CAPTION, CLEAR_MODE_ASSISTANT_DROP, CLEAR_MODE_ASSISTANT_STRIP
                draw_clear_material(layer, None, None, QRectF(voice.rect()), (0, 0, 1, 1),
                                    (voice.width(), voice.height()), 19)
                assert {call.kwargs['clear_mode']: call.kwargs['glass_opacity'] for call in optic.call_args_list} == {
                    CLEAR_MODE_ASSISTANT_CAPTION: .5, CLEAR_MODE_ASSISTANT_STRIP: .5, CLEAR_MODE_ASSISTANT_DROP: 1.0}
            voice.set_voice_view(True)
            assert voice.view_transition.target == 0.0 and voice.voice_material_regions()[0] == middle_orb
            wait_for_opening(lambda: not voice.view_transition.running)
            assert voice.voice_material_regions() == (sphere, caption, QRectF())
            voice.reveal_composer()
        assert voice.isVisible() and not voice.compact_voice and voice.shows == 1 and voice.hides == 0
        assert not voice.voice_idle_timer.isActive()
        assert voice.material is layer and voice.speaking_orb.isVisible()
        assert voice.y() == geometry.y() and abs(voice.geometry().center().x() - geometry.center().x()) <= 1
        wait_for_opening(lambda: not voice.view_transition.running)
        docked_orb, strip, end_panel = voice.voice_material_regions()
        assert strip.isEmpty() and end_panel.contains(docked_orb)
        assert end_panel.top() == voice.CHAT_TOP
        for button, size in ((voice.attach_button, 36), (voice.dictate_button, 30)):
            assert button.width() == button.height() == size, (button.symbol, button.size())
            origin = button.mapTo(voice, QPoint())
            assert end_panel.contains(QRectF(origin.x(), origin.y(), button.width(), button.height()))
        controls = [button.mapTo(voice, QPoint()) for button in
                    (voice.history_button, voice.fold_button, voice.expand_button, voice.close_button)]
        assert len({point.y() for point in controls}) == 1
        assert controls[0].x() < controls[1].x() < controls[2].x() < controls[3].x()
        assert controls[0].y() < voice.question.mapTo(voice, QPoint()).y()
        center = end_panel.center().toPoint()
        split_background = QImage(voice.size(), QImage.Format.Format_RGBA8888)
        split_background.fill(QColor('black'))
        painter = QPainter(split_background)
        painter.fillRect(center.x(), 0, split_background.width() - center.x(),
                         split_background.height(), QColor('white'))
        painter.end()
        layer.set_frame(split_background)
        glass = layer.grabFramebuffer()
        assert sample_rgba(glass, center, scale)[3] >= 254
        # A wide black-to-white edge must soften behind the chat.
        dark, left, right, light = [sample_rgba(glass, center + QPoint(dx, 0), scale)[0]
                                    for dx in (-54, -14, 14, 54)]
        assert 0 < right - left < .65 * (light - dark), (dark, left, right, light)
        orb.wave = -1.0
        uniform = QImage(voice.size(), QImage.Format.Format_RGBA8888)
        sample = end_panel.center().toPoint()
        def chat_pixel():
            return layer.grabFramebuffer().pixelColor(round(sample.x() * scale), round(sample.y() * scale))

        for background in ('#121316', '#205fba', '#ffffff'):
            wall = QColor(background)
            uniform.fill(wall)
            layer.set_frame(uniform)
            pixel = chat_pixel()
            blended = QColor(*(round(a * pixel.alphaF() + b * (1 - pixel.alphaF()))
                               for a, b in zip(pixel.getRgb()[:3], wall.getRgb()[:3])))
            assert contrast(QColor('#eef0f4'), blended) >= 4.5, (background, blended.name())
            if background == '#205fba':
                assert pixel.blue() - pixel.red() > 40, pixel.name()
        painter = QPainter(uniform)
        for y in range(0, uniform.height(), 20):
            painter.fillRect(0, y, uniform.width(), 10, QColor('black'))
        painter.end()
        layer.set_frame(uniform)
        blur = layer.grabFramebuffer()
        levels = [blur.pixelColor(round(sample.x() * scale), round((sample.y() + dy) * scale)).red()
                  for dy in range(-10, 10)]
        assert 32 < min(levels) and max(levels) - min(levels) < 8, levels
        assert voice.input_group.height() <= 56
        integrated, _, panel = voice.voice_material_regions()
        anchor = voice.send_slot.mapTo(voice, QPoint()) + voice.send_slot.rect().center()
        centers = [widget.mapTo(voice, widget.rect().center()).y()
                   for widget in (voice.attach_button, voice.question, voice.send_slot)]
        assert max(centers) - min(centers) <= 1, centers
        assert panel.contains(integrated) and (integrated.center().toPoint() - anchor).manhattanLength() <= 2
        assert not voice.composer_clip.mask().contains(voice.composer_clip.mapFrom(voice, anchor))
        assert voice.mask().contains(anchor)
        closing_y = voice.composer_clip.y()
        with patch.object(voice, 'animate_views', return_value=True):
            QTest.keyClick(voice.question, Qt.Key.Key_Escape)
        assert voice.isVisible() and voice.closing_fade.running
        voice.closing_fade.curve.setCurrentTime(voice.closing_fade.duration // 2)
        assert voice.composer_clip.y() < closing_y and 0 < voice.windowOpacity() < 1
        assert voice.material is layer
        wait_for_opening(lambda: not voice.isVisible())
        assert not voice.isVisible()
        assert voice.hides == 1
finally:
    app.setProperty('captureMode', previous_capture)

print('Extensión en Win32: superficie fija y material continuo en V1, V2, V3 y V4.')
print('Captura: exclusión de flecha, visibilidad de barra y panel, y preferencia de Timer verificadas en Win32.')
print('Asistente en Win32: apertura única y geometría estable durante el turno de voz.')
print(f'Vidrio: contraste mínimo {minimum:.2f}:1 en claro y oscuro contra blanco y negro.')
