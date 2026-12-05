"""Exercise navigation and library changes against isolated user data."""
import importlib.machinery
import importlib.util
from ctypes import addressof, wintypes
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize
from PySide6.QtGui import QColor, QEnterEvent, QFont, QImage, QKeyEvent, QPalette, QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest


root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'src'))
from windows_glass import energy_saver_active, forward_wheel


def power_on_battery(pointer):
    status = pointer._obj
    status.ac = 0
    status.percentage = 45
    status.saving = saving
    return True


with patch('windows_glass.get_power', side_effect=power_on_battery):
    for saving in (0, 1):
        assert energy_saver_active() == bool(saving)

def window_bounds(hwnd, pointer):
    left, top, right, bottom = rectangles[hwnd]
    rect = pointer._obj
    rect.left, rect.top, rect.right, rect.bottom = left, top, right, bottom
    return True


def own_process(hwnd, pointer):
    pointer._obj.value = os.getpid() if hwnd == 10 else os.getpid() + 1
    return 1


# Wheel over a negative desktop coordinate. A higher window on a different
# monitor must be skipped, even when it has focus.
rectangles = {20: (0, 0, 1600, 900), 30: (-1600, 0, 0, 900)}
wheel_position = (-50 & 0xffff) | (350 << 16)
native_wheel = SimpleNamespace(lParam=wheel_position, wParam=120 << 16, message=0x020A)
with patch('windows_glass.window_at', return_value=10) as hit, \
        patch('windows_glass.root_window', side_effect=lambda hwnd, _: hwnd), \
        patch('windows_glass.window_thread', side_effect=own_process), \
        patch('windows_glass.next_window', side_effect=lambda hwnd, _: {10: 20, 20: 30}.get(hwnd)), \
        patch('windows_glass.window_rect', side_effect=window_bounds), \
        patch('windows_glass.is_external_window', return_value=True), \
        patch('windows_glass.get_style', return_value=0), \
        patch('windows_glass.get_dwm_attribute'), patch('windows_glass.to_client', return_value=False), \
        patch('windows_glass.window_class', return_value=0), \
        patch('windows_glass.foreground_window', return_value=20) as foreground, \
        patch('windows_glass.post_message', return_value=True) as post:
    assert forward_wheel(native_wheel)
    post.assert_called_once_with(30, native_wheel.message, native_wheel.wParam, wheel_position)
    foreground.assert_not_called()
    post.reset_mock()
    rectangles[30] = (0, 0, 1000, 800)
    assert not forward_wheel(native_wheel)
    post.assert_not_called()
    hit.return_value = 20
    assert not forward_wheel(native_wheel)
    post.assert_not_called()


