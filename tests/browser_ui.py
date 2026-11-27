import hashlib,os,sys,tempfile
from pathlib import Path
from unittest.mock import patch
os.environ['QT_QPA_PLATFORM']='offscreen'
tmp=tempfile.TemporaryDirectory(); os.environ['APPDATA']=tmp.name; os.environ['CICERON_HOME']=str(Path(tmp.name)/'Aplicacion')
sys.path.insert(0,str(Path('src').resolve()))
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QCheckBox,QMessageBox,QInputDialog,QLabel,QPushButton
import browser_bridge as bridge
import browser_ui
from browser_ui import BrowserDialog,SelectorDialog,X_SIDEBAR
app=QApplication([])
QMessageBox.information=lambda *a,**k: QMessageBox.StandardButton.Ok
QMessageBox.warning=lambda *a,**k: QMessageBox.StandardButton.Ok
d=BrowserDialog();d.change_enabled(True);assert bridge.load_policy()['enabled'] is True
def indicator_color(dialog):
    frame = dialog.status_indicator.grab().toImage()
    return frame.pixelColor(frame.rect().center()).name()

assert indicator_color(d) == '#e5656c'
assert d.status.text() == 'Desactivado · Sin navegador conectado'
assert d.toggle.text() == 'Activar'
with patch.object(QInputDialog, 'getText') as ask_phrase:
    d.toggle.click()
    ask_phrase.assert_not_called()
assert bridge.load_policy()['enabled'] is True
with patch.object(bridge, 'sessions', return_value=[{'browser': 'Edge', 'enabled': True}]):
    d.refresh()
    assert indicator_color(d) == '#2db47b'
    assert d.status.text() == 'Activado · Edge'
    assert d.toggle.text() == 'Desactivar'
with patch.object(bridge, 'sessions', side_effect=[
        [{'browser': 'Edge', 'enabled': False}], [{'browser': 'Edge', 'enabled': True}]]) as sessions:
    d.refresh()
    assert indicator_color(d) == '#e5656c'
    assert 'sincronizando' in d.status.text().casefold()
    QTest.qWait(320)
    assert sessions.call_count == 2
    assert indicator_color(d) == '#2db47b'
    assert d.status.text() == 'Activado · Edge'
assert d.save_selectors(hide_sidebar=True)
assert bridge.load_policy()['x_selectors']==[X_SIDEBAR]
assert not d.save_selectors(['invalid; color:red'])
assert bridge.load_policy()['x_selectors']==[X_SIDEBAR]
phrase='Frase de prueba'
browser_ui.PASSPHRASE_HASH=hashlib.sha256(phrase.encode()).hexdigest()
QInputDialog.getText=lambda *a,**k: (phrase,True)
d.change_enabled(False);assert bridge.load_policy()['enabled'] is False
d.show();app.processEvents();assert d.width()>=430; d.close()
panel=BrowserDialog(); panel.show(); app.processEvents()
assert panel.width()<450
assert panel.toggle.accessibleName()=='Activar Pausa Feed'
assert panel.status.text()=='Desactivado · Sin navegador conectado'
indicator = panel.status_indicator.geometry()
title_label = panel.findChild(QLabel, 'title')
assert title_label.property('plainMaterial')
assert title_label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
assert panel.status.parentWidget().property('controlMaterial')
assert panel.toggle.height() == panel.options_button.height() == 34
assert panel.height() - panel.toggle.mapTo(panel, panel.toggle.rect().bottomLeft()).y() - 1 == 23
assert abs(panel.toggle.width() - panel.options_button.width()) <= 1
title = title_label.geometry()
right_edge = panel.status_indicator.mapTo(panel, panel.status_indicator.rect().topRight()).x()
assert panel.width() - right_edge - 1 == 14
assert indicator.left() - title.right() - 1 == 14
assert abs(indicator.center().y() - title.center().y()) <= 1
assert {button.text() for button in panel.findChildren(QPushButton)} == {'Activar', 'Opciones…', 'Cerrar'}
assert not panel.findChildren(QCheckBox)
original_size=panel.size()

panel.options_button.click()
section = panel.options
assert section.isVisible() and section.window() is panel
assert app.activeModalWidget() is None
QTest.qWait(220)
assert panel.height() > original_size.height()
actions = {button.text(): button for button in section.findChildren(QPushButton)}
assert {'Editar reglas…', 'Abrir carpeta', 'Preparar navegador'} == actions.keys()
actions['Editar reglas…'].click()
editor = panel.rules_editor
assert isinstance(editor, SelectorDialog) and editor.window() is panel
assert editor.rules.count() == 0
editor.entry.setText('.sin-guardar')
editor.add_pending()
assert editor.rules.item(0).text() == '.sin-guardar'
editor.reject()
assert panel.rules_editor is None
assert bridge.load_policy()['x_selectors'] == [X_SIDEBAR]
actions['Editar reglas…'].click()
editor = panel.rules_editor
editor.entry.setText('.guardada')
editor.add_pending()
editor.entry.setText('.temporal')
editor.add_pending()
next(button for button in editor.findChildren(QPushButton) if button.text() == 'Quitar').click()
editor.entry.setText('.nueva')
next(button for button in editor.findChildren(QPushButton) if button.text() == 'Guardar').click()
assert bridge.load_policy()['x_selectors'] == [X_SIDEBAR, '.guardada', '.nueva']
section.findChild(QCheckBox).click()
assert bridge.load_policy()['x_selectors'] == ['.guardada', '.nueva']
panel.options_button.click()
QTest.qWait(220)
assert panel.size() == original_size and not section.isVisible()
assert panel.status_indicator.geometry() == indicator
panel.close()
attached = BrowserDialog(attached=True)
attached.show()
app.processEvents()
assert attached.height() - attached.toggle.mapTo(attached, attached.toggle.rect().bottomLeft()).y() - 1 == 14
assert attached.minimumSizeHint().height() <= attached.height()
attached.close()
print('Bloqueo web: opciones y edición en el mismo panel, alineación y persistencia verificadas.')
