"""The shared Cicerón agenda and editor for local all-day events."""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QDate, QSignalBlocker, Qt, QTime
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QCheckBox, QDateEdit, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTimeEdit, QWidget)

from agenda_reminders import REPEATS, local_minute, minute
from app_identity import BIRTHDAY_PACKAGE
from calendar_data import CalendarEvent, PERSONAL_SOURCE, REMINDER_SOURCE
from center_ui import ExpandableDialog, PreferenceBox, static_panel_title


class CalendarDialog(ExpandableDialog):
    def __init__(self, parent, store, events, calendar_days, year_dialog, open_timer, *,
                 reminders, reminders_changed, reserve_right=0, motion=True):
        super().__init__(parent, attached=True)
        self.setWindowTitle('Agenda de Cicerón')
        self.store = store
        self.events = events
        self.calendar_days = calendar_days
        self.year_dialog = year_dialog
        self.open_timer = open_timer
        self.reminders = reminders
        self.reminders_changed = reminders_changed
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
                            ('Próximos 90 días', 90), ('Fecha elegida', 0),
                            ('Recordatorios activos', 'reminders'), ('Avisos recibidos', 'notices')):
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

        self.notify = QCheckBox('Recordarme')
        layout.addWidget(self.notify)
        self.schedule = QWidget()
        schedule = QHBoxLayout(self.schedule)
        schedule.setContentsMargins(0, 0, 0, 0)
        self.hour = QTimeEdit(QTime(9, 0))
        self.hour.setAccessibleName('Hora del aviso')
        self.hour.setDisplayFormat('HH:mm')
        self.hour.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.repeat = PreferenceBox()
        self.repeat.setAccessibleName('Repetición del recordatorio')
        for value, label in REPEATS.items():
            self.repeat.addItem(label, value)
        schedule.addWidget(self.hour)
        schedule.addWidget(self.repeat, 1)
        layout.addWidget(self.schedule)
        self.notify.toggled.connect(self.toggle_schedule)
        self.schedule.hide()

        self.notice_actions = QWidget()
        notice_actions = QHBoxLayout(self.notice_actions)
        notice_actions.setContentsMargins(0, 0, 0, 0)
        self.snooze = QPushButton('Posponer 10 min')
        self.snooze.clicked.connect(lambda: self.act_on_reminder('snooze'))
        self.done = QPushButton('Marcar hecho')
        self.done.clicked.connect(lambda: self.act_on_reminder('done'))
        notice_actions.addWidget(self.snooze)
        notice_actions.addWidget(self.done)
        layout.addWidget(self.notice_actions)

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
                        timer, self.hour, self.repeat, self.snooze, self.done, self.remove, self.reset, self.save):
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
        if not isinstance(days, int):
            return None
        start = self.filter_day if days == 0 else date.today()
        return start, start + timedelta(days=max(0, days - 1))

    def refresh(self, *, select=None):
        current = self.items.currentItem()
        if select is None:
            select = current.data(Qt.ItemDataRole.UserRole) if current is not None else self.editing
        error = ''
        try:
            events = self.visible_events()
        except (OSError, ValueError) as failure:
            events, error = [], str(failure)
        with QSignalBlocker(self.items):
            self.items.clear()
            selected_item = None
            for event in events:
                source = {PERSONAL_SOURCE: 'Personal', BIRTHDAY_PACKAGE: 'Cumpleaños',
                          'ciceron-timer': 'Timer'}.get(event.source, event.source)
                stamp = f'{event.day:%d/%m}'
                if event.reminder:
                    reminder = event.reminder
                    notices = self.range.currentData() == 'notices'
                    when = (local_minute(reminder.last_notice) if notices else
                            reminder.alarm or local_minute(reminder.last_notice or reminder.when))
                    stamp = f'{when:%d/%m %H:%M}'
                    source = 'Hecho' if reminder.done else 'Aviso' if notices or not reminder.alarm else REPEATS[reminder.repeat]
                text = f'{stamp}  ·  {event.title}  ·  {source}'
                item = QListWidgetItem(text)
                item.setToolTip(text)
                item.setData(Qt.ItemDataRole.UserRole, event)
                self.items.addItem(item)
                if select is not None and (event.source, event.uid) == (select.source, select.uid):
                    selected_item = item
            self.items.setCurrentItem(selected_item)
        self.copy.setEnabled(self.items.count() > 0)
        self.update_edit_actions()
        message = '' if self.items.count() else 'No hay eventos en esta vista.'
        if self.editing is not None and not self.editing_is_selected():
            message = 'El evento que estás editando queda fuera de esta vista. Volvé al filtro anterior para guardar.'
        self.status.setText(error or message)

    def visible_events(self):
        dates = self.visible_dates()
        if dates:
            start, end = dates
            return [event for year in range(start.year, end.year + 1) for event in self.events(year)
                    if start <= event.day <= end]
        notices = self.range.currentData() == 'notices'
        entries = []
        for reminder in self.reminders.load():
            if (notices and not reminder.last_notice) or (not notices and reminder.done):
                continue
            when = (local_minute(reminder.last_notice) if notices else
                    reminder.alarm or local_minute(reminder.last_notice or reminder.when))
            entries.append((when, CalendarEvent(REMINDER_SOURCE, reminder.id, when.date(), reminder.title, reminder)))
        return [event for _, event in sorted(entries, key=lambda pair: pair[0], reverse=notices)]

    def show_day(self, day, *, select=None):
        self.filter_day = day
        index = self.range.findData(0)
        with QSignalBlocker(self.range):
            self.range.setItemText(index, f'Fecha · {day:%d/%m/%Y}')
            self.range.setCurrentIndex(index)
        self.refresh(select=select)

    def toggle_schedule(self, enabled):
        self.schedule.setVisible(enabled)
        if self.isVisible():
            self.resize_to_contents()

    def select_event(self, item, *_):
        event = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.editing = event if event is not None and event.source in (PERSONAL_SOURCE, REMINDER_SOURCE) else None
        self.remove.setVisible(self.editing is not None)
        self.reset.setVisible(item is not None)
        self.save.setText('Guardar cambios' if self.editing else 'Añadir')
        self.title.setText(self.editing.title if self.editing else '')
        reminder = event.reminder if event is not None else None
        self.notice_actions.setVisible(reminder is not None and not reminder.done)
        with QSignalBlocker(self.notify):
            self.notify.setChecked(reminder is not None)
        self.notify.setEnabled(self.editing is None)
        if event is not None:
            self.day.setDate(QDate(event.day.year, event.day.month, event.day.day))
        if reminder:
            when = local_minute(reminder.when)
            self.day.setDate(QDate(when.year, when.month, when.day))
            self.hour.setTime(QTime(when.hour, when.minute))
            self.repeat.setCurrentIndex(self.repeat.findData(reminder.repeat))
        self.toggle_schedule(reminder is not None)
        self.update_edit_actions()

    def editing_is_selected(self):
        item = self.items.currentItem()
        if self.editing is None or item is None:
            return False
        event = item.data(Qt.ItemDataRole.UserRole)
        return (event.source, event.uid) == (self.editing.source, self.editing.uid)

    def update_edit_actions(self):
        selected = self.editing_is_selected()
        self.remove.setEnabled(selected)
        self.notice_actions.setEnabled(selected)
        self.save.setEnabled(self.editing is None or selected)

    def clear_selection(self):
        with QSignalBlocker(self.items):
            self.items.setCurrentItem(None)
        self.select_event(None)
        self.title.setFocus()

    def save_event(self):
        if self.editing is not None and not self.editing_is_selected():
            return
        try:
            if self.notify.isChecked():
                when = minute(datetime.combine(self.day.date().toPython(), self.hour.time().toPython()))
                reminder = self.reminders.save(self.title.text(), when, self.repeat.currentData(),
                                               uid=self.editing.uid if self.editing else None)
                event = CalendarEvent(REMINDER_SOURCE, reminder.id, local_minute(when).date(), reminder.title, reminder)
                self.reminders_changed()
                self.range.setCurrentIndex(self.range.findData('reminders'))
                self.refresh(select=event)
                self.select_event(self.items.currentItem())
                self.status.setText('Recordatorio guardado.')
                return
            event = self.store.save(self.day.date().toPython(), self.title.text(),
                                    self.editing.uid if self.editing else None)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        dates = self.visible_dates()
        if dates and dates[0] <= event.day <= dates[1]:
            self.refresh(select=event)
        else:
            self.show_day(event.day, select=event)
        self.select_event(self.items.currentItem())
        self.status.setText('Evento guardado.')

    def remove_event(self):
        event = self.editing
        if not self.editing_is_selected():
            return
        if QMessageBox.question(self, 'Eliminar evento', f'¿Querés eliminar «{event.title}» de la agenda?') != QMessageBox.StandardButton.Yes:
            return
        try:
            if event.source == REMINDER_SOURCE:
                self.reminders.act(event.uid, 'delete')
                self.reminders_changed()
            else:
                self.store.remove(event.uid)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.clear_selection()
        self.refresh()
        self.status.setText('Recordatorio eliminado.' if event.source == REMINDER_SOURCE else 'Evento eliminado.')

    def act_on_reminder(self, action):
        if not self.editing_is_selected() or self.editing.source != REMINDER_SOURCE:
            return
        try:
            self.reminders.act(self.editing.uid, action, from_notice=self.range.currentData() == 'notices')
        except (OSError, ValueError, OverflowError) as error:
            self.status.setText(str(error))
            return
        self.reminders_changed()
        self.clear_selection()
        self.refresh()
        self.status.setText('Recordatorio pospuesto 10 minutos.' if action == 'snooze' else 'Recordatorio completado.')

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
        year.show_with_backdrop()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        if self.year is not None:
            self.year.reject()
        super().hideEvent(event)
