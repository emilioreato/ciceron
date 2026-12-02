"""Opt-in local workspace for collecting questions and notes."""
from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from assistant_data import Entry, FIELDS, TEXT_LIMIT, markdown, write_markdown
from center_ui import ExpandableDialog, PreferenceBox, static_panel_title


class AssistantDialog(ExpandableDialog):
    def __init__(self, parent, notebook):
        super().__init__(parent)
        self.glass = False
        self.setWindowTitle('Cuaderno de Cicerón')
        self.notebook = notebook
        self.context = ''
        self.saved = None

        layout = self.primary_layout(8)
        header = QHBoxLayout()
        header.addWidget(static_panel_title('Cuaderno'), 1)
        back = QPushButton('Volver')
        back.clicked.connect(self.reject)
        header.addWidget(back)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('assistantTabs')
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs)
        self.status = QLabel()
        self.status.setObjectName('muted')
        self.status.setProperty('plainMaterial', True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setAccessibleName('Estado del asistente')
        layout.addWidget(self.status)

        self.tabs.addTab(self.build_draft(), 'Escribir')
        self.tabs.addTab(self.build_notebook(), 'Cuaderno')
        self.tabs.currentChanged.connect(self.change_tab)
        self.change_kind()
        self.resize(418, self.sizeHint().height())

    def open_entries(self):
        if self.tabs.currentIndex() == 1:
            self.change_tab(1)
        else:
            self.tabs.setCurrentIndex(1)

    def build_draft(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 8, 0, 0)
        box.setSpacing(8)
        metadata = QHBoxLayout()
        self.kind = PreferenceBox()
        self.kind.setAccessibleName('Tipo de entrada')
        self.kind.addItem('Consulta', 'consulta')
        self.kind.addItem('Nota', 'nota')
        self.kind.currentIndexChanged.connect(self.change_kind)
        metadata.addWidget(self.kind)
        self.topic = QLineEdit(placeholderText='Tema (opcional)')
        self.topic.setAccessibleName('Tema')
        self.topic.setMaxLength(FIELDS['topic'])
        metadata.addWidget(self.topic, 1)
        box.addLayout(metadata)

        self.text = QPlainTextEdit()
        self.text.setFixedHeight(99)
        box.addWidget(self.text)
        self.source = QLineEdit(placeholderText='Origen o enlace (opcional)')
        self.source.setAccessibleName('Origen o enlace')
        self.source.setMaxLength(FIELDS['source'])
        box.addWidget(self.source)

        attach = QHBoxLayout()
        clipboard = QPushButton('Usar texto copiado')
        clipboard.clicked.connect(self.take_clipboard)
        attach.addWidget(clipboard)
        self.remove_context_button = QPushButton('Quitar texto adjunto')
        self.remove_context_button.clicked.connect(self.remove_context)
        self.remove_context_button.hide()
        attach.addWidget(self.remove_context_button)
        attach.addStretch()
        box.addLayout(attach)
        self.context_preview = QLabel()
        self.context_preview.setWordWrap(True)
        self.context_preview.setMaximumHeight(54)
        self.context_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.context_preview.setProperty('plainMaterial', True)
        self.context_preview.hide()
        box.addWidget(self.context_preview)

        actions = QHBoxLayout()
        clear = QPushButton('Nueva')
        clear.clicked.connect(self.clear_draft)
        actions.addWidget(clear)
        actions.addStretch()
        self.copy_button = QPushButton('Copiar')
        self.copy_button.clicked.connect(self.copy_draft)
        actions.addWidget(self.copy_button)
        self.save_button = QPushButton()
        self.save_button.setObjectName('primary')
        self.save_button.clicked.connect(self.save_draft)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Save), page,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut, activated=self.save_draft)
        actions.addWidget(self.save_button)
        box.addLayout(actions)
        return page

    def build_notebook(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 8, 0, 0)
        box.setSpacing(8)
        self.entries = QListWidget()
        self.entries.setAccessibleName('Entradas del cuaderno')
        self.entries.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.entries.setProperty('controlMaterial', True)
        self.entries.setFixedHeight(105)
        box.addWidget(self.entries)
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setAccessibleName('Vista previa de la selección')
        self.preview.setPlaceholderText('Seleccioná una entrada para verla.')
        self.preview.setFixedHeight(83)
        box.addWidget(self.preview)
        actions = QHBoxLayout()
        actions.addStretch()
        self.copy_saved = QPushButton('Copiar selección')
        self.copy_saved.clicked.connect(self.copy_selection)
        actions.addWidget(self.copy_saved)
        self.export_saved = QPushButton('Exportar Markdown…')
        self.export_saved.setObjectName('primary')
        self.export_saved.clicked.connect(self.export_selection)
        actions.addWidget(self.export_saved)
        box.addLayout(actions)
        self.entries.itemSelectionChanged.connect(self.preview_selection)
        self.preview_selection()
        return page

    def change_kind(self):
        note = self.kind.currentData() == 'nota'
        label = 'Nota' if note else 'Pregunta'
        self.text.setAccessibleName(label)
        self.text.setPlaceholderText('Escribe tu nota…' if note else 'Escribe tu pregunta…')
        self.save_button.setText('Guardar nota' if note else 'Guardar consulta')
        self.copy_button.setText('Copiar nota' if note else 'Copiar consulta')

    def fields(self):
        return (self.kind.currentData(), self.text.toPlainText(), self.context,
                self.topic.text(), self.source.text())

    def take_clipboard(self):
        text = QApplication.clipboard().text()
        if not text.strip():
            self.status.setText('El portapapeles no contiene texto.')
            return
        if len(text) > TEXT_LIMIT:
            self.status.setText('Elige un fragmento de hasta 60.000 caracteres.')
            return
        self.context = text
        self.context_preview.setText('Texto adjunto · ' + text[:160].strip() + ('…' if len(text) > 160 else ''))
        self.context_preview.show()
        self.remove_context_button.show()
        self.status.setText('Texto adjunto a este borrador.')
        self.resize_to_contents()

    def remove_context(self):
        self.context = ''
        self.context_preview.clear()
        self.context_preview.hide()
        self.remove_context_button.hide()
        self.resize_to_contents()

    def clear_draft(self):
        fields = self.fields()
        if (any(value.strip() for value in fields[1:]) and self.saved != fields and
                QMessageBox.question(self, 'Nueva entrada', '¿Querés descartar el borrador actual?')
                != QMessageBox.StandardButton.Yes):
            return
        self.text.clear()
        self.topic.clear()
        self.source.clear()
        self.remove_context()
        self.saved = None
        self.status.clear()
        self.text.setFocus()

    def save_draft(self):
        fields = self.fields()
        if fields == self.saved:
            self.status.setText('Esta entrada ya está guardada.')
            return
        try:
            self.notebook.save(Entry.create(*fields))
        except (ValueError, OSError, OverflowError) as error:
            self.status.setText(str(error))
            return
        self.saved = fields
        self.status.setText('Nota guardada.' if fields[0] == 'nota' else 'Consulta guardada.')

    def copy_draft(self):
        try:
            text = markdown([Entry.create(*self.fields())])
        except ValueError as error:
            self.status.setText(str(error))
            return
        QApplication.clipboard().setText(text)
        self.status.setText('Borrador copiado.')

    def change_tab(self, index):
        if index != 1:
            self.status.clear()
            self.text.setFocus()
            return
        selected = {entry.id for entry in self.selection()}
        current = self.entries.currentItem()
        current_id = current.data(Qt.ItemDataRole.UserRole).id if current is not None else None
        try:
            entries, skipped = self.notebook.entries()
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        with QSignalBlocker(self.entries):
            self.entries.clear()
            current = None
            for entry in entries:
                kind = 'Nota' if entry.kind == 'nota' else 'Consulta'
                item = QListWidgetItem(f'{kind} · {entry.label}')
                item.setData(Qt.ItemDataRole.UserRole, entry)
                self.entries.addItem(item)
                item.setSelected(entry.id in selected)
                if entry.id == current_id:
                    current = item
            if current is not None:
                self.entries.setCurrentItem(current, QItemSelectionModel.SelectionFlag.NoUpdate)
                self.entries.scrollToItem(current)
            elif entries and not self.entries.selectedItems():
                self.entries.setCurrentRow(0)
        self.preview_selection()
        self.entries.setFocus()
        if skipped:
            self.status.setText('Se omitió una entrada ilegible.' if skipped == 1 else
                                f'Se omitieron {skipped} entradas ilegibles.')
        else:
            self.status.setText('' if entries else 'Todavía no hay entradas guardadas.')

    def showEvent(self, event):
        super().showEvent(event)
        if self.tabs.currentIndex() == 0:
            self.text.setFocus()
        else:
            self.entries.setFocus()

    def selection(self):
        rows = sorted(self.entries.row(item) for item in self.entries.selectedItems())
        return [self.entries.item(row).data(Qt.ItemDataRole.UserRole) for row in rows]

    def preview_selection(self):
        selected = self.selection()
        if len(selected) > 1:
            self.preview.setPlainText(f'{len(selected)} entradas seleccionadas\n\n' +
                                      '\n'.join(entry.label for entry in selected))
        else:
            self.preview.setPlainText(markdown(selected) if selected else '')
        self.copy_saved.setEnabled(bool(selected))
        self.export_saved.setEnabled(bool(selected))

    def copy_selection(self):
        selected = self.selection()
        if selected:
            QApplication.clipboard().setText(markdown(selected))
            self.status.setText('Selección copiada.')

    def export_selection(self):
        selected = self.selection()
        if not selected:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Exportar cuaderno', 'cuaderno-ciceron.md', 'Markdown (*.md)')
        if not path:
            return
        try:
            write_markdown(path, markdown(selected))
        except OSError as error:
            self.status.setText(f'No se pudo exportar. {error}')
            return
        self.status.setText('Cuaderno exportado.')
