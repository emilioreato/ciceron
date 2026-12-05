"""Render README views from Cicerón widgets with isolated demo data.

The material renderer receives only synthetic images; this script never reads
or saves a screenshot of the user's desktop.
The animated preview requires FFmpeg on PATH.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'windows')

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
                           QRadialGradient, QTextDocument)
from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon, QWidget
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'assets' / 'readme' / 'ui'
sys.path.insert(0, str(ROOT / 'src'))


def load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def synthetic_backdrop(size, *, light=False, calendar=False):
    image = QImage(max(1, size.width()), max(1, size.height()), QImage.Format.Format_RGBA8888)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    width, height = image.width(), image.height()
    gradient = QLinearGradient(0, height, width, 0)
    if light:
        gradient.setColorAt(0, QColor('#c8dcf0'))
        gradient.setColorAt(.46, QColor('#eee9f1'))
        gradient.setColorAt(1, QColor('#c7dce0'))
    else:
        gradient.setColorAt(0, QColor('#0d1724'))
        gradient.setColorAt(.46, QColor('#26344b'))
        gradient.setColorAt(1, QColor('#302a43'))
    painter.fillRect(image.rect(), gradient)
    for x, y, radius, color in (
        (.12, .18, .60, '#63a8c1' if light else '#267d9d'),
        (.77, .23, .56, '#a89dcc' if light else '#554a92'),
        (.55, .88, .62, '#73b6b3' if light else '#196878'),
    ):
        glow = QRadialGradient(QPointF(width * x, height * y), min(width, height) * radius)
        glow.setColorAt(0, QColor(color))
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(image.rect(), glow)
    line_color = QColor(37, 59, 84, 42) if light else QColor(225, 237, 255, 45)
    painter.setPen(QPen(line_color, max(1, width // 650)))
    step = max(36, width // 13)
    for x in range(-height, width + height, step):
        painter.drawLine(x, 0, x + height, height)
    painter.setPen(QPen(QColor(255, 255, 255, 60), max(1, width // 900)))
    painter.setBrush(QColor(15, 24, 38, 70))
    painter.drawRoundedRect(QRectF(width * .08, height * .18, width * .38, height * .23), 22, 22)
    painter.drawRoundedRect(QRectF(width * .53, height * .51, width * .37, height * .26), 22, 22)
    painter.setPen(QColor(255, 255, 255, 170))
    painter.end()
    if calendar:
        from focus_alert import gaussian_backdrop
        return gaussian_backdrop(image, max(1, round(min(width, height) / 160)))
    return image


def save_widget(widget, path: Path, *, scene=None, offset=QPoint(), scale=2):
    widget.ensurePolished()
    pixmap = widget.grab()
    if pixmap.isNull():
        raise RuntimeError(f'No se pudo renderizar {widget.objectName() or widget.windowTitle()}')
    source = pixmap.toImage()
    width = scene.width() if scene is not None else source.width()
    height = scene.height() if scene is not None else source.height()
    result = QImage(width * scale, height * scale, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if scene is None:
        painter.fillRect(result.rect(), QColor('#15171c'))
        painter.drawImage(result.rect(), source)
    else:
        painter.drawImage(result.rect(), scene)
        window_rect = QRect(offset * scale, widget.size() * scale)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(21, 32, 54, 7))
        shadow = QRectF(window_rect).translated(0, 3 * scale)
        for spread in range(10, 0, -2):
            margin = spread * scale
            painter.drawRoundedRect(shadow.adjusted(-margin, -margin, margin, margin),
                                    (16 + spread) * scale, (16 + spread) * scale)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(window_rect), 16 * scale, 16 * scale)
        painter.setClipPath(outline)
        painter.drawImage(window_rect, source)
    painter.end()
    if not result.save(str(path), 'PNG'):
        raise OSError(f'No se pudo guardar {path}')
    return result.size()


def move_hidden(widget, app):
    """Keep the Qt renderer outside every visible monitor while it paints."""
    screen = app.primaryScreen()
    geometry = screen.geometry() if screen is not None else None
    x = geometry.right() + 4096 if geometry is not None else 4096
    y = geometry.bottom() + 4096 if geometry is not None else 4096
    widget.move(x, y)
    widget.setWindowOpacity(0.0)


def add_synthetic_material(widget, app, backdrop):
    from window_glass import GlassBackdrop

    layer = getattr(widget, 'material', None) or GlassBackdrop(widget, lambda _: None)
    if widget.property('voiceOverlay'):
        widget.material = layer
    layer.pure = bool(widget.property('pureGlass') or app.property('pureGlass'))
    layer.dark = bool(getattr(widget, 'dark', False))
    layer.transparency = float(getattr(widget, 'transparency', 0.0))
    layer.setGeometry(widget.rect())
    layer.set_frame(backdrop)
    layer.show()
    layer.lower()
    app.processEvents()
    if not layer.isValid() or layer.error:
        layer.close()
        raise RuntimeError(layer.error or 'No se pudo crear el contexto OpenGL para la galería.')
    return layer


def study_page(width, height):
    """An example document as it would appear beneath the assistant."""
    page = QImage(width, height, QImage.Format.Format_RGBA8888)
    page.fill(QColor('#faf9f6'))
    painter = QPainter(page)
    painter.fillRect(0, 0, width, 42, QColor('#ebe8e2'))
    document = QTextDocument()
    document.setTextWidth(width - 72)
    document.setDefaultStyleSheet("""
        body { font-family: 'Segoe UI'; color: #33322d; font-size: 15px; }
        h1 { font-family: Georgia; color: #26241f; font-size: 29px; }
        h2 { color: #33322d; font-size: 17px; margin-top: 20px; }
        p { color: #33322d; margin-top: 8px; margin-bottom: 10px; }
    """)
    document.setHtml("""
        <p style="color:#625d53">Apuntes de estudio · Matemáticas</p>
        <h1>Números primos</h1>
        <p>Un número primo tiene exactamente dos divisores positivos:
           el 1 y el propio número.</p>
        <h2>Ejercicio de repaso</h2>
        <p>Identifica los números primos entre el 20 y el 40. Para cada
           número compuesto, escribe un ejemplo de factorización.</p>
    """)
    painter.translate(36, 57)
    document.drawContents(painter)
    painter.end()
    return page


def capture_assistant(app, isolated):
    from assistant_connection import Provider
    from assistant_quick import QuickAssistant

    owner = QWidget()
    owner.dark, owner.glass = True, True
    settings = isolated / 'asistente.json'
    # Keep both the chat and voice rendering local, using a fixed conversation.
    chat = QuickAssistant(owner, settings)
    chat.provider = Provider.preset('openai')
    chat.update_controls()
    chat.set_voice_view(False)
    chat.set_live(False)
    chat.fit_composer(app.primaryScreen())
    move_hidden(chat, app)
    chat.show()
    app.processEvents()
    chat.session.begin('Explícame la hipótesis de Riemann.')
    chat.answer_received(
        '## La hipótesis de Riemann\n\n'
        'Todo **cero no trivial** de la función zeta cumple:\n\n'
        r'\[\operatorname{Re}(s)=\frac{1}{2}\]'
        '\n\nProbarlo afinaría las estimaciones del recuento de números primos.'
    )
    chat.fit_composer(app.primaryScreen())
    QTest.qWait(120)
    if not chat.grab(chat.composer_clip.geometry()).save(str(OUTPUT / 'asistente-chat.png'), 'PNG'):
        raise OSError('No se pudo guardar la captura del chat.')
    chat.close()

    voice = QuickAssistant(owner, settings)
    voice.glass = True
    voice.set_voice_view(True)
    voice.fit_composer(app.primaryScreen())
    move_hidden(voice, app)
    voice.show()
    app.processEvents()
    voice.provider = Provider.preset('openai')
    voice.live_question = 'Avísame en treinta.'
    voice.update_voice_caption()
    # Use the same image as the GL input and as the visible background.
    page = study_page(voice.width(), 284)
    layer = add_synthetic_material(voice, app, page.copy(voice.rect()))
    voice.set_live(True)
    voice.speaking_orb.set_action('listening', 'Voz en directo')
    voice.speaking_orb.set_active(True)
    voice.speaking_orb.set_level(.36)
    QTest.qWait(180)
    voice.speaking_orb.launch_wave()
    for index in range(32):
        rendered = page.copy()
        painter = QPainter(rendered)
        painter.drawPixmap(QRect(QPoint(), voice.size()), voice.grab())
        painter.end()
        if not rendered.save(str(isolated / f'voz-{index:03d}.png'), 'PNG'):
            raise OSError('No se pudo guardar un fotograma del asistente.')
        if index == 16:
            voice.live_reply = 'Aviso programado.'
            voice.update_voice_caption()
            voice.speaking_orb.set_level(.66)
        if index == 25:
            voice.speaking_orb.set_level(.12)
        QTest.qWait(45)
    voice.hide()
    layer.close()
    voice.close()
    subprocess.run([
        'ffmpeg', '-v', 'error', '-y', '-framerate', '20', '-i', str(isolated / 'voz-%03d.png'),
        '-filter_complex', 'split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=bayer:bayer_scale=4',
        '-loop', '0', str(OUTPUT / 'asistente-voz.gif'),
    ], check=True)


def desktop_scene(size, *, light):
    image = QImage(size, QImage.Format.Format_RGBA8888)
    with QPainter(image) as painter:
        gradient = QLinearGradient(0, size.height(), size.width(), 0)
        gradient.setColorAt(0, QColor('#c5d0df' if light else '#172133'))
        gradient.setColorAt(1, QColor('#e4e9f1' if light else '#394761'))
        painter.fillRect(image.rect(), gradient)
        glow = QRadialGradient(size.width() * .88, size.height() * .68, size.width() * .79)
        glow.setColorAt(0, QColor('#a6bace' if light else '#263e52'))
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(image.rect(), glow)
    return image


def save_framed_window(widget, app, filename):
    inset = QPoint(34, 30)
    scene = desktop_scene(widget.size() + QSize(inset.x() * 2, inset.y() * 2), light=not widget.dark)
    layer = add_synthetic_material(widget, app, scene.copy(QRect(inset, widget.size())))
    try:
        return save_widget(widget, OUTPUT / filename, scene=scene, offset=inset)
    finally:
        layer.hide()
        if layer is not getattr(widget, 'material', None):
            layer.deleteLater()


def capture_main(center, app, version, filename):
    center.cfg.update(ui_version=version, theme='dark', glass=True, clarity='balanced')
    center.apply_appearance()
    center.select_page('general')
    center.window.resize(520, 650)
    move_hidden(center.window, app)
    center.window.show()
    app.processEvents()
    page = center.pages.currentWidget()
    last_card, _ = center.builtin_cards[-1]
    bottom = last_card.mapTo(center.window, last_card.rect().bottomLeft()).y()
    center.window.setFixedSize(520, bottom + 21)
    app.processEvents()
    if page.verticalScrollBar().maximum() > 0:
        raise RuntimeError('La galería recortaría contenido en Mis aplicaciones.')
    try:
        dimensions = save_framed_window(center.window, app, filename)
        print(f'{filename} · {dimensions.width()}×{dimensions.height()}')
    finally:
        center.window.hide()
        app.processEvents()


def capture_dialog(dialog, app, filename, width=None):
    dialog.ensurePolished()
    if width:
        dialog.resize(width, dialog.sizeHint().height())
    move_hidden(dialog, app)
    dialog.show()
    app.processEvents()
    try:
        dimensions = save_framed_window(dialog, app, filename)
        print(f'{filename} · {dimensions.width()}×{dimensions.height()}')
    finally:
        dialog.close()
        app.processEvents()


def capture_sidebar(center, app):
    from edge_dock import EdgeDock
    from windows_glass import client_bounds

    center.cfg.update(assistant_enabled=True, dock_group_apps=False)
    with patch.object(EdgeDock, 'capture', lambda self: None):
        center.create_edge_dock()
        dock = center.dock
        center.refresh_dock()
        dock.motion_enabled = False
        move_hidden(dock, app)
        dock.show()
        app.processEvents()
        dock.progress = 1.0
        dock.using_glass = True
        dock.layout_icons()
        app.processEvents()
        bounds = client_bounds(int(dock.winId()))
        scenes = []
        try:
            for label, light in (('Claro', True), ('Oscuro', False)):
                scene = desktop_scene(QSize(144, dock.height() + 88), light=light)
                offset = QPoint((scene.width() - dock.width()) // 2, 20)
                crop = scene.copy(QRect(offset, dock.size())).scaled(bounds[2], bounds[3])
                dock.layer.set_frame(crop.convertToFormat(QImage.Format.Format_RGB32), bounds)
                app.processEvents()
                with QPainter(scene) as painter:
                    painter.setFont(QFont('Segoe UI', 13))
                    painter.drawPixmap(QRect(offset, dock.size()), dock.grab())
                    painter.setPen(QColor('#27354a' if light else '#ebeff6'))
                    painter.drawText(QRect(0, scene.height() - 57, scene.width(), 36),
                                     Qt.AlignmentFlag.AlignCenter, label)
                scenes.append(scene)
            if dock.layer.error:
                raise RuntimeError(dock.layer.error)
        finally:
            dock.hide()
            dock.shutdown()
            center.dock = None
        tile_width = scenes[0].width()
        tile_height = scenes[0].height()
        result = QImage(tile_width * 4, tile_height * 2, QImage.Format.Format_ARGB32_Premultiplied)
        result.fill(Qt.GlobalColor.transparent)
        with QPainter(result) as painter:
            for index, scene in enumerate(scenes):
                painter.drawImage(QRect(index * tile_width * 2, 0, tile_width * 2, result.height()), scene)
        if not result.save(str(OUTPUT / 'barra-clara-oscura.png'), 'PNG'):
            raise OSError('No se pudo guardar la comparación de la barra lateral.')


def capture_calendar(app, path: Path):
    sys.path.insert(0, str(ROOT / 'paquetes' / 'happy-birthday'))
    agenda_module = load_module('ciceron_readme_agenda',
                                ROOT / 'paquetes' / 'happy-birthday' / 'qt_agenda.py')
    host = SimpleNamespace(
        center=SimpleNamespace(window=SimpleNamespace(dark=False), cfg={'dock_motion': False}),
        calendar_days=lambda year: {
            date(year, 2, 14): ['Cumpleaños de ejemplo'],
            date(year, 7, 4): ['Cumpleaños de ejemplo'],
            date(year, 11, 19): ['Cumpleaños de ejemplo'],
        },
    )
    agenda = QDialog()
    agenda.resize(430, 320)
    agenda.host = host
    agenda.dark = False
    agenda.records = SimpleNamespace(entries=[])
    agenda.trace = lambda *args, **kwargs: None
    agenda.trace_exception = lambda *args, **kwargs: None
    year = agenda_module.Year(agenda, date(2026, 11, 19))

    def synthetic_blurred_background():
        year.snapshot = synthetic_backdrop(year.size(), calendar=True)
        year.update()

    year.load_backdrop = synthetic_blurred_background
    move_hidden(year, app)
    year.show()
    app.processEvents()
    time.sleep(.06)
    app.processEvents()
    try:
        for table in year.months:
            palette = table.palette()
            for role in (QPalette.ColorRole.Base, QPalette.ColorRole.AlternateBase,
                         QPalette.ColorRole.Window):
                palette.setColor(role, QColor('#fbfbfc'))
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText):
                palette.setColor(role, QColor('#252a32'))
            table.setPalette(palette)
            table.viewport().setPalette(palette)
            table.viewport().setAutoFillBackground(True)
            table.setAutoFillBackground(True)
            table.setStyleSheet(table.styleSheet() + """
                QTableWidget { background: #fbfbfc; }
                QTableWidget::item { background-color: transparent; }
                QHeaderView::section { background: #fbfbfc; }
            """)
        app.processEvents()
        dimensions = save_widget(year, path)
        print(f'{path.relative_to(ROOT)} · {dimensions.width()}×{dimensions.height()}')
    finally:
        year.close()
        agenda.close()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    keys = ('APPDATA', 'LOCALAPPDATA', 'CICERON_HOME', 'CICERON_DATA', 'CICERON_DEV')
    previous = {key: os.environ.get(key) for key in keys}
    with tempfile.TemporaryDirectory(prefix='ciceron-readme-') as temporary:
        isolated = Path(temporary)
        os.environ['APPDATA'] = str(isolated / 'Roaming')
        os.environ['LOCALAPPDATA'] = str(isolated / 'Local')
        os.environ['CICERON_HOME'] = str(isolated / 'Aplicacion')
        os.environ['CICERON_DATA'] = str(isolated / 'datos')
        os.environ['CICERON_DEV'] = '1'
        for key in ('APPDATA', 'LOCALAPPDATA'):
            Path(os.environ[key]).mkdir(parents=True, exist_ok=True)

        module = load_module('ciceron_readme_app', ROOT / 'src' / 'ciceron.pyw')
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        from window_glass import GlassBackdrop
        GlassBackdrop.start_capture = lambda self, *, opening: None
        module.write(module.CONFIG, dict(
            module.DEFAULT,
            title='Sesión de enfoque',
            target='2027-01-15T09:00:00',
            show_timer=False,
            theme='light',
            ui_version='v2',
            dock_motion=False,
        ))
        with (
            patch.object(module.App, 'show_edge_dock', lambda self: None),
            patch.object(module.App, 'prepare_birthday', lambda self: None),
            patch.object(QSystemTrayIcon, 'show', lambda self: None),
        ):
            center = module.App()

        capture_sidebar(center, app)
        capture_main(center, app, 'v2', 'general-v2.png')

        center.cfg.update(title='Sesión de enfoque', target='2027-01-15T09:00:00',
                          guardian=True, ui_version='v2')
        center.apply_appearance()
        timer = center.goal_dialog(attached=True)
        capture_dialog(timer, app, 'timer-v2.png', width=410)

        with patch('browser_ui.bridge.sessions', return_value=[{'browser': 'Edge', 'enabled': True}]):
            browser = module.BrowserDialog(center.window, attached=True)
            capture_dialog(browser, app, 'bloqueo-web.png', width=410)

        capture_calendar(app, OUTPUT / 'annual-calendar.png')
        capture_assistant(app, isolated)

        center.tray.hide()
        center.window.close()
        app.processEvents()

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


if __name__ == '__main__':
    main()
