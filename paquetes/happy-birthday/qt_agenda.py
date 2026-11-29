"""Cicerón frontend for the same agenda, notification history and data format."""
from calendar import monthrange
import csv
from contextlib import nullcontext
from datetime import date
from html import escape
from pathlib import Path
import time
import traceback

from PySide6.QtCore import (QEasingCurve, QEvent, QItemSelectionModel, QLocale,
                            QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QBrush, QColor, QIcon, QImage, QKeySequence, QLinearGradient,
                           QPainter, QPainterPath, QPen, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QHeaderView,
                               QGridLayout, QHBoxLayout, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPushButton, QTableWidget,
                               QScrollArea, QStyle, QStyledItemDelegate, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget)

from center_ui import SmoothWheelScroll
from miniapp_ui import MiniappDialog, panel, stylesheet
if __package__:
    from . import birthdays as model, startup, windows_tray
else:
    import birthdays as model
    import startup
    import windows_tray

Birthday, clean_name, days_in_year, fold = model.Birthday, model.clean_name, model.days_in_year, model.fold
load, merge_legacy, parse_date = model.load, model.merge_legacy, model.parse_date
pending_today, record_notifications = model.pending_today, model.record_notifications
same_person, save, upcoming = model.same_person, model.save, model.upcoming
Tray, activate_existing, bring_to_front = windows_tray.Tray, windows_tray.activate_existing, windows_tray.bring_to_front

HERE = Path(__file__).resolve().parent
FORM_EXAMPLES = (
    ('8-9-2004', 'Gabriel Jiménez'),
    ('14-2-1998', 'Lucía Morales'),
    ('22-7-1995', 'Martín Vega'),
    ('5-12', 'Sofía Herrera'),
    ('29-2-2000', 'Diego Navarro'),
    ('17-4', 'Valentina Ruiz'),
    ('3-10-1992', 'Tomás Romero'),
    ('26-6-2001', 'Camila Torres'),
    ('11-1', 'Nicolás Castro'),
    ('19-11-1997', 'Elena Flores'),
)


def action(layout, text, callback, role=''):
    button = QPushButton(text)
    button.setObjectName(role)
    button.clicked.connect(callback)
    layout.addWidget(button)
    return button


def agenda_heading(role, text):
    heading = panel(role, text)
    heading.setProperty('plainMaterial', True)
    return heading


class BirthdayList(QListWidget):
    ROW_HEIGHT = 31

    def __init__(self):
        super().__init__()
        self.setProperty('controlMaterial', True)
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.TopToBottom)
        self.setWrapping(False)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.wheel_animation = SmoothWheelScroll(self, self.ROW_HEIGHT)
        self.setStyleSheet("""
            QListWidget { border-radius: 11px; padding: 5px 6px 7px; font-size: 12px; }
            QListWidget::item { min-height: 20px; padding: 2px 5px; border-radius: 6px; }
        """)

    def hideEvent(self, event):
        self.wheel_animation.stop()
        super().hideEvent(event)

    def wheelEvent(self, event):
        if not self.wheel_animation.handle(event):
            super().wheelEvent(event)


class SearchButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(self.palette().buttonText().color())
            pen.setWidthF(1.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.translate(self.width() / 2 - 1, self.height() / 2 - 1)
            painter.drawEllipse(QRectF(-5, -5, 10, 10))
            painter.drawLine(4, 4, 7, 7)


class MonthTable(QTableWidget):
    def wheelEvent(self, event):
        event.ignore()


TODAY_ROLE = Qt.ItemDataRole.UserRole + 1


class CalendarDayDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(TODAY_ROLE):
            # The regular selection color would cover today's highlight on open.
            option.state &= ~QStyle.StateFlag.State_Selected


class BirthdayRow(QWidget):
    def __init__(self, rows, item, text, on_delete, on_edit):
        super().__init__(rows)
        self.rows, self.item = rows, item
        self.on_edit = on_edit
        self.setStyleSheet('background: transparent;')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(0)
        layout.addStretch(1)
        self.remove = QPushButton('×')
        self.remove.setObjectName('birthdayRemove')
        self.remove.setAccessibleName(f'Eliminar {text}')
        self.remove.setToolTip('Eliminar este cumpleaños')
        self.remove.setFixedSize(23, 23)
        self.remove.setStyleSheet("""
            QPushButton#birthdayRemove {
                color: #d94848; font-size: 18px; font-weight: 700;
                border: none; border-radius: 6px; padding: 0; background: transparent;
            }
            QPushButton#birthdayRemove:hover { background: rgba(217, 72, 72, 28); }
        """)
        self.remove.clicked.connect(on_delete)
        self.remove.hide()
        layout.addWidget(self.remove)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.rows.setCurrentItem(self.item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.rows.setCurrentItem(self.item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.on_edit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class Agenda(MiniappDialog):
    def __init__(self, path, state, host=None):
        super().__init__(attached=host is not None)
        self.setProperty('scrollWithinContent', True)
        self.host = host
        self.path, self.records = path, state
        self.trace_id = f'{time.time_ns():x}'
        self.editing = None
        self.startup_enabled = None
        self.attempted = None
        self.receipts = {}
        self.current_day = date.today()
        self.year_dialog = None
        if host is None:
            self.setWindowFlag(Qt.WindowType.Tool)
        self.setWindowTitle('Happy Birthday')
        self.setWindowIcon(QIcon(str(HERE / 'icono.ico')))
        self.resize(455, 365)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(agenda_heading('title', 'Happy Birthday'))
        header.addStretch()
        action(header, 'Almanaque', self.open_year).setFixedHeight(34)
        more = action(header, 'Más', lambda: None, 'quiet')
        more.setFixedHeight(34)
        more.setStyleSheet("""
            QPushButton { padding-right: 23px; }
            QPushButton::menu-indicator {
                subcontrol-origin: border; subcontrol-position: right center;
                right: 8px; width: 10px; height: 10px;
            }
        """)
        menu = QMenu(more)
        menu.addAction('Importar CSV…', self.import_csv)
        menu.addAction('Exportar CSV…', self.export_csv)
        if host is None:
            self.autostart = menu.addAction('Iniciar con Windows')
            self.autostart.setCheckable(True)
            self.autostart.triggered.connect(self.configure_startup)
        menu.addAction('Probar aviso de Windows', self.test_notice)
        if host is None:
            menu.addSeparator()
            menu.addAction('Salir y pausar avisos', self.quit)
        more.setMenu(menu)
        layout.addLayout(header)

        entry = QVBoxLayout()
        entry.setSpacing(3)
        entry.addWidget(agenda_heading('heading', 'Nuevo cumpleaños'))
        form = QHBoxLayout()
        form.setSpacing(8)
        self.day = QLineEdit()
        self.day.setAccessibleName('Fecha de cumpleaños')
        self.day.setToolTip('Día-mes-año o día-mes. También acepta barras, puntos o espacios.')
        self.name = QLineEdit()
        self.name.setAccessibleName('Nombre')
        self.example_index = 0
        self.set_example()
        self.example_timer = QTimer(self, interval=5_000)
        self.example_timer.timeout.connect(self.next_example)
        form.addWidget(self.day, 3)
        form.addWidget(self.name, 3)
        self.submit_button = action(form, 'Añadir', self.submit, 'primary')
        entry.addLayout(form)
        self.feedback = panel('muted', '')
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        entry.addWidget(self.feedback)
        layout.addLayout(entry)
        self.feedback.hide()
        self.feedback_timer = QTimer(self, singleShot=True)
        self.feedback_timer.timeout.connect(lambda: self.set_feedback(''))

        upcoming_bar = QWidget()
        upcoming_bar.setFixedHeight(30)
        upcoming_header = QHBoxLayout(upcoming_bar)
        upcoming_header.setContentsMargins(0, 0, 0, 0)
        upcoming_header.setSpacing(6)
        upcoming_header.addWidget(agenda_heading('heading', 'Próximos cumpleaños'), 1)
        self.search = QLineEdit()
        self.search.setAccessibleName('Buscar cumpleaños')
        self.search.setPlaceholderText('Buscar cumpleaños')
        self.search.setFixedHeight(28)
        self.search.setMaximumWidth(170)
        self.search.setClearButtonEnabled(True)
        self.search.hide()
        upcoming_header.addWidget(self.search)
        self.search_button = SearchButton()
        self.search_button.setObjectName('quiet')
        self.search_button.setFixedSize(30, 28)
        self.search_button.setAccessibleName('Buscar cumpleaños')
        self.search_button.setToolTip('Buscar cumpleaños (Ctrl+F)')
        self.search_button.setCheckable(True)
        self.search_button.setAutoDefault(False)
        self.search_button.toggled.connect(self.set_search_open)
        upcoming_header.addWidget(self.search_button)
        layout.addWidget(upcoming_bar)
        for control in (self.day, self.name, self.submit_button):
            control.setFixedHeight(34)
        self.rows = BirthdayList()
        self.rows.setAccessibleName('Cumpleaños próximos')
        layout.addWidget(self.rows, 1)
        self.empty = agenda_heading('muted', '')
        self.empty.setMinimumHeight(26)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.empty, 1)
        self.rows.currentItemChanged.connect(lambda *_: self.update_actions())
        self.search.textChanged.connect(self.render)
        self.day.returnPressed.connect(self.submit)
        self.name.returnPressed.connect(self.submit)
        QShortcut(QKeySequence('Ctrl+N'), self, activated=self.clear_form)
        QShortcut(QKeySequence('Ctrl+F'), self, activated=self.focus_search)
        QShortcut(QKeySequence('Ctrl+L'), self, activated=self.open_year)
        self.render()
        self.trace('agenda-init', module=str(Path(__file__).resolve()), host=host is not None,
                   records=len(self.records.entries))

        self.tray = (host if host is not None else
                     Tray(self, path.parent, HERE / 'icono.ico', self.restore, self.quit,
                          self.check_reminders, self.open_today))
        self.reminders = QTimer(self, interval=45_000)
        self.reminders.timeout.connect(self.check_reminders)
        self.reminders.start()

    # The native notification helper schedules follow-up work on its UI loop.
    def after_idle(self, callback):
        QTimer.singleShot(0, self, callback)

    def state(self):
        return 'normal' if self.isVisible() else 'withdrawn'

    def trace(self, event, **fields):
        """Append bounded UI diagnostics without recording birthday names or images."""
        log = self.path.parent / 'happy-birthday-ui.log'
        try:
            if log.exists() and log.stat().st_size > 131072:
                with log.open('r', encoding='utf-8', errors='replace') as stream:
                    recent = stream.read()[-65536:]
                log.write_text(recent, encoding='utf-8')
            # repr keeps traceback newlines escaped so each event stays on one line.
            details = ' '.join(f'{key}={value!r}' for key, value in fields.items())[:4096]
            line = f'{time.strftime("%Y-%m-%d %H:%M:%S")} session={self.trace_id} {event} {details}\n'
            with log.open('a', encoding='utf-8') as stream:
                stream.write(line)
        except (OSError, UnicodeError):
            pass

    def trace_exception(self, event):
        self.trace(event, traceback=traceback.format_exc())

    def set_feedback(self, text, *, timeout=0):
        self.feedback_timer.stop()
        self.feedback.setText(text)
        self.feedback.setToolTip(text)
        self.feedback.setVisible(bool(text))
        if text and timeout > 0:
            self.feedback_timer.start(timeout)

    def commit(self, state):
        try:
            lease = self.host.center.packages.data_lease(self.host.item['package']['id'], exclusive=False) if self.host else nullcontext()
            with lease:
                if self.host and load(self.path) != self.records:
                    self.check_reminders()
                    self.set_feedback('La agenda cambió. Revisá los datos y volvé a guardar.')
                    return False
                save(self.path, state)
        except (OSError, ValueError) as error:
            self.set_feedback(f'No se pudo guardar la agenda. {error}')
            return False
        self.records = state
        return True

    def selected(self):
        row = self.rows.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row else None

    def update_actions(self):
        current = self.rows.currentItem()
        for index in range(self.rows.count()):
            item = self.rows.item(index)
            row = self.rows.itemWidget(item)
            if isinstance(row, BirthdayRow):
                row.remove.setVisible(item is current)

    def clear_rows(self):
        """Remove row widgets as well as model items before rebuilding the list."""
        removed_widgets = 0
        for index in range(self.rows.count()):
            item = self.rows.item(index)
            widget = self.rows.itemWidget(item)
            if widget is None:
                continue
            self.rows.removeItemWidget(item)
            widget.hide()
            widget.deleteLater()
            removed_widgets += 1
        self.rows.clear()
        return removed_widgets

    def render(self):
        self.rows.wheel_animation.stop()
        removed_widgets = self.clear_rows()
        today = date.today()
        needle = fold(self.search.text())
        seen_people = set()
        duplicate_person_dates = 0
        for birthday in self.records.entries:
            key = fold(birthday.name), birthday.day, birthday.month
            if key in seen_people:
                duplicate_person_dates += 1
            seen_people.add(key)
        rows_rendered = 0
        for birthday in upcoming(self.records.entries, today):
            if needle and needle not in fold(f'{birthday.label} {birthday.short_date}'):
                continue
            upcoming_day = birthday.next_date(today)
            age = birthday.upcoming_age(upcoming_day)
            age_label = f' · {age} años' if age is not None else ''
            row_text = f'{birthday.label}   ·   {upcoming_day:%d-%m-%Y}{age_label}'
            row = QListWidgetItem(row_text)
            row.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            row.setToolTip(row_text)
            row.setData(Qt.ItemDataRole.UserRole, birthday)
            row.setSizeHint(QSize(0, self.rows.ROW_HEIGHT))
            self.rows.addItem(row)
            row_widget = BirthdayRow(
                self.rows,
                row,
                birthday.label,
                lambda checked=False, entry=birthday: self.delete_birthday(entry),
                self.edit_selected,
            )
            self.rows.setItemWidget(row, row_widget)
            rows_rendered += 1
        self.empty.setText('No hay resultados.' if needle and self.records.entries else 'Todavía no hay cumpleaños guardados.')
        self.empty.setVisible(self.rows.count() == 0)
        self.rows.setVisible(self.rows.count() != 0)
        self.update_actions()
        if not needle:
            self.trace('list-render', module=str(Path(__file__).resolve()),
                       records=len(self.records.entries), rows=rows_rendered,
                       duplicate_person_dates=duplicate_person_dates,
                       previous_row_widgets_removed=removed_widgets,
                       display_text_sources=rows_rendered, row_widgets=rows_rendered,
                       row_widget_text_labels=0)

    def set_search_open(self, opened):
        self.search.setVisible(opened)
        if opened:
            self.search.setFocus()
        else:
            self.search.clear()

    def focus_search(self):
        if self.search_button.isVisible():
            self.search_button.setChecked(True)
            self.search.setFocus()

    def clear_form(self, *, focus=True):
        self.editing = None
        self.day.clear()
        self.name.clear()
        self.submit_button.setText('Añadir')
        self.rows.setCurrentItem(None)
        self.rows.clearSelection()
        if focus:
            self.day.setFocus()
        self.set_feedback('')

    def set_example(self):
        day, name = FORM_EXAMPLES[self.example_index]
        self.day.setPlaceholderText(f'Ej. {day}')
        self.name.setPlaceholderText(f'Ej. {name}')

    def next_example(self):
        if self.editing is None and not self.day.text() and not self.name.text() and not self.isMinimized():
            self.example_index = (self.example_index + 1) % len(FORM_EXAMPLES)
            self.set_example()

    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        self.example_timer.start()

    def hideEvent(self, event):
        self.close_year()
        QApplication.instance().removeEventFilter(self)
        self.example_timer.stop()
        self.set_feedback('')
        if self.editing is not None or self.selected() is not None:
            self.clear_form(focus=False)
        super().hideEvent(event)

    def eventFilter(self, widget, event):
        if (widget is self.search and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and event.key() == Qt.Key.Key_Escape):
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.search_button.setChecked(False)
                self.search_button.setFocus()
            return True
        if event.type() != QEvent.Type.MouseButtonPress or not isinstance(widget, QWidget):
            return False
        if self.editing is None and self.selected() is None:
            return False
        controls = (self.day, self.name, self.submit_button)
        if any(widget is control or control.isAncestorOf(widget) for control in controls):
            return False
        if self.rows.isAncestorOf(widget) and self.editing is None:
            position = self.rows.viewport().mapFromGlobal(event.globalPosition().toPoint())
            if self.rows.itemAt(position) is not None:
                return False
        self.clear_form(focus=False)
        return False

    def submit(self):
        date_text = self.day.text()
        if not date_text.strip():
            self.set_feedback('Ingresá una fecha.')
            self.day.setFocus()
            return
        try:
            parts = parse_date(date_text)
        except ValueError as error:
            self.set_feedback(str(error))
            self.day.setFocus()
            return
        try:
            name = clean_name(self.name.text(), optional=True)
        except ValueError as error:
            self.set_feedback(str(error))
            return
        birthday = Birthday(self.editing, name, *parts) if self.editing else Birthday.new(name, parts)
        others = [entry for entry in self.records.entries if entry.id != birthday.id]
        if any(same_person(birthday, entry) for entry in others):
            self.set_feedback('Ya guardaste ese cumpleaños.')
            return
        if self.commit(self.records.with_entries([*others, birthday])):
            self.clear_form()
            self.set_feedback(f'Guardado · {birthday.short_date}', timeout=2800)
            self.render()
            self.check_reminders()

    def edit_selected(self):
        birthday = self.selected()
        if birthday:
            self.editing = birthday.id
            self.day.setText(birthday.input_date)
            self.name.setText(birthday.name)
            self.name.setFocus()
            self.submit_button.setText('Guardar')

    def delete_birthday(self, birthday):
        reply = QMessageBox.question(self, 'Borrar cumpleaños', f'¿Borrar {birthday.label}?',
                                     defaultButton=QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self.commit(self.records.with_entries(entry for entry in self.records.entries if entry.id != birthday.id)):
            if self.editing == birthday.id:
                self.clear_form()
            self.render()

    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Importar cumpleaños', '', 'Archivos CSV (*.csv)')
        if not path:
            return
        try:
            rows = model.read_csv(Path(path))
        except (OSError, ValueError, csv.Error) as error:
            self.set_feedback(str(error))
            return
        before = len(self.records.entries)
        merged, skipped = merge_legacy(self.records.entries, rows)
        added = len(merged) - before
        if not added:
            self.set_feedback(f'No hay cumpleaños nuevos · Duplicados: {skipped}')
            return
        if QMessageBox.question(self, 'Importar cumpleaños', f'¿Importar {added} cumpleaños? Duplicados: {skipped}') != QMessageBox.StandardButton.Yes:
            return
        if self.commit(self.records.with_entries(merged)):
            self.set_feedback(f'Importados: {len(merged)-before} · Duplicados: {skipped}')
            self.render()
            self.check_reminders()

    def export_csv(self):
        if not self.records.entries:
            self.set_feedback('Todavía no hay cumpleaños para exportar.')
            return
        path, _ = QFileDialog.getSaveFileName(
            self, 'Exportar cumpleaños', 'cumpleanos.csv', 'Archivos CSV (*.csv)')
        if not path:
            return
        try:
            model.write_csv(Path(path), self.records.entries)
        except (OSError, ValueError, csv.Error) as error:
            self.set_feedback(f'No se pudo exportar. {error}')
            return
        self.set_feedback(f'Exportados: {len(self.records.entries)}', timeout=4500)

    def open_year(self, selected=None):
        if self.year_dialog is not None:
            self.close_year()
            return
        selected = selected if isinstance(selected, date) else date.today()
        self.trace('calendar-open-start', selected=selected.isoformat(), records=len(self.records.entries),
                   module=str(Path(__file__).resolve()))
        calendar = None
        try:
            calendar = Year(self, selected)
            self.year_dialog = calendar

            def finished(result):
                if self.year_dialog is calendar:
                    self.year_dialog = None
                self.trace('calendar-closed', result=result)
                calendar.deleteLater()

            calendar.finished.connect(finished)
            calendar.show_with_backdrop(modal=self.host is None)
            if self.year_dialog is not calendar:
                return
            self.trace('calendar-open-returned', visible=calendar.isVisible(),
                       months=len(calendar.months), card_width=calendar.card.width(),
                       card_height=calendar.card.height())
        except Exception:
            self.trace_exception('calendar-open-error')
            if self.year_dialog is calendar:
                self.year_dialog = None
            if calendar is not None:
                calendar.release_backdrops()
                calendar.reject()
                calendar.deleteLater()
            self.set_feedback('No se pudo abrir el almanaque. Diagnóstico guardado.', timeout=8000)

    def close_year(self):
        calendar, self.year_dialog = self.year_dialog, None
        if calendar is not None:
            calendar.reject()

    def open_today(self):
        self.restore()
        if self.year_dialog is None:
            self.open_year(date.today())
        else:
            self.year_dialog.show_date(date.today())

    def configure_startup(self, enabled=None):
        try:
            self.startup_enabled = startup.setup(self.path.parent, enabled=enabled)
        except OSError as error:
            self.set_feedback(f'No se pudo configurar el inicio con Windows. {error}')
        self.autostart.setEnabled(self.startup_enabled is not None)
        self.autostart.setChecked(bool(self.startup_enabled))

    def test_notice(self):
        if not self.tray.show('Happy Birthday', 'Los avisos de cumpleaños usan esta notificación.', lambda: None):
            self.set_feedback('Windows no acepta el aviso en este momento.')

    def check_reminders(self):
        if self.host is not None:
            try:
                stored = load(self.path)
            except (OSError, ValueError):
                return
            if stored != self.records:
                self.records = stored
                self.render()
        today = date.today()
        if self.current_day != today:
            self.current_day = today
            self.render()
            calendar = getattr(self, 'year_dialog', None)
            if calendar is not None:
                selected = calendar.selected
                calendar.refresh_dates(selected.year)
                calendar.show_date(selected)
        for day, entries in list(self.receipts.items()):
            if self.commit(record_notifications(self.records, day, entries)):
                del self.receipts[day]
        due = pending_today(self.records, today)
        if not due or today in self.receipts:
            return
        key = today, frozenset(entry.id for entry in due)
        now = time.monotonic()
        if self.attempted and self.attempted[0] == key and now - self.attempted[1] < 240:
            return
        title = 'Hoy hay un cumpleaños' if len(due) == 1 else f'Hoy hay {len(due)} cumpleaños'
        names = ', '.join(entry.label for entry in due[:5])
        if len(due) > 5:
            names += f' y {len(due) - 5} más'
        if self.tray.show(title, names, lambda: self.confirm_notice(today, due)):
            self.attempted = key, now

    def confirm_notice(self, day, entries):
        if not self.commit(record_notifications(self.records, day, entries)):
            self.receipts[day] = entries

    def closeEvent(self, event):
        if self.host is not None:
            super().closeEvent(event)
            return
        if self.tray.ensure():
            self.hide()
        else:
            self.showMinimized()
        event.ignore()

    def reject(self):
        if self.host is not None:
            super().reject()
        else:
            self.close()

    def restore(self):
        if not self.isVisible() or self.isMinimized():
            self.showNormal()
        window = QApplication.activeModalWidget() or self
        window.raise_()
        window.activateWindow()
        bring_to_front(int(window.winId()))
        self.check_reminders()

    def quit(self):
        self.reminders.stop()
        self.tray.close()
        QApplication.instance().exit(0)


def paint_calendar_backdrop(painter, rect, image):
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if not image.isNull():
        painter.drawImage(rect, image)
    painter.fillRect(rect, QColor(0, 0, 0, 56))


class CalendarBackdrop(QWidget):
    """A non-activating companion window on a monitor without the calendar."""

    def __init__(self, calendar, screen, image):
        super().__init__(calendar, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setScreen(screen)
        self.setGeometry(screen.availableGeometry())
        self.image = image

    def paintEvent(self, event):
        with QPainter(self) as painter:
            paint_calendar_backdrop(painter, self.rect(), self.image)

    def mousePressEvent(self, event):
        self.parentWidget().reject()
        event.accept()


class Year(QDialog):
    def __init__(self, parent, selected, *, select_date=None, events_for_year=None,
                 reserve_right=0, motion=True, dock=None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setObjectName('yearOverlay')
        self.select_date = select_date
        self.agenda = parent if select_date is None and events_for_year is None else None
        self.events_for_year = events_for_year
        self.motion = motion
        self.setWindowTitle('Almanaque')
        screen = QApplication.screenAt(parent.frameGeometry().center()) or QApplication.primaryScreen()
        self.calendar_screen = screen
        self.work = screen.availableGeometry()
        self.snapshot = QImage()
        self.glass_snapshot = QImage()
        self.companions = []
        self.watched_screens = []
        if self.agenda is not None and self.agenda.host is not None:
            dock = getattr(self.agenda.host.center, 'dock', None)
        if dock is not None and dock.isVisible() and dock.current_screen() is screen:
            reserve_right = dock.width()
        self.setScreen(screen)
        self.setGeometry(self.work)

        work = QRect(self.work)
        if reserve_right and work.width() - reserve_right >= 260:
            work.adjust(0, 0, -reserve_right, 0)
        width = min(work.width() - 24, max(640, round(min(1360, work.width() - 28) * .76)))
        height = min(work.height() - 24, max(360, round(min(880, work.height() - 28) * .78)))
        self.setStyleSheet(stylesheet(True, False, neutral=True))
        self.card = QFrame(self)
        self.card.setObjectName('yearGlass')
        self.destination = QRect((work.width() - width) // 2, (work.height() - height) // 2, width, height)
        self.card.setGeometry(self.destination)
        self.reveal_animation = QPropertyAnimation(self.card, b'geometry', self)
        self.reveal_animation.setDuration(180)
        self.reveal_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.reveal_animation.valueChanged.connect(lambda _: self.update())
        self.content = QWidget(self.card)
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.addWidget(self.content)
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(20, 15, 20, 16)
        header = QHBoxLayout()
        header.setSpacing(5)
        header.addWidget(panel('title', 'Almanaque'))
        header.addStretch()
        previous = action(header, '−', lambda: self.change(-1))
        previous.setAccessibleName('Año anterior')
        self.year = panel('heading', '')
        header.addWidget(self.year)
        following = action(header, '+', lambda: self.change(1))
        following.setAccessibleName('Año siguiente')
        today = action(header, 'Hoy', lambda: self.show_date(date.today()))
        if self.select_date is not None:
            confirm = action(header, 'Usar fecha', lambda: self.confirm_date(self.selected), 'primary')
            confirm.setAutoDefault(False)
        close = action(header, '×', self.reject if self.select_date else self.accept)
        close.setAccessibleName('Cerrar almanaque')
        for button, button_width in ((previous, 26), (following, 26), (today, 42), (close, 27)):
            button.setFixedSize(button_width, 26)
            button.setStyleSheet('QPushButton { padding: 0; border-radius: 7px; }')
            button.setAutoDefault(False)
        layout.addLayout(header)

        grid = QWidget()
        months = QGridLayout(grid)
        months.setContentsMargins(0, 0, 0, 0)
        months.setSpacing(14)
        columns = 4 if width >= 850 else 3 if width >= 620 else 2
        spanish = QLocale(QLocale.Language.Spanish)
        self.months = []
        self.accent = QColor('#ff969c')
        self.event_fill = QColor('#56333c')
        self.today_fill = QColor('#a08c57')
        self.setStyleSheet(self.styleSheet() + """
            QDialog#yearOverlay, QScrollArea#yearMonths { background: transparent; border: none; }
            QTableWidget { background: transparent; border: none; font-size: 13px;
                           selection-background-color: #723c46; selection-color: white; }
            QHeaderView::section { background: transparent; border: none; padding: 2px; }
        """)
        for index in range(12):
            tile = QVBoxLayout()
            tile.setSpacing(5)
            tile.addWidget(panel('heading', spanish.monthName(index + 1).capitalize()))
            table = MonthTable(6, 7)
            table.setItemDelegate(CalendarDayDelegate(table))
            table.setHorizontalHeaderLabels(('Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sá', 'Do'))
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            table.horizontalHeader().setMinimumSectionSize(15)
            table.verticalHeader().hide()
            cell_height = 17
            table.verticalHeader().setDefaultSectionSize(cell_height)
            table.verticalHeader().setMinimumSectionSize(cell_height)
            for row in range(6):
                table.setRowHeight(row, cell_height)
            header_height = table.horizontalHeader().sizeHint().height()
            table.setFixedHeight(6 * cell_height + header_height + 2 * table.frameWidth() + 4)
            table.setShowGrid(False)
            table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.itemSelectionChanged.connect(lambda t=table: self.select_item(t))
            table.itemClicked.connect(lambda item, t=table: self.pick_day(t, item))
            if self.select_date is not None:
                table.itemActivated.connect(lambda item: self.confirm_date(item.data(Qt.ItemDataRole.UserRole)))
            tile.addWidget(table)
            self.months.append(table)
            months.addLayout(tile, index // columns, index % columns)
        self.month_scroll = QScrollArea()
        self.month_scroll.setObjectName('yearMonths')
        self.month_scroll.setWidgetResizable(True)
        self.month_scroll.setWidget(grid)
        self.month_scroll.viewport().setAutoFillBackground(False)
        grid.setAutoFillBackground(False)
        layout.addWidget(self.month_scroll, 1)
        self.show_date(selected)

    def show_with_backdrop(self, *, modal=False):
        self.prepare_backdrops()
        if modal:
            self.open()
        else:
            self.show()

    def showEvent(self, event):
        super().showEvent(event)
        self.month_scroll.ensureWidgetVisible(self.months[self.selected.month - 1], 8, 8)
        for companion in self.companions:
            companion.show()
        motion = self.motion
        if self.agenda is not None and self.agenda.host is not None:
            motion = getattr(self.agenda.host.center, 'cfg', {}).get('dock_motion', motion)
        if motion:
            start = self.destination.translated(0, 12)
            self.reveal_animation.setStartValue(start)
            self.reveal_animation.setEndValue(self.destination)
            self.reveal_animation.start()

    def prepare_backdrops(self):
        from focus_alert import capture_screen, gaussian_backdrop

        primary = self.calendar_screen
        for screen in QApplication.screens():
            work = screen.availableGeometry().translated(-screen.geometry().topLeft())
            ratio = screen.devicePixelRatio()
            image = QImage()
            try:
                desktop = capture_screen(screen)
                if not desktop.isNull():
                    area = QRect(round(work.x() * ratio), round(work.y() * ratio),
                                 round(work.width() * ratio), round(work.height() * ratio))
                    image = gaussian_backdrop(desktop.copy(area), max(1, round(5 * ratio)))
            except (ImportError, OSError, RuntimeError, MemoryError):
                if self.agenda is not None:
                    self.agenda.trace_exception('calendar-backdrop-error')
            if screen is primary:
                self.snapshot = image
                self.glass_snapshot = image.convertToFormat(QImage.Format.Format_Grayscale8)
            else:
                self.companions.append(CalendarBackdrop(self, screen, image))
            screen.availableGeometryChanged.connect(self.dismiss_for_screen_change)
            self.watched_screens.append(screen)
        app = QApplication.instance()
        app.screenAdded.connect(self.dismiss_for_screen_change)
        app.screenRemoved.connect(self.dismiss_for_screen_change)

    def dismiss_for_screen_change(self, *_):
        self.reject()

    def release_backdrops(self):
        if self.watched_screens:
            from shiboken6 import isValid

            app = QApplication.instance()
            app.screenAdded.disconnect(self.dismiss_for_screen_change)
            app.screenRemoved.disconnect(self.dismiss_for_screen_change)
            for screen in self.watched_screens:
                if isValid(screen):
                    screen.availableGeometryChanged.disconnect(self.dismiss_for_screen_change)
            self.watched_screens.clear()
        for companion in self.companions:
            companion.close()
            companion.image = QImage()
            companion.deleteLater()
        self.companions.clear()
        self.snapshot = QImage()
        self.glass_snapshot = QImage()

    def hideEvent(self, event):
        self.reveal_animation.stop()
        self.card.setGeometry(self.destination)
        self.release_backdrops()
        QToolTip.hideText()
        super().hideEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            paint_calendar_backdrop(painter, self.rect(), self.snapshot)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = QRectF(self.card.geometry()).adjusted(.5, .5, -.5, -.5)
            glass = QPainterPath()
            glass.addRoundedRect(area, 20, 20)
            painter.save()
            painter.setClipPath(glass)
            if not self.glass_snapshot.isNull():
                # A slight magnification carries the frosted desktop into the glass.
                center = area.center()
                painter.translate(center)
                painter.scale(1.035, 1.035)
                painter.translate(-center)
                painter.drawImage(self.rect(), self.glass_snapshot)
            painter.restore()
            shade = QLinearGradient(area.topLeft(), area.bottomRight())
            shade.setColorAt(0, QColor(24, 24, 24, 223))
            shade.setColorAt(1, QColor(10, 10, 10, 239))
            painter.fillPath(glass, shade)
            rim = QLinearGradient(area.topLeft(), area.bottomLeft())
            rim.setColorAt(0, QColor(222, 222, 222, 148))
            rim.setColorAt(.38, QColor(155, 155, 155, 58))
            rim.setColorAt(1, QColor(178, 178, 178, 87))
            painter.setPen(QPen(QBrush(rim), 1))
            painter.drawPath(glass)

    def mousePressEvent(self, event):
        if not self.card.geometry().contains(event.position().toPoint()):
            if self.agenda is not None:
                self.agenda.trace('calendar-dismiss-outside', card_x=self.card.x(), card_y=self.card.y(),
                                  card_width=self.card.width(), card_height=self.card.height())
            QToolTip.hideText()
            self.reject()
            event.accept()
        else:
            super().mousePressEvent(event)

    def change(self, delta):
        try:
            year = self.selected.year + delta
            if 1 <= year <= 9999:
                self.show_date(date(year, self.selected.month, 1))
        except Exception:
            if self.agenda is None:
                raise
            self.agenda.trace_exception('calendar-year-change-error')

    def confirm_date(self, day):
        if self.select_date is not None and isinstance(day, date):
            self.select_date(day)
            self.accept()

    def pick_day(self, table, item):
        if item.toolTip():
            point = table.visualItemRect(item).bottomLeft()
            QToolTip.showText(table.viewport().mapToGlobal(point), item.toolTip(), table)
        else:
            QToolTip.hideText()

    def select_item(self, table):
        items = table.selectedItems()
        if items:
            try:
                day = items[0].data(Qt.ItemDataRole.UserRole)
                if day != self.selected:
                    self.show_date(day)
            except Exception:
                if self.agenda is None:
                    raise
                self.agenda.trace_exception('calendar-day-select-error')

    def show_date(self, selected):
        previous = getattr(self, 'selected', None)
        if previous is not None and previous.month != selected.month:
            self.months[previous.month - 1].selectionModel().clear()
        self.selected = selected
        self.year.setText(str(selected.year))
        if previous is None or previous.year != selected.year:
            self.refresh_dates(selected.year)
        first, _ = monthrange(selected.year, selected.month)
        row, column = divmod(first + selected.day - 1, 7)
        self.months[selected.month - 1].setCurrentCell(row, column)

    def refresh_dates(self, year):
        if self.events_for_year is not None:
            events = self.events_for_year(year)
        elif self.agenda is None:
            events = {}
        elif self.agenda.host is not None:
            events = self.agenda.host.calendar_days(year)
        else:
            events = {day: [entry.label for entry in entries]
                      for day, entries in days_in_year(self.agenda.records.entries, year).items()}
        today = date.today()
        for month, table in enumerate(self.months, 1):
            first, count = monthrange(year, month)
            table.clearContents()
            for day in range(1, count + 1):
                value = date(year, month, day)
                names = events.get(value, ())
                row, column = divmod(first + day - 1, 7)
                item = QTableWidgetItem(str(day))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setData(Qt.ItemDataRole.UserRole, value)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f'{value:%d-%m-%Y}')
                if value == today:
                    item.setData(TODAY_ROLE, True)
                    item.setForeground(QBrush(QColor('#161309')))
                    item.setBackground(QBrush(self.today_fill))
                elif names or column >= 5:
                    item.setForeground(QBrush(self.accent))
                if names or value == today:
                    font = table.font()
                    font.setBold(True)
                    item.setFont(font)
                if names:
                    if value != today:
                        item.setBackground(QBrush(self.event_fill))
                    details = '<br>'.join(escape(name) for name in names)
                    item.setToolTip(f'<b>{value:%d-%m-%Y}</b><br>{details}')
                table.setItem(row, column, item)


def run(folder, instance):
    hidden = startup.consume_background_start(folder)
    with instance(folder) as acquired:
        if not acquired:
            if not hidden:
                for _ in range(10):
                    if activate_existing(folder):
                        break
                    time.sleep(.1)
            return
        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        path = folder / 'cumpleanos.json'
        try:
            state = load(path)
        except (OSError, ValueError):
            if not hidden:
                QMessageBox.warning(None, 'No se pudo abrir la agenda', f'Revisá este archivo:\n{path}')
            return
        agenda = Agenda(path, state)
        QTimer.singleShot(250, agenda, agenda.configure_startup)
        QTimer.singleShot(950, agenda, agenda.check_reminders)
        if not hidden or not agenda.tray.ensure():
            agenda.restore()
            agenda.day.setFocus()
        try:
            app.exec()
        finally:
            agenda.tray.close()
