"""Local wall-clock reminders and their persisted delivery state."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
import json
import re
from uuid import uuid4

from app_packages import atomic_json


REPEATS = {'none': 'Una vez', 'daily': 'Cada día', 'weekdays': 'De lunes a viernes', 'weekly': 'Cada semana'}
REMINDER_LIMIT = 2000
# A title can take up to six UTF-8 bytes per character after JSON escaping.
REMINDER_FILE_LIMIT = 3_000_000


def local_minute(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', value):
        raise ValueError('Indicá fecha y hora locales con el formato AAAA-MM-DDTHH:MM.')
    return datetime.fromisoformat(value)


def minute(value):
    return value.isoformat(timespec='minutes')


@dataclass(frozen=True)
class Reminder:
    id: str
    title: str
    when: str
    repeat: str = 'none'
    snooze: str = ''
    last_notice: str = ''
    done: bool = False

    @property
    def alarm(self):
        if self.done:
            return None
        if self.repeat == 'none' and self.last_notice:
            return local_minute(self.snooze) if self.snooze else None
        return local_minute(min(self.when, self.snooze)) if self.snooze else local_minute(self.when)


class ReminderStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        path = self.path
        if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
            raise ValueError('El archivo de recordatorios apunta fuera de la Agenda.')
        try:
            if path.stat().st_size > REMINDER_FILE_LIMIT:
                raise ValueError('El archivo de recordatorios es demasiado grande.')
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
                or not isinstance(data.get('reminders'), list)):
            raise ValueError('El archivo de recordatorios tiene un formato inválido.')
        reminders = []
        seen = set()
        for item in data['reminders']:
            try:
                reminder = Reminder(**item)
                self.validate(reminder)
                if reminder.id in seen:
                    raise ValueError('ID repetido.')
            except (TypeError, ValueError) as error:
                raise ValueError('Hay un recordatorio inválido. Se conservó el archivo original.') from error
            seen.add(reminder.id)
            reminders.append(reminder)
        return reminders

    @staticmethod
    def validate(reminder):
        if not isinstance(reminder.id, str) or not re.fullmatch(r'[0-9a-f]{32}', reminder.id):
            raise ValueError('Identificador de recordatorio inválido.')
        if not isinstance(reminder.title, str) or not 1 <= len(reminder.title.strip()) <= 160:
            raise ValueError('Escribí un título de hasta 160 caracteres.')
        if not isinstance(reminder.repeat, str) or reminder.repeat not in REPEATS or type(reminder.done) is not bool:
            raise ValueError('Repetición o estado inválido.')
        local_minute(reminder.when)
        for field in (reminder.snooze, reminder.last_notice):
            if field != '':
                local_minute(field)

    def write(self, reminders):
        if len(reminders) > REMINDER_LIMIT:
            raise ValueError(f'La Agenda admite hasta {REMINDER_LIMIT} recordatorios.')
        atomic_json(self.path, {'schema': 1, 'reminders': [asdict(item) for item in reminders]})

    def save(self, title, when, repeat='none', *, uid=None, now=None, preview=False):
        now = now or datetime.now()
        reminders = self.load()
        old = self.find(reminders, uid) if uid else None
        reminder = Reminder(old.id if old else uuid4().hex, ' '.join(title.split()), when, repeat)
        self.validate(reminder)
        start = local_minute(when)
        if repeat == 'weekdays' and start.weekday() > 4:
            start += timedelta(days=7 - start.weekday())
            when = minute(start)
            reminder = replace(reminder, when=when)
        unchanged_schedule = old is not None and (when, repeat) == (old.when, old.repeat)
        if not unchanged_schedule and start <= now:
            raise ValueError('Elegí una fecha y hora futuras para el aviso.')
        if unchanged_schedule:
            reminder = replace(old, title=reminder.title)
        if old is None:
            match = next((item for item in reminders if not item.done and item.alarm is not None
                          and (item.title.casefold(), item.when, item.repeat) ==
                          (reminder.title.casefold(), when, repeat)), None)
            if match:
                return match
        if not preview:
            self.write([item for item in reminders if item.id != reminder.id] + [reminder])
        return reminder

    @staticmethod
    def find(reminders, uid):
        for reminder in reminders:
            if reminder.id == uid:
                return reminder
        raise ValueError('El recordatorio ya no existe.')

    def act(self, uid, action, *, minutes=10, now=None, from_notice=False, preview=False):
        now = now or datetime.now()
        reminders = self.load()
        old = self.find(reminders, uid)
        if action == 'delete':
            if not preview:
                self.write([item for item in reminders if item.id != uid])
            return old
        if action == 'done':
            updated = replace(old, done=True, snooze='')
        elif action == 'snooze' and type(minutes) is int and 1 <= minutes <= 1440:
            alarm = None if from_notice else old.alarm
            base = max(now, alarm or now)
            delay = timedelta(minutes=minutes + bool(base.second or base.microsecond))
            try:
                updated = replace(old, done=False, snooze=minute(base + delay))
            except OverflowError as error:
                raise ValueError('El aviso pospuesto queda fuera de las fechas que admite la Agenda.') from error
            if old.repeat == 'none' and not old.last_notice:
                updated = replace(updated, when=updated.snooze, snooze='')
            elif old.repeat != 'none' and alarm == local_minute(old.when):
                next_day = next_occurrence(alarm, old.repeat, base)
                if next_day is None:
                    updated = replace(updated, when=updated.snooze, snooze='', repeat='none', last_notice='')
                else:
                    updated = replace(updated, when=minute(next_day))
        else:
            raise ValueError('Podés posponer el recordatorio entre 1 y 1440 minutos.')
        if not preview:
            self.write([updated if item.id == uid else item for item in reminders])
        return updated

    def due(self, now):
        reminders = self.load()
        due = []
        updated = []
        for reminder in reminders:
            alarm = reminder.alarm
            if alarm is not None and alarm <= now:
                due.append(reminder)
                when = local_minute(reminder.when)
                repeat = reminder.repeat
                if reminder.repeat != 'none' and when <= now:
                    next_day = next_occurrence(when, repeat, now)
                    if next_day is None:
                        repeat = 'none'
                    else:
                        when = next_day
                snooze = reminder.snooze if reminder.snooze and local_minute(reminder.snooze) > now else ''
                reminder = replace(reminder, when=minute(when), repeat=repeat, last_notice=minute(alarm), snooze=snooze)
            updated.append(reminder)
        if due:
            self.write(updated)
        return sorted(due, key=lambda reminder: reminder.alarm)


def next_occurrence(when, repeat, now):
    step = 7 if repeat == 'weekly' else 1
    try:
        when += timedelta(days=max(1, (now.date() - when.date()).days // step) * step)
        if when <= now:
            when += timedelta(days=step)
        while repeat == 'weekdays' and when.weekday() > 4:
            when += timedelta(days=1)
        return when
    except OverflowError:
        return None
