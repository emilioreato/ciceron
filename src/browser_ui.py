"""Panel de integración opcional de navegador."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget, QLayout,
    QListWidgetItem, QMessageBox, QInputDialog, QLineEdit, QFrame, QWidget)
from app_paths import application_root, development_mode
import browser_bridge as bridge
from center_ui import ClearCheckBox, ExpandableDialog, GlassDialog, InlineOptions, static_panel_title

X_SIDEBAR='[data-testid=\"sidebarColumn\"]'
PASSPHRASE_HASH='bab27650cfa2f94d325b54d7e5de24d475dfee9a1849e0df7ac8b8aa90b137c5'

def label(text, kind=None):
    w=QLabel(text); w.setWordWrap(True)
    if kind: w.setObjectName(kind)
    return w

def extension_dir():
    root=application_root()
    pointer=root/'extension-path.txt'
    try:
        configured=Path(pointer.read_text(encoding='utf-8').strip())
        return (configured if configured.is_absolute() else root/configured).resolve()
    except OSError:
        installed=root/'00 EXTENSION'
        if installed.is_dir(): return installed
        return Path(__file__).resolve().parents[1]/'navegador'/'extension'

class ConnectionIndicator(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(10, 10)
        self.color = QColor('#e5656c')

    def set_status(self, protecting, description):
        self.color = QColor('#2db47b' if protecting else '#e5656c')
        self.setToolTip(description)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.color)
        painter.drawEllipse(self.rect())


class BrowserDialog(ExpandableDialog):
    def __init__(self,parent=None,attached=False):
        super().__init__(parent, attached=attached)
        self.setWindowTitle('Bloqueo web · Cicerón')
        self.setProperty('expandDown', True)
        self.options = None
        self.rules_editor = None
        self.broken = False
        self.next_enabled = True
        self.sync_retries = 0
        self.sync_timer = QTimer(self)
        self.sync_timer.setSingleShot(True)
        self.sync_timer.timeout.connect(self.refresh)
        self.finished.connect(self.sync_timer.stop)
        self.fit_timer = QTimer(self, singleShot=True, interval=35)
        self.fit_timer.timeout.connect(self.fit_status)
        box = self.form = self.primary_layout(8)
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.set_options_spacing(False)
        header = QHBoxLayout()
        header.setSpacing(14)
        title = static_panel_title('Bloqueo web')
        header.addWidget(title, 1)
        self.status_indicator = ConnectionIndicator()
        header.addWidget(self.status_indicator, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(header)

        status_card = QFrame()
        status_card.setProperty('controlMaterial', True)
        details = QVBoxLayout(status_card)
        details.setContentsMargins(12, 8, 12, 8)
        details.setSpacing(2)
        feed_title = label('Pausa Feed', 'heading')
        feed_title.setProperty('materialPart', True)
        details.addWidget(feed_title)
        self.status = label('', 'muted')
        self.status.setProperty('materialPart', True)
        details.addWidget(self.status)
        box.addWidget(status_card)
        self.toggle = QPushButton()
        self.toggle.setObjectName('primary')
        self.toggle.clicked.connect(lambda: self.change_enabled(self.next_enabled))
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.options_button = QPushButton('Opciones…')
        self.options_button.clicked.connect(self.open_options)
        if not attached:
            close = QPushButton('Cerrar')
            close.clicked.connect(self.accept)
            close.setFixedHeight(34)
            footer.addWidget(close, 1)
        for action in (self.options_button, self.toggle):
            action.setFixedHeight(34)
            footer.addWidget(action, 1)
        box.addLayout(footer)
        try:
            self.policy = bridge.load_policy()
        except (OSError,ValueError,TypeError) as e:
            self.broken = True
            self.policy = dict(bridge.DEFAULT)
            self.toggle.setEnabled(False)
            QMessageBox.warning(self,'Configuración del navegador',f'No se pudo leer la configuración. No se sobrescribirá: {e}')
        self.refresh()
        width = 340 if attached else 430
        self.resize(width, self.layout().totalHeightForWidth(width))

    def sizeHint(self):
        hint = super().sizeHint()
        layout = self.layout()
        if layout is not None and layout.hasHeightForWidth():
            hint.setHeight(layout.totalHeightForWidth(self.width()))
        return hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if self.property('dockEmbedded') and not self.property('optionsExpanded'):
            hint.setHeight(self.sizeHint().height())
        return hint

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange) and self.isVisible():
            self.fit_timer.start()

    def fit_status(self):
        if self.isVisible():
            self.resize_to_contents()

    def open_options(self):
        if self.options is None:
            self.options = self.build_options()
            self.layout().addWidget(self.options)
            self.options.show()
        else:
            self.options.setVisible(self.options.isHidden())
        expanded = not self.options.isHidden()
        self.options_button.setText('Ocultar opciones' if expanded else 'Opciones…')
        self.set_options_spacing(expanded)
        self.resize_to_contents(expanded=expanded)

    def set_options_spacing(self, expanded):
        self.form.setContentsMargins(0, 0, 0, 8 if expanded else 0)
        self.form.activate()
        self.form.parentWidget().updateGeometry()
        attached = self.property('dockEmbedded')
        bottom = 14 if expanded or attached else 23
        self.layout().setContentsMargins(14, 14, 14, bottom)

    def build_options(self):
        section = InlineOptions(self, 'inlineOptions')
        box = section.fields
        box.addWidget(label('Reglas de X', 'heading'))
        sidebar = ClearCheckBox('Ocultar barra lateral de X')
        sidebar.setChecked(X_SIDEBAR in self.policy['x_selectors'])
        sidebar.setEnabled(not self.broken)

        def set_sidebar(checked):
            if not self.save_selectors(hide_sidebar=checked):
                sidebar.setChecked(X_SIDEBAR in self.policy['x_selectors'])

        sidebar.clicked.connect(set_sidebar)
        box.addWidget(sidebar)
        edit_rules = QPushButton('Editar reglas…')
        edit_rules.setEnabled(not self.broken)
        edit_rules.clicked.connect(self.open_rules)
        box.addWidget(edit_rules, alignment=Qt.AlignmentFlag.AlignRight)

        box.addSpacing(8)
        box.addWidget(label('Extensión del navegador', 'heading'))
        row = QHBoxLayout()
        row.addStretch()
        folder = QPushButton('Abrir carpeta')
        folder.setObjectName('quiet')
        folder.setAccessibleName('Abrir carpeta de extensión')
        folder.clicked.connect(lambda: self.open_folder(self))
        row.addWidget(folder)
        install = QPushButton('Preparar navegador')
        install.setEnabled(not development_mode())
        install.clicked.connect(lambda: self.prepare_browser(self))
        row.addWidget(install)
        box.addLayout(row)
        return section

    def custom_selectors(self):
        return [value for value in self.policy['x_selectors'] if value != X_SIDEBAR]

    def open_rules(self):
        if self.rules_editor is not None:
            self.rules_editor.entry.setFocus()
            return
        editor = SelectorDialog(self.options, self.custom_selectors(), self.save_selectors, attached=True)
        self.rules_editor = editor
        editor.setWindowFlags(Qt.WindowType.Widget)
        editor.setObjectName('inlineRules')
        box = self.options.fields
        box.insertWidget(3, editor)

        def close_editor():
            self.rules_editor = None
            box.removeWidget(editor)
            editor.hide()
            editor.deleteLater()
            self.resize_to_contents()

        editor.finished.connect(close_editor)
        editor.show()
        editor.entry.setFocus()
        self.resize_to_contents()

    def refresh(self):
        connected = bridge.sessions()
        names = ', '.join(dict.fromkeys(item.get('browser', 'Navegador') for item in connected))
        requested = self.policy.get('enabled')
        states = [item.get('enabled') for item in connected]
        active = bool(connected) and (requested if requested is not None else True in states)
        state = 'Activado' if active else 'Desactivado'
        error = any(item.get('error') for item in connected)
        syncing = requested is not None and bool(connected) and any(current != requested for current in states)
        if error:
            connection = 'Error de conexión'
        elif syncing:
            connection = f'{names} · sincronizando'
        elif names:
            connection = names
        else:
            connection = 'Sin navegador conectado'
        has_state = not connected or requested is not None or any(current is not None for current in states)
        status = f'{state} · {connection}' if has_state else connection
        status_changed = status != self.status.text()
        self.status.setText(status)
        protecting = active and bool(connected) and not (error or syncing or self.broken)
        self.status_indicator.set_status(protecting, status)
        if syncing and not error and not self.broken and self.sync_retries < 12:
            self.sync_retries += 1
            if not self.sync_timer.isActive():
                self.sync_timer.start(250)
        else:
            self.sync_timer.stop()
            if not syncing or error or self.broken:
                self.sync_retries = 0
        self.next_enabled = not active
        action = 'Activar' if self.next_enabled else 'Desactivar'
        action_changed = action != self.toggle.text()
        self.toggle.setText(action)
        self.toggle.setAccessibleName(f'{action} Pausa Feed')
        if self.isVisible() and (status_changed or action_changed):
            self.fit_timer.start()
    def persist(self,next_policy):
        self.sync_timer.stop()
        self.sync_retries = 0
        try: bridge.save_policy(next_policy)
        except (OSError,ValueError) as e: QMessageBox.warning(self,'No se pudo guardar',str(e)); return False
        self.policy=bridge.validate(next_policy); self.refresh(); return True
    def change_enabled(self,enabled):
        if self.broken: return
        if not enabled:
            phrase,ok=QInputDialog.getText(self,'Pausar Pausa Feed','Escribe la frase que usabas en Pausa Feed:',QLineEdit.EchoMode.Password)
            if not ok: return
            if hashlib.sha256(phrase.encode('utf-8')).hexdigest()!=PASSPHRASE_HASH:
                QMessageBox.warning(self,'Pausa Feed','La frase no coincide.'); return
        next_policy=dict(self.policy); next_policy['enabled']=enabled; self.persist(next_policy)
    def save_selectors(self, values=None, *, hide_sidebar=None):
        if self.broken:
            return False
        next_policy = dict(self.policy)
        other = self.custom_selectors() if values is None else values
        if hide_sidebar is None:
            hide_sidebar = X_SIDEBAR in self.policy['x_selectors']
        next_policy['x_selectors'] = ([X_SIDEBAR] if hide_sidebar else []) + [
            value.strip() for value in other if value.strip() and value.strip() != X_SIDEBAR
        ]
        return self.persist(next_policy)
    def open_folder(self, parent):
        folder=extension_dir()
        if not (folder/'manifest.json').is_file(): QMessageBox.warning(parent,'Extensión no encontrada','Actualiza Cicerón desde el paquete para copiar la extensión.'); return
        try: os.startfile(str(folder))
        except OSError as e: QMessageBox.warning(parent,'No se pudo abrir',str(e))
    def prepare_browser(self, parent):
        from browser_setup import prepare, detected
        choices=detected()
        if not choices:
            QMessageBox.information(parent,'Navegadores','No se detectó Chrome, Brave ni Edge. Puedes cargar la extensión manualmente y registrar el puente después.'); return
        selected,ok=QInputDialog.getItem(parent,'Preparar navegador','Elige un navegador:',list(choices),0,False)
        if not ok: return
        try:
            result=prepare(selected)
        except (OSError,ValueError) as e:
            QMessageBox.warning(parent,'No se pudo preparar',str(e)); return
        path=extension_dir()
        if QMessageBox.question(parent,'Un paso en el navegador',f'Puente preparado para {selected}.\n\nSe abrirán la página de extensiones y la carpeta. Activa el modo desarrollador, elige «Cargar descomprimida» y selecciona la carpeta «00 EXTENSION».\n\nDespués desactiva la antigua Pausa Feed para no duplicar sus reglas.\n\n¿Abrir ambas ahora?') == QMessageBox.StandardButton.Yes:
            try:
                os.startfile(str(path))
                scheme={'Chrome':'chrome://extensions','Brave':'brave://extensions','Edge':'edge://extensions'}[selected]
                subprocess.Popen([str(choices[selected]),scheme])
            except OSError as e: QMessageBox.warning(parent,'No se pudo abrir',str(e))


class SelectorDialog(GlassDialog):
    def __init__(self, parent, selectors, save, *, attached=False):
        super().__init__(parent, attached=attached)
        self.setWindowTitle('Reglas personalizadas de X')
        self.resize(460, 330)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 12, 16, 14)
        box.setSpacing(10)
        box.addWidget(label('Reglas de X', 'title'))
        box.addWidget(label('Cada selector CSS oculta un elemento en X. Haz doble clic para editar una regla.', 'muted'))
        self.rules = QListWidget()
        self.rules.setAccessibleName('Selectores CSS guardados')
        if attached:
            self.rules.setFixedHeight(108)
        for selector in selectors:
            self.add_rule(selector)
        box.addWidget(self.rules, 1)

        row = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setAccessibleName('Nuevo selector CSS')
        row.addWidget(self.entry, 1)
        add = QPushButton('Añadir')
        add.setAutoDefault(False)
        add.clicked.connect(self.add_pending)
        self.entry.returnPressed.connect(self.add_pending)
        row.addWidget(add)
        box.addLayout(row)

        row = QHBoxLayout()
        remove = QPushButton('Quitar')
        remove.setObjectName('destructive')
        remove.setAutoDefault(False)
        remove.setEnabled(False)
        remove.clicked.connect(lambda: self.rules.takeItem(self.rules.currentRow()))
        self.rules.itemSelectionChanged.connect(lambda: remove.setEnabled(bool(self.rules.selectedItems())))
        row.addWidget(remove)
        row.addStretch()
        cancel = QPushButton('Cancelar')
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        apply = QPushButton('Guardar')
        apply.setAutoDefault(False)
        apply.setObjectName('primary')
        apply.clicked.connect(lambda: self.save_rules(save))
        row.addWidget(apply)
        box.addLayout(row)
        self.entry.setFocus()

    def add_rule(self, selector):
        item = QListWidgetItem(selector, self.rules)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        return item

    def add_pending(self):
        text = self.entry.text().strip()
        if text:
            self.rules.setCurrentItem(self.add_rule(text))
            self.entry.clear()

    def save_rules(self, save):
        self.add_pending()
        if save([self.rules.item(index).text() for index in range(self.rules.count())]):
            self.accept()
