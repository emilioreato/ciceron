"""Conversation state shared by hosts. Each host owns its UI and transport."""
from dataclasses import dataclass, replace
from uuid import uuid4

from assistant_context import CONTEXT_LIMIT, FILE_LIMIT, context_for


QUESTION_LIMIT = 16_000
HISTORY_MESSAGE_LIMIT = 6000
TURN_LIMIT = 32
HISTORY_TURNS = 3


@dataclass(frozen=True)
class TurnRequest:
    id: str
    question: str
    context: str
    history: tuple
    detailed: bool
    provider: str = ''
    sources: tuple = ()
    copied: str = ''

    def messages(self):
        return [{'role': role, 'content': content} for role, content in self.history]


@dataclass(frozen=True)
class Exchange:
    question: str
    answer: str
    context: str
    id: str
    provider: str
    sources: tuple
    copied: str
    partial: bool

    @property
    def display_answer(self):
        return ('Respuesta parcial\n' if self.partial else '') + self.answer


class AssistantSession:
    def __init__(self):
        self._turns = []
        self._files = {}
        self._clipboard = ''
        self._history_start = 0
        self._pending = None
        self._pending_clipboard = ''

    @property
    def turns(self):
        return tuple(self._turns)

    @property
    def paths(self):
        return tuple(self._files)

    @property
    def clipboard(self):
        return self._clipboard

    @property
    def pending(self):
        return self._pending

    def ensure_available(self):
        if self._pending is not None:
            raise ValueError('Ya hay una pregunta en curso.')
        if len(self._turns) >= TURN_LIMIT:
            raise ValueError('Llegaste a 32 intercambios. Puedes copiar la conversación antes de empezar otra.')

    def history(self):
        start = max(self._history_start, len(self._turns) - HISTORY_TURNS)
        return tuple((role, text[:HISTORY_MESSAGE_LIMIT]) for turn in self._turns[start:]
                     if not turn.partial for role, text in (('user', turn.question), ('assistant', turn.answer)))

    def set_clipboard(self, text):
        text = text.strip()
        if len(text) > CONTEXT_LIMIT:
            raise ValueError('El texto copiado admite hasta 16.000 caracteres.')
        self._clipboard = text

    @property
    def files(self):
        return tuple(self._files.values())

    def replace_files(self, files):
        self._files = {file.path: file for file in files}

    def add_files(self, files):
        added = {file.path: file for file in files}
        if len(self._files.keys() | added.keys()) > FILE_LIMIT:
            raise ValueError(f'Puedes reunir hasta {FILE_LIMIT} archivos por consulta.')
        self._files.update(added)

    def remove_file(self, path):
        self._files.pop(path, None)

    def context_for(self, question):
        return context_for(question, self._clipboard, self._files.values())

    def begin(self, question, *, detailed=False, copied_text=None, provider=''):
        question = question.strip()
        self.ensure_available()
        if not question:
            raise ValueError('Escribe o dictá una pregunta.')
        if len(question) > QUESTION_LIMIT:
            raise ValueError('La pregunta admite hasta 16.000 caracteres. Puedes adjuntar un archivo más largo.')
        if copied_text is not None and len(copied_text) > CONTEXT_LIMIT:
            raise ValueError('El texto copiado admite hasta 16.000 caracteres.')
        self._pending_clipboard = self._clipboard if copied_text is None else None
        source = self._clipboard if copied_text is None else copied_text
        included = []
        context = context_for(question, source, self._files.values(), included=included)
        used = set(included)
        paths = tuple(path for index, path in enumerate(self._files, 1) if index in used)
        self._pending = TurnRequest(uuid4().hex, question, context, self.history(), detailed, provider, paths, source)
        return self._pending

    def update_voice(self, request_id, *, question=None, context=None):
        request = self._pending
        if request is not None and request.id == request_id:
            self._pending = replace(request, question=question or request.question,
                                    context=request.context if context is None else context,
                                    copied=request.copied if context is None else context)

    def complete(self, request_id, answer, *, partial=False):
        request = self._pending
        if request is None or request.id != request_id:
            return None
        exchange = Exchange(request.question, answer, request.context, request.id, request.provider, request.sources, request.copied, partial)
        self._turns.append(exchange)
        if self._clipboard == self._pending_clipboard:
            self._clipboard = ''
        self.cancel(request_id)
        return exchange

    def cancel(self, request_id):
        if self._pending is not None and self._pending.id == request_id:
            self._pending = None
            self._pending_clipboard = ''

    def switch_connection(self):
        self._pending = None
        self._pending_clipboard = ''
        self._history_start = len(self._turns)
        self._clipboard = ''
        self._files.clear()

    def reset(self):
        self._turns.clear()
        self.switch_connection()
