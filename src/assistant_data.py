"""Local notebook for explicitly saved questions and notes."""
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import re
from uuid import uuid4

from app_packages import atomic_json


APP_ID = 'ciceron.asistente'
KINDS = ('consulta', 'nota')
TEXT_LIMIT = 60_000
FIELDS = {'text': TEXT_LIMIT, 'context': TEXT_LIMIT, 'topic': 160, 'source': 400}
ENTRY_ID = re.compile(r'[a-f0-9]{32}')
RECENT_CHAT_LIMIT = 10


@dataclass(frozen=True)
class Entry:
    id: str
    created: str
    kind: str
    text: str
    context: str = ''
    topic: str = ''
    source: str = ''

    @classmethod
    def create(cls, kind, text, context='', topic='', source=''):
        entry = cls(uuid4().hex, datetime.now().astimezone().isoformat(timespec='microseconds'),
                    kind, text, context, topic, source)
        entry.validate()
        return entry

    def validate(self):
        if not isinstance(self.id, str) or not ENTRY_ID.fullmatch(self.id):
            raise ValueError('Identificador inválido en el cuaderno.')
        if not isinstance(self.created, str) or datetime.fromisoformat(self.created).utcoffset() is None:
            raise ValueError('Fecha inválida en el cuaderno.')
        if self.kind not in KINDS:
            raise ValueError('Tipo de entrada desconocido.')
        for field, limit in FIELDS.items():
            value = getattr(self, field)
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f'El texto supera el límite de {limit:,} caracteres.')
        if not self.text.strip():
            raise ValueError('Escribe una nota o una pregunta antes de guardar.')

    @property
    def label(self):
        return self.topic.strip() or next(line.strip() for line in self.text.splitlines() if line.strip())[:80]


class Notebook:
    def __init__(self, root):
        self.root = root

    def check_root(self):
        for path in (self.root.parent.parent, self.root.parent, self.root):
            if path.is_symlink() or path.is_junction():
                raise ValueError('La carpeta del cuaderno apunta fuera de su ubicación.')

    def read(self, path):
        if path.is_symlink() or path.is_junction() or path.stat().st_size > 800_000:
            raise ValueError('No se pudo leer una entrada del cuaderno.')
        document = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(document, dict) or type(document.get('schema')) is not int or document['schema'] != 1:
            raise ValueError('Formato de entrada desconocido.')
        try:
            entry = Entry(**document['entry'])
        except (KeyError, TypeError) as error:
            raise ValueError('Entrada incompleta.') from error
        entry.validate()
        if path.stem != entry.id:
            raise ValueError('El archivo no coincide con la entrada.')
        return entry

    def entries(self):
        self.check_root()
        entries = []
        skipped = 0
        for path in self.root.glob('*.json'):
            if not ENTRY_ID.fullmatch(path.stem):
                continue
            try:
                entries.append(self.read(path))
            except (OSError, ValueError, OverflowError):
                skipped += 1
        return sorted(entries, key=lambda entry: (datetime.fromisoformat(entry.created), entry.id),
                      reverse=True), skipped

    def save(self, entry):
        entry.validate()
        self.check_root()
        path = self.root / f'{entry.id}.json'
        if path.exists() or path.is_symlink() or path.is_junction():
            if self.read(path) != entry:
                raise ValueError('Ya existe una entrada distinta con ese identificador.')
            return
        atomic_json(path, {'schema': 1, 'entry': asdict(entry)})


@dataclass(frozen=True)
class RecentChat:
    id: str
    messages: tuple[tuple[str, str], ...]
    updated: str = ''

    @property
    def label(self):
        text = ' '.join(self.messages[0][0].split())
        return text if len(text) <= 56 else text[:55] + '…'

    @property
    def dated_label(self):
        if not self.updated:
            return self.label
        try:
            stamp = datetime.fromisoformat(self.updated).astimezone().strftime('%d/%m/%Y · %H:%M')
        except (OSError, OverflowError, ValueError):
            return self.label
        return f'{stamp} · {self.label}'


class RecentChats:
    def __init__(self, path):
        self.path = path

    def check_path(self):
        for path in (self.path.parent.parent, self.path.parent, self.path):
            if path.is_symlink() or path.is_junction():
                raise ValueError('El historial apunta fuera de su ubicación.')

    def read(self):
        self.check_path()
        try:
            document = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return ()
        if (not isinstance(document, dict) or document.get('schema') != 1
                or not isinstance(document.get('chats'), list)):
            raise ValueError('Formato de historial desconocido.')
        chats = []
        for entry in document['chats'][:RECENT_CHAT_LIMIT]:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not ENTRY_ID.fullmatch(entry['id']):
                raise ValueError('Identificador de conversación inválido.')
            messages = entry.get('messages')
            if not isinstance(messages, list) or not messages or any(
                    not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(text, str) for text in pair)
                    for pair in messages):
                raise ValueError('Conversación incompleta en el historial.')
            updated = entry.get('updated', '')
            chats.append(RecentChat(entry['id'], tuple(tuple(pair) for pair in messages),
                                    updated if isinstance(updated, str) else ''))
        return tuple(chats)

    def write(self, chats):
        self.check_path()
        atomic_json(self.path, {'schema': 1, 'chats': [asdict(chat) for chat in chats[:RECENT_CHAT_LIMIT]]})


class DraftStore:
    def __init__(self, path):
        self.path = path

    def check_path(self):
        for path in (self.path.parent.parent, self.path.parent, self.path):
            if path.is_symlink() or path.is_junction():
                raise ValueError('Los borradores apuntan fuera de su ubicación.')

    def read(self):
        self.check_path()
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return '', ()
        if (not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('text'), str)
                or not isinstance(data.get('recovery'), list)
                or not all(isinstance(text, str) for text in data['recovery'])):
            raise ValueError('Formato de borradores desconocido.')
        return data['text'], tuple(data['recovery'])

    def write(self, snapshot):
        self.check_path()
        text, recovery = snapshot
        atomic_json(self.path, {'schema': 1, 'text': text, 'recovery': recovery})


def literal(text):
    """Keep pasted reference material literal in the exported document."""
    width = max((len(run) for run in re.findall(r'`+', text)), default=0)
    fence = '`' * max(3, width + 1)
    return f'{fence}text\n{text}\n{fence}'


def markdown(entries):
    sections = ['# Cuaderno de Cicerón']
    for entry in entries:
        heading = 'Consulta pendiente' if entry.kind == 'consulta' else 'Nota'
        parts = [f'## {heading}', f'Fecha · {entry.created}']
        if entry.topic:
            parts.extend(('Tema', literal(entry.topic)))
        parts.append(literal(entry.text))
        if entry.source:
            parts.extend(('Origen indicado', literal(entry.source)))
        if entry.context:
            parts.extend(('Contexto elegido como referencia', literal(entry.context)))
        sections.append('\n\n'.join(parts))
    return '\n\n'.join(sections) + '\n'


def write_markdown(path, text):
    from PySide6.QtCore import QIODevice, QSaveFile

    data = text.encode('utf-8')
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or output.write(data) != len(data) or not output.commit():
        raise OSError(output.errorString())
