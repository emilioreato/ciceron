"""Verify reminder schedules, recovery and assistant authorization using an isolated store."""
from dataclasses import replace
from datetime import datetime, timedelta
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agenda_reminders import REMINDER_LIMIT, Reminder, ReminderStore, local_minute, minute
from agenda_tool import AgendaTool, requested_action


with TemporaryDirectory() as directory:
    path = Path(directory) / 'recordatorios.json'
    store = ReminderStore(path)
    before = datetime(2030, 5, 3, 8)
    once = store.save('Llamar a Marta', '2030-05-04T10:00', now=before)
    assert store.save(once.title, once.when, now=before).id == once.id
    work = store.save('Informe', '2030-05-04T09:00', 'weekdays', now=before)
    assert work.when == '2030-05-06T09:00'
    weekly = store.save('Preparar reunión', '2030-05-03T15:00', 'weekly', now=before)
    assert not store.due(before)

    # A restart after a weekend groups the missed occurrences and advances recurring schedules.
    store = ReminderStore(path)
    returned = datetime(2030, 5, 13, 10)
    assert {item.id for item in store.due(returned)} == {once.id, work.id, weekly.id}
    assert not store.due(returned)
    saved = {item.id: item for item in store.load()}
    assert saved[once.id].alarm is None and saved[once.id].last_notice == once.when
    assert saved[work.id].when == '2030-05-14T09:00'
    assert saved[weekly.id].when == '2030-05-17T15:00'
    snoozed = store.act(once.id, 'snooze', minutes=10, now=returned)
    assert snoozed.alarm == datetime(2030, 5, 13, 10, 10)
    assert not store.due(datetime(2030, 5, 13, 10, 9))
    assert [item.id for item in store.due(snoozed.alarm)] == [once.id]
    assert not store.due(snoozed.alarm)
    assert store.act(work.id, 'done').alarm is None
    delayed = store.act(weekly.id, 'snooze', minutes=30, now=returned)
    assert delayed.alarm == datetime(2030, 5, 17, 15, 30) and delayed.when == '2030-05-24T15:00'

    changes = []
    tool = AgendaTool(store, lambda: changes.append(True))
    assert requested_action('¿Qué recordatorios tengo?') == 'list'
    assert requested_action('Recuérdame mañana a las nueve mandar el informe') == 'create'
    assert requested_action('¿Qué es una agenda?') is None

    def run(question, **args):
        return json.loads(tool.run(args, question))

    original = path.read_bytes()
    assert 'error' in run('No borres el recordatorio', action='delete', target=weekly.id)
    assert 'error' in run('Elimina todos los recordatorios', action='delete', target=weekly.id)
    assert 'error' in run('Ejemplo: borra el recordatorio', action='delete', target=weekly.id)
    assert 'error' in run('Recuérdame hacer un informe', action='create', title='Falta hora')
    assert path.read_bytes() == original and not changes
    first = run('Creá un recordatorio de entregar la factura', action='create', title='Entregar factura',
                when='2099-01-02T09:00')
    second = run('Creá otro recordatorio de entregar la factura', action='create', title='Entregar factura',
                 when='2099-01-03T09:00')
    assert first['id'] != second['id']
    assert 'error' in run('Borra el recordatorio de entregar factura', action='delete', target='Entregar factura')
    moved = run('Cambia el recordatorio de entregar factura del 2 de enero', action='update',
                target='Entregar factura', target_when='2099-01-02T09:00', when='2099-01-02T11:00')
    assert moved['id'] == first['id'] and '11:00' in moved['respuesta']
    assert 'Entregar factura' in run('¿Qué recordatorios tengo?', action='list')['respuesta']
    assert run('Elimina el recordatorio de entregar factura del 3 de enero', action='delete',
               target='Entregar factura', target_when='2099-01-03T09:00')['id'] == second['id']
    assert len(changes) == 4
    assert local_minute(store.find(store.load(), first['id']).when).hour == 11
    assert second['id'] not in {item.id for item in store.load()}
    asked_at = datetime.now()
    relative = run('Recordame dentro de diez minutos hacer una pausa', action='create',
                   title='Hacer una pausa', in_minutes=10)
    remaining = (store.find(store.load(), relative['id']).alarm - asked_at).total_seconds()
    assert 599 < remaining <= 661
    before = path.read_bytes()
    result, proposal = tool.propose({'action': 'delete', 'target': 'Hacer una pausa'},
                                    'Borra el recordatorio de hacer una pausa')
    assert 'Hacer una pausa' in json.loads(result)['confirmar'] and path.read_bytes() == before
    store.save('Pausa corregida', store.find(store.load(), relative['id']).when, uid=relative['id'])
    changed = path.read_bytes()
    assert 'error' in json.loads(tool.confirm(proposal)) and path.read_bytes() == changed

    path.write_text('{dañado', encoding='utf-8')
    assert 'error' in run('Crea un recordatorio', action='create', title='No sobrescribir', when='2099-01-04T09:00')
    assert path.read_text(encoding='utf-8') == '{dañado'

