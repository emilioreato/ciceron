"""Host the project-owned Happy Birthday panel without importing installed packages."""
from collections import defaultdict
from functools import lru_cache
import importlib
import sys
import types
import winreg

from app_identity import AppIdentity, BIRTHDAY_PACKAGE
from app_packages import BUNDLED_PACKAGES, folder_manifest
from calendar_data import CalendarEvent, read_events


APP_ID = BIRTHDAY_PACKAGE
FOLDER = BUNDLED_PACKAGES / 'happy-birthday'


@lru_cache(maxsize=1)
def integrated_manifest():
    try:
        return folder_manifest(FOLDER) if (FOLDER / 'qt_agenda.py').is_file() else None
    except (OSError, ValueError):
        return None


def supports_integrated_panel(spec):
    bundled = integrated_manifest()
    if bundled is None or spec['id'] != APP_ID or spec.get('data') != bundled.get('data'):
        return False
    # Installed 1.x releases with this contract can use the center's newer UI.
    # A newer package may have behavior the bundled panel does not implement.
    installed = tuple(map(int, spec['version'].split('.')))
    current = tuple(map(int, bundled['version'].split('.')))
    return installed[0] == current[0] and installed <= current


def agenda_module():
    if not (FOLDER / 'qt_agenda.py').is_file():
        return None
    name = '_ciceron_builtin_birthday'
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(FOLDER)]
        sys.modules[name] = package
    return importlib.import_module(name + '.qt_agenda')


class BirthdayHost:
    def __init__(self, center, item):
        self.center = center
        self.item = item
        self.identity = AppIdentity.from_entry(item)
        self.agenda = None

    def update_entry(self, item):
        if item == self.item:
            return
        self.item = item
        identity = AppIdentity.from_entry(item)
        if (identity.name, identity.icon) != (self.identity.name, self.identity.icon):
            self.close_notification()
        self.identity = identity

    def prepare(self):
        if self.agenda is not None:
            return self.agenda
        module = agenda_module()
        if module is None:
            return None
        data = self.center.packages.data_folder(self.item['package'])
        path = data / 'cumpleanos.json'
        with self.center.packages.data_lease(APP_ID, exclusive=True):
            self.agenda = module.Agenda(path, module.load(path), self)
        self.agenda.check_reminders()
        return self.agenda

    def show(self, title, body, acknowledged):
        if self.agenda is None:
            return False
        heading, body = self.identity.notification_text(title, body)
        return self.center.show_app_notification(
            heading, body, on_click=self.open_panel, on_shown=acknowledged)

    def open_panel(self):
        dock = self.center.dock
        if dock is not None and dock.panel is not None and dock.panel.content is self.agenda:
            dock.panel.raise_()
            dock.panel.activateWindow()
        elif dock is None or dock.pending_panel is None or dock.pending_panel[0] != APP_ID:
            self.center.launch(self.item)

    def calendar_days(self, year):
        data = self.center.packages.data.parent
        events = read_events(data / 'calendario', year)
        events.extend(CalendarEvent(APP_ID, birthday.id, birthday.anniversary(year), birthday.label)
                      for birthday in self.agenda.records.entries)
        days = defaultdict(list)
        for event in sorted(events, key=lambda item: (item.day, item.title.casefold(), item.source, item.uid)):
            days[event.day].append(event.title)
        return days

    def close_notification(self):
        self.center.clear_app_notification(self.open_panel)

    def close(self):
        self.close_notification()
        if self.agenda is not None:
            dock = self.center.dock
            if dock is not None and dock.pending_panel is not None and dock.pending_panel[0] == APP_ID:
                dock.cancel_pending_panel()
            if dock is not None and dock.panel is not None and dock.panel.content is self.agenda:
                dock.panel.close()
            self.agenda.reminders.stop()
            self.agenda.deleteLater()
            self.agenda = None


def remove_legacy_startup(data):
    """Retire the separate logon job only if it points to this app's bootstrap."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run',
                        0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        name = 'Happy Birthday (Cicerón)'
        value, _ = winreg.QueryValueEx(key, name)
        if isinstance(value, str) and value.rstrip('"').endswith(str(data / 'happy-birthday-inicio.pyw')):
            winreg.DeleteValue(key, name)
