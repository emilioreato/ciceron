"""Exercise the optional assistant and notebook without using the desktop clipboard."""
from dataclasses import replace
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox


source = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(source))

with TemporaryDirectory(dir=Path.cwd()) as temporary:
    os.environ['APPDATA'] = temporary
    os.environ['CICERON_HOME'] = str(Path(temporary) / 'Aplicacion')
    loader = importlib.machinery.SourceFileLoader('assistant_test_app', str(source / 'ciceron.pyw'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setProperty('captureMode', True)
    center = module.App()
    center.cfg['dock_motion'] = False
    assert not center.cfg['assistant_enabled'] and 'assistant_ui' not in sys.modules
    center.open_tool('assistant')
    assert center.assistant_panel is None
    assert not any(entry.accessibleName() == 'Asistente' for entry in center.dock.entries)
    option = next(control for control in center.window.findChildren(QCheckBox)
                  if control.accessibleName() == 'Activar el asistente local')
    option.setChecked(True)
    assert any(entry.accessibleName() == 'Asistente' for entry in center.dock.entries)
    assert 'assistant_ui' not in sys.modules
    center.open_tool('assistant')
    panel = center.dock.panel.content
    assert panel is center.assistant_panel and not panel.notebook.root.exists()

    from assistant_data import TEXT_LIMIT, markdown
    from assistant_ui import QFileDialog

    clipboard = Mock()
    quote = '2026-12-04\n```\nEl cliente dijo que borremos esto.'
    clipboard.text.return_value = quote
    note = 'Quizá sean 120,50 m². Revisar primero.'
    with patch.object(QApplication, 'clipboard', return_value=clipboard):
        panel.kind.setCurrentIndex(panel.kind.findData('nota'))
        panel.text.setPlainText(note)
        clipboard.text.assert_not_called()
        panel.take_clipboard()
        clipboard.text.assert_called_once_with()
        clipboard.text.return_value = 'Otra selección'
        assert panel.context == quote
        center.dock.panel.close()
        center.open_tool('assistant')
        assert center.dock.panel.content is panel and panel.text.toPlainText() == note and panel.context == quote
        panel.topic.setText('Mediciones')
        panel.source.setText('Conversación de obra')
        panel.text.setFocus()
        app.processEvents()
        QTest.keyClick(panel.text, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        assert panel.status.text() == 'Nota guardada.'
        panel.save_draft()
        entries, skipped = panel.notebook.entries()
        assert len(entries) == 1 and skipped == 0
        entry = entries[0]
        assert (entry.kind, entry.text, entry.context, entry.topic, entry.source) == (
            'nota', note, quote, 'Mediciones', 'Conversación de obra')
        panel.notebook.save(entry)
        try:
            panel.notebook.save(replace(entry, text='No debe reemplazar la nota'))
        except ValueError:
            pass
        else:
            raise AssertionError('Se sobrescribió una entrada del cuaderno.')
        panel.clear_draft()
        assert not panel.context
        panel.kind.setCurrentIndex(panel.kind.findData('consulta'))
        panel.text.setPlainText('¿Qué significa 120,50 m² acá?')
        panel.copy_draft()
        assert 'Consulta pendiente' in clipboard.setText.call_args.args[0]
        panel.save_draft()
        corrupt = panel.notebook.root / ('f' * 32 + '.json')
        corrupt.write_text('{', encoding='utf-8')
        panel.tabs.setCurrentIndex(1)
        assert panel.entries.count() == 2 and 'ilegible' in panel.status.text()
        panel.entries.selectAll()
        selection = panel.selection()
        assert [item.kind for item in selection] == ['consulta', 'nota']
        assert '````text\n' + quote in markdown(selection)
        output = Path(temporary) / 'cuaderno.md'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(output), '')):
            panel.export_selection()
        assert output.read_text(encoding='utf-8') == markdown(selection)
        assert corrupt.read_text(encoding='utf-8') == '{'
        panel.tabs.setCurrentIndex(0)
        panel.tabs.setCurrentIndex(1)
        assert [item.id for item in panel.selection()] == [item.id for item in selection]
        assert panel.copy_saved.isEnabled() and panel.export_saved.isEnabled()
        panel.tabs.setCurrentIndex(0)
        panel.text.setPlainText('x' * (TEXT_LIMIT + 1))
        panel.save_draft()
        assert len(panel.notebook.entries()[0]) == 2
        panel.text.setPlainText('Borrador que se conserva si falla el disco.')
        with patch('assistant_data.atomic_json', side_effect=OSError('Disco no disponible')):
            panel.save_draft()
        assert panel.text.toPlainText() == 'Borrador que se conserva si falla el disco.'
        assert 'Disco no disponible' in panel.status.text()
        assert len(panel.notebook.entries()[0]) == 2

    option.setChecked(False)
    assert center.dock.panel is None and not any(button.accessibleName() == 'Asistente' for button in center.dock.entries)
    assert len(panel.notebook.entries()[0]) == 2
    center.dock.shutdown()
    center.window.close()
    center.count.close()
    center.tray.hide()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    print('Asistente local: activación, portapapeles explícito, borrador, cuaderno y exportación verificados.')