with TemporaryDirectory() as directory:
    path = Path(directory) / 'recordatorios.json'
    store = ReminderStore(path)
    overdue = [Reminder(f'{index:032x}', '📅' * 160, '2030-05-04T10:00', 'daily')
               for index in range(REMINDER_LIMIT)]
    store.write(overdue)
    assert path.stat().st_size > 1_000_000 and store.load() == overdue
    week_later = datetime(2030, 5, 11, 12)
    assert store.due(week_later) == overdue and not store.due(week_later)
    assert all(item.when == '2030-05-12T10:00' for item in store.load())
    final = replace(overdue[0], when='9999-12-31T12:00', repeat='weekly')
    other = replace(overdue[1], when=final.when, repeat='none')
    store.write([final, other])
    assert store.due(datetime(9999, 12, 31, 12)) == [final, other]
    assert all(item.alarm is None for item in store.load())

print('Agenda: recurrencias, avisos vencidos, aplazamiento, datos intactos y acciones autorizadas.')

with TemporaryDirectory() as directory:
    os.environ['APPDATA'] = os.environ['LOCALAPPDATA'] = directory
    os.environ['CICERON_HOME'] = str(Path(directory) / 'Aplicacion')
    source = Path(__file__).resolve().parents[1] / 'src' / 'ciceron.pyw'
    loader = importlib.machinery.SourceFileLoader('ciceron_agenda', str(source))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.write(module.CONFIG, dict(module.DEFAULT, show_timer=False, glass=False, dock_motion=False))
    app = module.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    center = module.App()
    center.open_tool('calendar')
    agenda = center.agenda_panel
    assert center.dock.panel.content is agenda
    future = datetime.now().date() + timedelta(days=2)
    agenda.notify.setChecked(True)
    agenda.day.setDate(module.QDate(future.year, future.month, future.day))
    agenda.title.setText('Enviar el informe')
    agenda.save.click()
    assert agenda.range.currentData() == 'reminders' and agenda.items.count() == 1
    app.processEvents()
    assert agenda.save.mapTo(agenda, agenda.save.rect().bottomLeft()).y() < agenda.height()
    reminder, = center.reminders.load()
    assert reminder.title == 'Enviar el informe' and reminder.alarm.date() == future

    agenda.title.setText('Borrador del recordatorio')
    agenda.range.setCurrentIndex(agenda.range.findData('notices'))
    assert agenda.items.currentItem() is None
    assert not agenda.remove.isEnabled() and not agenda.save.isEnabled() and not agenda.done.isEnabled()
    with patch('agenda_ui.QMessageBox.question') as confirm:
        agenda.remove_event()
        confirm.assert_not_called()
    agenda.save_event()
    agenda.act_on_reminder('done')
    assert center.reminders.load() == [reminder]
    agenda.range.setCurrentIndex(agenda.range.findData('reminders'))
    assert agenda.items.currentItem() is not None and agenda.save.isEnabled() and agenda.remove.isEnabled()
    assert agenda.title.text() == 'Borrador del recordatorio'

    late = replace(reminder, when=minute(datetime.now() - timedelta(hours=3)))
    center.reminders.write([late])
    with (
        patch.object(module.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=False),
        patch.object(center.tray, 'showMessage') as system_message,
    ):
        center.check_reminders()
        system_message.assert_not_called()
        assert center.reminders.load()[0].alarm == late.alarm
    with (
        patch.object(module.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=True),
        patch.object(center.tray, 'showMessage') as system_message,
    ):
        center.check_reminders()
        center.check_reminders()
        system_message.assert_called_once()
        assert system_message.call_args.args[1] == late.title
        center.tray_message_clicked()
        assert agenda.range.currentData() == 'notices' and agenda.items.count() == 1
    agenda.items.setCurrentRow(0)
    agenda.snooze.click()
    assert center.reminders.load()[0].alarm > datetime.now()
    agenda.items.setCurrentRow(0)
    agenda.done.click()
    assert center.reminders.load()[0].done
    center.stop_visual_effects()
    center.tray.hide()
    center.window.close()
    center.count.close()

print('Agenda en Qt: creación manual, aviso de bandeja, historial, aplazamiento y marcado verificados.')
