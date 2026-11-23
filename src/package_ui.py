"""Import, export and settings for installed Cicerón apps."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialogButtonBox, QFormLayout, QLineEdit, QPlainTextEdit,
                               QFileDialog, QMessageBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget)
from app_packages import PACKAGE_EXT, PACKAGE_EXTENSIONS, text_setting_limit
from center_ui import GlassDialog, PreferenceBox, panel
from data_ui import run_io


ZIP_FILTER = 'Archivo ZIP (*.zip)'
APP_ARCHIVE_FILTERS = f'App de Cicerón (*.ciceron);;{ZIP_FILTER}'


def install_packages(parent, store, paths):
    def install():
        results = []
        for path in paths:
            try:
                status, spec = store.install(path)
            except (OSError, ValueError) as error:
                results.append((path, None, str(error)))
            else:
                results.append((path, spec, status))
        return results

    return run_io(parent, 'Verificando e instalando las apps…', install)


def app_message(parent, title, text, *, warning=False):
    icon = QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Information
    dialog = QMessageBox(icon, title, '', QMessageBox.StandardButton.Ok, parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(text)
    dialog.exec()
    dialog.deleteLater()


def export_package(parent, store, spec):
    filename, selected_filter = QFileDialog.getSaveFileName(
        parent, f'Exportar {spec["name"]}', f'{spec["id"]}-{spec["version"]}', APP_ARCHIVE_FILTERS)
    if not filename:
        return
    output = Path(filename)
    if output.suffix.lower() not in PACKAGE_EXTENSIONS:
        suffix = '.zip' if selected_filter == ZIP_FILTER else PACKAGE_EXT
        output = output.with_name(output.name + suffix)
        if output.exists():
            answer = QMessageBox.question(parent, 'Reemplazar archivo', f'¿Reemplazar «{output.name}»?',
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
    try:
        run_io(parent, 'Preparando la app para exportar…', lambda: store.export_app(spec['id'], output))
    except (OSError, ValueError) as error:
        app_message(parent, 'No se pudo exportar la app', str(error), warning=True)
    else:
        app_message(parent, 'App exportada', f'Se guardó «{output.name}». Los datos y ajustes personales '
                    'se pueden trasladar desde Ajustes → Datos.')


def confirm_uninstall(parent, name):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle('Desinstalar app')
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(f'¿Desinstalar «{name}»?')
    dialog.setInformativeText('La app se quitará de Cicerón. Tus datos y ajustes quedarán guardados '
                              'para cuando vuelvas a instalarla.')
    remove = dialog.addButton('Desinstalar', QMessageBox.ButtonRole.DestructiveRole)
    cancel = dialog.addButton('Cancelar', QMessageBox.ButtonRole.RejectRole)
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    dialog.exec()
    confirmed = dialog.clickedButton() is remove
    dialog.deleteLater()
    return confirmed


def edit_settings(parent, store, app):
    spec = app['package']
    try:
        current = store.settings(spec)
    except (OSError, ValueError) as error:
        QMessageBox.warning(parent, 'Configuración de la aplicación', str(error))
        return
    dialog = GlassDialog(parent)
    dialog.setWindowTitle(f"Configurar {app['name']}")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 12, 16, 14)
    layout.setSpacing(10)
    layout.addWidget(panel('title', app['name']))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content = QWidget()
    scroll.viewport().setObjectName("pageViewport")
    content.setObjectName("pageContent")
    form = QFormLayout(content)
    form.setContentsMargins(0, 0, 6, 0)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(10)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    controls = []
    expanded = 0
    for field in spec['settings']:
        value = current[field['id']]
        type_name = field['type']
        if type_name == 'boolean':
            widget = QCheckBox()
            widget.setChecked(value)
            getter = widget.isChecked
        elif type_name == 'integer':
            widget = QSpinBox()
            widget.setRange(field['min'], field['max'])
            widget.setValue(value)
            getter = widget.value
        elif type_name == 'choice':
            widget = PreferenceBox()
            widget.addItems(field['choices'])
            widget.setCurrentText(value)
            getter = widget.currentText
        elif field.get('multiline') or '\n' in value:
            widget = QPlainTextEdit(value)
            widget.setMinimumHeight(115)
            getter = widget.toPlainText
            expanded += 1
        else:
            widget = QLineEdit(value)
            widget.setMaxLength(text_setting_limit(field))
            getter = widget.text
        controls.append((field['id'], getter))
        title = panel('', field['label'])
        title.setBuddy(widget)
        widget.setAccessibleName(field['label'])
        if isinstance(widget, QPlainTextEdit):
            form.addRow(title)
            form.addRow(widget)
        else:
            form.addRow(title, widget)
    scroll.setWidget(content)
    layout.addWidget(scroll)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Save).setText('Guardar')
    buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName('primary')
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Cancelar')
    layout.addWidget(buttons)
    buttons.rejected.connect(dialog.reject)

    def save():
        try:
            store.save_settings(spec, {key: get() for key, get in controls})
        except (OSError, ValueError) as error:
            QMessageBox.warning(dialog, 'No se pudo guardar', str(error))
        else:
            dialog.accept()

    buttons.accepted.connect(save)
    dialog.resize(440, min(540, 106 + 44 * len(controls) + 104 * expanded))
    dialog.exec()
    dialog.deleteLater()
