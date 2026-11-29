"""Exercise the countdown dialog, its checkbox geometry and saved time mode."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QDate, QEvent, QPoint, QTime, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest


with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
    os.environ['APPDATA'] = temporary
    os.environ['CICERON_HOME'] = str(Path(temporary) / 'Aplicacion')
    source = Path(__file__).resolve().parents[1] / 'src' / 'ciceron.pyw'
    loader = importlib.machinery.SourceFileLoader('ci', str(source))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)

    legacy_config = dict(module.DEFAULT, show_timer=False, guardian=False,
                         interval='inválido', theme='dark', target='2027-11-12T13:45')
    legacy_config.pop('time_enabled')
    module.write(module.CONFIG, legacy_config)
    links = [{'name': 'Editor válido', 'path': 'editor.exe'},
             {'name': 'Entrada inválida', 'path': 'otro.exe', 'package': 'incorrecto'},
             {'name': 10, 'path': 'malformado.exe'}]
    module.write(module.APPS, links)
    app = module.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    center = module.App()
    assert center.bad_apps and [item['name'] for item in center.apps] == ['Editor válido']
    with patch.object(module.QMessageBox, 'warning'):
        assert not center.save_library([])
    assert module.read(module.APPS, []) == (links, False)
    assert center.cfg['target'] == '2027-11-12T13:45' and center.cfg['time_enabled'] is True
    center.cfg['target'] = ''
    center.cfg['time_enabled'] = False
    notices = []

    # Measure the rendered settings geometry at the minimum supported width.
    center.window.resize(340, 400)
    center.select_page('settings')
    center.window.show()
    app.processEvents()
    settings_page = center.pages.widget(center.page_ids['settings'])
    content = settings_page.widget()
    labels = content.findChildren(module.QLabel)
    for section, card_title in (('Apariencia', 'Estilo de la interfaz'),
                                ('Inicio y enfoque', 'Inicio con Windows y avisos del Timer'),
                                ('Privacidad y capturas', 'Incluir Cicerón en capturas'),
                                ('Datos y respaldo', 'Trasladar datos de aplicaciones')):
        heading = next(label for label in labels if label.text() == section)
        title = next(label for label in labels if label.text() == card_title)
        heading_ink = heading.mapTo(center.window, module.QPoint(heading.contentsMargins().left(), 0))
        title_ink = title.mapTo(center.window, module.QPoint())
        assert abs(heading_ink.x() - title_ink.x()) <= 1, (section, heading_ink, title_ink)
        assert heading.property('plainMaterial') and title.parentWidget().parentWidget().property('configurationSurface')
    bar = settings_page.verticalScrollBar()
    first_section = content.findChild(module.QFrame, 'configurationSection')
    assert bar.mapTo(center.window, QPoint()).x() - first_section.mapTo(
        center.window, QPoint(first_section.width(), 0)).x() >= 5
    frame = center.version_control.parentWidget()
    assert frame.layout().contentsMargins().left() == 12
    assert frame.layout().contentsMargins().top() == 10
    row = frame.layout().itemAt(0).layout()
    assert row.contentsMargins().left() == row.contentsMargins().right() == 0
    assert settings_page.horizontalScrollBar().maximum() == 0
    for card in content.findChildren(module.ResponsiveCard):
        card_row = card._responsive_row
        if card_row is None:
            continue
        control = card_row.itemAt(card_row.count() - 1).widget()
        assert control is not None and control.width() > 0 and control.height() > 0
        assert card.rect().contains(control.geometry()), (
            card.findChild(module.QLabel).text(), card.rect(), control.geometry())
    original_version = center.cfg['ui_version']
    center.select_page('general')
    app.processEvents()
    banner_geometry = center.banner.geometry()
    center.select_page('settings')
    app.processEvents()
    with patch('edge_dock.DockBackdropCapture') as capture_worker, \
            patch('edge_dock.apply_capture_affinity', return_value=True):
        capture_worker.return_value.latest = None
        capture_worker.return_value.lens = None
        for version in ('v1', 'v2', 'v3', 'v4', 'v3', 'v1'):
            center.cfg['ui_version'] = version
            blocked = center.version_control.blockSignals(True)
            center.version_control.setCurrentIndex(center.version_control.findData(version))
            center.version_control.blockSignals(blocked)
            center.apply_appearance()
            app.processEvents()
            assert center.window.isVisible()
            assert center.pages.currentWidget() is settings_page
            assert settings_page.horizontalScrollBar().maximum() == 0
            center.select_page('general')
            app.processEvents()
            assert center.banner.geometry() == banner_geometry
            center.select_page('settings')
            for index in range(len(center.nav.buttons())):
                tab = center.nav.button(index)
                assert tab.sizeHint().height() >= 32
                QTest.mouseClick(tab, Qt.MouseButton.LeftButton, pos=tab.rect().center())
                assert center.pages.currentIndex() == index
                center.select_page('settings')
        center.window.resize(418, 400)
        app.processEvents()
        assert settings_page.horizontalScrollBar().maximum() == 0
        for card in content.findChildren(module.ResponsiveCard):
            card_row = card._responsive_row
            if card_row is not None:
                control = card_row.itemAt(card_row.count() - 1).widget()
                assert card.rect().contains(control.geometry())
        center.window.resize(340, 400)
        app.processEvents()
        center.cfg['ui_version'] = original_version
        blocked = center.version_control.blockSignals(True)
        center.version_control.setCurrentIndex(center.version_control.findData(original_version))
        center.version_control.blockSignals(blocked)
        center.apply_appearance()

        # A burst of choices must persist the last version and run one rebuild.
        with patch.object(center, 'apply_appearance', wraps=center.apply_appearance) as rebuild:
            for version in ('v1', 'v2', 'v3', 'v4', 'v3', 'v1'):
                blocked = center.version_control.blockSignals(True)
                center.version_control.setCurrentIndex(center.version_control.findData(version))
                center.version_control.blockSignals(blocked)
                center.change_preference('ui_version', version, center.version_control)
            app.processEvents()
            assert rebuild.call_count == 1
        assert center.cfg['ui_version'] == 'v1'
        assert center.window.isVisible() and center.pages.currentWidget() is settings_page
        assert center.window.monochrome and settings_page.horizontalScrollBar().maximum() == 0
        center.change_preference('ui_version', original_version, center.version_control)
        app.processEvents()
    center.window.hide()
    center.select_page('general')

    empty = module.ClearCheckBox()
    empty.setFixedSize(28, 28)
    empty.show()
    app.processEvents()
    indicator, text_rect = empty.content_geometry()
    contents = empty.contentsRect()
    assert indicator.width() == 14
    assert contents.contains(indicator) and indicator.center() == contents.center()
    assert text_rect.isEmpty()
    QTest.mouseClick(empty, Qt.MouseButton.LeftButton, pos=contents.topLeft())
    assert empty.isChecked()
    empty.close()

    right_to_left = module.ClearCheckBox('Elegir una hora')
    right_to_left.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    right_to_left.setFixedSize(180, 32)
    right_to_left.show()
    app.processEvents()
    rtl_indicator, rtl_text = right_to_left.content_geometry()
    assert rtl_indicator.right() == right_to_left.contentsRect().right() - 2
    assert rtl_text.right() < rtl_indicator.left()
    assert rtl_indicator.center().y() == rtl_text.center().y()
    QTest.mouseClick(right_to_left, Qt.MouseButton.LeftButton, pos=rtl_text.center())
    assert right_to_left.isChecked()
    right_to_left.close()

    # Old profiles have no independent switch: infer the historic behavior.
    assert module.time_enabled_from_target({'target': '2027-11-12T00:00'}) is False
    assert module.time_enabled_from_target({'target': '2027-11-12T13:45'}) is True
    assert module.time_enabled_from_target({'target': ''}) is False

    stacking = module.CountdownButton()
    stacking.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    stacking.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    with patch.object(module, 'restore_above_taskbar') as restore:
        stacking.show()
        assert stacking._stacking_check.isSingleShot()
        QTest.qWait(220)
        assert not stacking._stacking_check.isActive() and restore.call_count == 1
    stacking.close()
    assert center.cfg['interval'] == module.DEFAULT['interval']
    aware = module.dt.datetime.fromisoformat('2027-11-12T12:15+00:00')
    assert module.target({'target': aware.isoformat()}) == aware.astimezone().replace(tzinfo=None)
    module.QMessageBox.information = lambda *args: notices.append(args[-1])

    def dialog(action):
        errors = []

        def use():
            try:
                current = app.activeModalWidget()
                assert current is not None
                action(current)
            except Exception:
                errors.append(traceback.format_exc())
                current.reject()

        module.QTimer.singleShot(50, use)
        center.goal_dialog().exec()
        assert not errors, errors

    def start(current, date, hour=None):
        current.findChild(module.QDateEdit).setDate(QDate(*date))
        checkbox = next(widget for widget in current.findChildren(module.QCheckBox)
                        if widget.text() == 'Elegir una hora')
        checkbox.setChecked(hour is not None)
        if hour is not None:
            current.findChild(module.QTimeEdit).setTime(QTime(*hour))
        next(widget for widget in current.findChildren(module.QPushButton)
             if widget.text() == 'Empezar').click()

    def verify_timer_checkboxes(current):
        guard = next(widget for widget in current.findChildren(module.ClearCheckBox)
                     if widget.text() == 'Avisos de distracción')
        use_time = next(widget for widget in current.findChildren(module.ClearCheckBox)
                        if widget.text() == 'Elegir una hora')
        for checkbox in (guard, use_time):
            indicator, text_rect = checkbox.content_geometry()
            contents = checkbox.contentsRect()
            assert indicator.center().y() == contents.center().y()
            assert text_rect.center().y() == contents.center().y()
            assert contents.contains(indicator)
            assert text_rect.width() >= checkbox.fontMetrics().horizontalAdvance(checkbox.text())
            original = checkbox.isChecked()
            QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=indicator.center())
            assert checkbox.isChecked() != original
            QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=text_rect.center())
            assert checkbox.isChecked() == original
            checkbox.setEnabled(False)
            QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=indicator.center())
            assert checkbox.isChecked() == original
            checkbox.setEnabled(True)
        use_time.setFocus()
        app.processEvents()
        QTest.keyClick(use_time, Qt.Key.Key_Space)
        assert use_time.hasFocus() and use_time.isChecked()
        QTest.keyClick(use_time, Qt.Key.Key_Space)
        assert not use_time.isChecked()

    def first(current):
        title = current.findChild(module.QLabel, 'title')
        assert title.text() == 'Timer' and title.property('plainMaterial')
        assert title.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        options = next(widget for widget in current.findChildren(module.QPushButton)
                       if widget.text() == 'Opciones')
        verify_timer_checkboxes(current)
        initial_height = current.height()
        main_actions = {widget.text(): widget for widget in current.findChildren(module.QPushButton)
                        if widget.text() in ('Detener', 'Empezar')}
        def action_positions():
            return {key: widget.mapTo(current, module.QPoint()) for key, widget in main_actions.items()}

        original_actions = action_positions()
        original_options = options.mapTo(current, QPoint())
        assert original_options.x() == current.layout().contentsMargins().left()
        assert all(position.y() == original_options.y() for position in original_actions.values())
        assert all(widget.height() == options.height() for widget in main_actions.values())
        options.click()
        section = current.findChild(module.QWidget, 'timerOptions')
        assert app.activeModalWidget() is current and section.isVisible() and options.isChecked()
        QTest.qWait(45)
        assert action_positions() == original_actions
        QTest.qWait(180)
        assert current.height() > initial_height
        assert action_positions() == original_actions
        assert options.mapTo(current, QPoint()) == original_options
        previous_words = center.cfg['words']
        section.findChild(module.QLineEdit).setText('prueba sin guardar')
        next(widget for widget in section.findChildren(module.QPushButton)
             if widget.text() == 'Cancelar').click()
        QTest.qWait(220)
        assert current.findChild(module.QWidget, 'timerOptions') is None
        assert current.height() == initial_height and not options.isChecked()
        assert center.cfg['words'] == previous_words
        options.click()
        section = next(widget for widget in current.findChildren(module.QWidget, 'timerOptions')
                       if widget.isVisible())
        section.findChild(module.QLineEdit).setText('prueba guardada')
        next(widget for widget in section.findChildren(module.QPushButton)
             if widget.text() == 'Guardar opciones').click()
        assert app.activeModalWidget() is current and not section.isVisible()
        assert center.cfg['words'] == 'prueba guardada'

        stop = next(widget for widget in current.findChildren(module.QPushButton)
                    if widget.text() == 'Detener')
        assert not stop.isEnabled() and stop.objectName() == 'destructive'
        assert not current.findChild(module.QTimeEdit).isEnabled()
        checkbox = next(widget for widget in current.findChildren(module.QCheckBox)
                        if widget.text() == 'Elegir una hora')
        checkbox.setFocus()
        app.processEvents()
        QTest.keyClick(checkbox, Qt.Key.Key_Space)
        assert checkbox.isChecked()
        QTest.keyClick(checkbox, Qt.Key.Key_Space)
        assert not checkbox.isChecked()

        calendar_button = next(widget for widget in current.findChildren(module.QPushButton)
                               if widget.text() == 'Calendario')
        date = current.findChild(module.QDateEdit)
        assert calendar_button.parentWidget() is date.parentWidget()
        assert calendar_button.x() > date.geometry().right()
        assert calendar_button.y() == date.y() and calendar_button.height() == date.height()
        image = calendar_button.grab().toImage()
        assert image.pixelColor(8, image.height() // 2).lightness() < 110
        def capture_calendar(screen):
            image = QImage(screen.geometry().size() * screen.devicePixelRatio(), QImage.Format.Format_RGB32)
            image.fill(QColor('#88c4dd'))
            return image

        with patch('focus_alert.capture_screen', side_effect=capture_calendar) as capture:
            QTest.mouseClick(calendar_button, Qt.MouseButton.LeftButton)
            picker = current.findChild(module.QDialog, 'yearOverlay')
            assert picker is not None and picker.isVisible() and len(picker.months) == 12
            assert capture.call_count == len(app.screens())
            screen = app.screenAt(current.frameGeometry().center()) or app.primaryScreen()
            assert picker.geometry() == screen.availableGeometry()
            assert picker.card.objectName() == 'yearGlass' and picker.months[0].rowHeight(0) == 17
            assert picker.today_fill == QColor('#a08c57') and picker.accent == QColor('#ff969c')
            assert picker.snapshot.width() < picker.width()
            assert not picker.glass_snapshot.isNull() and picker.glass_snapshot.isGrayscale()
            QTest.mouseClick(picker, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
            assert not picker.isVisible() and current.isVisible()
            assert picker.snapshot.isNull() and not picker.companions
            app.sendPostedEvents(picker, QEvent.Type.DeferredDelete)
            QTest.mouseClick(calendar_button, Qt.MouseButton.LeftButton)
            picker = current.findChild(module.QDialog, 'yearOverlay')
        assert picker is not None and picker.isVisible()
        picker.show_date(module.dt.date(2027, 11, 1))
        november = picker.months[10]
        picker.month_scroll.ensureWidgetVisible(november, 5, 5)
        QTest.mouseClick(november.viewport(), Qt.MouseButton.LeftButton,
                         pos=november.visualItemRect(november.item(1, 4)).center())
        assert picker.selected == module.dt.date(2027, 11, 12)
        next(widget for widget in picker.findChildren(module.QPushButton)
             if widget.text() == 'Usar fecha').click()
        assert not picker.isVisible()
        assert date.date() == QDate(2027, 11, 12)

        clock = current.findChild(module.QTimeEdit)
        assert clock.parentWidget() is checkbox.parentWidget()
        assert not clock.isEnabled()
        QTest.mouseClick(clock.parentWidget(), Qt.MouseButton.LeftButton, pos=clock.geometry().center())
        assert checkbox.isChecked() and clock.isEnabled()
        checkbox.setChecked(False)

        start(current, (2027, 11, 12))

    dialog(first)
    assert center.cfg['target'] == '2027-11-12T00:00' and center.cfg['show_timer'] is True
    assert center.cfg['time_enabled'] is False
    if center._count_fits:
        assert center.count.isVisible()
    else:
        assert notices
    dialog(lambda current: next(widget for widget in current.findChildren(module.QPushButton)
                               if widget.text() == 'Detener').click())
    assert center.cfg['show_timer'] is False and not center.count.isVisible()
    assert center.cfg['target'] == '2027-11-12T00:00'

    dialog(lambda current: start(current, (2027, 11, 12), (13, 45)))
    assert center.cfg['target'] == '2027-11-12T13:45'
    assert center.cfg['show_timer'] and center.cfg['time_enabled'] is True

    def explicit_time_reopens(current):
        checkbox = next(widget for widget in current.findChildren(module.ClearCheckBox)
                        if widget.text() == 'Elegir una hora')
        assert checkbox.isChecked() and current.findChild(module.QTimeEdit).time() == QTime(13, 45)
        current.reject()

    dialog(explicit_time_reopens)

    dialog(lambda current: start(current, (2027, 11, 12), (0, 0)))
    assert center.cfg['target'] == '2027-11-12T00:00' and center.cfg['time_enabled'] is True

    def disable_explicit_midnight(current):
        checkbox = next(widget for widget in current.findChildren(module.ClearCheckBox)
                        if widget.text() == 'Elegir una hora')
        assert checkbox.isChecked() and current.findChild(module.QTimeEdit).time() == QTime(0, 0)
        checkbox.setChecked(False)
        assert not current.findChild(module.QTimeEdit).isEnabled()
        next(widget for widget in current.findChildren(module.QPushButton)
             if widget.text() == 'Empezar').click()

    dialog(disable_explicit_midnight)
    assert center.cfg['target'] == '2027-11-12T00:00' and center.cfg['time_enabled'] is False

    def disabled_midnight_reopens(current):
        checkbox = next(widget for widget in current.findChildren(module.ClearCheckBox)
                        if widget.text() == 'Elegir una hora')
        assert not checkbox.isChecked() and current.findChild(module.QTimeEdit).time() == QTime(0, 0)
        current.reject()

    dialog(disabled_midnight_reopens)

    assert center.restore_preferences({'target': '2027-11-12T23:59'})
    assert center.cfg['time_enabled'] is True
    assert center.restore_preferences({'target': '2027-11-12T00:00'})
    assert center.cfg['time_enabled'] is False
    assert center.restore_preferences({'target': '2027-11-12T00:00', 'time_enabled': True})
    assert center.cfg['time_enabled'] is True

    center.cfg['target'] = '2027-11-12T23:59'
    center.cfg['time_enabled'] = True

    def legacy(current):
        checkbox = next(widget for widget in current.findChildren(module.QCheckBox)
                        if widget.text() == 'Elegir una hora')
        assert checkbox.isChecked()
        assert next(widget for widget in current.findChildren(module.QPushButton)
                    if widget.text() == 'Detener').isEnabled()
        checkbox.setChecked(False)
        assert current.findChild(module.QTimeEdit).time() == QTime(0, 0)
        checkbox.setChecked(True)
        assert current.findChild(module.QTimeEdit).time() == QTime(23, 59)
        next(widget for widget in current.findChildren(module.QPushButton)
             if widget.text() == 'Empezar').click()

    dialog(legacy)
    assert center.cfg['target'] == '2027-11-12T23:59' and center.cfg['time_enabled'] is True
    old_show_count = center._show_count
    center._show_count = lambda: False
    notices.clear()
    dialog(lambda current: start(current, (2027, 11, 12)))
    assert notices and 'queda oculto' in notices[-1]
    center._show_count = old_show_count
    center.tray.hide()
    center.window.close()
    center.count.close()
    print('Timer: checkboxes, persistencia de 00:00 y migración por hora histórica correctas.')
