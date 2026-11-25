"""The shared Cicerón agenda and editor for local all-day events."""
from datetime import date, timedelta

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QDateEdit, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton)

from app_identity import BIRTHDAY_PACKAGE
from calendar_data import PERSONAL_SOURCE
from center_ui import ExpandableDialog, PreferenceBox, static_panel_title


class CalendarDialog(ExpandableDialog):
    def __init__(self, parent, store, events, calendar_days, year_dialog, open_timer, *, reserve_right=0, motion=True):
        super().__init__(parent, attached=True)
        self.setWindowTitle('Agenda de Cicerón')
        self.store = store
        self.events = events
        self.calendar_days = calendar_days
        self.year_dialog = year_dialog
        self.open_timer = open_timer
        self.reserve_right = reserve_right
        self.motion = motion
        self.year = None
        self.editing = None
        self.filter_day = date.today()

        layout = self.primary_layout(8)
        heading = QHBoxLayout()
        heading.addWidget(static_panel_title('Agenda'), 1)
        self.annual = QPushButton('Almanaque')
        self.annual.setToolTip('Consultar el año y elegir una fecha')
        self.annual.setEnabled(year_dialog is not None)
        self.annual.clicked.connect(self.open_year)
        heading.addWidget(self.annual)
        layout.addLayout(heading)

        filters = QHBoxLayout()
        self.range = PreferenceBox()
        self.range.setAccessibleName('Período de la agenda')
        for label, days in (('Hoy', 1), ('Próximos 7 días', 7), ('Próximos 30 días', 30),
                            ('Próximos 90 días', 90), ('Fecha elegida', 0)):
            self.range.addItem(label, days)
        self.range.setCurrentIndex(2)
        filters.addWidget(self.range, 1)
        self.copy = QPushButton('Copiar lista')
        self.copy.clicked.connect(self.copy_events)
        filters.addWidget(self.copy)
        layout.addLayout(filters)

        self.items = QListWidget()
        self.items.setAccessibleName('Eventos de la agenda')
        self.items.setProperty('controlMaterial', True)
        self.items.setFixedHeight(142)
        self.items.currentItemChanged.connect(self.select_event)
        layout.addWidget(self.items)

        self.title = QLineEdit(placeholderText='Nombre del evento')
        self.title.setAccessibleName('Nombre del evento')
        self.title.setMaxLength(160)
        self.title.returnPressed.connect(self.save_event)
        layout.addWidget(self.title)

        date_actions = QHBoxLayout()
        self.day = QDateEdit(QDate.currentDate())
        self.day.setAccessibleName('Fecha del evento')
        self.day.setDisplayFormat('dd-MM-yyyy')
        self.day.setDateRange(QDate(100, 1, 1), QDate(9999, 12, 31))
        self.day.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        date_actions.addWidget(self.day, 1)
        timer = QPushButton('Usar en Timer')
        timer.setToolTip('Abrir el Timer con la fecha y el título del evento')
        timer.clicked.connect(self.send_to_timer)
        date_actions.addWidget(timer)
        layout.addLayout(date_actions)

        actions = QHBoxLayout()
        self.remove = QPushButton('Eliminar')
        self.remove.setObjectName('destructive')
        self.remove.clicked.connect(self.remove_event)
        self.reset = QPushButton('Nuevo')
        self.reset.clicked.connect(self.clear_selection)
        self.save = QPushButton('Añadir')
        self.save.setObjectName('primary')
        self.save.clicked.connect(self.save_event)
        for control in (self.annual, self.range, self.copy, self.title, self.day,
                        timer, self.remove, self.reset, self.save):
            control.setFixedHeight(34)
        actions.addWidget(self.remove)
        actions.addWidget(self.reset)
        actions.addStretch()
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self.select_event(None)
        self.status = QLabel()
        self.status.setObjectName('muted')
        self.status.setProperty('plainMaterial', True)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.range.currentIndexChanged.connect(self.refresh)
        self.refresh()
        self.resize(380, self.sizeHint().height())

    def visible_dates(self):
        days = self.range.currentData()
        start = self.filter_day if days == 0 else date.today()
        return start, start + timedelta(days=max(0, days - 1))

    def refresh(self, *, select=None):
        start, end = self.visible_dates()
        current = self.items.currentItem()
        if select is None and current is not None:
            select = current.data(Qt.ItemDataRole.UserRole)
        with QSignalBlocker(self.items):
            self.items.clear()
            selected_item = None
            for year in range(start.year, end.year + 1):
                for event in self.events(year):
                    if not start <= event.day <= end:
                        continue
                    source = {PERSONAL_SOURCE: 'Personal', BIRTHDAY_PACKAGE: 'Cumpleaños',
                              'ciceron-timer': 'Timer'}.get(event.source, event.source)
                    text = f'{event.day:%d/%m}  ·  {event.title}  ·  {source}'
                    item = QListWidgetItem(text)
                    item.setToolTip(text)
                    item.setData(Qt.ItemDataRole.UserRole, event)
                    self.items.addItem(item)
                    if select is not None and (event.source, event.uid) == (select.source, select.uid):
                        selected_item = item
            self.items.setCurrentItem(selected_item)
        self.copy.setEnabled(self.items.count() > 0)
        self.status.setText('' if self.items.count() else 'No hay eventos en este período.')

    def show_day(self, day, *, select=None):
        self.filter_day = day
        index = self.range.findData(0)
        with QSignalBlocker(self.range):
            self.range.setItemText(index, f'Fecha · {day:%d/%m/%Y}')
            self.range.setCurrentIndex(index)
        self.refresh(select=select)

    def select_event(self, item, *_):
        event = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.editing = event if event is not None and event.source == PERSONAL_SOURCE else None
        self.remove.setVisible(self.editing is not None)
        self.remove.setEnabled(self.editing is not None)
        self.reset.setVisible(item is not None)
        self.save.setText('Guardar cambios' if self.editing else 'Añadir')
        self.title.setText(self.editing.title if self.editing else '')
        if event is not None:
            self.day.setDate(QDate(event.day.year, event.day.month, event.day.day))

    def clear_selection(self):
        with QSignalBlocker(self.items):
            self.items.setCurrentItem(None)
        self.select_event(None)
        self.title.setFocus()

    def save_event(self):
        try:
            event = self.store.save(self.day.date().toPython(), self.title.text(),
                                    self.editing.uid if self.editing else None)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        start, end = self.visible_dates()
        if start <= event.day <= end:
            self.refresh(select=event)
        else:
            self.show_day(event.day, select=event)
        self.select_event(self.items.currentItem())
        self.status.setText('Evento guardado.')

    def remove_event(self):
        event = self.editing
        if event is None:
            return
        if QMessageBox.question(self, 'Eliminar evento', '¿Querés eliminar este evento de la agenda?') != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove(event.uid)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.clear_selection()
        self.refresh()
        self.status.setText('Evento eliminado.')

    def copy_events(self):
        QApplication.clipboard().setText('\n'.join(self.items.item(i).text() for i in range(self.items.count())))
        self.status.setText('Agenda copiada.')

    def send_to_timer(self):
        title = self.title.text().strip()
        item = self.items.currentItem()
        if not title and item is not None:
            event = item.data(Qt.ItemDataRole.UserRole)
            if event.source != 'ciceron-timer':
                title = event.title
        self.open_timer(self.day.date().toPython(), title or None)

    def open_year(self):
        if self.year is not None:
            self.year.reject()
            return
        if self.year_dialog is None:
            return

        def choose_day(day):
            if self.editing is None and not self.title.text().strip():
                self.day.setDate(QDate(day.year, day.month, day.day))
            self.show_day(day)

        selected = self.filter_day if self.range.currentData() == 0 else self.day.date().toPython()
        year = self.year_dialog(self, selected, select_date=choose_day,
                                events_for_year=self.calendar_days, reserve_right=self.reserve_right,
                                motion=self.motion)
        self.year = year

        def finished():
            if self.year is year:
                self.year = None
            year.deleteLater()

        year.finished.connect(finished)
        year.place_by(self.annual)
        year.show()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        if self.year is not None:
            self.year.reject()
        super().hideEvent(event)