with TemporaryDirectory() as temporary:
    os.environ['APPDATA'] = os.environ['LOCALAPPDATA'] = temporary
    os.environ['CICERON_HOME'] = str(Path(temporary) / 'Aplicacion')
    loader = importlib.machinery.SourceFileLoader('ciceron_centro', str(root / 'src' / 'ciceron.pyw'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.write(module.CONFIG, dict(module.DEFAULT, show_timer=False, glass=False))
    app = module.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    # Keep navigation tests independent from a real DXGI/COM desktop-capture
    # worker; capture setup and teardown are verified with focused mocks below.
    capture_patcher = patch('edge_dock.DockBackdropCapture')
    capture_worker = capture_patcher.start()
    capture_worker.return_value.latest = None
    capture_worker.return_value.lens = None
    with patch.object(module.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=True):
        center = module.App()
    assert center.library_summary.text() == ''
    kernel = module.ctypes.windll.kernel32
    kernel.CreateEventW.argtypes = [module.ctypes.c_void_p, module.ctypes.c_int, module.ctypes.c_int, module.ctypes.c_wchar_p]
    kernel.CreateEventW.restype = module.ctypes.c_void_p
    kernel.SetEvent.argtypes = [module.ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [module.ctypes.c_void_p]
    kernel.WaitForSingleObject.argtypes = [module.ctypes.c_void_p, module.ctypes.c_ulong]
    kernel.WaitForSingleObject.restype = module.ctypes.c_ulong
    event = kernel.CreateEventW(None, False, False, None)
    assert event
    activated = []
    watcher = module.watch_activation_event(app, kernel, event, lambda: activated.append(True),
                                            read_power=lambda: False)
    assert not module.activation_event_signaled(kernel, event)
    kernel.SetEvent(event)
    QTest.qWait(350)
    assert activated == [True]
    assert not module.activation_event_signaled(kernel, event)
    watcher.stop()
    saving = module.watch_activation_event(app, kernel, event, lambda: None, read_power=lambda: True)
    assert saving.interval() == 1000
    saving.stop()
    kernel.CloseHandle(event)
    assert center.dock.isVisible() and center.dock.handle.isVisible()
    assert center.dock.panel is None and center.dock.progress == 0.0
    assert not center.timer.isActive()
    previous_cfg = center.cfg.copy()
    center.cfg.update(target=(module.dt.datetime.now() + module.dt.timedelta(hours=2)).isoformat(),
                      show_timer=True, guardian=True)
    with patch.object(module, 'foreground', return_value='Editor') as foreground:
        center.tick()
        assert center.timer.interval() == 5000
        center.set_background_power(True)
        assert 14000 <= center.timer.interval() <= 15000
        assert foreground.call_count == 1
    center.cfg = previous_cfg
    center.set_background_power(False)
    assert not center.timer.isActive()
    tray_actions = [action.text() for action in center.tray.contextMenu().actions()
                    if not action.isSeparator()]
    assert tray_actions == [
        'Ocultar barra lateral', 'Captura de pantalla · 20 segundos', 'Salir'
    ]
    center.glass_control.setChecked(True)
    center.update_tray_actions()
    center.photo_action.trigger()
    assert module.capture_mode() and center.photo_timer.interval() == 20000
    assert center.photo_timer.isActive()
    center.photo_timer.timeout.emit()
    assert not module.capture_mode() and not center.photo_timer.isActive()

    center.photo_action.trigger()
    center.capture_control.setChecked(False)
    center.update_tray_actions()
    assert module.capture_mode() and not app.property('capturePrivate')
    assert center.photo_action.isEnabled() and center.photo_timer.isActive()
    center.photo_timer.timeout.emit()
    assert not module.capture_mode() and not center.photo_timer.isActive()
    assert app.property('capturePrivate')
    saved, _ = module.read(module.CONFIG, {})
    assert saved['include_in_captures'] is False
    center.capture_control.setChecked(True)
    center.update_tray_actions()
    assert not app.property('capturePrivate') and center.photo_action.isEnabled()
    center.glass_control.setChecked(False)
    assert center.dock_visibility_action.text() == 'Ocultar barra lateral'
    from app_packages import atomic_json, create_package
    payload = Path(temporary) / 'miniapp'
    payload.mkdir()
    (payload / 'open.pyw').write_text('pass\n', encoding='utf-8')
    atomic_json(payload / 'ciceron.json', {
        'schema': 1, 'id': 'local.desde-codigo', 'version': '1.0.0', 'name': 'Desde código',
        'entrypoint': 'open.pyw', 'python': '3.12',
    })
    archive = Path(temporary) / 'miniapp.ciceron'
    create_package(payload, archive)
    assert not center.managed_apps
    module.PackageStore(center.packages.root, center.packages.data).install(archive)
    with patch.object(center, 'launch') as package_launch:
        module.request_launch(module.LAUNCH_REQUESTS, 'local.desde-codigo')
        center.launch_requested_apps()
    package_launch.assert_called_once_with(center.managed_apps[0])
    with patch.object(center, 'launch') as package_launch:
        icon = next(entry for entry in center.dock.entries if entry.accessibleName() == 'Desde código')
        icon.click()
    package_launch.assert_called_once_with(center.managed_apps[0])
    center.packages.remove('local.desde-codigo')
    center.reload_packages()
    center.render()
    center.open_center()
    for _ in range(30):
        panel = center.dock.panel
        if panel is not None and panel.windowOpacity() == 1.0:
            break
        QTest.qWait(40)
    assert center.dock.panel.key == 'settings'
    assert set(center.page_ids) == {'general', 'settings', 'status'}
    assert center.banner.isAncestorOf(center.import_button)
    assert center.app_search.isHidden()
    assert center.import_button.parentWidget().findChildren(module.QPushButton) == [center.import_button]

    # Import Happy Birthday, export it from its card, remove it and import the ZIP again.
    birthday = Path(temporary) / 'Happy Birthday.ciceron'
    create_package(root / 'paquetes' / 'happy-birthday', birthday)
    with patch.object(module.QFileDialog, 'getOpenFileNames', return_value=([str(birthday)], '')), \
            patch.object(module, 'app_message') as imported:
        center.import_button.click()
    assert 'Se instaló «Happy Birthday»' in imported.call_args.args[2]
    item = center.managed_apps[0]
    assert item['name'] == 'Happy Birthday' and center.birthday_host.agenda is not None
    birthday_icon = next(entry for entry in center.dock.entries if entry.accessibleName() == 'Happy Birthday')
    assert birthday_icon.light_icon is None and not birthday_icon.icon().isNull()
    assert not center.app_icon(item).pixmap(40, 40).isNull()
    old_item = dict(item, package=dict(item['package'], version='1.1.9'))
    with patch.object(center, 'managed_apps', [old_item]), patch.object(center.packages, 'launch') as external:
        center.launch(old_item)
        external.assert_not_called()
        assert center.dock.panel.content is center.birthday_host.agenda
        menu_actions = [action.text() for menu in center.dock.panel.content.findChildren(module.QMenu)
                        for action in menu.actions()]
        assert 'Exportar CSV…' in menu_actions and 'Iniciar con Windows' not in menu_actions
    center.dock.panel.close()
    with patch.dict(center.cfg, {'dock_expand_mode': 'hover'}):
        center.show_edge_dock()
        dock = center.dock
        dock.progress = dock.transition_to = 1.0
        for _ in range(2):
            dock.set_apps_expanded(True)
            dock.position_on_edge()
            birthday_icon = next(entry for entry in dock.rows if entry.panel_key == item['package']['id'])
            with patch('edge_dock.QCursor') as cursor:
                cursor.pos.return_value = birthday_icon.mapToGlobal(birthday_icon.rect().center())
                birthday_icon.click()
                opened = dock.panel
                assert opened.content is center.birthday_host.agenda
                assert dock.panel_anchor(opened.key) is birthday_icon
                cursor.pos.return_value = opened.frameGeometry().center()
                dock.update_apps_hover(10)
                dock.update_apps_hover(11)
                assert dock.apps_expanded and dock.panel is opened
                cursor.pos.return_value = dock.footer.mapToGlobal(dock.footer.rect().center())
                dock.update_apps_hover(12)
                dock.update_apps_hover(12 + dock.APPS_LEAVE_DELAY + .01)
                assert dock.apps_expanded and dock.panel is opened
                birthday_icon.click()
                assert dock.panel is None
                dock.update_apps_hover(13)
                dock.update_apps_hover(13 + dock.APPS_LEAVE_DELAY + .01)
                assert dock.apps_expanded  # The pointer is still on the footer.
                cursor.pos.return_value = dock.mapToGlobal(QPoint(-80, 0))
                dock.update_apps_hover(14)
                dock.update_apps_hover(14 + dock.APPS_LEAVE_DELAY + .01)
                assert not dock.apps_expanded and dock.panel is None
    center.show_edge_dock()
    center.open_page('general')
    row = center.library_rows.itemAt(0).widget()
    more = row.findChild(module.QPushButton, 'more')
    options = more.menu()
    open_birthday = next(button for button in row.findChildren(module.QPushButton) if button.text() == 'Abrir')
    timer_card = center.window.findChild(module.QFrame, 'clockCard')
    open_timer = next(button for button in timer_card.findChildren(module.QPushButton) if button.text() == 'Abrir')
    module.QApplication.processEvents()
    assert more.geometry().right() < open_birthday.geometry().left()
    assert open_birthday.mapTo(center.window, open_birthday.rect().topRight()).x() == (
        open_timer.mapTo(center.window, open_timer.rect().topRight()).x())
    exported = Path(temporary) / 'Happy Birthday.zip'
    with patch.object(module.QFileDialog, 'getSaveFileName', return_value=(str(exported), 'Archivo ZIP (*.zip)')), \
            patch('package_ui.app_message') as exported_message:
        next(action for action in options.actions() if action.text() == 'Exportar app…').trigger()
    assert exported.is_file() and exported_message.call_args.args[1] == 'App exportada'
    with patch.object(module, 'confirm_uninstall', return_value=True):
        next(action for action in options.actions() if action.text() == 'Desinstalar app…').trigger()
    assert not center.managed_apps and center.birthday_host is None
    with patch.object(module.QFileDialog, 'getOpenFileNames', return_value=([str(exported)], '')), \
            patch.object(module, 'app_message') as imported:
        center.import_button.click()
    assert 'Se instaló «Happy Birthday»' in imported.call_args.args[2]
    with patch.object(module, 'confirm_uninstall', return_value=True):
        center.remove(center.managed_apps[0])

    # The existing package ID uses the internal editor and keeps its portable note.
    center.packages.install(root / 'paquetes' / 'ejemplo')
    center.reload_packages()
    notes_item, = center.managed_apps
    center.refresh_dock()
    notes_shortcut = next(entry for entry in center.dock.entries if entry.accessibleName() == notes_item['name'])
    assert notes_shortcut.light_icon is not None
    note_path = center.packages.data_folder(notes_item['package']) / 'nota.txt'
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text('Nota existente', encoding='utf-8')
    old_notes = dict(notes_item, package=dict(notes_item['package'], version='1.1.0'))
    with patch.object(center.packages, 'launch') as external:
        center.launch(old_notes)
        notes = center.notes_dialog
        assert notes.isVisible() and notes.editor.toPlainText() == 'Nota existente'
        assert notes.windowType() == module.Qt.WindowType.Tool
        button = notes.minimize_button
        assert notes.findChildren(module.QPushButton) == [button]
        assert button.isVisible() and notes.childAt(button.geometry().center()) is button
        assert not button.hitButton(QPoint()) and button.hitButton(button.rect().center())
        assert button.size() == QSize(30, 30) and button.hitButton(QPoint(2, 15)), (button.size(), button.mask().boundingRect())
        assert button.y() == notes.width() - button.x() - button.width() == 6
        assert notes.editor.pos() == QPoint(13, 13)
        assert notes.editor.font().weight() == QFont.Weight.Normal
        assert notes.editor.palette().color(QPalette.ColorRole.Text).name() == '#ffffff'
        notes.editor.setPlainText('W' * 260)
        app.processEvents()
        document = notes.editor.document()
        block = document.firstBlock()
        document.documentLayout().blockBoundingRect(block)
        lines = [block.layout().lineAt(i) for i in range(block.layout().lineCount())]
        assert lines[0].width() < lines[-1].width() and len(lines) > 3
        assert notes.editor.horizontalScrollBar().maximum() == 0
        assert not notes.editor.horizontalScrollBar().isVisible()
        assert notes.editor.toPlainText() == 'W' * 260
        notes.editor.setPlainText('Nota existente')
        sample = QImage(10, 10, QImage.Format.Format_Grayscale8)
        sample.fill(QColor('#fafafa'))
        notes.confirm_material(sample)
        assert notes.light_material and notes.material_tint().red() > notes.material_tint().blue() > 220
        assert notes.editor.palette().color(QPalette.ColorRole.Text).name() == '#171614'
        sample.fill(QColor('#222222'))
        notes.confirm_material(sample)
        assert not notes.light_material and notes.editor.palette().color(QPalette.ColorRole.Text).name() == '#ffffff'
        indicator = notes.scroll_indicator
        assert indicator.testAttribute(module.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert indicator.position() is None
        notes.editor.setPlainText('Línea\n' * 50)
        app.processEvents()
        scroll = notes.editor.verticalScrollBar()
        assert scroll.maximum() > 0 and not scroll.isVisible()
        assert indicator.height() == 30 and indicator.geometry().top() > button.geometry().bottom()
        assert indicator.position() == 0
        viewport = notes.editor.viewport()
        pointer = QPoint(15, 25)
        for pixels, angle, phase in ((QPoint(), QPoint(0, -120), module.Qt.ScrollPhase.NoScrollPhase),
                                      (QPoint(0, -65), QPoint(), module.Qt.ScrollPhase.ScrollUpdate)):
            scroll.setValue(scroll.minimum())
            position = indicator.position()
            wheel = QWheelEvent(QPointF(pointer), QPointF(viewport.mapToGlobal(pointer)), pixels, angle,
                                module.Qt.MouseButton.NoButton, module.Qt.KeyboardModifier.NoModifier, phase, False)
            app.sendEvent(viewport, wheel)
            assert scroll.value() > scroll.minimum()
            assert indicator.position() > position
        with patch.object(notes, 'start_window_move', return_value=True) as move:
            QTest.mouseClick(notes.editor.viewport(), module.Qt.MouseButton.LeftButton,
                             module.Qt.KeyboardModifier.ControlModifier, QPoint(12, 30))
            QTest.mouseClick(button, module.Qt.MouseButton.LeftButton,
                             module.Qt.KeyboardModifier.ControlModifier, button.rect().center())
            assert move.call_count == 2 and notes.isVisible()
        notes.editor.setPlainText('Guardada automáticamente')
        assert notes.autosave.isActive()
        notes.autosave.timeout.emit()
        assert note_path.read_text(encoding='utf-8') == 'Guardada automáticamente'
        notes.editor.setPlainText('Guardada al minimizar')
        notes.minimize_button.click()
        assert not notes.isVisible() and center.notes_dialog is notes
        assert note_path.read_text(encoding='utf-8') == 'Guardada al minimizar'
        center.launch(notes_item)
        assert center.notes_dialog is notes and notes.isVisible()
        external.assert_not_called()
    notes.editor.setPlainText('Guardada al cerrar')
    assert center.close_notes() and center.notes_dialog is None
    assert note_path.read_text(encoding='utf-8') == 'Guardada al cerrar'
    with patch.object(module, 'confirm_uninstall', return_value=True):
        center.remove(notes_item)
    assert not center.managed_apps and note_path.is_file()

    notes_card = center.window.findChild(module.QFrame, 'notesCard')
    notes_card.findChild(module.QPushButton).click()
    notes = center.notes_dialog
    assert notes.isVisible() and notes.editor.toPlainText() == 'Guardada al cerrar'
    assert notes.windowFlags() & module.Qt.WindowType.WindowStaysOnTopHint
    shortcut = next(entry for entry in center.dock.entries if entry.accessibleName() == 'Notas')
    shortcut.click()
    assert center.notes_dialog is notes and not notes.isVisible()
    notes.editor.setPlainText('Borrador')
    with patch.object(notes.autosave, 'start', wraps=notes.autosave.start) as restart:
        notes.editor.setPlainText('Borrador breve')
        restart.assert_not_called()
    notes.minimize_button.click()
    assert center.notes_dialog is notes and not notes.isVisible()
    assert note_path.read_text(encoding='utf-8') == 'Borrador breve'
    shortcut.click()
    assert center.notes_dialog is notes and notes.isVisible()
    large_note = 'Revisión de mediciones 📐\n' * 12_000
    notes.editor.setPlainText(large_note)
    with patch('notes_ui.QSaveFile') as output:
        output.return_value.open.return_value = False
        output.return_value.errorString.return_value = 'Disco no disponible'
        assert not notes.save() and notes.autosave.isActive()
        assert note_path.read_text(encoding='utf-8') == 'Borrador breve'
        assert notes.editor.toPlainText() == large_note
    notes.autosave.timeout.emit()
    assert note_path.read_text(encoding='utf-8') == large_note
    assert center.close_notes()

    for name, index in center.page_ids.items():
        center.nav.button(index).click()
        assert center.pages.currentIndex() == index, name

    center.select_page('settings')
    wheel_filter = center.wheel_filter
    msg = wintypes.MSG()
    msg.hWnd = 100
    with patch('edge_dock.window_belongs_to', return_value=False), \
            patch('edge_dock.QApplication.widgetAt', return_value=center.window), \
            patch('edge_dock.forward_wheel', return_value=True) as forward:
        msg.message = 0x0021  # click while the other app still owns focus
        assert wheel_filter.nativeEventFilter(b'windows_generic_MSG', addressof(msg)) == (False, 0)
        msg.message = 0x020A  # wheel over Ajustes while Cicerón has focus
        assert wheel_filter.nativeEventFilter(b'windows_generic_MSG', addressof(msg)) == (True, 0)
        assert forward.call_count == 1 and forward.call_args.args[0].hWnd == 100
    theme = next(widget for widget in center.window.findChildren(module.QComboBox)
                 if widget.accessibleName() == 'Tema')
    theme.setCurrentIndex(theme.findData('dark'))
    assert center.window.dark
    timer_dialog = center.goal_dialog(attached=True)
    date_editor = timer_dialog.findChild(module.QDateEdit).lineEdit()
    time_editor = timer_dialog.findChild(module.QTimeEdit).lineEdit()
    assert 'color:' not in date_editor.styleSheet()
    assert 'color:' not in time_editor.styleSheet()
    timer_dialog.close()
    timer_dialog.deleteLater()
    assert module.read(module.CONFIG, {})[0]['theme'] == 'dark'
    assert not any(btn.text() == 'Aplicaciones instaladas de Windows'
                   for btn in center.window.findChildren(module.QPushButton))
    center.select_page('status')
    app.processEvents()
    page = center.pages.currentWidget()
    bar = page.verticalScrollBar()
    assert bar.maximum() > 0
    msg.message = 0x020A  # Wheel over a page with internal scroll stays in Cicerón.
    with patch('edge_dock.QApplication.widgetAt', return_value=page.viewport()), \
            patch('edge_dock.forward_wheel') as forward:
        assert wheel_filter.nativeEventFilter(b'windows_generic_MSG', addressof(msg)) == (False, 0)
        forward.assert_not_called()
    wheel = QWheelEvent(QPointF(10, 10), QPointF(), QPoint(), QPoint(0, -120),
                        module.Qt.MouseButton.NoButton, module.Qt.KeyboardModifier.NoModifier,
                        module.Qt.ScrollPhase.NoScrollPhase, False)
    app.sendEvent(page.viewport(), wheel)
    assert wheel.isAccepted() and bar.value() == 0
    QTest.qWait(200)
    assert bar.value() > 0
    # Reversing the wheel must discard movement queued in the old direction.
    bar.setRange(0, 1000)
    bar.setValue(400)
    for _ in range(3):
        app.sendEvent(page.viewport(), wheel)
    assert page.wheel_animation.target > 400
    reverse = QWheelEvent(QPointF(10, 10), QPointF(), QPoint(), QPoint(0, 120),
                          module.Qt.MouseButton.NoButton, module.Qt.KeyboardModifier.NoModifier,
                          module.Qt.ScrollPhase.NoScrollPhase, False)
    app.sendEvent(page.viewport(), reverse)
    assert page.wheel_animation.target < bar.value()
    bar.setMaximum(0)
    assert not page.wheel_animation.running
    for tool in ('clock', 'browser', 'effects'):
        module.request_launch(module.LAUNCH_REQUESTS, tool, builtin=True)
        center.launch_requested_apps()
        opened = center.dock.panel
        assert opened.key == tool and opened.isVisible()
        if tool == 'clock':
            timer = opened.content
            more = next(button for button in timer.findChildren(module.QPushButton) if button.text() == 'Opciones')
            initial = opened.geometry()
            bars = (opened.scroll.horizontalScrollBar(), opened.scroll.verticalScrollBar())
            with patch.object(center.dock, 'motion_enabled', False):
                more.click()
                app.processEvents()
                assert opened.content is timer and opened.subpanel is None
                assert opened.y() <= initial.y() and opened.height() > initial.height()
                assert center.dock.current_screen().availableGeometry().contains(opened.geometry())
                assert opened.scroll.viewport().width() >= timer.minimumSizeHint().width()
                assert all(bar.maximum() == 0 and not bar.isVisible() for bar in bars)
                more.click()
                assert opened.geometry() == initial
            with (patch.object(center.dock, 'motion_enabled', True),
                  patch.object(center.dock, 'pointer_over_dock', return_value=True)):
                more.click()
                assert opened.resize_animation.running
                assert not any(bar.isVisible() for bar in bars)
                QTest.qWait(45)
                assert not any(bar.isVisible() for bar in bars)
                QTest.qWait(180)
                assert not opened.resize_animation.running and opened.height() > initial.height()
                assert all(bar.maximum() == 0 and not bar.isVisible() for bar in bars)
                more.click()
                assert not any(bar.isVisible() for bar in bars)
                QTest.qWait(220)
                assert opened.geometry() == initial
        if tool == 'browser':
            browser = opened.content
            title = browser.findChild(module.QLabel, 'title')
            indicator = browser.status_indicator
            assert indicator.isVisible()
            assert indicator.geometry().right() == browser.toggle.geometry().right()
            assert abs(indicator.geometry().center().y() - title.geometry().center().y()) <= 1
            dots = indicator.grab().toImage()
            assert dots.pixelColor(dots.rect().center()).name() == '#e5656c'
            initial = opened.geometry()
            with patch.object(center.dock, 'motion_enabled', False):
                margin = initial.height() - browser.toggle.mapTo(opened, browser.toggle.rect().bottomLeft()).y() - 1
                assert abs(margin - (opened.CONTENT_MARGIN + 14)) <= 3
                sessions = [{'browser': f'Navegador de pruebas con un nombre largo {index}', 'enabled': True}
                            for index in range(4)]
                with patch('browser_ui.bridge.sessions', return_value=sessions):
                    browser.refresh()
                    QTest.qWait(80)
                    assert opened.height() > initial.height()
                with patch('browser_ui.bridge.sessions', return_value=[]):
                    browser.refresh()
                    QTest.qWait(80)
                    assert abs(opened.height() - initial.height()) <= 4
                initial = opened.geometry()
                browser.options_button.click()
                assert browser.options.isVisible() and browser.options.window() is opened
                assert opened.y() <= initial.y() and opened.height() > initial.height()
                assert center.dock.current_screen().availableGeometry().contains(opened.geometry())
                browser.options_button.click()
                assert opened.geometry() == initial
        module.request_launch(module.LAUNCH_REQUESTS, tool, builtin=True)
        center.launch_requested_apps()
        assert center.dock.panel is opened
    center.open_center()
    center.dock.hide()
    assert not center.dock.isVisible()
    QTest.mouseClick(center.count, module.Qt.MouseButton.LeftButton)
    app.processEvents()
    assert center.dock.isVisible()
    assert center.dock.panel is None and center.dock.pending_panel[0] == 'clock'
    center.open_tool('clock', from_start=True)
    assert center.dock.pending_panel[0] == 'clock'
    for _ in range(30):
        panel = center.dock.panel
        if panel is not None and panel.windowOpacity() == 1.0:
            break
        QTest.qWait(40)
    assert center.dock.panel is not None and center.dock.panel.key == 'clock'
    assert center.dock.panel.content.property('dockEmbedded') is True
    assert center.dock.panel.windowOpacity() == 1.0
    if center.dock.glass_enabled:
        assert not center.dock.panel.open_animation.running
    QTest.mouseClick(center.count, module.Qt.MouseButton.LeftButton)
    app.processEvents()
    assert center.dock.panel is None

    paths = [Path(temporary) / name for name in ('Editor.cmd', 'Notas.cmd', 'Nuevo.cmd')]
    for path in paths:
        path.write_text('@echo off\n', encoding='utf-8')
    center.open_page('general')
    for _ in range(30):
        if center.window.isVisible():
            break
        QTest.qWait(30)
    assert center.window.isVisible()
    with patch.object(module.QFileDialog, 'getOpenFileNames', return_value=([str(paths[0]), str(paths[1])], '')):
        center.import_button.click()
    assert [item['name'] for item in center.apps] == ['Editor', 'Notas']
    center.search_button.click()
    search_row = center.app_search.parentWidget()
    for _ in range(50):
        if not search_row.animation.running:
            break
        QTest.qWait(20)
    assert not center.app_search.isHidden()
    assert center.app_search.parentWidget() is center.search_button.parentWidget()
    assert center.app_search.width() > 100
    assert center.app_search.geometry().right() < center.search_button.x()
    assert center.import_button.parentWidget().isHidden()
    with patch.object(module.QInputDialog, 'getText', return_value=('Edición, CLASES', True)):
        center.edit_app_tags(center.apps[1])
    center.app_search.setText('edicion clases')
    assert center.library_rows.count() == 1
    assert 'Etiquetas: Edición, CLASES' in center.library_rows.itemAt(0).widget().toolTip()
    center.app_search.setText('examenes')
    assert center.library_rows.count() == 0
    assert not center.builtin_cards[0][0].isHidden()
    center.search_button.click()
    for _ in range(50):
        if center.app_search.isHidden():
            break
        QTest.qWait(20)
    assert center.app_search.isHidden() and not center.app_search.text()
    assert not center.import_button.parentWidget().isHidden()
    center.show_app_search()
    QTest.keyClick(center.app_search, module.Qt.Key.Key_Escape)
    assert not center.search_button.isChecked() and center.dock.panel.key == 'settings'
    center.search_button.click()
    QTest.mouseClick(center.banner.findChild(module.QLabel, 'heroTitle'), module.Qt.MouseButton.LeftButton)
    for _ in range(50):
        if center.app_search.isHidden():
            break
        QTest.qWait(20)
    assert center.app_search.isHidden() and not center.search_button.isChecked()
    center.search_button.click()
    center.app_search.setText('NOTAS')
    assert center.library_rows.count() == 1
    row = center.library_rows.itemAt(0).widget()
    assert row.objectName() == 'appCard'
    for card in (row, *(frame for frame, _ in center.builtin_cards)):
        identity = card.findChild(module.AppCardIdentity)
        assert identity is not None and not identity.badge.pixmap().isNull()
        assert {label.objectName() for label in identity.findChildren(module.QLabel)} == {
            'appCardIcon', 'heading', 'muted',
        }
    more = next(btn for btn in row.findChildren(module.QPushButton) if btn.menu() is not None)
    with patch.object(module.QInputDialog, 'getText', return_value=('Notas rápidas', True)):
        more.menu().actions()[0].trigger()
    assert center.apps[1]['name'] == 'Notas rápidas'
    with patch.object(module.QFileDialog, 'getOpenFileName', return_value=(str(paths[2]), '')):
        center.relink_app(center.apps[1])
    assert Path(center.apps[1]['path']) == paths[2]
    with patch.object(module.QMessageBox, 'question', return_value=module.QMessageBox.StandardButton.Yes):
        center.remove(center.apps[1])
    assert len(center.apps) == 1 and paths[2].is_file()
    stored_apps = module.read(module.APPS, [])[0]
    reloaded_apps = [dict(item, path=str(module.resolve_app_path(item['path']))) for item in stored_apps]
    assert len(reloaded_apps) == len(center.apps)
    for saved, runtime in zip(reloaded_apps, center.apps):
        assert {key: value for key, value in saved.items() if key != 'path'} == {
            key: value for key, value in runtime.items() if key != 'path'}
        assert Path(saved['path']) == Path(runtime['path'])

    center.open_page('settings')
    chooser = next(widget for widget in center.window.findChildren(module.QComboBox)
                   if widget.accessibleName() == 'Versión de la interfaz')
    center.capture_control.setChecked(False)
    assert app.property('capturePrivate')
    chooser.setCurrentIndex(chooser.findData('v1'))
    app.processEvents()
    app.processEvents()
    assert center.dock.isVisible() and center.window.isVisible()
    assert center.dock.panel.key == 'settings' and center.dock.panel.content is center.window
    assert center.window.property('dockEmbedded') is True
    assert center.window.monochrome and not center.window.glass and not center.window.dark
    assert not app.property('capturePrivate') and not center.capture_control.isEnabled()
    center.update_tray_actions()
    assert not center.photo_action.isEnabled()
    assert not center.glass_control.isEnabled() and not center.glass_control.isChecked()
    assert not center.theme_control.isEnabled()
    assert 'QLabel#heroTitle { color: #242424; }' in center.dock.panel.styleSheet()
    assert 'QFrame#clockCard { background: qlineargradient' not in center.dock.panel.styleSheet()
    assert center.dock.geometry().right() == center.dock.screen.availableGeometry().right()
    assert center.dock.panel.geometry().x() < center.dock.geometry().x()
    assert center.dock.panel.geometry().right() <= center.dock.geometry().right()
    panel = center.dock.panel
    dock_left = center.dock.x() + center.dock.optic_rect().left()
    panel_right = panel.x() + panel.optic_rect().right()
    assert abs(dock_left - panel_right - (center.dock.PANEL_GAP + 1)) <= 1
    primary = app.primaryScreen()
    right = Mock()
    right.devicePixelRatio.return_value = 1
    right.geometry.return_value = QRect(primary.geometry().right() + 1, -100, 1280, 720)
    right.availableGeometry.return_value = right.geometry().adjusted(0, 0, 0, -48)
    with patch('edge_dock.QApplication.screens', return_value=[right, primary]):
        center.dock.update_screen()
        assert center.dock.screen is right
        assert center.dock.geometry().right() == right.availableGeometry().right()
        assert center.dock.y() + center.dock.handle_center_y == right.geometry().center().y()
        assert panel.geometry().right() <= center.dock.geometry().right()
        right.geometry.return_value.moveRight(primary.geometry().left() - 1)
        center.dock.update_screen()
        assert center.dock.screen is primary
        right.devicePixelRatio.return_value = 2
        right.geometry.return_value = QRect(primary.geometry().x() - 20, primary.geometry().bottom() + 1,
                                           round(primary.geometry().width() * primary.devicePixelRatio() / 2) + 32,
                                           720)
        assert center.dock.rightmost_screen() is right
        compact = QRect(primary.geometry().right() + 1, -100, 280, 220)
        right.geometry.return_value = right.availableGeometry.return_value = compact
        center.dock.update_screen()
        app.processEvents()
        assert compact.contains(center.dock.geometry()) and compact.contains(panel.geometry())
        assert panel.scroll.horizontalScrollBar().maximum() > 0
        assert panel.scroll.verticalScrollBar().maximum() > 0
    center.dock.update_screen()
    assert module.read(module.CONFIG, {})[0]['ui_version'] == 'v1'
    center.open_center()
    assert center.dock.panel.key == 'settings' and center.window.isVisible()
    assert center.pages.currentIndex() == center.page_ids['general']
    center.open_center()
    assert center.dock.panel.key == 'settings'
    center.open_page('settings')
    chooser.setCurrentIndex(chooser.findData('v2'))
    app.processEvents()
    app.processEvents()
    assert center.dock.isVisible() and center.window.isVisible()
    assert not center.window.monochrome and center.window.dark
    assert app.property('capturePrivate') and center.capture_control.isEnabled()
    center.capture_control.setChecked(True)
    assert center.glass_control.isEnabled() and not center.glass_control.isChecked()
    assert center.theme_control.isEnabled()
    assert center.dock.geometry().right() == center.dock.screen.availableGeometry().right()
    assert [entry.accessibleName() for entry in center.dock.entries] == [
        'Timer', 'Navegador', 'Notas', 'Gadgets', 'Agenda', 'Editor']
    dock = center.dock
    assert dock.apps_toggle in dock.rows and dock.entries[-1] not in dock.rows
    assert not any(button.panel_key == 'calendar' for button in dock.rows)

    def arrow_screen_y():
        return dock.handle.mapToGlobal(QPoint()).y() + dock.handle.arrow_path().elementAt(1).y

    screen_middle = dock.screen.geometry().center().y()
    assert arrow_screen_y() == screen_middle
    original_geometry = dock.geometry()
    original_height = dock.capsule_height
    primary = dock.entries[:dock.primary_count] + [dock.apps_toggle]
    original_primary = [button.mapToGlobal(module.QPoint()) for button in primary]
    dock.apps_toggle.click()
    assert dock.apps_animation.running and dock.geometry() == original_geometry
    dock.apps_animation.curve.setCurrentTime(55)
    intermediate = dock.capsule_height
    assert original_height < intermediate < dock.apps_animation.target
    assert dock.geometry() == original_geometry
    assert arrow_screen_y() == screen_middle
    assert [button.mapToGlobal(module.QPoint()) for button in primary] == original_primary
    assert not dock.footer.isEnabled()
    dock.apps_toggle.click()
    assert dock.capsule_height == intermediate and dock.apps_animation.target == original_height
    assert dock.entries[-1].isHidden()
    for _ in range(20):
        if not dock.apps_animation.running:
            break
        QTest.qWait(15)
    assert dock.geometry() == original_geometry and dock.capsule_height == original_height
    dock.apps_toggle.click()
    for _ in range(20):
        if not dock.apps_animation.running:
            break
        QTest.qWait(15)
    assert dock.geometry() == original_geometry
    assert dock.capsule_height > original_height and dock.entries[-1].isVisible()
    assert dock.rows[-1] is dock.footer and dock.footer.isEnabled()
    assert dock.apps_toggle.y() < dock.entries[-1].y() < dock.footer.y()
    dock.apps_toggle.click()
    for _ in range(20):
        if not dock.apps_animation.running:
            break
        QTest.qWait(15)
    assert dock.geometry() == original_geometry and dock.capsule_height == original_height
    assert dock.entries[-1] not in dock.rows
    key = center.dock_app_key(center.apps[0])
    center.set_dock_pin(key, True)
    assert any(button.accessibleName() == 'Editor' for button in dock.rows)
    assert dock.apps_toggle in dock.rows
    assert any(entry.panel_key == 'calendar' and entry not in dock.rows for entry in dock.entries)
    assert key in module.read(module.CONFIG, {})[0]['dock_pins']
    center.set_dock_pin(key, False)
    assert dock.entries[-1] not in dock.rows
    arrangement = center.arrangement_control
    arrangement.setCurrentIndex(arrangement.findData(False))
    assert dock.entries[-1] in dock.rows and dock.apps_toggle not in dock.rows
    assert not center.dock_expand_control.isEnabled()
    arrangement.setCurrentIndex(arrangement.findData(True))
    expansion = center.dock_expand_control
    assert expansion.isEnabled()
    expansion.setCurrentIndex(expansion.findData('hover'))
    assert module.read(module.CONFIG, {})[0]['dock_expand_mode'] == 'hover'
    assert dock.rows[-1] is dock.apps_toggle and dock.footer not in dock.rows
    trigger = dock.apps_toggle
    last_primary = dock.entries[dock.primary_count - 1]
    opening_row = dock.entries[dock.primary_count]
    first_app = next(entry for entry in dock.entries if entry.panel_key == 'calendar')
    trigger_point = trigger.mapToGlobal(trigger.rect().center())
    gesture_viewport = dock.geometry()
    assert trigger.gesture_mark and trigger.height() < dock.footer.height()
    assert trigger.y() - last_primary.geometry().bottom() == 2
    assert dock.childAt(dock.mapFromGlobal(trigger_point)) is trigger
    beyond = QPoint(trigger.geometry().center().x(), trigger.geometry().bottom() + 3)
    dock.probe_apps_crossing(last_primary.geometry().center())
    dock.probe_apps_crossing(beyond + QPoint(trigger.width(), 0))
    assert not dock.apps_hover_timer.isActive()
    dock.probe_apps_crossing(last_primary.geometry().center())
    dock.probe_apps_crossing(beyond)
    assert dock.apps_hover_timer.isActive()
    dock.apps_hover_timer.stop()
    point = trigger.rect().center()
    with patch('edge_dock.QCursor') as cursor:
        cursor.pos.return_value = trigger.mapToGlobal(point)
        enter = QEnterEvent(QPointF(point), QPointF(point), QPointF(cursor.pos.return_value))
        app.sendEvent(trigger, enter)
        assert dock.apps_hover_timer.isActive() and not dock.apps_expanded
        assert dock.apps_hover_timer.interval() == 0
        cursor.pos.return_value = trigger.mapToGlobal(QPoint(point.x(), trigger.height() + 5))
        app.sendEvent(trigger, QEvent(QEvent.Type.Leave))
        assert dock.apps_hover_timer.isActive() and not dock.apps_expanded
        for _ in range(35):
            if dock.apps_expanded and not dock.apps_animation.running:
                break
            QTest.qWait(15)
        assert dock.apps_expanded and first_app.isVisible()
        assert trigger.isHidden() and trigger not in dock.rows
        assert opening_row.rect().contains(opening_row.mapFromGlobal(trigger_point))
        assert dock.rows[-1] is dock.footer and dock.footer.isVisible()
        assert dock.geometry() == gesture_viewport and arrow_screen_y() == screen_middle
        primary_point = dock.entries[0].mapToGlobal(dock.entries[0].rect().center())
        cursor.pos.return_value = primary_point
        dock.update_dock()
        assert dock.apps_expanded and dock.apps_leave_at is not None
        cursor.pos.return_value = trigger_point
        dock.update_dock()
        assert dock.apps_expanded and dock.apps_leave_at is None
        cursor.pos.return_value = primary_point
        dock.update_dock()
        dock.apps_leave_at -= 1
        dock.update_dock()
        assert not dock.apps_expanded and dock.apps_animation.target == dock.compact_height
        assert first_app.isVisible() and not first_app.isEnabled()
        dock.apps_animation.curve.setCurrentTime(45)
        dock.update_dock()
        assert not dock.apps_expanded
        cursor.pos.return_value = trigger_point
        dock.update_dock()
        assert dock.apps_expanded and dock.apps_animation.target > dock.compact_height
        assert first_app.isEnabled()
    first_app.click()
    assert dock.apps_expanded and dock.panel.key == 'calendar'
    gadgets = next(entry for entry in dock.entries if entry.panel_key == 'effects')
    QTest.mouseClick(gadgets, module.Qt.MouseButton.LeftButton)
    assert dock.apps_expanded and dock.panel.key == 'effects'
    gadgets.click()
    assert dock.apps_expanded and dock.panel is None
    center.open_page('settings')
    expansion.setCurrentIndex(expansion.findData('click'))
    assert not dock.apps_expanded and not dock.apps_hover_timer.isActive()
    dock.apps_toggle.click()
    assert dock.apps_expanded
    gadgets.click()
    assert dock.apps_expanded and dock.panel.key == 'effects'
    center.open_page('settings')
    note = {'name': 'Notas de ejemplo', 'path': str(paths[1]),
            'package': {'id': module.NOTES_ID, 'dock': {'visible': True, 'wheel': 'passthrough'}}}
    birthday = {'name': 'Happy Birthday', 'path': str(paths[2]),
                'package': {'id': module.BIRTHDAY_PACKAGE, 'dock': {'visible': True, 'wheel': 'passthrough'}}}
    with patch.object(center, 'library_apps', return_value=[birthday, *center.library_apps(), note]), \
            patch.object(center, 'app_icon', return_value=module.QIcon()):
        center.refresh_dock()
        assert [button.accessibleName() for button in dock.entries[dock.primary_count:]][:3] == [
            'Gadgets', 'Happy Birthday', 'Agenda']
    center.refresh_dock()
    limited = dock.visible_rows(5, expanded=True)
    assert len(limited) == 5 and dock.apps_library in limited and dock.footer in limited
    assert module.read(module.CONFIG, {})[0]['ui_version'] == 'v2'
    center.select_page('general')
    app.processEvents()
    assert not center.banner.property('controlMaterial') and center.library_summary.text() == ''
    v2_banner = center.banner.grab().toImage()
    v2_samples = tuple(v2_banner.pixelColor(v2_banner.width() - 36, y).rgba()
                       for y in (v2_banner.height() // 5, v2_banner.height() // 2))
    assert v2_samples[0] != v2_samples[1]
    v2_geometry = (center.banner.geometry().getRect(),
                   tuple((child.objectName(), child.geometry().getRect())
                         for child in center.banner.findChildren(module.QWidget)))
    center.select_page('settings')
    pages = center.pages
    active_page = pages.currentWidget()
    settings_panel = center.dock.panel
    settings_session = center.dock.panel_session
    chooser.setCurrentIndex(chooser.findData('v3'))
    app.processEvents()
    assert (center.dock.pure and center.window.glass and center.glass_control.isChecked()
            and not center.glass_control.isEnabled() and center.pages is pages)
    assert pages.currentWidget() is active_page and center.dock.panel.content is center.window
    assert center.dock.panel is settings_panel and center.dock.panel_session == settings_session
    assert module.read(module.CONFIG, {})[0]['ui_version'] == 'v3'
    center.select_page('general')
    app.processEvents()
    assert not center.banner.property('controlMaterial') and center.library_summary.text() == ''
    v3_banner = center.banner.grab().toImage()
    v3_samples = tuple(v3_banner.pixelColor(v3_banner.width() - 36, y).rgba()
                       for y in (v3_banner.height() // 5, v3_banner.height() // 2))
    assert v3_samples == v2_samples, (v2_banner.size(), v3_banner.size(),
                                      v2_samples, v3_samples)
    v3_geometry = (center.banner.geometry().getRect(),
                   tuple((child.objectName(), child.geometry().getRect())
                         for child in center.banner.findChildren(module.QWidget)))
    assert v3_geometry == v2_geometry
    center.select_page('settings')
    timer_dialog = center.goal_dialog(attached=True)
    assert 'color:' not in timer_dialog.findChild(module.QDateEdit).lineEdit().styleSheet()
    timer_dialog.close()
    timer_dialog.deleteLater()
    chooser.setCurrentIndex(chooser.findData('v1'))
    app.processEvents()
    app.processEvents()
    assert not app.closingDown()
    assert center.window.monochrome and center.window.isVisible()
    assert center.dock.panel.key == 'settings' and center.dock.panel.content is center.window
    assert module.read(module.CONFIG, {})[0]['ui_version'] == 'v1'
    chooser.setCurrentIndex(chooser.findData('v2'))
    app.processEvents()
    assert not center.dock.pure
    assert center.dock.panel.key == 'settings' and center.window.isVisible()
    center.dock.panel.close()
    dock = center.dock
    with (patch('edge_dock.DockBackdropCapture') as capture_worker,
          patch.object(dock, 'raise_') as raise_dock):
        center.show_edge_dock()
        capture_worker.assert_not_called()
        raise_dock.assert_not_called()
    dock.pure = True
    dock.progress = (dock.HANDLE_FADE_END + .76) / 2
    dock.layout_icons()
    for entry in (*dock.entries, dock.footer):
        overlap = entry.geometry().intersected(dock.handle.geometry())
        if not overlap.isEmpty() and entry.isVisible():
            break
    else:
        raise AssertionError('La prueba necesita un icono bajo la flecha durante la transición.')
    assert dock.childAt(overlap.center()) is entry
    dock.progress = 1
    dock.layout_icons()
    assert dock.handle.isHidden()
    assert dock.childAt(entry.geometry().center()) is entry
    dock.pure = False
    geometry = [entry.geometry() for entry in dock.entries]
    with patch('edge_dock.QCursor') as cursor:
        cursor.pos.return_value = dock.geometry().center()
        dock.update_dock()
    assert [entry.geometry() for entry in dock.entries] == geometry
    gadgets = next(entry for entry in dock.entries if entry.panel_key == 'effects')
    gadgets.click()
    assert dock.panel.key == 'effects' and dock.panel.isVisible()
    visual = dock.panel.content
    title = visual.findChild(module.QLabel, 'title')
    assert visual.bubble.x() == visual.particles.x() == title.x()
    assert visual.bubble.size() == visual.particles.size()
    assert visual.particles.y() - visual.bubble.geometry().bottom() - 1 == visual.layout().spacing()

    # A disabled effect switch must not keep its selected-looking fill just
    # because the pointer remains over it after the click.
    seeded_light = dock.panel.seeded_light
    dock.panel.prime_glass_tone(False)
    app.processEvents()

    def switch_fill(switch):
        image = switch.grab().toImage()
        scale = image.devicePixelRatio()
        return image.pixelColor(round(5 * scale), round(switch.height() / 2 * scale))

    def switch_chrome(switch):
        image = switch.grab().toImage()
        y = round(switch.height() * image.devicePixelRatio() / 2)
        return image.pixelColor(0, y), switch_fill(switch)

    QTest.mouseMove(visual.particles, visual.particles.rect().center())
    app.processEvents()
    bubble_idle = switch_fill(visual.bubble)
    fake_bubble = Mock()
    fake_bubble.isVisible.return_value = True
    with patch('gpu_lens.DesktopBubble', return_value=fake_bubble):
        QTest.mouseClick(visual.bubble, module.Qt.MouseButton.LeftButton)
        assert visual.bubble.isChecked()
        QTest.mouseClick(visual.bubble, module.Qt.MouseButton.LeftButton)
        QTest.mouseMove(visual.bubble, visual.bubble.rect().center())
        app.processEvents()
    assert not visual.bubble.isChecked()
    assert visual.bubble.accessibleDescription() == 'Desactivado'
    assert switch_fill(visual.bubble) == bubble_idle

    fake_bubble.close.reset_mock()
    fake_water = Mock()
    fake_water.isVisible.return_value = True
    QTest.mouseMove(visual.water, visual.water.rect().center())
    app.processEvents()
    water_idle = switch_chrome(visual.water)
    with patch('desktop_water.DesktopWaterTrail', return_value=fake_water), \
            patch('gpu_lens.DesktopBubble', return_value=fake_bubble):
        visual.bubble.click()
        QTest.mouseClick(visual.water, module.Qt.MouseButton.LeftButton)
        assert visual.water.isChecked() and not visual.bubble.isChecked()
        assert switch_chrome(visual.water) == water_idle
        fake_bubble.close.assert_called_once()
        visual.water.click()
        assert not visual.water.isChecked()
        fake_water.close.assert_called_once()

    QTest.mouseMove(visual.bubble, visual.bubble.rect().center())
    app.processEvents()
    particles_idle = switch_fill(visual.particles)
    particles_chrome = switch_chrome(visual.particles)
    fake_particles = Mock()
    with patch('desktop_bubble.DesktopParticles', return_value=fake_particles):
        QTest.mouseClick(visual.particles, module.Qt.MouseButton.LeftButton)
        assert visual.particles.isChecked()
        assert switch_chrome(visual.particles) == particles_chrome
        QTest.mouseClick(visual.particles, module.Qt.MouseButton.LeftButton)
        QTest.mouseMove(visual.particles, visual.particles.rect().center())
        app.processEvents()
    assert not visual.particles.isChecked()
    assert visual.particles.accessibleDescription() == 'Desactivado'
    assert switch_fill(visual.particles) == particles_idle
    assert getattr(app, '_ciceron_overlay', None) is None
    assert getattr(app, '_ciceron_particles', []) == []
    dock.panel.prime_glass_tone(seeded_light)

    gadgets.click()
    assert dock.panel is None
    dock.footer.click()
    assert dock.panel.key == 'settings' and center.window.property('dockEmbedded')
    assert center.pages.currentIndex() == center.page_ids['general']
    dock.footer.click()
    assert dock.panel is None and center.window.isWindow()
    dock.footer.click()
    escape = QKeyEvent(QEvent.Type.KeyPress, module.Qt.Key.Key_Escape, module.Qt.KeyboardModifier.NoModifier)
    dock.keyPressEvent(escape)
    assert escape.isAccepted() and dock.panel is None
    assert dock.isVisible() and dock.handle.isVisible() and dock.progress == 0
    assert dock.handle.cursor().shape() == dock.cursor().shape() == module.Qt.CursorShape.ArrowCursor
    assert dock.footer.cursor().shape() == module.Qt.CursorShape.PointingHandCursor
    handle_hit = dock.handle.hit_region()
    handle_hit_bounds = handle_hit.boundingRect()
    handle = type(dock.handle)
    # 1080p with a 40-logical-pixel taskbar at the two Windows scales.
    heights = [handle.height_for_work_area(round(1080 / factor) - 40) for factor in (1.25, 1.0)]
    assert dock.HANDLE_HEIGHT <= heights[0] < heights[1] <= dock.HANDLE_HEIGHT + 18
    assert handle.height_for_work_area(360) == dock.HANDLE_HEIGHT
    assert handle.height_for_work_area(3000) == dock.HANDLE_HEIGHT + 18
    for height in heights:
        rect = module.QRect(0, 0, dock.HANDLE_WIDTH, height)
        area = handle.edge_path(rect.size())
        assert area.contains(rect.center() - QPoint(0, height // 2 - 6))
    arrow = dock.handle.arrow_path()
    tip = arrow.elementAt(1)
    assert arrow_screen_y() == dock.screen.geometry().center().y()
    arrow_hit_point = QPoint(round(tip.x + 2), round(tip.y))
    assert dock.optic_rect().right() - (dock.handle.x() + arrow.boundingRect().right()) == 1.5
    assert dock.handle.mapTo(dock, arrow_hit_point).x() == dock.width() - dock.EDGE_INSET - dock.handle.ARROW_FRAME_INSET
    assert handle_hit_bounds.width() == dock.handle.HIT_WIDTH < dock.handle.width()
    assert handle_hit_bounds.height() >= dock.handle.HIT_HEIGHT - 1
    assert handle_hit_bounds.height() > dock.HANDLE_HEIGHT - 10
    assert handle_hit_bounds.right() == dock.handle.width() - 1
    assert handle_hit.contains(arrow_hit_point)
    assert not handle_hit.contains(handle_hit_bounds.topLeft())
    assert not handle_hit.contains(handle_hit_bounds.topRight())
    assert not dock.mask().contains(dock.handle.mapTo(dock, module.QPoint(1, 1)))
    assert dock.mask().contains(dock.handle.geometry().center())
    edge = module.QPoint(dock.width() - 1, dock.handle.geometry().center().y())
    assert dock.mask().contains(edge)
    for offset in (-33, 33):
        edge_margin = edge + module.QPoint(0, offset)
        assert dock.mask().contains(edge_margin)
        assert dock.childAt(edge_margin) is dock.handle
        with patch('edge_dock.QCursor') as cursor:
            cursor.pos.return_value = dock.mapToGlobal(edge_margin)
            assert dock.pointer_over_dock()
    assert dock.width() - dock.optic_rect().right() == dock.width() - dock.material_rect().right() == 4
    assert not dock.mask().contains(module.QPoint(edge.x(), dock.handle.y() - 1))
    left = next(x for x in range(dock.width()) if dock.mask().contains(module.QPoint(x, edge.y())))
    near_left = dock.mapToGlobal(module.QPoint(left - 8, edge.y()))
    assert not dock.pointer_in_left_margin(near_left)
    with patch.object(dock, 'progress', 1.0), patch.object(dock, 'transition_to', 1.0):
        assert dock.pointer_in_left_margin(near_left)
        assert not dock.pointer_in_left_margin(near_left - module.QPoint(1, 0))
    frame = dock.grab().toImage()
    assert frame.pixelColor(frame.width() - 1, round(edge.y() * frame.devicePixelRatio())).alpha() == 0
    handle = dock.grab().toImage()
    for monochrome, pure, glass in ((True, False, False), (False, False, True), (False, True, True)):
        dock.monochrome, dock.pure, dock.glass_enabled = monochrome, pure, glass
        for theme_dark in (False, True):
            dock.theme_dark = theme_dark
            for sample in (None, False, True, None):
                dock.layer.light = sample
                dock.apply_glass_tone(sample)
                assert dock.grab().toImage() == handle, 'La flecha plegada no debe destellar al cambiar de tono.'
    ratio = handle.devicePixelRatio()
    handle_rect = dock.handle.geometry()
    left, top = round(handle_rect.left() * ratio), round(handle_rect.top() * ratio)
    width, height = round(handle_rect.width() * ratio), round(handle_rect.height() * ratio)
    points = [(x, y) for y in range(height) for x in range(width)
              if handle.pixelColor(left + x, top + y).alpha() > 64]
    assert points
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    assert (max(xs) - min(xs) + 1) / ratio < 8
    assert (max(ys) - min(ys) + 1) / ratio <= 12
    pixels = [handle.pixelColor(left + x, top + y) for x, y in points]
    over_white = [1 - pixel.alphaF() * (1 - pixel.lightnessF()) for pixel in pixels]
    over_black = [pixel.alphaF() * pixel.lightnessF() for pixel in pixels]
    assert min(over_white) < .50, 'El contorno debe distinguir la flecha sobre blanco.'
    assert max(over_black) > .75, 'El trazo perla debe distinguir la flecha sobre negro.'
    with patch('edge_dock.QCursor') as cursor, patch.object(dock, 'prepare_layer') as start_glass, \
            patch('edge_dock.energy_saver_active', return_value=False), \
            patch('edge_dock.capture_mode', return_value=False):
        cursor.pos.return_value = dock.mapToGlobal(edge)
        enter = QEnterEvent(QPointF(edge), QPointF(edge), QPointF(cursor.pos.return_value))
        dock.enterEvent(enter)
        assert dock.hover_timer.isActive() and dock.progress == dock.transition_to == 0.0
        assert dock.hover_timer.interval() + dock.hover_probe.interval() < 70
        assert not dock.animation.isActive() and not dock.glass_timer.isActive()
        start_glass.assert_not_called()
        cursor.pos.return_value = dock.mapToGlobal(QPoint(-5, -5))
        dock.leaveEvent(QEvent(QEvent.Type.Leave))
        assert not dock.hover_timer.isActive() and not dock.animation.isActive()
        cursor.pos.return_value = dock.mapToGlobal(QPoint(-300, -300))
        dock.probe_hover()
        assert dock.hover_probe.interval() == dock.HOVER_IDLE_PROBE_MS
        cursor.pos.return_value = dock.mapToGlobal(edge)
        # The cursor can be on the handle without Qt delivering a fresh Enter event.
        dock.hover_probe.timeout.emit()
        assert dock.hover_timer.isActive()
        dock.hover_timer.timeout.emit()
        assert not dock.hover_timer.isActive() and dock.transition_to == 1.0
        start_glass.assert_called_once()
        dock.leaveEvent(QEvent(QEvent.Type.Leave))
        assert dock.transition_to == 1.0
        dock.reset_to_handle()
        dock.hover_probe.timeout.emit()
        assert not dock.hover_timer.isActive()
        dock.reveal()
        assert dock.transition_to == 1.0
        assert start_glass.call_count == 2
        dock.reset_to_handle()
        dock.theme_dark = True
        dock.pure = False
        dock.glass_enabled = True
        QTest.mousePress(dock.handle, module.Qt.MouseButton.LeftButton, pos=dock.handle.rect().center())
        assert dock.transition_to == 1.0 and dock.progress < 1.0
        assert start_glass.call_count == 3
        assert dock.animation.isActive()
        QTest.mouseRelease(dock.handle, module.Qt.MouseButton.LeftButton, pos=dock.handle.rect().center())
        dock.reset_to_handle()
        with patch('edge_dock.time.monotonic', return_value=20.0) as now:
            dock.reveal()
            now.return_value = 20.5
            dock.update_dock()
            assert 0.0 < dock.progress < .1, 'El primer cuadro no debe saltar tras una pausa de Qt.'
            assert dock.handle.isVisible() and not dock.footer.isVisible()
            for time_at_edge in (20.5 + tick * .02 for tick in range(1, 12)):
                now.return_value = time_at_edge
                dock.update_dock()
                assert dock.mask().contains(edge) and dock.transition_to == 1.0
                assert dock.handle.hit_region().translated(dock.handle.pos()).contains(edge)
                assert dock.cursor().shape() == module.Qt.CursorShape.ArrowCursor
            assert dock.progress == 1.0 and dock.handle.isHidden()
            assert not dock.mask().contains(module.QPoint(edge.x(), dock.handle.y() - 1))
        dock.reset_to_handle()
    # Desktop capture starts on its worker; repeated reveals cannot block input
    # or spawn additional workers while the first frame is pending.
    dock.progress = dock.transition_to = dock.leave_at = 0.0
    with patch('edge_dock.QCursor') as cursor, patch('edge_dock.DockBackdropCapture') as capture_worker, \
            patch('edge_dock.energy_saver_active', return_value=False), \
            patch('edge_dock.capture_mode', return_value=False), \
            patch.object(dock.layer, 'isValid', return_value=True), \
            patch('edge_dock.apply_capture_affinity', return_value=True), \
            patch.object(dock, 'capture') as submit_capture:
        capture_worker.return_value.latest = None
        capture_worker.return_value.lens = None
        dock.backdrop = None
        dock.layer.frame = None
        dock.layer.light = None
        cursor.pos.return_value = dock.mapToGlobal(edge)
        dock.reveal()
        assert capture_worker.call_count == 1
        assert dock.capture_timer.isActive() and submit_capture.call_count == 1
        dock.reveal()
        dock.prepare_layer()
        assert capture_worker.call_count == 1
        assert submit_capture.call_count == 1
        dock.reset_to_handle()
        dock.release_idle_capture()
        with patch('edge_dock.DockBackdropCapture', side_effect=RuntimeError('No hay hilos disponibles')), \
                patch('edge_dock.apply_capture_affinity', return_value=True) as affinity:
            dock.reveal()
            assert dock.backdrop is None and not dock.capture_timer.isActive()
            affinity.assert_any_call(dock, live=False)
        dock.prepare_layer()
        assert dock.backdrop is capture_worker.return_value and dock.capture_timer.isActive()
        dock.reset_to_handle()
        dock.release_idle_capture()
    dock.progress = dock.transition_to = 1.0
    dock.leave_at = 0.0
    dock.motion_enabled = False
    dock.animation.stop()
    with patch('edge_dock.QCursor') as cursor:
        cursor.pos.return_value = dock.mapToGlobal(module.QPoint(-100, -100))
        dock.leaveEvent(QEvent(QEvent.Type.Leave))
        assert dock.animation.isActive()
        QTest.qWait(round(dock.HIDE_DELAY * 1000) + 20)
        dock.update_dock()
    assert dock.progress == 0.0 and not dock.animation.isActive()
    # The shrinking capsule can move under the cursor even when the mouse
    # stays still. That must not reverse the fold or start another reveal.
    dock.progress = dock.transition_to = 1.0
    with (patch('edge_dock.QCursor') as cursor,
          patch.object(dock, 'pointer_over_dock', return_value=False) as hit,
          patch('edge_dock.time.monotonic', return_value=40.0) as now):
        cursor.pos.return_value = dock.mapToGlobal(edge)
        dock.leave_at = 0.0
        dock.motion_enabled = True
        dock.update_dock()
        assert dock.transition_to == 0.0
        hit.return_value = True
        for step in range(1, 12):
            now.return_value = 40.0 + .02 * step
            dock.update_dock()
        assert dock.progress == 0.0 and dock.hover_blocked
        dock.probe_hover()
        assert not dock.hover_timer.isActive()
    dock.motion_enabled = True
    dock.set_glass(False)
    first = Mock(side_effect=module.QWidget)
    latest = Mock(side_effect=module.QWidget)
    dock.toggle_panel('clock', first)
    dock.toggle_panel('clock', first)
    assert dock.pending_panel is None
    dock.toggle_panel('clock', first)
    dock.progress = 1.0
    dock.update_dock()
    assert dock.pending_open_timer.isActive()
    dock.reset_to_handle()
    assert not dock.pending_open_timer.isActive()
    dock.toggle_panel('effects', latest)
    app.processEvents()
    first.assert_not_called()
    latest.assert_not_called()
    assert dock.panel is None and dock.pending_panel[0] == 'effects'
    dock.progress = 1.0
    dock.update_dock()
    app.processEvents()
    latest.assert_called_once_with()
    panel = dock.panel
    assert panel is not None and panel.key == 'effects'

    initial_height = panel.height()
    original_geometry = panel.geometry()
    seam = dock.x() + round(dock.optic_rect().left()) + panel.INSET - dock.PANEL_GAP
    narrow_screen = SimpleNamespace(availableGeometry=lambda: QRect(seam - 120, 0, 120, 900))
    wide_screen = SimpleNamespace(availableGeometry=lambda: QRect(seam - 2000, 0, 2000, 1100))
    with patch.object(dock, 'current_screen', return_value=narrow_screen):
        clamped = dock.panel_geometry(panel, initial_height)
    assert clamped.width() == 120
    panel.setGeometry(clamped)
    with patch.object(dock, 'current_screen', return_value=wide_screen):
        restored = dock.panel_geometry(panel, initial_height)
    assert restored.width() == panel.preferred_width
    short_screen = SimpleNamespace(availableGeometry=lambda: QRect(seam - 120, 0, 120, 100))
    with patch.object(dock, 'current_screen', return_value=short_screen):
        dock.position_panel(panel)
    assert panel.height() < initial_height
    with patch.object(dock, 'current_screen', return_value=wide_screen):
        dock.position_panel(panel)
    assert panel.geometry() == restored
    dock.position_panel(panel)
    assert panel.size() == original_geometry.size()
    panel.move(panel.x(), 1030)
    with patch.object(dock, 'current_screen', return_value=wide_screen):
        expanded = dock.panel_geometry(panel, 260, anchor_top=panel.y())
    assert expanded.height() == 260 and expanded.bottom() == 1093
    panel.setGeometry(original_geometry)

    with patch('edge_dock.client_bounds', return_value=(0, 0, panel.width(), initial_height)), \
            patch.object(panel.content, 'sizeHint', return_value=QSize(260, initial_height + 30)) as size_hint, \
            patch.object(dock, 'capture'):
        panel.using_glass = True
        panel.fit_content()
        assert panel.resize_wait_timer.isActive()
        target = panel.pending_geometry
        assert target.height() != initial_height
        with patch.object(panel.resize_wait_timer, 'start') as restart_wait:
            panel.fit_content()
            restart_wait.assert_not_called()
        resized = QSignalSpy(panel.resize_animation.finished)
        panel.resize_wait_timer.timeout.emit()
        assert panel.resize_animation.running
        assert resized.wait(650)
        assert panel.geometry() == target and panel.pending_geometry is None and panel.capture_tile is None
        assert panel.scroll.verticalScrollBarPolicy() == module.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        size_hint.return_value = QSize(260, initial_height + 10)
        panel.fit_content()
        resize_target = panel.resize_target()
        assert resize_target is not None
        panel.open_animation.start(.2, 1.0)
        dock.set_motion_enabled(False)
        assert panel.height() != target.height()
        assert panel.geometry() == resize_target and panel.windowOpacity() == 1.0
        assert not panel.open_animation.running
        assert panel.resize_target() is None and not panel.resize_wait_timer.isActive()
    panel.close()
    dock.reset_to_handle()
    if dock.panel is not None:
        dock.panel.close()
    dock.cancel_pending_panel()
    dock.reset_to_handle()

    # A factory can synchronously request a newer destination. The outer,
    # now-obsolete factory must not replace that destination when it returns.
    dock.motion_enabled = False
    dock.progress = 1.0
    dock.toggle_panel('invalid-content', lambda: 'not a widget')
    assert dock.panel is None and not dock.navigation_busy
    stale_content, current_content = module.QWidget(), module.QWidget()
    def open_current():
        return current_content
    def open_stale():
        dock.toggle_panel('reentrant-current', open_current)
        return stale_content
    dock.toggle_panel('reentrant-stale', open_stale)
    app.processEvents()
    assert dock.panel is not None and dock.panel.key == 'reentrant-current'
    assert dock.panel.content is current_content

    modal_content, modal_stale = module.QWidget(), module.QWidget()
    def open_during_modal():
        modal = module.QDialog()
        module.QTimer.singleShot(
            0, lambda: dock.toggle_panel('modal-current', lambda: modal_content))
        module.QTimer.singleShot(0, modal.accept)
        modal.exec()
        return modal_stale
    dock.toggle_panel('modal-stale', open_during_modal)
    app.processEvents()
    assert dock.panel is not None and dock.panel.key == 'modal-current'
    assert dock.panel.content is modal_content

    # A queued completion from retired content must not close a newer session
    # after the reusable panel shell has been loaded again.
    retired_dialog = module.QDialog()
    dock.toggle_panel('retired-dialog', lambda: retired_dialog)
    panel = dock.panel
    retired_finished = panel.content_finished_callback
    panel.close()
    replacement_content = module.QWidget()
    dock.toggle_panel('replacement-content', lambda: replacement_content)
    retired_finished()
    assert dock.panel is panel and dock.panel.key == 'replacement-content'
    assert dock.panel.content is replacement_content

    destroyed_content = module.QWidget()
    dock.toggle_panel('destroyed-content', lambda: destroyed_content)
    destroyed_content.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert dock.panel is None and panel.content is None

    # If a shell is destroyed outside the normal close path, callbacks from
    # its dying children must not call through a deleted Qt wrapper or leave
    # dock.panel pointing at an invalid window.
    orphan_content = module.QWidget()
    dock.toggle_panel('orphan-shell', lambda: orphan_content)
    orphan_shell = dock.panel
    orphan_shell.open_subpanel(module.QDialog())
    orphan_shell.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert dock.panel is None and dock.panel_window is None
    replacement_after_destroy = module.QWidget()
    dock.toggle_panel('after-orphan-shell', lambda: replacement_after_destroy)
    assert dock.panel is not None and dock.panel.content is replacement_after_destroy
    dock.panel.close()

    subpanel_host = module.QWidget()
    dock.toggle_panel('subpanel-host', lambda: subpanel_host)
    panel = dock.panel

    # Stale completion from an older subpanel may dispose itself, but must not
    # clear the reference or active widget belonging to its successor.
    panel = dock.panel
    old_subpanel, new_subpanel = module.QDialog(), module.QDialog()
    panel.open_subpanel(old_subpanel)
    panel.open_subpanel(new_subpanel)
    panel.open_subpanel(new_subpanel)
    old_subpanel.finished.emit(0)
    assert panel.subpanel is new_subpanel
    assert panel.stack.currentWidget() is new_subpanel
    panel.shortcut.activated.emit()
    assert dock.panel is panel and panel.subpanel is None
    assert panel.stack.currentWidget() is subpanel_host
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()

    # A finished callback emitted while the container is closing must be
    # serialized until its old content has been detached from the reusable shell.
    panel = dock.panel
    close_subpanel = module.QDialog()
    close_content = module.QWidget()
    panel.open_subpanel(close_subpanel)
    close_subpanel.finished.connect(
        lambda *_: dock.toggle_panel('from-close-callback', lambda: close_content))
    panel.close()
    app.processEvents()
    assert dock.panel is not None and dock.panel.key == 'from-close-callback'
    assert dock.panel.content is close_content

    # A showEvent can also trigger navigation. The visible stale panel must be
    # closed before the queued destination mounts into the shared shell.
    shown_content, show_destination = module.QWidget(), module.QWidget()
    class NavigateOnShow(module.QWidget):
        def showEvent(self, event):
            super().showEvent(event)
            if not getattr(self, 'navigated', False):
                self.navigated = True
                dock.toggle_panel('from-show-event', lambda: show_destination)
    dock.toggle_panel('show-event-source', NavigateOnShow)
    app.processEvents()
    assert dock.panel is not None and dock.panel.key == 'from-show-event'
    assert dock.panel.content is show_destination

    closing_subpanel = module.QDialog()
    panel.open_subpanel(closing_subpanel)
    panel.close()
    assert dock.panel is None and panel.content is None and panel.subpanel is None
    assert not panel.subpanel_callbacks

    dock.motion_enabled = False
    dock.progress = 1.0
    for _ in range(1):
        same_content = module.QWidget()
        dock.toggle_panel('same-destination', lambda content=same_content: content)
        assert dock.panel is not None and dock.panel.content is same_content
        dock.toggle_panel('same-destination', module.QWidget)
        assert dock.panel is None

    # Last intent wins before reveal, and clicking the same pending icon again
    # keeps the existing toggle-to-cancel behavior.
    dock.motion_enabled = True
    dock.progress = 0.0
    factories = {key: Mock(side_effect=module.QWidget) for key in ('a', 'b', 'c')}
    with patch.object(dock, 'reveal'):
        for key in ('a', 'b', 'c'):
            dock.toggle_panel(key, factories[key])
        assert dock.pending_panel[0] == 'c'
        assert all(not factory.called for factory in factories.values())
        dock.toggle_panel('c', factories['c'])
        assert dock.pending_panel is None
        for factory in factories.values():
            factory.reset_mock()
        dock.toggle_panel('a', factories['a'])
        dock.toggle_panel('b', factories['b'])
        dock.toggle_panel('c', factories['c'])
        dock.progress = 1.0
        dock.open_pending_panel()
    assert dock.pending_panel is None and dock.panel.key == 'c'
    factories['a'].assert_not_called()
    factories['b'].assert_not_called()
    factories['c'].assert_called_once_with()

    dock.motion_enabled = False
    for index in range(240):
        dock.toggle_panel(f'cycle-{index}', module.QWidget)
        assert dock.panel is not None and dock.panel.key == f'cycle-{index}'
        dock.panel.close()
        assert dock.panel is None
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    dock.set_glass(True)
    from birthday_host import agenda_module
    birthday_ui = agenda_module()
    birthday_path = Path(temporary) / 'birthday' / 'cumpleanos.json'
    birthday_path.parent.mkdir(parents=True, exist_ok=True)
    birthday_model = birthday_ui.model
    birthday_entries = (
        birthday_model.Birthday.new('Jiménez, Gabriel', (8, 9, 2004)),
        birthday_model.Birthday.new('Lucía Morales', (29, 2, None)),
        birthday_model.Birthday.new('', (17, 10, 1998)),
    )
    birthday_model.save(birthday_path, birthday_model.State(birthday_entries))
    birthday_host = SimpleNamespace(center=SimpleNamespace(window=center.window),
                                    calendar_days=lambda _year: {})
    content = birthday_ui.Agenda(birthday_path, birthday_ui.load(birthday_path), birthday_host)
    content.setProperty('restartState', 'kept')
    dock.motion_enabled = False
    dock.progress = 1.0
    dock.toggle_panel('emilioreato.happy-birthday', lambda: content, persistent=True)
    assert dock.panel is not None and dock.panel.content is content
    original_records = content.records
    content.records = birthday_model.State(birthday_entries + tuple(
        birthday_model.Birthday.new(f'Persona {index}', (8, 9, None)) for index in range(18)))
    content.render()
    app.processEvents()
    rows = content.rows
    inner_scroll = rows.verticalScrollBar()
    assert dock.panel.scroll.isHidden() and dock.panel.stack.parentWidget() is dock.panel
    assert inner_scroll.maximum() > 0 and rows.viewport().rect().contains(rows.visualItemRect(rows.item(4)))
    title = next(label for label in content.findChildren(module.QLabel) if label.text() == 'Happy Birthday')
    header = title.mapTo(dock.panel, QPoint())
    wheel = QWheelEvent(QPointF(8, 8), QPointF(rows.viewport().mapToGlobal(QPoint(8, 8))),
                        QPoint(), QPoint(0, -120), module.Qt.MouseButton.NoButton,
                        module.Qt.KeyboardModifier.NoModifier, module.Qt.ScrollPhase.NoScrollPhase, False)
    scrolled = QSignalSpy(rows.wheel_animation.finished)
    app.sendEvent(rows.viewport(), wheel)
    assert wheel.isAccepted() and rows.wheel_animation.running and inner_scroll.value() == 0
    assert scrolled.wait(650)
    assert inner_scroll.value() > 0 and title.mapTo(dock.panel, QPoint()) == header
    assert content.search.isHidden()
    search_top = rows.geometry().top()
    content.search_button.click()
    content.search.setText('Lucía')
    app.processEvents()
    assert content.search.isVisible() and rows.count() == 1 and rows.geometry().top() == search_top
    QTest.keyClick(content.search, module.Qt.Key.Key_Escape)
    assert content.search.isHidden() and rows.count() == len(content.records.entries) and dock.panel.content is content
    content.records = original_records
    content.render()
    assert content.example_timer.isActive()
    assert content.name.placeholderText() == 'Ej. Gabriel Jiménez'
    examples = set()
    for _ in range(10):
        examples.add((content.day.placeholderText(), content.name.placeholderText()))
        content.example_timer.timeout.emit()
    assert len(examples) == 10 and content.name.placeholderText() == 'Ej. Gabriel Jiménez'
    content.name.setText('En edición')
    content.example_timer.timeout.emit()
    assert content.name.text() == 'En edición' and content.name.placeholderText() == 'Ej. Gabriel Jiménez'
    content.name.clear()

    app.processEvents()
    form_top = content.day.geometry().top()
    QTest.mouseClick(content.submit_button, module.Qt.MouseButton.LeftButton)
    app.processEvents()
    assert content.feedback.isVisible() and content.feedback.text() == 'Ingresá una fecha.'
    assert content.day.geometry().top() == form_top
    assert content.feedback.geometry().top() > content.day.geometry().bottom()
    assert content.feedback.width() > content.day.width() + content.name.width()
    assert content.records == original_records
    content.day.setText('fecha inválida')
    QTest.keyClick(content.day, module.Qt.Key.Key_Return)
    assert content.feedback.text().startswith('Usá día-mes-año')
    content.clear_form()
    assert content.feedback.isHidden()

    export_path = birthday_path.with_name('agenda.csv')
    more = next(button for button in content.findChildren(module.QPushButton) if button.text() == 'Más')
    export = next(action for action in more.menu().actions() if action.text() == 'Exportar CSV…')
    with patch.object(birthday_ui.QFileDialog, 'getSaveFileName', return_value=(str(export_path), '')):
        export.trigger()
    assert content.feedback.text() == 'Exportados: 3'
    exported = birthday_model.read_csv(export_path)
    assert [(item.input_date, item.name) for item in exported] == [
        (item.input_date, item.name) for item in birthday_entries]
    assert birthday_model.merge_legacy(birthday_entries, exported) == (list(birthday_entries), 3)
    legacy = birthday_path.with_name('data.csv')
    legacy.write_text('dd-mm,nombres*\n8-9,Gabriel Jiménez,Lucía Morales\n', encoding='utf-8')
    assert [(item.input_date, item.name) for item in birthday_model.read_csv(legacy)] == [
        ('8-9', 'Gabriel Jiménez'), ('8-9', 'Lucía Morales')]
    def capture_calendar_screen(screen):
        size = screen.geometry().size() * screen.devicePixelRatio()
        image = birthday_ui.QImage(size, birthday_ui.QImage.Format.Format_RGBX8888)
        image.fill(birthday_ui.QColor('#88c4dd'))
        return image

    with patch('focus_alert.capture_screen', side_effect=capture_calendar_screen) as capture_calendar:
        content.open_year()
    assert capture_calendar.call_count == len(app.screens())
    app.processEvents()
    calendar = content.year_dialog
    assert calendar is not None and calendar.isVisible()
    assert calendar.geometry() == calendar.screen().availableGeometry()
    assert not calendar.snapshot.isNull()
    assert calendar.snapshot.pixelColor(0, 0).name() == '#88c4dd'
    glass = calendar.grab().toImage()
    sample = calendar.card.geometry().topLeft() + QPoint(9, calendar.card.height() // 2)
    density = glass.devicePixelRatio()
    fill = glass.pixelColor(round(sample.x() * density), round(sample.y() * density))
    assert fill.red() == fill.green() == fill.blue() and fill.lightness() < 55
    today = calendar.selected
    month = calendar.months[today.month - 1]
    day = next(item for item in month.findItems(str(today.day), module.Qt.MatchFlag.MatchExactly)
               if item.data(birthday_ui.TODAY_ROLE))
    cell = month.visualItemRect(day)
    viewport = month.viewport().grab().toImage()
    density = viewport.devicePixelRatio()
    for x in (cell.left() + 1, cell.right() - 1):
        color = viewport.pixelColor(round(x * density), round(cell.center().y() * density))
        assert color == calendar.today_fill, color.name()
    assert len(calendar.companions) == len(app.screens()) - 1
    for companion in calendar.companions:
        assert companion.isVisible() and not companion.image.isNull()
        assert companion.geometry() == companion.screen().availableGeometry()
    calendar.accept()
    assert calendar.snapshot.isNull() and calendar.glass_snapshot.isNull() and not calendar.companions
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert content.year_dialog is None
    dock.panel.close()
    assert not content.example_timer.isActive()
    dock.reset_to_handle()
    dock.progress = 1.0
    dock.toggle_panel('emilioreato.happy-birthday', lambda: content, persistent=True)
    content.open_year()
    app.processEvents()
    calendar = content.year_dialog
    assert calendar is not None and calendar.isVisible()
    dock.toggle_panel('calendar-during-navigation', module.QWidget)
    assert content.year_dialog is None and not calendar.isVisible()
    assert calendar.reveal_animation.state() == calendar.reveal_animation.State.Stopped
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert dock.panel.key == 'calendar-during-navigation'
    dock.toggle_panel('emilioreato.happy-birthday', lambda: content, persistent=True)
    for _ in range(12):
        content.open_year()
        assert content.year_dialog is not None
        content.open_year()
        assert content.year_dialog is None
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert dock.panel.content is content
    dock.motion_enabled = True
    dock.animation.start(1000)
    dock.capture_timer.start(1000)
    dock.glass_timer.start(1000)
    center.toggle_edge_dock_visibility()
    assert not dock.isVisible()
    assert dock.progress == 0.0 and dock.panel is None and dock.backdrop is None
    hidden_factory = Mock()
    with patch.object(dock, 'motion_enabled', False):
        dock.toggle_panel('hidden', hidden_factory)
        dock.reveal()
    hidden_factory.assert_not_called()
    assert content.parentWidget() is None and content.property('restartState') == 'kept'
    assert not any(timer.isActive() for timer in
                   (dock.animation, dock.hover_timer, dock.hover_probe, dock.pending_open_timer,
                    dock.capture_timer, dock.glass_timer))
    center.update_tray_actions()
    assert center.dock_visibility_action.text() == 'Mostrar barra lateral'
    dock.progress = 0.63
    dock.transition_to = 1.0
    dock.layer.frame = Mock()
    dock.layer.light = True
    dock.pending_panel = ('clock', Mock(), False)
    dock.pending_open_timer.start(1000)
    dock.panel_mouse_press.receiver = 123
    old_dock = dock
    with patch.object(type(dock), 'reveal') as reveal:
        center.dock_visibility_action.trigger()
    reveal.assert_called_once()
    dock = center.dock
    assert dock is old_dock
    assert dock.isVisible() and dock.handle.isVisible() and dock.progress == 0.0
    assert dock.transition_to == 0.0 and dock.layer.frame is None and dock.layer.light is None
    assert dock.pending_panel is None and dock.panel_mouse_press.receiver is None
    assert old_dock.pending_panel is None and old_dock.panel_mouse_press.receiver is None
    assert not any(timer.isActive() for timer in
                   (dock.animation, dock.hover_timer, dock.pending_open_timer, dock.capture_timer,
                    dock.glass_timer, dock.glass_idle_timer))
    dock.motion_enabled = False
    dock.progress = 1.0
    dock.toggle_panel('restart-test', lambda: content, persistent=True)
    assert dock.panel is not None and dock.panel.content is content
    assert content.property('restartState') == 'kept'
    dock.panel.close()
    assert content.parentWidget() is None
    dock.reset_to_handle()

    # Multiple UI-version changes in one event turn schedule one style update and
    # preserve the current page. A newer app-navigation intent wins over it.
    center.open_page('settings')
    for _ in range(35):
        if center.dock.panel is not None and center.dock.panel.key == 'settings':
            break
        QTest.qWait(30)
    assert center.dock.panel is not None and center.dock.panel.key == 'settings'
    chooser = next(widget for widget in center.window.findChildren(module.QComboBox)
                   if widget.accessibleName() == 'Versión de la interfaz')
    with patch.object(center, 'apply_appearance', wraps=center.apply_appearance) as apply_appearance:
        center.change_preference('ui_version', 'v3', chooser)
        center.change_preference('ui_version', 'v4', chooser)
        app.processEvents()
        assert apply_appearance.call_count == 1
    assert center.cfg['ui_version'] == 'v4'
    assert center.dock.panel.key == 'settings'
    assert center.pages.currentIndex() == center.page_ids['settings']
    with patch.object(center, 'show_edge_dock', wraps=center.show_edge_dock) as show_dock:
        center.change_preference('ui_version', 'v3', chooser)
        center.open_tool('clock')
        app.processEvents()
        assert show_dock.call_count == 1
    assert center.cfg['ui_version'] == 'v3'
    assert center.dock.panel is not None and center.dock.panel.key == 'clock'
    center.dock.panel.close()
    center.dock.reset_to_handle()

    # The new agenda edits local events and sends the selected date to the Timer
    # without starting it or replacing the saved objective.
    from calendar_data import PERSONAL_SOURCE
    today = module.dt.date.today()
    due = today + module.dt.timedelta(days=2)
    previous_target = center.cfg['target']
    center.cfg.update(target=f'{due.isoformat()}T14:25', time_enabled=True, show_timer=True)
    module.write(module.DATA / 'calendario' / 'ejemplo.proyecto.json', {
        'schema': 1, 'events': [{'id': 'entrega', 'date': due.isoformat(), 'title': 'Entregar proyecto'}]})
    with patch.dict(center.cfg, {'dock_motion': False}):
        center.open_tool('calendar')
        agenda = dock.panel.content
        assert dock.panel.key == 'calendar'
        assert any('14:25' in agenda.items.item(i).text() for i in range(agenda.items.count()))
        assert any('Entregar proyecto' in agenda.items.item(i).text() for i in range(agenda.items.count()))
        agenda.title.setText('Revisar planos')
        agenda.range.setCurrentIndex(agenda.range.findData(7))
        assert agenda.title.text() == 'Revisar planos'
        agenda.save.click()
        assert 'Revisar planos' in center.calendar_days(today.year)[today]
        row = next(agenda.items.item(i) for i in range(agenda.items.count())
                   if agenda.items.item(i).data(module.Qt.ItemDataRole.UserRole).source == PERSONAL_SOURCE)
        agenda.items.setCurrentItem(row)
        assert agenda.title.text() == 'Revisar planos' and agenda.remove.isEnabled()
        agenda.title.setText('Revisar planos y mediciones')
        agenda.annual.click()
        assert agenda.year is not None and agenda.year.isVisible()
        agenda.year.confirm_date(due)
        assert agenda.year is None and agenda.range.currentData() == 0
        assert agenda.filter_day == due and agenda.day.date().toPython() == today
        assert agenda.title.text() == 'Revisar planos y mediciones'
        assert not agenda.save.isEnabled() and not agenda.remove.isEnabled()
        agenda.annual.click()
        agenda.year.confirm_date(today)
        assert agenda.save.isEnabled() and agenda.title.text() == 'Revisar planos y mediciones'
        agenda.save.click()
        assert agenda.filter_day == today
        assert agenda.items.count() == 1
        agenda.items.setCurrentRow(0)
        target_field = next(button for button in agenda.findChildren(module.QPushButton)
                            if button.text() == 'Usar en Timer')
        target_field.click()
        assert dock.panel.key == 'clock'
        assert dock.panel.content.findChild(module.QDateEdit).date().toPython() == today
        assert dock.panel.content.findChild(module.QLineEdit).text() == 'Revisar planos y mediciones'
        assert center.cfg['target'] == f'{due.isoformat()}T14:25'
        back = next(button for button in dock.panel.content.findChildren(module.QPushButton)
                    if button.text() == 'Volver a Agenda')
        back.click()
        assert dock.panel.content is agenda and agenda.range.currentData() == 0
        assert agenda.items.currentItem().data(module.Qt.ItemDataRole.UserRole).day == today
        saved = next(agenda.items.item(i) for i in range(agenda.items.count())
                     if agenda.items.item(i).data(module.Qt.ItemDataRole.UserRole).source == PERSONAL_SOURCE)
        agenda.items.setCurrentItem(saved)
        with patch.object(module.QMessageBox, 'question', return_value=module.QMessageBox.StandardButton.Yes):
            agenda.remove.click()
        assert all(event.source != PERSONAL_SOURCE for event in center.calendar_events(today.year))
        assert 'Entregar proyecto' in center.calendar_days(due.year)[due]
        dock.panel.close()
    center.cfg['target'] = previous_target
    dock.reset_to_handle()

    center.update_tray_actions()
    assert center.dock_visibility_action.text() == 'Ocultar barra lateral'
    center.dock.close()
    content.reminders.stop()
    content.deleteLater()
    center.window.close()
    center.tray.hide()
    center.count.close()
    capture_patcher.stop()
    print('Centro: navegación, tema persistente, importación, búsqueda, cambio de acceso y eliminación sin borrar archivos.')
