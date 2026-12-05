"""Read-only all-day calendar feeds shared by Cicerón applications."""
from dataclasses import dataclass
from datetime import date
import json
from typing import TYPE_CHECKING
from uuid import uuid4

from app_packages import atomic_json

if TYPE_CHECKING:
    from agenda_reminders import Reminder


PERSONAL_SOURCE = 'ciceron-eventos'
REMINDER_SOURCE = 'ciceron-recordatorios'


@dataclass(frozen=True)
class CalendarEvent:
    source: str
    uid: str
    day: date
    title: str
    reminder: 'Reminder | None' = None


def read_events(folder, year):
    """Read independent versioned feeds. A malformed feed cannot hide the others."""
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        return []
    events = []
    for path in sorted(folder.glob('*.json')):
        try:
            if path.is_symlink() or path.stat().st_size > 1_000_000:
                continue
            feed = json.loads(path.read_text(encoding='utf-8'))
            if (not isinstance(feed, dict) or type(feed.get('schema')) is not int
                    or feed['schema'] != 1 or not isinstance(feed.get('events'), list)):
                continue
            seen = set()
            for item in feed['events']:
                if not isinstance(item, dict):
                    continue
                uid, title, iso = item.get('id'), item.get('title'), item.get('date')
                if not all(isinstance(value, str) and value.strip() for value in (uid, title, iso)):
                    continue
                try:
                    day = date.fromisoformat(iso)
                except ValueError:
                    continue
                if day.isoformat() == iso and day.year == year and uid not in seen:
                    events.append(CalendarEvent(path.stem, uid, day, title.strip()))
                    seen.add(uid)
        except (OSError, ValueError):
            continue
    return events


class PersonalCalendar:
    def __init__(self, folder):
        self.path = folder / f'{PERSONAL_SOURCE}.json'

    def load(self):
        if self.path.parent.is_symlink() or self.path.parent.is_junction() or self.path.is_symlink():
            raise ValueError('El archivo de la agenda apunta fuera de Cicerón.')
        try:
            if self.path.stat().st_size > 1_000_000:
                raise ValueError('El archivo de la agenda es demasiado grande.')
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('events'), list):
            raise ValueError('El archivo de la agenda tiene un formato inválido.')
        seen = set()
        for item in data['events']:
            if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key].strip()
                                                     for key in ('id', 'date', 'title')):
                raise ValueError('Hay un evento inválido en la agenda.')
            if date.fromisoformat(item['date']).isoformat() != item['date'] or item['id'] in seen:
                raise ValueError('Hay una fecha inválida o un evento repetido en la agenda.')
            seen.add(item['id'])
        return data['events']

    def store(self, events):
        if len(events) > 2000:
            raise ValueError('La agenda personal admite hasta 2000 eventos.')
        atomic_json(self.path, {'schema': 1, 'events': events})

    def save(self, day, title, uid=None):
        title = title.strip()
        if not title or len(title) > 160:
            raise ValueError('Escribí un título de hasta 160 caracteres.')
        events = self.load()
        item = {'id': uid or uuid4().hex, 'date': day.isoformat(), 'title': title}
        if uid is None:
            events.append(item)
        elif not any(event['id'] == uid for event in events):
            raise ValueError('El evento ya no existe.')
        else:
            events = [item if event['id'] == uid else event for event in events]
        self.store(events)
        return CalendarEvent(PERSONAL_SOURCE, item['id'], day, title)

    def remove(self, uid):
        events = self.load()
        remaining = [event for event in events if event['id'] != uid]
        if len(remaining) != len(events):
            self.store(remaining)
